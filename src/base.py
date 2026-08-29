"""
Base downloader classes.

:class:`BaseDownloader` is the abstract contract every platform
implementation must satisfy.

:class:`YtDlpDownloader` is a concrete mixin-style base that wraps
yt-dlp (the primary engine for YouTube/TikTok/Instagram/Facebook),
handling quality selection, audio extraction, subtitle downloads,
progress hooks and sidecar metadata output.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
import zipfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Optional

import yt_dlp

from .exceptions import (
    AgeRestrictedError,
    AuthenticationError,
    ContentNotFoundError,
    DownloaderError,
    NetworkTimeoutError,
    NoMediaFoundError,
    PrivateContentError,
    RateLimitError,
    StorageError,
)
from .models import CollectionResult, DownloadResult, VideoMetadata
from .utils import ensure_dir, sanitize_filename, write_sidecar

logger = logging.getLogger("uvd")

#: Callback signature for progress updates: (downloaded_bytes, total_bytes, status)
ProgressCallback = Callable[[int, Optional[int], str], None]

#: yt-dlp format-selector fragments for each requested quality.
_FORMAT_SPECS: dict[str, str] = {
    "best": "bestvideo*+bestaudio/best",
    "2160p": "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
    "1440p": "bestvideo[height<=1440]+bestaudio/best[height<=1440]",
    "1080p": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
    "720p": "bestvideo[height<=720]+bestaudio/best[height<=720]",
    "480p": "bestvideo[height<=480]+bestaudio/best[height<=480]",
    "360p": "bestvideo[height<=360]+bestaudio/best[height<=360]",
    "144p": "bestvideo[height<=144]+bestaudio/best[height<=144]",
    "audio": "bestaudio/best",
}

#: File suffixes that are never media and must not be packed into the
#: playlist / channel ZIP archives (yt-dlp temp & sidecar files).
_NON_MEDIA_SUFFIXES = frozenset(
    {".json", ".part", ".temp", ".ytdl", ".m3u8", ".txt", ".vtt", ".srt"}
)


def _normalise_audio_quality(audio_quality: Optional[str]) -> str:
    """Normalise an MP3 bitrate request to a bare kbps string ("320")."""
    if not audio_quality:
        return "192"
    value = str(audio_quality).strip().lower().rstrip("kbps").rstrip("kb").rstrip("k")
    if value.isdigit() and 0 < int(value) <= 320:
        return str(int(value))
    logger.warning("Audio quality %r not understood; falling back to 192kbps",
                   audio_quality)
    return "192"


def _normalise_quality(quality: str) -> str:
    q = (quality or "best").lower()
    if q == "audio-only":
        return "audio"
    # Short aliases used by the web UI (mp3 / bare resolutions).
    aliases = {
        "mp3": "audio",
        "144": "144p",
        "360": "360p",
        "720": "720p",
        "1080": "1080p",
        "2160": "2160p",
    }
    return aliases.get(q, q)


def _map_info_to_metadata(info: dict[str, Any], platform: str) -> VideoMetadata:
    """Convert a yt-dlp info-dict into a :class:`VideoMetadata`."""
    upload_date = info.get("upload_date")
    if upload_date and isinstance(upload_date, str) and len(upload_date) == 8:
        upload_date = (
            f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:8]}"
        )
    formats = info.get("formats") or []
    qualities: list[str] = []
    seen = set()
    for f in formats:
        h = f.get("height")
        if h:
            label = f"{h}p"
            if label not in seen:
                seen.add(label)
                qualities.append(label)
    subtitles = info.get("subtitles") or info.get("automatic_captions") or {}
    return VideoMetadata(
        platform=platform,
        title=info.get("title") or "untitled",
        uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
        artist=info.get("artist") or info.get("creator") or info.get("uploader"),
        duration=info.get("duration"),
        thumbnail_url=info.get("thumbnail"),
        description=info.get("description"),
        upload_date=upload_date,
        view_count=info.get("view_count"),
        like_count=info.get("like_count"),
        quality_options=qualities or ["best"],
        subtitles={k: [s.get("url") or s.get("ext") or "" for s in (v or [])]
                  for k, v in subtitles.items()},
        url=info.get("original_url") or info.get("webpage_url"),
        webpage_url=info.get("webpage_url"),
    )


class BaseDownloader(ABC):
    """
    Abstract interface for every platform downloader.

    Subclasses must implement :meth:`extract_metadata` and
    :meth:`download`. They should also register themselves in the
    platform registry (``src.platforms``).
    """

    #: Canonical platform name, e.g. ``"youtube"``.
    platform: str

    def __init__(
        self,
        *,
        output_dir: str = "./downloads",
        cookies: str | None = None,
        timeout: int = 300,
        max_file_size: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.output_dir = output_dir
        self.cookies_path = cookies
        self.timeout = timeout
        self.max_file_size = max_file_size
        self.config = config or {}

    # -- Abstract API -----------------------------------------------------
    @abstractmethod
    def extract_metadata(self, url: str) -> VideoMetadata:
        """Fetch and return metadata for ``url``."""

    @abstractmethod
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
        """Download media from ``url`` and return a :class:`DownloadResult`."""

    # -- Shared helpers ---------------------------------------------------
    def _output_directory(self, upload_date: Optional[str] = None) -> Path:
        """Compute ``./downloads/<Platform>/[YYYY-MM-DD]/``."""
        parts = [self.output_dir, self.platform.capitalize()]
        if upload_date:
            parts.append(upload_date)
        return ensure_dir(os.path.join(*parts))

    def _download_thumbnail(
        self, metadata: VideoMetadata, target: Path
    ) -> Optional[Path]:
        """
        Fetch ``metadata.thumbnail_url`` and save it next to ``target`` as
        ``<stem>_thumbnail.jpg``. Returns the thumbnail path or ``None``.
        """
        url = metadata.thumbnail_url
        if not url:
            return None
        try:
            import requests

            resp = requests.get(url, timeout=self.timeout, stream=True)
            resp.raise_for_status()
            thumb = target.with_name(f"{target.stem}_thumbnail.jpg")
            thumb = _unique_path(thumb)
            with open(thumb, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if chunk:
                        fh.write(chunk)
            return thumb
        except Exception:  # noqa: BLE001
            logger.warning("Could not download thumbnail for %r", url)
            return None

    def _resolve_quality(self, quality: str) -> str:
        q = _normalise_quality(quality)
        allowed = set(self.config.get("allowed_qualities") or ["best"])
        if q in ("best", "audio"):
            return q
        # 8K/4K aliases -> explicit heights
        height_aliases = {"8k": "4320p", "4k": "2160p"}
        q = height_aliases.get(q, q)
        if q not in allowed:
            logger.warning("Quality %r not allowed; falling back to 'best'", quality)
            return "best"
        return q

    @staticmethod
    def _build_result(success: bool, **kwargs: Any) -> DownloadResult:
        return DownloadResult(success=success, **kwargs)


class YtDlpDownloader(BaseDownloader):
    """
    Base downloader that delegates to yt-dlp.

    Concrete platform classes set :attr:`YTD_OPTS` (extra yt-dlp options)
    and implement light platform-specific behaviour; the heavy lifting
    (format selection, merging, audio extraction, subtitles, cookies,
    progress hooks, output layout, sidecars) lives here.
    """

    #: Extra yt-dlp options for the concrete platform.
    YTD_OPTS: dict[str, Any] = {}

    def _base_ytdl_opts(
        self,
        *,
        quality: str = "best",
        audio_only: bool = False,
        audio_quality: Optional[str] = None,
        subtitles: bool = False,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": self.timeout,
            "retries": int(self.config.get("max_retries", 3)),
            "noprogress": True,
            "outtmpl": "%(title).150B.%(ext)s",
            "nocheckcertificate": True,
        }
        # Parallel fragment downloads speed up DASH/HLS streams (YouTube
        # throttles single connections). 1 disables it (yt-dlp default).
        fragments = int(self.config.get("concurrent_fragment_downloads", 1))
        if fragments > 1:
            opts["concurrent_fragment_downloads"] = fragments
        if self.cookies_path and os.path.exists(self.cookies_path):
            opts["cookiefile"] = self.cookies_path
        proxy = self.config.get("proxy")
        if proxy and proxy not in (None, "", "optional"):
            opts["proxy"] = proxy
        q = self._resolve_quality(quality)
        if audio_only or q == "audio":
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": _normalise_audio_quality(audio_quality),
            }]
        else:
            opts["format"] = _FORMAT_SPECS.get(q, _FORMAT_SPECS["best"])
            opts["merge_output_format"] = "mp4"
            opts["postprocessors"] = [{
                "key": "FFmpegVideoConvertor",
                "preferedformat": "mp4",
            }]
        if subtitles:
            opts["writesubtitles"] = True
            opts["writeautomaticsub"] = True
            opts["subtitleslangs"] = ["en"]
            opts["subtitlesformat"] = "srt"
        if progress_callback:
            opts["progress_hooks"] = [_make_progress_hook(progress_callback)]
        # Merge in platform-specific options (concrete class wins).
        opts.update(self.YTD_OPTS)
        return opts

    def extract_metadata(self, url: str) -> VideoMetadata:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "socket_timeout": self.timeout,
        }
        if self.cookies_path and os.path.exists(self.cookies_path):
            opts["cookiefile"] = self.cookies_path
        proxy = self.config.get("proxy")
        if proxy and proxy not in (None, "", "optional"):
            opts["proxy"] = proxy
        opts.update(self.YTD_OPTS)
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=False)
            except yt_dlp.utils.DownloadError as exc:
                raise _translate_ytdlp_error(exc, url) from exc
        return _map_info_to_metadata(info or {}, self.platform)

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
        # First pass: fetch metadata so we can build the dated output dir
        # and emit a sidecar with the final path.
        try:
            metadata = self.extract_metadata(url)
        except DownloaderError as exc:
            return self._build_result(False, error_message=str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Metadata extraction failed for %s", url)
            return self._build_result(False, error_message=str(exc))

        output_dir = self._output_directory(metadata.upload_date)
        resolved_q = self._resolve_quality(quality)
        audio_q = audio_only or resolved_q == "audio"
        ext = "mp3" if audio_q else "mp4"

        opts = self._base_ytdl_opts(
            quality=resolved_q,
            audio_only=audio_q,
            audio_quality=audio_quality,
            subtitles=subtitles,
            progress_callback=progress_callback,
        )
        # Place the file directly in the dated directory using a temp name,
        # then rename to the sanitised [Title]_[Quality].ext format.
        tmp_dir = ensure_dir(output_dir / ".tmp")
        opts["outtmpl"] = str(tmp_dir / "download.%(ext)s")
        opts["paths"] = {"home": str(output_dir)}

        start = time.monotonic()
        info: dict[str, Any] | None = None
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            # Retryable errors (timeout, rate-limit/throttling) are raised so
            # DownloadManager.download_single retries them with backoff.
            translated = _translate_ytdlp_error(exc, url)
            if isinstance(
                translated,
                (NetworkTimeoutError, RateLimitError, StorageError),
            ):
                raise translated from exc
            result = self._build_result(False, error_message=str(translated))
            result.metadata = metadata
            return result
        except Exception as exc:  # noqa: BLE001
            logger.exception("Download failed for %s", url)
            result = self._build_result(False, error_message=str(exc))
            result.metadata = metadata
            return result

        # Locate the produced file (yt-dlp may have merged/extracted).
        final_path = self._locate_output(tmp_dir, info, ext)
        if final_path is None:
            # Fallback: try the most recently written file in tmp dir.
            candidates = sorted(tmp_dir.iterdir(), key=lambda p: p.stat().st_mtime)
            final_path = candidates[-1] if candidates else None
        if final_path is None:
            result = self._build_result(
                False,
                metadata=metadata,
                error_message="Download completed but output file could not be located.",
            )
            return result

        # Rename to sanitized [Title]_[Quality].[ext]
        title = sanitize_filename(metadata.title or "untitled")
        quality_label = "audio" if audio_q else resolved_q
        target = output_dir / f"{title}_{quality_label}{final_path.suffix}"
        target = _unique_path(target)
        try:
            os.replace(str(final_path), str(target))
        except OSError as exc:
            raise StorageError(f"Cannot move download into place: {exc}") from exc

        if self.max_file_size and target.stat().st_size > self.max_file_size:
            target.unlink(missing_ok=True)
            result = self._build_result(
                False,
                metadata=metadata,
                error_message=(
                    f"File exceeds max_file_size "
                    f"({self.max_file_size} bytes)."
                ),
            )
            return result

        thumbnail_path = None
        if download_thumbnail:
            thumbnail_path = self._download_thumbnail(metadata, target)

        download_time = time.monotonic() - start
        file_size = target.stat().st_size

        # Build the metadata snapshot for the sidecar.
        meta_dict = metadata.to_dict()
        sidecar_data = {
            "task": {
                "platform": self.platform,
                "url": url,
                "quality": quality_label,
                "audio_only": audio_q,
                "audio_quality": (
                    _normalise_audio_quality(audio_quality) if audio_q else None
                ),
                "format": ext,
                "download_time_seconds": round(download_time, 2),
                "file_size_bytes": file_size,
                "thumbnail": (
                    str(thumbnail_path) if thumbnail_path else None
                ),
            },
            "metadata": meta_dict,
        }
        write_sidecar(str(target), sidecar_data)

        return DownloadResult(
            success=True,
            file_path=str(target),
            filename=target.name,
            metadata=metadata,
            quality=quality_label,
            format=ext,
            file_size=file_size,
            download_time=download_time,
        )

    def _locate_output(
        self, tmp_dir: Path, info: dict[str, Any] | None, ext: str
    ) -> Path | None:
        """Find the final downloaded file inside ``tmp_dir``."""
        requested = info or {}
        # yt-dlp supports the postprocessor 'filepath' in newer versions.
        requested_file = requested.get("requested_downloads")
        if isinstance(requested_file, list) and requested_file:
            for item in requested_file:
                fp = item.get("filepath")
                if fp and Path(fp).exists():
                    return Path(fp)
        # Common fallback patterns.
        patterns = ["download.mp4", "download.mkv", "download.webm", "download.m4a",
                    "download.mp3", "download.opus", "download.*"]
        for pat in patterns:
            if "*" in pat:
                matches = list(tmp_dir.glob(pat))
                if matches:
                    return matches[0]
            else:
                cand = tmp_dir / pat
                if cand.exists():
                    return cand
        return None

    def download_playlist(
        self,
        url: str,
        *,
        quality: str = "best",
        audio_only: bool = False,
        audio_quality: Optional[str] = None,
        download_thumbnail: bool = False,  # ignored: ZIP archive is media-only
        subtitles: bool = False,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> CollectionResult:
        """
        Download every video of a playlist / channel into a ZIP archive.

        Accepts playlist URLs, channel handles (``@user``), ``/channel/``,
        ``/user/`` and ``/c/`` pages. The selected quality is applied to
        every video. Temporary per-video files are removed once the archive
        has been created.
        """
        resolved_q = self._resolve_quality(quality)
        audio_q = audio_only or resolved_q == "audio"
        quality_label = "audio" if audio_q else resolved_q

        opts = self._base_ytdl_opts(
            quality=resolved_q,
            audio_only=audio_q,
            audio_quality=audio_quality,
            subtitles=subtitles,
            progress_callback=progress_callback,
        )
        # Force full-collection mode; this overrides any single-video
        # defaults set by concrete platforms (youtube's noplaylist /
        # playlist_items). One bad video must not kill the whole batch.
        opts["noplaylist"] = False
        opts.pop("playlist_items", None)
        opts["ignoreerrors"] = True

        output_dir = self._output_directory()
        tmp_dir = ensure_dir(output_dir / ".tmp_collection")
        for old in tmp_dir.iterdir():  # leftovers from a previous run
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
            else:
                old.unlink(missing_ok=True)
        opts["outtmpl"] = str(
            tmp_dir / "%(playlist_title)s/%(playlist_index)03d - %(title)s.%(ext)s"
        )

        start = time.monotonic()
        info: dict[str, Any] = {}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True) or {}
        except yt_dlp.utils.DownloadError as exc:
            translated = _translate_ytdlp_error(exc, url)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return CollectionResult(success=False, error_message=str(translated))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Collection download failed for %s", url)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return CollectionResult(success=False, error_message=str(exc))

        # Gather the media files produced (ignore yt-dlp temp/sidecar files).
        media_files: list[Path] = []
        for root, _, files in os.walk(str(tmp_dir)):
            for name in files:
                p = Path(root) / name
                if p.suffix.lower() not in _NON_MEDIA_SUFFIXES:
                    media_files.append(p)
        media_files.sort(key=lambda p: p.name)

        if not media_files:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return CollectionResult(
                success=False,
                error_message="No media was downloaded (empty playlist or private/age-restricted entries).",
            )

        # Per-entry results (best effort; entries without an output file are
        # reported as failed so the user sees what was skipped).
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        results: list[DownloadResult] = []
        for entry in entries:
            meta = _map_info_to_metadata(entry, self.platform)
            idx = entry.get("playlist_index")
            match: Path | None = None
            if idx is not None:
                prefix = f"{int(idx):03d} - "
                candidates = [f for f in media_files if f.name.startswith(prefix)]
                if candidates:
                    match = candidates[0]
            if match is None:
                results.append(
                    DownloadResult(
                        success=False,
                        metadata=meta,
                        error_message="Entry did not produce an output file.",
                    )
                )
                continue
            results.append(
                DownloadResult(
                    success=True,
                    file_path=str(match),
                    filename=match.name,
                    metadata=meta,
                    quality=quality_label,
                    format=match.suffix.lstrip("."),
                    file_size=match.stat().st_size,
                )
            )

        # Pack everything into a single ZIP archive.
        collection_name = sanitize_filename(
            str(info.get("playlist_title") or info.get("title") or "playlist")
        )
        zip_name = f"{collection_name}_{quality_label}.zip"
        zip_path = _unique_path(output_dir / zip_name)
        try:
            with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED) as zf:
                for f in media_files:
                    zf.write(str(f), arcname=f.name)
        except OSError as exc:
            raise StorageError(f"Cannot create archive: {exc}") from exc
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        if self.max_file_size and zip_path.stat().st_size > self.max_file_size:
            zip_path.unlink(missing_ok=True)
            return CollectionResult(
                success=False,
                error_message=(
                    f"Archive exceeds max_file_size "
                    f"({self.max_file_size} bytes)."
                ),
            )

        return CollectionResult(
            success=True,
            archive_path=str(zip_path),
            filename=zip_path.name,
            file_count=len(media_files),
            results=results,
            download_time=round(time.monotonic() - start, 2),
            file_size=zip_path.stat().st_size,
        )


def _unique_path(path: Path) -> Path:
    """If ``path`` exists, append a numeric suffix (file(1).ext)."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    counter = 1
    while True:
        candidate = path.with_name(f"{stem} ({counter}){suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def _make_progress_hook(callback: ProgressCallback):
    """Wrap a user callback into a yt-dlp progress hook."""

    def hook(d: dict[str, Any]) -> None:
        status = d.get("status", "")
        downloaded = d.get("downloaded_bytes") or 0
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if status in ("downloading", "finished", "error"):
            try:
                callback(int(downloaded), int(total) if total else None, status)
            except Exception:  # noqa: BLE001
                # A failing user callback must never abort the download.
                logger.exception(
                    "Progress callback raised; ignoring to keep download alive"
                )

    return hook


def _translate_ytdlp_error(exc: yt_dlp.utils.DownloadError, url: str) -> DownloaderError:
    """Map a yt-dlp error string onto the domain error hierarchy."""
    msg = str(exc)
    lowered = msg.lower()
    if "private" in lowered:
        return PrivateContentError(msg, platform="unknown")
    if "age" in lowered:
        return AgeRestrictedError(msg)
    if "sign in" in lowered or "login required" in lowered or "cookie" in lowered:
        return AuthenticationError(msg)
    if "not found" in lowered or "404" in msg or "does not exist" in lowered:
        return ContentNotFoundError(msg)
    if "too many requests" in lowered or "rate" in lowered:
        return RateLimitError(msg)
    # YouTube throttles the media stream with an intermittent 403 when the
    # IP is flagged by its anti-bot. The content itself is fine — retrying
    # after a short backoff almost always succeeds.
    if "403" in msg and "unable to download video data" in lowered:
        return RateLimitError(msg)
    if "timed out" in lowered or "timeout" in lowered:
        return NetworkTimeoutError(msg)
    if "no video" in lowered or "no media" in lowered:
        return NoMediaFoundError(msg)
    return DownloaderError(msg)

