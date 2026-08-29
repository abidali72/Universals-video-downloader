#!/usr/bin/env python3
"""
Universal Video Downloader — CLI entry point.

Examples
--------
python downloader.py --url "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
python downloader.py --url <url> --quality 1080p
python downloader.py --url <url> --audio-only
python downloader.py --batch urls.txt --quality 720p
python downloader.py --url <url> --platform youtube        # manual override
python downloader.py --url <url> --metadata-only           # JSON metadata
python downloader.py --api --port 8000                     # run REST API
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional

# Ensure ``src`` package is importable when run from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import get_settings, load_settings  # noqa: E402
from src.manager import DownloadManager, DownloadRequest  # noqa: E402
from src.models import DownloadResult  # noqa: E402
from src.router import URLRouter  # noqa: E402
from src.utils import format_duration, format_size  # noqa: E402

logger = logging.getLogger("uvd")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="downloader.py",
        description="Universal video downloader (YouTube, TikTok, Instagram, "
                    "RedNote, Facebook, Snapchat).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="URL of the media to download")
    source.add_argument("--batch", help="Path to a file with one URL per line")
    source.add_argument("--api", action="store_true",
                        help="Run the REST API server instead of downloading")

    parser.add_argument("--platform", help="Manual platform override "
                        "(youtube|tiktok|instagram|rednote|facebook|snapchat)")
    parser.add_argument("--quality", default=None,
                        choices=["best", "8k", "4k", "1080p", "720p", "480p", "audio"],
                        help="Quality selection (default from config)")
    parser.add_argument("--audio-only", action="store_true",
                        help="Extract audio-only (MP3)")
    parser.add_argument("--audio-quality", default=None,
                        choices=["64", "96", "128", "192", "256", "320"],
                        help="MP3 bitrate in kbps for audio-only downloads "
                             "(default 192)")
    parser.add_argument("--subtitles", action="store_true",
                        help="Download subtitles (YouTube / Facebook)")
    parser.add_argument("--thumbnail", action="store_true",
                        help="Also download the video thumbnail image (.jpg)")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default from config.yaml)")
    parser.add_argument("--cookies", default=None,
                        help="Path to a Netscape-format cookies.txt file")
    parser.add_argument("--metadata-only", action="store_true",
                        help="Only extract and print metadata (no download)")
    parser.add_argument("--config", default=None,
                        help="Path to an alternate config.yaml")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Verbose logging")
    parser.add_argument("--port", type=int, default=8000,
                        help="Port for the REST API (with --api)")
    return parser


def _setup_logging(verbose: bool, level: Optional[str] = None) -> None:
    chosen = level or ("DEBUG" if verbose else "INFO")
    logging.basicConfig(
        level=getattr(logging, chosen.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # Windows consoles use cp1252 by default; reconfigure to UTF-8 so the
    # Unicode glyphs used in result output cannot raise UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _progress_callback(downloaded: int, total: Optional[int], status: str) -> None:
    """Simple progress printer used when running in a TTY."""
    if status == "finished":
        print(f"\r  - finished ({format_size(downloaded)})".ljust(80))
    elif total:
        pct = min(100.0, downloaded / total * 100.0)
        bar = "#" * int(pct // 4) + "." * (25 - int(pct // 4))
        print(f"\r  {bar} {pct:5.1f}%  {format_size(downloaded)}/{format_size(total)}", end="")
    else:
        print(f"\r  downloading... {format_size(downloaded)}", end="")


def _print_result(result: DownloadResult, index: Optional[int] = None) -> None:
    prefix = f"[{index}] " if index is not None else ""
    if result.success:
        print(f"{prefix}✓ Downloaded: {result.file_path}")
        print(f"{prefix}  Size: {format_size(result.file_size)} | "
              f"Quality: {result.quality} | Format: {result.format} | "
              f"Time: {result.download_time:.1f}s")
        if result.metadata:
            print(f"{prefix}  Title: {result.metadata.title}")
            print(f"{prefix}  Uploader: {result.metadata.uploader}")
            print(f"{prefix}  Duration: {format_duration(result.metadata.duration)}")
    else:
        print(f"{prefix}✗ Failed: {result.error_message}", file=sys.stderr)


def _print_metadata(result: DownloadResult) -> None:
    if result.success and result.metadata:
        print(json.dumps(result.metadata.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"error": result.error_message}, ensure_ascii=False, indent=2))


def _read_urls(batch_file: str) -> list[str]:
    path = Path(batch_file)
    if not path.exists():
        print(f"Batch file not found: {batch_file}", file=sys.stderr)
        sys.exit(2)
    urls = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    settings = load_settings(args.config) if args.config else get_settings()
    _setup_logging(args.verbose, settings.log_level)

    # -- API mode ---------------------------------------------------------
    if args.api:
        from src.api.server import main as api_main

        print(f"Starting REST API on http://0.0.0.0:{args.port}")
        import os

        os.environ["UVD_API_PORT"] = str(args.port)
        api_main()
        return 0

    # -- Download mode ----------------------------------------------------
    manager = DownloadManager(settings)

    if args.batch:
        urls = _read_urls(args.batch)
        if not urls:
            print("No URLs found in batch file.", file=sys.stderr)
            return 2
        print(f"Batch download: {len(urls)} URLs "
              f"(concurrency={settings.max_concurrent_downloads})")
        requests = [
            DownloadRequest(
                url=u,
                quality=args.quality,
                audio_only=args.audio_only,
                audio_quality=args.audio_quality,
                download_thumbnail=args.thumbnail,
                subtitles=args.subtitles,
                platform=args.platform,
                cookies=args.cookies,
                metadata_only=args.metadata_only,
            )
            for u in urls
        ]
        results = manager.download_batch(requests, progress_callback=_progress_callback)
        ok = sum(1 for r in results if r.success)
        for i, result in enumerate(results, 1):
            if args.metadata_only:
                _print_metadata(result)
            else:
                _print_result(result, i)
        print(f"\nDone: {ok}/{len(results)} succeeded.")
        return 0 if ok == len(results) else 1

    # -- Single URL -------------------------------------------------------
    request = DownloadRequest(
        url=args.url,
        quality=args.quality,
        audio_only=args.audio_only,
        audio_quality=args.audio_quality,
        download_thumbnail=args.thumbnail,
        subtitles=args.subtitles,
        platform=args.platform,
        cookies=args.cookies,
        metadata_only=args.metadata_only,
    )
    if args.metadata_only:
        result = manager.download_single(request)
        _print_metadata(result)
        return 0 if result.success else 1

    result = manager.download_single(request, progress_callback=_progress_callback)
    _print_result(result)
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())

