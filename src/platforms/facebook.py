"""
Facebook downloader.

Primary: yt-dlp with cookie support. Handles Watch videos, Reels, Live
recordings and regular posts. Subtitle extraction is enabled when
requested. ``cookies_required`` configuration makes the lack of cookies a
clear, actionable error instead of a silent failure.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from ..base import ProgressCallback, YtDlpDownloader
from ..exceptions import AuthenticationError
from ..models import DownloadResult
from . import register

logger = logging.getLogger("uvd")


@register
class FacebookDownloader(YtDlpDownloader):
    """yt-dlp based downloader for facebook.com / fb.watch links."""

    platform = "facebook"

    YTD_OPTS: dict[str, Any] = {
        "noplaylist": True,
        "format": "best[height<=1080]/best",
        "extract_flat": False,
    }

    def _validate_cookies(self) -> str | None:
        """Return an error string if cookies are required but absent."""
        if not self.config.get("cookies_required"):
            return None
        if not self.cookies_path or not os.path.exists(self.cookies_path):
            return (
                "Facebook requires authentication cookies "
                "(config: cookies_required). Provide --cookies cookies.txt "
                "or set facebook.cookies_required=false."
            )
        return None

    def extract_metadata(self, url: str):
        err = self._validate_cookies()
        if err:
            raise AuthenticationError(err)
        return super().extract_metadata(url)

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
        err = self._validate_cookies()
        if err:
            return DownloadResult(success=False, error_message=err)
        return super().download(
            url,
            quality=quality,
            audio_only=audio_only,
            audio_quality=audio_quality,
            download_thumbnail=download_thumbnail,
            subtitles=subtitles,
            progress_callback=progress_callback,
        )

