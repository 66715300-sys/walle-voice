#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 瓦力·电脑桥 (Windows)  双击 start.bat 运行
# 链路: ESP32(录音) ->TCP-> [vosk听写] -> Operit对话 -> [edge-tts合成] ->TCP-> ESP32(播放)
# 依赖: pip install vosk edge-tts miniaudio  (install.bat 一键装)

import socket, struct, json, os, math, re, array, subprocess, sys

# ========== 配置 ==========
OPERIT_URL   = "http://192.168.16.105:8094/api/external-chat"  # 手机Operit,IP变了改这里
OPERIT_TOKEN = "6837d2279fc1423f965664ccc0879ab0"
TCP_PORT     = 7788
SAMPLE_RATE  = 16000
FRAME_MS     = 20
FRAME_BYTES  = SAMPLE_RATE * 2 * FRAME_MS // 1000   # 640
MODEL_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vosk-model-small-cn-0.22")
VAD_THR      = 600      # 说话/静音阈值(环境吵就调高)
VAD_TAIL     = 60       # 静音60帧(1.2s)算一句话说完

# ========== TTS: 文字 -> 16k s16le mono ==========
def tts(text):
    """edge-tts在线自然音 -> miniaudio解码成pcm (不需要ffmpeg)"""
    import asyncio, edge_tts
    import miniaudio
    mp3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wt.mp3")
    asyncio.run(edge_tts.Communicate(text, "zh-CN-XiaoxiaoNeural").save(mp3))
    d = miniaudio.decode_file(mp3, output_format=miniaudio.SampleFormat.SIGNED16,
                              nchannels=1, sample_rate=SAMPLE_RATE)
    return d.samples

# ========== 静音检测 ==========
class VAD:
    def __init__(self):
        self.thr, self.tail = VAD_THR, VAD_TAIL
        self.speaking, self.silent = False, 0
    def feed(self, frame):
        s = array.array("h"); s.frombytes(frame)
        rms = math.sqrt(sum(x*x for x in s)/len(s)) if s else 0
        if rms > self.thr:
            self.speaking, self.silent = True, 0
        elif self.speaking:
            self.silent += 1
            if self.silent >= self.tail:
                self.speaking, self.silent = False, 0
                return "END"
        return "SPEAK" if self.speaking else "SIL"

# ========== 听写(vosk) ==========
class STT:
    def __init__(self):
        from vosk import Model, KaldiRecognizer
        self.rec = KaldiRecognizer(Model(MODEL_DIR), SAMPLE_RATE)
    def feed(self, pcm): self.rec.AcceptWaveform(pcm)
    def finish(self):
        r = json.loads(self.rec.FinalResult())
        return r.get("text", "").strip()

# ========== Operit对话 ==========
def strip_think(text):
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()

def chat(text):
    import urllib.request
    body = json.dumps({"message": text, "response_mode": "sync",
        "show_floating": False, "initial_mode": "WINDOW", "return_tool_status": False}).encode()
    req = urllib.request.Request(OPERIT_URL, data=body, method="POST",
        headers={"Authorization": "Bearer " + OPERIT_TOKEN,
                 "Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    return strip_think(d["ai_response"])

# ========== TCP ==========
def recv_exact(conn, n):
    b = b""
    while len(b) < n:
        c = conn.recv(n - len(b))
        if not c: return None
        b += c
    return b

def my_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]; s.close()
        return ip
    except Exception:
        return "???"

def handle(conn):
    stt, vad, playing = STT(), VAD(), False
    while True:
        hdr = recv_exact(conn, 4)
        if hdr is None: break
        n = struct.unpack(">I", hdr)[0]
        if n > 2_000_000: break
        pcm = recv_exact(conn, n)
        if pcm is None: break
        if playing: continue
        st = vad.feed(pcm)
        if st == "SIL": continue
        stt.feed(pcm)
        if st == "END":
            text = stt.finish()
            if not text: continue
            print(">>> 听写:", text, flush=True)
            try:
                reply = chat(text)
                print("<<< Operit:", reply, flush=True)
                audio = tts(reply)
                playing = True
                conn.sendall(struct.pack(">I", len(audio)) + audio)
                print("   已播放 %d 字节" % len(audio), flush=True)
            except Exception as e:
                print("!! 环节失败:", e, flush=True)
            finally:
                playing = False

def main():
    if not os.path.isdir(MODEL_DIR):
        print("!! 缺少听写模型, 请先双击 install.bat 再运行")
        sys.exit(1)
    ip = my_ip()
    print("=" * 46)
    print("  瓦力电脑桥已启动")
    print("  本机IP: %s  (ESP32固件里要填这个IP)" % ip)
    print("  等待ESP32连接端口 %d ..." % TCP_PORT)
    print("=" * 46, flush=True)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT)); srv.listen(1)
    while True:
        conn, addr = srv.accept()
        print("ESP32已连接:", addr, flush=True)
        try: handle(conn)
        except Exception as e: print("连接断开:", e, flush=True)
        finally: conn.close()

if __name__ == "__main__":
    main()
