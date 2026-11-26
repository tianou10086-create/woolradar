"""核心调度与增量监控引擎：拉取盯盘源 + 作者雷达 + 全网爆发搜索，计算增量提醒并防重推送。"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from github_client import GitHubClient, GitHubRateLimitError
from notifier import Notifier
from scorer import (
    NUCLEAR_WOOL_RE,
    OUTAGE_SEVERE_RE,
    WEAK_DISCOUNT_RE,
    classify_cost_tier,
    evaluate_repo,
    generate_plain_summary,
)
from storage import RadarStorage


class RadarMonitor:
    """AI 大羊毛情报监控主调度器。"""

    def __init__(self, storage: RadarStorage, notifier: Notifier | None = None) -> None:
        self.storage = storage
        self.notifier = notifier or Notifier()
        self._scan_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self.is_scanning = False
        self.next_scan_at: float = 0.0

    def start_scheduler(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._stop_event.clear()
        self._scheduler_thread = threading.Thread(
            target=self._scheduler_loop,
            name="WoolRadarScheduler",
            daemon=True,
        )
        self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()

    def _scheduler_loop(self) -> None:
        # 启动后如果库里还没有任何扫描记录，等 3 秒立即执行一次冷启动扫描
        stats = self.storage.get_stats()
        if not stats.get("last_scan"):
            time.sleep(2.0)
            if not self._stop_event.is_set():
                self.run_scan()

        while not self._stop_event.is_set():
            settings = self.storage.get_settings()
            interval_min = max(5, int(settings.get("scan_interval_minutes", 30)))
            self.next_scan_at = time.time() + interval_min * 60
            while not self._stop_event.is_set() and time.time() < self.next_scan_at:
                self._stop_event.wait(timeout=2.0)
            if not self._stop_event.is_set():
                self.run_scan()

    def trigger_scan_async(self) -> bool:
        if self.is_scanning:
            return False
        t = threading.Thread(target=self.run_scan, name="WoolRadarManualScan", daemon=True)
        t.start()
        return True

    def run_scan(self) -> dict[str, Any]:
        """执行一轮完整的全网+盯盘扫描（互斥锁防重入）。"""
        if not self._scan_lock.acquire(blocking=False):
            return {"status": "already_running"}

        self.is_scanning = True
        run_id = self.storage.start_scan_run()
        settings = self.storage.get_settings()
        client = GitHubClient(self.storage, token=str(settings.get("github_token") or ""))
        threshold = int(settings.get("min_alert_score", 75))
        min_discovery_stars = int(settings.get("min_discovery_stars", 20))
        notify_outage = bool(settings.get("notify_on_outage", True))

        scanned_count = 0
        high_value_count = 0
        pending_alerts: list[dict[str, Any]] = []
        delivery_logs: list[dict[str, Any]] = []
        periodic_digest_result: dict[str, Any] | None = None
        error_message = ""

        # candidate_map: full_name -> {meta, is_watched, vendor_hint, source_type}
        candidates: dict[str, dict[str, Any]] = {}

        try:
            # 1. 盯盘仓库
            for w in self.storage.list_watch_repos(enabled_only=True):
                full_name = w["full_name"]
                try:
                    meta = client.get_repo(full_name)
                except GitHubRateLimitError as exc:
                    error_message = str(exc)
                    break
                except Exception as exc:
                    error_message = str(exc)
                    continue
                if meta:
                    candidates[full_name.lower()] = {
                        "meta": meta,
                        "is_watched": True,
                        "vendor_hint": w.get("vendor", "Multi"),
                        "source_type": "watchlist_repo",
                    }

            # 2. 盯盘作者的最新仓库
            for author in self.storage.list_watch_authors(enabled_only=True):
                try:
                    repos = client.get_user_repos(author["username"], per_page=8)
                except GitHubRateLimitError as exc:
                    error_message = str(exc)
                    break
                except Exception as exc:
                    error_message = str(exc)
                    continue
                for meta in repos:
                    fn = str(meta.get("full_name", "")).lower()
                    if not fn or fn in candidates:
                        continue
                    pre = evaluate_repo(meta, is_watched=False, settings=settings)
                    if not pre.is_blocked and not pre.out_of_scope and pre.score >= 30:
                        candidates[fn] = {
                            "meta": meta,
                            "is_watched": False,
                            "vendor_hint": pre.vendor,
                            "source_type": "watchlist_author",
                        }

            # 3. 全网搜索发现大羊毛黑马
            for q in self.storage.list_discovery_queries(enabled_only=True):
                query_str = q["query"]
                recent_days = int(q.get("recent_days", 30))
                q_min_stars = max(min_discovery_stars, int(q.get("min_stars", 20)))
                if recent_days > 0 and "pushed:" not in query_str and "created:" not in query_str:
                    since = (datetime.now(timezone.utc) - timedelta(days=recent_days)).strftime("%Y-%m-%d")
                    query_str = f"{query_str} pushed:>{since}"
                if "stars:" not in query_str:
                    query_str = f"{query_str} stars:>={q_min_stars}"

                try:
                    items = client.search_repositories(query_str, sort=q.get("sort", "updated"), per_page=10)
                except GitHubRateLimitError as exc:
                    error_message = str(exc)
                    break
                except Exception as exc:
                    error_message = str(exc)
                    continue
                for meta in items:
                    fn = str(meta.get("full_name", "")).lower()
                    if not fn or fn in candidates:
                        continue
                    if int(meta.get("stargazers_count", 0)) < q_min_stars:
                        continue
                    candidates[fn] = {
                        "meta": meta,
                        "is_watched": False,
                        "vendor_hint": q.get("vendor_hint", "Multi"),
                        "source_type": f"discovery:{q['id']}",
                    }
                time.sleep(0.4)

            # 4. 逐个深度拉取与评分（智能省配额 + 局部容错）
            deep_fetch_budget = 8 if not client.token else 40
            deep_fetched = 0
            rate_exhausted = False

            # 优先处理盯盘仓库和高 Star 项目
            ordered = sorted(
                candidates.values(),
                key=lambda x: (1 if x["is_watched"] else 0, int(x["meta"].get("stargazers_count", 0))),
                reverse=True,
            )

            for item in ordered:
                meta = item["meta"]
                full_name = str(meta["full_name"])
                is_watched = bool(item["is_watched"])

                coarse = evaluate_repo(
                    meta,
                    is_watched=is_watched,
                    vendor_hint=item["vendor_hint"],
                    settings=settings,
                )
                if coarse.is_blocked:
                    continue
                if coarse.out_of_scope and not is_watched:
                    continue

                prev_record = self.storage.get_repo(full_name)
                release: dict[str, Any] | None = None
                issues: list[dict[str, Any]] = []
                readme_excerpt = prev_record["readme_excerpt"] if prev_record else ""
                latest_commit_sha = prev_record["latest_commit_sha"] if prev_record else ""
                latest_commit_msg = prev_record["latest_commit_msg"] if prev_record else ""

                pushed_changed = not prev_record or prev_record.get("pushed_at") != str(meta.get("pushed_at") or "")
                should_deep_fetch = (
                    not rate_exhausted
                    and (is_watched or (coarse.score >= 45 and deep_fetched < deep_fetch_budget))
                    and (pushed_changed or is_watched)
                )

                if should_deep_fetch and (client.rate_remaining == -1 or client.rate_remaining > 3):
                    deep_fetched += 1
                    try:
                        if pushed_changed or not prev_record:
                            release = client.get_latest_release(full_name)
                            if not readme_excerpt and len(str(meta.get("description") or "")) < 25:
                                readme_excerpt = client.get_readme_excerpt(full_name)
                        if is_watched or coarse.score >= threshold:
                            issues = client.get_recent_issues(full_name, per_page=6)
                        if is_watched and pushed_changed:
                            commit = client.get_latest_commit(full_name, str(meta.get("default_branch") or "main"))
                            if commit:
                                latest_commit_sha = str(commit.get("sha", ""))[:7]
                                latest_commit_msg = str(
                                    (commit.get("commit") or {}).get("message", "")
                                ).splitlines()[0][:120]
                    except GitHubRateLimitError as exc:
                        rate_exhausted = True
                        error_message = f"部分深度拉取因配额耗尽跳过（建议填只读Token）: {exc}"
                    except Exception:
                        pass

                effective_release = release
                if effective_release is None and prev_record and prev_record.get("latest_release_tag"):
                    effective_release = {
                        "tag_name": prev_record["latest_release_tag"],
                        "name": prev_record["latest_release_name"],
                        "published_at": prev_record["latest_release_at"],
                        "html_url": prev_record["latest_release_url"],
                        "body": prev_record["latest_release_body"],
                    }
                effective_issues = issues if issues else (prev_record["issues_summary"] if prev_record else [])

                final_eval = evaluate_repo(
                    meta,
                    release=effective_release,
                    issues=effective_issues,
                    readme_excerpt=readme_excerpt,
                    is_watched=is_watched,
                    vendor_hint=item["vendor_hint"],
                    settings=settings,
                )
                if final_eval.is_blocked:
                    continue

                rel_tag = str(effective_release.get("tag_name") or "") if effective_release else ""
                rel_name = str(effective_release.get("name") or "") if effective_release else ""
                rel_at = str(effective_release.get("published_at") or "") if effective_release else ""
                rel_url = str(effective_release.get("html_url") or "") if effective_release else ""
                rel_body = str(effective_release.get("body") or "")[:1500] if effective_release else ""

                issues_summary = (
                    [
                        {
                            "number": iss.get("number"),
                            "title": str(iss.get("title", ""))[:90],
                            "url": iss.get("html_url", ""),
                            "created_at": iss.get("created_at", ""),
                        }
                        for iss in issues[:5]
                    ]
                    if issues
                    else (prev_record["issues_summary"] if prev_record else [])
                )

                saved = self.storage.upsert_repo(
                    {
                        "full_name": full_name,
                        "owner": str((meta.get("owner") or {}).get("login") or full_name.split("/")[0]),
                        "name": str(meta.get("name") or full_name.split("/")[-1]),
                        "html_url": str(meta.get("html_url") or f"https://github.com/{full_name}"),
                        "description": str(meta.get("description") or ""),
                        "vendor": final_eval.vendor,
                        "stars": int(meta.get("stargazers_count", 0)),
                        "forks": int(meta.get("forks_count", 0)),
                        "created_at": str(meta.get("created_at") or ""),
                        "pushed_at": str(meta.get("pushed_at") or ""),
                        "latest_release_tag": rel_tag,
                        "latest_release_name": rel_name,
                        "latest_release_at": rel_at,
                        "latest_release_url": rel_url,
                        "latest_release_body": rel_body,
                        "latest_commit_sha": latest_commit_sha,
                        "latest_commit_msg": latest_commit_msg,
                        "score": final_eval.score,
                        "tier": final_eval.tier,
                        "score_reasons": final_eval.reasons,
                        "health_status": final_eval.health_status,
                        "health_reason": final_eval.health_reason,
                        "source_type": item["source_type"],
                        "is_watched": is_watched,
                        "readme_excerpt": readme_excerpt,
                        "issues_summary": issues_summary,
                    }
                )
                scanned_count += 1

                if saved.get("is_ignored"):
                    continue
                if saved["score"] >= threshold:
                    high_value_count += 1

                # 5. 增量告警决策（只对达到大羊毛门槛或盯盘仓拉闸预警发通知）
                alerts_for_repo = self._detect_alerts(
                    prev_record=prev_record,
                    curr_record=saved,
                    threshold=threshold,
                    notify_outage=notify_outage,
                )
                pending_alerts.extend(alerts_for_repo)

            # 6. 派发通知（纯白嫖严格排在一折低成本前面；同批桌面最多3条）
            pending_alerts.sort(key=lambda a: (a.get("is_free", 0), a["priority"], a["score"]), reverse=True)
            new_alerts_count, delivery_logs = self._dispatch_pending_alerts(pending_alerts, settings)

            # 若开启了“每次定时巡检发送准点简报”，且本轮未发新大羊毛快报，发一条极简半小时简报（仅推群/Webhook，不弹电脑桌面打扰）
            if new_alerts_count == 0 and scanned_count > 0 and settings.get("notify_periodic_digest", True):
                periodic_digest_result = self._dispatch_periodic_digest(
                    scanned_count=scanned_count,
                    threshold=threshold,
                    settings=settings,
                )

            status = "ok"
        except GitHubRateLimitError as exc:
            status = "rate_limited"
            error_message = str(exc)
            new_alerts_count = 0
        except Exception as exc:
            status = "error"
            error_message = str(exc)
            new_alerts_count = 0
        finally:
            self.storage.finish_scan_run(
                run_id=run_id,
                status=status,
                scanned_count=scanned_count,
                high_value_count=high_value_count,
                new_alerts_count=new_alerts_count,
                rate_remaining=client.rate_remaining,
                rate_limit=client.rate_limit,
                error_message=error_message,
            )
            self.is_scanning = False
            self._scan_lock.release()

        return {
            "status": status,
            "scanned_count": scanned_count,
            "high_value_count": high_value_count,
            "new_alerts_count": new_alerts_count,
            "rate_remaining": client.rate_remaining,
            "rate_limit": client.rate_limit,
            "delivery": delivery_logs,
            "periodic_digest": periodic_digest_result,
            "error": error_message,
        }

    def _dispatch_pending_alerts(
        self,
        pending_alerts: list[dict[str, Any]],
        settings: dict[str, Any],
    ) -> tuple[int, list[dict[str, Any]]]:
        """派发待推大羊毛告警：远程渠道全失败时不锁定去重键，等待下次 30 分钟巡检补推。"""
        desktop_sent = 0
        new_alerts_count = 0
        delivery_logs: list[dict[str, Any]] = []
        for al in pending_alerts:
            if self.storage.has_alert(al["dedupe_key"]):
                continue
            allow_desktop = desktop_sent < 3
            dispatch_res = self.notifier.dispatch(
                title=al["title"],
                summary=al["summary"],
                html_url=al["html_url"],
                settings=settings,
                allow_desktop=allow_desktop,
            )
            delivery_logs.append({"title": al["title"][:48], "channels": dispatch_res})
            if allow_desktop and dispatch_res.get("windows") == "ok":
                desktop_sent += 1
            has_remote = any(k != "windows" for k in dispatch_res)
            remote_ok = any(v == "ok" for k, v in dispatch_res.items() if k != "windows")
            if has_remote and not remote_ok:
                continue
            channels = [k for k, v in dispatch_res.items() if v == "ok"]
            if self.storage.create_alert(al, channels=channels):
                new_alerts_count += 1

        if len(pending_alerts) > 3 and desktop_sent >= 3 and settings.get("notify_windows_toast", True):
            extra_n = new_alerts_count - 3
            if extra_n > 0:
                self.notifier.dispatch(
                    title=f"AI 大羊毛雷达：另有 {extra_n} 条新情报入库",
                    summary="为避免刷屏已自动折叠桌面弹窗，请在浏览器控制台查看全部高分大羊毛。",
                    html_url="http://127.0.0.1:18666",
                    settings=settings,
                    allow_desktop=True,
                )
        return new_alerts_count, delivery_logs

    def _dispatch_periodic_digest(
        self,
        scanned_count: int,
        threshold: int,
        settings: dict[str, Any],
    ) -> dict[str, str]:
        """每轮定时巡检且无新增突发大羊毛时，向微信/群发一条极简准点报平安简报。"""
        items = self.storage.list_repos(min_score=threshold, limit=12)
        items.sort(
            key=lambda r: (1 if classify_cost_tier(r)[0] == "free" else 0, r["score"], r["stars"]),
            reverse=True,
        )
        bj_tz = timezone(timedelta(hours=8))
        local_hhmm = datetime.now(bj_tz).strftime("%H:%M")
        lines = [f"已巡检 {scanned_count} 个仓库 · 暂无全新突发大羊毛（已过滤七五折/杂项）"]
        if items:
            lines.append("当前榜首：")
            for idx, r in enumerate(items[:2], 1):
                _, cost_label = classify_cost_tier(r)
                lines.append(f"{idx}. [{cost_label}] [{r['full_name']}]({r['html_url']}) ({r['score']}分)")
        return self.notifier.dispatch(
            title=f"⏰ 半小时巡检简报 ({local_hhmm})",
            summary="\n".join(lines),
            html_url="http://127.0.0.1:18666",
            settings=settings,
            allow_desktop=False,
        )

    def _detect_alerts(
        self,
        prev_record: dict[str, Any] | None,
        curr_record: dict[str, Any],
        threshold: int,
        notify_outage: bool,
    ) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        full_name = curr_record["full_name"]
        score = int(curr_record["score"])
        tier = curr_record["tier"]
        vendor = curr_record["vendor"]
        health = curr_record["health_status"]
        stars = int(curr_record["stars"])
        rel_tag = curr_record["latest_release_tag"]
        html_url = curr_record["html_url"]
        desc = (curr_record["description"] or curr_record["readme_excerpt"] or "暂无简介")[:120]

        rel_body = curr_record.get("latest_release_body") or ""
        plain_summary = generate_plain_summary(curr_record)
        cost_key, cost_label = classify_cost_tier(curr_record)
        is_free_flag = 1 if cost_key == "free" else 0
        head_icon = "🔥" if cost_key == "free" else "💸"

        # 1) 盯盘或高分仓库发布新 Release（过滤“退回七五折/2.5折”的降级通告，避免误发喜报）
        if rel_tag and (not prev_record or prev_record["latest_release_tag"] != rel_tag):
            if score >= threshold or curr_record["is_watched"]:
                rel_name = curr_record["latest_release_name"] or rel_tag
                rel_text = f"{rel_name}\n{rel_body}"
                is_downgrade_release = bool(
                    WEAK_DISCOUNT_RE.search(rel_text)
                    and (OUTAGE_SEVERE_RE.search(rel_text) or not NUCLEAR_WOOL_RE.search(rel_text))
                )
                if not is_downgrade_release and score >= threshold:
                    alerts.append(
                        {
                            "dedupe_key": f"release:{full_name}:{rel_tag}",
                            "repo_full_name": full_name,
                            "event_type": "new_release",
                            "vendor": vendor,
                            "score": score,
                            "tier": tier,
                            "health_status": health,
                            "is_free": is_free_flag,
                            "priority": 3,
                            "title": f"{head_icon} [{cost_label}·{vendor}] {full_name} {rel_tag}",
                            "summary": f"{plain_summary}\n★{stars} · {score}分",
                            "html_url": curr_record["latest_release_url"] or html_url,
                        }
                    )

        # 2) 新发现的高价值“大羊毛”仓库（>= threshold）
        if not prev_record and score >= threshold:
            alerts.append(
                {
                    "dedupe_key": f"new_wool:{full_name}",
                    "repo_full_name": full_name,
                    "event_type": "new_big_wool",
                    "vendor": vendor,
                    "score": score,
                    "tier": tier,
                    "health_status": health,
                    "is_free": is_free_flag,
                    "priority": 2,
                    "title": f"{head_icon} [{cost_label}·{vendor}] {full_name}",
                    "summary": f"{plain_summary}\n★{stars} · {score}分",
                    "html_url": html_url,
                }
            )

        # 3) 盯盘/高分项目 Star 单轮暴增 (>= 50)
        if prev_record and int(curr_record.get("star_delta", 0)) >= 50 and score >= threshold:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            alerts.append(
                {
                    "dedupe_key": f"surge:{full_name}:{today}",
                    "repo_full_name": full_name,
                    "event_type": "star_surge",
                    "vendor": vendor,
                    "score": score,
                    "tier": tier,
                    "health_status": health,
                    "priority": 2,
                    "title": f"热度飙升 [{vendor}] {full_name} (+{curr_record['star_delta']}★)",
                    "summary": f"当前 {stars}★ (评分 {score}) | {desc}",
                    "html_url": html_url,
                }
            )

        # 4) 失效 / 拉闸预警变化（防止踩坑）
        if notify_outage and (score >= threshold or curr_record["is_watched"]):
            became_unhealthy = (
                health in ("warning", "expired")
                and (
                    not prev_record
                    or prev_record["health_status"] == "active"
                    or prev_record["health_reason"] != curr_record["health_reason"]
                )
            )
            if became_unhealthy:
                reason_tag = curr_record["health_reason"][:80]
                alerts.append(
                    {
                        "dedupe_key": f"outage:{full_name}:{health}:{reason_tag}",
                        "repo_full_name": full_name,
                        "event_type": "outage_warning",
                        "vendor": vendor,
                        "score": score,
                        "tier": tier,
                        "health_status": health,
                        "priority": 4,
                        "title": f"🚨 避坑/拉闸预警 [{vendor}] {full_name}",
                        "summary": f"{curr_record['health_reason']}（当前 {stars}★）",
                        "html_url": f"{html_url}/issues",
                    }
                )

        return alerts
