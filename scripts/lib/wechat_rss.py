"""Query a rolling local archive of WeChat articles from RSS or Atom feeds."""

import hashlib
import json
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import cache, dates, http, relevance, storage
from .wechat_article import article_url, clean, identity, publication_date, short_chinese_topic

# Public feeds listed at https://wechat2rss.xlab.app/list/all
DEFAULT_FEEDS = (
    ("机器之心", "https://wechat2rss.xlab.app/feed/51e92aad2728acdd1fda7314be32b16639353001.xml"),
    ("量子位", "https://wechat2rss.xlab.app/feed/7131b577c61365cb47e81000738c10d872685908.xml"),
    ("新智元", "https://wechat2rss.xlab.app/feed/ede30346413ea70dbef5d485ea5cbb95cca446e7.xml"),
    ("极客公园", "https://wechat2rss.xlab.app/feed/1a5aec98e71c707c8ca092bc2c255b9d4bac477d.xml"),
    ("PaperWeekly", "https://wechat2rss.xlab.app/feed/3be891c2f4e526629ab055a297cc2cd6c1f0a563.xml"),
)
REFRESH_SECONDS = 6 * 3600
Feed = Tuple[str, str]


def configured_feeds(config: Dict[str, Any]) -> List[Feed]:
    raw = (config.get("WECHAT_RSS_FEEDS") or "").strip()
    if not raw:
        return list(DEFAULT_FEEDS)
    if raw.lower() in ("off", "false", "none", "0"):
        return []
    feeds = {}
    for pair in raw.split(","):
        label, _, url = pair.partition("|")
        url = url.strip()
        try:
            parts = urlsplit(url)
            valid = parts.scheme in ("https", "http") and parts.hostname and not parts.username
        except ValueError:
            valid = False
        if not valid or not label.strip():
            raise ValueError("WECHAT_RSS_FEEDS 应按 名称|地址 填写，多个订阅用英文逗号分隔")
        feeds[url] = label.strip()
    return [(label, url) for url, label in feeds.items()]


def parse_feed(body: str) -> List[dict]:
    if not body or len(body) > 12000000 or "<!doctype" in body.lower():
        raise ValueError("RSS 内容异常")
    root = ET.fromstring(body)
    items = []
    for entry in root.iter():
        if entry.tag.split("}")[-1] not in ("item", "entry"):
            continue
        fields = {}
        for child in entry:
            key = child.tag.split("}")[-1]
            if key == "link" and child.attrib.get("rel", "alternate") != "alternate":
                continue
            fields[key] = (child.text or "").strip() or child.attrib.get("href", "")
        url = article_url(fields.get("link"))
        title = clean(fields.get("title"))
        date = publication_date(fields.get("pubDate") or fields.get("published")
                                or fields.get("date") or fields.get("updated"))
        if not url or not date or not title:
            continue
        summary = clean(fields.get("description") or fields.get("summary"))
        text = clean(fields.get("encoded") or fields.get("content"))
        items.append({"url": url, "title": title, "date": date,
                      "text": (summary + " " + text).strip()[:24000]})
    if not items:
        raise ValueError("RSS 没有可识别的带日期微信文章")
    return items


def _read(path: Path) -> List[dict]:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(items, list):
            return [i for i in items if isinstance(i, dict) and article_url(i.get("url"))
                    and all(isinstance(i.get(k), str) for k in ("title", "date", "text"))]
    except (OSError, ValueError):
        pass
    return []


def _write(path: Path, items: List[dict]) -> None:
    with tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()


def _update(feed: Feed, directory: Optional[Path], refresh: bool, deadline: float):
    label, url = feed
    path = directory / (hashlib.sha256(url.encode()).hexdigest() + ".json") if directory else None
    today = datetime.now(dates.CST).date()
    cutoff = (today - timedelta(days=29)).isoformat()
    previous = _read(path) if path else []
    articles = {identity(a["url"]): a for a in previous if cutoff <= a["date"] <= today.isoformat()}
    warning = ""
    try:
        fresh = bool(path and articles and time.time() - path.stat().st_mtime < REFRESH_SECONDS)
        if refresh or not fresh:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            body = http.get_text(url, headers=http.browser_headers(), timeout=min(12, remaining), retries=1)
            current = parse_feed(body)
            for a in current:
                if cutoff <= a["date"] <= today.isoformat():
                    articles[identity(a["url"])] = a
            if path:
                try:
                    _write(path, list(articles.values()))
                except OSError:
                    warning = f"{label} 本地索引写入失败"
    except (ValueError, OSError, LookupError, ET.ParseError, http.HTTPError) as exc:
        reason = "解析失败" if isinstance(exc, (ValueError, LookupError, ET.ParseError)) else "获取失败"
        warning = f"{label} {reason}" + ("，使用本地记录" if articles else "")
    return [dict(item, source_name=label) for item in articles.values()], warning


def collect(feeds: List[Feed], *, refresh: bool = False, no_cache: bool = False):
    """Fetch each feed independently. Store only public article data, never the feed URL."""
    notes = []
    directory = None
    if not feeds:
        return [], notes
    if not no_cache:
        try:
            cache.ensure_cache_dir()
            folder = cache.CACHE_DIR / "wechat-rss"
            storage.ensure_writable_directory(folder, private=True)
            directory = folder
        except OSError:
            notes.append("微信 RSS 本地索引不可写，本次仅读取在线订阅")
    articles = {}
    deadline = time.monotonic() + 16
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_update, feed, directory, refresh, deadline) for feed in feeds]
        for future in futures:
            items, warning = future.result()
            if warning:
                notes.append(warning)
            for item in items:
                articles.setdefault(identity(item["url"]), item)
    return list(articles.values()), notes


def coverage(items: List[dict], feeds: List[Feed]) -> str:
    labels = list(dict.fromkeys(item["source_name"] for item in items))
    if not items:
        return f"微信 RSS 的 {len(feeds)} 个订阅源暂无近 30 天的可用文章"
    days = [item["date"] for item in items]
    return (f"微信 RSS 仅覆盖 {len(labels)}/{len(feeds)} 个订阅源（{'、'.join(labels)}），"
            f"收录 {len(items)} 篇，日期从 {min(days)} 至 {max(days)}")


def search(items: List[dict], topic: str, from_date: str, to_date: str) -> List[dict]:
    """Require a topical match. Keep only a short excerpt around a body hit."""
    results = []
    for item in items:
        if not from_date <= item["date"] <= to_date:
            continue
        text = item["text"]
        pos = text.casefold().find(topic.casefold())
        # Short CJK topics need a phrase match. “量子位” alone must not
        # count as evidence for “量子计算” even with optional segmentation.
        if pos < 0 and short_chinese_topic(topic):
            if topic not in re.sub(r"\s+", "", item["title"]):
                match = re.search(r"\s*".join(topic), text)
                if not match:
                    continue
                pos = match.start()
        elif pos < 0 and " " in topic:
            parts = [text.casefold().find(word.casefold()) for word in topic.split()]
            start_hits = [p for p in parts if p >= 0]
            if start_hits:
                pos = min(start_hits)
        start = max(0, pos - 65)
        snippet = text[start:start + 220]
        value = relevance.token_overlap_relevance(topic, item["title"] + " " + snippet)
        if value < 0.3:
            continue
        results.append({
            "title": item["title"], "snippet": snippet, "source_name": item["source_name"],
            "url": item["url"], "date": item["date"], "date_confidence": "high",
            "source": "wechat-rss", "engagement": {}, "wechat_id": "",
        })
    return results
