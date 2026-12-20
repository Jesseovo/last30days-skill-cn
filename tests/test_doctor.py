"""Tests for doctor-style diagnostics (network probes are always mocked)."""

import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from lib import doctor  # noqa: E402

_NO_BROWSER = {
    "playwright_available": False,
    "cached_logins": [],
    "logins": {},
    "cookie_dir": "cookies",
    "browser": {"mode": "managed"},
}


def _build(config, **overrides):
    probes = {
        "lib.doctor.env.probe_weibo_hot": True,
        "lib.doctor.env.probe_bilibili": True,
        "lib.doctor.env.probe_zhihu": True,
        "lib.doctor.env.probe_wechat_status": (True, "搜狗微信公开搜索可用"),
        "lib.doctor.wechat_rss.collect": ([], []),
        "lib.doctor.env.probe_toutiao": True,
        "lib.doctor.env.xiaohongshu_paths": {"mcp": False, "browser": False, "browser_logged_in": False, "site_search": True},
        "lib.doctor.env.discover_xiaohongshu_mcp": None,
        "lib.doctor.crawler_bridge.get_crawler_status": _NO_BROWSER,
        "lib.doctor.crawler_bridge.has_login": False,
    }
    probes.update(overrides)
    with ExitStack() as stack:
        for target, value in probes.items():
            stack.enter_context(patch(target, return_value=value))
        return doctor.build_report(config)


def test_doctor_errors_include_fix_cli_when_source_has_no_working_path():
    report = _build({}, **{"lib.doctor.env.probe_bilibili": False})
    errors = [s for s in report["sources"] if s["status"] == "error"]
    assert errors
    assert all(s["fix_cli"] for s in errors)
    assert any(s["source"] == "bilibili" for s in errors)


def test_doctor_marks_login_only_platforms_as_degraded_not_ok():
    report = _build({})
    by_source = {s["source"]: s for s in report["sources"]}
    for source in ("weibo", "xiaohongshu", "zhihu", "douyin"):
        assert by_source[source]["status"] == "warn", source
        assert "login" in by_source[source]["fix_cli"] or "playwright" in by_source[source]["fix_cli"]


def test_doctor_reports_configured_credentials_as_ok():
    report = _build({"WEIBO_COOKIE": "SUB=x", "ZHIHU_COOKIE": "z_c0=y", "TIKHUB_API_KEY": "k", "BAIDU_API_KEY": "b"})
    by_source = {s["source"]: s for s in report["sources"]}
    for source in ("weibo", "zhihu", "douyin", "baidu"):
        assert by_source[source]["status"] == "ok", source


def test_doctor_render_json_keeps_machine_fields():
    report = {
        "summary": {"ok": 1, "warn": 1, "error": 0},
        "sources": [
            {
                "source": "weibo",
                "label": "微博",
                "status": "ok",
                "available": True,
                "reason": "ok",
                "fix": "",
                "fix_cli": "",
            }
        ],
        "crawler_engine": {"playwright_available": True, "cached_logins": ["weibo"]},
        "notes": [],
    }
    payload = doctor.render_json(report)
    assert payload["summary"]["ok"] == 1
    assert payload["sources"][0]["source"] == "weibo"
    assert "crawler_engine" in payload


def test_doctor_render_text_mentions_login_and_overseas_sections():
    text = doctor.render_text(_build({}))
    assert "登录态" in text
    assert "海外源" in text
    assert "公开搜索兜底引擎" in text


def test_wechat_legacy_key_cannot_mask_failed_probe():
    report = _build({"WECHAT_API_KEY": "obsolete-secret"},
                    **{"lib.doctor.env.probe_wechat_status": (False, "搜狗微信返回空响应（HTTP 200）")})
    rec = next(s for s in report["sources"] if s["source"] == "wechat")
    assert rec["status"] == "warn" and rec["available"] is False
    assert "空响应" in rec["reason"] and "公开搜索兜底" in rec["reason"]
    assert "仅支持公众号账号搜索" in rec["reason"]
    assert "WECHAT_API_KEY" not in rec["fix"]
    assert "obsolete-secret" not in str(doctor.render_json(report))
    assert "obsolete-secret" not in doctor.render_text(report)


def test_wechat_diagnosis_describes_rss_scope_without_paid_probe():
    rss = [{"source_name": "测试号", "date": "2026-12-19"}]
    with patch("lib.http.post") as post:
        report = _build({"TIKHUB_API_KEY": "private-key", "WECHAT_TIKHUB_ENABLED": "1"},
                        **{"lib.doctor.env.probe_wechat_status": (False, "搜狗微信返回空响应"),
                           "lib.doctor.wechat_rss.collect": (rss, [])})
    post.assert_not_called()
    src = next(s for s in report["sources"] if s["source"] == "wechat")
    assert src["status"] == "warn" and src["available"]
    assert "测试号" in src["reason"] and "诊断不发起计费请求" in src["reason"]
    assert "private-key" not in str(report)
