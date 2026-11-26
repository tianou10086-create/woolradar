"""SQLite 持久化存储层：配置、盯盘列表、仓库情报、推送事件日志与 API 配额快照。"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from config import (
    DATA_DIR,
    DB_PATH,
    DEFAULT_DISCOVERY_QUERIES,
    DEFAULT_SETTINGS,
    DEFAULT_WATCH_AUTHORS,
    DEFAULT_WATCH_REPOS,
)


def utc_now_iso() -> str:
    """返回当前 UTC ISO-8601 时间字符串。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RadarStorage:
    """线程安全的本地 SQLite 存储封装。"""

    def __init__(self, db_path: Path | None = None) -> None:
        env_db = os.environ.get("WOOLRADAR_DB_PATH", "").strip()
        resolved = Path(db_path) if db_path else (Path(env_db) if env_db else DB_PATH)
        self.db_path = resolved
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()
        self._seed_defaults()

    def checkpoint_for_snapshot(self) -> None:
        """将 SQLite WAL 日志合并回主库文件，便于云端单文件提交持久保存。"""
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0)
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("PRAGMA journal_mode=DELETE")
                conn.commit()
            finally:
                conn.close()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watch_repos (
                    full_name TEXT PRIMARY KEY,
                    vendor TEXT NOT NULL DEFAULT 'Multi',
                    note TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    added_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watch_authors (
                    username TEXT PRIMARY KEY,
                    note TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    added_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS discovery_queries (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    vendor_hint TEXT NOT NULL DEFAULT 'Multi',
                    query TEXT NOT NULL,
                    sort TEXT NOT NULL DEFAULT 'updated',
                    min_stars INTEGER NOT NULL DEFAULT 20,
                    recent_days INTEGER NOT NULL DEFAULT 30,
                    enabled INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS repos (
                    full_name TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    name TEXT NOT NULL,
                    html_url TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    vendor TEXT NOT NULL DEFAULT 'Multi',
                    stars INTEGER NOT NULL DEFAULT 0,
                    prev_stars INTEGER NOT NULL DEFAULT 0,
                    star_delta INTEGER NOT NULL DEFAULT 0,
                    forks INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT '',
                    pushed_at TEXT NOT NULL DEFAULT '',
                    latest_release_tag TEXT NOT NULL DEFAULT '',
                    latest_release_name TEXT NOT NULL DEFAULT '',
                    latest_release_at TEXT NOT NULL DEFAULT '',
                    latest_release_url TEXT NOT NULL DEFAULT '',
                    latest_release_body TEXT NOT NULL DEFAULT '',
                    latest_commit_sha TEXT NOT NULL DEFAULT '',
                    latest_commit_msg TEXT NOT NULL DEFAULT '',
                    score INTEGER NOT NULL DEFAULT 0,
                    tier TEXT NOT NULL DEFAULT 'B',
                    score_reasons_json TEXT NOT NULL DEFAULT '[]',
                    health_status TEXT NOT NULL DEFAULT 'active',
                    health_reason TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL DEFAULT 'discovery',
                    is_watched INTEGER NOT NULL DEFAULT 0,
                    is_ignored INTEGER NOT NULL DEFAULT 0,
                    is_starred INTEGER NOT NULL DEFAULT 0,
                    readme_excerpt TEXT NOT NULL DEFAULT '',
                    issues_summary_json TEXT NOT NULL DEFAULT '[]',
                    first_seen_at TEXT NOT NULL,
                    last_scanned_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_key TEXT UNIQUE NOT NULL,
                    repo_full_name TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    tier TEXT NOT NULL,
                    health_status TEXT NOT NULL DEFAULT 'active',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    html_url TEXT NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    notified_channels_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS http_cache (
                    url TEXT PRIMARY KEY,
                    etag TEXT NOT NULL DEFAULT '',
                    last_modified TEXT NOT NULL DEFAULT '',
                    body_json TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'running',
                    scanned_count INTEGER NOT NULL DEFAULT 0,
                    high_value_count INTEGER NOT NULL DEFAULT 0,
                    new_alerts_count INTEGER NOT NULL DEFAULT 0,
                    rate_remaining INTEGER NOT NULL DEFAULT -1,
                    rate_limit INTEGER NOT NULL DEFAULT -1,
                    error_message TEXT NOT NULL DEFAULT ''
                );
                """
            )

    def _seed_defaults(self) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                    (k, json.dumps(v, ensure_ascii=False), now),
                )
            for repo in DEFAULT_WATCH_REPOS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO watch_repos(full_name, vendor, note, enabled, added_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        repo["full_name"],
                        repo.get("vendor", "Multi"),
                        repo.get("note", ""),
                        1 if repo.get("enabled", True) else 0,
                        now,
                    ),
                )
            for author in DEFAULT_WATCH_AUTHORS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO watch_authors(username, note, enabled, added_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        author["username"],
                        author.get("note", ""),
                        1 if author.get("enabled", True) else 0,
                        now,
                    ),
                )
            for q in DEFAULT_DISCOVERY_QUERIES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO discovery_queries(
                        id, name, vendor_hint, query, sort, min_stars, recent_days, enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        q["id"],
                        q["name"],
                        q.get("vendor_hint", "Multi"),
                        q["query"],
                        q.get("sort", "updated"),
                        int(q.get("min_stars", 20)),
                        int(q.get("recent_days", 30)),
                        1 if q.get("enabled", True) else 0,
                    ),
                )

    # ---------- Settings ----------

    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
            for r in rows:
                try:
                    result[r["key"]] = json.loads(r["value_json"])
                except json.JSONDecodeError:
                    pass
        # 支持环境变量覆盖（便于 GitHub Actions / 云端容器 / Termux 免改库直接配置）
        env_map = {
            "WOOLRADAR_GITHUB_TOKEN": "github_token",
            "GITHUB_TOKEN": "github_token",
            "WOOLRADAR_PUSHPLUS_TOKEN": "webhook_pushplus_token",
            "WOOLRADAR_SERVERCHAN_KEY": "webhook_serverchan_key",
            "WOOLRADAR_WXPUSHER_TOKEN": "webhook_wxpusher_app_token",
            "WOOLRADAR_WXPUSHER_UID": "webhook_wxpusher_uid",
            "WOOLRADAR_BARK_URL": "webhook_bark_url",
            "WOOLRADAR_TG_TOKEN": "webhook_telegram_token",
            "WOOLRADAR_TG_CHAT_ID": "webhook_telegram_chat_id",
            "WOOLRADAR_FEISHU_URL": "webhook_feishu_url",
            "WOOLRADAR_DINGTALK_URL": "webhook_dingtalk_url",
            "WOOLRADAR_WECOM_URL": "webhook_wecom_url",
            "WOOLRADAR_WECOM_BOT_ID": "wecom_aibot_id",
            "WOOLRADAR_WECOM_BOT_SECRET": "wecom_aibot_secret",
            "WOOLRADAR_WECOM_CHATID": "wecom_aibot_chatid",
            "WOOLRADAR_WECOM_GROUP_CHATID": "wecom_aibot_group_chatid",
            "WOOLRADAR_WECOM_PUSH_MODE": "wecom_aibot_push_mode",
            "WOOLRADAR_DISCORD_URL": "webhook_discord_url",
        }
        for env_key, setting_key in env_map.items():
            val = os.environ.get(env_key, "").strip()
            if val and not str(result.get(setting_key) or "").strip():
                result[setting_key] = val
        if os.environ.get("WOOLRADAR_MIN_SCORE", "").strip().isdigit():
            result["min_alert_score"] = int(os.environ["WOOLRADAR_MIN_SCORE"].strip())
        periodic_env = os.environ.get("WOOLRADAR_NOTIFY_PERIODIC_DIGEST", "").strip().lower()
        if periodic_env in ("true", "1", "yes"):
            result["notify_periodic_digest"] = True
        elif periodic_env in ("false", "0", "no"):
            result["notify_periodic_digest"] = False
        return result

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            for k, v in patch.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                conn.execute(
                    """
                    INSERT INTO settings(key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                    """,
                    (k, json.dumps(v, ensure_ascii=False), now),
                )
        return self.get_settings()

    # ---------- Watchlists ----------

    def list_watch_repos(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM watch_repos"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY added_at DESC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def upsert_watch_repo(self, full_name: str, vendor: str = "Multi", note: str = "", enabled: bool = True) -> None:
        clean = full_name.strip().strip("/")
        if clean.startswith("https://github.com/"):
            clean = clean.replace("https://github.com/", "").split("#")[0].split("?")[0]
            parts = clean.split("/")
            if len(parts) >= 2:
                clean = f"{parts[0]}/{parts[1]}"
        if "/" not in clean:
            raise ValueError("仓库名称格式必须为 owner/repo")
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO watch_repos(full_name, vendor, note, enabled, added_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(full_name) DO UPDATE SET
                    vendor=excluded.vendor,
                    note=excluded.note,
                    enabled=excluded.enabled
                """,
                (clean, vendor, note, 1 if enabled else 0, now),
            )
            conn.execute(
                "UPDATE repos SET is_watched = ? WHERE lower(full_name) = lower(?)",
                (1 if enabled else 0, clean),
            )

    def remove_watch_repo(self, full_name: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM watch_repos WHERE lower(full_name) = lower(?)", (full_name,))
            conn.execute("UPDATE repos SET is_watched = 0 WHERE lower(full_name) = lower(?)", (full_name,))

    def list_watch_authors(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM watch_authors"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY added_at DESC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def upsert_watch_author(self, username: str, note: str = "", enabled: bool = True) -> None:
        clean = username.strip().lstrip("@").strip("/")
        if clean.startswith("https://github.com/"):
            clean = clean.replace("https://github.com/", "").split("/")[0]
        if not clean or "/" in clean:
            raise ValueError("GitHub 用户名格式无效")
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO watch_authors(username, note, enabled, added_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET note=excluded.note, enabled=excluded.enabled
                """,
                (clean, note, 1 if enabled else 0, now),
            )

    def remove_watch_author(self, username: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM watch_authors WHERE lower(username) = lower(?)", (username,))

    def list_discovery_queries(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM discovery_queries"
        if enabled_only:
            sql += " WHERE enabled = 1"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def toggle_discovery_query(self, query_id: str, enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE discovery_queries SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, query_id),
            )

    # ---------- Repos ----------

    def get_repo(self, full_name: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM repos WHERE lower(full_name) = lower(?)", (full_name,)
            ).fetchone()
            return self._decode_repo(row) if row else None

    def upsert_repo(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        existing = self.get_repo(data["full_name"])
        first_seen = existing["first_seen_at"] if existing else now
        prev_stars = existing["stars"] if existing else int(data.get("stars", 0))
        new_stars = int(data.get("stars", 0))
        star_delta = max(0, new_stars - prev_stars) if existing else 0
        # 保留手动屏蔽和收藏标记
        is_ignored = existing["is_ignored"] if existing else 0
        is_starred = existing["is_starred"] if existing else 0

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO repos(
                    full_name, owner, name, html_url, description, vendor,
                    stars, prev_stars, star_delta, forks, created_at, pushed_at,
                    latest_release_tag, latest_release_name, latest_release_at,
                    latest_release_url, latest_release_body,
                    latest_commit_sha, latest_commit_msg,
                    score, tier, score_reasons_json,
                    health_status, health_reason,
                    source_type, is_watched, is_ignored, is_starred,
                    readme_excerpt, issues_summary_json,
                    first_seen_at, last_scanned_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?
                )
                ON CONFLICT(full_name) DO UPDATE SET
                    html_url=excluded.html_url,
                    description=excluded.description,
                    vendor=excluded.vendor,
                    stars=excluded.stars,
                    prev_stars=excluded.prev_stars,
                    star_delta=excluded.star_delta,
                    forks=excluded.forks,
                    pushed_at=excluded.pushed_at,
                    latest_release_tag=excluded.latest_release_tag,
                    latest_release_name=excluded.latest_release_name,
                    latest_release_at=excluded.latest_release_at,
                    latest_release_url=excluded.latest_release_url,
                    latest_release_body=excluded.latest_release_body,
                    latest_commit_sha=excluded.latest_commit_sha,
                    latest_commit_msg=excluded.latest_commit_msg,
                    score=excluded.score,
                    tier=excluded.tier,
                    score_reasons_json=excluded.score_reasons_json,
                    health_status=excluded.health_status,
                    health_reason=excluded.health_reason,
                    source_type=excluded.source_type,
                    is_watched=excluded.is_watched,
                    readme_excerpt=excluded.readme_excerpt,
                    issues_summary_json=excluded.issues_summary_json,
                    last_scanned_at=excluded.last_scanned_at
                """,
                (
                    data["full_name"],
                    data["owner"],
                    data["name"],
                    data["html_url"],
                    data.get("description") or "",
                    data.get("vendor", "Multi"),
                    new_stars,
                    prev_stars,
                    star_delta,
                    int(data.get("forks", 0)),
                    data.get("created_at") or "",
                    data.get("pushed_at") or "",
                    data.get("latest_release_tag") or "",
                    data.get("latest_release_name") or "",
                    data.get("latest_release_at") or "",
                    data.get("latest_release_url") or "",
                    data.get("latest_release_body") or "",
                    data.get("latest_commit_sha") or "",
                    data.get("latest_commit_msg") or "",
                    int(data.get("score", 0)),
                    data.get("tier", "B"),
                    json.dumps(data.get("score_reasons", []), ensure_ascii=False),
                    data.get("health_status", "active"),
                    data.get("health_reason", ""),
                    data.get("source_type", "discovery"),
                    1 if data.get("is_watched") else 0,
                    is_ignored,
                    is_starred,
                    data.get("readme_excerpt") or "",
                    json.dumps(data.get("issues_summary", []), ensure_ascii=False),
                    first_seen,
                    now,
                ),
            )
        return self.get_repo(data["full_name"])  # type: ignore[return-value]

    def list_repos(
        self,
        vendor: str = "ALL",
        min_score: int = 0,
        max_score: int | None = None,
        health: str | None = None,
        watched_only: bool = False,
        include_ignored: bool = False,
        search: str = "",
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if not include_ignored:
            clauses.append("is_ignored = 0")
        if vendor and vendor != "ALL":
            clauses.append("(vendor = ? OR vendor = 'Multi')")
            params.append(vendor)
        if min_score > 0:
            clauses.append("score >= ?")
            params.append(min_score)
        if max_score is not None:
            clauses.append("score <= ?")
            params.append(max_score)
        if health:
            clauses.append("health_status = ?")
            params.append(health)
        if watched_only:
            clauses.append("is_watched = 1")
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(full_name LIKE ? OR description LIKE ? OR latest_release_name LIKE ?)")
            params.extend([like, like, like])

        sql = (
            f"SELECT * FROM repos WHERE {' AND '.join(clauses)} "
            "ORDER BY is_starred DESC, score DESC, pushed_at DESC LIMIT ?"
        )
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._decode_repo(r) for r in rows]

    def set_repo_flag(self, full_name: str, field: str, value: bool) -> None:
        if field not in ("is_ignored", "is_starred"):
            raise ValueError("Unsupported flag")
        with self._connect() as conn:
            conn.execute(
                f"UPDATE repos SET {field} = ? WHERE lower(full_name) = lower(?)",
                (1 if value else 0, full_name),
            )

    @staticmethod
    def _decode_repo(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["score_reasons"] = json.loads(d.pop("score_reasons_json", "[]"))
        except json.JSONDecodeError:
            d["score_reasons"] = []
        try:
            d["issues_summary"] = json.loads(d.pop("issues_summary_json", "[]"))
        except json.JSONDecodeError:
            d["issues_summary"] = []
        return d

    # ---------- Alerts ----------

    def has_alert(self, dedupe_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM alerts WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
            return row is not None

    def create_alert(self, alert: dict[str, Any], channels: list[str]) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO alerts(
                        dedupe_key, repo_full_name, event_type, vendor, score, tier,
                        health_status, title, summary, html_url, is_read,
                        notified_channels_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        alert["dedupe_key"],
                        alert["repo_full_name"],
                        alert["event_type"],
                        alert.get("vendor", "Multi"),
                        int(alert.get("score", 0)),
                        alert.get("tier", "A"),
                        alert.get("health_status", "active"),
                        alert["title"],
                        alert["summary"],
                        alert["html_url"],
                        json.dumps(channels, ensure_ascii=False),
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM alerts WHERE id = ?", (cur.lastrowid,)).fetchone()
                return self._decode_alert(row) if row else None
            except sqlite3.IntegrityError:
                return None

    def list_alerts(self, limit: int = 80, unread_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM alerts"
        if unread_only:
            sql += " WHERE is_read = 0"
        sql += " ORDER BY id DESC LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (limit,)).fetchall()
            return [self._decode_alert(r) for r in rows]

    def mark_alerts_read(self, alert_id: int | None = None) -> None:
        with self._connect() as conn:
            if alert_id is None:
                conn.execute("UPDATE alerts SET is_read = 1")
            else:
                conn.execute("UPDATE alerts SET is_read = 1 WHERE id = ?", (alert_id,))

    @staticmethod
    def _decode_alert(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["notified_channels"] = json.loads(d.pop("notified_channels_json", "[]"))
        except json.JSONDecodeError:
            d["notified_channels"] = []
        return d

    # ---------- HTTP ETag Cache & Scan History ----------

    def get_http_cache(self, url: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM http_cache WHERE url = ?", (url,)).fetchone()
            return dict(row) if row else None

    def set_http_cache(self, url: str, etag: str, last_modified: str, body_json: str) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO http_cache(url, etag, last_modified, body_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    etag=excluded.etag,
                    last_modified=excluded.last_modified,
                    body_json=excluded.body_json,
                    updated_at=excluded.updated_at
                """,
                (url, etag, last_modified, body_json, now),
            )

    def start_scan_run(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO scan_runs(started_at, status) VALUES (?, 'running')",
                (utc_now_iso(),),
            )
            return int(cur.lastrowid)

    def finish_scan_run(
        self,
        run_id: int,
        status: str,
        scanned_count: int,
        high_value_count: int,
        new_alerts_count: int,
        rate_remaining: int,
        rate_limit: int,
        error_message: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE scan_runs SET
                    finished_at = ?,
                    status = ?,
                    scanned_count = ?,
                    high_value_count = ?,
                    new_alerts_count = ?,
                    rate_remaining = ?,
                    rate_limit = ?,
                    error_message = ?
                WHERE id = ?
                """,
                (
                    utc_now_iso(),
                    status,
                    scanned_count,
                    high_value_count,
                    new_alerts_count,
                    rate_remaining,
                    rate_limit,
                    error_message,
                    run_id,
                ),
            )

    def get_stats(self) -> dict[str, Any]:
        settings = self.get_settings()
        threshold = int(settings.get("min_alert_score", 75))
        with self._connect() as conn:
            total_repos = conn.execute("SELECT COUNT(*) FROM repos WHERE is_ignored = 0").fetchone()[0]
            big_wool = conn.execute(
                "SELECT COUNT(*) FROM repos WHERE is_ignored = 0 AND score >= ?", (threshold,)
            ).fetchone()[0]
            s_tier = conn.execute(
                "SELECT COUNT(*) FROM repos WHERE is_ignored = 0 AND tier = 'S'"
            ).fetchone()[0]
            filtered_small = conn.execute(
                "SELECT COUNT(*) FROM repos WHERE is_ignored = 0 AND score < ?", (threshold,)
            ).fetchone()[0]
            warnings = conn.execute(
                "SELECT COUNT(*) FROM repos WHERE is_ignored = 0 AND health_status IN ('warning', 'expired')"
            ).fetchone()[0]
            unread_alerts = conn.execute("SELECT COUNT(*) FROM alerts WHERE is_read = 0").fetchone()[0]
            last_scan_row = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
            return {
                "total_repos": total_repos,
                "big_wool_count": big_wool,
                "s_tier_count": s_tier,
                "filtered_small_count": filtered_small,
                "warning_count": warnings,
                "unread_alerts": unread_alerts,
                "threshold": threshold,
                "last_scan": dict(last_scan_row) if last_scan_row else None,
            }
