"""
Platform URL routing.

:class:`URLRouter` detects the target platform from any URL using a set
of compiled regular-expression patterns. A manual platform override is
also supported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from .exceptions import InvalidURLError, UnsupportedPlatformError

#: (platform name, compiled regex) pairs. Order matters — first match wins.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("youtube", re.compile(
        r"(?:https?://)?(?:www\.|m\.)?"
        r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/|live/|playlist\?|"
        r"channel/|user/|c/|@)"
        r"|youtu\.be/)[\w?=&@.-]+",
        re.IGNORECASE,
    )),
    ("tiktok", re.compile(
        r"(?:https?://)?(?:www\.|m\.|vm\.|vt\.)?"
        r"tiktok\.com/[\w@./-]+",
        re.IGNORECASE,
    )),
    ("instagram", re.compile(
        r"(?:https?://)?(?:www\.)?instagram\.com/(?:p|reel|reels|tv|stories)/"
        r"[\w-]+",
        re.IGNORECASE,
    )),
    ("rednote", re.compile(
        r"(?:https?://)?(?:www\.)?"
        r"(?:xiaohongshu\.com|xhslink\.com)/[\w@./-]+",
        re.IGNORECASE,
    )),
    ("facebook", re.compile(
        r"(?:https?://)?(?:www\.|m\.|web\.|fb\.watch/)?"
        r"(?:facebook\.com/[\w./-]*(?:videos|watch|reel|live|photo|posts)?"
        r"|fb\.watch/[\w]+)",
        re.IGNORECASE,
    )),
    ("snapchat", re.compile(
        r"(?:https?://)?(?:www\.)?snapchat\.com/[\w@./-]+",
        re.IGNORECASE,
    )),
]

#: Aliases a user may pass to --platform / API override.
PLATFORM_ALIASES: dict[str, str] = {
    "youtube": "youtube",
    "yt": "youtube",
    "tiktok": "tiktok",
    "tt": "tiktok",
    "instagram": "instagram",
    "ig": "instagram",
    "insta": "instagram",
    "rednote": "rednote",
    "xiaohongshu": "rednote",
    "xhs": "rednote",
    "facebook": "facebook",
    "fb": "facebook",
    "snapchat": "snapchat",
    "snap": "snapchat",
}


@dataclass(frozen=True)
class Route:
    """Result of routing a URL to a platform."""

    platform: str
    url: str
    matched: bool
    manual: bool = False


class URLRouter:
    """Detects the platform for a given URL."""

    def __init__(self) -> None:
        self._patterns = _PATTERNS

    @staticmethod
    def _validate(url: str) -> str:
        if not url or not isinstance(url, str):
            raise InvalidURLError("Empty URL provided")
        url = url.strip()
        if not url:
            raise InvalidURLError("Empty URL provided")
        if re.search(r"\s", url):
            raise InvalidURLError(f"Invalid URL (contains whitespace): {url}")
        if not re.match(r"^https?://", url, re.IGNORECASE):
            url = "https://" + url
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            raise InvalidURLError(f"Invalid URL: {url}")
        if not re.match(r"^[\w.-]+(\.[\w.-]+)+$", parsed.netloc):
            raise InvalidURLError(f"Invalid URL host: {parsed.netloc}")
        return url

    def detect(self, url: str) -> str:
        """Return the platform name for ``url`` or raise."""
        url = self._validate(url)
        host = urlparse(url).netloc.lower().replace("www.", "")
        # Fast path on hostname before regex scanning.
        for platform, pattern in self._patterns:
            if any(alias in host for alias in _host_hints(platform)):
                if pattern.search(url):
                    return platform
        for platform, pattern in self._patterns:
            if pattern.search(url):
                return platform
        raise UnsupportedPlatformError(f"Unsupported or unrecognized URL: {url}")

    def route(self, url: str, platform_override: Optional[str] = None) -> Route:
        """
        Route ``url`` to a platform.

        :param platform_override: manual override (e.g. ``"youtube"``).
        :raises UnsupportedPlatformError: unknown platform override or
            URL that does not match any platform.
        """
        url = self._validate(url)
        if platform_override:
            platform = PLATFORM_ALIASES.get(platform_override.lower(), platform_override.lower())
            valid_platforms = {p for p, _ in _PATTERNS}
            if platform not in valid_platforms:
                raise UnsupportedPlatformError(f"Unknown platform: {platform_override}")
            return Route(platform=platform, url=url, matched=True, manual=True)
        platform = self.detect(url)
        return Route(platform=platform, url=url, matched=True, manual=False)

    @staticmethod
    def supported_platforms() -> list[str]:
        """Return the list of supported platform names."""
        return [p for p, _ in _PATTERNS]


def _host_hints(platform: str) -> list[str]:
    """Hostname fragments that strongly suggest a platform."""
    hints = {
        "youtube": ["youtube.com", "youtu.be"],
        "tiktok": ["tiktok.com"],
        "instagram": ["instagram.com"],
        "rednote": ["xiaohongshu.com", "xhslink.com"],
        "facebook": ["facebook.com", "fb.watch"],
        "snapchat": ["snapchat.com"],
    }
    return hints.get(platform, [platform])

