"""Regression tests for WeChat article search and diagnostics (issue #47)."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import last30days  # noqa: E402
from lib import env, http, pipeline, render, setup_wizard, websearch, wechat  # noqa: E402

SEARCH = "https://weixin.sogou.com/weixin"
CARD = '<ul class="news-list"><li><h3><a href="/link?url=abc">AI 与验证码</a></h3></li></ul>'
START, END = "2026-12-13", "2026-12-20"


@pytest.fixture(autouse=True)
def public_search_only(monkeypatch):
    """Exercise the public tier without making live RSS requests."""
    monkeypatch.setattr(wechat.wechat_rss, "DEFAULT_FEEDS", ())


def _report():
    ctx = pipeline.RunContext("AI", "AI", START, END)
    raw = pipeline.run_sources(ctx, ["wechat"], log=False)
    items = pipeline.process_results(raw, START, END, "general")
    return pipeline.build_report("AI", ctx, raw, items, "general")


@pytest.mark.parametrize("url,body,reason", [
    (SEARCH, "", "空响应（HTTP 200）"),
    (SEARCH, "   \n", "空响应"),
    ("https://so.qq.com/captcha/?m=1", "", "验证码"),
    ("https://www.sogou.com/captcha/", "antispider", "验证码"),
    (SEARCH, "<p>SourceVerifyCode</p>", "验证码"),
    (SEARCH, "<p>请输入验证码</p>", "验证码"),
    ("https://weixin.sogou.com/antispider/", "", "antispider"),
    (SEARCH, "<html>antispider</html>", "antispider"),
    (SEARCH, "<p>访问过于频繁</p>", "安全验证"),
    (SEARCH, "<html>新版搜索</html>", "解析失败"),
    (SEARCH, '<ul class="news-list"><li>未知卡片</li></ul>', "解析失败"),
    (SEARCH, CARD.replace("/link?url=abc", "/profile?id=123").replace("验证码", "账号"), "解析失败"),
])
def test_failed_search_and_probe_agree(url, body, reason):
    with patch.object(http, "fetch", return_value=(200, url, body)) as fetch, \
            patch.object(websearch, "site_search", return_value=[]) as site:
        ok, message = env.probe_wechat_status(timeout=3)
        assert not ok and reason in message
        assert fetch.call_args.kwargs["timeout"] == 3
        assert not env.probe_wechat()
        report = _report()
    site.assert_called_once()
    assert report.source_status["wechat"]["state"] == "error"
    assert reason in report.wechat_error and "公开搜索兜底" in report.wechat_error
    assert reason in render.render_source_status(report)
    assert reason in render.render_html_report(report)
    assert "检索成功" not in render.render_full_report(report)


def test_unverified_network_probe_is_not_successful():
    with patch.object(http, "fetch", side_effect=http.HTTPError("Connection timed out")):
        assert env.probe_wechat_status() == (False, "Connection timed out")
        assert not env.probe_wechat()


def test_legacy_key_cannot_trigger_account_search_or_skip_sogou(capsys):
    with patch.object(http, "fetch", return_value=(200, SEARCH + "?query=captcha", CARD)), \
            patch.object(http, "get") as account_api, patch.object(websearch, "site_search") as site:
        assert env.probe_wechat()
        results = wechat.search_wechat("AI", START, END, api_key="obsolete-secret")
    account_api.assert_not_called()
    site.assert_not_called()
    assert len(results) == 1 and results[0]["source"] == "sogou"
    assert results[0]["url"].endswith("/link?url=abc")
    assert "obsolete-secret" not in capsys.readouterr().err


def test_old_key_is_ignored_and_not_advertised(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("WECHAT_API_KEY=obsolete-secret\n", encoding="utf-8")
    monkeypatch.setattr(env, "CONFIG_FILE", f)
    monkeypatch.setattr(env, "_find_project_env", lambda: None)
    monkeypatch.delenv("WECHAT_API_KEY", raising=False)
    config = env.get_config()
    assert config["_LEGACY_WECHAT_KEY"] is True
    assert "WECHAT_API_KEY" not in config and "obsolete-secret" not in str(config)
    assert "WECHAT_API_KEY" not in setup_wizard.ENV_TEMPLATE
    assert "wechat" in env.get_available_sources({}).split(",")
    with patch.object(env, "is_weibo_available", return_value=False), \
            patch.object(env, "is_douyin_available", return_value=False):
        missing = env.get_missing_keys({"WECHAT_API_KEY": "legacy"})
    assert "WECHAT_API_KEY" not in missing and "BAIDU_API_KEY" in missing


def test_explicit_no_match_is_not_an_error():
    body = "<p>抱歉，没有找到与 <em>验证码</em> 相关的文章。</p>"
    with patch.object(http, "fetch", return_value=(200, SEARCH, body)), \
            patch.object(websearch, "site_search", return_value=[]):
        report = _report()
    assert report.source_status["wechat"]["state"] == "empty"
    assert not report.wechat_error
    assert "未检索到匹配结果" in render.render_source_status(report)


@pytest.mark.parametrize("date,state", [(None, "ok"), ("2026-11-01", "empty")])
def test_fallback_only_accepts_articles_and_keeps_source(date, state, monkeypatch, capsys):
    urls = ["https://example.org/mp.weixin.qq.com/s/abc", "https://mp.weixin.qq.com/search",
            "https://mp.weixin.qq.com/s/valid"]
    hits = [websearch.SearchResult("AI 技术", url, "", "ddg", date) for url in urls]
    monkeypatch.setattr(websearch, "MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(websearch, "_blocked", {})
    monkeypatch.setattr(websearch, "_last_request_at", {})
    monkeypatch.setenv("LAST30DAYS_WEBSEARCH_ENGINES", "ddg")
    monkeypatch.setitem(websearch._ENGINE_FUNCS, "ddg", lambda query, timeout: hits)
    with patch.object(http, "fetch", return_value=(200, SEARCH, "")):
        report = _report()
    info = report.source_status["wechat"]
    assert info["state"] == state and info["raw_count"] == 1
    assert info["via"] == {"site-search:ddg": 1}
    assert not report.wechat_error
    assert "空响应" in capsys.readouterr().err
    if state == "ok":
        assert report.wechat[0].url == urls[-1]
        assert report.wechat[0].date_confidence == "low"
    else:
        assert "筛选后未保留" in render.render_source_status(report)


def test_later_page_failure_keeps_first_page():
    responses = [(200, SEARCH, CARD), (200, SEARCH, "")]
    with patch.object(http, "fetch", side_effect=responses), patch.object(wechat.time, "sleep"), \
            patch.object(websearch, "site_search") as site:
        items = wechat.search_wechat("AI", START, END, depth="deep")
    assert len(items) == 1 and items[0]["source"] == "sogou"
    site.assert_not_called()


def test_only_wechat_reports_invalidate_old_cache_entries():
    assert last30days._cache_sources_token("quick", {"wechat"}, "general") != "v4|quick|wechat|"
    assert last30days._cache_sources_token("quick", {"zhihu"}, "general") == "v4|quick|zhihu|"


def test_challenge_on_http_403_keeps_the_status_and_hides_the_body():
    with patch.object(http, "fetch", side_effect=http.HTTPError("Forbidden", 403, "SourceVerifyCode: private")):
        with pytest.raises(http.HTTPError) as exc:
            wechat._search_via_sogou("AI")
    assert exc.value.status_code == 403
    assert "验证码" in str(exc.value) and "private" not in str(exc.value)


def test_setup_does_not_claim_an_unverified_search_path():
    with patch.object(env, "discover_xiaohongshu_mcp", return_value=None), \
            patch("lib.crawler_bridge.has_login", return_value=False), \
            patch("lib.crawler_bridge.is_playwright_available", return_value=False):
        results = setup_wizard.run_auto_setup({"WECHAT_API_KEY": "obsolete-secret"})
    assert results["wechat"] is None
    assert "⚠️ 微信公众号" in setup_wizard.get_setup_status_text(results)
