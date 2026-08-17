/* 瓦力·方案A ESP32-S3 固件
 * 功能: INMP441录音(16k mono s16le) -> WiFi TCP发电脑
 *       电脑回TTS音频(16k s16le) -> I2S功放播放
 *       OLED显示状态
 * 引脚: 麦 SCK16 WS17 SD18 | 功放 BCLK4 LRC5 DIN7 | OLED SDA8 SCL9
 */
#include <string.h>
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_netif.h"
#include "esp_event.h"
#include "nvs_flash.h"
#include "driver/i2s_std.h"
#include "lwip/sockets.h"
#include "lwip/netdb.h"
#include "wifi_config.h"
#include "ssd1306.h"

static const char *TAG = "walle";

#define SAMPLE_RATE 16000
#define FRAME_SAMPLES 320          /* 20ms @16k */
#define FRAME_BYTES 640            /* 320 * 2字节(mono s16le) */

static i2s_chan_handle_t tx_chan, rx_chan;
static int sock = -1;
static char ip_str[20] = "NO WIFI";

/* ---------- I2S 初始化 ---------- */
static void i2s_init(void) {
  i2s_chan_config_t chan_cfg = {
    .id = I2S_NUM_0, .role = I2S_ROLE_MASTER,
    .dma_desc_num = 8, .dma_frame_num = 240,
  };
  ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, &tx_chan, &rx_chan));

  /* 播放通道: 16k/32bit/stereo (MAX98357A 取左声道) */
  i2s_std_config_t tx_cfg = {
    .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
    .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO),
    .gpio_cfg = {
      .mclk = -1, .bclk = 4, .ws = 5, .dout = 7, .din = I2S_GPIO_UNUSED,
      .invert_flags = {0},
    },
  };
  ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_chan, &tx_cfg));
  ESP_ERROR_CHECK(i2s_channel_enable(tx_chan));

  /* 录音通道: 16k/32bit/stereo (INMP441 数据在左slot) */
  i2s_std_config_t rx_cfg = {
    .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
    .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO),
    .gpio_cfg = {
      .mclk = -1, .bclk = 16, .ws = 17, .dout = I2S_GPIO_UNUSED, .din = 18,
      .invert_flags = {0},
    },
  };
  ESP_ERROR_CHECK(i2s_channel_init_std_mode(rx_chan, &rx_cfg));
  ESP_ERROR_CHECK(i2s_channel_enable(rx_chan));
}

/* ---------- WiFi 连接(轮询等IP) ---------- */
static void wifi_init(void) {
  esp_netif_init();
  esp_event_loop_create_default();
  esp_netif_create_default_wifi_sta();
  wifi_init_config_t wc = WIFI_INIT_CONFIG_DEFAULT();
  esp_wifi_init(&wc);
  esp_wifi_set_mode(WIFI_MODE_STA);
  wifi_config_t cfg = {0};
  strncpy((char*)cfg.sta.ssid, WIFI_SSID, sizeof(cfg.sta.ssid));
  strncpy((char*)cfg.sta.password, WIFI_PASS, sizeof(cfg.sta.password));
  cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
  esp_wifi_set_config(WIFI_IF_STA, &cfg);
  esp_wifi_start();
  esp_wifi_connect();
}

static int wifi_has_ip(void) {
  esp_netif_ip_info_t ip;
  esp_netif_t *nif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
  if (nif && esp_netif_get_ip_info(nif, &ip) == ESP_OK && ip.ip.addr != 0) {
    esp_ip4addr_ntoa(&ip.ip, ip_str, sizeof(ip_str));
    return 1;
  }
  return 0;
}

/* ---------- TCP ---------- */
static int tcp_connect(void) {
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) return -1;
  struct sockaddr_in sa = {0};
  sa.sin_family = AF_INET;
  sa.sin_port = htons(SERVER_PORT);
  sa.sin_addr.s_addr = inet_addr(SERVER_IP);
  int r = connect(fd, (struct sockaddr*)&sa, sizeof(sa));
  if (r != 0) { close(fd); return -1; }
  return fd;
}

static int recv_exact(int fd, uint8_t *b, int n) {
  int got = 0;
  while (got < n) {
    int r = recv(fd, b + got, n - got, 0);
    if (r <= 0) return -1;
    got += r;
  }
  return 0;
}

/* ---------- 录音一帧(20ms) -> 转16k mono s16le ---------- */
static int read_mic_frame(int16_t *out) {
  static int32_t raw[FRAME_SAMPLES * 2];
  size_t got = 0;
  if (i2s_channel_read(rx_chan, raw, sizeof(raw), &got, pdMS_TO_TICKS(100)) != ESP_OK || got < sizeof(raw))
    return -1;
  for (int i = 0; i < FRAME_SAMPLES; i++)
    out[i] = (int16_t)(raw[i * 2] >> 16);   /* 左slot, 32bit取高16位 */
  return 0;
}

/* ---------- 播放: 16k mono s16le -> 32bit stereo 写I2S ---------- */
static void write_speaker(const int16_t *s, int n) {
  static int32_t buf[FRAME_SAMPLES * 2];
  while (n > 0) {
    int k = n > FRAME_SAMPLES ? FRAME_SAMPLES : n;
    for (int i = 0; i < k; i++) {
      int32_t v = ((int32_t)s[i]) << 16;
      buf[i * 2] = v; buf[i * 2 + 1] = v;   /* 左右同值, 功放取左声道 */
    }
    size_t w = 0;
    i2s_channel_write(tx_chan, buf, k * 2 * 4, &w, portMAX_DELAY);
    s += k; n -= k;
  }
}

/* 有播放数据则收整段并播放, 返回1=播过 */
static int maybe_play(void) {
  fd_set rf; FD_ZERO(&rf); FD_SET(sock, &rf);
  struct timeval tv = {0, 0};
  if (select(sock + 1, &rf, NULL, NULL, &tv) <= 0) return 0;
  uint8_t hdr[4];
  if (recv_exact(sock, hdr, 4) != 0) { close(sock); sock = -1; return 0; }
  uint32_t len = (hdr[0] << 24) | (hdr[1] << 16) | (hdr[2] << 8) | hdr[3];
  if (len > 2 * 1024 * 1024) { close(sock); sock = -1; return 0; }
  int16_t frame[FRAME_SAMPLES];
  uint32_t remain = len;
  while (remain > 0) {
    int chunk = remain > FRAME_BYTES ? FRAME_BYTES : (int)remain;
    if (recv_exact(sock, (uint8_t*)frame, chunk) != 0) { close(sock); sock = -1; return 0; }
    write_speaker(frame, chunk / 2);
    remain -= chunk;
  }
  return 1;
}

/* ---------- 主循环 ---------- */
void app_main(void) {
  nvs_flash_init();
  oled_init();
  oled_text(0, 0, "WALLE BOOT");
  oled_flush();

  wifi_init();
  i2s_init();

  int16_t frame[FRAME_SAMPLES];
  int last_oled = 0;

  while (1) {
    /* WiFi断线则重连 */
    if (!wifi_has_ip()) {
      oled_clear();
      oled_text(0, 0, "NO WIFI");
      oled_text(0, 2, WIFI_SSID);
      oled_flush();
      vTaskDelay(pdMS_TO_TICKS(3000));
      esp_wifi_connect();
      continue;
    }
    /* TCP断线则重连 */
    if (sock < 0) {
      sock = tcp_connect();
      if (sock < 0) { vTaskDelay(pdMS_TO_TICKS(2000)); continue; }
      ESP_LOGI(TAG, "connected to %s", SERVER_IP);
    }
    /* 有播放数据? 播完再继续录音 */
    if (maybe_play()) continue;
    /* 录音一帧并发送 */
    if (read_mic_frame(frame) == 0) {
      uint8_t hdr[4] = {(FRAME_BYTES >> 24) & 0xFF, (FRAME_BYTES >> 16) & 0xFF,
                        (FRAME_BYTES >> 8) & 0xFF, FRAME_BYTES & 0xFF};
      if (send(sock, hdr, 4, 0) != 4 || send(sock, frame, FRAME_BYTES, 0) != FRAME_BYTES) {
        close(sock); sock = -1; continue;
      }
    }
    /* OLED 状态刷新(每500ms) */
    if ((xTaskGetTickCount() - last_oled) > pdMS_TO_TICKS(500)) {
      last_oled = xTaskGetTickCount();
      oled_clear();
      oled_text(0, 0, "IP");
      oled_text(3, 0, ip_str);
      oled_text(0, 2, sock >= 0 ? "LISTEN..." : "RECONNECT");
      oled_flush();
    }
  }
}
