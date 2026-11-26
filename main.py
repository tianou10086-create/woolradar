"""AI 大羊毛情报雷达主程序入口。"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import webbrowser

from config import APP_TITLE, APP_VERSION, DEFAULT_HOST, DEFAULT_PORT
from monitor import RadarMonitor
from notifier import Notifier
from storage import RadarStorage
from tray import launch_tray_icon
from web_server import create_server
from wecom_aibot import WeComAIBotManager


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.6)
        return s.connect_ex((host, port)) == 0


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_TITLE} v{APP_VERSION}")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Web 控制台监听地址")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Web 控制台端口")
    parser.add_argument("--lan", action="store_true", help="允许同一 Wi-Fi 下的手机通过局域网打开控制台")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--tray", action="store_true", help="在 Windows 系统托盘显示常驻图标")
    parser.add_argument("--scan-once", action="store_true", help="仅执行一次扫描并输出结果后退出")
    args = parser.parse_args()

    listen_host = "0.0.0.0" if args.lan else args.host

    storage = RadarStorage()
    wecom_aibot = WeComAIBotManager(storage=storage)
    notifier = Notifier(wecom_aibot=wecom_aibot)
    monitor = RadarMonitor(storage=storage, notifier=notifier)
    wecom_aibot.on_trigger_scan = monitor.trigger_scan_async

    if args.scan_once:
        res = monitor.run_scan()
        storage.checkpoint_for_snapshot()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("status") in ("ok", "already_running") else 1

    check_host = "127.0.0.1" if listen_host == "0.0.0.0" else listen_host
    url = f"http://{check_host}:{args.port}"
    if _is_port_open(check_host, args.port):
        print(f"[信息] {APP_TITLE} 已经在 {url} 运行中。")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    server = create_server(storage, monitor, notifier, host=listen_host, port=args.port)
    wecom_aibot.start()
    monitor.start_scheduler()

    tray_proc = None
    if args.tray:
        tray_proc = launch_tray_icon(port=args.port, server_pid=os.getpid())

    print(f"==================================================")
    print(f" {APP_TITLE} v{APP_VERSION} 已启动")
    print(f" 本机访问  : {url}")
    if listen_host == "0.0.0.0":
        print(f" 手机访问  : http://{_get_lan_ip()}:{args.port} (同一 Wi-Fi 下)")
    print(f" 数据目录  : {storage.db_path}")
    print(f" 按 Ctrl+C 停止监控服务")
    print(f"==================================================")

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n正在停止服务...")
    finally:
        wecom_aibot.stop()
        monitor.stop_scheduler()
        server.shutdown()
        server.server_close()
        if tray_proc and tray_proc.poll() is None:
            tray_proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
