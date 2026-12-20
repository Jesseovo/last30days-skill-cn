"""微信公众号搜索模块 - 搜索微信公众号文章。

Author: Jesse (https://github.com/Jesseovo)

按需尝试 TikHub 文章搜索、微信 RSS 订阅库、搜狗及公开网页搜索。
"""

import hashlib
import html as html_lib
import re
import sys
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from . import dates, http, relevance, websearch, wechat_rss, wechat_tikhub
from .wechat_article import ARTICLE_URL_PATTERN, article_url, clean as _clean, identity, short_chinese_topic

SOGOU_BASE = "https://weixin.sogou.com"
_NO_MATCH = re.compile(
    r"(?:没有找到|未找到|没有搜到|未搜到|暂无|没有)(?:与.{0,150}?)?相关的?"
    r"(?:搜索结果|结果|(?:微信)?(?:公众号)?文章)"
)


def cache_variant(config: Dict[str, Any]) -> str:
    """No credentials in report keys. Distinguish paid, free and custom feed results."""
    feeds = config.get("WECHAT_RSS_FEEDS") or "default"
    paid = wechat_tikhub.enabled(config)
    key_present = bool(config.get("TIKHUB_API_KEY")) if paid else False
    return f"wechat-v2-{paid}-{key_present}-{hashlib.sha256(feeds.encode()).hexdigest()[:16]}"


def search_wechat(
    topic: str,
    from_date: str,
    to_date: str,
    depth: str = "default",
    api_key: Optional[str] = None,
    *,
    config: Optional[Dict[str, Any]] = None,
    refresh: bool = False,
    no_cache: bool = False,
    notes: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Search articles. The retired account-search api_key is ignored."""
    config = config or {}
    if notes is None:
        notes = []
    limit_map = {"quick": 8, "default": 15, "deep": 30}
    limit = limit_map.get(depth, 15)
    pages = {"quick": 1, "default": 1, "deep": 2}.get(depth, 1)

    items = []
    if wechat_tikhub.enabled(config):
        try:
            paid = wechat_tikhub.search(topic, config.get("TIKHUB_API_KEY"), from_date, to_date, pages, notes)
            items.extend(row for row in paid if _matches(topic, row))
            if not items:
                notes.append("TikHub 未返回符合时间范围及关键词的文章")
            elif not any(row["date"] for row in items):
                notes.append("TikHub 结果缺少可确认的发布日期，继续检索")
        except http.HTTPError as exc:
            notes.append(str(exc))

    if not any(row["date"] for row in items):
        try:
            feeds = wechat_rss.configured_feeds(config)
            if feeds:
                archive, warnings = wechat_rss.collect(feeds, refresh=refresh, no_cache=no_cache)
                notes.extend(warnings)
                notes.append(wechat_rss.coverage(archive, feeds))
                items.extend(wechat_rss.search(archive, topic, from_date, to_date))
        except ValueError as exc:
            notes.append(str(exc))

    if not any(row["date"] for row in items):
        try:
            items.extend(_public_search(topic, from_date, to_date, pages, limit, notes))
        except http.HTTPError as exc:
            if not items:
                raise
            notes.append(str(exc))

    unique = {}
    for item in items:
        key = identity(item["url"])
        if key in unique and (unique[key].get("date") or not item.get("date")):
            continue
        item["relevance"] = _relevance(topic, item)
        account = item.get("source_name") or "公众号"
        item["why_relevant"] = f"微信公众号（{account}）：{item['title'][:50]}"
        unique[key] = item

    def rank(item):
        date = item.get("date")
        quality = 2 if date and from_date <= date <= to_date else (0 if date else 1)
        return quality, item["relevance"], date or ""

    scored = sorted(unique.values(), key=rank, reverse=True)[:limit]
    for i, item in enumerate(scored, start=1):
        item["id"] = f"WX{i}"
    return scored


def _relevance(topic, item):
    return relevance.token_overlap_relevance(topic, f"{item['title']} {item.get('snippet', '')}")


def _matches(topic, item):
    if not item.get("date") and short_chinese_topic(topic):
        # A snippet mentioning 医学考研 and 英语四六级 is weak evidence for 考研英语.
        return topic in re.sub(r"\s+", "", item["title"] + " " + item.get("snippet", ""))
    return _relevance(topic, item) >= 0.3


def _public_search(topic, from_date, to_date, pages, limit, notes):
    items = []
    failure = ""
    for page in range(1, pages + 1):
        try:
            page_items = _search_via_sogou(topic, page)
        except http.HTTPError as exc:
            failure = str(exc)
            sys.stderr.write(f"[微信] 搜狗搜索失败，{failure}\n")
            break
        if not page_items:
            break
        items.extend(row for row in page_items if _matches(topic, row))
        if page < pages:
            time.sleep(1.5)

    if not any(not i["date"] or from_date <= i["date"] <= to_date for i in items):
        fallback = websearch.site_search(
            "mp.weixin.qq.com", topic, limit=limit, url_pattern=ARTICLE_URL_PATTERN, label="微信"
        )
        accepted = 0
        for result in fallback:
            url = article_url(result.url)
            item = {
                "title": result.title, "snippet": result.snippet, "url": url,
                "source_name": "", "wechat_id": "", "date": result.date,
                "date_confidence": "med" if result.date else "low",
                "engagement": {}, "source": f"site-search:{result.engine}",
            }
            if url and _matches(topic, item):
                items.append(item)
                accepted += 1
        if accepted:
            sys.stderr.write(f"[微信] 公开搜索兜底获取 {accepted} 条公众号文章链接。\n")
        if len(fallback) > accepted:
            notes.append(f"公开搜索有 {len(fallback) - accepted} 条链接未通过文章地址或关键词校验")

    if failure:
        if not items:
            raise http.HTTPError(f"微信公众号搜索失败，{failure}。{websearch.describe_failure('微信')}。请稍后重试。")
        notes.append(failure)
    return items


def _search_via_sogou(topic: str, page: int = 1, timeout: int = 15) -> List[Dict[str, Any]]:
    """通过搜狗微信搜索（单页）。"""
    params = {"type": "2", "ie": "utf8", "query": topic}
    if page > 1:
        params["page"] = str(page)
    url = f"{SOGOU_BASE}/weixin?{urllib.parse.urlencode(params)}"
    try:
        status, final_url, body = http.fetch(
            url, headers=http.browser_headers(referer=f"{SOGOU_BASE}/"), timeout=timeout
        )
    except http.HTTPError as exc:
        # A challenge can also arrive with a 403 instead of a 200 redirect.
        if exc.body:
            _check_challenge("", exc.body, exc.status_code)
        raise

    # Ignore URL query parameters and article text when detecting challenges.
    path = urllib.parse.urlsplit(final_url).path.lower()
    _check_challenge(path, "", status)
    if not body.strip():
        raise http.HTTPError(f"搜狗微信返回空响应（HTTP {status}）")
    items = parse_sogou_html(body)
    if items:
        return items

    # A search for “验证码” can itself legitimately have zero matches.
    if _NO_MATCH.search(_clean(body).replace(" ", "")):
        return []
    _check_challenge("", body, status)
    raise http.HTTPError("搜狗微信结果解析失败，页面结构可能已变更")


def _check_challenge(path: str, body: str, status: Optional[int]) -> None:
    if "/captcha" in path or "SourceVerifyCode" in body or "/captcha/" in body or "验证码" in body:
        raise http.HTTPError("搜狗微信要求输入验证码，需在浏览器中人工验证", status)
    if "/antispider" in path or "antispider" in body:
        raise http.HTTPError("搜狗微信触发反爬验证（antispider）", status)
    if body and http.looks_like_antibot(body):
        raise http.HTTPError("搜狗微信返回安全验证页", status)


def parse_sogou_html(body: str) -> List[Dict[str, Any]]:
    """Parse ``ul.news-list`` result cards from a Sogou WeChat SERP."""
    items: List[Dict[str, Any]] = []
    list_start = body.find('class="news-list"')
    if list_start < 0:
        return items
    segment = body[list_start:]
    end = segment.find("</ul>")
    if end > 0:
        segment = segment[:end]

    for block in re.findall(r"<li[^>]*>([\s\S]*?)</li>", segment):
        title_match = re.search(r'<h3>\s*<a[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>', block)
        if not title_match:
            continue
        href = html_lib.unescape(title_match.group(1))
        if href.startswith("/link?"):
            href = SOGOU_BASE + href
        if href.startswith(SOGOU_BASE + "/link?"):
            if not urllib.parse.parse_qs(href.partition("?")[2]).get("url"):
                continue
        elif not article_url(href):
            continue
        title = _clean(title_match.group(2))
        if not title:
            continue
        snippet_match = re.search(r'<p class="txt-info"[^>]*>([\s\S]*?)</p>', block)
        account_match = re.search(r'<span class="all-time-y2">([\s\S]*?)</span>', block) or re.search(
            r'<a[^>]*class="account"[^>]*>([\s\S]*?)</a>', block
        )
        ts_match = re.search(r"timeConvert\('(\d+)'\)", block)
        date_str = dates.timestamp_to_date(int(ts_match.group(1))) if ts_match else None
        items.append({
            "title": title,
            "snippet": _clean(snippet_match.group(1)) if snippet_match else "",
            "url": href,
            "source_name": _clean(account_match.group(1)) if account_match else "",
            "wechat_id": "",
            "date": date_str,
            "engagement": {},
            "source": "sogou",
        })
    return items
