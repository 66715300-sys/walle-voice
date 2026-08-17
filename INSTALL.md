# 瓦力方案A · Termux 手机桥安装步骤

## 第1步: 装依赖 (在Termux里逐条粘贴执行)
```
pkg update -y
pkg install -y python espeak-ng ffmpeg
pip install vosk edge-tts
```

## 第2步: 下载中文听写模型 (~40MB)
```
cd ~
wget https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip
unzip vosk-model-small-cn-0.22.zip
```
(解压后会自动出现在 ~/vosk-model-small-cn-0.22, 代码里已指定这个路径)

## 第3步: 放桥代码 + 运行
把 bridge.py 传到手机, 放任意目录(建议 ~/storage/downloads/), 然后:
```
python3 ~/storage/downloads/bridge.py
```
看到 "桥已启动: 等待ESP32连接" 即成功。

## 说明
- 手机IP变了 → 改 bridge.py 顶部 OPERIT_URL 里的 IP(192.168.16.105), 或烧录前告诉我
- 想停止: Ctrl+C
- 手机锁屏/后台可能被杀 → 建议开 Termux 时保持亮屏, 或加电池白名单
