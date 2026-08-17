#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 瓦力·方案A手机桥 (在 Termux 里运行)
# 链路: ESP32(录音) →TCP→ [whisper.cpp听写] → Operit对话 → [TTS] →TCP→ ESP32(喇叭播)
# 运行: python3 bridge.py
# 依赖: pip install edge-tts ; pkg install ffmpeg espeak
#       whisper.cpp: ~/whisper.cpp/build/bin/whisper-cli + models/ggml-small.bin

import socket, struct, json, os, sys, math, re, array, subprocess, wave

# ========== 配置 ==========
OPERIT_URL   = "http://192.168.16.105:8094/api/external-chat"  # 手机IP变了要改
OPERIT_TOKEN = "6837d2279fc1423f965664ccc0879ab0"
TCP_PORT     = 7788                    # 与ESP32通信端口,两端口一致
SAMPLE_RATE  = 16000                   # 全链路PCM: 16k/16bit/mono
FRAME_MS     = 20
FRAME_BYTES  = SAMPLE_RATE * 2 * FRAME_MS // 1000   # 每帧640字节
WHISPER_CLI  = os.path.expanduser("~/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL= os.path.expanduser("~/whisper.cpp/models/ggml-small.bin")
VAD_THR      = 700                     # 说话/静音 RMS阈值(调低更灵敏)
VAD_TAIL     = 60                      # 静音60帧(1.2s)算一句话说完

# ========== TTS: 文字→PCM(16k s16le) ==========
def tts(text):
    """优先edge-tts(在线自然音), 失败自动降级espeak-ng(离线机械音)"""
    try:
        return _tts_edge(text)
    except Exception:
        return _tts_espeak(text)

def _tts_edge(text):
    """微软edge语音,免费无key,音质接近真人。输出mp3再转16k pcm"""
    import asyncio, edge_tts
    asyncio.run(edge_tts.Communicate(text, "zh-CN-XiaoxiaoNeural").save("/tmp/wt.mp3"))
    r = subprocess.run(["ffmpeg","-y","-loglevel","error","-i","/tmp/wt.mp3",
        "-ar",str(SAMPLE_RATE),"-ac","1","-f","s16le","/tmp/wt.pcm"],
        capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr[:150])
    return open("/tmp/wt.pcm","rb").read()

def _tts_espeak(text):
    """离线兜底: espeak中文, 音质机械但一定能出声"""
    for cmd in (["espeak-ng","-v","cmn","-s","160","-w","/tmp/wt.wav",text],
                ["espeak","-v","cmn","-s","160","-w","/tmp/wt.wav",text]):
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode == 0:
            return _wav_to_pcm16k("/tmp/wt.wav")
    raise RuntimeError("espeak failed")

def _wav_to_pcm16k(path):
    """wav→16k mono s16le; 采样率不对就线性重采样, 立体声取左声道"""
    import wave
    w = wave.open(path,"rb")
    ch, sw, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
    raw = w.readframes(n); w.close()
    s = array.array("h"); s.frombytes(raw)
    if ch == 2: s = s[0::2]                                  # 取左声道
    if rate != SAMPLE_RATE:                                  # 线性重采样
        ratio = rate / SAMPLE_RATE
        s = array.array("h", (s[min(int(i*ratio), len(s)-1)] for i in range(int(len(s)/ratio))))
    return s.tobytes()

# ========== 静音检测(VAD) ==========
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

# ========== 听写(whisper.cpp) ==========
class STT:
    """攒完一句话 → 写wav → whisper-cli转文字 (每句一次, 准确率高)"""
    def __init__(self):
        self.buf = b""
    def feed(self, pcm): self.buf += pcm
    def finish(self):
        pcm, self.buf = self.buf, b""        # 取走并清空,说下句
        wav = "/tmp/in.wav"
        with wave.open(wav, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE)
            w.writeframes(pcm)
        out = "/tmp/wt"
        subprocess.run([WHISPER_CLI, "-m", WHISPER_MODEL, "-l", "zh",
            "-f", wav, "-otxt", "-of", out, "-np", "1", "-nt", "1"],
            capture_output=True, timeout=180)
        try:
            return open(out + ".txt", encoding="utf-8").read().strip()
        except Exception:
            return ""

# ========== Operit对话 ==========
def strip_think(text):
    """去掉模型<think>推理过程,只播最终回复(实测返回里带think)"""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()

def chat(text):
    import urllib.request
    body = json.dumps({"message":text,"response_mode":"sync",
        "show_floating":False,"initial_mode":"WINDOW","return_tool_status":False}).encode()
    req = urllib.request.Request(OPERIT_URL, data=body, method="POST",
        headers={"Authorization":"Bearer "+OPERIT_TOKEN,
                 "Content-Type":"application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    return strip_think(d["ai_response"])

# ========== TCP主循环 ==========
def recv_exact(conn, n):
    b = b""
    while len(b) < n:
        c = conn.recv(n-len(b))
        if not c: return None
        b += c
    return b

def handle(conn):
    stt, vad, playing = STT(), VAD(), False
    while True:
        hdr = recv_exact(conn, 4)                    # 4字节大端长度
        if hdr is None: break
        n = struct.unpack(">I", hdr)[0]
        if n > 2_000_000: break                      # 帧过大=协议错,断开重连
        pcm = recv_exact(conn, n)
        if pcm is None: break
        if playing: continue                         # 播TTS期间丢弃录音,防自激
        st = vad.feed(pcm)
        if st == "SIL": continue
        stt.feed(pcm)                                # 说话帧喂Vosk
        if st == "END":                              # 一句话说完
            text = stt.finish()
            if not text: continue
            print("听写:", text, flush=True)
            try:
                reply = chat(text)
                print("回复:", reply, flush=True)
                audio = tts(reply)
                playing = True
                conn.sendall(struct.pack(">I", len(audio)) + audio)
                print("已播报%d字节" % len(audio), flush=True)
            except Exception as e:
                print("环节失败:", e, flush=True)
            finally:
                playing = False

def main():
    if not os.path.exists(WHISPER_CLI):
        print("!! 缺whisper-cli, 先: cd ~/whisper.cpp/build && make && ls bin/whisper-cli")
        sys.exit(1)
    if not os.path.exists(WHISPER_MODEL):
        print("!! 缺中文模型, 先: cd ~/whisper.cpp && bash models/download-ggml-model.sh small")
        sys.exit(1)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT)); srv.listen(1)
    print("桥已启动: 等待ESP32连接 %s:%d" % (TCP_PORT, TCP_PORT), flush=True)
    while True:
        conn, addr = srv.accept()
        print("ESP32已连接:", addr, flush=True)
        try: handle(conn)
        except Exception as e: print("连接断开:", e, flush=True)
        finally: conn.close()

if __name__ == "__main__":
    main()
