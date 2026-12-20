"""Offline contract, failover and rolling archive checks for WeChat articles."""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import last30days  # noqa: E402
from lib import cache, dates, env, http, pipeline, render, schema, wechat, wechat_rss, wechat_tikhub, websearch  # noqa: E402
from lib.wechat_article import identity, publication_date  # noqa: E402

TODAY = datetime.now(dates.CST).date()
END = TODAY.isoformat()
START = (TODAY - timedelta(days=7)).isoformat()
OLD = (TODAY - timedelta(days=31)).isoformat()
FEED = "https://feeds.test/articles.xml"
RSS = {"WECHAT_RSS_FEEDS": "测试号|" + FEED}
PAID = dict(RSS, WECHAT_TIKHUB_ENABLED="1", TIKHUB_API_KEY="sample-private-key")
LINK = "https://mp.weixin.qq.com/s/first"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("LAST30DAYS_CACHE_DIR", raising=False)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(http, "_open", Mock(side_effect=AssertionError("unexpected network call")))


def article(url=LINK, date=END):
    return {"title": "<em>人工智能</em>政策", "desc": "新闻&amp;报道", "doc_url": url,
            "source": {"title": "测试号", "dateTime": "2 分钟前"}, "date": date}


def page(*rows, cursor=None):
    return {"code": 200, "data": {"items": list(rows), "continue_flag": int(bool(cursor)), "cursor": cursor}}


def feed(url=LINK, date=END, text="人工智能", title="一周研究"):
    return f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
        <title>{title}</title><link>{url}</link><pubDate>{date}</pubDate>
        <content:encoded><![CDATA[<style>hidden</style><p>{'文' * 420}{text}</p>]]></content:encoded>
        </item></channel></rss>"""


def search(config, **kwargs):
    return wechat.search_wechat("人工智能", START, END, config=config, **kwargs)


def test_paid_requires_explicit_consent_and_rss_body_match():
    with patch.object(http, "post") as post, patch.object(http, "get_text", return_value=feed()) as get:
        result = search(dict(RSS, TIKHUB_API_KEY="douyin-only"))
    post.assert_not_called()
    assert get.call_args.args[0] == FEED and "Authorization" not in get.call_args.kwargs["headers"]
    assert result[0]["source"] == "wechat-rss" and "人工智能" in result[0]["snippet"]
    assert len(result[0]["snippet"]) <= 220


def test_project_cannot_opt_global_paid_key_in(tmp_path, monkeypatch):
    project = tmp_path / "project.env"
    project.write_text("WECHAT_TIKHUB_ENABLED=1\nWECHAT_RSS_FEEDS=off\n", encoding="utf-8")
    monkeypatch.setattr(env, "_find_project_env", lambda: project)
    monkeypatch.setattr(env, "CONFIG_FILE", None)
    monkeypatch.setenv("TIKHUB_API_KEY", "test")
    monkeypatch.delenv("WECHAT_TIKHUB_ENABLED", raising=False)
    config = env.get_config()
    assert not wechat_tikhub.enabled(config) and not wechat_rss.configured_feeds(config)
    monkeypatch.setenv("WECHAT_TIKHUB_ENABLED", "1")
    assert wechat_tikhub.enabled(env.get_config())


def test_paid_contract_and_normalization():
    rows = [article(), article(date=OLD), article("https://example.org/s/abc"),
            {"type": "account", "name": "人工智能"}, dict(article(), type="video")]
    with patch.object(http, "post", return_value=page(*rows, cursor="more")) as post, \
            patch.object(wechat_rss, "collect") as collect:
        result = search(PAID)
    post.assert_called_once()
    collect.assert_not_called()
    assert post.call_args.args[0] == "https://api.tikhub.io/api/v1/wechat_search/v2/fetch_search"
    args = post.call_args.kwargs
    assert args["headers"]["Authorization"] == "Bearer sample-private-key"
    assert args["timeout"] == 30 and args["retries"] == 1
    assert args["json_data"] == {"business_type": "article", "keyword": "人工智能", "sort": "latest",
                                 "publish_time": "all", "raw": False, "offset": 0}
    assert len(result) == 1 and result[0]["title"] == "人工智能政策"
    assert result[0]["source"] == "tikhub-wechat" and result[0]["source_name"] == "测试号"
    assert result[0]["snippet"] == "新闻&报道" and result[0]["date"] == END


def test_deep_pagination_limit_and_duplicate_share_links():
    a = "https://mp.weixin.qq.com/s?__biz=abc&mid=14&idx=1"
    b = a.replace("idx=1", "idx=2")
    assert identity(a) != identity(b)
    pages = [page(article(a), cursor="next"), page(article(a + "&scene=1"), article(b), cursor="third")]
    with patch.object(http, "post", side_effect=pages) as post:
        result = search(PAID, depth="deep")
    assert len(result) == 2 and post.call_count == 2
    assert post.call_args.kwargs["json_data"]["cursor"] == "next"
    assert "cursor" not in post.call_args_list[0].kwargs["json_data"]


def test_no_second_charge_past_start_date():
    with patch.object(http, "post", return_value=page(article(), article(date=OLD), cursor="next")) as post:
        assert len(search(PAID, depth="deep")) == 1
    post.assert_called_once()


def test_second_paid_page_failure_keeps_first_and_redacts_error(capsys):
    notes = []
    with patch.object(http, "post", side_effect=[page(article(), cursor="next"),
                                               http.HTTPError("sample-private-key", 429)]):
        result = search(PAID, depth="deep", notes=notes)
    assert len(result) == 1 and "429" in str(notes)
    assert "sample-private-key" not in str(notes) + capsys.readouterr().err


@pytest.mark.parametrize("response", [
    http.HTTPError("sample-private-key", 401), {"code": 402, "message": "sample-private-key"},
    {"data": {}}, page(), page({"name": "公众号"}), page(article(date=OLD)),
    page(dict(article(), title="昨日旅游", desc="旅游出行")), page(article(date=None)),
])
def test_paid_failure_or_no_dated_hits_reaches_rss(response):
    notes = []
    with patch.object(http, "post", side_effect=[response]) as post, patch.object(http, "get_text", return_value=feed()):
        result = search(PAID, notes=notes)
    assert len(result) == 1 and result[0]["source"] == "wechat-rss"
    assert "sample-private-key" not in str(notes)
    assert post.call_count == 1


def test_missing_key_and_broken_rss_still_reach_public_search():
    notes = []
    fallback = websearch.SearchResult("人工智能", LINK, "", "bing", END)
    with patch.object(http, "post") as paid, patch.object(http, "get_text", return_value="<broken>"), \
            patch.object(wechat, "_search_via_sogou", side_effect=http.HTTPError("验证码")), \
            patch.object(websearch, "site_search", return_value=[fallback]):
        result = search(dict(PAID, TIKHUB_API_KEY=""), notes=notes)
    paid.assert_not_called()
    assert result[0]["source"] == "site-search:bing"
    assert "缺少" in str(notes) and "解析失败" in str(notes) and "验证码" in str(notes)


def test_no_rss_match_falls_back_even_for_small_collections():
    with patch.object(http, "get_text", return_value=feed(text="水果蔬菜")), \
            patch.object(wechat, "_search_via_sogou", return_value=[]) as sogou, \
            patch.object(websearch, "site_search", return_value=[]) as site:
        assert search(RSS) == []
    sogou.assert_called_once()
    site.assert_called_once()


def test_archive_refresh_recovers_previous_items_and_prunes(tmp_path):
    feeds = wechat_rss.configured_feeds(RSS)
    with patch.object(http, "get_text", return_value=feed()) as get:
        assert len(wechat_rss.collect(feeds)[0]) == 1
        assert len(wechat_rss.collect(feeds)[0]) == 1
        get.assert_called_once()
    path = next((tmp_path / "wechat-rss").glob("*.json"))
    rows = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(rows + [dict(rows[0], date=OLD, url=LINK + "old")]), encoding="utf-8")
    with patch.object(http, "get_text", return_value=feed(LINK + "2")):
        items, warnings = wechat_rss.collect(feeds, refresh=True)
    assert len(items) == 2 and not warnings
    assert OLD not in path.read_text(encoding="utf-8")
    with patch.object(http, "get_text", side_effect=http.HTTPError("network")):
        items, warnings = wechat_rss.collect(feeds, refresh=True)
    assert len(items) == 2 and "本地记录" in str(warnings)


def test_no_cache_bypasses_archive_and_isolates_failed_feeds(tmp_path):
    def fetch(url, **kwargs):
        if url == FEED:
            return feed()
        raise http.HTTPError("secret")
    with patch.object(http, "get_text", side_effect=fetch):
        hits, warnings = wechat_rss.collect([("一", FEED), ("二", FEED + "?key=secret")], no_cache=True)
    assert not list(tmp_path.iterdir()) and "secret" not in str(warnings)
    assert len(hits) == 1 and warnings


def test_atom_and_timezone_conversion():
    body = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>科技</title>
      <link href="{LINK}"/><link rel="self" href="https://example.org"/>
      <published>2026-12-17T20:10:00Z</published><summary>摘要</summary></entry></feed>"""
    assert wechat_rss.parse_feed(body)[0]["date"] == "2026-12-18"
    assert publication_date("Thu, 17 Dec 2026 16:30:00 GMT") == "2026-12-18"
    assert publication_date(1790000000000) == publication_date(1790000000) == "2026-09-21"
    assert publication_date("2 分钟前") is None


@pytest.mark.parametrize("body", [feed("https://mp.weixin.qq.com/profile"), feed(date="昨天"),
                                  "<html>验证码</html>", "<!DOCTYPE rss>" + feed()])
def test_no_undated_rss_or_account_results(body):
    with pytest.raises(ValueError):
        wechat_rss.parse_feed(body)


def test_report_keeps_source_and_scope_after_cache_roundtrip():
    ctx = pipeline.RunContext("人工智能", "人工智能", START, END, config=RSS)
    with patch.object(http, "get_text", return_value=feed()):
        raw = pipeline.run_sources(ctx, ["wechat"], log=False)
    processed = pipeline.process_results(raw, START, END, "general")
    report = pipeline.build_report(ctx.topic, ctx, raw, processed, "general")
    restored = schema.Report.from_dict(report.to_dict())
    assert restored.wechat[0].source == "wechat-rss"
    assert "仅覆盖" in render.render_source_status(restored)
    assert "仅覆盖" in render.render_html_report(restored)
    assert "source_notes" not in str(report.to_dict())
    assert "文" * 300 not in str(report.to_dict())


def test_distinct_cache_keys_without_credentials():
    assert wechat.cache_variant(PAID) != wechat.cache_variant(RSS)
    assert wechat.cache_variant(RSS) != wechat.cache_variant({})
    assert "sample-private-key" not in wechat.cache_variant(PAID)


def test_sync_cli_never_uses_paid_search(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["last30days.py", "--sync-wechat-rss", "--emit", "json"])
    monkeypatch.setattr(env, "get_config", lambda: PAID.copy())
    with patch.object(http, "post") as post, patch.object(http, "get_text", return_value=feed()), \
            pytest.raises(SystemExit) as exit_info:
        last30days.main()
    assert exit_info.value.code == 0 and json.loads(capsys.readouterr().out)["count"] == 1
    post.assert_not_called()


def test_undated_short_chinese_query_rejects_disconnected_fragments():
    unrelated = websearch.SearchResult("活动回顾", LINK, "英语四六级、医学考研等题库", "ddg")
    related = websearch.SearchResult("考研英语大纲", LINK + "2", "考试指南", "ddg")
    notes = []
    with patch.object(wechat, "_search_via_sogou", return_value=[]), \
            patch.object(websearch, "site_search", return_value=[unrelated, related]):
        rows = wechat.search_wechat("考研英语", START, END, config={"WECHAT_RSS_FEEDS": "off"}, notes=notes)
    assert len(rows) == 1 and rows[0]["url"] == related.url
    assert rows[0]["date_confidence"] == "low"
    assert "关键词校验" in str(notes)


def test_incorrect_rss_config_is_isolated():
    notes = []
    with patch.object(wechat, "_search_via_sogou", return_value=[]), \
            patch.object(websearch, "site_search", return_value=[]):
        assert search({"WECHAT_RSS_FEEDS": "bad|file:///test"}, notes=notes) == []
    assert "WECHAT_RSS_FEEDS" in str(notes)


def test_cli_opt_in_is_scoped_to_one_search(monkeypatch, tmp_path, capsys):
    cfg = {"TIKHUB_API_KEY": "sample-private-key"}
    monkeypatch.setattr(env, "get_config", lambda: cfg.copy())
    monkeypatch.setattr(last30days, "_install_global_timeout", lambda _: None)
    monkeypatch.setenv("LAST30DAYS_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(render, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["last30days.py", "人工智能", "--search", "wechat",
                                    "--wechat-tikhub", "--no-cache", "--emit", "json"])
    with patch.object(http, "post", return_value=page(article())) as req:
        last30days.main()
    req.assert_called_once()
    stdout, stderr = capsys.readouterr()
    assert "sample-private-key" not in stdout + stderr
    assert json.loads(stdout)["source_status"]["wechat"]["via"] == {"tikhub-wechat": 1}
    assert not wechat_tikhub.enabled(env.get_config())


def test_short_topic_requires_phrase_even_if_token_score_would_pass():
    with patch.object(wechat_rss.relevance, "token_overlap_relevance", return_value=0.8):
        unrelated = wechat_rss.parse_feed(feed(text="量子位 | 高性能计算新闻"))
        related = wechat_rss.parse_feed(feed(text="量子 计算进展"))
        assert not wechat_rss.search(unrelated, "量子计算", START, END)
        related[0]["source_name"] = "量子位"
        assert wechat_rss.search(related, "量子计算", START, END)


def test_nested_timestamp_is_used_but_relative_label_is_not_a_date():
    row = dict(article(date=None), source={"title": "测试号", "dateTime": "五分钟前"})
    assert wechat_tikhub.parse_article(row)["date"] is None
    row["source"]["timestamp"] = 1790000000
    assert wechat_tikhub.parse_article(row)["date"] == "2026-09-21"


def test_undated_links_and_rss_coverage_in_context():
    report = schema.create_report("AI", START, END, "all")
    report.wechat = [schema.WechatItem("WX1", "AI", "摘要", LINK, "某公众号")]
    report.source_status["wechat"] = {"notes": ["微信 RSS 仅覆盖 1/5 个订阅源"]}
    text = render.render_context_snippet(report)
    assert "日期未知" in text and "仅覆盖 1/5" in text
