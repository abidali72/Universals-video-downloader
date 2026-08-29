"""
TikTok downloader.

Primary path: yt-dlp. Fallback: lightweight HTTP scraper that parses the
webpage / oEmbed endpoint for the no-watermark CDN URL and downloads it
directly with ``requests`` (handles the case where yt-dlp is blocked or
returns watermarked output).
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Optional

import requests

from ..base import ProgressCallback, YtDlpDownloader
from ..exceptions import (
    ContentNotFoundError,
    DownloaderError,
    NoMediaFoundError,
    RateLimitError,
)
from ..models import DownloadResult, VideoMetadata
from ..utils import ensure_dir, sanitize_filename, write_sidecar
from . import register

logger = logging.getLogger("uvd")

#: Extracts the JSON <script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"> payload.
_REHYDRATION_SCRIPT = re.compile(
    r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
    re.DOTALL,
)
#: oEmbed endpoint used as a lighter metadata/fallback source.
OEMBED_URL = "https://www.tiktok.com/oembed?url={url}"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _extract_no_watermark_url(html: str) -> str | None:
    """Best-effort extraction of the no-watermark CDN URL from page HTML."""
    # 1) Try the rehydration JSON payload.
    match = _REHYDRATION_SCRIPT.search(html)
    if match:
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            payload = None
        if payload:
            # Navigate common known paths within the state object.
            candidates = [
                payload.get("__DEFAULT_SCOPE__", {}).get("webapp.video-detail", {}),
                payload.get("__DEFAULT_SCOPE__", {}).get("webapp.video-detail"),
            ]
            for scope in candidates:
                if not isinstance(scope, dict):
                    continue
                item = scope.get("itemInfo", {}).get("itemStruct", {})
                play = item.get("video", {}).get("playAddr", "")
                if play:
                    return play
    # 2) Regex scan for mp4 CDN URLs containing "playwm" -> strip to "play".
    urls = re.findall(r'https:[^"\\\']*?play[a-z0-9]*?/[^"\\\']*?\.mp4[^"\\\']*', html)
    if urls:
        best = max(urls, key=len)
        # Removing 'wm' in the path is the classic no-watermark trick.
        return best.replace("playwm", "play").replace("_wm", "")
    return None


@register
class TikTokDownloader(YtDlpDownloader):
    """Downloader for tiktok.com videos (yt-dlp + scraping fallback)."""

    platform = "tiktok"

    YTD_OPTS: dict[str, Any] = {
        "noplaylist": True,
        "format": "best[height<=1080]/best",
        "http_headers": {"User-Agent": _UA},
    }

    # -- Fallback scraping path -------------------------------------------
    def _scrape_fallback(
        self,
        url: str,
        *,
        quality: str = "best",
        progress_callback: Optional[ProgressCallback] = None,
    ) -> DownloadResult:
        """Download via the web-page scraping fallback (no watermark)."""
        headers = {"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}
        try:
            resp = requests.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            return DownloadResult(
                success=False,
                error_message=f"Scrape fallback failed: {exc}",
            )
        if resp.status_code == 429:
            raise RateLimitError("TikTok rate limited the scraping request.")
        if resp.status_code in (404, 410):
            raise ContentNotFoundError(f"TikTok video not found: {url}")
        if resp.status_code != 200:
            raise DownloaderError(
                f"TikTok returned HTTP {resp.status_code}",
            )

        direct = _extract_no_watermark_url(resp.text)
        if not direct:
            raise NoMediaFoundError(
                "Could not locate a no-watermark media URL in the page."
            )

        title = self._title_from_page(resp.text, url)
        meta = VideoMetadata(
            platform=self.platform,
            title=title,
            url=url,
            webpage_url=url,
            quality_options=["best", "1080p", "720p", "480p", "audio"],
        )
        output_dir = self._output_directory(meta.upload_date)
        output_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{sanitize_filename(title)}_{quality}.mp4"
        file_path = output_dir / filename
        file_path = self._unique(file_path)

        start = time.monotonic()
        try:
            with requests.get(direct, headers=headers, stream=True, timeout=self.timeout) as r:
                if r.status_code != 200:
                    raise DownloaderError(
                        f"CDN download failed: HTTP {r.status_code}"
                    )
                total = int(r.headers.get("content-length", 0) or 0)
                written = 0
                with open(file_path, "wb") as fh:
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        written += len(chunk)
                        if progress_callback:
                            progress_callback(written, total or None, "downloading")
        except OSError as exc:
            raise DownloaderError(f"Storage error while writing TikTok file: {exc}")

        elapsed = time.monotonic() - start
        size = file_path.stat().st_size
        if progress_callback:
            progress_callback(size, size, "finished")
        write_sidecar(
            str(file_path),
            {
                "task": {
                    "platform": self.platform,
                    "url": url,
                    "quality": quality,
                    "audio_only": False,
                    "format": "mp4",
                    "download_time_seconds": round(elapsed, 2),
                    "file_size_bytes": size,
                    "source": "scrape-fallback",
                },
                "metadata": meta.to_dict(),
            },
        )
        return DownloadResult(
            success=True,
            file_path=str(file_path),
            filename=file_path.name,
            metadata=meta,
            quality=quality,
            format="mp4",
            file_size=size,
            download_time=elapsed,
        )

    @staticmethod
    def _title_from_page(html: str, fallback_url: str) -> str:
        m = re.search(r'<title[^>]*>(.*?)</title>', html, re.DOTALL)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            if title and title.lower() != "tiktok":
                return title[:200]
        # Extract from JSON state if present.
        m2 = _REHYDRATION_SCRIPT.search(html)
        if m2:
            try:
                payload = json.loads(m2.group(1))
                item = (
                    payload.get("__DEFAULT_SCOPE__", {})
                    .get("webapp.video-detail", {})
                    .get("itemInfo", {})
                    .get("itemStruct", {})
                )
                desc = item.get("desc")
                if desc:
                    return desc[:200]
            except json.JSONDecodeError:
                pass
        return sanitize_filename(fallback_url.split("/")[-1] or "tiktok_video")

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

    # -- Primary path -----------------------------------------------------
    def download(  # type: ignore[override]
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
        if audio_only:
            # TikTok audio-only still goes through yt-dlp for best reliability.
            pass
        result = super().download(
            url,
            quality=quality,
            audio_only=audio_only,
            audio_quality=audio_quality,
            download_thumbnail=download_thumbnail,
            subtitles=False,
            progress_callback=progress_callback,
        )
        if result.success:
            return result
        # yt-dlp failed -> scraping fallback (video only, no watermark).
        logger.info("yt-dlp failed for TikTok (%s); using scrape fallback", result.error_message)
        return self._scrape_fallback(
            url, quality=quality, progress_callback=progress_callback
        )

