"""多渠道提醒引擎：Windows 原生桌面通知 + Telegram / Bark / 飞书 / 钉钉 / 企业微信 / Discord。"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.error
import urllib.request
from typing import Any
from xml.sax.saxutils import escape as xml_escape


def _encode_ps_script(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def send_windows_notification(
    title: str,
    message: str,
    url: str = "",
    sound: bool = True,
) -> tuple[bool, str]:
    """优先使用 PowerShell 5.1 WinRT Toast 弹窗；失败时自动降级为 WinForms 托盘气泡。"""
    if os.name != "nt":
        return False, "非 Windows 环境"

    safe_title = xml_escape(title[:80])
    safe_body = xml_escape(message[:220])
    audio_xml = "" if sound else '<audio silent="true"/>'

    ps_script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {{
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
    $xml = @"
<toast duration="long">
  <visual>
    <binding template="ToastGeneric">
      <text>{safe_title}</text>
      <text>{safe_body}</text>
    </binding>
  </visual>
  {audio_xml}
</toast>
"@
    $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
    $doc.LoadXml($xml)
    $toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
    $appId = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
    Write-Output "TOAST_OK"
}} catch {{
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $ni = New-Object System.Windows.Forms.NotifyIcon
        $ni.Icon = [System.Drawing.SystemIcons]::Information
        $ni.BalloonTipTitle = {json.dumps(title[:64])}
        $ni.BalloonTipText = {json.dumps(message[:200])}
        $ni.Visible = $true
        $ni.ShowBalloonTip(8000)
        Start-Sleep -Milliseconds 1500
        $ni.Dispose()
        Write-Output "BALLOON_OK"
    }} catch {{
        Write-Error $_.Exception.Message
        exit 1
    }}
}}
"""
    try:
        encoded = _encode_ps_script(ps_script)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=False,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        err = proc.stderr.decode("gbk", errors="replace").strip()
        if proc.returncode == 0:
            return True, out or "WIN_NOTIFY_OK"
        return False, err or f"exit={proc.returncode}"
    except Exception as exc:
        return False, str(exc)


def _post_json(
    url: str,
    payload: dict[str, Any],
    timeout: float = 10.0,
    ok_json_check: tuple[str, Any] | None = None,
) -> tuple[bool, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "AI-WoolRadar/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if ok_json_check and raw:
                try:
                    j = json.loads(raw)
                    field, expected = ok_json_check
                    if isinstance(j, dict) and field in j and j[field] != expected:
                        detail = j.get("msg") or j.get("errmsg") or j.get("message") or j.get("data") or raw[:120]
                        return False, f"code={j[field]}: {detail}"
                except json.JSONDecodeError:
                    pass
            return True, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:120]}"
    except Exception as exc:
        return False, str(exc)


class Notifier:
    """统一封装本地桌面通知与远程 Webhook / 企微长连接推送。"""

    def __init__(self, wecom_aibot: Any | None = None) -> None:
        self.wecom_aibot = wecom_aibot

    def dispatch(
        self,
        title: str,
        summary: str,
        html_url: str,
        settings: dict[str, Any],
        allow_desktop: bool = True,
    ) -> dict[str, str]:
        results: dict[str, str] = {}
        full_text = f"{title}\n{summary}\n{html_url}"

        if self.wecom_aibot is not None:
            bot_id = str(settings.get("wecom_aibot_id") or "").strip()
            bot_sec = str(settings.get("wecom_aibot_secret") or "").strip()
            if bot_id and bot_sec:
                ok, msg = self.wecom_aibot.send_proactive_markdown(
                    title=title, summary=summary, html_url=html_url
                )
                results["wecom_aibot"] = "ok" if ok else f"fail: {msg}"

        if allow_desktop and settings.get("notify_windows_toast", True):
            ok, msg = send_windows_notification(
                title=title,
                message=summary,
                url=html_url,
                sound=bool(settings.get("notify_sound", True)),
            )
            results["windows"] = "ok" if ok else f"fail: {msg}"

        tg_token = str(settings.get("webhook_telegram_token") or "").strip()
        tg_chat = str(settings.get("webhook_telegram_chat_id") or "").strip()
        if tg_token and tg_chat:
            ok, msg = _post_json(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                {"chat_id": tg_chat, "text": full_text, "disable_web_page_preview": False},
            )
            results["telegram"] = "ok" if ok else f"fail: {msg}"

        bark_url = str(settings.get("webhook_bark_url") or "").strip()
        if bark_url:
            endpoint = bark_url.rstrip("/")
            if not endpoint.endswith("/push"):
                # 支持用户直接粘贴 https://api.day.app/<key>
                parts = endpoint.split("/")
                if len(parts) >= 4 and parts[-1]:
                    key = parts[-1]
                    base = "/".join(parts[:-1])
                    ok, msg = _post_json(
                        f"{base}/push",
                        {
                            "device_key": key,
                            "title": title,
                            "body": summary,
                            "url": html_url,
                            "group": "AI-WoolRadar",
                        },
                    )
                else:
                    ok, msg = _post_json(endpoint, {"title": title, "body": summary, "url": html_url})
            else:
                ok, msg = _post_json(endpoint, {"title": title, "body": summary, "url": html_url})
            results["bark"] = "ok" if ok else f"fail: {msg}"

        pushplus_token = str(settings.get("webhook_pushplus_token") or "").strip()
        if pushplus_token:
            md_content = (
                f"### {title}\n\n"
                f"{summary}\n\n"
                f"---\n"
                f"👉 **[点此直达 GitHub 查看教程/抄作业]({html_url})**"
            )
            ok, msg = _post_json(
                "https://www.pushplus.plus/send",
                {
                    "token": pushplus_token,
                    "title": title[:80],
                    "content": md_content,
                    "template": "markdown",
                },
                ok_json_check=("code", 200),
            )
            results["pushplus"] = "ok" if ok else f"fail: {msg}"

        sckey = str(settings.get("webhook_serverchan_key") or "").strip()
        if sckey:
            desp = f"### {title}\n\n{summary}\n\n[👉 点击直达 GitHub 页面]({html_url})"
            ok, msg = _post_json(
                f"https://sctapi.ftqq.com/{sckey}.send",
                {"title": title[:32], "desp": desp},
                ok_json_check=("code", 0),
            )
            results["serverchan"] = "ok" if ok else f"fail: {msg}"

        wxp_token = str(settings.get("webhook_wxpusher_app_token") or "").strip()
        wxp_uid = str(settings.get("webhook_wxpusher_uid") or "").strip()
        if wxp_token and wxp_uid:
            uids = [u.strip() for u in wxp_uid.replace("，", ",").split(",") if u.strip()]
            ok, msg = _post_json(
                "https://wxpusher.zjiecode.com/api/send/message",
                {
                    "appToken": wxp_token,
                    "content": f"### {title}\n\n{summary}\n\n[点击查看 GitHub]({html_url})",
                    "summary": title[:95],
                    "contentType": 3,
                    "uids": uids,
                    "url": html_url,
                },
                ok_json_check=("code", 1000),
            )
            results["wxpusher"] = "ok" if ok else f"fail: {msg}"

        feishu_url = str(settings.get("webhook_feishu_url") or "").strip()
        if feishu_url:
            ok, msg = _post_json(
                feishu_url,
                {"msg_type": "text", "content": {"text": full_text}},
                ok_json_check=("code", 0),
            )
            results["feishu"] = "ok" if ok else f"fail: {msg}"

        ding_url = str(settings.get("webhook_dingtalk_url") or "").strip()
        if ding_url:
            ok, msg = _post_json(
                ding_url,
                {
                    "msgtype": "markdown",
                    "markdown": {
                        "title": title,
                        "text": f"### {title}\n\n{summary}\n\n[直达仓库]({html_url})",
                    },
                },
                ok_json_check=("errcode", 0),
            )
            results["dingtalk"] = "ok" if ok else f"fail: {msg}"

        wecom_url = str(settings.get("webhook_wecom_url") or "").strip()
        if wecom_url:
            ok, msg = _post_json(
                wecom_url,
                {
                    "msgtype": "markdown",
                    "markdown": {"content": f"**{title}**\n>{summary}\n[点击查看详情]({html_url})"},
                },
                ok_json_check=("errcode", 0),
            )
            results["wecom"] = "ok" if ok else f"fail: {msg}"

        discord_url = str(settings.get("webhook_discord_url") or "").strip()
        if discord_url:
            ok, msg = _post_json(discord_url, {"content": f"**{title}**\n{summary}\n{html_url}"})
            results["discord"] = "ok" if ok else f"fail: {msg}"

        custom_url = str(settings.get("webhook_custom_url") or "").strip()
        if custom_url:
            ok, msg = _post_json(
                custom_url,
                {"title": title, "summary": summary, "url": html_url, "source": "AI-WoolRadar"},
            )
            results["custom"] = "ok" if ok else f"fail: {msg}"

        return results
