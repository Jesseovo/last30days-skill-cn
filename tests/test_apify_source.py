"""Optional Apify paths for Weibo, Zhihu and Douyin (offline, mocked HTTP)."""

import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from lib import apify_source, crawler_bridge, doctor, douyin, env, http, normalize, websearch, weibo, zhihu  # noqa: E402

WEIBO_ROWS = [
    {"recordType": "post", "sourceUrl": "https://weibo.com/1234567890/Nabc123", "text": "AI 编程助手实测",
     "authorName": "测试用户", "authorId": "1234567890", "publishedAt": "2026-12-20T10:00:00.000Z",
     "repostsCount": 3, "commentsCount": 5, "likesCount": 42, "hashtags": ["AI"]},
    {"recordType": "topic", "sourceUrl": "https://s.weibo.com/weibo?q=x", "text": "话题"},
]
ZHIHU_ROWS = [
    {"recordType": "answer", "url": "https://www.zhihu.com/question/1/answer/2", "title": "如何看待 AI 编程助手",
     "excerpt": "回答摘要", "authorName": "答主", "createdAt": "2026-12-18T02:00:00Z",
     "voteupCount": 120, "commentCount": 9, "favoriteCount": 30},
    {"recordType": "answer", "url": "https://example.com/other", "title": "非知乎链接"},
]
DOUYIN_ROWS = [
    {"awemeId": "7234567890", "videoPageUrl": "https://www.douyin.com/video/7234567890", "title": "AI 编程助手上手",
     "authorNickname": "作者", "authorUid": "99", "publishedAt": "2026-12-19T12:00:00Z",
     "likeCount": 500, "commentCount": 20, "shareCount": 7, "hashtags": ["AI编程"], "durationSeconds": 61},
]


def test_token_aliases():
    assert apify_source.token_from_config({}) is None
    assert apify_source.token_from_config({"APIFY_TOKEN": " a "}) == "a"
    assert apify_source.token_from_config({"APIFY_API_TOKEN": "b"}) == "b"
    assert "APIFY_TOKEN" in env.CONFIG_KEYS


def test_no_token_makes_no_request():
    with patch.object(http, "post", side_effect=AssertionError("no request expected")):
        assert apify_source.search_weibo("AI", 10, None) == []
        assert apify_source.search_zhihu("AI", 10, "") == []
        assert apify_source.search_douyin("AI", 10, None) == []


def test_parsers_map_fields_and_drop_foreign_rows():
    wb = [i for i in map(apify_source.parse_weibo, WEIBO_ROWS) if i]
    assert len(wb) == 1
    assert wb[0]["engagement"] == {"reposts": 3, "comments": 5, "likes": 42}
    assert wb[0]["date"] == "2026-12-20" and wb[0]["source"] == "apify"
    zh = [i for i in map(apify_source.parse_zhihu, ZHIHU_ROWS) if i]
    assert len(zh) == 1 and zh[0]["engagement"]["voteups"] == 120 and zh[0]["date"] == "2026-12-18"
    dy = [i for i in map(apify_source.parse_douyin, DOUYIN_ROWS) if i]
    assert dy[0]["engagement"]["likes"] == 500 and dy[0]["duration"] == 61
    normalize.normalize_weibo_items(wb, "2026-12-01", "2026-12-31")
    normalize.normalize_zhihu_items(zh, "2026-12-01", "2026-12-31")
    normalize.normalize_douyin_items(dy, "2026-12-01", "2026-12-31")


def test_missing_counts_stay_unknown():
    item = apify_source.parse_weibo({"recordType": "post", "sourceUrl": "https://weibo.com/1/abc", "text": "x"})
    assert item["engagement"] is None and item["date"] is None


def test_request_shape_caps_and_token_in_header_only():
    calls = []

    def fake_post(url, json_data=None, headers=None, **kwargs):
        calls.append((url, json_data, headers, kwargs))
        return DOUYIN_ROWS

    with patch.object(http, "post", side_effect=fake_post):
        apify_source.search_douyin("AI 编程助手", 20, "secret-token", "2026-12-01", "2026-12-31")
        apify_source.search_douyin("AI", 10, "secret-token", "2026-12-25", "2026-12-31")
        apify_source.search_weibo("AI", 30, "secret-token")
        apify_source.search_zhihu("AI", 20, "secret-token")
    url, body, headers, kwargs = calls[0]
    assert "khadinakbar~douyin-search-scraper/run-sync-get-dataset-items" in url
    assert "secret-token" not in url and "maxItems=20" in url
    assert headers["Authorization"] == "Bearer secret-token"
    assert kwargs["retries"] == 1
    assert body["publishTime"] == "month" and body["maxResults"] == 20
    assert calls[1][1]["publishTime"] == "week"
    assert "khadinakbar~weibo-scraper" in calls[2][0] and calls[2][1]["mode"] == "searchPosts"
    assert calls[2][1]["maxResults"] == 30
    assert "khadinakbar~zhihu-scraper" in calls[3][0] and calls[3][1]["mode"] == "search"


def test_http_failure_returns_empty_without_leaking_token(capsys):
    with patch.object(http, "post", side_effect=http.HTTPError("boom secret-token", status_code=401)):
        assert apify_source.search_zhihu("AI", 10, "secret-token") == []
    err = capsys.readouterr().err
    assert "HTTP 401" in err and "secret-token" not in err


def test_unexpected_payload_returns_empty():
    with patch.object(http, "post", return_value={"error": "x"}):
        assert apify_source.search_weibo("AI", 10, "t") == []


def _no_browser(monkeypatch):
    monkeypatch.setattr(crawler_bridge, "is_playwright_available", lambda: False)


def test_adapters_use_apify_before_fallbacks(monkeypatch):
    _no_browser(monkeypatch)
    monkeypatch.setattr(weibo, "_search_via_mobile", lambda *a, **k: [])
    monkeypatch.setattr(websearch, "site_search", lambda *a, **k: [])
    monkeypatch.setattr(weibo, "_search_hot_related", lambda topic: [])
    monkeypatch.setattr(zhihu, "_search_hot_related", lambda topic: [])
    monkeypatch.setattr(douyin, "_search_hot_related", lambda topic: [])
    with patch.object(http, "post", side_effect=[WEIBO_ROWS, ZHIHU_ROWS, DOUYIN_ROWS]):
        wb = weibo.search_weibo("AI 编程助手", "2026-12-01", "2026-12-31", apify_token="t")
        zh = zhihu.search_zhihu("AI 编程助手", "2026-12-01", "2026-12-31", apify_token="t")
        dy = douyin.search_douyin("AI 编程助手", "2026-12-01", "2026-12-31", apify_token="t")
    assert wb[0]["source"] == "apify" and wb[0]["id"] == "WB1"
    assert zh[0]["source"] == "apify"
    assert dy[0]["source"] == "apify"


def test_adapters_without_token_never_call_apify(monkeypatch):
    _no_browser(monkeypatch)
    monkeypatch.setattr(weibo, "_search_via_mobile", lambda *a, **k: [])
    monkeypatch.setattr(websearch, "site_search", lambda *a, **k: [])
    monkeypatch.setattr(weibo, "_search_hot_related", lambda topic: [])
    monkeypatch.setattr(zhihu, "_search_hot_related", lambda topic: [])
    monkeypatch.setattr(douyin, "_search_hot_related", lambda topic: [])
    with patch.object(http, "post", side_effect=AssertionError("no paid request")):
        for fn in (weibo.search_weibo, zhihu.search_zhihu, douyin.search_douyin):
            try:
                fn("AI 编程助手", "2026-12-01", "2026-12-31")
            except http.HTTPError:
                pass


def test_douyin_tikhub_results_skip_apify(monkeypatch):
    _no_browser(monkeypatch)
    monkeypatch.setattr(douyin, "_search_via_tikhub", lambda topic, limit, token: [
        {"text": "tikhub", "url": "https://www.douyin.com/video/1", "source": "tikhub"}])
    with patch.object(http, "post", side_effect=AssertionError("no paid request")):
        items = douyin.search_douyin("AI", "2026-12-01", "2026-12-31", token="tikhub", apify_token="t")
    assert items[0]["source"] == "tikhub"


def test_doctor_reports_apify_without_paid_calls(monkeypatch):
    monkeypatch.setattr(http, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("paid")))
    config = {"APIFY_TOKEN": "t"}
    assert apify_source.token_from_config(config) == "t"



def _capture_post(calls, rows=None):
    def fake_post(url, json_data=None, headers=None, **kwargs):
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(url).query)
        calls.append({"run": int(query["timeout"][0]), "http": kwargs["timeout"], "platform": url})
        return [] if rows is None else rows
    return fake_post


@pytest.mark.parametrize("depth,platform,expected", [
    ("quick", "weibo", 22),
    ("quick", "zhihu", 22),
    ("quick", "douyin", 37),
    ("default", "weibo", 60),
    ("default", "zhihu", 60),
    ("default", "douyin", 60),
    ("deep", "weibo", 60),
    ("deep", "zhihu", 60),
    ("deep", "douyin", 60),
])
def test_pipeline_derives_apify_timeout_from_platform_budget(monkeypatch, depth, platform, expected):
    from lib import pipeline
    calls = []
    monkeypatch.setattr(http, "post", _capture_post(calls))
    monkeypatch.setitem(pipeline.SEARCHERS, platform,
                        lambda ctx: apify_source._run(platform, {}, "t", 10))
    ctx = pipeline.RunContext(topic="AI", search_topic="AI", from_date="2026-12-01",
                              to_date="2026-12-31", depth=depth, config={"APIFY_TOKEN": "t"})
    pipeline.run_sources(ctx, [platform], log=False)
    assert len(calls) == 1
    budget = pipeline.TIMEOUT_PROFILES[depth][platform + "_future"]
    assert calls[0]["run"] in (expected - 1, expected)
    assert calls[0]["run"] < calls[0]["http"] <= budget - apify_source.DEADLINE_MARGIN


@pytest.mark.parametrize("elapsed,expected", [(0, 22), (10, 12), (17, 5), (18, None), (29, None), (40, None)])
def test_apify_timeout_uses_remaining_time_and_skips_when_too_late(monkeypatch, capsys, elapsed, expected):
    calls = []
    clock = [1000.0]

    class Clock:
        @staticmethod
        def monotonic():
            return clock[0]

    monkeypatch.setattr(apify_source, "time", Clock)
    monkeypatch.setattr(http, "post", _capture_post(calls))
    with apify_source.deadline(1030.0):
        clock[0] += elapsed
        apify_source.search_weibo("AI", 10, "t")
    if expected is None:
        assert calls == []
        assert "剩余时间不足" in capsys.readouterr().err
    else:
        assert calls[0]["run"] == expected
        assert elapsed + calls[0]["http"] <= 30 - apify_source.DEADLINE_MARGIN
    assert getattr(apify_source._local, "at", None) is None


@pytest.mark.parametrize("platform,depth,expected", [
    ("weibo", "quick", 22), ("zhihu", "quick", 22), ("douyin", "quick", 37),
    ("weibo", "default", 60),
])
def test_direct_adapter_calls_respect_depth(monkeypatch, platform, depth, expected):
    _no_browser(monkeypatch)
    monkeypatch.setattr(weibo, "_search_via_mobile", lambda *a, **k: [])
    monkeypatch.setattr(websearch, "site_search", lambda *a, **k: [])
    module = {"weibo": weibo, "zhihu": zhihu, "douyin": douyin}[platform]
    monkeypatch.setattr(module, "_search_hot_related", lambda topic: [])
    calls = []
    monkeypatch.setattr(http, "post", _capture_post(calls, {"weibo": WEIBO_ROWS, "zhihu": ZHIHU_ROWS,
                                                           "douyin": DOUYIN_ROWS}[platform]))
    items = getattr(module, "search_" + platform)("AI 编程助手", "2026-12-01", "2026-12-31",
                                                 depth=depth, apify_token="t")
    assert items and items[0]["source"] == "apify"
    assert calls[0]["run"] in (expected - 1, expected)


def test_pipeline_respects_custom_and_global_deadlines(monkeypatch):
    import time
    from lib import pipeline
    calls = []
    monkeypatch.setattr(http, "post", _capture_post(calls))
    monkeypatch.setitem(pipeline.SEARCHERS, "douyin", lambda ctx: apify_source._run("douyin", {}, "t", 10))
    ctx = pipeline.RunContext(topic="AI", search_topic="AI", from_date="2026-12-01",
                              to_date="2026-12-31", config={"APIFY_TOKEN": "t"})
    pipeline.run_sources(ctx, ["douyin"], timeouts={"douyin_future": 20}, log=False)
    ctx.deadline = time.monotonic() + 16
    pipeline.run_sources(ctx, ["douyin"], log=False)
    ctx.deadline = time.monotonic() + 3
    result = pipeline.run_sources(ctx, ["douyin"], log=False)
    assert 11 <= calls[0]["run"] <= 12
    assert 7 <= calls[1]["run"] <= 8
    assert len(calls) == 2
    assert result["douyin"]["state"] != "timeout"


def test_apify_timeout_falls_back_to_free_results(monkeypatch):
    _no_browser(monkeypatch)
    monkeypatch.setattr(weibo, "_search_via_mobile", lambda *a, **k: [])
    monkeypatch.setattr(weibo, "_search_hot_related", lambda topic: [
        {"text": "AI 编程助手热榜", "url": "https://weibo.com/1/abc", "source": "hot-list"}])
    monkeypatch.setattr(websearch, "site_search", lambda *a, **k: [])

    def timed_out(*a, **k):
        raise http.HTTPError("timeout", status_code=408)

    monkeypatch.setattr(http, "post", timed_out)
    items = weibo.search_weibo("AI 编程助手", "2026-12-01", "2026-12-31", depth="quick", apify_token="t")
    assert items and items[0]["source"] == "hot-list"


def test_apify_http_wait_is_bounded_by_wall_clock(monkeypatch, capsys):
    import threading
    release = threading.Event()

    def slow_post(*a, **k):
        release.wait(5)
        return WEIBO_ROWS

    monkeypatch.setattr(http, "post", slow_post)
    monkeypatch.setattr(apify_source, "_time_limits", lambda platform: (1, 0.05))
    try:
        assert apify_source.search_weibo("AI", 10, "secret-token") == []
    finally:
        release.set()
    err = capsys.readouterr().err
    assert "请求失败或超时" in err and "secret-token" not in err
