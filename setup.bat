@echo off
chcp 65001 >nul
title 12306 火车出行助手 — 依赖安装

echo.
echo  ╔══════════════════════════════════════════╗
echo  ║     🚄 12306 火车出行助手 — 环境配置     ║
echo  ╚══════════════════════════════════════════╝
echo.
echo  本脚本将自动检测并安装所需依赖
echo  下载源：清华大学开源镜像站
echo.

REM ---- 第一步: Python 环境检测 ----
echo  [1/3] 检测 Python 环境...
python --version >nul 2>&1
if errorlevel 1 (
    echo  [✘] 未找到 Python！请先安装 Python 3.9+
    echo      下载地址: https://www.python.org/downloads/
    echo      安装时请勾选 "Add Python to PATH"
    pause
    exit /b 1
)
for /f "tokens=2" %%v in ('python --version 2^>^&1') do echo  [✓] Python %%v

REM ---- 第二步: pip 安装依赖 ----
echo.
echo  [2/3] 安装 Python 依赖（清华源）...
python -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn >nul 2>&1
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
if errorlevel 1 (
    echo  [✘] pip 安装失败，请检查网络连接后重试
    pause
    exit /b 1
)
echo  [✓] Python 依赖安装完成

REM ---- 第三步: Playwright 浏览器 ----
echo.
echo  [3/3] 安装 Chromium 浏览器内核（npmmirror 镜像）...
set PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/
python -m playwright install chromium
if errorlevel 1 (
    echo  [✘] Chromium 安装失败
    echo      请手动运行: playwright install chromium
    pause
    exit /b 1
)
echo  [✓] Chromium 浏览器安装完成

REM ---- 完成 ----
echo.
echo  ╔══════════════════════════════════════════╗
echo  ║         ✅ 环境配置完成！               ║
echo  ║         运行 main.py 启动程序            ║
echo  ╚══════════════════════════════════════════╝
echo.
pause
