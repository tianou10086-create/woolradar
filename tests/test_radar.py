"""AI WoolRadar 自动化单元测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from github_client import GitHubClient  # noqa: E402
from monitor import RadarMonitor  # noqa: E402
from scorer import classify_cost_tier, evaluate_repo, generate_plain_summary  # noqa: E402
from storage import RadarStorage  # noqa: E402
from web_server import create_server  # noqa: E402


class DummyNotifier:
    """测试用的空通知器，记录派发次数而不弹窗。"""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def dispatch(self, title: str, summary: str, html_url: str, settings: dict, allow_desktop: bool = True) -> dict:
        self.sent.append({"title": title, "summary": summary, "html_url": html_url, "allow_desktop": allow_desktop})
        return {"windows": "ok"} if allow_desktop else {}


class TestScorerAndFilter(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 11, 26, 0, 0, 0, tzinfo=timezone.utc)

    def test_big_wool_scores_high_and_detects_outage(self) -> None:
        meta = {
            "full_name": "crhywun/g1-acq",
            "description": "Google One AI Ultra 20TB 30TB 75p & 2TB 12months 90p SKU tool",
            "stargazers_count": 1166,
            "created_at": "2026-11-22T10:53:17Z",
            "pushed_at": "2026-11-25T15:21:01Z",
            "archived": False,
        }
        rel = {
            "tag_name": "v7.9.0",
            "name": "v7.9.0",
            "published_at": "2026-11-25T15:21:51Z",
            "body": "用户反馈 Ultra 免费试用与一折已失效，当前默认已调整为三个月 75p",
        }
        issues = [
            {"number": 7, "title": "使用 V7.9 订阅时显示交易未完成，没有唤起支付"},
            {"number": 6, "title": "v7.7 一折改写成功但提示交易未完成，优惠是否已失效？"},
        ]
        res = evaluate_repo(meta, release=rel, issues=issues, is_watched=True, vendor_hint="Gemini", now=self.now)
        self.assertEqual(res.vendor, "Gemini")
        self.assertGreaterEqual(res.score, 80)
        self.assertEqual(res.tier, "S")
        self.assertEqual(res.health_status, "warning")
        self.assertIn("失效", res.health_reason)

    def test_weak_75_discount_is_rejected(self) -> None:
        """七五折 / 75p(2.5折) / 五折等未达白嫖或一折强度的普通折扣必须被过滤。"""
        meta = {
            "full_name": "someone/gemini-75-discount",
            "description": "Google One Gemini Pro 75折 / 75p 2.5折 优惠脚本",
            "stargazers_count": 180,
            "created_at": "2026-11-24T00:00:00Z",
            "pushed_at": "2026-11-25T10:00:00Z",
        }
        res = evaluate_repo(meta, is_watched=False, now=self.now)
        self.assertEqual(res.vendor, "Gemini")
        self.assertLess(res.score, 75)
        self.assertTrue(any("力度不足" in r for r in res.reasons))

    def test_nuclear_free_18m_scores_s_tier(self) -> None:
        """18个月免费 / 1折 90p 类硬核大羊毛必须进入 S 级。"""
        meta = {
            "full_name": "Dgkncn/g1-acq-plus",
            "description": "Google One Pro 18months_eft 0元免费试用与 Ultra 1个月免费 / 90p 一折",
            "stargazers_count": 105,
            "created_at": "2026-11-25T02:00:00Z",
            "pushed_at": "2026-11-25T15:00:00Z",
        }
        res = evaluate_repo(meta, is_watched=True, vendor_hint="Gemini", now=self.now)
        self.assertEqual(res.tier, "S")
        self.assertGreaterEqual(res.score, 90)

    def test_plain_summary_explains_g1_acq_in_chinese(self) -> None:
        summary = generate_plain_summary(
            {
                "full_name": "Dgkncn/g1-acq-plus",
                "vendor": "Gemini",
                "description": "Google One (iOS Shadowrocket) 18months_eft 免费试用 SKU",
                "health_status": "active",
            }
        )
        self.assertIn("0元白嫖", summary)
        self.assertIn("Gemini", summary)
        self.assertLessEqual(len(summary.splitlines()), 3)

    def test_free_outranks_one_fold_and_marks_non_free(self) -> None:
        """白嫖项目分数严格高于同等热度的纯一折付费项目，且一折项目明确标注非0元白嫖。"""
        base = {
            "stargazers_count": 200,
            "created_at": "2026-11-24T00:00:00Z",
            "pushed_at": "2026-11-25T15:00:00Z",
        }
        free_repo = dict(base, full_name="a/gemini-free-12m", description="Gemini Pro 12months_eft $0 免费")
        one_fold_repo = dict(base, full_name="b/gemini-1fold-90p", description="Gemini Pro 90p 1折优惠")
        r_free = evaluate_repo(free_repo, now=self.now)
        r_fold = evaluate_repo(one_fold_repo, now=self.now)
        self.assertGreater(r_free.score, r_fold.score)
        cost_key, _ = classify_cost_tier(one_fold_repo)
        self.assertEqual(cost_key, "low_cost")
        s_fold = generate_plain_summary({"vendor": "Gemini", **one_fold_repo})
        self.assertIn("低成本·一折", s_fold)
        self.assertIn("非0元白嫖", s_fold)

    def test_small_fry_is_filtered_out(self) -> None:
        meta = {
            "full_name": "someuser/gpt-mini-coupon",
            "description": "Get 5% off or 3 days trial for ChatGPT boilerplate starter kit",
            "stargazers_count": 12,
            "created_at": "2026-08-01T00:00:00Z",
            "pushed_at": "2026-09-01T00:00:00Z",
        }
        res = evaluate_repo(meta, is_watched=False, now=self.now)
        self.assertEqual(res.vendor, "GPT")
        self.assertLess(res.score, 45)
        self.assertEqual(res.tier, "FILTERED")

    def test_free_runners_testing_tool_not_mistaken_as_ai_wool(self) -> None:
        """类似于 'on GitHub free runners: Claude Code agents' 的测试框架不应误报进 75 分以上。"""
        meta = {
            "full_name": "pierridotite/mobile-agent-testers",
            "description": "20 AI testers on 20 different phones, in parallel, on GitHub's free runners: Claude Code agents on iOS Simulators",
            "stargazers_count": 2230,
            "created_at": "2026-11-16T19:11:44Z",
            "pushed_at": "2026-11-25T18:40:54Z",
        }
        res = evaluate_repo(meta, is_watched=False, now=self.now)
        self.assertLess(res.score, 75)

    def test_compliance_blocked_terms(self) -> None:
        meta = {
            "full_name": "evil/sheerid-bypass-tool",
            "description": "Auto bypass student verification for Gemini",
            "stargazers_count": 500,
            "created_at": "2026-11-24T00:00:00Z",
            "pushed_at": "2026-11-25T00:00:00Z",
        }
        res = evaluate_repo(meta, now=self.now)
        self.assertTrue(res.is_blocked)
        self.assertEqual(res.tier, "FILTERED")

    def test_non_ai_repo_out_of_scope(self) -> None:
        meta = {
            "full_name": "foo/free-pizza-coupon",
            "description": "100% off pizza promo",
            "stargazers_count": 900,
            "created_at": "2026-11-25T00:00:00Z",
            "pushed_at": "2026-11-25T00:00:00Z",
        }
        res = evaluate_repo(meta, now=self.now)
        self.assertTrue(res.out_of_scope)


class TestStorageAndMonitorAlerts(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.storage = RadarStorage(db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_watch_repo_url_normalization_and_alert_dedupe(self) -> None:
        self.storage.upsert_watch_repo("https://github.com/testowner/claude-free-grant#readme", vendor="Claude")
        repos = self.storage.list_watch_repos()
        names = [r["full_name"] for r in repos]
        self.assertIn("testowner/claude-free-grant", names)

        notifier = DummyNotifier()
        monitor = RadarMonitor(self.storage, notifier=notifier)

        curr = {
            "full_name": "testowner/claude-free-grant",
            "score": 85,
            "tier": "S",
            "vendor": "Claude",
            "health_status": "active",
            "health_reason": "暂无集中失效/拉闸报告",
            "stars": 150,
            "star_delta": 0,
            "latest_release_tag": "v2.0.0",
            "latest_release_name": "Claude $500 Grant",
            "latest_release_url": "https://github.com/testowner/claude-free-grant/releases/tag/v2.0.0",
            "html_url": "https://github.com/testowner/claude-free-grant",
            "description": "Claude startup credit guide",
            "readme_excerpt": "",
            "is_watched": True,
            "score_reasons": ["+28 超长免费/一折级大羊毛"],
        }
        alerts = monitor._detect_alerts(None, curr, threshold=75, notify_outage=True)
        self.assertEqual(len(alerts), 2)  # new_release + new_big_wool
        created = self.storage.create_alert(alerts[0], channels=["windows"])
        self.assertIsNotNone(created)
        # 重复 dedupe_key 不可再创建
        dup = self.storage.create_alert(alerts[0], channels=["windows"])
        self.assertIsNone(dup)

    def test_downgrade_release_skips_celebration_alert(self) -> None:
        """如果新版本只是通告“免费与一折已失效，退回75p(2.5折)”，只触发避坑预警，不发新大羊毛喜报。"""
        notifier = DummyNotifier()
        monitor = RadarMonitor(self.storage, notifier=notifier)
        curr = {
            "full_name": "crhywun/g1-acq",
            "score": 88,
            "tier": "S",
            "vendor": "Gemini",
            "health_status": "warning",
            "health_reason": "Release 通告: 用户反馈 Ultra 免费试用与一折已失效，当前默认已调整为三个月 75p",
            "stars": 1166,
            "star_delta": 0,
            "latest_release_tag": "v7.8.0",
            "latest_release_name": "v7.8.0 · Ultra 固定三个月 75p",
            "latest_release_url": "https://github.com/crhywun/g1-acq/releases/tag/v7.8.0",
            "latest_release_body": "用户反馈 Ultra 免费试用与一折已失效，当前默认已调整为三个月 75p（2.5折）。",
            "html_url": "https://github.com/crhywun/g1-acq",
            "description": "g1-acq",
            "readme_excerpt": "",
            "is_watched": True,
            "score_reasons": ["+22 现象级焚决"],
        }
        prev = dict(curr)
        prev["latest_release_tag"] = "v7.7.0"
        prev["health_status"] = "active"
        prev["health_reason"] = "暂无集中失效/拉闸报告"
        alerts = monitor._detect_alerts(prev, curr, threshold=75, notify_outage=True)
        event_types = [a["event_type"] for a in alerts]
        self.assertNotIn("new_release", event_types)
        self.assertIn("outage_warning", event_types)

    def test_rate_limit_split_core_and_search(self) -> None:
        client = GitHubClient(self.storage)
        client._update_rate_headers({"X-RateLimit-Remaining": "55", "X-RateLimit-Limit": "60"}, "https://api.github.com/repos/a/b")
        client._update_rate_headers({"X-RateLimit-Remaining": "2", "X-RateLimit-Limit": "10"}, "https://api.github.com/search/repositories?q=test")
        self.assertEqual(client.rate_remaining, 55)
        self.assertEqual(client.rate_limit, 60)
        self.assertEqual(client.search_remaining, 2)
        self.assertEqual(client.search_limit, 10)

    def test_env_override_settings_for_cloud_or_mobile(self) -> None:
        import os

        old_pp = os.environ.get("WOOLRADAR_PUSHPLUS_TOKEN")
        old_ms = os.environ.get("WOOLRADAR_MIN_SCORE")
        try:
            os.environ["WOOLRADAR_PUSHPLUS_TOKEN"] = "pp_test_token_123"
            os.environ["WOOLRADAR_MIN_SCORE"] = "75"
            s = self.storage.get_settings()
            self.assertEqual(s["webhook_pushplus_token"], "pp_test_token_123")
            self.assertEqual(s["min_alert_score"], 75)
        finally:
            if old_pp is None:
                os.environ.pop("WOOLRADAR_PUSHPLUS_TOKEN", None)
            else:
                os.environ["WOOLRADAR_PUSHPLUS_TOKEN"] = old_pp
            if old_ms is None:
                os.environ.pop("WOOLRADAR_MIN_SCORE", None)
            else:
                os.environ["WOOLRADAR_MIN_SCORE"] = old_ms

    def test_http_api_endpoints(self) -> None:
        notifier = DummyNotifier()
        monitor = RadarMonitor(self.storage, notifier=notifier)
        server = create_server(self.storage, monitor, notifier, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/dashboard", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                dash = json.loads(resp.read().decode("utf-8"))
                self.assertIn("stats", dash)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/test-notify",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(len(notifier.sent), 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_wechat_channels_dispatch_payloads(self) -> None:
        from unittest.mock import patch
        from notifier import Notifier

        captured: list[tuple[str, dict]] = []

        def fake_post(url: str, payload: dict, timeout: float = 10.0, ok_json_check=None) -> tuple[bool, str]:
            captured.append((url, payload, ok_json_check))
            return True, "HTTP 200"

        n = Notifier()
        settings = {
            "notify_windows_toast": False,
            "webhook_pushplus_token": "pp_tok",
            "webhook_serverchan_key": "sct_key",
            "webhook_wxpusher_app_token": "AT_123",
            "webhook_wxpusher_uid": "UID_A, UID_B",
        }
        with patch("notifier._post_json", side_effect=fake_post):
            res = n.dispatch(
                title="🔥 测试硬核大羊毛",
                summary="Pro 18个月 0元白嫖",
                html_url="https://github.com/Dgkncn/g1-acq-plus",
                settings=settings,
                allow_desktop=False,
            )
        self.assertEqual(res["pushplus"], "ok")
        self.assertEqual(res["serverchan"], "ok")
        self.assertEqual(res["wxpusher"], "ok")
        self.assertEqual(len(captured), 3)
        self.assertIn("pushplus.plus", captured[0][0])
        self.assertIn("sctapi.ftqq.com/sct_key.send", captured[1][0])
        self.assertEqual(captured[2][1]["uids"], ["UID_A", "UID_B"])

    def test_post_json_detects_business_error_code(self) -> None:
        from io import BytesIO
        from unittest.mock import patch
        from notifier import _post_json

        class FakeResp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return b'{"code":905,"msg":"\xe6\x9c\xaa\xe5\xae\x9e\xe5\x90\x8d"}'

        with patch("urllib.request.urlopen", return_value=FakeResp()):
            ok, msg = _post_json("https://www.pushplus.plus/send", {"token": "x"}, ok_json_check=("code", 200))
        self.assertFalse(ok)
        self.assertIn("905", msg)

    def test_wecom_aibot_binds_chatid_and_builds_reply(self) -> None:
        from wecom_aibot import WeComAIBotManager

        sent_frames: list[dict] = []

        class FakeWS:
            def send_json(self, obj: dict) -> None:
                sent_frames.append(obj)

        mgr = WeComAIBotManager(storage=self.storage)
        mgr._handle_frame(
            FakeWS(),
            {
                "cmd": "aibot_msg_callback",
                "headers": {"req_id": "req_1"},
                "body": {
                    "chattype": "single",
                    "chatid": "u_pop",
                    "from": {"userid": "u_pop"},
                    "msgtype": "text",
                    "text": {"content": "hi"},
                },
            },
        )
        s = self.storage.get_settings()
        self.assertEqual(s["wecom_aibot_chatid"], "u_pop")
        self.assertEqual(s["wecom_aibot_chattype"], 1)
        self.assertEqual(len(sent_frames), 1)
        self.assertEqual(sent_frames[0]["cmd"], "aibot_respond_msg")
        self.assertIn("绑定", sent_frames[0]["body"]["stream"]["content"])

        # 再模拟在群里 @机器人 绑定群聊后，即便后续私聊发消息，群聊 ID 依然保留不被覆盖
        mgr._handle_frame(
            FakeWS(),
            {
                "cmd": "aibot_msg_callback",
                "headers": {"req_id": "req_2"},
                "body": {
                    "chattype": "group",
                    "chatid": "wr_group_999",
                    "from": {"userid": "u_pop"},
                    "msgtype": "text",
                    "text": {"content": "绑定群"},
                },
            },
        )
        s2 = self.storage.get_settings()
        self.assertEqual(s2["wecom_aibot_group_chatid"], "wr_group_999")
        self.assertEqual(s2["wecom_aibot_chatid"], "u_pop")
        self.assertIn("企微群", sent_frames[1]["body"]["stream"]["content"])

    def test_periodic_digest_dispatches_when_enabled(self) -> None:
        notifier = DummyNotifier()
        monitor = RadarMonitor(self.storage, notifier=notifier)
        self.storage.upsert_repo(
            {
                "full_name": "free/llm-hub",
                "owner": "free",
                "name": "llm-hub",
                "html_url": "https://github.com/free/llm-hub",
                "description": "Free LLM API 公益合集",
                "vendor": "Multi",
                "stars": 500,
                "score": 95,
                "tier": "S",
                "score_reasons": ["+36 零成本白嫖"],
                "health_status": "active",
                "health_reason": "",
                "is_watched": True,
            }
        )
        monitor._dispatch_periodic_digest(scanned_count=46, threshold=75, settings=self.storage.get_settings())
        self.assertEqual(len(notifier.sent), 1)
        self.assertIn("半小时巡检简报", notifier.sent[0]["title"])
        self.assertFalse(notifier.sent[0]["allow_desktop"])
        self.assertIn("free/llm-hub", notifier.sent[0]["summary"])

    def test_wecom_oneshot_fallback_when_no_ws_thread(self) -> None:
        """无常驻线程时（如云端 --scan-once），自动走短连接推送。"""
        from unittest.mock import patch
        from wecom_aibot import WeComAIBotManager

        self.storage.update_settings(
            {
                "wecom_aibot_id": "aib_test",
                "wecom_aibot_secret": "sec_test",
                "wecom_aibot_group_chatid": "wr_grp_1",
            }
        )
        mgr = WeComAIBotManager(storage=self.storage)
        with patch.object(mgr, "_send_oneshot", return_value=(True, "ok")) as mock_oneshot:
            ok, msg = mgr.send_proactive_markdown("标题", "内容", "https://github.com/a/b")
        self.assertTrue(ok)
        self.assertEqual(msg, "ok")
        mock_oneshot.assert_called_once()
        self.assertEqual(mock_oneshot.call_args.kwargs["targets"], ["wr_grp_1"])

    def test_cloud_db_env_and_oneshot_ws_skips_localhost_footer(self) -> None:
        """验证云端 WOOLRADAR_DB_PATH 路径、周期播报 env 与短连接过滤本地面板链接。"""
        import os
        from unittest.mock import patch
        from wecom_aibot import WeComAIBotManager

        with tempfile.TemporaryDirectory() as tmp:
            cloud_db = Path(tmp) / "sub" / "cloud_radar.db"
            with patch.dict(
                os.environ,
                {
                    "WOOLRADAR_DB_PATH": str(cloud_db),
                    "WOOLRADAR_NOTIFY_PERIODIC_DIGEST": "true",
                },
                clear=False,
            ):
                st = RadarStorage()
                self.assertEqual(st.db_path, cloud_db)
                self.assertTrue(st.get_settings()["notify_periodic_digest"])
                st.update_settings(
                    {
                        "wecom_aibot_id": "aib_wool",
                        "wecom_aibot_secret": "sec_wool",
                        "wecom_aibot_group_chatid": "wr_wool_grp",
                    }
                )
                st.checkpoint_for_snapshot()

            sent: list[dict] = []
            closed = {"done": False}

            class FakeOneShotWS:
                def __init__(self) -> None:
                    self._q: list[dict] = []

                def connect(self, timeout: float = 12.0) -> None:
                    pass

                def send_json(self, obj: dict) -> None:
                    sent.append(obj)
                    req_id = obj["headers"]["req_id"]
                    if obj["cmd"] == "aibot_send_msg":
                        # 模拟收到一条干扰推送帧后才收到真正回执
                        self._q.append({"cmd": "aibot_event_callback", "body": {}})
                    self._q.append({"headers": {"req_id": req_id}, "errcode": 0, "errmsg": "ok"})

                def recv_json(self) -> dict | None:
                    return self._q.pop(0) if self._q else None

                def close(self) -> None:
                    closed["done"] = True

            mgr = WeComAIBotManager(storage=st, ws_factory=FakeOneShotWS)
            ok, msg = mgr.send_proactive_markdown("⏰ 半小时巡检简报", "已巡检 45 个仓库", "http://127.0.0.1:18666")
            self.assertTrue(ok)
            self.assertEqual(msg, "ok")
            self.assertTrue(closed["done"])
            self.assertEqual(sent[0]["cmd"], "aibot_subscribe")
            self.assertEqual(sent[1]["cmd"], "aibot_send_msg")
            self.assertNotIn("127.0.0.1:18666", sent[1]["body"]["markdown"]["content"])

    def test_failed_remote_dispatch_does_not_consume_alert_dedupe_slot(self) -> None:
        """远程渠道全部发送失败时，不锁死去重键以便下轮 30 分钟巡检补推。"""

        class FailingRemoteNotifier:
            fail = True

            def dispatch(self, title: str, summary: str, html_url: str, settings: dict, allow_desktop: bool = True) -> dict:
                return {"wecom_aibot": "fail: network error" if self.fail else "ok"}

        with tempfile.TemporaryDirectory() as tmp:
            st = RadarStorage(db_path=Path(tmp) / "retry.db")
            st.update_settings({"notify_windows_toast": False})
            notifier = FailingRemoteNotifier()
            mon = RadarMonitor(storage=st, notifier=notifier)
            al = {
                "dedupe_key": "new_wool:free/test-repo",
                "repo_full_name": "free/test-repo",
                "event_type": "new_big_wool",
                "vendor": "Gemini",
                "score": 92,
                "tier": "S",
                "health_status": "active",
                "is_free": 1,
                "priority": 2,
                "title": "🔥 测试大羊毛",
                "summary": "测试摘要",
                "html_url": "https://github.com/free/test-repo",
            }
            st_dict = st.get_settings()
            cnt_fail, logs_fail = mon._dispatch_pending_alerts([al], st_dict)
            self.assertEqual(cnt_fail, 0)
            self.assertEqual(logs_fail[0]["channels"]["wecom_aibot"], "fail: network error")
            self.assertFalse(st.has_alert(al["dedupe_key"]))

            notifier.fail = False
            cnt_ok, logs_ok = mon._dispatch_pending_alerts([al], st_dict)
            self.assertEqual(cnt_ok, 1)
            self.assertEqual(logs_ok[0]["channels"]["wecom_aibot"], "ok")
            self.assertTrue(st.has_alert(al["dedupe_key"]))


if __name__ == "__main__":
    unittest.main()
