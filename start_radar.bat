@echo off
chcp 65001 >nul
cd /d "%~dp0"
title AI 大羊毛情报雷达 - WoolRadar

set "PY_EXE="
for /f "delims=" %%I in ('where python 2^>nul') do (
    echo "%%I" | findstr /I /V "WindowsApps" >nul && (
        if not defined PY_EXE set "PY_EXE=%%I"
    )
)
if not defined PY_EXE if exist "%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe" set "PY_EXE=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" set "PY_EXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not defined PY_EXE if exist "%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe" set "PY_EXE=%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe"

if not defined PY_EXE (
    echo [错误] 未找到可用的 Python 解释器，请安装 Python 3.10+。
    pause
    exit /b 1
)

echo 使用 Python: "%PY_EXE%"
echo 正在启动 AI 大羊毛情报雷达（支持同Wi-Fi手机浏览器访问）...
"%PY_EXE%" main.py --lan --tray
pause
