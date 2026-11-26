"""GitHub REST API 客户端：内置 Token 认证、ETag 条件请求缓存与限流保护。"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from storage import RadarStorage

GITHUB_API_BASE = "https://api.github.com"


class GitHubRateLimitError(RuntimeError):
    """GitHub API 触发限流时抛出的异常。"""


class GitHubClient:
    """面向监测任务的轻量 GitHub REST v3 客户端。"""

    def __init__(self, storage: RadarStorage, token: str = "", timeout: float = 15.0) -> None:
        self.storage = storage
        self.token = token.strip()
        self.timeout = timeout
        self.rate_remaining: int = -1
        self.rate_limit: int = -1
        self.rate_reset: int = 0
        self.search_remaining: int = -1
        self.search_limit: int = -1

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": "AI-WoolRadar/1.0 (+https://github.com)",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def _update_rate_headers(self, headers: Any, url: str = "") -> None:
        is_search = "/search/" in url
        try:
            rem = int(headers["X-RateLimit-Remaining"]) if "X-RateLimit-Remaining" in headers else None
            lim = int(headers["X-RateLimit-Limit"]) if "X-RateLimit-Limit" in headers else None
            rst = int(headers["X-RateLimit-Reset"]) if "X-RateLimit-Reset" in headers else None
            if is_search:
                if rem is not None:
                    self.search_remaining = rem
                if lim is not None:
                    self.search_limit = lim
            else:
                if rem is not None:
                    self.rate_remaining = rem
                if lim is not None:
                    self.rate_limit = lim
                if rst is not None:
                    self.rate_reset = rst
        except (TypeError, ValueError):
            pass

    def get_json(self, path_or_url: str, use_etag: bool = True) -> Any:
        url = path_or_url if path_or_url.startswith("http") else f"{GITHUB_API_BASE}{path_or_url}"
        extra: dict[str, str] = {}
        cached = self.storage.get_http_cache(url) if use_etag else None
        if cached and cached.get("etag"):
            extra["If-None-Match"] = cached["etag"]

        last_exc: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(url, headers=self._headers(extra), method="GET")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self._update_rate_headers(resp.headers, url)
                    raw = resp.read().decode("utf-8", errors="replace")
                    if use_etag:
                        etag = resp.headers.get("ETag", "")
                        lm = resp.headers.get("Last-Modified", "")
                        if etag or lm:
                            self.storage.set_http_cache(url, etag, lm, raw)
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as exc:
                self._update_rate_headers(exc.headers, url)
                if exc.code == 304 and cached and cached.get("body_json"):
                    return json.loads(cached["body_json"])
                if exc.code in (403, 429):
                    body = exc.read().decode("utf-8", errors="replace")
                    is_search = "/search/" in url
                    zero_rem = (self.search_remaining == 0) if is_search else (self.rate_remaining == 0)
                    if "rate limit" in body.lower() or zero_rem:
                        raise GitHubRateLimitError(f"GitHub API 限流 ({exc.code}): {body[:180]}")
                if exc.code == 404:
                    return None
                if exc.code >= 500 and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"GitHub API 请求失败 ({exc.code}) {url}: {exc.reason}")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"网络连接 GitHub 失败 {url}: {exc}")
        raise RuntimeError(f"网络连接 GitHub 失败 {url}: {last_exc}")

    def get_raw_text(self, url: str) -> str:
        req = urllib.request.Request(
            url,
            headers=self._headers({"Accept": "application/vnd.github.raw+json"}),
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self._update_rate_headers(resp.headers, url)
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            self._update_rate_headers(exc.headers, url)
            if exc.code == 404:
                return ""
            raise RuntimeError(f"读取文件失败 ({exc.code}) {url}")

    def search_repositories(
        self, query: str, sort: str = "updated", per_page: int = 12
    ) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode(
            {
                "q": query,
                "sort": sort,
                "order": "desc",
                "per_page": str(min(max(per_page, 1), 30)),
            }
        )
        data = self.get_json(f"/search/repositories?{params}", use_etag=False)
        if not data or "items" not in data:
            return []
        return list(data["items"])

    def get_repo(self, full_name: str) -> dict[str, Any] | None:
        return self.get_json(f"/repos/{full_name}", use_etag=True)

    def get_latest_release(self, full_name: str) -> dict[str, Any] | None:
        data = self.get_json(f"/repos/{full_name}/releases?per_page=1", use_etag=True)
        if isinstance(data, list) and data:
            return data[0]
        return None

    def get_latest_commit(self, full_name: str, default_branch: str = "main") -> dict[str, Any] | None:
        data = self.get_json(
            f"/repos/{full_name}/commits?sha={urllib.parse.quote(default_branch)}&per_page=1",
            use_etag=True,
        )
        if isinstance(data, list) and data:
            return data[0]
        return None

    def get_recent_issues(self, full_name: str, per_page: int = 8) -> list[dict[str, Any]]:
        data = self.get_json(
            f"/repos/{full_name}/issues?state=open&sort=updated&direction=desc&per_page={per_page}",
            use_etag=True,
        )
        if not isinstance(data, list):
            return []
        # 过滤掉 Pull Request，只看真实 Issue 反馈
        return [item for item in data if "pull_request" not in item]

    def get_user_repos(self, username: str, per_page: int = 10) -> list[dict[str, Any]]:
        data = self.get_json(
            f"/users/{urllib.parse.quote(username)}/repos?sort=pushed&direction=desc&per_page={per_page}",
            use_etag=True,
        )
        return list(data) if isinstance(data, list) else []

    def get_readme_excerpt(self, full_name: str, max_chars: int = 1200) -> str:
        try:
            text = self.get_raw_text(f"{GITHUB_API_BASE}/repos/{full_name}/readme")
            if not text:
                return ""
            # 清理多余空白，截取首屏精华
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            cleaned = "\n".join(lines[:18])
            return cleaned[:max_chars]
        except Exception:
            return ""

    def check_rate_limit(self) -> dict[str, Any]:
        data = self.get_json("/rate_limit", use_etag=False)
        if not data:
            return {"core": {}, "search": {}}
        resources = data.get("resources", {})
        core = resources.get("core", {})
        search = resources.get("search", {})
        self.rate_remaining = int(core.get("remaining", -1))
        self.rate_limit = int(core.get("limit", -1))
        return {"core": core, "search": search, "authenticated": bool(self.token)}
