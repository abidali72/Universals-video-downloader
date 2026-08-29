# Universal Video Downloader — Project Documentation

A production-ready, modular, multi-platform video downloader with a unified
CLI and REST API. Supports **YouTube**, **TikTok**, **Instagram**,
**RedNote (Xiaohongshu)**, **Facebook** and **Snapchat**.

> **Repository root:** `redbook/` · **Version:** `1.0.0` (from `src/__init__.py`)

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Directory Structure](#directory-structure)
4. [Core Modules](#core-modules)
   - [models.py](#modelspy)
   - [exceptions.py](#exceptionspy)
   - [config.py](#configpy)
   - [router.py](#routerpy)
   - [base.py](#basepy)
   - [manager.py](#managerpy)
   - [utils.py](#utilspy)
5. [Platform Implementations](#platform-implementations)
6. [REST API](#rest-api)
7. [Web Dashboard](#web-dashboard)
8. [Task Queue](#task-queue)
9. [Configuration](#configuration)
10. [Docker & Deployment](#docker--deployment)
11. [Testing](#testing)
12. [Download Workflow](#download-workflow)
13. [CLI Reference](#cli-reference)

---

## Overview

This project is a unified video downloading system. It:

- Auto-detects the target platform from any URL via a regex-based `URLRouter`.
- Uses **yt-dlp** as the primary download engine for YouTube, TikTok,
  Instagram and Facebook.
- Implements **custom parsers/scrapers** for RedNote (mobile share page) and
  TikTok (no-watermark fallback).
- Uses **Selenium network-capture** for public Snapchat content.
- Exposes both a **CLI** (`downloader.py`) and a **FastAPI REST API** with a
  web dashboard.
- Supports concurrent batch downloads, retries with exponential backoff,
  global rate limiting, metadata sidecars (JSON), subtitles and audio-only
  MP3 extraction.

---

## Architecture

```
                         ┌────────────────────────────┐
                         │   downloader.py (CLI)       │
                         └─────────────┬──────────────┘
                                       │
                         ┌─────────────▼──────────────┐
                         │      DownloadManager       │  ── concurrency, retries,
                         │        (manager.py)        │     rate limiting
                         └─────────────┬──────────────┘
                                       │ routes URL / picks downloader
                         ┌─────────────▼──────────────┐
                         │        URLRouter           │  ── regex platform detection
                         │        (router.py)         │
                         └─────────────┬──────────────┘
                                       │
        ┌──────────┬──────────┬────────┴───┬──────────┬──────────┐
        ▼          ▼          ▼            ▼          ▼          ▼
   YouTube    TikTok    Instagram     RedNote     Facebook   Snapchat
   (yt-dlp)  (yt-dlp +  (yt-dlp +     (custom    (yt-dlp +  (Selenium
              scrape)   instaloader)  parser)    cookies)   capture)
        └──────────┴──────────┴───────────┬──────────┴──────────┘
                                          │
                          ┌───────────────▼────────────────┐
                          │        YtDlpDownloader          │  ── shared base: quality,
                          │           (base.py)             │     audio, subtitles,
                          └───────────────┬────────────────┘     progress, sidecars
                                          │
                          ┌───────────────▼────────────────┐
                          │    src/api (FastAPI + tasks)   │  ── REST API / queue
                          │    src/api/static (dashboard)  │
                          └────────────────────────────────┘
```

**Layering:** CLI → `DownloadManager` → `URLRouter` → platform downloaders →
shared `YtDlpDownloader`/`BaseDownloader` → filesystem (`./downloads/...`).

---

## Directory Structure

```
redbook/
├── downloader.py              # CLI entry point
├── config.yaml                # Configuration (UVD_* env overrides)
├── requirements.txt           # Python dependencies
├── Dockerfile                 # Multi-stage build (python:3.10-slim)
├── docker-compose.yml         # API + worker + Redis
├── README.md                  # Quick-start guide
├── TODO.md                    # Implementation checklist / changelog
├── PROJECT.md                 # This document
├── downloads/                 # Output directory (gitignored artifacts)
│   ├── Instagram/<YYYY-MM-DD>/…
│   └── Youtube/<YYYY-MM-DD>/…
├── src/
│   ├── __init__.py            # Public package API + __version__
│   ├── models.py              # VideoMetadata, DownloadResult
│   ├── exceptions.py          # Error hierarchy (DownloaderError + subtypes)
│   ├── config.py              # Config loading, merging, env overrides
│   ├── router.py              # URLRouter — regex platform detection
│   ├── base.py                # BaseDownloader + YtDlpDownloader
│   ├── manager.py             # DownloadManager, DownloadRequest
│   ├── utils.py               # sanitize_filename, sidecars, TokenBucket…
│   ├── platforms/
│   │   ├── __init__.py        # Registry + get_downloader factory
│   │   ├── youtube.py         # YouTubeDownloader (yt-dlp)
│   │   ├── tiktok.py          # TikTokDownloader (yt-dlp + scrape fallback)
│   │   ├── instagram.py       # InstagramDownloader (yt-dlp + instaloader)
│   │   ├── rednote.py         # RedNoteDownloader (custom parser)
│   │   ├── facebook.py        # FacebookDownloader (yt-dlp + cookies)
│   │   └── snapchat.py        # SnapchatDownloader (Selenium capture)
│   └── api/
│       ├── __init__.py        # Re-exports enqueue_download, get_task…
│       ├── server.py          # FastAPI app + endpoints
│       ├── tasks.py           # Task queue (RQ/Redis or in-memory thread)
│       └── static/
│           └── index.html     # Web dashboard (dark/light themes, preview)
├── tests/
│   ├── __init__.py
│   └── test_router.py         # 34+ tests (routing, config, sanitize, API)
└── examples/
    └── urls.txt               # Example batch URL file
```

---

## Core Modules

### models.py

Shared data structures used across the whole system.

| Class | Purpose |
|---|---|
| `VideoMetadata` | Normalised metadata for any platform: `platform`, `title`, `uploader`, `duration` (s), `thumbnail_url`, `description`, `upload_date` (ISO `YYYY-MM-DD`), `view_count`, `like_count`, `quality_options`, `subtitles`, `url`, `webpage_url`. Provides `to_dict()` / `from_dict()`. |
| `DownloadResult` | Outcome of a single download: `success`, `file_path`, `filename`, `metadata`, `quality`, `format`, `file_size`, `download_time`, `error_message`. Also `to_dict()` / `from_dict()`. |

### exceptions.py

Single root exception `DownloaderError(Exception)` with a `status_code`
attribute used by the REST API, plus typed subclasses:

| Exception | `status_code` | Meaning |
|---|---|---|
| `InvalidURLError` | 400 | Malformed / non-HTTP(S) URL |
| `UnsupportedPlatformError` | 422 | URL points to an unsupported platform |
| `AuthenticationError` | 401 | Login/cookie failure |
| `ContentNotFoundError` | 404 | Content does not exist |
| `PrivateContentError` | 403 | Private content |
| `AgeRestrictedError` | 403 | Age-gated content |
| `NetworkTimeoutError` | 504 | Request timed out |
| `RateLimitError` | 429 | Platform rate limiting |
| `StorageError` | 507 | Filesystem/storage failure |
| `MetadataExtractionError` | 502 | Metadata could not be extracted |
| `NoMediaFoundError` | 404 | Page exists but no media stream found |

All expose `to_dict()` for API serialisation.

### config.py

- Loads `config.yaml` (or `UVD_CONFIG` path), deep-merges with `DEFAULTS`,
  then applies `UVD_*` environment-variable overrides.
- Uses **Pydantic** `Settings` / `PlatformConfig` models for validation
  (with a `dataclass` fallback if Pydantic is unavailable).
- `get_settings()` caches the singleton; `load_settings(path)` reloads.
- Numeric env vars (`UVD_MAX_CONCURRENT_DOWNLOADS`, `UVD_TIMEOUT`, …) are
  coerced to `int`.

### router.py

- `URLRouter` compiles ordered `(platform, regex)` patterns and detects the
  platform from a URL — first match wins, with a hostname fast-path.
- `_validate()` normalises missing scheme, rejects whitespace and malformed
  hosts.
- `route(url, platform_override)` supports manual overrides; `PLATFORM_ALIASES`
  maps aliases (`yt`, `ig`, `xhs`, `fb`, `tt`, `snap`, …) to canonical names.
- `supported_platforms()` returns `["youtube", "tiktok", "instagram",
  "rednote", "facebook", "snapchat"]`.

### base.py

Two base classes:

- **`BaseDownloader(ABC)`** — abstract contract requiring
  `extract_metadata(url)` and `download(url, …)`. Provides shared helpers:
  `_output_directory()` (builds `./downloads/<Platform>/[YYYY-MM-DD]/`),
  `_resolve_quality()` (handles `8k`/`4k` aliases, `allowed_qualities`),
  `_build_result()`, `_handle_ytdlp_error()`.
- **`YtDlpDownloader(BaseDownloader)`** — the primary engine wrapper:
  - `_FORMAT_SPECS` maps quality → yt-dlp format selector
    (`bestvideo[height<=…]+bestaudio/…`).
  - `_base_ytdl_opts()` builds yt-dlp options: quality, audio-only MP3 via
    `FFmpegExtractAudio`, subtitles (SRT), progress hooks, cookies, proxy,
    retries, `merge_output_format=mp4`.
  - `download()` first extracts metadata (to get upload date for the output
    dir), downloads to a temp dir, renames to `[Title]_[Quality].[ext]`
    (deduplicated with ` (1)`, ` (2)`… suffixes), enforces `max_file_size`,
    and writes a JSON **sidecar** with `task` + `metadata`.
  - `_translate_ytdlp_error()` maps yt-dlp error strings to the typed
    exception hierarchy.

### manager.py

- `DownloadRequest` dataclass: `url`, `quality`, `audio_only`, `subtitles`,
  `platform` (override), `cookies`, `metadata_only`.
- `DownloadManager` orchestrates:
  - Builds platform downloaders via the registry factory
    (`get_downloader`), filtering kwargs to the concrete class signature.
  - `download_single()` — resolves platform, checks `platforms.<name>.enabled`,
    applies the global `TokenBucket` rate limiter, retries retryable errors
    (`NetworkTimeoutError`, `RateLimitError`, `StorageError`) with
    exponential backoff + jitter (`_backoff`).
  - `download_batch()` — `ThreadPoolExecutor` concurrency
    (`max_concurrent_downloads`), preserving input order in results.
  - `_metadata_only()` — metadata extraction without download.

### utils.py

- `sanitize_filename()` — strips Windows/Unix-invalid characters, collapses
  whitespace, trims trailing dots/spaces, prefixes reserved names
  (`CON`, `PRN`, `AUX`, `COM*`, `LPT*`), enforces max length (default 150).
- `safe_path()`, `ensure_dir()` — path helpers.
- `write_sidecar()` — pretty-printed JSON metadata next to the media file.
- `format_size()`, `format_duration()` — human-readable formatting.
- `TokenBucket` — thread-safe rate limiter with `acquire()`.

---

## Platform Implementations

All downloaders are registered via the `@register` decorator in
`src/platforms/__init__.py` and created through `get_downloader(platform)`.

| Platform | Class | Engine / Strategy | Notes |
|---|---|---|---|
| YouTube | `YouTubeDownloader` | yt-dlp | Up to 8K/4K/1080p/720p/480p; Shorts, live; subtitles; `format_sort` prefers `res:4320`, `h264`, `mp4`. |
| TikTok | `TikTokDownloader` | yt-dlp → scrape fallback | Fallback parses the `__UNIVERSAL_DATA_FOR_REHYDRATION__` JSON / regex CDN URLs and strips `playwm` → `play` for no-watermark. |
| Instagram | `InstagramDownloader` | yt-dlp + instaloader | Stories via instaloader; posts/reels fall back to instaloader direct video URL when yt-dlp fails. |
| RedNote | `RedNoteDownloader` | Custom HTTP parser | Parses `window.__INITIAL_STATE__`, JSON-LD and CDN regex from the mobile share page; optional proxy; supports audio-only. |
| Facebook | `FacebookDownloader` | yt-dlp + cookies | Requires Netscape `cookies.txt` when `cookies_required`; Watch/Reels/Live/posts; subtitles. |
| Snapchat | `SnapchatDownloader` | Selenium network-capture | Headless Chrome captures `performance.getEntriesByType('resource')` for public Spotlight content; prefers `mp4` over `m3u8`/images. |

Platform-specific `YTD_OPTS` merge onto the shared base options (concrete
class wins). Custom downloaders (RedNote, Snapchat, TikTok fallback) use
`requests` streaming with 256 KiB chunks and progress callbacks.

---

## REST API

FastAPI app in `src/api/server.py`, version `1.0.0`. Interactive docs at
`http://localhost:8000/docs`.

| Method | Endpoint | Description |
|---|---|---|
| GET | `/` | Serves the web dashboard (`static/index.html`) |
| GET | `/health` | Health check; includes Redis ping status |
| POST | `/api/download` | Queue a single download `{url, quality, audio_only, subtitles, cookies, platform}` → `{task_id, status}` |
| GET | `/api/status/{task_id}` | Poll task status/result (JSON-safe payload) |
| GET | `/api/preview/{task_id}` | Stream the downloaded media (Range-aware `FileResponse`; MIME map for mp4/webm/mkv/mov/avi/mp3/m4a/aac/wav/flac/ogg) |
| POST | `/api/batch` | Queue multiple URLs → `{batch_id, task_ids, count}` |
| GET | `/api/supported-platforms` | List platforms + per-platform enabled/default_quality |

CORS is wide open (`*`). Pydantic models `DownloadRequestIn` / `BatchRequestIn`
validate request bodies.

---

## Web Dashboard

`src/api/static/index.html` — a single-file SPA served at `/`:

- **Download form** with URL input, live client-side platform detection chip,
  quality dropdown (best/8k/4k/1080p/720p/480p/audio), platform override,
  audio-only and subtitles checkboxes.
- **Task table** polling `/api/status/{id}` every 1.5 s; status badges
  (queued/processing/completed/failed), progress bars, file paths, copy button.
- **Preview modal** streaming `/api/preview/{task_id}` into `<video>`/`<audio>`
  (or thumbnail image), with a metadata grid (platform, quality, format, size,
  duration, uploader, upload date, views, likes, download time) and
  "Open file" / "Copy path" actions.
- **Dark/light theme** toggle with `localStorage` persistence and
  system-preference detection (`[data-theme="dark"]` / `[data-theme="light"]`).

---

## Task Queue

Implemented in `src/api/tasks.py`.

- **Mode** — controlled by `UVD_TASK_MODE` (`auto` | `thread` | `redis`):
  - `thread`: in-process `ThreadPoolExecutor(max_workers=3)`.
  - `redis`: **RQ** queue named `downloads` (worker command:
    `rq worker downloads --url redis://…`).
  - `auto`: uses Redis/RQ if reachable, otherwise falls back to the in-memory
    thread pool.
- **Task store** — thread-safe in-memory `_MemoryStore` (always used for
  bookkeeping; RQ mode also mirrors job id/status).
- **JSON safety fix** — internal `Future`/job objects are stored under
  `_INTERNAL_KEYS` (`_future`, `future`, `job`) and stripped by
  `_public_payload()`, so `/api/status/{id}` always returns JSON-serialisable
  data (regression-tested; previously returned HTTP 500).
- `_run_download_task(request)` executes a download and produces
  `{status, result, elapsed_seconds, completed_at}`.
- `WORKER_FUNCS` exposes the function for the RQ worker entrypoint.

---

## Configuration

All settings live in `config.yaml`; every value can be overridden with a
`UVD_*` environment variable (see `config.py::_env_overrides`).

```yaml
output_dir: ./downloads
max_concurrent_downloads: 3
timeout: 300
max_retries: 3
rate_limit: 10            # requests per second
allowed_qualities: [best, 1080p, 720p, 480p, audio]
cookies_path: ./cookies
log_level: INFO
max_file_size: 1073741824 # 1GB
redis_url: redis://localhost:6379/0

platforms:
  youtube:  { enabled: true,  default_quality: 1080p }
  tiktok:   { enabled: true,  remove_watermark: true }
  instagram:{ enabled: true,  download_stories: true }
  rednote:  { enabled: true,  proxy: optional }
  facebook: { enabled: true,  cookies_required: true }
  snapchat: { enabled: true,  public_only: true }
```

| Env var | Purpose |
|---|---|
| `UVD_CONFIG` | Alternate `config.yaml` path |
| `UVD_OUTPUT_DIR` | Output root directory |
| `UVD_MAX_CONCURRENT_DOWNLOADS` | Thread-pool size |
| `UVD_TIMEOUT` | Network timeout (seconds) |
| `UVD_MAX_RETRIES` | Retry count for transient errors |
| `UVD_RATE_LIMIT` | Global requests/second cap |
| `UVD_COOKIES_PATH` | Default cookies file |
| `UVD_LOG_LEVEL` | `DEBUG/INFO/WARNING/ERROR` |
| `UVD_MAX_FILE_SIZE` | Max file size in bytes (0 = unlimited) |
| `UVD_REDIS_URL` | Redis connection string |
| `UVD_TASK_MODE` | `auto`, `thread`, or `redis` |
| `UVD_API_PORT` | API port (default `8000`) |

---

## Docker & Deployment

**Multi-stage `Dockerfile`** (`python:3.10-slim`):

1. **builder** — installs build deps + FFmpeg and wheels every dependency
   (`pip wheel --wheel-dir=/wheels`).
2. **runtime** — installs FFmpeg, CA certs, fonts/Xvfb + Chrome libs for
   Selenium, then `pip install --no-index --find-links=/wheels`; creates a
   non-root `downloader` user; sets `PYTHONPATH=/app`; healthcheck curls
   `/health`; default `CMD ["python", "-m", "src.api.server"]`.

**`docker-compose.yml`** (3 services):

| Service | Purpose |
|---|---|
| `api` | Serves FastAPI on `:8000`; `UVD_TASK_MODE=redis` |
| `worker` | Runs `rq worker downloads --url redis://redis:6379/0` |
| `redis` | `redis:7-alpine` with healthcheck (`redis-cli ping`) |

Shared named volumes: `downloads`, `cookies`, `redis-data`.

---

## Testing

Run with:

```bash
pip install -r requirements.txt
pytest tests/ -v
```

`tests/test_router.py` covers (34+ tests passing):

- **URL routing** — parametrised detection for all 6 platforms, unsupported
  URLs, invalid URLs, platform overrides (incl. aliases), supported-platforms
  list.
- **Filename sanitisation** — invalid chars, reserved names, trailing dots,
  whitespace, empty input, max length.
- **Config loading** — defaults, `UVD_*` env overrides.
- **API sanity** — `/health`, `/api/supported-platforms`, bad download URL
  (400), empty batch (400).
- **Regression** — task status payload is JSON-serialisable while queued and
  after completion (no leaked `Future`, no HTTP 500).

---

## Download Workflow

For a single URL via `YtDlpDownloader`:

1. `URLRouter` detects/validates the platform (or manual override).
2. `DownloadManager` checks the platform is enabled, builds the downloader,
   applies the rate limiter.
3. Downloader calls `extract_metadata(url)` → `VideoMetadata` (title,
   uploader, duration, thumbnail, upload date, counts…).
4. Output dir `./downloads/<Platform>/<YYYY-MM-DD>/` is created.
5. yt-dlp downloads to a `.tmp/` folder with the chosen quality/audio/
   subtitle options and progress callbacks.
6. The output is renamed to `[Sanitized Title]_[Quality].mp4|.mp3`
   (deduplicated if the name exists).
7. `max_file_size` guard is enforced (file deleted if exceeded).
8. A JSON sidecar `[Title]_[Quality].json` is written with `task` + `metadata`.
9. `DownloadResult` is returned (success/failure, path, size, elapsed time).

On failure, retryable errors (timeout, rate limit, storage) trigger
exponential backoff retries up to `max_retries`.

---

## CLI Reference

```bash
python downloader.py --url <url>                    # auto-detect + download
python downloader.py --url <url> --quality 1080p    # quality selection
python downloader.py --url <url> --audio-only       # MP3 extraction
python downloader.py --url <url> --platform youtube # manual override
python downloader.py --url <url> --metadata-only    # metadata JSON only
python downloader.py --url <url> --subtitles        # subtitles (YT/FB)
python downloader.py --url <url> --cookies cookies.txt
python downloader.py --batch urls.txt --quality 720p  # batch download
python downloader.py --api --port 8000                # run REST API
```

**Exit codes:** `0` = all succeeded · `1` = one or more failed · `2` = usage /
batch-file error.

**Output layout:**

```
downloads/
└── Youtube/
    └── 2024-05-20/
        ├── Rick Astley - Never Gonna Give You Up_1080p.mp4
        └── Rick Astley - Never Gonna Give You Up_1080p.json   # sidecar
```

