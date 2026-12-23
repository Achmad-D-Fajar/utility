"""Local engine discovery for PostGrab."""

from __future__ import annotations

import functools
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_BROWSER_PATHS = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def subprocess_kwargs() -> dict[str, Any]:
    """Suppress console windows when spawning helper tools on Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _first_existing(paths: list[Path]) -> str | None:
    for p in paths:
        if p.is_file():
            return str(p)
    return None


@functools.lru_cache(maxsize=1)
def detect_engines() -> dict[str, Any]:
    ytdlp_ok = False
    ytdlp_ver = None
    try:
        import yt_dlp  # type: ignore

        ytdlp_ok = True
        ytdlp_ver = getattr(yt_dlp.version, "__version__", "installed")
    except Exception:
        pass

    gallery_dl_ok = False
    gallery_dl_ver = None
    try:
        import gallery_dl  # type: ignore

        gallery_dl_ok = True
        gallery_dl_ver = getattr(gallery_dl.version, "__version__", "installed")
    except Exception:
        pass

    ffmpeg_path = None
    ffmpeg_source = None
    local_bin = PROJECT_ROOT / "bin" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    if local_bin.is_file():
        ffmpeg_path = str(local_bin)
        ffmpeg_source = "local ./bin"
    else:
        try:
            import imageio_ffmpeg  # type: ignore

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                ffmpeg_path = str(exe)
                ffmpeg_source = "imageio-ffmpeg"
        except Exception:
            pass
    if not ffmpeg_path:
        found = shutil.which("ffmpeg")
        if found:
            ffmpeg_path = found
            ffmpeg_source = "PATH"

    node_path = shutil.which("node")
    browser_path = _first_existing(_BROWSER_PATHS)
    browser_name = None
    if browser_path:
        browser_name = "Microsoft Edge" if "msedge" in browser_path.lower() else "Google Chrome"

    has_tk = False
    try:
        import tkinter  # noqa: F401

        has_tk = True
    except Exception:
        pass

    return {
        "ytdlp": ytdlp_ok,
        "ytdlp_version": ytdlp_ver,
        "gallery_dl": gallery_dl_ok,
        "gallery_dl_version": gallery_dl_ver,
        "ffmpeg_path": ffmpeg_path,
        "ffmpeg_source": ffmpeg_source,
        "node_path": node_path,
        "browser_path": browser_path,
        "browser_name": browser_name,
        "tkinter": has_tk,
    }


def engines_summary() -> list[dict[str, Any]]:
    e = detect_engines()
    return [
        {
            "id": "yt-dlp",
            "name": "yt-dlp",
            "role": "YouTube, Reels, video tweets, playlists, audio extraction",
            "available": bool(e["ytdlp"]),
            "detail": f"v{e['ytdlp_version']}" if e["ytdlp"] else "Not installed",
        },
        {
            "id": "gallery-dl",
            "name": "gallery-dl",
            "role": "Instagram posts, carousels, photo tweets, galleries",
            "available": bool(e["gallery_dl"]),
            "detail": f"v{e['gallery_dl_version']}" if e["gallery_dl"] else "Not installed",
        },
        {
            "id": "ffmpeg",
            "name": "FFmpeg",
            "role": "Video/audio muxing, MP3/FLAC/M4A conversion, metadata embedding",
            "available": bool(e["ffmpeg_path"]),
            "detail": e["ffmpeg_source"] or "Not found",
        },
        {
            "id": "node",
            "name": "Node.js",
            "role": "YouTube JS signature runtime support",
            "available": bool(e["node_path"]),
            "detail": Path(e["node_path"]).name if e["node_path"] else "Optional",
        },
    ]
