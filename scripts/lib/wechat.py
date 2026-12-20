"""微信公众号搜索模块 - 搜索微信公众号文章。

Author: Jesse (https://github.com/Jesseovo)

搜狗微信优先，公开搜索只接收公众号文章链接。只有明确的无结果页才表示
搜索成功且没有命中。空响应、验证页和无法解析的页面均须保留具体原因。
"""

import html as html_lib
import re
import sys
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from . import dates, http, relevance, websearch

SOGOU_BASE = "https://weixin.sogou.com"
_NO_MATCH = re.compile(
    r"(?:没有找到|未找到|没有搜到|未搜到|暂无|没有)(?:与.{0,150}?)?相关的?"
    r"(?:搜索结果|结果|(?:微信)?(?:公众号)?文章)"
)
ARTICLE_URL_PATTERN = r"^https?://mp\.weixin\.qq\.com/s(?:/|\?)\S+"


def search_wechat(
    topic: str,
    from_date: str,
    to_date: str,
    depth: str = "default",
    api_key: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """搜索微信公众号文章。

    Args:
        topic: 搜索关键词
        from_date: 起始日期
        to_date: 结束日期
        depth: 搜索深度
        api_key: 仅兼容旧调用。极速数据只检索账号，文章搜索忽略此参数。

    Returns:
        微信公众号文章列表
    """
    limit_map = {"quick": 8, "default": 15, "deep": 30}
    limit = limit_map.get(depth, 15)
    pages = {"quick": 1, "default": 1, "deep": 2}.get(depth, 1)

    items: List[Dict[str, Any]] = []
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
        items.extend(page_items)
        if page < pages:
            time.sleep(1.5)

    if not items:
        fallback = websearch.site_search(
            "mp.weixin.qq.com", topic, limit=limit, url_pattern=ARTICLE_URL_PATTERN, label="微信"
        )
        for result in fallback:
            items.append({
                "title": result.title,
                "snippet": result.snippet,
                "url": result.url,
                "source_name": "",
                "wechat_id": "",
                "date": result.date,
                "date_confidence": "med" if result.date else "low",
                "engagement": {},
                "source": f"site-search:{result.engine}",
            })
        if fallback:
            sys.stderr.write(f"[微信] 公开搜索兜底获取 {len(fallback)} 条公众号文章链接。\n")

    if not items and failure:
        raise http.HTTPError(f"微信公众号搜索失败，{failure}。{websearch.describe_failure('微信')}。请稍后重试。")

    scored = []
    for item in items:
        title = item.get("title", "")
        snippet = item.get("snippet", "")
        rel = relevance.token_overlap_relevance(topic, f"{title} {snippet}")
        item["relevance"] = rel
        account = item.get("source_name") or "公众号"
        item["why_relevant"] = f"微信公众号（{account}）：{title[:50]}"
        scored.append(item)

    scored.sort(key=lambda x: x.get("relevance", 0), reverse=True)
    scored = scored[:limit]
    for i, item in enumerate(scored):
        item["id"] = f"WX{i+1}"
    return scored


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
        elif not re.match(ARTICLE_URL_PATTERN, href):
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


def _clean(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()
