"""可选的 Apify 数据路径：微博、知乎、抖音的免登录关键词搜索。

只在配置了 ``APIFY_TOKEN``（或 ``APIFY_API_TOKEN``）时生效，默认关闭。
每个平台在登录态路径（Cookie / 浏览器登录态）没有结果、且尚未退到热榜或
公开搜索兜底之前，最多发起一次同步请求；按保存的条数计费，不自动重试。
请求失败或没有结果时返回空列表，由各平台继续走原有的兜底路径。

数据来源（Apify Store 上的公开 Actor）：
- 微博：``khadinakbar/weibo-scraper``，``mode=searchPosts``
- 知乎：``khadinakbar/zhihu-scraper``，``mode=search``
- 抖音：``khadinakbar/douyin-search-scraper``
"""

import functools
import math
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.request import HTTPRedirectHandler, build_opener

from . import http
from .wechat_article import publication_date

API_BASE = "https://api.apify.com/v2/acts"
TIMEOUT = 60
TOKEN_KEYS = ("APIFY_TOKEN", "APIFY_API_TOKEN")

ACTORS = {
    "weibo": "khadinakbar~weibo-scraper",
    "zhihu": "khadinakbar~zhihu-scraper",
    "douyin": "khadinakbar~douyin-search-scraper",
}
LABELS = {"weibo": "微博", "zhihu": "知乎", "douyin": "抖音"}


class _NoRedirect(HTTPRedirectHandler):
    """Never forward a paid request's bearer token to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def token_from_config(config: Dict[str, Any]) -> Optional[str]:
    for key in TOKEN_KEYS:
        value = str(config.get(key) or "").strip()
        if value:
            return value
    return None


def _int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


_local = threading.local()
RESPONSE_GRACE = 3    # HTTP wait beyond the server-side run timeout
DEADLINE_MARGIN = 5   # time left before the platform deadline for fallback
MIN_TIMEOUT = 5       # do not start a paid run with less time than this


@contextmanager
def deadline(at: float):
    """Set the monotonic deadline of the current platform for this thread."""
    previous = getattr(_local, "at", None)
    _local.at = at if previous is None else min(previous, at)
    try:
        yield
    finally:
        _local.at = previous


_POSITIONS = {"weibo": 6, "zhihu": 5, "douyin": 5}


def limit_direct_call(platform: str):
    """Give direct adapter calls the same time budget as their depth profile."""
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            position = _POSITIONS[platform]
            apify_token = args[position] if len(args) > position else kwargs.get("apify_token")
            if not apify_token or getattr(_local, "at", None) is not None:
                return fn(*args, **kwargs)
            from . import pipeline
            depth = args[3] if len(args) > 3 else kwargs.get("depth", "default")
            profile = pipeline.TIMEOUT_PROFILES.get(depth, pipeline.TIMEOUT_PROFILES["default"])
            with deadline(time.monotonic() + profile[f"{platform}_future"]):
                return fn(*args, **kwargs)
        return wrapped
    return decorate


def _time_limits(platform: str):
    """Return (run timeout, HTTP timeout), or (0, 0) if too little time remains."""
    at = getattr(_local, "at", None)
    if at is None:
        # Outside a pipeline or adapter call, assume the shortest platform budget.
        at = time.monotonic() + 30
    remaining = at - time.monotonic()
    run_timeout = min(TIMEOUT, int(math.floor(remaining - DEADLINE_MARGIN - RESPONSE_GRACE)))
    if run_timeout < MIN_TIMEOUT:
        return 0, 0
    return run_timeout, run_timeout + RESPONSE_GRACE


def _post_bounded(url: str, payload: Dict[str, Any], headers: Dict[str, str], http_timeout: int) -> Any:
    """Enforce a total wall-clock limit; socket timeouts apply per operation."""
    box: Dict[str, Any] = {}

    def call():
        try:
            box["data"] = http.post(url, json_data=payload, headers=headers, timeout=http_timeout,
                                    retries=1, opener=build_opener(_NoRedirect()))
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=call, name="last30days-apify", daemon=True)
    thread.start()
    thread.join(http_timeout)
    if thread.is_alive():
        raise http.HTTPError("Apify request timed out")
    if "error" in box:
        raise box["error"]
    return box.get("data")


def _run(platform: str, payload: Dict[str, Any], token: str, limit: int) -> List[Dict[str, Any]]:
    """One synchronous run; returns dataset rows. Never raises, never logs the token."""
    label = LABELS[platform]
    run_timeout, http_timeout = _time_limits(platform)
    if not run_timeout:
        sys.stderr.write(f"[{label}] 剩余时间不足，跳过 Apify 搜索，继续使用原有路径\n")
        return []
    url = (
        f"{API_BASE}/{ACTORS[platform]}/run-sync-get-dataset-items"
        f"?timeout={run_timeout}&maxItems={max(1, int(limit))}&format=json"
    )
    headers = http.browser_headers(accept="json", extra={"Authorization": f"Bearer {token}"})
    try:
        data = _post_bounded(url, payload, headers, http_timeout)
    except Exception as exc:
        code = getattr(exc, "status_code", None)
        reason = f"HTTP {code}" if code else "请求失败或超时"
        sys.stderr.write(f"[{label}] Apify 搜索{reason}，继续使用原有路径\n")
        return []
    if not isinstance(data, list):
        sys.stderr.write(f"[{label}] Apify 返回格式异常，继续使用原有路径\n")
        return []
    return [row for row in data if isinstance(row, dict)]


def _window_days(from_date: str, to_date: str) -> Optional[int]:
    try:
        start = datetime.strptime(from_date, "%Y-%m-%d")
        end = datetime.strptime(to_date, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return (end - start).days


def _engagement(counts: Dict[str, Optional[int]]) -> Optional[Dict[str, int]]:
    if all(v is None for v in counts.values()):
        return None
    return {k: (v or 0) for k, v in counts.items()}


def _tags(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [_text(h) for h in value if _text(h)][:10]


# --- 微博 -------------------------------------------------------------------

def parse_weibo(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if row.get("recordType") not in (None, "post"):
        return None
    text = _text(row.get("text"))
    url = _text(row.get("sourceUrl"))
    if not text or "weibo.c" not in url:
        return None
    date = publication_date(row.get("publishedAt"))
    if not date and row.get("createdAtRaw"):
        from . import weibo
        date = weibo._parse_weibo_date(row.get("createdAtRaw"))
    return {
        "text": text,
        "url": url,
        "author_handle": _text(row.get("authorName")),
        "author_id": _text(row.get("authorId")),
        "date": date,
        "engagement": _engagement({
            "reposts": _int(row.get("repostsCount")),
            "comments": _int(row.get("commentsCount")),
            "likes": _int(row.get("likesCount")),
        }),
        "hashtags": _tags(row.get("hashtags")),
        "source": "apify",
    }


def search_weibo(topic: str, limit: int, token: Optional[str]) -> List[Dict[str, Any]]:
    if not token or not topic.strip():
        return []
    payload = {
        "mode": "searchPosts",
        "searchQueries": [topic.strip()],
        "maxResults": max(1, int(limit)),
        "maxPages": max(1, (int(limit) + 9) // 10),
    }
    items = [i for i in map(parse_weibo, _run("weibo", payload, token, limit)) if i]
    if items:
        sys.stderr.write(f"[微博] Apify 获取 {len(items)} 条结果\n")
    return items


# --- 知乎 -------------------------------------------------------------------

def parse_zhihu(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    title = _text(row.get("title")) or _text(row.get("questionTitle"))
    url = _text(row.get("url"))
    if not title or "zhihu.com" not in url:
        return None
    excerpt = _text(row.get("excerpt")) or _text(row.get("contentText"))
    return {
        "title": title,
        "excerpt": excerpt[:300],
        "url": url,
        "author": _text(row.get("authorName")),
        "date": publication_date(row.get("createdAt")),
        "content_type": _text(row.get("recordType")),
        "engagement": _engagement({
            "voteups": _int(row.get("voteupCount")),
            "comments": _int(row.get("commentCount")),
            "collects": _int(row.get("favoriteCount")),
        }),
        "source": "apify",
    }


def search_zhihu(topic: str, limit: int, token: Optional[str]) -> List[Dict[str, Any]]:
    if not token or not topic.strip():
        return []
    payload = {
        "mode": "search",
        "searchQueries": [topic.strip()],
        "maxItems": max(1, int(limit)),
        "searchSort": "relevance",
    }
    items = [i for i in map(parse_zhihu, _run("zhihu", payload, token, limit)) if i]
    if items:
        sys.stderr.write(f"[知乎] Apify 获取 {len(items)} 条结果\n")
    return items


# --- 抖音 -------------------------------------------------------------------

def parse_douyin(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    aweme_id = _text(row.get("awemeId"))
    url = _text(row.get("videoPageUrl")) or (f"https://www.douyin.com/video/{aweme_id}" if aweme_id else "")
    if not url or "douyin.com" not in url:
        return None
    return {
        "text": _text(row.get("title")),
        "url": url,
        "author_name": _text(row.get("authorNickname")),
        "author_id": _text(row.get("authorUid")) or _text(row.get("authorSecUid")),
        "date": publication_date(row.get("publishedAt")),
        "engagement": _engagement({
            "views": _int(row.get("playCount")),
            "likes": _int(row.get("likeCount")),
            "comments": _int(row.get("commentCount")),
            "shares": _int(row.get("shareCount")),
        }),
        "hashtags": _tags(row.get("hashtags")),
        "duration": _int(row.get("durationSeconds")) or None,
        "source": "apify",
    }


def search_douyin(topic: str, limit: int, token: Optional[str],
                  from_date: str = "", to_date: str = "") -> List[Dict[str, Any]]:
    if not token or not topic.strip():
        return []
    days = _window_days(from_date, to_date)
    if days is None or days > 7:
        publish_time = "month"
    elif days > 1:
        publish_time = "week"
    else:
        publish_time = "day"
    payload = {
        "searchQueries": [topic.strip()],
        "maxResults": max(2, int(limit)),
        "sortBy": "relevance",
        "publishTime": publish_time,
    }
    items = [i for i in map(parse_douyin, _run("douyin", payload, token, limit)) if i]
    if items:
        sys.stderr.write(f"[抖音] Apify 获取 {len(items)} 条结果\n")
    return items
