"""
Shared helpers: filename sanitisation, JSON sidecars, time formatting,
rate limiting and shell-argument helpers.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("uvd")

# Characters that are problematic in file names across Windows/Unix.
_INVALID_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WS = re.compile(r"\s+")
_TRAILING = re.compile(r"[. ]+$")
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(name: str, max_length: int = 150) -> str:
    """Return a filesystem-safe version of ``name``."""
    name = _INVALID_FS.sub("_", name or "untitled")
    name = _WS.sub(" ", name).strip()
    name = _TRAILING.sub("", name)
    name = name or "untitled"
    stem = _RESERVED
    upper = name.upper()
    if upper in stem or upper.startswith("CON.") or upper.startswith("PRN."):
        name = f"_{name}"
    if len(name) > max_length:
        name = name[:max_length].rstrip()
    return name or "untitled"


def safe_path(parts: list[str]) -> str:
    """Join path parts with sanitised components (does not create dirs)."""
    return os.path.join(*[sanitize_filename(p) for p in parts])


def ensure_dir(path: str | Path) -> Path:
    """Create directory (and parents) if missing; return Path."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_sidecar(output_path: str, data: dict[str, Any]) -> None:
    """
    Write a pretty-printed JSON sidecar file next to ``output_path``
    with the same base name and a ``.json`` extension.
    """
    sidecar = Path(output_path).with_suffix(".json")
    with open(sidecar, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
    logger.debug("Sidecar metadata written to %s", sidecar)


def format_size(num_bytes: Optional[int]) -> str:
    if num_bytes is None:
        return "unknown"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num_bytes < 1024 or unit == "TB":
            return f"{num_bytes:.1f} {unit}" if unit != "B" else f"{num_bytes} B"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def format_duration(seconds: Optional[int]) -> str:
    if not seconds:
        return "00:00"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class TokenBucket:
    """
    Simple token-bucket rate limiter.

    Thread-safe; call :meth:`acquire` before each network request when a
    global rate limit (requests/second) must be enforced.
    """

    def __init__(self, rate_per_second: float, burst: int | None = None) -> None:
        self._rate = max(rate_per_second, 0.0)
        self._capacity = burst if burst is not None else max(1, int(rate_per_second))
        self._tokens = float(self._capacity)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, tokens: float = 1.0) -> float:
        """Block until ``tokens`` are available; returns the wait time."""
        if self._rate <= 0:
            return 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(
                    self._capacity,
                    self._tokens + (now - self._last) * self._rate,
                )
                self._last = now
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return 0.0
                wait = (tokens - self._tokens) / self._rate
            if wait > 0:
                time.sleep(wait)

