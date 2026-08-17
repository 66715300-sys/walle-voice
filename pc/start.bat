@echo off
chcp 65001 >nul
title 瓦力-电脑桥
cd /d %~dp0
echo 启动瓦力电脑桥...
python bridge_win.py
pause
