# Universal Video Downloader - Implementation Checklist

- [x] Create project TODO
- [x] Core package: `src/__init__.py`, `exceptions.py`, `models.py`
- [x] Configuration: `config.py`, `config.yaml`
- [x] Utilities: `utils.py`
- [x] Base downloader: `base.py`
- [x] URL router: `router.py`
- [x] Download manager: `manager.py`
- [x] Platform: YouTube (`platforms/youtube.py`)
- [x] Platform: TikTok (`platforms/tiktok.py`)
- [x] Platform: Instagram (`platforms/instagram.py`)
- [x] Platform: RedNote (`platforms/rednote.py`)
- [x] Platform: Facebook (`platforms/facebook.py`)
- [x] Platform: Snapchat (`platforms/snapchat.py`)
- [x] Platform registry: `platforms/__init__.py`
- [x] API: `api/tasks.py`, `api/server.py`
- [x] CLI entry point: `downloader.py`
- [x] Dependencies: `requirements.txt`, `.env.example`
- [x] Docker: `Dockerfile`, `docker-compose.yml`
- [x] Tests: `tests/test_router.py`
- [x] Docs & examples: `README.md`, `examples/urls.txt`
- [x] Verify: install deps, run tests, smoke-test CLI/API

## Dashboard theme + preview feature

- [x] Backend: add `/api/preview/{task_id}` streaming endpoint (`src/api/server.py`)
- [x] Frontend: refactor CSS into `[data-theme="dark"]` / `[data-theme="light"]` themes (`src/api/static/index.html`)
- [x] Frontend: add sun/moon theme-toggle button + localStorage persistence
- [x] Frontend: add Preview button + video/audio modal for completed downloads
- [x] Verify: compile server + route check + run tests (33 passed)

## Bugfix: API status endpoint returns HTTP 500 (web UI shows no result)

- [x] Diagnose: `Future` object stored in task dict is not JSON-serializable
- [x] Fix `src/api/tasks.py`: separate internal `Future` bookkeeping from public JSON payload
- [x] Ensure `get_task()` returns only JSON-safe fields (status, result, elapsed_seconds, completed_at)
- [x] Add regression test: status response is JSON-serializable (no 500) — 34 passed
- [x] Clean up temporary `debug_api.py`
- [x] Restart API + verify web UI shows completed downloads
  - Verified: `GET /api/status/{task_id}` now returns HTTP 200 with JSON (was 500)
  - Verified: status transitions `queued` → `completed` with file path
  - Verified: `GET /api/preview/{task_id}` streams `video/mp4` (HTTP 200)

