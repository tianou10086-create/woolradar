"""大羊毛价值评分引擎、三瓜两枣过滤器与拉闸失效预警探测。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from config import BLOCKED_COMPLIANCE_TERMS

GEMINI_TERMS = (
    "gemini",
    "google one",
    "google-one",
    "google ultra",
    "google-ultra",
    "google ai pro",
    "google ai ultra",
    "g1-acq",
    "g1.",
    "vertex",
    "colab",
    "ai studio",
)

GPT_TERMS = (
    "chatgpt",
    "openai",
    "gpt-4",
    "gpt-5",
    "gpt4",
    "gpt5",
    "gpt-subscribe",
    "codex",
    "sora",
)

CLAUDE_TERMS = (
    "claude",
    "anthropic",
    "claude code",
    "claude-code",
)

# 第一梯队：零成本白嫖 / 永久免费API / 高额赠金（最高优先级）
FREE_ZERO_RE = re.compile(
    r"(18\s*months?|15\s*months?|12\s*months?|1\s*year|18\s*个月|15\s*个月|12\s*个月|一年免费|"
    r"100%\s*off|\$0\s*免费|0元|eft-12|eft-18|eft-15|1year_eft|18months_eft|15months_eft|12months_eft|1month_eft|"
    r"free\s*llm\s*api|freellm|awesome-free|公益\s*api|免费大模型|无限额度|白嫖|焚决|"
    r"grant|startup\s*credit|\$[3-9]\d{2}\b|\$[1-9]\d{3,4}\b)",
    re.I,
)

# 第二梯队：极低成本 · 一折及以下（位居白嫖之后，需少量付费）
ONE_FOLD_RE = re.compile(
    r"(90p|95p|90%\s*off|95%\s*off|1折|一折|0\.5折)",
    re.I,
)

# 核弹级硬核羊毛总集（纯白嫖 OR 极低成本一折）
NUCLEAR_WOOL_RE = re.compile(
    f"({FREE_ZERO_RE.pattern}|{ONE_FOLD_RE.pattern}|g1-acq)",
    re.I,
)

# 强效大羊毛关键词：拉开「0元白嫖」与「一折付费」分差，确保白嫖永远稳居首位
MEGA_WOOL_PATTERNS: list[tuple[re.Pattern[str], int, str]] = [
    (
        FREE_ZERO_RE,
        36,
        "零成本白嫖(0元试用/永久免费API/高额Grant)",
    ),
    (
        re.compile(
            r"(ultra.*(?:free|eft|trial)|(?:free|eft|trial).*ultra|20\s*tb|30\s*tb|max.*(?:free|credit)|team.*(?:free|credit))",
            re.I,
        ),
        20,
        "高价值套餐白嫖(Ultra/Max/Team)",
    ),
    (
        re.compile(r"(free|trial|eft|credit|免费试用|免费额度)", re.I),
        8,
        "包含免费/试用信号",
    ),
]

# 不够劲的折扣（如七五折/75p 2.5折/5折/3折等，非白嫖或一折，未达强度）
WEAK_DISCOUNT_RE = re.compile(
    r"(75p|70p|60p|50p|2\.5折|7\.5折|75折|七五折|8折|八折|7折|七折|5折|五折|半价|3折|三折|"
    r"25%\s*off|30%\s*off|40%\s*off|50%\s*off|75%\s*off|\$[1-9]?[0-9]\s*off)",
    re.I,
)

# “三瓜两枣”微利/小额信号（直接扣分过滤）
SMALL_FRY_PATTERNS: list[tuple[re.Pattern[str], int, str]] = [
    (
        re.compile(
            r"\b(5%\s*off|10%\s*off|15%\s*off|20%\s*off|\$[1-9]\s*credit|\$1[0-9]\s*credit|3\s*days?\s*trial|7\s*days?\s*trial|3天试用|7天试用)\b",
            re.I,
        ),
        -35,
        "三瓜两枣(小额优惠或极短试用)",
    ),
    (
        re.compile(r"(发卡|代充|售卖|买号|批发|buy\s+account|resell\s+account|cheap\s+account)", re.I),
        -50,
        "疑似卖号/商业引流广告",
    ),
]

# 与“薅羊毛/省钱”无关的普通开发框架/测试器/UI噪音
NOISE_DEV_TERMS = re.compile(
    r"\b(boilerplate|starter\s*kit|template|benchmark|dataset|paper|syllabus|course|homework|leetcode|"
    r"free\s+runners?|free\s+and\s+open[-\s]?source|open[-\s]?source\s+alternative|"
    r"ai\s+testers?|e2e\s+test|simulator|emulator|slack\s+alternative)\b",
    re.I,
)
OFFER_ANCHOR_TERMS = re.compile(
    r"(free|trial|promo|discount|credit|grant|sku|90p|75p|eft|羊毛|焚决|公益|优惠|白嫖|试用|折扣|g1-acq)",
    re.I,
)

# 失效 / 拉闸预警检测词
OUTAGE_SEVERE_RE = re.compile(
    r"(全线失效|已失效|全部失效|彻底拉闸|已拉闸|已修复漏洞|patched|discontinued|permanently\s+closed|archived)",
    re.I,
)
OUTAGE_WARNING_RE = re.compile(
    r"(失效|拉闸|交易未完成|unable\s+to\s+complete\s+purchase|没有唤起支付|not\s+working|expired|风控|被封|失败|报错)",
    re.I,
)


@dataclass
class EvaluationResult:
    vendor: str
    score: int
    tier: str
    reasons: list[str]
    health_status: str
    health_reason: str
    is_blocked: bool = False
    out_of_scope: bool = False


def _parse_iso_days_ago(iso_str: str, now: datetime | None = None) -> float:
    if not iso_str:
        return 9999.0
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        ref = now or datetime.now(timezone.utc)
        delta = (ref - dt).total_seconds() / 86400.0
        return max(0.01, delta)
    except ValueError:
        return 9999.0


def detect_vendors(text: str, vendor_hint: str = "") -> str:
    """识别仓库面向的厂商阵营：Gemini / GPT / Claude / Multi / Unknown。"""
    low = text.lower()
    hits: list[str] = []
    if any(t in low for t in GEMINI_TERMS):
        hits.append("Gemini")
    if any(t in low for t in GPT_TERMS):
        hits.append("GPT")
    if any(t in low for t in CLAUDE_TERMS):
        hits.append("Claude")

    if len(hits) >= 2:
        return "Multi"
    if len(hits) == 1:
        return hits[0]
    if vendor_hint in ("Gemini", "GPT", "Claude", "Multi"):
        return vendor_hint
    return "Unknown"


def evaluate_health(
    repo_meta: dict[str, Any],
    release: dict[str, Any] | None,
    issues: list[dict[str, Any]],
) -> tuple[str, str]:
    """根据仓库归档状态、最新 Release 说明与近期 Open Issues 检测拉闸/失效预警。"""
    if repo_meta.get("archived"):
        return "expired", "仓库已被作者归档 (Archived)"

    warnings: list[str] = []
    if release:
        rel_text = f"{release.get('name', '')}\n{release.get('body', '')[:700]}"
        if OUTAGE_SEVERE_RE.search(rel_text):
            # 提取包含关键词的首行作为证据
            for line in rel_text.splitlines():
                if OUTAGE_SEVERE_RE.search(line) or OUTAGE_WARNING_RE.search(line):
                    clean_line = line.strip(" >#*-`")
                    if clean_line:
                        warnings.append(f"Release 通告: {clean_line[:90]}")
                        break

    issue_hits: list[str] = []
    for iss in issues[:8]:
        title = str(iss.get("title", ""))
        num = iss.get("number", "?")
        if OUTAGE_WARNING_RE.search(title):
            issue_hits.append(f"#{num} {title[:55]}")

    if len(issue_hits) >= 2 or (warnings and issue_hits):
        evidence = "; ".join((warnings + issue_hits)[:3])
        return "warning", f"社区反馈疑似风控/部分失效: {evidence}"
    if warnings:
        return "warning", warnings[0]
    if len(issue_hits) == 1:
        return "warning", f"存在近期报错反馈: {issue_hits[0]}"

    return "active", "暂无集中失效/拉闸报告"


def evaluate_repo(
    repo_meta: dict[str, Any],
    release: dict[str, Any] | None = None,
    issues: list[dict[str, Any]] | None = None,
    readme_excerpt: str = "",
    is_watched: bool = False,
    vendor_hint: str = "",
    settings: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> EvaluationResult:
    """对 GitHub 仓库进行大羊毛价值评分、三瓜两枣过滤与可用性评估。"""
    settings = settings or {}
    issues = issues or []

    full_name = str(repo_meta.get("full_name", ""))
    desc = str(repo_meta.get("description") or "")
    topics = " ".join(repo_meta.get("topics") or [])
    rel_text = f"{release.get('name', '')} {release.get('body', '')[:500]}" if release else ""
    combined = f"{full_name}\n{desc}\n{topics}\n{rel_text}\n{readme_excerpt[:800]}"
    low_combined = combined.lower()

    # 1. 合规安全黑名单检查
    for term in BLOCKED_COMPLIANCE_TERMS:
        if term in low_combined:
            return EvaluationResult(
                vendor="Blocked",
                score=0,
                tier="FILTERED",
                reasons=[f"命中合规安全过滤词: {term}"],
                health_status="expired",
                health_reason="涉及绕过验证/高风险规则，已自动隔离",
                is_blocked=True,
            )

    # 2. 阵营判定
    vendor = detect_vendors(combined, vendor_hint=vendor_hint if is_watched else "")
    if vendor == "Unknown":
        return EvaluationResult(
            vendor="Unknown",
            score=0,
            tier="FILTERED",
            reasons=["未匹配 Gemini / GPT / Claude 核心阵营"],
            health_status="active",
            health_reason="",
            out_of_scope=True,
        )

    score = 15  # 基础分
    reasons: list[str] = []

    # 3. 羊毛含金量加分（纯白嫖优先，一折低成本殿后）
    for pattern, pts, label in MEGA_WOOL_PATTERNS:
        if pattern.search(combined):
            score += pts
            reasons.append(f"+{pts} {label}")

    if ONE_FOLD_RE.search(combined):
        if FREE_ZERO_RE.search(combined):
            score += 6
            reasons.append("+6 兼含1折极低成本通道")
        else:
            score += 18
            reasons.append("+18 低成本一折(非0元白嫖，位居白嫖之后)")

    # 自定义加分关键词
    pos_hits = 0
    for kw in settings.get("custom_positive_keywords", []):
        k = str(kw).strip().lower()
        if k and k in low_combined and pos_hits < 3:
            score += 4
            pos_hits += 1
            reasons.append(f"+4 命中自定义热词 '{kw}'")

    # 4. Star 绝对热度 & 爆发增速
    stars = int(repo_meta.get("stargazers_count", 0))
    age_days = _parse_iso_days_ago(str(repo_meta.get("created_at") or ""), now=now)
    velocity = stars / age_days if age_days > 0 else float(stars)

    if age_days <= 7 and stars >= 25:
        score += 20
        reasons.append(f"+20 7天内新生爆款 ({stars}★, 日均 {velocity:.1f}★)")
    elif age_days <= 14 and velocity >= 5:
        score += 15
        reasons.append(f"+15 近期高速增长 ({stars}★, 日均 {velocity:.1f}★)")

    if stars >= 1000:
        score += 18
        reasons.append(f"+18 千星级标杆 ({stars}★)")
    elif stars >= 300:
        score += 13
        reasons.append(f"+13 高热度项目 ({stars}★)")
    elif stars >= 100:
        score += 9
        reasons.append(f"+9 热门项目 ({stars}★)")
    elif stars >= 30:
        score += 5
        reasons.append(f"+5 社区已验证 ({stars}★)")
    elif stars < 5 and not is_watched:
        score -= 22
        reasons.append("-22 Star 过低(<5)，暂按小众处理")

    # 5. 来源与活跃度加成
    if is_watched:
        score += 18
        reasons.append("+18 重点盯盘仓库")

    if release:
        rel_days = _parse_iso_days_ago(str(release.get("published_at") or ""), now=now)
        if rel_days <= 1.5:
            score += 14
            reasons.append(f"+14 刚发新版本 ({release.get('tag_name', '')})")
        elif rel_days <= 5:
            score += 8
            reasons.append(f"+8 近期版本更新 ({release.get('tag_name', '')})")

    pushed_days = _parse_iso_days_ago(str(repo_meta.get("pushed_at") or ""), now=now)
    if pushed_days <= 2:
        score += 6
        reasons.append("+6 48小时内有代码更新")
    elif pushed_days > 45:
        score -= 18
        reasons.append("-18 超过45天无维护")

    # 6. 强度校验：拒绝“七五折 / 普通折扣 / 三瓜两枣”混进大羊毛推送
    has_nuclear = bool(NUCLEAR_WOOL_RE.search(combined))
    # 若仓库仅主打普通折扣（如 75p / 2.5折 / 75折 / 5折 等）且不具备真正白嫖/1折核心能力，重扣过滤
    if WEAK_DISCOUNT_RE.search(combined) and not has_nuclear:
        score -= 40
        reasons.append("-40 力度不足(仅普通折扣/75折/2.5折，未达白嫖或1折强度)")

    # 若最新 Release 明确宣布降级至 75p / 普通折扣且免费或一折已失效，也做降权处理避免误推喜报
    if release:
        rel_only = f"{release.get('name', '')} {release.get('body', '')[:500]}"
        if WEAK_DISCOUNT_RE.search(rel_only) and OUTAGE_SEVERE_RE.search(rel_only):
            score -= 22
            reasons.append("-22 最新版本已退守为普通折扣(白嫖/1折已失效)")

    for pattern, penalty, label in SMALL_FRY_PATTERNS:
        if pattern.search(combined):
            score += penalty
            reasons.append(f"{penalty} {label}")

    for neg in settings.get("custom_negative_keywords", []):
        nk = str(neg).strip().lower()
        if nk and nk in low_combined and not has_nuclear:
            score -= 20
            reasons.append(f"-20 命中屏蔽词 '{neg}'")

    if NOISE_DEV_TERMS.search(combined) and not FREE_ZERO_RE.search(combined) and not ONE_FOLD_RE.search(combined) and not is_watched:
        score -= 42
        reasons.append("-42 偏向普通开发/测试工具(非大模型免费额度/白嫖)")

    if not OFFER_ANCHOR_TERMS.search(combined) and not is_watched:
        score -= 25
        reasons.append("-25 缺少明确羊毛/免费额度锚点词")

    final_score = max(0, min(100, score))

    if final_score >= 80:
        tier = "S"
    elif final_score >= 70:
        tier = "A"
    elif final_score >= 50:
        tier = "B"
    else:
        tier = "FILTERED"

    health_status, health_reason = evaluate_health(repo_meta, release, issues)
    return EvaluationResult(
        vendor=vendor,
        score=final_score,
        tier=tier,
        reasons=reasons,
        health_status=health_status,
        health_reason=health_reason,
    )


def classify_cost_tier(repo_record: dict[str, Any]) -> tuple[str, str]:
    """区分项目成本层级：('free', '0元白嫖') / ('low_cost', '低成本·一折需付费') / ('other', '其他')。"""
    full_name = str(repo_record.get("full_name") or "")
    desc = str(repo_record.get("description") or "")
    readme = str(repo_record.get("readme_excerpt") or "")
    rel_body = str(repo_record.get("latest_release_body") or "")
    text = f"{full_name}\n{desc}\n{readme}\n{rel_body}"
    has_free = bool(FREE_ZERO_RE.search(text))
    has_one_fold = bool(ONE_FOLD_RE.search(text))
    if has_free:
        return "free", "0元白嫖"
    if has_one_fold:
        return "low_cost", "低成本·一折(非白嫖)"
    if "free" in text.lower() or "免费" in text:
        return "free", "低成本/免费"
    return "other", "低成本参考"


def generate_plain_summary(repo_record: dict[str, Any]) -> str:
    """用极简大白话概括：是什么、给哪家模型用、是0元白嫖还是低成本一折（最多2-3行，不冗杂）。"""
    full_name = str(repo_record.get("full_name") or "")
    desc = str(repo_record.get("description") or "")
    readme = str(repo_record.get("readme_excerpt") or "")
    rel_body = str(repo_record.get("latest_release_body") or "")
    vendor = str(repo_record.get("vendor") or "Multi")
    text = f"{full_name}\n{desc}\n{readme}\n{rel_body}".lower()

    cost_key, cost_label = classify_cost_tier(repo_record)
    vendor_cn = {
        "Gemini": "Gemini",
        "GPT": "GPT",
        "Claude": "Claude",
        "Multi": "Gemini/GPT/Claude",
    }.get(vendor, vendor)

    # 一句话干啥（控制极短）
    if "g1-acq" in text or ("google one" in text and ("sku" in text or "shadowrocket" in text or "clash" in text)):
        if cost_key == "free":
            what = "小火箭/Clash 改商品码拉起 Gemini(Google One) 0元长期试用（兼有1折，风控严仅小号试）"
        else:
            what = "小火箭/Clash 改商品码拉起 Gemini(Google One) 1折付费订阅（非0元白嫖，风控严仅小号试）"
    elif "freellm" in text or "free-llm" in text or ("free" in text and "api" in text and ("provider" in text or "endpoint" in text or "router" in text or "公益" in text)):
        what = f"聚合多家官方永久免费 API（支持 {vendor_cn}），免买会员直接调"
    elif "grant" in text or "startup credit" in text or re.search(r"\$[3-9]\d{2}\b|\$[1-9]\d{3,4}\b", text):
        what = f"申请 {vendor_cn} 官方大额免费赠金(Credit)攻略/工具"
    elif "colab" in text and ("gpu" in text or "llama" in text or "gguf" in text):
        what = "用 Google Colab 算力白嫖跑大模型并转 API"
    else:
        tool = "iPhone小火箭" if ("shadowrocket" in text or "sgmodule" in text) else ("Clash" if "clash" in text else "开源工具")
        if cost_key == "free":
            what = f"{tool} · {vendor_cn} 0元免费试用/白嫖额度"
        elif cost_key == "low_cost":
            what = f"{tool} · {vendor_cn} 极低成本一折通道（⚠️ 需少量付费，非0元白嫖）"
        else:
            what = f"{vendor_cn} 低成本/免费额度工具"

    lines = [f"**[{cost_label}]** {what}"]
    if repo_record.get("health_status") in ("warning", "expired"):
        lines.append(f"⚠️ 避坑：{str(repo_record.get('health_reason') or '已有失效反馈')[:60]}")
    return "\n".join(lines)
