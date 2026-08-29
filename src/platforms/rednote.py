"""
RedNote (Xiaohongshu) downloader.

Custom HTTP parser: RedNote has no stable public API, so we parse the
mobile share page (``xhslink.com`` short links or
``xiaohongshu.com/explore/<id>``) and extract the CDN media URLs from the
embedded JSON state. An optional proxy is supported via configuration.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Optional

import requests

from ..base import BaseDownloader, ProgressCallback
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

_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 "
    "Safari/604.1"
)

#: Page JSON state embedded as <script>window.__INITIAL_STATE__=...</script>.
_INITIAL_STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*</script>", re.DOTALL)
#: Direct media CDN URLs inside the page.
_CDN_URL = re.compile(r'https:[^"\\\']+?\.(?:mp4|m4v)(?:[^"\\\']*)', re.IGNORECASE)
#: JSON-LD video entries sometimes embedded by the page.
_JSON_LD = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)


def _fetch_json_state(html: str) -> dict:
    m = _INITIAL_STATE.search(html)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}


@register
class RedNoteDownloader(BaseDownloader):
    """Custom parser-based downloader for Xiaohongshu / RedNote."""

    platform = "rednote"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _UA})
        proxy = self.config.get("proxy")
        if proxy and proxy not in (None, "", "optional"):
            self.session.proxies = {"http": proxy, "https": proxy}

    # -- helpers ----------------------------------------------------------
    def _get_page(self, url: str) -> requests.Response:
        try:
            resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
        except requests.Timeout:
            raise DownloaderError(f"RedNote page timed out: {url}") from None
        except requests.RequestException as exc:
            raise DownloaderError(f"RedNote request failed: {exc}") from exc
        if resp.status_code == 429:
            raise RateLimitError("RedNote rate limited the request.")
        if resp.status_code == 404:
            raise ContentNotFoundError(f"RedNote content not found: {url}")
        if resp.status_code != 200:
            raise DownloaderError(f"RedNote returned HTTP {resp.status_code}")
        return resp

    def extract_metadata(self, url: str) -> VideoMetadata:
        resp = self._get_page(url)
        state = _fetch_json_state(resp.text)
        meta = self._metadata_from_state(state, url, resp.text)
        return meta

    def _metadata_from_state(
        self, state: dict, url: str, html: str = ""
    ) -> VideoMetadata:
        # Try several known state layouts.
        note: dict = {}
        for key in ("noteDetailMap", "note", "feed", "noteData"):
            val = state.get(key)
            if isinstance(val, dict):
                # noteDetailMap: {id: {note: {...}}}
                for inner in val.values():
                    if isinstance(inner, dict):
                        note = inner.get("note") or inner.get("noteDetailMap") or {}
                        if note:
                            break
                if not note and key == "feed":
                    items = val.get("items") or []
                    if items:
                        note = items[0].get("note", {})
                if not note and key == "note":
                    note = val
            if note:
                break

        inter = note.get("interactInfo", {}) if isinstance(note, dict) else {}
        title = (
            note.get("title")
            or note.get("desc")
            or self._title_from_html(html)
            or "rednote_video"
        )
        uploader = note.get("user", {}).get("nickname") if isinstance(note.get("user"), dict) else None
        # Upload time is often epoch ms.
        upload_time = note.get("time")
        upload_date = None
        if isinstance(upload_time, (int, float)) and upload_time > 0:
            import datetime

            if upload_time > 10_000_000_000:  # ms
                upload_time /= 1000
            upload_date = datetime.datetime.fromtimestamp(
                upload_time, tz=datetime.timezone.utc
            ).strftime("%Y-%m-%d")

        image_list = note.get("imageList") or []
        thumbnail_url = None
        if image_list:
            first = image_list[0]
            if isinstance(first, dict):
                thumbnail_url = first.get("urlDefault") or first.get("url")
            elif isinstance(first, str):
                thumbnail_url = first

        video = note.get("video") or {}
        media_url = None
        if isinstance(video, dict):
            # stream.h264[0].masterUrl or url, etc.
            stream = video.get("stream", {})
            h264 = stream.get("h264") or stream.get("h265") or []
            if h264:
                media_url = h264[0].get("masterUrl") or h264[0].get("url")
            if not media_url:
                media_url = video.get("url") or video.get("masterUrl")
        if not media_url:
            media_url = _extract_cdn_url(html)

        quality_options = ["best", "1080p", "720p", "480p", "audio"]
        return VideoMetadata(
            platform=self.platform,
            title=str(title),
            uploader=uploader,
            duration=note.get("duration") or None,
            thumbnail_url=thumbnail_url,
            description=note.get("desc"),
            upload_date=upload_date,
            view_count=inter.get("viewCount") or inter.get("view_cnt"),
            like_count=inter.get("likedCount") or inter.get("like_count"),
            quality_options=quality_options,
            url=url,
            webpage_url=url,
        )

    @staticmethod
    def _title_from_html(html: str) -> str | None:
        m = re.search(r'<title[^>]*>(.*?)</title>', html, re.DOTALL)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            if title and "小红书" not in title and title != "RedNote":
                return title[:200]
        return None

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
        if quality not in ("best", "1080p", "720p", "480p", "audio"):
            quality = "best"
        resp = self._get_page(url)
        html = resp.text
        state = _fetch_json_state(html)
        meta = self._metadata_from_state(state, url, html)
        media_url = None

        # 1) From JSON state.
        note = self._extract_note_from_state(state)
        video = note.get("video", {}) if isinstance(note, dict) else {}
        if isinstance(video, dict):
            stream = video.get("stream", {}) or {}
            for codec in ("h264", "h265"):
                tracks = stream.get(codec) or []
                if tracks:
                    media_url = tracks[0].get("masterUrl") or tracks[0].get("url")
                    if media_url:
                        break
            if not media_url:
                media_url = video.get("url") or video.get("masterUrl")

        # 2) From JSON-LD.
        if not media_url:
            for m in _JSON_LD.finditer(html):
                try:
                    ld = json.loads(m.group(1))
                except json.JSONDecodeError:
                    continue
                if isinstance(ld, list):
                    ld = ld[0] if ld else {}
                if isinstance(ld, dict):
                    content_url = ld.get("contentUrl")
                    if content_url:
                        media_url = content_url
                        if not meta.title or meta.title == "rednote_video":
                            meta.title = ld.get("name") or meta.title
                        break

        # 3) From raw CDN regex.
        if not media_url:
            media_url = _extract_cdn_url(html)

        if not media_url:
            raise NoMediaFoundError(
                "Could not extract a media URL from the RedNote page. "
                "The content may be private or require login."
            )

        # Download.
        ext = "mp3" if audio_only else "mp4"
        output_dir = self._output_directory(meta.upload_date)
        filename = f"{sanitize_filename(meta.title)}_{'audio' if audio_only else quality}.{ext}"
        file_path = self._unique(output_dir / filename)

        start = time.monotonic()
        try:
            with self.session.get(media_url, stream=True, timeout=self.timeout) as r:
                if r.status_code != 200:
                    raise DownloaderError(
                        f"RedNote CDN download failed: HTTP {r.status_code}"
                    )
                total = int(r.headers.get("content-length", 0) or 0)
                written = 0
                with open(file_path, "wb") as fh:
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        written += len(chunk)
                        if progress_callback:
                            progress_callback(written, total or None, "downloading")
        except OSError as exc:
            raise DownloaderError(f"Storage error writing RedNote file: {exc}") from exc

        elapsed = time.monotonic() - start
        size = file_path.stat().st_size
        if progress_callback:
            progress_callback(size, size, "finished")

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
                    "source": "xhs-parser",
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

    def _extract_note_from_state(self, state: dict) -> dict:
        note: dict = {}
        for key in ("noteDetailMap", "note", "feed", "noteData"):
            val = state.get(key)
            if isinstance(val, dict):
                if key == "note":
                    note = val
                    break
                if key in ("noteDetailMap", "noteData"):
                    for inner in val.values():
                        if isinstance(inner, dict):
                            note = inner.get("note") or {}
                            if note:
                                break
                if key == "feed":
                    items = val.get("items") or []
                    if items and isinstance(items[0], dict):
                        note = items[0].get("note", {})
            if note:
                break
        return note or {}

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


def _extract_cdn_url(html: str) -> str | None:
    matches = _CDN_URL.findall(html)
    if matches:
        return max(matches, key=len)
    return None

