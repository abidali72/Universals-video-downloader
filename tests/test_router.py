"""
Tests for URL routing, config loading, filename sanitisation and the
REST API health/supported-platforms endpoints.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_settings  # noqa: E402
from src.exceptions import InvalidURLError, UnsupportedPlatformError  # noqa: E402
from src.router import URLRouter  # noqa: E402
from src.utils import sanitize_filename  # noqa: E402


@pytest.fixture()
def router() -> URLRouter:
    return URLRouter()


# ----------------------------------------------------------------------
# URL routing
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
        ("https://www.youtube.com/shorts/abc123", "youtube"),
        ("https://m.youtube.com/watch?v=abc", "youtube"),
        ("https://www.tiktok.com/@user/video/123", "tiktok"),
        ("https://vm.tiktok.com/abc123", "tiktok"),
        ("https://www.instagram.com/reel/ABC123/", "instagram"),
        ("https://www.instagram.com/p/ABC123/", "instagram"),
        ("https://www.instagram.com/tv/ABC123/", "instagram"),
        ("https://www.instagram.com/stories/user/123/", "instagram"),
        ("https://www.xiaohongshu.com/explore/1234567890", "rednote"),
        ("https://xhslink.com/a/abc", "rednote"),
        ("https://www.facebook.com/watch?v=123", "facebook"),
        ("https://fb.watch/abc123/", "facebook"),
        ("https://www.facebook.com/reel/123", "facebook"),
        ("https://www.snapchat.com/spotlight/abc", "snapchat"),
    ],
)
def test_detect(router: URLRouter, url: str, expected: str) -> None:
    assert router.detect(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PLABCDEF123",
        "https://m.youtube.com/playlist?list=PLABCDEF123",
        "https://www.youtube.com/@SomeChannel",
        "https://www.youtube.com/@SomeChannel/videos",
        "https://www.youtube.com/@SomeChannel/shorts",
        "https://www.youtube.com/channel/UCabc123",
        "https://www.youtube.com/user/SomeUser/videos",
        "https://www.youtube.com/c/SomeName",
    ],
)
def test_detect_youtube_collection_urls(router: URLRouter, url: str) -> None:
    assert router.detect(url) == "youtube"


def test_detect_unsupported(router: URLRouter) -> None:
    with pytest.raises(UnsupportedPlatformError):
        router.detect("https://example.com/video/123")


def test_invalid_url(router: URLRouter) -> None:
    with pytest.raises(InvalidURLError):
        router.detect("")
    with pytest.raises(InvalidURLError):
        router.detect("   ")
    with pytest.raises(InvalidURLError):
        router.detect("not a url at all")


def test_platform_override(router: URLRouter) -> None:
    route = router.route(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ", platform_override="yt"
    )
    assert route.platform == "youtube"
    assert route.manual is True

    route = router.route(
        "https://www.tiktok.com/@user/video/123", platform_override="instagram"
    )
    assert route.platform == "instagram"


def test_unsupported_platform_override(router: URLRouter) -> None:
    with pytest.raises(UnsupportedPlatformError):
        router.route("https://x.com/v/1", platform_override="twitter")


def test_supported_platforms(router: URLRouter) -> None:
    platforms = router.supported_platforms()
    assert "youtube" in platforms
    assert "tiktok" in platforms
    assert "instagram" in platforms
    assert "rednote" in platforms
    assert "facebook" in platforms
    assert "snapchat" in platforms


# ----------------------------------------------------------------------
# Filename sanitisation
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("My Awesome Video", "My Awesome Video"),
        ('a<b>c:d/e\\f|g?h*i"j', "a_b_c_d_e_f_g_h_i_j"),
        ("CON", "_CON"),
        ("trailing dots...", "trailing dots"),
        ("  spaced  out  ", "spaced out"),
        ("", "untitled"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_max_length() -> None:
    long = "x" * 500
    result = sanitize_filename(long, max_length=50)
    assert len(result) <= 50


# ----------------------------------------------------------------------
# Quality selection (aliases used by the web UI)
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("mp3", "audio"),
        ("144", "144p"),
        ("360", "360p"),
        ("720", "720p"),
        ("1080", "1080p"),
        ("2160", "2160p"),
        ("144p", "144p"),
        ("2160p", "2160p"),
        ("audio", "audio"),
        ("audio-only", "audio"),
        ("best", "best"),
        ("", "best"),
    ],
)
def test_quality_normalisation(raw: str, expected: str) -> None:
    from src.base import _normalise_quality

    assert _normalise_quality(raw) == expected


# ----------------------------------------------------------------------
# Config loading
# ----------------------------------------------------------------------
def test_config_loads() -> None:
    settings = load_settings()
    assert settings.max_concurrent_downloads >= 1
    assert "best" in settings.allowed_qualities
    assert "youtube" in settings.platforms
    assert "snapchat" in settings.platforms
    assert settings.platforms["youtube"].default_quality == "1080p"


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UVD_MAX_CONCURRENT_DOWNLOADS", "7")
    monkeypatch.setenv("UVD_LOG_LEVEL", "DEBUG")
    settings = load_settings()
    assert settings.max_concurrent_downloads == 7
    assert settings.log_level == "DEBUG"


# ----------------------------------------------------------------------
# API sanity (in-memory task mode)
# ----------------------------------------------------------------------
def test_api_health_and_platforms() -> None:
    from fastapi.testclient import TestClient

    from src.api.server import app

    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        resp = client.get("/api/supported-platforms")
        assert resp.status_code == 200
        platforms = resp.json()["platforms"]
        assert "youtube" in platforms
        assert "tiktok" in platforms
        assert "instagram" in platforms
        assert "rednote" in platforms
        assert "facebook" in platforms
        assert "snapchat" in platforms


def test_api_download_bad_url() -> None:
    from fastapi.testclient import TestClient

    from src.api.server import app

    with TestClient(app) as client:
        resp = client.post("/api/download", json={"url": ""})
        assert resp.status_code == 400


def test_api_batch_empty() -> None:
    from fastapi.testclient import TestClient

    from src.api.server import app

    with TestClient(app) as client:
        resp = client.post("/api/batch", json={"urls": []})
        assert resp.status_code == 400


def test_api_content_type_invalid() -> None:
    from fastapi.testclient import TestClient

    from src.api.server import app

    with TestClient(app) as client:
        resp = client.post(
            "/api/download",
            json={"url": "https://youtu.be/abc", "content_type": "series"},
        )
        assert resp.status_code == 400


def test_api_download_file_unknown_task() -> None:
    from fastapi.testclient import TestClient

    from src.api.server import app

    with TestClient(app) as client:
        resp = client.get("/api/download/does-not-exist")
        assert resp.status_code == 404


# ----------------------------------------------------------------------
# Playlist / channel (collection) downloads
# ----------------------------------------------------------------------
def test_download_collection_rejects_non_youtube() -> None:
    from src.manager import DownloadManager, DownloadRequest

    manager = DownloadManager(settings=None)
    result = manager.download_collection(
        DownloadRequest(url="https://www.tiktok.com/@u/video/1", content_type="playlist")
    )
    assert result.success is False
    assert "only supported for YouTube" in result.error_message


def test_download_collection_rejects_unknown_type() -> None:
    from src.manager import DownloadManager, DownloadRequest

    manager = DownloadManager(settings=None)
    result = manager.download_collection(
        DownloadRequest(url="https://youtu.be/abc", content_type="series")
    )
    assert result.success is False
    assert "Unknown content type" in result.error_message


def test_collection_result_json_roundtrip() -> None:
    from src.models import CollectionResult, DownloadResult, VideoMetadata

    original = CollectionResult(
        success=True,
        archive_path="C:/tmp/MyPlaylist_720p.zip",
        filename="MyPlaylist_720p.zip",
        file_count=2,
        results=[
            DownloadResult(
                success=True,
                file_path="01 - A.mp4",
                filename="01 - A.mp4",
                metadata=VideoMetadata(platform="youtube", title="A"),
                quality="720p",
                format="mp4",
                file_size=100,
            ),
            DownloadResult(
                success=False,
                error_message="Entry did not produce an output file.",
            ),
        ],
        download_time=12.5,
        file_size=1000,
    )
    data = original.to_dict()
    json.dumps(data)  # must be JSON-serializable
    restored = CollectionResult.from_dict(data)
    assert restored.success is True
    assert restored.file_count == 2
    assert restored.filename == "MyPlaylist_720p.zip"
    assert restored.results[0].metadata.title == "A"
    assert restored.results[1].success is False


def test_collection_task_payload_is_json_serializable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A playlist task's final payload (nested DownloadResults) must serialize."""
    import json
    import time

    from src.api import tasks
    from src.api.tasks import _store
    from src.manager import DownloadRequest
    from src.models import CollectionResult, DownloadResult, VideoMetadata

    tasks.TASK_MODE = "thread"

    def _fake_run(request: DownloadRequest) -> dict:
        time.sleep(0.2)
        assert request.content_type == "playlist"
        result = CollectionResult(
            success=True,
            archive_path="C:/tmp/pl.zip",
            filename="pl.zip",
            file_count=1,
            results=[
                DownloadResult(
                    success=True,
                    file_path="01 - A.mp4",
                    filename="01 - A.mp4",
                    metadata=VideoMetadata(platform="youtube", title="A"),
                    quality="720p",
                    format="mp4",
                )
            ],
            download_time=1.0,
            file_size=1000,
        )
        return {
            "status": "completed",
            "kind": "collection",
            "result": result.to_dict(),
            "elapsed_seconds": 1.0,
            "completed_at": "2026-08-01T00:00:00Z",
        }

    original_run = tasks._run_download_task
    tasks._run_download_task = _fake_run
    try:
        req = DownloadRequest(
            url="https://www.youtube.com/playlist?list=PLABC123",
            quality="720p",
            content_type="playlist",
        )
        task_id = tasks.enqueue_download(req)

        payload = tasks.get_task(task_id)
        assert payload is not None
        assert payload["status"] == "queued"
        assert payload["content_type"] == "playlist"
        assert payload["kind"] == "collection"
        json.dumps(payload)

        time.sleep(0.6)
        payload = tasks.get_task(task_id)
        assert payload["status"] == "completed"
        assert payload["kind"] == "collection"
        assert payload["result"]["file_count"] == 1
        assert payload["result"]["archive_path"] == "C:/tmp/pl.zip"
        json.dumps(payload)  # must not raise
    finally:
        tasks._run_download_task = original_run
        _store._executor.shutdown(wait=True)  # noqa: SLF001
        _store._executor = None  # noqa: SLF001


# ----------------------------------------------------------------------
# Regression: API status must be JSON-serializable (no 500 on poll)
# ----------------------------------------------------------------------def test_task_status_payload_is_json_serializable_while_queued() -> None:
    """A queued in-memory task must not leak the ``Future`` into the payload."""
    import json
    import time

    from src.api import tasks
    from src.api.tasks import _store
    from src.manager import DownloadRequest

    # Isolate: force thread mode and stub the worker so no network is used.
    tasks.TASK_MODE = "thread"

    def _fake_run(request: DownloadRequest) -> dict:
        time.sleep(0.2)
        return {
            "status": "completed",
            "result": {
                "success": True,
                "file_path": "C:/tmp/video.mp4",
                "metadata": {"platform": "youtube", "title": "Test"},
            },
            "elapsed_seconds": 0.2,
            "completed_at": "2026-08-01T00:00:00Z",
        }

    original_run = tasks._run_download_task
    tasks._run_download_task = _fake_run
    try:
        req = DownloadRequest(
            url="https://youtu.be/abc", quality="480p", platform=None
        )
        task_id = tasks.enqueue_download(req)

        # Immediately after enqueue: must serialize and not contain the future.
        payload = tasks.get_task(task_id)
        assert payload is not None
        assert payload["status"] == "queued"
        assert "_future" not in payload
        assert "future" not in payload
        json.dumps(payload)  # must not raise

        # After the worker completes: merged result must be present + serializable.
        time.sleep(0.6)
        payload = tasks.get_task(task_id)
        assert payload is not None
        assert payload["status"] == "completed"
        assert payload["result"]["success"] is True
        assert "_future" not in payload
        json.dumps(payload)  # must not raise
    finally:
        tasks._run_download_task = original_run
        _store._executor.shutdown(wait=True)  # noqa: SLF001
        _store._executor = None  # noqa: SLF001


# ----------------------------------------------------------------------
# Regression: transient YouTube 403 (throttling) must be retried
# ----------------------------------------------------------------------
def test_translate_ytdlp_error_403_throttle_is_rate_limit() -> None:
    """YouTube's intermittent 'unable to download video data: 403' must
    map to a retryable RateLimitError."""
    import yt_dlp

    from src.base import _translate_ytdlp_error
    from src.exceptions import RateLimitError

    exc = yt_dlp.utils.DownloadError(
        "ERROR: unable to download video data: HTTP Error 403: Forbidden"
    )
    err = _translate_ytdlp_error(exc, "https://youtu.be/abc")
    assert isinstance(err, RateLimitError)


def test_download_retries_on_transient_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """A downloader that fails once with a retryable error must be retried
    by DownloadManager and succeed on the next attempt."""
    from src.exceptions import RateLimitError
    from src.manager import DownloadManager, DownloadRequest
    from src.models import DownloadResult

    class _FlakyDownloader:
        platform = "youtube"
        attempts = 0

        def __init__(
            self,
            output_dir: str = "./downloads",
            cookies=None,
            timeout: int = 300,
            max_file_size=None,
            config=None,
        ) -> None:
            pass

        def extract_metadata(self, url: str):
            raise NotImplementedError

        def download(self, url, *, quality="best", audio_only=False,
                     download_thumbnail=False, subtitles=False,
                     progress_callback=None) -> DownloadResult:
            _FlakyDownloader.attempts += 1
            if _FlakyDownloader.attempts == 1:
                raise RateLimitError("unable to download video data: HTTP Error 403")
            return DownloadResult(success=True, file_path="C:/tmp/ok.mp4",
                                  quality="best", format="mp4")

    def _factory(platform: str, **kwargs):
        assert platform == "youtube"
        return _FlakyDownloader(**kwargs)

    monkeypatch.setattr("src.manager._backoff", lambda attempt: 0.0)

    manager = DownloadManager(settings=None, downloader_factory=_factory)
    result = manager.download_single(
        DownloadRequest(url="https://youtu.be/abc", quality="best")
    )
    assert result.success is True
    assert _FlakyDownloader.attempts == 2

