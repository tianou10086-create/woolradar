"""本地 HTTP Web 控制台与 REST API 服务（纯标准库实现）。"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from config import APP_TITLE, APP_VERSION, DEFAULT_HOST, DEFAULT_PORT, WEB_DIR
from github_client import GitHubClient
from monitor import RadarMonitor
from notifier import Notifier
from storage import RadarStorage


def _mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}{'*' * (len(s) - 8)}{s[-4:]}"


class RadarHTTPServer(ThreadingHTTPServer):
    """绑定存储与调度器的线程化 HTTP 服务器。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        storage: RadarStorage,
        monitor: RadarMonitor,
        notifier: Notifier,
    ) -> None:
        self.storage = storage
        self.monitor = monitor
        self.notifier = notifier
        super().__init__(server_address, RadarRequestHandler)


class RadarRequestHandler(BaseHTTPRequestHandler):
    """处理静态页和 /api/* 请求。"""

    server: RadarHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # 避免控制台刷屏，仅保留错误输出
        return

    def _send_json(self, payload: Any, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, path: Path) -> None:
        if not path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "UI file not found")
            return
        content = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if length <= 0 or length > 1024 * 1024:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        storage = self.server.storage
        monitor = self.server.monitor

        if route in ("/", "/index.html"):
            self._send_html(WEB_DIR / "index.html")
            return

        if route == "/api/dashboard":
            stats = storage.get_stats()
            settings = storage.get_settings()
            next_in = max(0, int(monitor.next_scan_at - time.time())) if monitor.next_scan_at > 0 else 0
            aibot = getattr(self.server.notifier, "wecom_aibot", None)
            wecom_aibot_status = (
                aibot.get_status()
                if aibot
                else {"configured": False, "authenticated": False, "bound_chatid": ""}
            )
            has_wechat = any(
                bool(str(settings.get(k) or "").strip())
                for k in (
                    "webhook_pushplus_token",
                    "webhook_serverchan_key",
                    "webhook_wxpusher_app_token",
                    "webhook_wecom_url",
                )
            ) or bool(wecom_aibot_status.get("configured"))
            self._send_json(
                {
                    "app_title": APP_TITLE,
                    "app_version": APP_VERSION,
                    "is_scanning": monitor.is_scanning,
                    "next_scan_seconds": next_in,
                    "has_token": bool(str(settings.get("github_token") or "").strip()),
                    "has_wechat": has_wechat,
                    "wecom_aibot": wecom_aibot_status,
                    "stats": stats,
                }
            )
            return

        if route == "/api/repos":
            vendor = (qs.get("vendor", ["ALL"])[0] or "ALL").strip()
            view = (qs.get("view", ["big_wool"])[0] or "big_wool").strip()
            search = (qs.get("search", [""])[0] or "").strip()
            settings = storage.get_settings()
            threshold = int(settings.get("min_alert_score", 75))

            if view == "big_wool":
                items = storage.list_repos(vendor=vendor, min_score=threshold, search=search)
            elif view == "warnings":
                all_items = storage.list_repos(vendor=vendor, search=search, limit=200)
                items = [r for r in all_items if r["health_status"] in ("warning", "expired")]
            elif view == "watched":
                items = storage.list_repos(vendor=vendor, watched_only=True, search=search)
            elif view == "filtered":
                items = storage.list_repos(vendor=vendor, max_score=threshold - 1, search=search)
            elif view == "ignored":
                all_items = storage.list_repos(vendor=vendor, include_ignored=True, search=search, limit=200)
                items = [r for r in all_items if r["is_ignored"] == 1]
            else:
                items = storage.list_repos(vendor=vendor, search=search)
            self._send_json({"items": items, "threshold": threshold})
            return

        if route == "/api/alerts":
            items = storage.list_alerts(limit=100)
            self._send_json({"items": items})
            return

        if route == "/api/watch":
            self._send_json(
                {
                    "repos": storage.list_watch_repos(),
                    "authors": storage.list_watch_authors(),
                    "queries": storage.list_discovery_queries(),
                }
            )
            return

        if route == "/api/settings":
            s = dict(storage.get_settings())
            s["github_token_masked"] = _mask_secret(str(s.get("github_token") or ""))
            s["has_github_token"] = bool(str(s.get("github_token") or "").strip())
            s["github_token"] = ""  # 不回传明文 token
            s["wecom_aibot_secret_masked"] = _mask_secret(str(s.get("wecom_aibot_secret") or ""))
            s["has_wecom_aibot_secret"] = bool(str(s.get("wecom_aibot_secret") or "").strip())
            s["wecom_aibot_secret"] = ""
            aibot = getattr(self.server.notifier, "wecom_aibot", None)
            s["wecom_aibot_status"] = aibot.get_status() if aibot else {}
            self._send_json(s)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        body = self._read_json_body()
        storage = self.server.storage
        monitor = self.server.monitor

        if route == "/api/scan":
            started = monitor.trigger_scan_async()
            self._send_json({"started": started, "is_scanning": monitor.is_scanning})
            return

        if route == "/api/alerts/read":
            alert_id = body.get("id")
            storage.mark_alerts_read(int(alert_id) if alert_id is not None else None)
            self._send_json({"ok": True})
            return

        if route == "/api/repos/flag":
            full_name = str(body.get("full_name") or "").strip()
            field = str(body.get("field") or "").strip()
            value = bool(body.get("value", False))
            try:
                storage.set_repo_flag(full_name, field, value)
                self._send_json({"ok": True})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if route == "/api/watch/repo":
            action = str(body.get("action") or "add")
            full_name = str(body.get("full_name") or "").strip()
            try:
                if action == "remove":
                    storage.remove_watch_repo(full_name)
                else:
                    storage.upsert_watch_repo(
                        full_name=full_name,
                        vendor=str(body.get("vendor") or "Multi"),
                        note=str(body.get("note") or ""),
                        enabled=bool(body.get("enabled", True)),
                    )
                self._send_json({"ok": True, "repos": storage.list_watch_repos()})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if route == "/api/watch/author":
            action = str(body.get("action") or "add")
            username = str(body.get("username") or "").strip()
            try:
                if action == "remove":
                    storage.remove_watch_author(username)
                else:
                    storage.upsert_watch_author(
                        username=username,
                        note=str(body.get("note") or ""),
                        enabled=bool(body.get("enabled", True)),
                    )
                self._send_json({"ok": True, "authors": storage.list_watch_authors()})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if route == "/api/watch/query":
            qid = str(body.get("id") or "").strip()
            enabled = bool(body.get("enabled", True))
            storage.toggle_discovery_query(qid, enabled)
            self._send_json({"ok": True, "queries": storage.list_discovery_queries()})
            return

        if route == "/api/settings":
            patch = dict(body)
            # 若前端未修改 token 且传了空字符串且 clear_token 不为 true，保留旧 token
            if not patch.get("clear_token") and not str(patch.get("github_token") or "").strip():
                patch.pop("github_token", None)
            if not patch.get("clear_wecom_secret") and not str(patch.get("wecom_aibot_secret") or "").strip():
                patch.pop("wecom_aibot_secret", None)
            patch.pop("clear_token", None)
            patch.pop("clear_wecom_secret", None)
            reconn_wecom = "wecom_aibot_id" in patch or "wecom_aibot_secret" in patch
            updated = storage.update_settings(patch)
            aibot = getattr(self.server.notifier, "wecom_aibot", None)
            if reconn_wecom and aibot:
                aibot.reconnect()
            safe_resp = dict(updated)
            safe_resp["github_token_masked"] = _mask_secret(str(safe_resp.get("github_token") or ""))
            safe_resp["has_github_token"] = bool(str(safe_resp.get("github_token") or "").strip())
            safe_resp["github_token"] = ""
            safe_resp["wecom_aibot_secret_masked"] = _mask_secret(str(safe_resp.get("wecom_aibot_secret") or ""))
            safe_resp["has_wecom_aibot_secret"] = bool(str(safe_resp.get("wecom_aibot_secret") or "").strip())
            safe_resp["wecom_aibot_secret"] = ""
            self._send_json({"ok": True, "settings": safe_resp})
            return

        if route == "/api/test-notify":
            settings = storage.get_settings()
            res = self.server.notifier.dispatch(
                title="AI 大羊毛情报雷达 · 通知测试",
                summary="测试成功！以后发现 Gemini / GPT / Claude 大羊毛或失效预警时，将第一时间这样提醒您。",
                html_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}",
                settings=settings,
                allow_desktop=True,
            )
            self._send_json({"ok": True, "channels": res})
            return

        if route == "/api/test-token":
            token = str(body.get("token") or "").strip()
            if not token:
                token = str(storage.get_settings().get("github_token") or "").strip()
            client = GitHubClient(storage, token=token)
            try:
                rl = client.check_rate_limit()
                self._send_json({"ok": True, "rate_limit": rl})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")


def create_server(
    storage: RadarStorage,
    monitor: RadarMonitor,
    notifier: Notifier,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> RadarHTTPServer:
    return RadarHTTPServer((host, port), storage=storage, monitor=monitor, notifier=notifier)
