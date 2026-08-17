#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 一键准备: 下载vosk中文模型 + 显示电脑IP (install.bat 调用)
import os, sys, urllib.request, zipfile, socket

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip"
ZIP = os.path.join(HERE, "vosk-model-small-cn-0.22.zip")
DIR = os.path.join(HERE, "vosk-model-small-cn-0.22")

def my_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]; s.close()
        return ip
    except Exception:
        return "???"

print("=" * 46)
print("  1/2  检查听写模型...")
if os.path.isdir(DIR):
    print("       已存在,跳过下载")
else:
    print("       下载中(~40MB, 请耐心等)...")
    urllib.request.urlretrieve(URL, ZIP)
    print("       解压中...")
    with zipfile.ZipFile(ZIP) as z:
        z.extractall(HERE)
    os.remove(ZIP)
    print("       模型就绪")

ip = my_ip()
print("  2/2  本机IP: %s" % ip)
print("=" * 46)
print("  下一步: 把IP %s 告诉Minis, 由它编译固件" % ip)
print("  然后双击 start.bat 启动桥")
print("=" * 46)
