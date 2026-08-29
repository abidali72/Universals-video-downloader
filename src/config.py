"""
Configuration loading & validation.

Loads ``config.yaml`` from the project root (or ``UVD_CONFIG`` env var),
then applies environment-variable overrides (``UVD_*``) on top.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

try:
    from pydantic import BaseModel, Field, ValidationError
except Exception:  # pragma: no cover - pydantic is a hard dep anyway
    from dataclasses import dataclass as _dc

    def BaseModel():  # type: ignore[misc]
        raise RuntimeError("pydantic is required")

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"

#: Default configuration used when config.yaml is missing or partial.
DEFAULTS: dict[str, Any] = {
    "output_dir": "./downloads",
    "max_concurrent_downloads": 3,
    "timeout": 300,
    "max_retries": 3,
    "rate_limit": 10,
    "allowed_qualities": [
        "best", "4320p", "2160p", "1440p", "1080p", "720p", "480p", "360p", "144p", "audio",
    ],
    "audio_quality": "192",  # default MP3 bitrate (kbps) for audio-only downloads
    "cookies_path": "./cookies",
    "log_level": "INFO",
    "max_file_size": 1073741824,
    "concurrent_fragment_downloads": 4,
    "redis_url": os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    "platforms": {
        "youtube": {"enabled": True, "default_quality": "1080p"},
        "tiktok": {"enabled": True, "remove_watermark": True},
        "instagram": {"enabled": True, "download_stories": True},
        "rednote": {"enabled": True, "proxy": None},
        "facebook": {"enabled": True, "cookies_required": True},
        "snapchat": {"enabled": True, "public_only": True},
    },
}


class PlatformConfig(BaseModel):
    enabled: bool = True
    default_quality: str = "best"
    remove_watermark: bool = True
    download_stories: bool = True
    proxy: str | None = None
    cookies_required: bool = False
    public_only: bool = True


class Settings(BaseModel):
    output_dir: str = "./downloads"
    max_concurrent_downloads: int = 3
    timeout: int = 300
    max_retries: int = 3
    rate_limit: int = 10
    allowed_qualities: list[str] = [
        "best", "4320p", "2160p", "1440p", "1080p", "720p", "480p", "360p", "audio",
    ]
    audio_quality: str = "192"  # default MP3 bitrate (kbps)
    cookies_path: str = "./cookies"
    log_level: str = "INFO"
    max_file_size: int = 1073741824
    concurrent_fragment_downloads: int = 4
    redis_url: str = "redis://localhost:6379/0"
    platforms: dict[str, PlatformConfig] = Field(default_factory=dict)


def _merge(default: dict, override: dict) -> dict:
    """Deep-merge ``override`` onto ``default``."""
    result = dict(default)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data if isinstance(data, dict) else {}


def _env_overrides() -> dict:
    """Map ``UVD_*`` env vars onto config keys."""
    prefix = "UVD_"
    env_map = {
        "UVD_OUTPUT_DIR": ("output_dir",),
        "UVD_MAX_CONCURRENT_DOWNLOADS": ("max_concurrent_downloads",),
        "UVD_TIMEOUT": ("timeout",),
        "UVD_MAX_RETRIES": ("max_retries",),
        "UVD_RATE_LIMIT": ("rate_limit",),
        "UVD_AUDIO_QUALITY": ("audio_quality",),
        "UVD_COOKIES_PATH": ("cookies_path",),
        "UVD_LOG_LEVEL": ("log_level",),
        "UVD_MAX_FILE_SIZE": ("max_file_size",),
        "UVD_CONCURRENT_FRAGMENTS": ("concurrent_fragment_downloads",),
        "UVD_REDIS_URL": ("redis_url",),
    }
    result: dict = {}
    for env_key, keys in env_map.items():
        if env_key in os.environ:
            target = result
            for k in keys[:-1]:
                target = target.setdefault(k, {})
            value: Any = os.environ[env_key]
            if keys[-1] in ("max_concurrent_downloads", "timeout",
                            "max_retries", "rate_limit", "max_file_size",
                            "concurrent_fragment_downloads"):
                value = int(value)
            target[keys[-1]] = value
    return result


def load_settings(config_path: str | Path | None = None) -> Settings:
    """Load, merge and validate configuration."""
    path = Path(config_path) if config_path else None
    if path is None:
        path = Path(os.getenv("UVD_CONFIG", DEFAULT_CONFIG_PATH))
    raw = _load_yaml(path)
    merged = _merge(_merge(DEFAULTS, raw), _env_overrides())
    # YAML may parse numeric bitrates as int (e.g. ``audio_quality: 192``).
    if merged.get("audio_quality") is not None:
        merged["audio_quality"] = str(merged["audio_quality"])
    # Ensure every platform has a PlatformConfig.
    platforms = {
        name: merged["platforms"].get(name, {}) for name in DEFAULTS["platforms"]
    }
    merged["platforms"] = platforms
    return Settings(**merged)


def get_settings() -> Settings:
    """Cached settings accessor."""
    global _CACHED
    if _CACHED is None:
        _CACHED = load_settings()
    return _CACHED


_CACHED: Settings | None = None

