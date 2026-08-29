"""
Universal Video Downloader
==========================
A modular, multi-platform video downloader supporting:
YouTube, TikTok, Instagram, RedNote (Xiaohongshu), Facebook and Snapchat.

Exposes the primary public API for programmatic use.
"""

from .models import VideoMetadata, DownloadResult, CollectionResult
from .exceptions import (
    DownloaderError,
    InvalidURLError,
    UnsupportedPlatformError,
    AuthenticationError,
    ContentNotFoundError,
    PrivateContentError,
    AgeRestrictedError,
    NetworkTimeoutError,
    RateLimitError,
    StorageError,
    MetadataExtractionError,
)
from .router import URLRouter
from .manager import DownloadManager

__version__ = "1.0.0"

__all__ = [
    "VideoMetadata",
    "DownloadResult",
    "CollectionResult",
    "DownloaderError",
    "InvalidURLError",
    "UnsupportedPlatformError",
    "AuthenticationError",
    "ContentNotFoundError",
    "PrivateContentError",
    "AgeRestrictedError",
    "NetworkTimeoutError",
    "RateLimitError",
    "StorageError",
    "MetadataExtractionError",
    "URLRouter",
    "DownloadManager",
    "__version__",
]

