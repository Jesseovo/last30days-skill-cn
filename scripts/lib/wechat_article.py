"""Common validation for WeChat article links and dates."""

import html
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from . import dates

ARTICLE_URL_PATTERN = r"^https?://mp\.weixin\.qq\.com/s(?:/|\?)\S+"


def article_url(value) -> str:
    """Accept only short article paths or article query links, never profile cards."""
    url = html.unescape(value).strip() if isinstance(value, str) else ""
    if not re.fullmatch(ARTICLE_URL_PATTERN, url):
        return ""
    parts = urlsplit(url)
    if parts.path == "/s":
        params = parse_qs(parts.query)
        return url if params.get("mid") or params.get("sn") or params.get("signature") else ""
    return url if re.fullmatch(r"/s/[A-Za-z0-9_-]+/?", parts.path) else ""


def identity(url: str) -> str:
    """Ignore share tracking while preserving different posts from the same issue."""
    parts = urlsplit(url)
    if parts.path == "/s":
        query = parse_qs(parts.query)
        if all(query.get(k) for k in ("__biz", "mid", "idx")):
            return "|".join(query[k][0] for k in ("__biz", "mid", "idx"))
    if parts.path.startswith("/s/"):
        return parts.path
    return url.split("#", 1)[0]


def clean(value) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<(style|script)\b[^>]*>.*?</\1>", "", value, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\s+", " ", text).strip()


def short_chinese_topic(topic: str) -> bool:
    return bool(re.fullmatch(r"[一-鿿]{2,6}", topic))


def publication_date(value) -> Optional[str]:
    """Convert timestamps, RFC 822 and ISO 8601 to Beijing calendar dates."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if re.fullmatch(r"\d{10}|\d{13}", text):
            return dates.timestamp_to_date(int(text[:10]))
        if text.isdigit():
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dates.CST)
        return dt.astimezone(dates.CST).date().isoformat()
    except (ValueError, TypeError, IndexError, OverflowError, OSError):
        return None
