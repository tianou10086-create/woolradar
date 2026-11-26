"""默认配置、内置盯盘源、搜索查询策略与评分常量。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

APP_NAME = "AI WoolRadar"
APP_TITLE = "AI 大羊毛情报雷达"
APP_VERSION = "1.0.0"

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("WOOLRADAR_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "radar.db"
WEB_DIR = BASE_DIR / "web"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18666

# 默认重点盯盘仓库（可通过 Web UI 随时增删）
DEFAULT_WATCH_REPOS: list[dict[str, Any]] = [
    {
        "full_name": "crhywun/g1-acq",
        "vendor": "Gemini",
        "note": "Google One (iOS) 隐藏折扣/试用 SKU 改写与采集工具（原作者主仓）",
        "enabled": True,
    },
    {
        "full_name": "Dgkncn/g1-acq-plus",
        "vendor": "Gemini",
        "note": "基于 g1-acq 扩展，涵盖 Pro 18M/15M/12M 与 AI Plus/Ultra 隐藏 SKU",
        "enabled": True,
    },
    {
        "full_name": "deveappcool-sys/g1-acq",
        "vendor": "Gemini",
        "note": "Clash / mihomo 旁路移植版 g1-acq",
        "enabled": True,
    },
    {
        "full_name": "open-free-llm-api/awesome-freellm-apis",
        "vendor": "Multi",
        "note": "高星免费 LLM API 与公益 Key 聚合（支持 Gemini / Claude Code / Codex）",
        "enabled": True,
    },
    {
        "full_name": "nejib1/Free-LLM",
        "vendor": "Multi",
        "note": "多家免费 LLM 提供商与 OpenAI/Anthropic 兼容路由合集",
        "enabled": True,
    },
    {
        "full_name": "tashfeenahmed/freellmapi",
        "vendor": "Multi",
        "note": "高星免费大模型 API 聚合网关",
        "enabled": True,
    },
    {
        "full_name": "mnfst/awesome-free-llm-apis",
        "vendor": "Multi",
        "note": "永久免费 LLM API Keys 清单",
        "enabled": True,
    },
]

# 默认重点追踪作者（追踪他们新建的仓库与最新动态，会自动做安全与大羊毛打分过滤）
DEFAULT_WATCH_AUTHORS: list[dict[str, Any]] = [
    {"username": "crhywun", "note": "g1-acq / colab-llm 原作者，高频输出订阅/免费算力方案", "enabled": True},
    {"username": "Dgkncn", "note": "g1-acq-plus 扩展作者", "enabled": True},
    {"username": "deveappcool-sys", "note": "Clash 旁路改写移植作者", "enabled": True},
]

# 拆分后的 GitHub Search 雷达查询（控制布尔算子数量 <= 4，避免触发 GitHub API 422）
DEFAULT_DISCOVERY_QUERIES: list[dict[str, Any]] = [
    {
        "id": "gemini_g1",
        "name": "Gemini / Google One 订阅优惠",
        "vendor_hint": "Gemini",
        "query": "g1-acq OR google-ultra OR google-one-pro",
        "sort": "updated",
        "min_stars": 5,
        "enabled": True,
    },
    {
        "id": "gemini_promo",
        "name": "Gemini 免费额度 / 长期试用新项目",
        "vendor_hint": "Gemini",
        "query": "gemini free OR trial OR credit OR discount",
        "sort": "stars",
        "min_stars": 30,
        "recent_days": 30,
        "enabled": True,
    },
    {
        "id": "gpt_promo",
        "name": "GPT / OpenAI 订阅与额度项目",
        "vendor_hint": "GPT",
        "query": "chatgpt plus OR team OR openai credit OR discount",
        "sort": "updated",
        "min_stars": 25,
        "recent_days": 30,
        "enabled": True,
    },
    {
        "id": "claude_promo",
        "name": "Claude / Anthropic 额度与白嫖通道",
        "vendor_hint": "Claude",
        "query": "claude code free OR credit OR discount OR trial",
        "sort": "updated",
        "min_stars": 25,
        "recent_days": 30,
        "enabled": True,
    },
    {
        "id": "cn_big_wool",
        "name": "中文圈「焚决 / 羊毛 / 公益」新黑马",
        "vendor_hint": "Multi",
        "query": "羊毛 OR 焚决 OR 公益api gemini OR claude OR chatgpt",
        "sort": "updated",
        "min_stars": 10,
        "recent_days": 45,
        "enabled": True,
    },
    {
        "id": "free_llm_hub",
        "name": "高星免费大模型 API 聚合",
        "vendor_hint": "Multi",
        "query": "freellm OR free-llm-api OR awesome-free-llm",
        "sort": "stars",
        "min_stars": 100,
        "recent_days": 60,
        "enabled": True,
    },
]

# 屏蔽涉灰产欺诈/恶意绕过认证等不合规或高风险词汇
BLOCKED_COMPLIANCE_TERMS: tuple[str, ...] = (
    "sheerid",
    "verify-bypass",
    "bypass-captcha",
    "captcha-solver",
    "credit-card-gen",
    "cc-checker",
    "bin-checker",
    "stealer",
    "account-cracker",
    "jailbreak",
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "github_token": "",
    "scan_interval_minutes": 30,
    "min_alert_score": 75,          # 默认 75 分：只推送白嫖/1折/爆火神级焚决，过滤七五折与三瓜两枣
    "min_discovery_stars": 20,      # 全网搜索最低 Star 门槛（盯盘库不受此限）
    "notify_windows_toast": True,
    "notify_sound": True,
    "notify_on_outage": True,       # 当盯盘/高分仓库出现拉闸失效预警时主动提醒
    "notify_periodic_digest": True, # 每次定时巡检结束（默认每30分钟）若无新大羊毛，是否发一条极简准点简报到群里
    "webhook_pushplus_token": "",
    "webhook_serverchan_key": "",
    "webhook_wxpusher_app_token": "",
    "webhook_wxpusher_uid": "",
    "webhook_wecom_url": "",
    "wecom_aibot_id": "",
    "wecom_aibot_secret": "",
    "wecom_aibot_chatid": "",
    "wecom_aibot_group_chatid": "",
    "wecom_aibot_chattype": 1,
    "wecom_aibot_push_mode": "group_first",  # group_first: 有群发群 / both: 群与私聊都发 / single: 仅私聊
    "webhook_bark_url": "",
    "webhook_telegram_token": "",
    "webhook_telegram_chat_id": "",
    "webhook_feishu_url": "",
    "webhook_dingtalk_url": "",
    "webhook_discord_url": "",
    "webhook_custom_url": "",
    "custom_positive_keywords": ["12months", "18months", "15months", "90p", "95p", "eft", "grant", "公益", "1折", "白嫖"],
    "custom_negative_keywords": ["5% off", "10% off", "75p", "75折", "七五折", "2.5折", "5折", "3 days", "发卡", "代充", "售卖"],
}
