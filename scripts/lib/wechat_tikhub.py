"""Opt-in, bounded TikHub WeChat Search V2 article queries."""

from typing import Any, Dict, List, Optional
from urllib.request import HTTPRedirectHandler, build_opener

from . import http
from .wechat_article import article_url, clean, identity, publication_date

SEARCH_URL = "https://api.tikhub.io/api/v1/wechat_search/v2/fetch_search"
TIMEOUT = 30


class _NoRedirect(HTTPRedirectHandler):
    """Never forward a paid request's bearer token to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def enabled(config: Dict[str, Any]) -> bool:
    return str(config.get("WECHAT_TIKHUB_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def parse_article(row: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(row, dict) or row.get("type") in ("account", "video", "sticker"):
        return None
    jump = row.get("jumpInfo") if isinstance(row.get("jumpInfo"), dict) else {}
    source = row.get("source")
    url = article_url(row.get("doc_url") or row.get("docUrl") or row.get("url") or jump.get("url"))
    title = clean(row.get("title"))
    if not url or not title:
        return None
    account = source.get("title") if isinstance(source, dict) else source
    date = None
    for fields in (row, source if isinstance(source, dict) else {}):
        for k in ("timestamp", "date", "publish_time", "publishTime", "published_at", "create_time", "dateTime"):
            date = publication_date(fields.get(k))
            if date:
                break
        if date:
            break
    return {
        "title": title, "snippet": clean(row.get("desc") or row.get("summary"))[:350],
        "url": url, "source_name": clean(account or row.get("account_name") or jump.get("nickName")),
        "wechat_id": clean(jump.get("userName")), "date": date,
        "date_confidence": "high" if date else "low", "source": "tikhub-wechat", "engagement": {},
    }


def search(topic: str, token: Optional[str], from_date: str, to_date: str, pages: int,
           warnings: List[str]) -> List[Dict[str, Any]]:
    """At most one billed request per page. Keep page one if continuation fails."""
    if not token:
        raise http.HTTPError("已启用微信 TikHub，但缺少 TIKHUB_API_KEY")
    if not 1 <= len(topic.strip()) <= 100:
        raise http.HTTPError("微信 TikHub 关键词须为 1 到 100 个字符")
    headers = http.browser_headers(accept="json", extra={"Authorization": f"Bearer {token}"})
    params = {"keyword": topic.strip(), "business_type": "article", "sort": "latest",
              "publish_time": "all", "offset": 0, "raw": False}
    items = {}
    opener = build_opener(_NoRedirect())
    for page in range(min(pages, 2)):
        try:
            response = http.post(SEARCH_URL, json_data=dict(params), headers=headers, timeout=TIMEOUT,
                                 retries=1, opener=opener)
            if not isinstance(response, dict) or str(response.get("code", 200)) != "200":
                raise ValueError("TikHub 返回业务错误")
            data = response.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("TikHub 返回格式异常")
            rows = data["items"]
            if not rows:
                break
            parsed = [item for item in map(parse_article, rows) if item]
            if not parsed:
                raise ValueError("TikHub 响应中没有可识别的文章链接")
        except (http.HTTPError, ValueError, OSError) as exc:
            # Never expose vendor error payloads, request headers or the key.
            code = getattr(exc, "status_code", None)
            reason = f"返回 HTTP {code}" if code else "请求失败或文章格式异常"
            message = f"微信 TikHub 第 {page + 1} 页{reason}"
            if not items:
                raise http.HTTPError(message) from None
            warnings.append(message)
            break
        for item in parsed:
            date = item["date"]
            if date and not from_date <= date <= to_date:
                continue
            key = identity(item["url"])
            if key not in items or not items[key]["date"]:
                items[key] = item
        cursor = data.get("cursor")
        if (data.get("continue_flag") not in (1, True, "1") or not isinstance(cursor, str)
                or not cursor or cursor == params.get("cursor")
                or any(x["date"] and x["date"] < from_date for x in parsed)):
            break
        params["cursor"] = cursor
    return list(items.values())
