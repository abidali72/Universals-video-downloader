"""
FastAPI application exposing the downloader as a REST service.

Endpoints
---------
GET  /health                       - health check (includes Redis status)
POST /api/download                 - queue a single download
GET  /api/status/{task_id}         - download status / result
GET  /api/preview/{task_id}        - stream the downloaded media (Range-aware)
POST /api/batch                    - queue a batch of downloads
GET  /api/supported-platforms      - list supported platforms
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..config import get_settings
from ..manager import DownloadManager, DownloadRequest
from .tasks import enqueue_download, get_task, list_platforms

#: MIME types used by the preview endpoint to serve downloaded media.
_MEDIA_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}

logger = logging.getLogger("uvd")

app = FastAPI(
    title="Universal Video Downloader",
    description=(
        "Multi-platform video downloader API supporting YouTube, TikTok, "
        "Instagram, RedNote, Facebook and Snapchat."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------------------------------------------------------------
# Web dashboard (static frontend)
# ----------------------------------------------------------------------
_STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    """Serve the video downloader dashboard UI."""
    return FileResponse(str(_STATIC_DIR / "index.html"))


# ----------------------------------------------------------------------
# Request / response models
# ----------------------------------------------------------------------
class DownloadRequestIn(BaseModel):
    url: str
    quality: Optional[str] = Field(default=None)  # None -> platform default
    audio_only: bool = False
    audio_quality: Optional[str] = Field(
        default=None, description="MP3 bitrate in kbps (64-320) for audio-only downloads"
    )
    download_thumbnail: bool = Field(
        default=False, description="Also save the video thumbnail image (.jpg)"
    )
    subtitles: bool = False
    cookies: Optional[str] = None
    platform: Optional[str] = None
    #: ``video`` (default), ``playlist`` or ``channel``.
    content_type: str = "video"


class BatchRequestIn(BaseModel):
    urls: list[str]
    quality: Optional[str] = None
    audio_only: bool = False
    audio_quality: Optional[str] = None
    download_thumbnail: bool = False
    subtitles: bool = False
    platform: Optional[str] = None
    content_type: str = "video"


def _validate_content_type(value: str) -> str:
    value = (value or "video").strip().lower()
    if value not in ("video", "playlist", "channel"):
        raise HTTPException(
            status_code=400,
            detail=f"content_type must be one of: video, playlist, channel (got {value!r})",
        )
    return value


# ----------------------------------------------------------------------
# Endpoints
# ----------------------------------------------------------------------
@app.get("/health")
def health() -> dict:
    settings = get_settings()
    redis_status = "unknown"
    try:
        import redis

        client = redis.Redis.from_url(settings.redis_url, socket_timeout=2)
        client.ping()
        redis_status = "ok"
    except Exception:  # noqa: BLE001
        redis_status = "unavailable (falling back to in-memory queue)"
    return {
        "status": "ok",
        "service": "universal-video-downloader",
        "version": app.version,
        "redis": redis_status,
        "time": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
    }


@app.post("/api/download")
def api_download(req: DownloadRequestIn) -> dict:
    if not req.url or not req.url.strip():
        raise HTTPException(status_code=400, detail="url is required")
    content_type = _validate_content_type(req.content_type)
    request = DownloadRequest(
        url=req.url.strip(),
        quality=req.quality,
        audio_only=req.audio_only,
        audio_quality=req.audio_quality,
        download_thumbnail=req.download_thumbnail,
        subtitles=req.subtitles,
        platform=req.platform,
        cookies=req.cookies,
        content_type=content_type,
    )
    task_id = enqueue_download(request)
    return {"task_id": task_id, "status": "processing", "content_type": content_type}


@app.get("/api/status/{task_id}")
def api_status(task_id: str) -> dict:
    data = get_task(task_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
    return {"task_id": task_id, **data}


@app.get("/api/preview/{task_id}")
def api_preview(task_id: str) -> FileResponse:
    """
    Stream the downloaded media for a completed task.

    Supports HTTP Range requests (seeking) via Starlette's FileResponse.
    """
    data = get_task(task_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")

    result = data.get("result") or {}
    status = data.get("status") or ""
    if status not in ("completed", "finished") or not result.get("file_path"):
        raise HTTPException(
            status_code=400,
            detail="No completed file available for this task yet.",
        )

    file_path = Path(str(result["file_path"]))
    if not file_path.is_absolute():
        file_path = Path(os.getcwd()) / file_path

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Media file not found on disk: {file_path}",
        )

    media_type = _MEDIA_TYPES.get(file_path.suffix.lower())
    return FileResponse(
        str(file_path),
        media_type=media_type,
        filename=file_path.name,
    )


@app.get("/api/download/{task_id}")
def api_download_file(task_id: str) -> FileResponse:
    """
    Download the finished artifact as an attachment.

    Single videos stream the media file; playlist/channel tasks stream the
    generated ZIP archive.
    """
    data = get_task(task_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")

    result = data.get("result") or {}
    status = data.get("status") or ""
    if status not in ("completed", "finished"):
        raise HTTPException(
            status_code=400,
            detail="Task is not finished yet; no file available.",
        )

    if data.get("kind") == "collection":
        file_path = result.get("archive_path")
        if not file_path:
            raise HTTPException(
                status_code=400,
                detail="Collection completed without an archive.",
            )
    else:
        file_path = result.get("file_path")
        if not file_path:
            raise HTTPException(
                status_code=400,
                detail="No completed file available for this task yet.",
            )

    path = Path(str(file_path))
    if not path.is_absolute():
        path = Path(os.getcwd()) / path
    if not path.exists() or not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"File not found on disk: {path}",
        )

    filename = result.get("filename") or path.name
    media_type = _MEDIA_TYPES.get(path.suffix.lower())
    return FileResponse(
        str(path),
        media_type=media_type or "application/octet-stream",
        filename=filename,
        content_disposition_type="attachment",
    )


@app.post("/api/batch")
def api_batch(req: BatchRequestIn) -> dict:
    if not req.urls:
        raise HTTPException(status_code=400, detail="urls list is empty")
    content_type = _validate_content_type(req.content_type)
    requests = [
        DownloadRequest(
            url=u.strip(),
            quality=req.quality,
            audio_only=req.audio_only,
            audio_quality=req.audio_quality,
            download_thumbnail=req.download_thumbnail,
            subtitles=req.subtitles,
            platform=req.platform,
            content_type=content_type,
        )
        for u in req.urls
        if u and u.strip()
    ]
    if not requests:
        raise HTTPException(status_code=400, detail="urls list is empty after filtering")
    task_ids = [enqueue_download(r) for r in requests]
    return {
        "batch_id": task_ids[0][:8] + "...",
        "task_ids": task_ids,
        "count": len(task_ids),
        "status": "processing",
    }


@app.get("/api/supported-platforms")
def api_supported_platforms() -> dict:
    platforms = list_platforms()
    settings = get_settings()
    detail = {}
    for name in platforms:
        pconf = settings.platforms.get(name)
        detail[name] = {
            "enabled": pconf.enabled if pconf else True,
            "default_quality": pconf.default_quality if pconf else "best",
        }
    return {"platforms": platforms, "details": detail}


# ----------------------------------------------------------------------
# Convenience launcher
# ----------------------------------------------------------------------
def main() -> None:
    """Run the API server (uvicorn) — used by the Docker entrypoint."""
    import uvicorn

    settings = get_settings()
    host = "0.0.0.0"
    port = int(__import__("os").getenv("UVD_API_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

