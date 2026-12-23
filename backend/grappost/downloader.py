"""Dual yt-dlp + gallery-dl downloader with live progress, cancellation, and fallback."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .engines import detect_engines, subprocess_kwargs
from .router import choose_engine, detect_platform

ProgressCallback = Callable[[float, str, str, str], None]  # (percent, stage, speed, eta)

_VALID_COOKIES_BROWSERS = {"firefox", "edge", "chrome", "brave", "opera", "vivaldi", "chromium"}
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class DownloadCancelled(Exception):
    """Raised when the user cancels a download."""


@dataclass
class DownloadOutput:
    title: str
    files: list[str]
    folder: str
    engine: str
    media_count: int
    total_size: int


def _strip_ansi(s: str) -> str:
    return _ANSI_RE.sub("", s or "").strip()


def _format_speed(bps: float | None) -> str:
    if not bps or bps <= 0:
        return ""
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f}\u00A0MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f}\u00A0KB/s"
    return f"{bps:.0f}\u00A0B/s"


def _format_eta(secs: float | int | None) -> str:
    if secs is None or secs < 0:
        return ""
    s = int(secs)
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def _translate_error(raw: str, platform: str) -> str:
    msg = _strip_ansi(raw)
    low = msg.lower()
    if any(k in low for k in ("login required", "log in", "cookies", "authentication", "sign in to confirm", "nsfw", "age-restricted", "empty media response")):
        return (
            f"This {platform} post requires a signed-in session. "
            "If it is accessible to your account, configure optional browser cookies or a cookies.txt file in Settings and retry."
        )
    if "private" in low:
        return f"This {platform} post is private or inaccessible."
    if "rate-limit" in low or "429" in low or "too many requests" in low:
        return f"{platform} temporarily rate-limited requests. Wait a minute and retry."
    if "video unavailable" in low or "not available" in low or "404" in low:
        return "This post or video was removed, restricted, or could not be found."
    if "no video" in low or "no suitable" in low:
        return "No downloadable video stream was found in this post. Try 'All post media' mode for photos or carousels."
    return msg[:420] if msg else "Download failed."


def _apply_ytdlp_cookies(ydl_opts: dict[str, Any], settings: dict[str, Any]) -> None:
    mode = str(settings.get("cookies_mode") or "none").lower()
    if mode == "file":
        cf = str(settings.get("cookies_file") or "").strip()
        if cf and Path(cf).is_file():
            ydl_opts["cookiefile"] = cf
    elif mode == "browser":
        br = str(settings.get("cookies_browser") or "").strip().lower()
        if br in _VALID_COOKIES_BROWSERS:
            ydl_opts["cookiesfrombrowser"] = (br,)


def _gallery_dl_cookie_args(settings: dict[str, Any]) -> list[str]:
    mode = str(settings.get("cookies_mode") or "none").lower()
    if mode == "file":
        cf = str(settings.get("cookies_file") or "").strip()
        if cf and Path(cf).is_file():
            return ["--cookies", cf]
    elif mode == "browser":
        br = str(settings.get("cookies_browser") or "").strip().lower()
        if br in _VALID_COOKIES_BROWSERS:
            return ["--cookies-from-browser", br]
    return []


def _parse_clip_time(raw: Any) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    parts = s.split(":")
    try:
        if len(parts) == 1:
            return max(0.0, float(parts[0]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
    except ValueError:
        pass
    return None


def _vtt_srt_to_clean_txt(sub_path: Path) -> Path:
    raw = sub_path.read_text(encoding="utf-8", errors="replace")
    tag_re = re.compile(r"<[^>]+>")
    ts_re = re.compile(r"\d{1,2}:\d{2}:\d{2}[.,]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[.,]\d{3}")
    lines_out: list[str] = []
    last_clean = ""
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:") or s.isdigit():
            continue
        if ts_re.search(s):
            continue
        clean = tag_re.sub("", s).replace("&nbsp;", " ").replace("&amp;", "&").strip()
        if not clean or clean == last_clean:
            continue
        lines_out.append(clean)
        last_clean = clean
    out_txt = sub_path.with_suffix(".txt")
    out_txt.write_text("\n".join(lines_out), encoding="utf-8")
    return out_txt


def _target_folder(base_dir: Path, platform: str, settings: dict[str, Any]) -> Path:
    if settings.get("platform_subfolders", True):
        sub = {
            "youtube": "YouTube",
            "instagram": "Instagram",
            "twitter": "Twitter-X",
            "tiktok": "TikTok",
            "reddit": "Reddit",
            "facebook": "Facebook",
            "threads": "Threads",
            "pinterest": "Pinterest",
            "twitch": "Twitch",
            "soundcloud": "SoundCloud",
            "bilibili": "Bilibili",
            "vimeo": "Vimeo",
            "dailymotion": "Dailymotion",
            "bluesky": "Bluesky",
            "tumblr": "Tumblr",
            "imgur": "Imgur",
            "pixiv": "Pixiv",
        }.get(platform, "Other")
        out = base_dir / sub
    else:
        out = base_dir
    out.mkdir(parents=True, exist_ok=True)
    return out


def _probe_with_gallery_dl(url: str, settings: dict[str, Any]) -> dict[str, Any]:
    cmd = [sys.executable, "-m", "gallery_dl", "-j", "--no-download"] + _gallery_dl_cookie_args(settings) + ["--", url]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, **subprocess_kwargs())
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(res.stderr or res.stdout or "gallery-dl probe failed.")
    data = json.loads(res.stdout)
    items: list[dict[str, Any]] = []
    title = ""
    uploader = ""
    thumb = None
    for entry in data:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        code, payload = entry[0], entry[1]
        if code == 2 and isinstance(payload, dict):  # directory / post metadata
            title = title or str(payload.get("description") or payload.get("content") or payload.get("fullname") or "")
            uploader = uploader or str(payload.get("username") or payload.get("author", {}).get("name") if isinstance(payload.get("author"), dict) else payload.get("author") or "")
        elif code == 3 and isinstance(payload, str):  # media URL
            meta = entry[2] if len(entry) > 2 and isinstance(entry[2], dict) else {}
            items.append({"url": payload, "meta": meta})
            if not thumb:
                ext = str(meta.get("extension") or "").lower()
                if ext in ("jpg", "jpeg", "png", "webp"):
                    thumb = payload
            title = title or str(meta.get("description") or meta.get("content") or meta.get("filename") or "")
            uploader = uploader or str(meta.get("username") or (meta.get("author", {}).get("name") if isinstance(meta.get("author"), dict) else "") or "")
    pinfo = detect_platform(url)
    clean_title = (title.strip().splitlines()[0][:140] if title.strip() else f"{pinfo['label']} post")
    return {
        "url": url,
        "platform": pinfo["platform"],
        "platform_label": pinfo["label"],
        "title": clean_title,
        "uploader": uploader,
        "duration": None,
        "thumbnail": thumb,
        "is_playlist": False,
        "entry_count": len(items),
        "media_type": "carousel" if len(items) > 1 else "post",
        "recommended_mode": "post",
        "resolutions": ["best"],
        "engine_hint": "gallery-dl",
    }


def probe_url(url: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Inspect metadata and available formats without downloading."""
    import yt_dlp  # type: ignore

    pinfo = detect_platform(url)
    eng = detect_engines()

    # For Instagram photo posts / stories prefer gallery-dl probe first
    if pinfo["platform"] == "instagram" and (pinfo["is_post"] or pinfo["is_story"]):
        try:
            return _probe_with_gallery_dl(url, settings)
        except Exception:
            pass

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "socket_timeout": 20,
    }
    if eng["ffmpeg_path"]:
        ydl_opts["ffmpeg_location"] = eng["ffmpeg_path"]
    _apply_ytdlp_cookies(ydl_opts, settings)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            raise RuntimeError("No metadata returned.")

        is_playlist = info.get("_type") == "playlist"
        entries = list(info.get("entries") or []) if is_playlist else []
        heights: set[int] = set()
        for fmt in info.get("formats") or []:
            h = fmt.get("height")
            if isinstance(h, int) and h >= 144:
                heights.add(h)

        resolutions = ["best"] + [str(h) for h in sorted(heights, reverse=True) if h in (2160, 1440, 1080, 720, 480, 360, 240, 144)] + ["worst"]
        thumb = info.get("thumbnail")
        if not thumb and info.get("thumbnails"):
            thumb = info["thumbnails"][-1].get("url")

        return {
            "url": url,
            "platform": pinfo["platform"],
            "platform_label": pinfo["label"],
            "title": str(info.get("title") or f"{pinfo['label']} media"),
            "uploader": str(info.get("uploader") or info.get("channel") or info.get("creator") or ""),
            "duration": info.get("duration"),
            "thumbnail": thumb,
            "is_playlist": is_playlist,
            "entry_count": len(entries) if is_playlist else 1,
            "media_type": "playlist" if is_playlist else "video",
            "recommended_mode": "video",
            "resolutions": resolutions if len(resolutions) > 2 else ["best", "2160", "1440", "1080", "720", "480", "360", "240", "144", "worst"],
            "engine_hint": "yt-dlp",
        }
    except Exception as exc:
        err_text = str(exc)
        # Auto-fallback to gallery-dl for photo tweets / IG image posts
        if pinfo["platform"] in ("instagram", "twitter", "other") and eng["gallery_dl"]:
            try:
                return _probe_with_gallery_dl(url, settings)
            except Exception:
                pass
        raise RuntimeError(_translate_error(err_text, pinfo["label"])) from exc


def _build_format_selector(quality: str, container: str) -> str:
    q = (quality or "best").lower()
    if q in ("worst", "lowest"):
        if container == "mp4":
            return "wv*[ext=mp4]+wa[ext=m4a]/wv*+wa/w[ext=mp4]/w/worst"
        if container == "webm":
            return "wv*[ext=webm]+wa[ext=webm]/wv*+wa/w/worst"
        return "wv*+wa/w/worst"
    if q.isdigit():
        cap = f"[height<={q}]"
        if container == "mp4":
            return f"bv*{cap}[ext=mp4]+ba[ext=m4a]/bv*{cap}+ba/b{cap}[ext=mp4]/b{cap}/wv*[ext=mp4]+wa[ext=m4a]/wv*+wa/w/best"
        if container == "webm":
            return f"bv*{cap}[ext=webm]+ba[ext=webm]/bv*{cap}+ba/b{cap}/wv*[ext=webm]+wa[ext=webm]/wv*+wa/w/best"
        return f"bv*{cap}+ba/b{cap}/wv*+wa/w/best"
    if container == "mp4":
        return "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/b/best"
    if container == "webm":
        return "bv*[ext=webm]+ba[ext=webm]/bv*+ba/b/best"
    return "bv*+ba/b/best"


def download_with_ytdlp(
    url: str,
    out_dir: Path,
    options: dict[str, Any],
    settings: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> DownloadOutput:
    import yt_dlp  # type: ignore

    eng = detect_engines()
    pinfo = detect_platform(url)
    target_dir = _target_folder(out_dir, pinfo["platform"], settings)

    mode = str(options.get("mode") or "video").lower()
    quality = str(options.get("quality") or "best").lower()
    container = str(options.get("container") or "mp4").lower()
    if container not in ("mp4", "mkv", "webm"):
        container = "mp4"
    audio_format = str(options.get("audio_format") or "mp3").lower()
    if audio_format not in ("mp3", "m4a", "flac", "wav", "opus"):
        audio_format = "mp3"
    subtitles = bool(options.get("subtitles", False))
    embed_metadata = bool(options.get("embed_metadata", True))
    allow_playlist = bool(options.get("allow_playlist", False))
    playlist_range = str(options.get("playlist_range") or "").strip()
    clip_start = _parse_clip_time(options.get("clip_start"))
    clip_end = _parse_clip_time(options.get("clip_end"))
    transcript_format = str(options.get("transcript_format") or "txt").lower()
    transcript_lang = str(options.get("transcript_lang") or "auto").lower()

    collected_files: list[str] = []
    seen_files: set[str] = set()

    def _record_file(path_str: str | None) -> None:
        if not path_str:
            return
        p = Path(path_str)
        if p.is_file():
            resolved = str(p.resolve())
            if resolved not in seen_files:
                seen_files.add(resolved)
                collected_files.append(resolved)

    def _progress_hook(d: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total > 0 else 0.0
            speed = _format_speed(d.get("speed"))
            eta = _format_eta(d.get("eta"))
            progress_cb(min(98.0, pct), "Downloading", speed, eta)
        elif status == "finished":
            _record_file(d.get("filename"))
            progress_cb(98.0, "Processing", "", "")

    def _pp_hook(d: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        if d.get("status") == "finished":
            info = d.get("info_dict") or {}
            _record_file(info.get("filepath"))

    outtmpl = str(target_dir / ("%(playlist_title)s/%(playlist_index)02d - %(title).120s [%(id)s].%(ext)s" if allow_playlist else "%(title).140s [%(id)s].%(ext)s"))
    postprocessors: list[dict[str, Any]] = []

    if mode == "transcript":
        langs = ["en.*", "id.*", "en", "id"] if transcript_lang == "auto" else (["all"] if transcript_lang == "all" else [f"{transcript_lang}.*", transcript_lang])
        ydl_opts_tr: dict[str, Any] = {
            "outtmpl": outtmpl,
            "noplaylist": not allow_playlist,
            "quiet": True,
            "no_warnings": True,
            "windowsfilenames": True,
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": langs,
            "subtitlesformat": "srt/vtt/best",
        }
        if allow_playlist and playlist_range:
            ydl_opts_tr["playlist_items"] = playlist_range
        _apply_ytdlp_cookies(ydl_opts_tr, settings)
        progress_cb(10.0, "Fetching transcript/subtitles", "", "")
        before = set(target_dir.rglob("*"))
        with yt_dlp.YoutubeDL(ydl_opts_tr) as ydl:
            info = ydl.extract_info(url, download=True)
        after = set(target_dir.rglob("*"))
        new_subs = sorted([p for p in (after - before) if p.is_file() and p.suffix.lower() in (".srt", ".vtt")])
        if not new_subs and info and info.get("id"):
            vid_id = str(info["id"])
            new_subs = sorted([p for p in target_dir.rglob("*") if p.is_file() and vid_id in p.name and p.suffix.lower() in (".srt", ".vtt")])
        if not new_subs:
            raise RuntimeError("No subtitles or auto-captions were found for this video.")
        saved: list[str] = []
        for sp in new_subs:
            if transcript_format in ("txt", "both"):
                txt_p = _vtt_srt_to_clean_txt(sp)
                saved.append(str(txt_p.resolve()))
            if transcript_format in ("srt", "both"):
                saved.append(str(sp.resolve()))
            elif transcript_format == "txt":
                try:
                    sp.unlink(missing_ok=True)
                except Exception:
                    pass
        title = str((info or {}).get("title") or f"{pinfo['label']} transcript")
        total_size = sum(Path(f).stat().st_size for f in saved if Path(f).is_file())
        progress_cb(100.0, "Done", "", "")
        return DownloadOutput(title=title, files=saved, folder=str(Path(saved[0]).parent.resolve()), engine="yt-dlp", media_count=len(saved), total_size=total_size)

    if mode == "audio":
        fmt_sel = "bestaudio/best"
        postprocessors.append({
            "key": "FFmpegExtractAudio",
            "preferredcodec": audio_format,
            "preferredquality": "320" if audio_format == "mp3" else "0",
        })
    else:
        fmt_sel = _build_format_selector(quality, container)

    if embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

    if subtitles and mode != "audio":
        postprocessors.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})

    ydl_opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "format": fmt_sel,
        "noplaylist": not allow_playlist,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        "continuedl": True,
        "retries": 3,
        "fragment_retries": 3,
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_pp_hook],
        "postprocessors": postprocessors,
    }
    if allow_playlist and playlist_range:
        ydl_opts["playlist_items"] = playlist_range
    if clip_start is not None or clip_end is not None:
        from yt_dlp.utils import download_range_func  # type: ignore

        s = clip_start if clip_start is not None else 0.0
        e = clip_end if clip_end is not None else float("inf")
        ydl_opts["download_ranges"] = download_range_func(None, [(s, e)])
        ydl_opts["force_keyframes_at_cuts"] = True
    if eng["ffmpeg_path"]:
        ydl_opts["ffmpeg_location"] = eng["ffmpeg_path"]
    if mode != "audio":
        ydl_opts["merge_output_format"] = container
    if subtitles and mode != "audio":
        ydl_opts.update({
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["en.*", "id.*"],
        })
    _apply_ytdlp_cookies(ydl_opts, settings)

    progress_cb(2.0, "Resolving media", "", "")
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)

    title = str((info or {}).get("title") or f"{pinfo['label']} download")
    if info:
        if info.get("_type") == "playlist":
            for entry in info.get("entries") or []:
                if not entry:
                    continue
                for rd in entry.get("requested_downloads") or []:
                    _record_file(rd.get("filepath"))
        else:
            for rd in info.get("requested_downloads") or []:
                _record_file(rd.get("filepath"))
            _record_file(info.get("_filename"))

    # If FFmpeg remux/extract renamed the file, filter out intermediate files that no longer exist
    final_files = [f for f in collected_files if Path(f).is_file()]
    if not final_files:
        # Fallback: pick files modified inside target_dir is avoided for concurrency safety
        raise RuntimeError("yt-dlp finished without reporting any saved files.")

    # Prefer final merged/converted outputs over intermediate unmerged stems if both exist
    total_size = sum(Path(f).stat().st_size for f in final_files if Path(f).is_file())
    folder = str(Path(final_files[0]).parent.resolve())
    progress_cb(100.0, "Done", "", "")
    return DownloadOutput(
        title=title,
        files=final_files,
        folder=folder,
        engine="yt-dlp",
        media_count=len(final_files),
        total_size=total_size,
    )


def download_with_gallery_dl(
    url: str,
    out_dir: Path,
    options: dict[str, Any],
    settings: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> DownloadOutput:
    pinfo = detect_platform(url)
    target_dir = _target_folder(out_dir, pinfo["platform"], settings)

    cmd = [
        sys.executable,
        "-m",
        "gallery_dl",
        "-d",
        str(target_dir),
    ] + _gallery_dl_cookie_args(settings) + ["--", url]

    progress_cb(5.0, "Fetching post media", "", "")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **subprocess_kwargs(),
    )

    stderr_lines: list[str] = []

    def _drain_err() -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            if line.strip():
                stderr_lines.append(line.strip())

    t = threading.Thread(target=_drain_err, daemon=True)
    t.start()

    saved_files: list[str] = []
    seen: set[str] = set()
    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise DownloadCancelled("Download cancelled.")
                line = raw_line.strip()
                if not line:
                    continue
                # gallery-dl prefixes already-existing skipped files with "# "
                clean_path = line[2:].strip() if line.startswith("# ") else line
                candidate = Path(clean_path)
                if candidate.is_file():
                    res_str = str(candidate.resolve())
                    if res_str not in seen:
                        seen.add(res_str)
                        saved_files.append(res_str)
                        progress_cb(min(92.0, 15.0 + len(saved_files) * 10.0), f"Saved {len(saved_files)} item(s)", "", "")
        ret = proc.wait()
        t.join(timeout=3)
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        if ret != 0 and not saved_files:
            err_msg = "\n".join(stderr_lines[-8:]) or f"gallery-dl exited with code {ret}."
            raise RuntimeError(err_msg)
    finally:
        if proc.poll() is None:
            proc.terminate()

    if not saved_files:
        raise RuntimeError("No media files were saved from this post. It may require login cookies in Settings.")

    total_size = sum(Path(f).stat().st_size for f in saved_files if Path(f).is_file())
    folder = str(Path(saved_files[0]).parent.resolve())
    title = options.get("title") or Path(saved_files[0]).stem
    progress_cb(100.0, "Done", "", "")
    return DownloadOutput(
        title=str(title),
        files=saved_files,
        folder=folder,
        engine="gallery-dl",
        media_count=len(saved_files),
        total_size=total_size,
    )


def execute_download(
    url: str,
    out_dir: Path,
    options: dict[str, Any],
    settings: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> DownloadOutput:
    """Route download to the best engine with automatic photo/carousel fallback."""
    pinfo = detect_platform(url)
    eng = detect_engines()
    mode = str(options.get("mode") or "video").lower()
    primary = choose_engine(url, mode)

    try:
        if primary == "gallery-dl":
            if not eng["gallery_dl"]:
                return download_with_ytdlp(url, out_dir, options, settings, progress_cb, cancel_event)
            try:
                return download_with_gallery_dl(url, out_dir, options, settings, progress_cb, cancel_event)
            except DownloadCancelled:
                raise
            except Exception as g_exc:
                # Try yt-dlp as fallback if user wanted video or IG reel
                if eng["ytdlp"] and mode in ("video", "audio"):
                    progress_cb(8.0, "Trying yt-dlp fallback", "", "")
                    return download_with_ytdlp(url, out_dir, options, settings, progress_cb, cancel_event)
                raise RuntimeError(_translate_error(str(g_exc), pinfo["label"])) from g_exc
        else:
            try:
                return download_with_ytdlp(url, out_dir, options, settings, progress_cb, cancel_event)
            except DownloadCancelled:
                raise
            except Exception as y_exc:
                raw_err = str(y_exc).lower()
                # If tweet/IG post contains only photos (no video stream), automatically switch to gallery-dl
                no_video = any(k in raw_err for k in ("no video", "there is no video", "unsupported url", "no suitable"))
                if eng["gallery_dl"] and no_video and mode != "transcript" and pinfo["platform"] in ("twitter", "instagram", "tiktok", "reddit", "threads", "pinterest", "bluesky", "tumblr", "imgur", "other"):
                    progress_cb(10.0, "Photo post detected, fetching with gallery-dl", "", "")
                    return download_with_gallery_dl(url, out_dir, options, settings, progress_cb, cancel_event)
                raise RuntimeError(_translate_error(str(y_exc), pinfo["label"])) from y_exc
    except DownloadCancelled:
        raise
