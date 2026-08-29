"""
Instagram downloader.

Primary: yt-dlp (reels, posts, IGTV). Stories additionally use
``instaloader`` for authenticated story downloads. Posts can fall back to
``instaloader`` when yt-dlp fails.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

from ..base import ProgressCallback, YtDlpDownloader
from ..exceptions import AuthenticationError, DownloaderError
from ..models import DownloadResult, VideoMetadata
from ..utils import ensure_dir, sanitize_filename, write_sidecar
from . import register

logger = logging.getLogger("uvd")


@register
class InstagramDownloader(YtDlpDownloader):
    """Downloader for instagram.com posts, reels, IGTV and stories."""

    platform = "instagram"

    YTD_OPTS: dict[str, Any] = {
        "noplaylist": True,
        "format": "best[height<=1080]/best",
        "extract_flat": False,
    }

    # -- instaloader helpers ---------------------------------------------
    def _loader(self):
        try:
            import instaloader
        except ImportError:
            return None, "instaloader not installed"
        loader = instaloader.Instaloader(
            dirname_pattern="{profile}/{shortcode}",
            download_videos=True,
            download_video_thumbnails=False,
            download_pictures=False,
            save_metadata=True,
            post_metadata_txt_pattern="",
        )
        if self.cookies_path and os.path.exists(self.cookies_path):
            loader.load_session_from_file("", self.cookies_path)
        elif os.path.exists(os.path.join(self.output_dir, "session")):
            loader.load_session_from_file("", os.path.join(self.output_dir, "session"))
        return loader, None

    def _instagram_story(
        self, url: str, quality: str
    ) -> DownloadResult:
        """Download an Instagram story via instaloader."""
        loader, err = self._loader()
        if loader is None:
            return DownloadResult(
                success=False,
                error_message=err or "instaloader unavailable",
            )
        shortcode = url.rstrip("/").split("/")[-1]
        if not shortcode:
            return DownloadResult(success=False, error_message="Invalid story URL")
        # stories/<username>/<id>/ -> find the story item by shortcode.
        target = Path(self.output_dir) / "Instagram" / shortcode
        ensure_dir(target.parent)
        try:
            loader.download_stories(userids=[shortcode])
        except Exception as exc:  # noqa: BLE001
            # Fall back: try downloading via the profile route.
            try:
                import instaloader  # lazy (cached after first import)

                loader.download_post(
                    instaloader.Post.from_shortcode(loader.context, shortcode),
                    target=target.parent,
                )
            except Exception as inner:  # noqa: BLE001
                return DownloadResult(
                    success=False,
                    error_message=f"Story download failed: {exc} / {inner}",
                )
        return DownloadResult(
            success=True,
            file_path=str(target),
            quality=quality,
            format="mp4",
        )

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
        url_path = url.split("//", 1)[-1] if "//" in url else url
        is_story = "/stories/" in url_path
        if is_story:
            return self._instagram_story(url, quality)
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
        # Fallback to instaloader for posts/reels when yt-dlp fails.
        return self._instaloader_fallback(url, quality, progress_callback)

    def _instaloader_fallback(
        self,
        url: str,
        quality: str,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> DownloadResult:
        loader, err = self._loader()
        if loader is None:
            return DownloadResult(
                success=False,
                error_message=err or "instaloader unavailable",
            )
        shortcode = url.rstrip("/").split("/")[-1]
        start = time.monotonic()
        try:
            import instaloader  # lazy (cached after first import)

            post = instaloader.Post.from_shortcode(loader.context, shortcode)
        except Exception as exc:  # noqa: BLE001
            raise DownloaderError(f"Instagram fallback failed: {exc}") from exc
        meta = VideoMetadata(
            platform=self.platform,
            title=post.title if post.title else (post.caption or shortcode),
            uploader=post.owner_username,
            duration=None,
            thumbnail_url=post.url,
            upload_date=post.date_utc.strftime("%Y-%m-%d") if post.date_utc else None,
            view_count=None,
            like_count=post.likes,
            quality_options=["best", "1080p", "720p", "480p"],
            url=url,
            webpage_url=url,
        )
        output_dir = self._output_directory(meta.upload_date)
        filename = f"{sanitize_filename(meta.title)}_{quality}.mp4"
        file_path = self._unique_path(output_dir / filename)
        # instaloader's Post.video URL -> direct download.
        if post.is_video and post.video_url:
            import requests

            resp = requests.get(post.video_url, stream=True, timeout=self.timeout)
            resp.raise_for_status()
            with open(file_path, "wb") as fh:
                for chunk in resp.iter_content(1024 * 256):
                    fh.write(chunk)
                    if progress_callback:
                        progress_callback(fh.tell(), None, "downloading")
            elapsed = time.monotonic() - start
            size = file_path.stat().st_size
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
                        "source": "instaloader-fallback",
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
        raise DownloaderError("No video media found for Instagram post.")

    def _unique_path(self, path: Path) -> Path:
        if not path.exists():
            return path
        stem, suffix = path.stem, path.suffix
        i = 1
        while True:
            cand = path.with_name(f"{stem} ({i}){suffix}")
            if not cand.exists():
                return cand
            i += 1

