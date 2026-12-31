# Usage guide

[Back to the project](../README.en.md) · [Open the hot board](https://jesseovo.github.io/last30days-skill-cn/)


## Manual installation (optional)

```bash
npx skills add Jesseovo/last30days-skill-cn -g
```

```bash
git clone https://github.com/Jesseovo/last30days-skill-cn.git
cd last30days-skill-cn
python scripts/last30days.py --diagnose
```


## Usage

### Research a topic

```bash
python scripts/last30days.py "AI编程助手"                       # default: 8 platforms, last 30 days
python scripts/last30days.py "AI编程助手" --emit html-path      # build the HTML report and print its path
python scripts/last30days.py "AI编程助手" --deep                # fetch more per platform
python scripts/last30days.py "AI编程助手" --quick               # only the platforms that best fit the question type
python scripts/last30days.py "AI编程助手" --search bili,zhihu,xhs
python scripts/last30days.py "AI编程助手" --days 7
python scripts/last30days.py "AI编程助手" --as-of 2026-05-01    # look back from a past date
```

Reports are written to `~/.local/share/last30days/out/` (`report.md`, `report.json`, `report.html`, `last30days.context.md`).

### Hot board

```bash
python scripts/last30days.py --hot                                   # Weibo / Baidu / Douyin / Toutiao / Bilibili / Zhihu
python scripts/last30days.py --hot AI                                # only hot items about a theme
python scripts/last30days.py --hot --hot-sources boards,news,global  # + tech-news RSS and Hacker News
python scripts/last30days.py --hot --emit html-path                  # dashboard page
```

Platforms phrase the same event differently, so items are merged by shared key terms and ranked by how many boards they appear on. The page has a keyword filter, dark mode and a phone layout. To add your own feeds, set `LAST30DAYS_HOT_FEEDS="Name|RSS URL,Name|RSS URL"`, e.g. a self-hosted [RSSHub](https://docs.rsshub.app/) route.

### Daily hot-board site

The bundled workflow [`.github/workflows/daily-hot.yml`](../.github/workflows/daily-hot.yml) can publish the board as a web page every day. It is **off by default**. To enable it in your repository or fork:

1. Settings → Pages → Source: **GitHub Actions**.
2. Settings → Secrets and variables → Actions → Variables: add `HOT_PAGES` = `true`.
3. Optionally set `HOT_SOURCES` (default `boards,news,global`), `HOT_FEEDS` and `HOT_TITLE`.
4. Actions → **Daily Hot Board** → Run workflow.

It then updates at 08:00, 12:00 and 20:00 Beijing time at `https://<user>.github.io/<repo>/`.

### Platforms that need a login

Search on Xiaohongshu, Weibo, Zhihu and Douyin mostly requires a login. Scan a QR code once (requires Playwright):

```bash
python scripts/last30days.py login xiaohongshu   # also: weibo / zhihu / douyin / bilibili
```

- Sessions are stored in `~/.config/last30days-cn/browser_cookies/`, readable only by you, and reused automatically. You'll be asked to log in again when they expire.
- Without a display (servers, SSH), import a cookie copied from your own browser: `login zhihu --cookie "z_c0=...; _xsrf=..."`.
- You can also set `WEIBO_COOKIE`, `ZHIHU_COOKIE` or `BILIBILI_COOKIE` in the config file.
- Without a login these platforms still return hot-list matches and public web-search results, labelled as "links only, no reliable engagement data".

If HOME is read-only or not writable, reports, caches, and browser sessions fall back to the system temporary directory. Sessions use a private directory for the current user and can be reused by later commands; import them again if the system removes temporary files. For persistent storage in containers or on servers, set writable paths:

```bash
export LAST30DAYS_OUTPUT_DIR=/path/to/writable/out
export LAST30DAYS_CACHE_DIR=/path/to/writable/cache
export LAST30DAYS_CN_CONFIG_DIR=/path/to/writable/config
```

Cookies are stored under `browser_cookies/` in the config directory. If neither the config directory nor the system temporary directory is writable, `login --cookie` returns an actionable error.

### Overseas sources (optional)

```bash
python scripts/last30days.py "Claude Code 评测" --global                                # + Hacker News / GitHub / Reddit
python scripts/last30days.py "AI编程助手" --global --global-query "AI coding assistant"  # Chinese topics need English keywords
python scripts/last30days.py "Claude Code" --search x,youtube                            # via upstream last30days
```

- Hacker News, GitHub and Reddit need no keys. `GITHUB_TOKEN` raises GitHub limits; Reddit blocks some cloud IPs and says so clearly.
- X, YouTube, TikTok and Instagram come from a locally installed upstream skill (`npx skills add mvanhorn/last30days-skill -g`, Python 3.12+).
- Off by default. Set `INCLUDE_SOURCES=global` in the config to always include them.

### Old computers and browserless mode

- Bilibili, Toutiao, WeChat, Baidu and the hot board never need a browser.
- If the browser fails to start, the run switches to browserless mode and prints the fix instead of stalling on every platform.
- On old systems (e.g. macOS Catalina) where the bundled Chromium won't start, use an installed browser:

  ```bash
  export LAST30DAYS_BROWSER_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
  python scripts/last30days.py --diagnose --probe-browser    # launch it once to confirm
  ```

- To skip the browser entirely, pass `--no-browser` or set `LAST30DAYS_DISABLE_BROWSER=1`. `LAST30DAYS_BROWSER_CONCURRENCY=1` opens one browser at a time.
- Python 3.8 (the `python3` that ships with macOS Catalina) is supported.

---

## Platforms and data paths

| Platform | Data paths (in order) | Without login / config | Optional config |
|---|---|---|---|
| Weibo | Open API → login-cookie search → logged-in browser → optional Apify | Hot-search match + public web search | `login weibo`, `WEIBO_COOKIE`, `WEIBO_ACCESS_TOKEN`, `APIFY_TOKEN` |
| Xiaohongshu | xiaohongshu-mcp → logged-in browser | Public web search (note links only) | `login xiaohongshu`, `XIAOHONGSHU_API_BASE` |
| Bilibili | WBI-signed search → fallback endpoint → browser | ✅ fully works | `BILIBILI_COOKIE` |
| Zhihu | Cookie search → logged-in browser → optional Apify | Hot-list match + public web search | `login zhihu`, `ZHIHU_COOKIE`, `APIFY_TOKEN` |
| Douyin | TikHub API → logged-in browser → optional Apify | Hot-list match + public web search | `login douyin`, `TIKHUB_API_KEY`, `APIFY_TOKEN` |
| WeChat | Optional TikHub article search → RSS archive → Sogou and public search | Five tech accounts by default, limited web coverage | `WECHAT_RSS_FEEDS`, `--wechat-tikhub` |
| Baidu | Qianfan AI Search API → web search | Web search + public web search | `BAIDU_API_KEY` |
| Toutiao | News search + hot board | ✅ fully works | — |
| Overseas (optional) | Hacker News / GitHub / Reddit; upstream bridge for X / YouTube / TikTok | — | `--global`, `GITHUB_TOKEN` |

"Public web search" finds a platform's public pages through search engines. It yields links and snippets only, **without reliable engagement numbers or exact dates**, and the report marks such results.

---

## WeChat articles

```bash
python scripts/last30days.py "人工智能" --search wechat --days 7
python scripts/last30days.py --sync-wechat-rss
python scripts/last30days.py --diagnose
```

**Free by default.** Search titles and text supplied by five tech feeds from [Wechat2RSS](https://wechat2rss.xlab.app/list/all) (机器之心, 量子位, 新智元, 极客公园 and PaperWeekly). When no relevant dated article is found, try Sogou and public search on `mp.weixin.qq.com`. Check each item's `source` and the coverage and warnings in `source_status.wechat.notes`. Article pages may still require verification.

**History.** First sync only sees entries still in each feed. The RSS layer refreshes feeds older than six hours. Each successful sync keeps the last 30 Beijing calendar days of titles, URLs, dates and up to 24,000 text characters per article in `wechat-rss/` under the cache directory. Reports include short excerpts. A failed refresh can reuse local records. Run `--sync-wechat-rss` periodically to build history. It exits nonzero on partial failure. No background task is installed.

**Custom feeds.** Use `WECHAT_RSS_FEEDS=Name|https://example.org/a.xml,Name2|https://example.org/b.xml` to replace the defaults or set it to `off`. Entries must have a WeChat article link and date. This setting is independent of hot-board feeds. Reports are cached for 24 hours by default. Use `--refresh` to rerun a query after sync. Use `--no-cache` to bypass report and feed storage entirely.

### Optional Apify search for Weibo, Zhihu and Douyin

When `APIFY_TOKEN` (or `APIFY_API_TOKEN`) is set, Weibo, Zhihu and Douyin each make one Apify keyword search if their logged-in paths (cookies, logged-in browser, plus TikHub for Douyin) returned nothing, instead of going straight to hot-list matches and public web search. Without the token, all three platforms behave exactly as before.

- Sources: Weibo [khadinakbar/weibo-scraper](https://apify.com/khadinakbar/weibo-scraper) (`searchPosts`), Zhihu [khadinakbar/zhihu-scraper](https://apify.com/khadinakbar/zhihu-scraper) (`search`), Douyin [khadinakbar/douyin-search-scraper](https://apify.com/khadinakbar/douyin-search-scraper).
- No platform login or cookie is needed. Results carry the original link, publish date and engagement counts, and are marked `source: apify` in JSON. Missing counts stay unknown.
- Billed per saved record. At most one request per platform per search, capped at that platform's limit for the current depth (Douyin at least 2). No automatic retries. The run timeout is based on the time left for that platform, up to 60 seconds; if too little time remains, no request is made. If the request fails or returns nothing, the existing hot-list and public-search fallbacks continue.
- Douyin is filtered to the time window: the past week for windows of 7 days or less, otherwise the past 30 days.
- `--diagnose` only reports whether the token is set and never makes a billed request. The report cache distinguishes whether Apify is configured.
- Xiaohongshu is not part of this path yet.

**Optional paid queries.** Configure `TIKHUB_API_KEY` and pass `--wechat-tikhub` for one run, or set `WECHAT_TIKHUB_ENABLED=1` in the process environment or global `~/.config/last30days-cn/.env`. A Douyin key alone or a project-level flag cannot opt in. When enabled, [TikHub WeChat Search V2](https://tikhub.apifox.cn/472974860e0) runs first in article mode. Each uncached query uses at most one paid page, or two with `--deep`, without automatic retries. Missing dates and request failures trigger free fallback. Diagnostics and feed sync never call the paid endpoint. The retired `WECHAT_API_KEY` is ignored because [JisuAPI](https://www.jisuapi.com/api/weixin/) searches account profiles only.

## Configuration

Everything is optional. `python scripts/last30days.py setup` writes a commented template to `~/.config/last30days-cn/.env` (per-project: `.claude/last30days-cn.env`):

```ini
WEIBO_COOKIE=              # or: login weibo
ZHIHU_COOKIE=              # or: login zhihu
BILIBILI_COOKIE=
TIKHUB_API_KEY=            # Douyin
BAIDU_API_KEY=             # Baidu Qianfan AI Search
WEIBO_ACCESS_TOKEN=
XIAOHONGSHU_API_BASE=      # self-hosted xiaohongshu-mcp, auto-detected on 127.0.0.1:18060
GITHUB_TOKEN=
LAST30DAYS_DISABLE_BROWSER=1
INCLUDE_SOURCES=global
EXCLUDE_SOURCES=douyin
LAST30DAYS_HOT_FEEDS=
```

Precedence: process environment > project config > global config.

---

## Command reference

| Flag | Meaning |
|---|---|
| `--emit` | `compact` (default, for agents) / `md` / `json` / `html` / `html-path` / `context` / `path` |
| `--quick` / `--deep` | Faster (platforms chosen by question type) / more results per platform |
| `--days N` / `--as-of YYYY-MM-DD` | Window length (1–30, default 30) / end date for a historical window |
| `--search SOURCES` | Platforms or groups: `weibo`, `xhs`, `bili`, `zhihu`, `douyin`, `wechat`, `baidu`, `toutiao`, `cn`, `global`, `all`, `hn`, `github`, `reddit`, `x`, `youtube`… |
| `--global` / `--global-query Q` | Enable overseas sources / their English query |
| `--hot [keyword]` | Hot board; with `--hot-sources`, `--hot-limit`, `--hot-title` |
| `login <platform> [--cookie "..."]` | Save a platform session |
| `--diagnose [--probe-browser]` | Diagnostics; `--emit json` for machine-readable output |
| `setup` | First-time setup and config template |
| `--no-browser` | Don't use a browser for this run |
| `--refresh` / `--no-cache` / `--cache-ttl H` | Cache control (24 h by default) |
| `--save-dir DIR` / `--timeout SECS` / `--debug` | Save output / global timeout / debug logs |

---

## How it works

1. **Retrieve**: platforms run in parallel, each with its own timeout, so one stuck platform doesn't hold up the rest. Each tries API → login session → public endpoint → public web search, in that order.
2. **Clean**: normalize fields, drop items outside the window, dedupe within a platform, drop off-topic items, keep at most 3 items per author.
3. **Score** (0–100): relevance 45% + recency 25% + engagement 30%. Web-style sources (Baidu, WeChat) use relevance and recency only.
4. **Merge**: the topic's own words are removed before comparing platforms. Otherwise every result would look related just because it mentions the topic.
5. **Output**: compact evidence for the agent to synthesize, plus full report files.

---

## Layout

```
last30days-skill-cn/
├── SKILL.md                 # instructions the agent reads
├── scripts/
│   ├── last30days.py        # CLI entry
│   └── lib/                 # platform adapters, pipeline, hot board, rendering, diagnostics
├── skills/last30days/       # generated installable skill (don't edit by hand)
├── tests/                   # regression tests (no network)
└── .github/workflows/       # CI and the daily hot-board site
```

Contributors: start with [AGENTS.md](../AGENTS.md); technical details are in [SPEC.md](../SPEC.md); version history is in [release-notes.md](../release-notes.md).

---

<a id="usage-terms"></a>

## ⚠️ Disclaimer

> **Please read carefully. By using this project you agree to all of the terms below.**

1. **For learning and research only.** Commercial use is strictly prohibited.
2. Comply with all applicable laws, including PRC laws on cybersecurity, data security, personal-information protection and unfair competition.
3. Respect each platform's **Terms of Service** and **robots.txt**.
4. **Do NOT** use this project for large-scale or high-frequency scraping; collecting, storing or disseminating personal data; disrupting platform operations; reselling data; or offering automated data-collection services.
5. The developer assumes **no liability**; users bear all legal risk.
6. For infringement concerns, contact the author and it will be addressed promptly.

Browser mode drives a real browser with **your own** logged-in session, and pages issue their own requests. Nothing reverse-engineers encryption or bypasses security mechanisms. Platform interfaces change, and nothing here is guaranteed to keep working. Keep request frequency low (≥ 5 s between searches is a good rule).

---
