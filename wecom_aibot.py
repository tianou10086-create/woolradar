"""企业微信智能机器人（API 长连接模式）纯标准库 WebSocket 客户端。

协议地址: wss://openws.work.weixin.qq.com
支持:
- aibot_subscribe 认证与 28s ping 保活 + 指数退避断线重连
- aibot_msg_callback 接收单聊/群聊消息，自动捕获并保存用户 chatid/userid
- aibot_respond_msg 回复用户查询指令（最新/扫描/帮助）
- aibot_send_msg 主动向已绑定的企微私聊/群聊推送大羊毛与避坑预警
"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import uuid
from typing import Any, Callable


WECOM_WS_HOST = "openws.work.weixin.qq.com"
WECOM_WS_PORT = 443
WECOM_WS_PATH = "/"


class MinimalWebSocketClient:
    """纯 Python 标准库实现的 RFC 6455 TLS WebSocket 客户端（仅客户端所需帧）。"""

    def __init__(self, host: str = WECOM_WS_HOST, port: int = WECOM_WS_PORT, path: str = WECOM_WS_PATH) -> None:
        self.host = host
        self.port = port
        self.path = path
        self._sock: ssl.SSLSocket | None = None
        self._send_lock = threading.Lock()
        self._recv_buf = bytearray()

    def connect(self, timeout: float = 15.0) -> None:
        raw = socket.create_connection((self.host, self.port), timeout=timeout)
        ctx = ssl.create_default_context()
        self._sock = ctx.wrap_socket(raw, server_hostname=self.host)
        self._sock.settimeout(timeout)

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "User-Agent: AI-WoolRadar/1.0\r\n\r\n"
        )
        self._sock.sendall(req.encode("ascii"))

        header_bytes = bytearray()
        while b"\r\n\r\n" not in header_bytes:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket 握手连接意外关闭")
            header_bytes.extend(chunk)
            if len(header_bytes) > 65536:
                raise ConnectionError("WebSocket 握手响应头过大")

        sep_idx = header_bytes.index(b"\r\n\r\n") + 4
        head_text = header_bytes[:sep_idx].decode("utf-8", errors="replace")
        self._recv_buf = bytearray(header_bytes[sep_idx:])

        status_line = head_text.splitlines()[0] if head_text else ""
        if "101" not in status_line:
            raise ConnectionError(f"WebSocket 握手失败: {status_line}")

        # 握手成功后进入持久读等待，使用较长读取超时以兼容心跳周期
        self._sock.settimeout(65.0)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if not self._sock:
            raise ConnectionError("WebSocket 未连接")
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))

        mask_key = os.urandom(4)
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        with self._send_lock:
            self._sock.sendall(bytes(header) + masked)

    def send_json(self, obj: dict[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_frame(0x01, raw)

    def _read_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._recv_buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._recv_buf)))
            if not chunk:
                raise EOFError("WebSocket 连接已关闭")
            self._recv_buf.extend(chunk)
        out = bytes(self._recv_buf[:n])
        del self._recv_buf[:n]
        return out

    def recv_json(self) -> dict[str, Any] | None:
        """读取下一条完整文本帧并解析为 JSON；遇到 ping 自动回 pong。"""
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._read_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F

            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]

            mask_key = self._read_exact(4) if masked else b""
            payload = self._read_exact(length) if length > 0 else b""
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

            if opcode == 0x08:  # Close
                raise EOFError("服务端发送 Close 帧")
            if opcode == 0x09:  # Ping -> Pong
                self._send_frame(0x0A, payload)
                continue
            if opcode == 0x0A:  # Pong
                continue
            if opcode in (0x01, 0x00):
                fragments.append(payload)
                if fin:
                    text = b"".join(fragments).decode("utf-8", errors="replace")
                    return json.loads(text) if text.strip() else None

    def close(self) -> None:
        sock = self._sock
        self._sock = None
        if sock:
            try:
                sock.close()
            except Exception:
                pass


class WeComAIBotManager:
    """管理企业微信智能机器人长连接生命周期、消息交互与主动推送。"""

    def __init__(
        self,
        storage: Any,
        on_trigger_scan: Callable[[], bool] | None = None,
        ws_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.storage = storage
        self.on_trigger_scan = on_trigger_scan
        self._ws_factory = ws_factory or MinimalWebSocketClient
        self._ws: MinimalWebSocketClient | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending_lock = threading.Lock()
        self._pending_reqs: dict[str, tuple[threading.Event, dict[str, Any]]] = {}

        self.is_connected = False
        self.is_authenticated = False
        self.last_error = ""
        self.last_connected_at = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="WeComAIBotWS", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._ws:
            self._ws.close()

    def reconnect(self) -> None:
        """配置变化时主动关闭当前长连接触发重连。"""
        if self._ws:
            self._ws.close()
        if not self._thread or not self._thread.is_alive():
            self.start()

    def get_status(self) -> dict[str, Any]:
        settings = self.storage.get_settings()
        return {
            "configured": bool(
                str(settings.get("wecom_aibot_id") or "").strip()
                and str(settings.get("wecom_aibot_secret") or "").strip()
            ),
            "connected": self.is_connected,
            "authenticated": self.is_authenticated,
            "bound_chatid": str(settings.get("wecom_aibot_chatid") or "").strip(),
            "bound_group_chatid": str(settings.get("wecom_aibot_group_chatid") or "").strip(),
            "push_mode": str(settings.get("wecom_aibot_push_mode") or "group_first"),
            "bound_chattype": int(settings.get("wecom_aibot_chattype") or 1),
            "last_error": self.last_error,
            "last_connected_at": self.last_connected_at,
        }

    def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            settings = self.storage.get_settings()
            bot_id = str(settings.get("wecom_aibot_id") or "").strip()
            secret = str(settings.get("wecom_aibot_secret") or "").strip()
            if not bot_id or not secret:
                self.is_connected = False
                self.is_authenticated = False
                self._stop_event.wait(timeout=3.0)
                continue

            ws = MinimalWebSocketClient()
            self._ws = ws
            try:
                ws.connect(timeout=15.0)
                self.is_connected = True
                self.last_error = ""

                # 发送订阅认证帧（与官方 @wecom/aibot-node-sdk 一致）
                sub_req = f"aibot_subscribe_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
                ws.send_json(
                    {
                        "cmd": "aibot_subscribe",
                        "headers": {"req_id": sub_req},
                        "body": {"bot_id": bot_id, "secret": secret},
                    }
                )
                auth_resp = ws.recv_json()
                if not auth_resp or int(auth_resp.get("errcode", -1)) != 0:
                    raise RuntimeError(f"企微认证失败: {auth_resp}")

                self.is_authenticated = True
                self.last_connected_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                backoff = 2.0

                # 启动心跳线程
                hb_stop = threading.Event()
                hb_thread = threading.Thread(
                    target=self._heartbeat_loop, args=(ws, hb_stop), daemon=True
                )
                hb_thread.start()

                try:
                    while not self._stop_event.is_set():
                        frame = ws.recv_json()
                        if not frame:
                            continue
                        self._handle_frame(ws, frame)
                finally:
                    hb_stop.set()
            except Exception as exc:
                self.is_connected = False
                self.is_authenticated = False
                self.last_error = str(exc)
            finally:
                ws.close()
                self._ws = None

            if not self._stop_event.is_set():
                self._stop_event.wait(timeout=backoff)
                backoff = min(30.0, backoff * 1.8)

    def _heartbeat_loop(self, ws: MinimalWebSocketClient, hb_stop: threading.Event) -> None:
        while not hb_stop.is_set() and not self._stop_event.is_set():
            hb_stop.wait(timeout=28.0)
            if hb_stop.is_set() or self._stop_event.is_set():
                break
            try:
                ws.send_json(
                    {
                        "cmd": "ping",
                        "headers": {"req_id": f"ping_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"},
                    }
                )
            except Exception:
                ws.close()
                break

    def _handle_frame(self, ws: MinimalWebSocketClient, frame: dict[str, Any]) -> None:
        cmd = str(frame.get("cmd") or "")
        headers = frame.get("headers") or {}
        req_id = str(headers.get("req_id") or "")

        # 1. 处理主动请求回执
        if req_id:
            with self._pending_lock:
                entry = self._pending_reqs.get(req_id)
            if entry:
                ev, box = entry
                box.update(frame)
                ev.set()

        # 2. 处理用户消息回调（分别保存私聊 userid 与群聊 group_chatid + 互动指令响应）
        if cmd == "aibot_msg_callback":
            body = frame.get("body") or {}
            chattype_str = str(body.get("chattype") or "single")
            chat_type = 2 if chattype_str == "group" else 1
            from_info = body.get("from") or {}
            userid = str(from_info.get("userid") or "")
            chatid = str(body.get("chatid") or userid or "").strip()
            if chat_type == 1 and userid:
                chatid = userid

            if chatid:
                settings = self.storage.get_settings()
                patch: dict[str, Any] = {}
                if chat_type == 2:
                    if str(settings.get("wecom_aibot_group_chatid") or "") != chatid:
                        patch["wecom_aibot_group_chatid"] = chatid
                    patch["wecom_aibot_chattype"] = 2
                else:
                    if str(settings.get("wecom_aibot_chatid") or "") != chatid:
                        patch["wecom_aibot_chatid"] = chatid
                    if not str(settings.get("wecom_aibot_group_chatid") or "").strip():
                        patch["wecom_aibot_chattype"] = 1
                if patch:
                    self.storage.update_settings(patch)

            text = str((body.get("text") or {}).get("content") or "").strip()
            reply = self._build_interactive_reply(text, chatid=chatid, is_group=(chat_type == 2))
            if req_id and chatid and reply:
                try:
                    ws.send_json(
                        {
                            "cmd": "aibot_respond_msg",
                            "headers": {"req_id": req_id},
                            "body": {
                                "msgtype": "stream",
                                "stream": {
                                    "id": f"st_{uuid.uuid4().hex[:10]}",
                                    "finish": True,
                                    "content": reply,
                                },
                            },
                        }
                    )
                except Exception:
                    pass

    def _build_interactive_reply(self, user_text: str, chatid: str, is_group: bool = False) -> str:
        low = user_text.lower()
        if any(k in low for k in ("扫描", "刷新", "scan")):
            if self.on_trigger_scan:
                started = self.on_trigger_scan()
                return (
                    "🔍 **已触发一次全网与盯盘扫描**！\n如有新的硬核大羊毛（白嫖 / 1折）或拉闸预警，将立即主动推送。"
                    if started
                    else "⏳ 当前正在扫描中，请稍候片刻即可查看结果。"
                )
        if any(k in low for k in ("最新", "羊毛", "精选", "list", "top")):
            settings = self.storage.get_settings()
            threshold = int(settings.get("min_alert_score", 75))
            items = self.storage.list_repos(min_score=threshold, limit=20)
            if not items:
                return "📭 暂无 ≥75 分低成本/白嫖记录，可 @我 发【扫描】立即查一次。"
            from scorer import classify_cost_tier, generate_plain_summary

            # 严格排序：0元白嫖在前，一折低成本殿后
            items.sort(
                key=lambda r: (1 if classify_cost_tier(r)[0] == "free" else 0, r["score"], r["stars"]),
                reverse=True,
            )
            lines = [f"📌 **精选清单（白嫖优先 · 一折殿后）**："]
            for idx, r in enumerate(items[:6], 1):
                h_icon = "🔴" if r["health_status"] == "expired" else ("🟡" if r["health_status"] == "warning" else "🟢")
                brief = generate_plain_summary(r).splitlines()[0]
                lines.append(f"{idx}. {h_icon} [{r['full_name']}]({r['html_url']})（{r['vendor']}·{r['score']}分）\n   {brief}")
            return "\n".join(lines)

        target_label = "本企微群" if is_group else "当前企微私聊"
        return (
            f"✅ 已绑定**{target_label}**（白嫖优先、低成本一折在后、七五折已过滤）。\n"
            "发 **【最新】** 看清单，发 **【扫描】** 立即扫一遍。"
        )

    def send_proactive_markdown(self, title: str, summary: str, html_url: str, timeout: float = 8.0) -> tuple[bool, str]:
        settings = self.storage.get_settings()
        bot_id = str(settings.get("wecom_aibot_id") or "").strip()
        secret = str(settings.get("wecom_aibot_secret") or "").strip()
        single_id = str(settings.get("wecom_aibot_chatid") or "").strip()
        group_id = str(settings.get("wecom_aibot_group_chatid") or "").strip()
        push_mode = str(settings.get("wecom_aibot_push_mode") or "group_first")

        if not bot_id or not secret:
            return False, "未配置 BotID/Secret"

        targets: list[str] = []
        if push_mode == "both":
            if group_id:
                targets.append(group_id)
            if single_id and single_id not in targets:
                targets.append(single_id)
        elif push_mode == "single":
            if single_id:
                targets.append(single_id)
            elif group_id:
                targets.append(group_id)
        else:  # group_first
            if group_id:
                targets.append(group_id)
            elif single_id:
                targets.append(single_id)

        if not targets:
            return False, "请先在企业微信群里 @机器人 发一条消息（或私聊发 hi）激活推送会话"

        is_local_panel = not html_url or html_url.startswith(("http://127.0.0.1", "http://localhost"))
        if is_local_panel and not (self._thread and self._thread.is_alive()):
            md_content = f"**{title}**\n{summary}"
        else:
            md_content = f"**{title}**\n{summary}\n[👉 点此直达]({html_url})"

        # 若当前长驻后台线程未启动（如 GitHub Actions --scan-once 云端模式），自动使用一次性短连接建连发送
        if not self._ws or not self.is_authenticated:
            if self._thread and self._thread.is_alive():
                return False, f"企微长连接尚未就绪 ({self.last_error or '连接中'})"
            return self._send_oneshot(bot_id=bot_id, secret=secret, targets=targets, md_content=md_content, timeout=timeout)

        errors: list[str] = []
        ok_count = 0

        for cid in targets:
            req_id = f"aibot_send_msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            ev = threading.Event()
            box: dict[str, Any] = {}
            with self._pending_lock:
                self._pending_reqs[req_id] = (ev, box)
            try:
                self._ws.send_json(
                    {
                        "cmd": "aibot_send_msg",
                        "headers": {"req_id": req_id},
                        "body": {
                            "chatid": cid,
                            "msgtype": "markdown",
                            "markdown": {"content": md_content},
                        },
                    }
                )
                if not ev.wait(timeout=timeout):
                    errors.append(f"{cid}: 超时")
                    continue
                errcode = int(box.get("errcode", -1))
                if errcode == 0:
                    ok_count += 1
                else:
                    errors.append(f"{cid}: errcode={errcode} {box.get('errmsg', '')}")
            except Exception as exc:
                errors.append(f"{cid}: {exc}")
            finally:
                with self._pending_lock:
                    self._pending_reqs.pop(req_id, None)

        if ok_count > 0:
            return True, "ok"
        return False, "; ".join(errors)

    def _send_oneshot(
        self,
        bot_id: str,
        secret: str,
        targets: list[str],
        md_content: str,
        timeout: float = 10.0,
    ) -> tuple[bool, str]:
        """无后台长连接线程时（如云端单次巡检脚本），建立临时短连接鉴权并发送消息。"""
        ws = self._ws_factory()
        try:
            ws.connect(timeout=max(timeout, 12.0))
            sub_req = f"aibot_subscribe_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            ws.send_json(
                {
                    "cmd": "aibot_subscribe",
                    "headers": {"req_id": sub_req},
                    "body": {"bot_id": bot_id, "secret": secret},
                }
            )
            auth_resp: dict[str, Any] | None = None
            for _ in range(10):
                frame = ws.recv_json()
                if not frame:
                    continue
                if (frame.get("headers") or {}).get("req_id") == sub_req or "errcode" in frame:
                    auth_resp = frame
                    break
            if not auth_resp or int(auth_resp.get("errcode", -1)) != 0:
                return False, f"企微短连接鉴权失败: {auth_resp}"

            ok_count = 0
            errors: list[str] = []
            for cid in targets:
                req_id = f"aibot_send_msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
                ws.send_json(
                    {
                        "cmd": "aibot_send_msg",
                        "headers": {"req_id": req_id},
                        "body": {
                            "chatid": cid,
                            "msgtype": "markdown",
                            "markdown": {"content": md_content},
                        },
                    }
                )
                resp: dict[str, Any] | None = None
                for _ in range(10):
                    frame = ws.recv_json()
                    if not frame:
                        continue
                    if (frame.get("headers") or {}).get("req_id") == req_id or "errcode" in frame:
                        resp = frame
                        break
                if resp and int(resp.get("errcode", -1)) == 0:
                    ok_count += 1
                else:
                    errors.append(f"{cid}: {resp}")
            if ok_count > 0:
                return True, "ok"
            return False, "; ".join(errors) or "企微短连接发送失败"
        except Exception as exc:
            return False, str(exc)
        finally:
            ws.close()
