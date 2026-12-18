# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

AVRadar (formerly JavSP) is a multi-source AV metadata scraper. It extracts video IDs from filenames, scrapes metadata from multiple websites, aggregates the data, and creates NFO files for media centers like Emby, Jellyfin, and Kodi.

## Sensitive Content Discipline (applies to every session AND every subagent)

LLM providers content-filter this project's subject matter. Filtering is **density-cumulative**: word roots inside crawler/enum/module names are harmless, but raw Japanese titles, genre tag lists, and clusters of real site domains cross the threshold and can terminate the session.

- Never quote real site domains/URLs in conversation, review reports, or subagent prompts. Use module names (`avradar/web/jav321.py`, "jav321") instead of URLs.
- Never paste raw content from `data/genre_*.csv`, scraped pages, NFO samples, or fixture-like JSON (Japanese titles, actress names, genre tags). Cite file paths and field names only.
- **Subagents do not see memory files.** When dispatching review/research subagents, copy the two prohibitions above into the prompt verbatim.
- Review code with `git diff -- avradar/` (plus `unittest/` if needed), never a bare repo-root `git diff`.
- Analyze site pages only after `uv run python sanitize_page.py <URL>`; feed only the masked `skeleton/*.html`. `skeleton/*.map.txt` is the only file holding real domains — look entries up on demand, never paste it.

## Build & Test Commands

```bash
# Install dependencies (development: pytest/flake8/httpx live in the `dev` extra —
# a bare `uv sync` PRUNES them from the venv and breaks test collection)
uv sync --extra dev

# Run the CLI application
uv run avradar

# Run the WebUI server
uv run server
# or
uv run python -m avradar.server

# Run all unit tests (includes online crawler structure test; needs network)
AVRADAR_CONFIG=config.yml uv run pytest unittest/

# Run offline unit tests only (same as CI)
AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe"

# Run online crawler structure test (single crawler via -k)
uv run pytest unittest/test_crawler_structure.py -k jav321

# Run specific test files
AVRADAR_CONFIG=config.yml uv run pytest unittest/test_avid.py
AVRADAR_CONFIG=config.yml uv run pytest unittest/test_file.py

# Frontend JS tests (no build step; run directly with node)
node unittest/js/yaml.test.mjs

# Static check: F-codes (undefined names etc.)
# NOTE: only refactor-owned dirs are held to zero-F; web/ has pre-existing
# star-import noise (F403/F405) that is out of scope
uv run flake8 avradar/core avradar/utils avradar/scheduler avradar/cli.py --select=F
uv run flake8 avradar/ --select=F821   # repo-wide: must be zero
```

**Test env quirk (Windows)**: always prefix pytest with `AVRADAR_CONFIG=config.yml`. Without it, `/app/config` can resolve to `<drive>:\app\config` and load an unrelated machine-local config, making test_avid/test_file fail environmentally. CI on GitHub runners doesn't hit this (`/app/config` doesn't exist there).

**Online crawler tests additionally need a proxy**: the repo-root dev config has `proxy_server: null`, so GFW-blocked crawlers (missav etc.) time out going direct. Prefix with `AVRADAR_NETWORK__PROXY_SERVER=http://127.0.0.1:7890` (confz nested-key env override; same mechanism `tools/verify_crawler.py` uses).

## Docker Release Pipeline

Published images are built by `.github/workflows/docker-publish.yml` and pushed to GitHub Container Registry (`ghcr.io/jerry046918/avradar`, tags `latest` + commit/tag refs). For LAN/offline hosts that cannot pull from registries, `tools/release_image.sh` builds → smoke tests → exports a tar:

```bash
bash tools/release_image.sh              # build (latest + version tags) → smoke container
                                          # (health/HTML/token-auth/version checks) → docker save
                                          # → dist/avradar-webui-<ver>.tar + .sha256
SMOKE_PORT=18081 bash tools/release_image.sh   # override smoke port if occupied
```

The script prints the target-side steps (`docker load`, volume/ownership setup, compose env incl. `AVRADAR_WEBUI__HOST=0.0.0.0` and `AVRADAR_WEBUI__TOKEN`).

Local development container:

```bash
docker compose up -d                     # build & start (WebUI at http://localhost:8080)
docker compose build --no-cache && docker compose up -d   # rebuild after code changes
docker logs avradar-webui -f
docker compose down
```

Notes: the image runs as non-root (build args `UID`/`GID`, default 1000; override with compose `user:`); version is injected via `--build-arg AVRADAR_VERSION` (`SETUPTOOLS_SCM_PRETEND_VERSION`); `/health` is the healthcheck endpoint (auth-exempt).

## Architecture

### Entry Points
- `avradar/cli.py`: CLI interaction layer with `entry()` function (called by the thin `avradar/__main__.py` shell; pyproject entry `avradar.__main__:entry`)
- `avradar/server.py`: WebUI FastAPI server entry point

### Package Layout & Dependency Rules
```
avradar/
├── cli.py / __main__.py   # CLI 交互层（终端副作用只在此发生）；__main__ 为薄壳
├── scanner.py             # 扫描文件夹、识别番号 → Movie 列表
├── core/                  # 刮削域核心（CLI/WebUI/定时三方共用，零展示层依赖、零导入副作用）
│   ├── registry.py        #   import_crawlers：按配置动态导入爬虫
│   ├── crawler.py         #   parallel_crawler：多线程并发抓取
│   ├── summarizer.py      #   info_summary：多源数据汇总
│   ├── naming.py          #   generate_names + 文件名合法化/截断
│   ├── pipeline.py        #   _scrape_movies 七步管线 + run_normal_mode(_with_callback)
│   ├── progress.py        #   TqdmProgress / CallbackProgress 进度适配器
│   ├── alias.py           #   女优别名表（数据文件 data/actress_alias.json）
│   ├── artwork.py         #   封面下载/海报处理
│   └── translate.py       #   翻译服务
├── utils/                 # strings / fs / images / misc 通用工具（无内部依赖）
├── scheduler/             # scheduler.py(线程调度) + history.py(扫描历史+进度事件记录器+到期判定)
│                          # + logs.py(执行日志) + flow.py(定时扫描用例 run_scheduled_scan)
│                          # + retention.py(定期清理线程+用例) + deletion_log.py(删除台账)
│                          # + fsops.py(删除安全助手+共享删除核心 delete_record_files)
├── task_manager.py / progress_tracker.py
├── api/                   # 路由
├── web/                   # 站点爬虫（parse_data 契约）+ base + exceptions + proxyfree
└── webui/                 # 前端静态 SPA
```
Dependency direction: `utils → (none)`; `config/datatype/avid → utils/config`; `web → config/datatype`; `core → config/datatype/utils/web.base/nfo/cropper`; `scanner → config/datatype/avid/utils`; `scheduler → core/scanner`; `server/api/task_manager` never import `cli` or `__main__`; only `cli` touches terminal side effects (print hijack, pretty_errors, stdout reconfigure).

### Core Processing Pipeline (`avradar/core/`)
- `crawler.parallel_crawler()`: Multi-threaded scraping from multiple sites, with early exit — once the union of successful crawlers covers `crawler.required_keys`, a 2s grace period elapses and remaining threads are abandoned (daemon; their late progress events are suppressed via a cutoff event so they can't pollute the next movie's progress). Priority (`selection` list order) only governs merge order in the summarizer, never scrape scheduling
- `summarizer.info_summary()`: Aggregates data from all sources into final MovieInfo
- `pipeline.run_normal_mode()`: Main processing pipeline for all movies (CLI)
- `pipeline.run_normal_mode_with_callback()`: Pipeline variant for WebUI/scheduled scans with progress callbacks

### Core Data Types (`avradar/datatype.py`)
- `Movie`: Represents a video file with its ID (dvdid/cid), associated files, and scraped info
- `MovieInfo`: Contains all metadata fields (title, actress, cover, genre, etc.)
  - `get_info_dic()`: Returns dict for template filling (handles empty config lists safely)
- `GenreMap`: CSV-based mapping for normalizing genre tags across sites

### Configuration (`avradar/config.py`)
- Uses `confz` + Pydantic for configuration from `config.yml`
- `Cfg` class is the singleton config accessor
- Supports environment variables with `AVRADAR_` prefix, nested keys via `__` (e.g. `AVRADAR_WEBUI__TOKEN`; backward compat: `JAVSP_`) and CLI args with `-o` prefix
- `Cfg.reload()`: Clears singleton cache and reloads config from file
- Key config classes: `Scanner`, `Network`, `Crawler`, `Summarizer`, `Translator`, `WebUIConfig`, `SchedulerConfig`, `RetentionConfig`

### Web Crawlers (`avradar/web/`)
Each crawler module follows a consistent pattern:
1. Exports `parse_data(movie: MovieInfo)` function that populates the MovieInfo object
2. Uses `Request` class from `base.py` for HTTP requests (handles proxy, cloudscraper)
3. Raises exceptions from `exceptions.py` (MovieNotFoundError, SiteBlocked, etc.)
4. **Important**: Always check xpath results for empty lists before accessing `[0]`

**Error Handling in Crawlers**:
- Catch `IndexError` when accessing xpath results
- Raise `MovieNotFoundError` if page structure is unexpected or movie not found
- Use `.get()` method with defaults for optional dictionary access

Cookie requirements by crawler (2026-10 verified; dead crawlers removed):
- **No cookie needed**: jav321, airav, avwiki, dl_getchu, fc2, fc2ppvdb, gyutto, missav, netflav
- **Built-in age verification**: mgstage, prestige (handled automatically)
- **Login required**: javdb (browser cookies via `avradar/chromium.py`, or config-file cookie)

missav specifics: site sits behind a Cloudflare managed challenge that cloudscraper cannot pass — the crawler uses a module-local `curl_cffi` session with Chrome TLS impersonation (`avradar/web/missav.py`). The domain is GFW-blocked: requests must go through the configured proxy (direct connection times out; deployments need a proxy egress).

netflav specifics: two-hop crawler — search page (`?type=title&keyword=<dvdid>`) then detail page by internal videoId token; both pages carry `__NEXT_DATA__` JSON which the crawler parses instead of DOM (`avradar/web/netflav.py`). Result matching is anchored on the normalized `code` field (same semantics as jav321's norm_id). Plain requests pass (no CF challenge), the domain is not GFW-blocked, and edge SSL resets (~1/6) are retried once in-module.

Removed dead crawlers (2026-10): avsox, arzon, arzon_iv, fc2fan, njav.
Removed dead crawlers (2026-10-11, dual-path verified unreachable): javbus, javlib, javmenu, fanza. The `cid` selection group remains since ID routing still uses the data_src type (gyutto lives there in deployments that enable it — it needs a proxy rule routing its domain via an appropriate region node).

### ID Extraction (`avradar/avid.py`)
- `get_id()`: Extracts DVD ID from filename using regex patterns
- Handles special formats: FC2, HEYDOUGA, GETCHU, GYUTTO, cid formats

### WebUI Architecture (`avradar/server.py` + `avradar/api/`)

FastAPI-based web interface with:

**API Routes** (`avradar/api/`):
- `config.py`: Configuration management (`/api/config`)
- `crawlers.py`: Crawler testing and cookie management (`/api/crawlers`)
- `tasks.py`: Scan and scraping tasks (`/api/tasks`)
- `files.py`: Directory browsing and file operations (`/api/files`)
- `scheduler.py`: Scheduled scanning configuration (`/api/scheduler`)

**Supporting Modules**:
- `progress_tracker.py`: WebSocket-based progress broadcasting with `MovieProgress`, `TaskProgress`
- `task_manager.py`: Async task execution management via `TaskManager` singleton
- `scheduler/scheduler.py`: Scheduled scanning with retry for failed items
  - `scheduler/history.py`: `ScanHistory` tracks scraping results (pending, success, failed); `classify_progress_event`/`record_outcome` convert progress events into history records (shared by task_manager and scheduled scans)
  - `scheduler/logs.py`: `ExecutionLogManager` stores task execution logs in JSON
  - `scheduler/flow.py`: `run_scheduled_scan` use case (scan → filter by history → scrape → record)
  - `scheduler/scheduler.py`: `ScanScheduler` background thread for scheduled scanning

**Frontend** (`avradar/webui/`):
- Four-page hash-routed SPA: dashboard / library / crawlers / settings (`#/dashboard` etc.); library page has three inner tabs (records / task history / deletion ledger) with record favorite stars, per-record size + occupancy summary, and retention countdown hints; settings page has a retention group alongside the scheduler group
- ES modules, zero build step:
  - `js/main.js`: router (unknown hash falls back to dashboard), nav wiring, `beforeLeave` dirty-page guard
  - `js/store.js`: tiny pub/sub state store; pages subscribe to slices (`taskProgress`, `wsConnected`, ...)
  - `js/api.js`: grouped API client (config/crawlers/tasks/files/scheduler); token injected per request
  - `js/ws.js`: WebSocket client (`/ws/progress`) with exponential backoff reconnect; progress messages land in `store.taskProgress`
  - `js/ui/`: shared widgets — `dom.js` (el helper), `toast.js`, `modal.js`, `cover.js`, `yaml.js`
  - `js/pages/`: page modules implementing the `mount(container)` / `unmount()` protocol
- Dark theme via CSS custom properties (`css/tokens.css`); layered `base.css` / `components.css` / `pages.css`
- JS unit tests: `unittest/js/yaml.test.mjs` (run with `node`, wired into CI)

### Key Processing Flow
1. `scanner.scan_movies()`: Scans directory for video files
2. `avid.get_id()`: Extracts video ID from filename
3. `core.crawler.parallel_crawler()`: Scrapes all configured sites in parallel
4. `core.summarizer.info_summary()`: Merges data based on configured priority
5. `core.naming.generate_names()`: Generates output paths from template patterns
6. `nfo.write_nfo()`: Creates NFO file with final metadata
7. `Movie.rename_files()`: moves or hard-links the video and, when `transfer_subtitles` is on, its sidecar subtitles

### Web Exceptions (`avradar/web/exceptions.py`)
- `CrawlerError`: Base class for all crawler errors
- `MovieNotFoundError`: Movie not found on site
- `MovieDuplicateError`: Multiple matches found
- `SiteBlocked`: IP blocked by site
- `SitePermissionError`: Insufficient permissions
- `CredentialError`: Missing cookies/credentials
- `WebsiteError`: Unexpected HTTP status

## Configuration

The repo-root `config.yml` is the developer's personal runtime config (gitignored); `data/config.yml` is the tracked deployment template used by Docker and the WebUI config template; `data/config.default.yml` is the first-boot default config template (server's `create_default_config` reads it and substitutes the literal `{media_dir}` token — token appears exactly once, do not add comments to this file; output must stay byte-identical, see `unittest/` golden behavior). Customize:
- `crawler.selection`: Which crawlers to use for different video types (normal, fc2, cid, getchu, gyutto); list order = summarizer merge priority (first source wins per field, later ones fill gaps)
- `crawler.required_keys`: Fields the final info must have (also validated post-summary); doubles as the early-exit criterion
- `crawler.early_exit` (default true): stop waiting for stragglers once successful crawlers jointly cover `required_keys` (2s grace); empty `required_keys` disables it
- `summarizer.path.output_folder_pattern`: Output directory naming pattern
- `summarizer.path.basename_pattern`: File naming pattern
- `summarizer.path.hard_link`: Use hard links instead of moving files
- `summarizer.path.transfer_subtitles` (default true): sidecar subtitles travel with the video — files in the video's folder named `<video-stem>` or `<video-stem>.<tag>` with a subtitle extension (`.srt .ass .ssa .sub .idx .vtt .smi`) are moved/hard-linked like the video and renamed to `<basename>[-CDi][.<tag>]<ext>`; transferred source paths are stored on the history record (`subtitle_files`) so manual/retention deletion removes them too
- `translator.engine`: Translation service (google, bing, baidu, claude, openai; claude engine has a configurable `model`, default `claude-haiku-4-5`)
- `scheduler`: Scheduled scanning settings (enabled, interval_minutes, retry_failed)
- `retention`: Reverse retention cleanup (enabled [default false], retain_days [default 7]) — unfavorited successful records older than `retain_days` days get source files + output dir deleted and the record removed by the `RetentionCleaner` thread; favorites (star in library page) are permanently exempt; every deletion (auto or manual) is recorded in the deletion ledger (`scheduler/deletion_log.py`)
- `webui`: WebUI settings (host [default 127.0.0.1], port, auto_open_browser, token [unset = no auth])

Variables for naming patterns: `{num}`, `{title}`, `{actress}`, `{date}`, `{year}`, `{label}`, `{genre}`, `{censor}`, etc.

**Important Config Notes**:
- `network.proxy_free`: Dict mapping CrawlerID to proxy-free URL. Use `.get()` method to avoid KeyError when empty
- `summarizer.censor_options_representation`: List with at least 2 elements for censor/uncensor, or empty for defaults
- ISO 8601 Duration format required: `PT30S` (not `30s`), `PT0S` (not `0s`)

## Common Pitfalls & Solutions

### IndexError in Crawlers
**Problem**: `list index out of range` when accessing xpath results
**Solution**: Always check if list is empty before accessing:
```python
# Bad
title = html.xpath("//h1/text()")[0]

# Good
titles = html.xpath("//h1/text()")
if not titles:
    raise MovieNotFoundError(__name__, movie_id)
title = titles[0]
```

### KeyError in proxy_free Access
**Problem**: `Cfg().network.proxy_free[CrawlerID.jav321]` fails when config is empty
**Solution**: Use `.get()` with fallback:
```python
base_url = str(Cfg().network.proxy_free.get(CrawlerID.jav321, permanent_url))
```

### Empty List in censor_options_representation
**Problem**: `censor_options_representation[0]` fails when list is empty
**Solution**: Check list length (handled in `datatype.py`):
```python
censor_opts = Cfg().summarizer.censor_options_representation
if len(censor_opts) >= 2:
    censor = censor_opts[1 if uncensored else 0]
else:
    censor = '无码' if uncensored else '有码'
```

## Adding a New Crawler

1. Create `avradar/web/<name>.py`
2. Import base utilities: `from avradar.web.base import *`
3. Define `parse_data(movie: MovieInfo)` function. Field conventions: `duration` = minutes as a string, `publish_date` = `YYYY-MM-DD` string, list fields = `None` when empty (not `[]`)
4. If the crawler reaches the movie via search, anchor results on the queried avid (normalize to "letter label + digits", see `norm_id` in jav321/netflav) and reject fuzzy-search mismatches — a wrong movie's data silently entering the summary is worse than a miss
5. Add crawler name to `CrawlerID` enum in `config.py`
6. Add a row to `CASES` in `unittest/test_crawler_structure.py` (crawler name, a verified avid, dvdid/cid, extra required fields), then run `uv run pytest unittest/test_crawler_structure.py -k <name>` to confirm it passes. Never assert on or log field values — test output must contain field names only
7. Update `CRAWLER_INFO` in `avradar/api/crawlers.py` with cookie type info
8. Hand the crawler to the user for human verification: `uv run python tools/verify_crawler.py <name> <avid>` (parsed values must never enter the LLM conversation — see discipline above)

## Debugging Tips

1. **Enable debug logging**: Set logging level to DEBUG to see full stack traces
2. **Check crawler import**: If crawler fails silently, check `import_crawlers()` in `avradar/core/registry.py`
3. **Live crawler diagnosis**: `tools/diagnose_live_scraping.py` (flags: `--only a,b,c` to pick crawlers, `--direct` for no-proxy; uses `tools/diagnose_config.yml` via its own path — keep the trio together; masks real domains in output). `tools/diagnose_all_sites.py` does raw per-site reachability (proxy + direct). Never paste their raw output into conversation (domain discipline above)
4. **Per-crawler human verification**: `uv run python tools/verify_crawler.py <爬虫名> <番号>...` prints every parsed field plus the detail-page URL for eyeball comparison in a browser — output contains real metadata and must stay in the user's terminal. Defaults to a local proxy (`127.0.0.1:7897`, injected via `AVRADAR_NETWORK__PROXY_SERVER` since the ambient config usually leaves `proxy_server` null); `--proxy`/`--direct` to override
5. **Config not persisting**: Ensure `Cfg.confz_instance = None` is called after config changes
6. **Docker volume issues**: Verify volume mounts with `docker inspect <container>`
7. **File scanning issues**: Check `filename_extensions` config uses dots (`.mp4`) vs no dots (`mp4`)
