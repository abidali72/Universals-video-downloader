"""
Data structures shared across the whole downloader system.

:class:`VideoMetadata`  — normalised metadata for any platform.
:class:`DownloadResult` — outcome of a single download operation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Optional


@dataclass
class VideoMetadata:
    """Normalised metadata describing a piece of media on any platform."""

    platform: str
    title: str
    uploader: Optional[str] = None
    artist: Optional[str] = None  # e.g. YouTube music / official audio tracks
    duration: Optional[int] = None  # seconds
    thumbnail_url: Optional[str] = None
    description: Optional[str] = None
    upload_date: Optional[str] = None  # ISO date string YYYY-MM-DD
    view_count: Optional[int] = None
    like_count: Optional[int] = None
    quality_options: list[str] = field(default_factory=list)
    subtitles: dict[str, list[str]] = field(default_factory=dict)
    url: Optional[str] = None
    webpage_url: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        """Serialisable dictionary (JSON-friendly)."""
        data = asdict(self)
        # Normalise any remaining non-JSON types.
        for key, value in list(data.items()):
            if isinstance(value, datetime):
                data[key] = value.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VideoMetadata":
        known = {k for k in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class DownloadResult:
    """Outcome of a single download operation."""

    success: bool
    file_path: Optional[str] = None
    filename: Optional[str] = None
    metadata: Optional[VideoMetadata] = None
    quality: Optional[str] = None
    format: Optional[str] = None  # noqa: A003  (mirrors --format semantics)
    file_size: Optional[int] = None
    download_time: Optional[float] = None  # seconds
    error_message: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if isinstance(self.metadata, VideoMetadata):
            data["metadata"] = self.metadata.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DownloadResult":
        meta = data.get("metadata")
        if isinstance(meta, dict):
            data["metadata"] = VideoMetadata.from_dict(meta)
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})  # type: ignore[attr-defined]


@dataclass
class CollectionResult:
    """Outcome of a playlist / channel (multi-video) download.

    All videos are downloaded to a temporary directory, packed into a
    single ZIP archive and the temporary files are removed.
    """

    success: bool
    archive_path: Optional[str] = None
    filename: Optional[str] = None
    file_count: int = 0
    results: list[DownloadResult] = field(default_factory=list)
    error_message: Optional[str] = None
    download_time: Optional[float] = None  # seconds
    file_size: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["results"] = [r.to_dict() for r in self.results]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CollectionResult":
        results = data.get("results") or []
        data["results"] = [
            DownloadResult.from_dict(r) if isinstance(r, dict) else r
            for r in results
        ]
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})  # type: ignore[attr-defined]

