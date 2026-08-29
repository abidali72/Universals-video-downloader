"""
YouTube downloader (primary: yt-dlp).

Supports single videos (up to 8K), Shorts, live streams, audio-only MP3,
and full playlist / channel downloads packed into a ZIP archive.
Subtitles are available through the shared :class:`YtDlpDownloader`.
"""

from __future__ import annotations

from typing import Any, Optional

from ..base import ProgressCallback, YtDlpDownloader
from ..models import CollectionResult, DownloadResult
from . import register


@register
class YouTubeDownloader(YtDlpDownloader):
    """yt-dlp based downloader for youtube.com / youtu.be links."""

    platform = "youtube"

    YTD_OPTS: dict[str, Any] = {
        "noplaylist": True,
        "format_sort": ["res:4320", "codec:h264", "ext:mp4"],
        "extractorargs": {"youtube": ["skip=dash"]},
        # Playlist/downloads-archive not enabled by default — single media.
        "playlist_items": "1",
    }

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
        # 8K/4K aliases are resolved by the shared base (height <= X).
        return super().download(
            url,
            quality=quality,
            audio_only=audio_only,
            audio_quality=audio_quality,
            download_thumbnail=download_thumbnail,
            subtitles=subtitles,
            progress_callback=progress_callback,
        )

    def download_playlist(  # type: ignore[override]
        self,
        url: str,
        *,
        quality: str = "best",
        audio_only: bool = False,
        audio_quality: Optional[str] = None,
        download_thumbnail: bool = False,
        subtitles: bool = False,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> CollectionResult:
        # The base class clears the single-video defaults (noplaylist /
        # playlist_items) so every playlist/channel entry is downloaded.
        return super().download_playlist(
            url,
            quality=quality,
            audio_only=audio_only,
            audio_quality=audio_quality,
            download_thumbnail=download_thumbnail,
            subtitles=subtitles,
            progress_callback=progress_callback,
        )

