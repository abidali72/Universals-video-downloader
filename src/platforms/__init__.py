"""
Platform downloader registry.

Importing this package registers every supported platform. The
``get_downloader`` factory returns the correct downloader class for a
platform name and is used by the :class:`DownloadManager`.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from ..base import BaseDownloader
from ..exceptions import UnsupportedPlatformError

logger = logging.getLogger("uvd")

#: Registered downloader classes, keyed by canonical platform name.
_REGISTRY: dict[str, type[BaseDownloader]] = {}

# Keep module-level reference so imports below are always executed.
_registered_platforms = [
    "youtube",
    "tiktok",
    "instagram",
    "rednote",
    "facebook",
    "snapchat",
]


def register(cls: type[BaseDownloader]) -> type[BaseDownloader]:
    """Decorator to add a downloader class to the registry."""
    name = getattr(cls, "platform", None)
    if not name:
        raise ValueError(f"Downloader {cls.__name__} must define a 'platform' attribute")
    _REGISTRY[name] = cls
    logger.debug("Registered platform downloader: %s", name)
    return cls


def get_downloader(platform: str, **kwargs: Any) -> BaseDownloader:
    """Return a configured instance of the downloader for ``platform``."""
    cls = _REGISTRY.get(platform)
    if cls is None:
        raise UnsupportedPlatformError(
            f"Unsupported platform: {platform}",
            platform=platform,
        )
    return cls(**kwargs)


def available_platforms() -> list[str]:
    """List of registered platform names (in registration order)."""
    return [p for p in _registered_platforms if p in _REGISTRY]


def _lazy_imports() -> None:
    """Import platform modules so decorators populate the registry."""
    # Import order matches the canonical platform ordering.
    from . import youtube  # noqa: F401
    from . import tiktok  # noqa: F401
    from . import instagram  # noqa: F401
    from . import rednote  # noqa: F401
    from . import facebook  # noqa: F401
    from . import snapchat  # noqa: F401


_lazy_imports()

