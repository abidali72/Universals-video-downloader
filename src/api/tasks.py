"""
Background task queue for the REST API.

Uses RQ (Redis) when available; falls back to an in-process thread pool
queue so the API works without infrastructure. ``TASK_MODE`` env var can
force ``"redis"`` or ``"thread"``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Optional

from ..config import get_settings
from ..manager import DownloadManager, DownloadRequest
from ..models import CollectionResult, DownloadResult

logger = logging.getLogger("uvd")

TASK_MODE = os.getenv("UVD_TASK_MODE", "auto").lower()

# ----------------------------------------------------------------------
# In-memory task store
# ----------------------------------------------------------------------
class _MemoryStore:
    """Thread-safe in-memory task storage used when Redis is unavailable."""

    def __init__(self) -> None:
        self._tasks: dict[str, dict] = {}
        self._lock = threading.Lock()

    def set(self, task_id: str, data: dict) -> None:
        with self._lock:
            self._tasks[task_id] = data

    def get(self, task_id: str) -> Optional[dict]:
        with self._lock:
            data = self._tasks.get(task_id)
            return dict(data) if data else None

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._tasks)


_store = _MemoryStore()


def _serialize_result(result: DownloadResult | CollectionResult) -> dict:
    return result.to_dict()


# ----------------------------------------------------------------------
# Task worker (shared by thread mode; RQ uses its own worker)
# ----------------------------------------------------------------------
def _run_download_task(request: DownloadRequest) -> dict:
    """Execute a download and produce the task payload dict."""
    start = time.monotonic()
    manager = DownloadManager(get_settings())
    if request.content_type in ("playlist", "channel"):
        result = manager.download_collection(request)
        payload = {
            "status": "completed" if result.success else "failed",
            "kind": "collection",
            "result": _serialize_result(result),
            "elapsed_seconds": round(time.monotonic() - start, 2),
            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        return payload
    result = manager.download_single(request)
    elapsed = round(time.monotonic() - start, 2)
    payload = {
        "status": "completed" if result.success else "failed",
        "kind": "single",
        "result": _serialize_result(result),
        "elapsed_seconds": elapsed,
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return payload


# ----------------------------------------------------------------------
# RQ integration
# ----------------------------------------------------------------------
def _redis_available() -> bool:
    if TASK_MODE == "thread":
        return False
    if TASK_MODE == "redis":
        return True
    try:
        import redis

        settings = get_settings()
        client = redis.Redis.from_url(settings.redis_url, socket_timeout=2)
        client.ping()
        return True
    except Exception:  # noqa: BLE001
        return False


#: Keys that are internal bookkeeping and must never be returned to clients.
_INTERNAL_KEYS = frozenset({"_future", "future", "job"})


def _public_payload(task_id: str, data: dict) -> dict:
    """Build a JSON-serializable status payload for ``task_id``.

    Internal bookkeeping (thread ``Future`` objects, RQ job ids, …) is
    stripped so the returned dict can be safely serialized by FastAPI.
    """
    payload: dict[str, Any] = {"task_id": task_id, "id": task_id}
    status = data.get("status")
    if status is not None:
        payload["status"] = status
    for key, value in data.items():
        if key in _INTERNAL_KEYS:
            continue
        if key in ("task_id", "id", "status"):
            continue
        payload[key] = value
    return payload


def enqueue_download(request: DownloadRequest) -> str:
    """
    Queue a download task and return its ``task_id``.

    Works with RQ (Redis) or the in-memory fallback transparently.
    """
    task_id = str(uuid.uuid4())
    # Public metadata available immediately while the task is queued.
    public_fields = {
        "url": request.url,
        "platform": request.platform,
        "quality": request.quality,
        "audio_quality": request.audio_quality,
        "download_thumbnail": request.download_thumbnail,
        "content_type": request.content_type,
        "kind": "collection" if request.content_type in ("playlist", "channel") else "single",
    }
    if _redis_available():
        from rq import Queue

        import redis

        settings = get_settings()
        conn = redis.Redis.from_url(settings.redis_url)
        queue = Queue("downloads", connection=conn)
        job = queue.enqueue(_run_download_task, request, job_id=task_id)
        _store.set(
            task_id,
            {"id": job.id, "status": "queued", "job": job.id, **public_fields},
        )
        return task_id

    # In-memory thread mode. The ``Future`` is stored under an internal
    # key (``_future``) so it can drive the done-callback without ever
    # leaking into the JSON-serializable payload returned to clients.
    if not hasattr(_store, "_executor") or _store._executor is None:  # noqa: SLF001
        _store._executor = ThreadPoolExecutor(max_workers=3)  # noqa: SLF001
    future = _store._executor.submit(_run_download_task, request)  # noqa: SLF001
    _store.set(
        task_id,
        {"id": task_id, "status": "queued", "_future": future, **public_fields},
    )

    def _on_done(fut: Future) -> None:
        try:
            payload = fut.result()
        except Exception as exc:  # noqa: BLE001
            logger.exception("Background download task failed")
            payload = {
                "status": "failed",
                "result": {
                    "success": False,
                    "error_message": f"Background task crashed: {exc}",
                },
            }
        existing = _store.get(task_id) or {}
        merged = dict(existing)
        merged.update(payload)
        _store.set(task_id, merged)

    future.add_done_callback(_on_done)
    return task_id


def get_task(task_id: str) -> Optional[dict]:
    """Return the current status payload for ``task_id`` (or None)."""
    data = _store.get(task_id)
    if data is None:
        return None
    # RQ mode: poll the job if we have a job id.
    job_id = data.get("job")
    if job_id and _redis_available():
        try:
            from rq.job import Job

            import redis

            settings = get_settings()
            conn = redis.Redis.from_url(settings.redis_url)
            job = Job.fetch(job_id, connection=conn)
            status = job.get_status()
            data["status"] = status
            if job.is_finished and job.result:
                data.update(job.result)
            elif job.is_failed:
                data["status"] = "failed"
        except Exception:  # noqa: BLE001
            pass
    return _public_payload(task_id, data)


def list_platforms() -> list[str]:
    """List registered platform names."""
    from ..platforms import available_platforms

    return available_platforms()


#: Exposed for RQ worker entrypoint (`rq worker downloads`).
WORKER_FUNCS = [_run_download_task]

