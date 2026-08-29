"""
Download manager.

Coordinates downloads: URL routing, concurrency (thread pool), retries
with exponential backoff, global rate limiting and file-size guards.
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from .base import BaseDownloader, ProgressCallback
from .config import Settings
from .exceptions import (
    DownloaderError,
    StorageError,
    UnsupportedPlatformError,
)
from .models import CollectionResult, DownloadResult, VideoMetadata
from .router import URLRouter
from .utils import TokenBucket

logger = logging.getLogger("uvd")


@dataclass
class DownloadRequest:
    """A single download unit."""

    url: str
    quality: Optional[str] = None  # None -> platform default_quality
    audio_only: bool = False
    audio_quality: Optional[str] = None  # MP3 bitrate (kbps), e.g. "128"/"320"
    download_thumbnail: bool = False  # also save the video thumbnail image
    subtitles: bool = False
    platform: Optional[str] = None  # manual override
    cookies: Optional[str] = None
    metadata_only: bool = False
    #: ``"video"`` (default), ``"playlist"`` or ``"channel"``.
    content_type: str = "video"


class DownloadManager:
    """High-level orchestrator for single and batch downloads."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        downloader_factory: Callable[[str, dict[str, Any]], BaseDownloader] | None = None,
        router: URLRouter | None = None,
    ) -> None:
        from .platforms import get_downloader  # local import avoids circulars

        self.settings = settings
        self.router = router or URLRouter()
        self._factory = downloader_factory or get_downloader
        self._bucket = TokenBucket(rate_per_second=0.0)
        self._configure_rate_limit()

    def _configure_rate_limit(self) -> None:
        rate = self.settings.rate_limit if self.settings else 10
        try:
            self._bucket = TokenBucket(rate_per_second=float(rate))
        except Exception:  # noqa: BLE001
            self._bucket = TokenBucket(0.0)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get_downloader(self, platform: str, **kwargs: Any) -> BaseDownloader:
        """Build a downloader instance for ``platform``."""
        base = self._factory(platform)
        defaults = self._downloader_defaults()
        defaults.update(kwargs)
        # Filter out kwargs the concrete class does not accept.
        import inspect

        sig = inspect.signature(base.__init__)
        accepted = set(sig.parameters)
        filtered = {k: v for k, v in defaults.items() if k in accepted}
        return self._factory(platform, **filtered)

    def _downloader_defaults(self) -> dict[str, Any]:
        if self.settings is None:
            return {
                "output_dir": "./downloads",
                "timeout": 300,
                "max_file_size": None,
                "config": {},
            }
        return {
            "output_dir": self.settings.output_dir,
            "timeout": self.settings.timeout,
            "max_file_size": self.settings.max_file_size,
            "config": {
                "allowed_qualities": self.settings.allowed_qualities,
                "max_retries": self.settings.max_retries,
                "concurrent_fragment_downloads": (
                    self.settings.concurrent_fragment_downloads
                ),
                "proxy": (
                    self.settings.platforms.get("rednote").proxy
                    if self.settings.platforms.get("rednote")
                    else None
                ),
            },
        }

    def _platform_default_quality(self, platform: str) -> str:
        if self.settings:
            pconf = self.settings.platforms.get(platform)
            if pconf and pconf.default_quality:
                return pconf.default_quality
        return "best"

    def _resolve_platform(self, req: DownloadRequest) -> str:
        if req.platform:
            route = self.router.route(req.url, platform_override=req.platform)
            return route.platform
        route = self.router.route(req.url)
        return route.platform

    def _check_enabled(self, platform: str) -> None:
        if self.settings is None:
            return
        pconf = self.settings.platforms.get(platform)
        if pconf is not None and not pconf.enabled:
            raise UnsupportedPlatformError(
                f"Platform '{platform}' is disabled in configuration.",
                platform=platform,
            )

    def download_single(
        self,
        request: DownloadRequest,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> DownloadResult:
        """Download one URL (with retries & rate limiting)."""
        platform = self._resolve_platform(request)
        self._check_enabled(platform)
        downloader = self.get_downloader(
            platform,
            cookies=request.cookies,
        )
        if request.metadata_only:
            return self._metadata_only(downloader, request.url)

        max_retries = self.settings.max_retries if self.settings else 3
        quality = request.quality or self._platform_default_quality(platform)
        attempt = 0
        while True:
            attempt += 1
            self._bucket.acquire()
            try:
                result = downloader.download(
                    request.url,
                    quality=quality,
                    audio_only=request.audio_only,
                    download_thumbnail=request.download_thumbnail,
                    subtitles=request.subtitles,
                    progress_callback=progress_callback,
                    **({"audio_quality": request.audio_quality}
                       if request.audio_quality else {}),
                )
                return result
            except DownloaderError as exc:
                if attempt <= max_retries and _is_retryable(exc):
                    wait = _backoff(attempt)
                    logger.warning(
                        "Retryable error for %s (attempt %d/%d), retrying in %.1fs: %s",
                        request.url, attempt, max_retries, wait, exc,
                    )
                    time.sleep(wait)
                    continue
                return DownloadResult(
                    success=False,
                    error_message=str(exc),
                    metadata=None,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected error downloading %s", request.url)
                return DownloadResult(success=False, error_message=str(exc))

    def _metadata_only(self, downloader: BaseDownloader, url: str) -> DownloadResult:
        try:
            meta = downloader.extract_metadata(url)
            return DownloadResult(
                success=True,
                metadata=meta,
                quality="best",
                format="json",
            )
        except DownloaderError as exc:
            return DownloadResult(success=False, error_message=str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Metadata extraction failed for %s", url)
            return DownloadResult(success=False, error_message=str(exc))

    def download_collection(
        self,
        request: DownloadRequest,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> CollectionResult:
        """
        Download a playlist / channel as a ZIP archive.

        Only YouTube supports collection downloads today; other platforms
        return a failed result explaining why.
        """
        if request.content_type not in ("playlist", "channel"):
            return CollectionResult(
                success=False,
                error_message=(
                    f"Unknown content type: {request.content_type!r} "
                    "(expected 'playlist' or 'channel')."
                ),
            )
        platform = self._resolve_platform(request)
        if platform != "youtube":
            return CollectionResult(
                success=False,
                error_message=(
                    f"Collection downloads are only supported for YouTube, "
                    f"got platform {platform!r}."
                ),
            )
        self._check_enabled(platform)
        downloader = self.get_downloader(platform, cookies=request.cookies)
        if not hasattr(downloader, "download_playlist"):
            return CollectionResult(
                success=False,
                error_message=f"Platform {platform!r} does not support playlist downloads.",
            )

        max_retries = self.settings.max_retries if self.settings else 3
        quality = request.quality or self._platform_default_quality(platform)
        attempt = 0
        while True:
            attempt += 1
            self._bucket.acquire()
            try:
                return downloader.download_playlist(  # type: ignore[attr-defined]
                    request.url,
                    quality=quality,
                    audio_only=request.audio_only,
                    download_thumbnail=request.download_thumbnail,
                    subtitles=request.subtitles,
                    progress_callback=progress_callback,
                    **({"audio_quality": request.audio_quality}
                       if request.audio_quality else {}),
                )
            except DownloaderError as exc:
                if attempt <= max_retries and _is_retryable(exc):
                    wait = _backoff(attempt)
                    logger.warning(
                        "Retryable error for %s (attempt %d/%d), retrying in %.1fs: %s",
                        request.url, attempt, max_retries, wait, exc,
                    )
                    time.sleep(wait)
                    continue
                return CollectionResult(success=False, error_message=str(exc))
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected error downloading %s", request.url)
                return CollectionResult(success=False, error_message=str(exc))

    def download_batch(
        self,
        requests: Iterable[DownloadRequest],
        *,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> list[DownloadResult]:
        """Download many URLs, respecting max_concurrent_downloads."""
        reqs = list(requests)
        results: list[DownloadResult] = []
        max_workers = (
            self.settings.max_concurrent_downloads if self.settings else 3
        )
        if max_workers <= 1 or len(reqs) == 1:
            for req in reqs:
                results.append(self.download_single(req, progress_callback))
            return results
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(self.download_single, req, progress_callback): req
                for req in reqs
            }
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Batch task failed")
                    results.append(
                        DownloadResult(
                            success=False,
                            error_message=str(exc),
                            metadata=None,
                        )
                    )
        # Preserve input order.
        order = {id(req): i for i, req in enumerate(reqs)}
        results.sort(key=lambda r: order.get(id(r), 0))
        return results


# ----------------------------------------------------------------------
# Retry helpers
# ----------------------------------------------------------------------
def _is_retryable(exc: DownloaderError) -> bool:
    from .exceptions import (
        NetworkTimeoutError,
        RateLimitError,
        StorageError,
    )

    return isinstance(exc, (NetworkTimeoutError, RateLimitError, StorageError))


def _backoff(attempt: int, base: float = 1.0, cap: float = 10.0) -> float:
    """Exponential backoff with jitter: base * 2^(attempt-1), capped."""
    import random

    delay = min(cap, base * (2 ** (attempt - 1)))
    return delay * (0.5 + random.random() * 0.5)

