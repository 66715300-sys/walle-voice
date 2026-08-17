@echo off
chcp 65001 >nul
title 瓦力-一键安装
echo ==============================================
echo   瓦力电脑端一键安装 (只需运行一次)
echo ==============================================
echo.
echo [1/2] 安装Python依赖 (vosk/edge-tts/miniaudio)...
pip install vosk edge-tts miniaudio -i https://pypi.tuna.tsinghua.edu.cn/simple
echo.
echo [2/2] 下载听写模型 + 显示本机IP...
python setup_win.py
echo.
echo 装好了! 现在把上面显示的IP告诉Minis,
echo 之后双击 start.bat 就能启动桥.
echo.
pause
