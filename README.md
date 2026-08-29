# Universal Video Downloader

A production-ready, modular, multi-platform video downloader with a unified
CLI and REST API. Supports **YouTube**, **TikTok**, **Instagram**,
**RedNote (Xiaohongshu)**, **Facebook** and **Snapchat**.

---

## Features

| Capability | Details |
|---|---|
| **Auto platform detection** | Regex-based `URLRouter` detects the platform from any URL |
| **YouTube** | yt-dlp; up to 8K/4K/1080p/720p/480p; audio-only MP3; subtitles |
| **TikTok** | yt-dlp + custom no-watermark scrape fallback (1080p) |
| **Instagram** | yt-dlp + instaloader; posts, reels, stories, IGTV |
| **RedNote** | Custom parser (mobile share page / JSON state, optional proxy) |
| **Facebook** | yt-dlp with cookies; Watch, Reels, Live, posts; subtitles |
| **Snapchat** | Selenium network-capture; public Spotlight content only |
| **Quality selection** | `best`, `8k`, `4k`, `1080p`, `720p`, `480p`, `audio` |
| **Metadata** | title, uploader, duration, thumbnail, description, upload date, views/likes |
| **Batch** | File-based batch (`urls.txt`) with concurrent downloads |
| **Progress** | tqdm-style progress in CLI; progress hooks for programmatic use |
| **Rate limiting** | Token-bucket limiter (`rate_limit` req/s) |
| **Retries** | Exponential backoff with jitter for transient errors |
| **Cookies** | Netscape `cookies.txt` support (Facebook/Instagram) |
| **Subtitles** | YouTube & Facebook subtitle extraction (SRT) |
| **Audio-only** | MP3 extraction via FFmpeg |
| **JSON sidecars** | Full metadata written next to every file |
| **Output layout** | `./downloads/[Platform]/[YYYY-MM-DD]/[Title]_[Quality].[ext]` |

---

## Installation

### Local (recommended)

```bash
# 1. Create a virtual environment
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Install FFmpeg (required for merging & audio extraction)
#    - Windows: https://ffmpeg.org/download.html  (add to PATH)
#    - macOS:   brew install ffmpeg
#    - Ubuntu:  sudo apt install ffmpeg
```

### Docker

```bash
docker compose up --build
# API  -> http://localhost:8000
# Docs -> http://localhost:8000/docs
```

---

## CLI Usage

```bash
# Single video (auto-detects platform)
python downloader.py --url "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

# Quality selection
python downloader.py --url <url> --quality 1080p
python downloader.py --url <url> --quality 8k

# Audio only (MP3)
python downloader.py --url <url> --audio-only

# Audio only with MP3 bitrate selection (64-320 kbps, default 192)
python downloader.py --url <url> --audio-only --audio-quality 320

# Manual platform override
python downloader.py --url <url> --platform youtube

# Batch download from a file
python downloader.py --batch urls.txt --quality 720p

# Cookies (Facebook / Instagram)
python downloader.py --url <url> --cookies cookies.txt

# Subtitles (YouTube / Facebook)
python downloader.py --url <url> --subtitles

# Also save the video thumbnail image (.jpg) next to the media file
python downloader.py --url <url> --thumbnail

# Metadata only (no download)
python downloader.py --url <url> --metadata-only

# Run the REST API
python downloader.py --api --port 8000
```

### Exit codes
- `0` — all downloads succeeded
- `1` — one or more downloads failed
- `2` — usage / batch file error

---

## REST API

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Health check (includes Redis status) |
| POST | `/api/download` | Queue a single download |
| GET | `/api/status/{task_id}` | Poll task status / result |
| POST | `/api/batch` | Queue multiple URLs |
| GET | `/api/supported-platforms` | List supported platforms |

### Example

```bash
# Queue a download
curl -X POST http://localhost:8000/api/download \
  -H "Content-Type: application/json" \
  -d '{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "quality": "1080p"}'
# {"task_id": "uuid", "status": "processing"}

# Check status
curl http://localhost:8000/api/status/uuid

# Batch
curl -X POST http://localhost:8000/api/batch \
  -H "Content-Type: application/json" \
  -d '{"urls": ["https://youtu.be/...", "https://www.tiktok.com/..."], "quality": "720p"}'
```

Interactive OpenAPI docs are available at `http://localhost:8000/docs`.

---

## Task Queue

- Default: **in-memory thread queue** (works with zero infrastructure).
- With Redis: RQ workers process jobs from the `downloads` queue
  (`docker compose` starts API + worker + Redis automatically).
- Set `UVD_TASK_MODE=auto|thread|redis` to control behaviour.

---

## Configuration

All settings live in [`config.yaml`](config.yaml); every value can be
overridden with a `UVD_*` environment variable.

```yaml
output_dir: ./downloads
max_concurrent_downloads: 3
timeout: 300
max_retries: 3
rate_limit: 10
allowed_qualities: [best, 1080p, 720p, 480p, audio]
cookies_path: ./cookies
log_level: INFO
max_file_size: 1073741824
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
| `UVD_API_PORT` | API port |

---

## Output Layout

```
downloads/
├── Youtube/
│   └── 2024-05-20/
│       ├── Rick Astley - Never Gonna Give You Up_1080p.mp4
│       └── Rick Astley - Never Gonna Give You Up_1080p.json   # sidecar
├── Tiktok/
│   └── 2024-05-20/
│       ├── funny_cat_video_best.mp4
│       └── funny_cat_video_best.json
└── ...
```

Each `.json` sidecar contains the full `VideoMetadata` plus task details
(quality, format, file size, download time).

---

## Platform Notes

- **RedNote**: no stable public API. Uses the mobile share-page parser.
  Set `platforms.rednote.proxy` in `config.yaml` if you need a proxy.
- **Facebook**: strongly recommended to pass `--cookies cookies.txt`
  (export via a browser extension in Netscape format).
- **Snapchat**: public Spotlight content only. Requires `selenium` +
  `webdriver-manager` + Google Chrome. Private stories cannot be accessed.
- **Instagram stories**: require a login session. Export your Instagram
  session with `instaloader` and place it in `./cookies`.

---

## Tests

```bash
pip install -r requirements.txt
pytest tests/ -v
```

---

## Project Layout

```
redbook/
├── downloader.py              # CLI entry point
├── config.yaml                # Configuration
├── requirements.txt
├── Dockerfile                 # Multi-stage build
├── docker-compose.yml         # API + worker + Redis
├── .env.example
├── README.md
├── src/
│   ├── models.py              # VideoMetadata, DownloadResult
│   ├── exceptions.py          # Error hierarchy
│   ├── config.py              # Config loading & validation
│   ├── router.py              # URLRouter (platform detection)
│   ├── base.py                # BaseDownloader + YtDlpDownloader
│   ├── manager.py             # DownloadManager (concurrency/retries)
│   ├── utils.py               # Filename sanitise, sidecars, rate limiter
│   ├── platforms/             # yt-dlp/custom downloaders per platform
│   │   ├── youtube.py
│   │   ├── tiktok.py
│   │   ├── instagram.py
│   │   ├── rednote.py
│   │   ├── facebook.py
│   │   └── snapchat.py
│   └── api/                   # FastAPI + task queue
│       ├── server.py
│       └── tasks.py
├── tests/
│   └── test_router.py
└── examples/
    └── urls.txt
```

---

## Disclaimer

This tool is for **personal, lawful use only**. Respect each platform's
Terms of Service, copyright, and content ownership. Do not download or
redistribute content you do not have the right to use.

