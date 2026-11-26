@echo off
chcp 65001 >nul
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\AI_WoolRadar.lnk"
set "TARGET=%~dp0start_silent_tray.vbs"

if exist "%SHORTCUT%" (
    del "%SHORTCUT%"
    echo 已取消 AI 大羊毛情报雷达 的开机自动启动。
) else (
    powershell.exe -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%~dp0'; $s.Save()"
    echo 已开启开机静默自动启动（后台托盘驻留）！
    echo 快捷方式路径: %SHORTCUT%
)
pause
