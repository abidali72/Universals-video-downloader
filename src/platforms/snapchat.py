"""
Snapchat downloader.

Snapchat has no public download API. This implementation uses a
Selenium-driven browser session to load public Spotlight / story pages and
intercept the media network responses. It only targets *public* content
(``public_only`` configuration, default true).

If Selenium / a browser driver is unavailable, an explicit, actionable
error is returned.
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Optional

from ..base import BaseDownloader, ProgressCallback
from ..exceptions import (
    AuthenticationError,
    DownloaderError,
    NoMediaFoundError,
    UnsupportedPlatformError,
)
from ..models import DownloadResult, VideoMetadata
from ..utils import ensure_dir, sanitize_filename, write_sidecar
from . import register

logger = logging.getLogger("uvd")

#: Media URL signatures that correspond to Snapchat CDN media.
_MEDIA_URL_RE = re.compile(
    r"https://[^\s\"'<>]+?\.(mp4|m3u8|m4v|jpg|jpeg|webp)(\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)

#: Lazily populated on first use — importing selenium eagerly would delay
#: API/CLI startup by ~0.5-1s even when Snapchat is never used.
_SELENIUM: Any | None = None


def _selenium_module():
    """Import selenium on first use; return ``False`` if unavailable.

    Returns a ``(webdriver, Options, By, WebDriverWait, EC)`` tuple.
    """
    global _SELENIUM
    if _SELENIUM is None:
        try:
            from selenium import webdriver  # noqa: F401
            from selenium.webdriver.chrome.options import Options  # noqa: F401
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            _SELENIUM = (webdriver, Options, By, WebDriverWait, EC)
        except Exception:  # noqa: BLE001  (selenium optional)
            _SELENIUM = False
    return _SELENIUM


@register
class SnapchatDownloader(BaseDownloader):
    """Selenium-based downloader for public Snapchat content."""

    platform = "snapchat"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.public_only = self.config.get("public_only", True)

    # -- driver management ------------------------------------------------
    def _wait_class(self):
        """Return the selenium ``WebDriverWait`` class (or raise)."""
        sel = _selenium_module()
        if not sel:
            raise DownloaderError(
                "Selenium is not installed. Install 'selenium' and "
                "'webdriver-manager' to use the Snapchat downloader."
            )
        return sel[3]

    def _driver(self):
        sel = _selenium_module()
        if not sel:
            raise DownloaderError(
                "Selenium is not installed. Install 'selenium' and "
                "'webdriver-manager' to use the Snapchat downloader."
            )
        webdriver, Options, By, WebDriverWait, EC = sel
        try:
            from selenium.webdriver.chrome.service import Service
            from webdriver_manager.chrome import ChromeDriverManager
        except Exception:  # noqa: BLE001
            raise DownloaderError(
                "webdriver-manager is not installed. Run: "
                "pip install webdriver-manager"
            ) from None
        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument("--mute-audio")
        options.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
        try:
            return webdriver.Chrome(
                service=Service(ChromeDriverManager().install()),
                options=options,
            )
        except Exception as exc:  # noqa: BLE001
            raise DownloaderError(
                f"Failed to start Chrome driver: {exc}. "
                "Install Google Chrome and webdriver-manager."
            ) from exc

    def _public_check(self, url: str) -> None:
        if self.public_only and "stories" in url.lower() and "/public/" not in url.lower():
            raise UnsupportedPlatformError(
                "Snapchat stories are private by default. "
                "Only public content (Spotlight links) can be downloaded.",
                platform=self.platform,
            )

    # -- metadata ---------------------------------------------------------
    def extract_metadata(self, url: str) -> VideoMetadata:
        self._public_check(url)
        driver = self._driver()
        WebDriverWait = self._wait_class()
        try:
            driver.get(url)
            WebDriverWait(driver, self.timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            title = driver.title or "snapchat_media"
            return VideoMetadata(
                platform=self.platform,
                title=title,
                uploader=None,
                quality_options=["best", "1080p", "720p", "480p", "audio"],
                url=url,
                webpage_url=url,
            )
        except Exception as exc:  # noqa: BLE001
            raise DownloaderError(f"Snapchat metadata extraction failed: {exc}") from exc
        finally:
            driver.quit()

    # -- download ---------------------------------------------------------
    def download(
        self,
        url: str,
        *,
        quality: str = "best",
        audio_only: bool = False,
        audio_quality: Optional[str] = None,
        download_thumbnail: bool = False,
        subtitles: bool = False,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> DownloadResult:
        self._public_check(url)
        driver = self._driver()
        WebDriverWait = self._wait_class()
        media_urls: set[str] = set()
        try:
            driver.get(url)
            WebDriverWait(driver, self.timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            # Poll the browser for media network traffic for a few seconds
            # (Spotlight pages lazy-load the video).
            deadline = time.monotonic() + min(self.timeout, 30)
            while time.monotonic() < deadline:
                for entry in driver.execute_script("return performance.getEntriesByType('resource');"):
                    name = entry.get("name", "")
                    if _MEDIA_URL_RE.search(name):
                        media_urls.add(name)
                if media_urls:
                    break
                time.sleep(1)
        except Exception as exc:  # noqa: BLE001
            driver.quit()
            raise DownloaderError(f"Snapchat page load failed: {exc}") from exc

        title = sanitize_filename(driver.title or "snapchat_media")
        driver.quit()

        if not media_urls:
            raise NoMediaFoundError(
                "No media URLs captured from the Snapchat page. "
                "The content may be unavailable or not public."
            )
        # Prefer mp4 over m3u8 over images.
        def _score(u: str) -> int:
            if ".mp4" in u:
                return 3
            if ".m3u8" in u:
                return 2
            if ".webp" in u or ".jpg" in u:
                return 1
            return 0

        media_url = max(media_urls, key=_score)
        ext = "mp3" if audio_only else "mp4"

        output_dir = self._output_directory()
        file_path = self._unique(output_dir / f"{title}_{'audio' if audio_only else quality}.{ext}")
        start = time.monotonic()
        try:
            if ".m3u8" in media_url:
                raise DownloaderError(
                    "HLS stream (.m3u8) found; use yt-dlp directly on the "
                    "manifest URL for best results."
                )
            import requests

            with requests.get(media_url, stream=True, timeout=self.timeout) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0) or 0)
                written = 0
                with open(file_path, "wb") as fh:
                    for chunk in r.iter_content(256 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        written += len(chunk)
                        if progress_callback:
                            progress_callback(written, total or None, "downloading")
        except OSError as exc:
            raise DownloaderError(f"Storage error writing Snapchat file: {exc}") from exc
        except requests.RequestException as exc:
            raise DownloaderError(f"Snapchat CDN download failed: {exc}") from exc

        elapsed = time.monotonic() - start
        size = file_path.stat().st_size
        if progress_callback:
            progress_callback(size, size, "finished")

        meta = VideoMetadata(
            platform=self.platform,
            title=title,
            url=url,
            webpage_url=url,
            quality_options=["best", "1080p", "720p", "480p", "audio"],
        )
        thumbnail_path = None
        if download_thumbnail:
            thumbnail_path = self._download_thumbnail(meta, file_path)
        write_sidecar(
            str(file_path),
            {
                "task": {
                    "platform": self.platform,
                    "url": url,
                    "quality": quality,
                    "audio_only": audio_only,
                    "format": ext,
                    "download_time_seconds": round(elapsed, 2),
                    "file_size_bytes": size,
                    "source": "selenium-capture",
                    "thumbnail": (
                        str(thumbnail_path) if thumbnail_path else None
                    ),
                },
                "metadata": meta.to_dict(),
            },
        )
        return DownloadResult(
            success=True,
            file_path=str(file_path),
            filename=file_path.name,
            metadata=meta,
            quality="audio" if audio_only else quality,
            format=ext,
            file_size=size,
            download_time=elapsed,
        )

    def _unique(self, path) -> Any:
        if not path.exists():
            return path
        stem, suffix = path.stem, path.suffix
        i = 1
        while True:
            cand = path.with_name(f"{stem} ({i}){suffix}")
            if not cand.exists():
                return cand
            i += 1

