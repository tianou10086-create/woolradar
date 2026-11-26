"""Windows 系统托盘常驻控制器（纯 PowerShell WinForms 实现，零第三方 Python 依赖）。"""

from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path


def launch_tray_icon(port: int, server_pid: int) -> subprocess.Popen[str] | None:
    """在 Windows 下拉起一个轻量系统托盘图标进程，负责快捷打开看板、立即扫描与退出主进程。"""
    if os.name != "nt":
        return None

    url = f"http://127.0.0.1:{port}"
    ps_script = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

[System.Windows.Forms.Application]::EnableVisualStyles()

$notifyIcon = New-Object System.Windows.Forms.NotifyIcon
$notifyIcon.Icon = [System.Drawing.SystemIcons]::Shield
$notifyIcon.Text = "AI 大羊毛情报雷达 (运行中)"
$notifyIcon.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip

$itemOpen = $menu.Items.Add("打开情报雷达看板")
$itemOpen.Add_Click({{
    Start-Process "{url}"
}})

$itemScan = $menu.Items.Add("立即全网扫描")
$itemScan.Add_Click({{
    try {{
        Invoke-RestMethod -Uri "{url}/api/scan" -Method POST -Body "{{}}" -ContentType "application/json" -TimeoutSec 5 | Out-Null
        $notifyIcon.ShowBalloonTip(3000, "AI 大羊毛情报雷达", "已触发全网与盯盘扫描，发现高分大羊毛将自动提醒。", [System.Windows.Forms.ToolTipIcon]::Info)
    }} catch {{
        $notifyIcon.ShowBalloonTip(3000, "AI 大羊毛情报雷达", "触发扫描失败，请确认后台服务仍在运行。", [System.Windows.Forms.ToolTipIcon]::Warning)
    }}
}})

$menu.Items.Add("-") | Out-Null

$itemExit = $menu.Items.Add("退出雷达后台")
$itemExit.Add_Click({{
    $notifyIcon.Visible = $false
    $notifyIcon.Dispose()
    try {{
        Stop-Process -Id {server_pid} -Force -ErrorAction SilentlyContinue
    }} catch {{}}
    [System.Windows.Forms.Application]::Exit()
}})

$notifyIcon.ContextMenuStrip = $menu
$notifyIcon.Add_DoubleClick({{
    Start-Process "{url}"
}})

# 定时检测主服务进程是否还活着
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 5000
$timer.Add_Tick({{
    $p = Get-Process -Id {server_pid} -ErrorAction SilentlyContinue
    if (-not $p) {{
        $timer.Stop()
        $notifyIcon.Visible = $false
        $notifyIcon.Dispose()
        [System.Windows.Forms.Application]::Exit()
    }}
}})
$timer.Start()

[System.Windows.Forms.Application]::Run()
"""
    encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    return subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-EncodedCommand",
            encoded,
        ],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
