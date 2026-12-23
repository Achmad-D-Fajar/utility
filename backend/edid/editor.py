"""100% offline, lightweight editor for Video, Audio, Image, PDF, and Text."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

ProgressCallback = Callable[[float, str], None]

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif", ".gif"}
PDF_EXTS = {".pdf"}
TEXT_EXTS = {
    ".txt", ".md", ".json", ".yaml", ".yml", ".xml", ".svg", ".html", ".htm",
    ".css", ".js", ".ts", ".py", ".cs", ".csv", ".tsv", ".ini", ".cfg", ".log", ".sql",
}

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_LINE_RE = re.compile(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})(?:.*?(\d+(?:\.\d+)?)\s*fps)?")
_AUDIO_LINE_RE = re.compile(r"Stream #.*Audio:")
_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")


def _detect_silence_ranges(
    ffmpeg: str,
    src: Path,
    duration: float,
    noise_db: float = -30.0,
    min_silence: float = 0.5,
    margin_sec: float = 0.15,
) -> list[tuple[float, float]]:
    null_sink = "NUL" if os.name == "nt" else "/dev/null"
    res = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-i", str(src),
            "-af", f"silencedetect=noise={noise_db:.1f}dB:d={max(0.1, min_silence):.2f}",
            "-f", "null", null_sink,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        **_subprocess_kwargs(),
    )
    txt = res.stderr or ""
    raw_ranges: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in txt.splitlines():
        ms = _SILENCE_START_RE.search(line)
        if ms:
            cur_start = float(ms.group(1))
            continue
        me = _SILENCE_END_RE.search(line)
        if me and cur_start is not None:
            raw_ranges.append((cur_start, float(me.group(1))))
            cur_start = None
    if cur_start is not None and duration > cur_start:
        raw_ranges.append((cur_start, duration))

    trimmed: list[tuple[float, float]] = []
    m = max(0.0, margin_sec)
    for a, b in raw_ranges:
        ta = a + (m if a > 0.05 else 0.0)
        tb = b - (m if b < duration - 0.05 else 0.0)
        if tb > ta + 0.05:
            trimmed.append((ta, tb))
    if not trimmed:
        raise ValueError("No silence detected above threshold. Try raising Noise dB (e.g. -25 dB) or lowering Min Silence.")
    return trimmed


def _escape_ffmpeg_filter_path(path: Path) -> str:
    s = str(path.resolve()).replace("\\", "/")
    s = s.replace(":", r"\:").replace("'", r"\'")
    return s

_ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "1:1": (1, 1),
    "4:5": (4, 5),
    "4:3": (4, 3),
    "3:2": (3, 2),
    "21:9": (21, 9),
}


def _subprocess_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {"startupinfo": si, "creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


def _register_heif() -> None:
    try:
        import pillow_heif  # type: ignore

        pillow_heif.register_heif_opener()
    except Exception:
        pass


def detect_edit_category(path: Path | str) -> str:
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in TEXT_EXTS:
        return "text"
    return "other"


def edid_engines_summary() -> list[dict[str, Any]]:
    ffmpeg = _find_ffmpeg()
    engines: list[dict[str, Any]] = [
        {
            "name": "FFmpeg Media Editor",
            "available": bool(ffmpeg),
            "detail": f"{Path(ffmpeg).name} (trim/split/chop/speed/reframe/overlay/volume)" if ffmpeg else "Not found",
        }
    ]
    try:
        import PIL  # type: ignore

        engines.append({"name": "Pillow Image Editor", "available": True, "detail": f"v{PIL.__version__} (crop/resize/rotate/adjust/watermark)"})
    except Exception as exc:
        engines.append({"name": "Pillow Image Editor", "available": False, "detail": str(exc)})
    try:
        import pymupdf  # type: ignore

        engines.append({"name": "PyMuPDF PDF Editor", "available": True, "detail": f"v{pymupdf.__version__} (extract/delete/split/rotate/reorder/stamp)"})
    except Exception as exc:
        engines.append({"name": "PyMuPDF PDF Editor", "available": False, "detail": str(exc)})
    engines.append({"name": "Native Text Editor", "available": True, "detail": "Find/Replace, JSON, sort, dedupe, case tools"})
    return engines


def _unique_output_path(out_dir: Path, stem: str, suffix: str, tag: str = "_edited", avoid: Path | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    if not suffix.startswith("."):
        suffix = "." + suffix
    candidate = out_dir / f"{stem}{tag}{suffix}"
    n = 2
    while candidate.exists() or (avoid is not None and candidate.resolve() == avoid.resolve()):
        candidate = out_dir / f"{stem}{tag}_{n}{suffix}"
        n += 1
    return candidate


def _parse_time(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    s = str(value).strip()
    if not s:
        return default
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
    raise ValueError(f"Invalid timestamp: '{value}'. Use seconds (e.g. 12.5) or MM:SS / HH:MM:SS.")


def _build_atempo_chain(speed: float) -> str:
    s = max(0.1, min(10.0, float(speed)))
    filters: list[str] = []
    while s > 2.0 + 1e-6:
        filters.append("atempo=2.0")
        s /= 2.0
    while s < 0.5 - 1e-6:
        filters.append("atempo=0.5")
        s /= 0.5
    filters.append(f"atempo={s:.4f}")
    return ",".join(filters)


def _parse_chop_ranges(raw: str, duration: float) -> list[tuple[float, float]]:
    if not raw or not raw.strip():
        raise ValueError("Enter one or more ranges to remove, e.g. '00:05-00:10, 00:20-00:25'.")
    parsed: list[tuple[float, float]] = []
    for token in re.split(r"[,;\n]+", raw.strip()):
        tok = token.strip()
        if not tok:
            continue
        if "-" not in tok:
            raise ValueError(f"Invalid range '{tok}'. Use start-end format, e.g. 00:05-00:10.")
        a_str, b_str = tok.split("-", 1)
        a = _parse_time(a_str, 0.0)
        b = duration if b_str.strip().lower() in ("end", "") else _parse_time(b_str, duration)
        if duration > 0:
            a = max(0.0, min(a, duration))
            b = max(0.0, min(b, duration))
        if b > a + 0.01:
            parsed.append((a, b))
    if not parsed:
        raise ValueError("No valid ranges to remove were found.")
    parsed.sort()
    merged: list[tuple[float, float]] = [parsed[0]]
    for a, b in parsed[1:]:
        pa, pb = merged[-1]
        if a <= pb + 0.02:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def _complement_segments(remove_ranges: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    keeps: list[tuple[float, float]] = []
    cursor = 0.0
    for a, b in remove_ranges:
        if a > cursor + 0.05:
            keeps.append((cursor, a))
        cursor = max(cursor, b)
    if duration > cursor + 0.05:
        keeps.append((cursor, duration))
    if not keeps:
        raise ValueError("Those chop ranges remove the entire file.")
    return keeps


def _parse_page_spec(spec: str, page_count: int) -> list[int]:
    if not spec or not spec.strip() or spec.strip().lower() == "all":
        return list(range(page_count))
    pages: list[int] = []
    for token in re.split(r"[,;\s]+", spec.strip()):
        tok = token.strip()
        if not tok:
            continue
        if "-" in tok:
            a_s, b_s = tok.split("-", 1)
            a = max(1, int(a_s))
            b = min(page_count, int(b_s))
            step = 1 if b >= a else -1
            for p in range(a, b + step, step):
                pages.append(p - 1)
        else:
            p = int(tok)
            if 1 <= p <= page_count:
                pages.append(p - 1)
    if not pages:
        raise ValueError(f"No valid pages in '{spec}' (PDF has {page_count} pages).")
    return pages


def _probe_media_ffmpeg(src: Path) -> dict[str, Any]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg not found.")
    res = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(src)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        **_subprocess_kwargs(),
    )
    txt = res.stderr or ""
    duration = 0.0
    dm = _DURATION_RE.search(txt)
    if dm:
        duration = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
    w, h, fps = 0, 0, 0.0
    has_video = False
    vm = _VIDEO_LINE_RE.search(txt)
    if vm:
        has_video = True
        w = int(vm.group(1))
        h = int(vm.group(2))
        if vm.group(3):
            fps = float(vm.group(3))
    has_audio = bool(_AUDIO_LINE_RE.search(txt))
    return {
        "duration": round(duration, 3),
        "width": w,
        "height": h,
        "fps": round(fps, 2),
        "has_video": has_video,
        "has_audio": has_audio,
    }


def probe_file(src: Path | str) -> dict[str, Any]:
    p = Path(src)
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {src}")
    cat = detect_edit_category(p)
    info: dict[str, Any] = {
        "path": str(p.resolve()),
        "name": p.name,
        "category": cat,
        "size_bytes": p.stat().st_size,
    }
    if cat in ("video", "audio"):
        info.update(_probe_media_ffmpeg(p))
    elif cat == "image":
        _register_heif()
        from PIL import Image  # type: ignore

        with Image.open(p) as im:
            info["width"] = im.width
            info["height"] = im.height
            info["mode"] = im.mode
            info["format"] = im.format or p.suffix.lstrip(".").upper()
    elif cat == "pdf":
        import pymupdf  # type: ignore

        doc = pymupdf.open(p)
        try:
            info["page_count"] = doc.page_count
        finally:
            doc.close()
    elif cat == "text":
        txt = p.read_text(encoding="utf-8", errors="replace")
        info["line_count"] = txt.count("\n") + (1 if txt else 0)
        info["char_count"] = len(txt)
    return info


def render_pdf_page(src: Path | str, page_index: int, out_png: Path | str, dpi: int = 110) -> dict[str, Any]:
    import pymupdf  # type: ignore

    p = Path(src)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(p)
    try:
        idx = max(0, min(doc.page_count - 1, page_index - 1))
        page = doc[idx]
        pix = page.get_pixmap(dpi=dpi)
        pix.save(str(out))
        return {
            "preview_path": str(out.resolve()),
            "page": idx + 1,
            "page_count": doc.page_count,
            "width": pix.width,
            "height": pix.height,
        }
    finally:
        doc.close()


def _run_ffmpeg(cmd: list[str], duration: float, progress_cb: ProgressCallback, p_start: float, p_end: float, stage: str) -> None:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **_subprocess_kwargs(),
    )
    tail: list[str] = []
    if proc.stderr is not None:
        for line in proc.stderr:
            s = line.strip()
            if s:
                tail.append(s)
                if len(tail) > 25:
                    tail.pop(0)
            tm = _TIME_RE.search(s)
            if tm and duration > 0:
                cur = int(tm.group(1)) * 3600 + int(tm.group(2)) * 60 + float(tm.group(3))
                frac = max(0.0, min(1.0, cur / duration))
                progress_cb(p_start + frac * (p_end - p_start), stage)
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg failed ({ret}): " + " | ".join(tail[-5:]))


def _result(src: Path, output_files: list[Path], category: str, op: str, note: str, started: float) -> dict[str, Any]:
    primary = output_files[0]
    return {
        "output_path": str(primary.resolve()),
        "output_filename": primary.name,
        "output_files": [str(f.resolve()) for f in output_files],
        "output_size": sum(f.stat().st_size for f in output_files if f.is_file()),
        "original_size": src.stat().st_size,
        "category": category,
        "op": op,
        "note": note,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _reframe_target_size(src_w: int, src_h: int, aspect: str) -> tuple[int, int]:
    rw, rh = _ASPECT_RATIOS.get(aspect, (0, 0))
    if rw == 0 or rh == 0:
        return (src_w // 2 * 2, src_h // 2 * 2)
    target_r = rw / float(rh)
    src_r = src_w / float(src_h) if src_h > 0 else 1.0
    if target_r >= src_r:
        out_w = src_w
        out_h = int(round(src_w / target_r))
    else:
        out_h = src_h
        out_w = int(round(src_h * target_r))
    # Keep comfortable even canvas matching source scale (at least 360px side when possible)
    out_w = max(16, (out_w // 2) * 2)
    out_h = max(16, (out_h // 2) * 2)
    return out_w, out_h


def _overlay_xy(pos: str, pad: int = 16) -> tuple[str, str]:
    p = (pos or "bottom-right").lower()
    if p == "top-left":
        return str(pad), str(pad)
    if p == "top-right":
        return f"W-w-{pad}", str(pad)
    if p == "bottom-left":
        return str(pad), f"H-h-{pad}"
    if p == "center":
        return "(W-w)/2", "(H-h)/2"
    return f"W-w-{pad}", f"H-h-{pad}"


def _build_volume_filters(options: dict[str, Any], duration: float) -> list[str]:
    filters: list[str] = []
    if bool(options.get("mute", False)):
        return ["volume=0"]
    vol_pct = float(options.get("volume_pct", 100.0))
    if abs(vol_pct - 100.0) > 0.5:
        filters.append(f"volume={max(0.0, vol_pct / 100.0):.3f}")
    if bool(options.get("normalize", False)):
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    fade_in = _parse_time(options.get("fade_in", 0), 0.0)
    fade_out = _parse_time(options.get("fade_out", 0), 0.0)
    if fade_in > 0.01:
        filters.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0.01 and duration > fade_out:
        st = max(0.0, duration - fade_out)
        filters.append(f"afade=t=out:st={st:.3f}:d={fade_out:.3f}")
    if bool(options.get("reverse", False)):
        filters.append("areverse")
    return filters


def _audio_codec_args(ext: str) -> tuple[str, list[str]]:
    e = ext.lower()
    if e == ".wav":
        return ".wav", ["-c:a", "pcm_s16le"]
    if e == ".flac":
        return ".flac", ["-c:a", "flac"]
    if e == ".m4a" or e == ".aac":
        return ".m4a", ["-c:a", "aac", "-b:a", "192k"]
    if e == ".ogg":
        return ".ogg", ["-c:a", "libvorbis", "-q:a", "5"]
    if e == ".opus":
        return ".opus", ["-c:a", "libopus", "-b:a", "128k"]
    return ".mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]


def _edit_video(src: Path, out_dir: Path, op: str, options: dict[str, Any], progress_cb: ProgressCallback) -> tuple[list[Path], str]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available.")
    meta = _probe_media_ffmpeg(src)
    duration = float(meta["duration"])
    src_w = int(meta["width"]) or 1280
    src_h = int(meta["height"]) or 720
    has_audio = bool(meta["has_audio"])

    if op == "trim":
        start = _parse_time(options.get("start"), 0.0)
        end_raw = options.get("end")
        end = duration if (end_raw is None or str(end_raw).strip() in ("", "end")) else _parse_time(end_raw, duration)
        if end <= start + 0.05:
            raise ValueError("End time must be greater than Start time.")
        fast_copy = bool(options.get("fast_copy", False))
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_trimmed", avoid=src)
        if fast_copy:
            cmd = [ffmpeg, "-y", "-hide_banner", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src), "-c", "copy", "-movflags", "+faststart", str(out)]
            note = f"Trim {start:.2f}s–{end:.2f}s (stream copy)"
        else:
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src),
                "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out),
            ]
            note = f"Trim {start:.2f}s–{end:.2f}s (frame-accurate)"
        _run_ffmpeg(cmd, max(0.1, end - start), progress_cb, 10.0, 96.0, "Trimming video")
        return [out], note

    if op == "split":
        mode = str(options.get("split_mode") or "interval").lower()
        points: list[float] = []
        if mode == "timestamps":
            raw = str(options.get("timestamps") or "")
            for tok in re.split(r"[,;\s]+", raw.strip()):
                if tok:
                    t = _parse_time(tok, 0.0)
                    if 0.05 < t < duration - 0.05:
                        points.append(t)
            points = sorted(set(points))
            if not points:
                raise ValueError("Enter split timestamps inside the video duration, e.g. '00:10, 00:25'.")
        else:
            chunk = max(1.0, float(options.get("chunk_seconds") or 30.0))
            t = chunk
            while t < duration - 0.1:
                points.append(t)
                t += chunk
        bounds = [0.0] + points + [duration]
        parts: list[Path] = []
        total = max(1, len(bounds) - 1)
        for idx in range(total):
            a, b = bounds[idx], bounds[idx + 1]
            out = _unique_output_path(out_dir, src.stem, ".mp4", f"_part{idx + 1:02d}", avoid=src)
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src),
                "-c:v", "libx264", "-crf", "21", "-preset", "fast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out),
            ]
            _run_ffmpeg(cmd, max(0.1, b - a), progress_cb, 5.0 + (idx / total) * 90.0, 5.0 + ((idx + 1) / total) * 90.0, f"Exporting part {idx + 1}/{total}")
            parts.append(out)
        return parts, f"Split into {len(parts)} parts"

    if op == "chop":
        rem = _parse_chop_ranges(str(options.get("ranges") or ""), duration)
        keeps = _complement_segments(rem, duration)
        fc_parts: list[str] = []
        concat_inputs: list[str] = []
        for idx, (a, b) in enumerate(keeps):
            fc_parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{idx}]")
            if has_audio:
                fc_parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{idx}]")
                concat_inputs.append(f"[v{idx}][a{idx}]")
            else:
                concat_inputs.append(f"[v{idx}]")
        if has_audio:
            fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(keeps)}:v=1:a=1[outv][outa]")
            maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac", "-b:a", "160k"]
        else:
            fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(keeps)}:v=1:a=0[outv]")
            maps = ["-map", "[outv]"]
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_chopped", avoid=src)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-i", str(src),
            "-filter_complex", ";".join(fc_parts),
            *maps,
            "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out),
        ]
        keep_dur = sum(b - a for a, b in keeps)
        _run_ffmpeg(cmd, max(0.1, keep_dur), progress_cb, 10.0, 96.0, f"Removing {len(rem)} section(s)")
        return [out], f"Chopped {len(rem)} section(s), kept {keep_dur:.1f}s"

    if op == "speed":
        speed = max(0.1, min(10.0, float(options.get("speed") or 1.0)))
        mute_audio = bool(options.get("mute_audio", False))
        vf = f"setpts=PTS/{speed:.5f}"
        out = _unique_output_path(out_dir, src.stem, ".mp4", f"_{speed:g}x", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", vf]
        if has_audio and not mute_audio:
            cmd += ["-af", _build_atempo_chain(speed), "-c:a", "aac", "-b:a", "160k"]
        else:
            cmd += ["-an"]
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        est_dur = duration / speed if speed > 0 else duration
        _run_ffmpeg(cmd, max(0.1, est_dur), progress_cb, 10.0, 96.0, f"Applying {speed:g}x speed")
        return [out], f"Speed {speed:g}x" + (" (muted)" if mute_audio else "")

    if op == "reframe":
        aspect = str(options.get("aspect") or "original").lower()
        mode = str(options.get("reframe_mode") or "crop").lower()
        anchor = str(options.get("anchor") or "center").lower()
        rotate = int(options.get("rotate") or 0)
        flip_h = bool(options.get("flip_h", False))
        flip_v = bool(options.get("flip_v", False))

        pre: list[str] = []
        eff_w, eff_h = src_w, src_h
        if rotate == 90:
            pre.append("transpose=1")
            eff_w, eff_h = src_h, src_w
        elif rotate == 180:
            pre.append("transpose=2,transpose=2")
        elif rotate == 270:
            pre.append("transpose=2")
            eff_w, eff_h = src_h, src_w
        if flip_h:
            pre.append("hflip")
        if flip_v:
            pre.append("vflip")

        out = _unique_output_path(out_dir, src.stem, ".mp4", "_reframed", avoid=src)
        pre_chain = ",".join(pre)

        if aspect in ("original", "") and not pre:
            raise ValueError("Choose a new aspect ratio, rotation, or flip.")

        if aspect == "custom":
            cx = max(0.0, min(95.0, float(options.get("crop_x", 0))))
            cy = max(0.0, min(95.0, float(options.get("crop_y", 0))))
            cw = max(5.0, min(100.0 - cx, float(options.get("crop_w", 100))))
            ch = max(5.0, min(100.0 - cy, float(options.get("crop_h", 100))))
            filters = list(pre)
            filters.append(f"crop=trunc(iw*{cw / 100.0:.4f}/2)*2:trunc(ih*{ch / 100.0:.4f}/2)*2:iw*{cx / 100.0:.4f}:ih*{cy / 100.0:.4f}")
            cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", ",".join(filters)]
            note = f"Custom crop ({cw:.0f}%×{ch:.0f}%)"
        elif aspect not in _ASPECT_RATIOS:
            filters = pre + ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
            cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", ",".join(filters)]
            note = f"Rotated {rotate}°" if rotate else "Transformed"
        else:
            rw, rh = _ASPECT_RATIOS[aspect]
            tw, th = _reframe_target_size(eff_w, eff_h, aspect)
            if mode == "blur":
                blur_r = max(2, min(20, min(tw, th) // 20))
                base = f"[0:v]{pre_chain},split=2[bg][fg]" if pre_chain else "[0:v]split=2[bg][fg]"
                fc = (
                    f"{base};"
                    f"[bg]scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},boxblur={blur_r}:3[bg2];"
                    f"[fg]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg2];"
                    f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2,scale=trunc(iw/2)*2:trunc(ih/2)*2[outv]"
                )
                cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-filter_complex", fc, "-map", "[outv]"]
                if has_audio:
                    cmd += ["-map", "0:a"]
                note = f"Reframe {aspect} ({tw}×{th}, blur BG)"
            elif mode in ("black", "white"):
                color = "white" if mode == "white" else "black"
                filters = list(pre) + [
                    f"scale={tw}:{th}:force_original_aspect_ratio=decrease",
                    f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:{color}",
                    "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                ]
                cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", ",".join(filters)]
                note = f"Reframe {aspect} ({tw}×{th}, {color} pad)"
            else:
                target_ratio = f"{rw}/{rh}"
                if anchor == "top":
                    x_e, y_e = "(iw-ow)/2", "0"
                elif anchor == "bottom":
                    x_e, y_e = "(iw-ow)/2", "ih-oh"
                elif anchor == "left":
                    x_e, y_e = "0", "(ih-oh)/2"
                elif anchor == "right":
                    x_e, y_e = "iw-ow", "(ih-oh)/2"
                else:
                    x_e, y_e = "(iw-ow)/2", "(ih-oh)/2"
                crop_expr = (
                    f"crop='if(gt(iw/ih,{target_ratio}),trunc(ih*{target_ratio}/2)*2,trunc(iw/2)*2)'"
                    f":'if(gt(iw/ih,{target_ratio}),trunc(ih/2)*2,trunc(iw/({target_ratio})/2)*2)'"
                    f":{x_e}:{y_e}"
                )
                filters = list(pre) + [crop_expr, "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
                cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", ",".join(filters)]
                note = f"Reframe {aspect} crop ({anchor})"

        if "-map" not in cmd:
            cmd += ["-c:a", "copy"] if has_audio else ["-an"]
        elif has_audio:
            cmd += ["-c:a", "copy"]
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Reframing video")
        return [out], note

    if op == "volume":
        if not has_audio:
            raise ValueError("This video does not contain an audio track.")
        af = _build_volume_filters(options, duration)
        if not af:
            raise ValueError("Adjust volume, enable Normalize, or add a fade duration.")
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_audio", avoid=src)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-i", str(src),
            "-c:v", "copy", "-af", ",".join(af), "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(out),
        ]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Adjusting video volume")
        return [out], f"Audio: {', '.join(af)}"

    if op == "add_media":
        media_mode = str(options.get("media_mode") or "overlay").lower()
        extras = [Path(p) for p in (options.get("extra_paths") or []) if Path(p).is_file()]
        single = Path(str(options.get("extra_path") or ""))
        if not extras and single.is_file():
            extras = [single]
        if not extras:
            raise ValueError("Select an extra video, image, or audio file to add.")

        if media_mode == "join":
            img_dur = max(0.5, float(options.get("image_duration") or 3.0))
            clips = [src] + extras
            tw, th = (src_w // 2 * 2, src_h // 2 * 2)
            clip_metas = []
            any_audio = False
            for c in clips:
                if c.suffix.lower() in IMAGE_EXTS:
                    clip_metas.append({"path": c, "is_img": True, "dur": img_dur, "has_audio": False})
                else:
                    cm = _probe_media_ffmpeg(c)
                    any_audio = any_audio or bool(cm["has_audio"])
                    clip_metas.append({"path": c, "is_img": False, "dur": float(cm["duration"]), "has_audio": bool(cm["has_audio"])})

            inputs: list[str] = []
            fc: list[str] = []
            concat_refs: list[str] = []
            for idx, cm in enumerate(clip_metas):
                if cm["is_img"]:
                    inputs += ["-loop", "1", "-t", f"{cm['dur']:.3f}", "-i", str(cm["path"])]
                else:
                    inputs += ["-i", str(cm["path"])]
                fc.append(
                    f"[{idx}:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                    f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps=30,format=yuv420p[v{idx}]"
                )
                if any_audio:
                    if cm["has_audio"]:
                        fc.append(f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{idx}]")
                    else:
                        fc.append(f"anullsrc=channel_layout=stereo:sample_rate=44100:d={max(0.1, cm['dur']):.3f}[a{idx}]")
                    concat_refs.append(f"[v{idx}][a{idx}]")
                else:
                    concat_refs.append(f"[v{idx}]")

            if any_audio:
                fc.append(f"{''.join(concat_refs)}concat=n={len(clips)}:v=1:a=1[outv][outa]")
                maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac", "-b:a", "160k"]
            else:
                fc.append(f"{''.join(concat_refs)}concat=n={len(clips)}:v=1:a=0[outv]")
                maps = ["-map", "[outv]"]

            out = _unique_output_path(out_dir, src.stem, ".mp4", "_joined", avoid=src)
            cmd = [
                ffmpeg, "-y", "-hide_banner", *inputs,
                "-filter_complex", ";".join(fc), *maps,
                "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(out),
            ]
            total_dur = sum(cm["dur"] for cm in clip_metas)
            _run_ffmpeg(cmd, max(0.1, total_dur), progress_cb, 10.0, 96.0, f"Joining {len(clips)} clips")
            return [out], f"Joined {len(clips)} items ({tw}×{th})"

        if media_mode == "audio":
            audio_path = extras[0]
            audio_mode = str(options.get("audio_mode") or "mix").lower()
            orig_vol = max(0.0, float(options.get("orig_volume", 100)) / 100.0)
            add_vol = max(0.0, float(options.get("add_volume", 100)) / 100.0)
            offset_ms = max(0, int(round(_parse_time(options.get("offset_sec", 0), 0.0) * 1000)))
            loop_audio = bool(options.get("loop_audio", False))

            out = _unique_output_path(out_dir, src.stem, ".mp4", "_withaudio", avoid=src)
            a_in = (["-stream_loop", "-1"] if loop_audio else []) + ["-i", str(audio_path)]

            if audio_mode == "replace" or not has_audio:
                af_parts = [f"[1:a]volume={add_vol:.3f}"]
                if offset_ms > 0:
                    af_parts[0] += f",adelay={offset_ms}|{offset_ms}"
                af_parts[0] += "[outa]"
                cmd = [
                    ffmpeg, "-y", "-hide_banner", "-i", str(src), *a_in,
                    "-filter_complex", ";".join(af_parts),
                    "-map", "0:v", "-map", "[outa]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-shortest", "-movflags", "+faststart", str(out),
                ]
                note = f"Replaced audio with {audio_path.name}"
            else:
                delay_part = f",adelay={offset_ms}|{offset_ms}" if offset_ms > 0 else ""
                fc = (
                    f"[0:a]volume={orig_vol:.3f}[a0];"
                    f"[1:a]volume={add_vol:.3f}{delay_part}[a1];"
                    f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[outa]"
                )
                cmd = [
                    ffmpeg, "-y", "-hide_banner", "-i", str(src), *a_in,
                    "-filter_complex", fc,
                    "-map", "0:v", "-map", "[outa]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(out),
                ]
                note = f"Mixed audio {audio_path.name}"
            _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Adding audio track")
            return [out], note

        # media_mode == "overlay" (image or video PiP / watermark)
        ov = extras[0]
        pos = str(options.get("position") or "bottom-right").lower()
        scale_pct = max(5.0, min(100.0, float(options.get("scale_pct") or 25.0)))
        opacity = max(0.05, min(1.0, float(options.get("opacity") or 100.0) / 100.0))
        start_s = options.get("start_sec")
        end_s = options.get("end_sec")
        ox, oy = _overlay_xy(pos)
        ov_w = max(16, (int(round(src_w * scale_pct / 100.0)) // 2) * 2)

        enable_expr = ""
        if str(start_s or "").strip() or str(end_s or "").strip():
            sa = _parse_time(start_s, 0.0)
            ea = duration if not str(end_s or "").strip() else _parse_time(end_s, duration)
            enable_expr = f":enable='between(t,{sa:.3f},{ea:.3f})'"

        is_img = ov.suffix.lower() in IMAGE_EXTS
        ov_in = (["-loop", "1"] if is_img else []) + ["-i", str(ov)]
        alpha_f = f",format=rgba,colorchannelmixer=aa={opacity:.3f}" if opacity < 0.99 else ",format=rgba"
        fc = (
            f"[1:v]scale={ov_w}:-2{alpha_f}[ov];"
            f"[0:v][ov]overlay={ox}:{oy}:shortest=1{enable_expr}[outv]"
        )
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_overlay", avoid=src)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-i", str(src), *ov_in,
            "-filter_complex", fc, "-map", "[outv]",
        ]
        if has_audio:
            cmd += ["-map", "0:a", "-c:a", "copy"]
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Adding overlay media")
        return [out], f"Overlaid {ov.name} ({pos}, {scale_pct:.0f}%)"

    if op == "snapshot":
        ts = _parse_time(options.get("timestamp"), 0.0)
        out = _unique_output_path(out_dir, src.stem, ".png", "_frame", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-ss", f"{ts:.3f}", "-i", str(src), "-frames:v", "1", str(out)]
        _run_ffmpeg(cmd, 0.1, progress_cb, 20.0, 96.0, "Extracting frame")
        return [out], f"Snapshot at {ts:.2f}s"

    if op == "gif":
        start = _parse_time(options.get("start"), 0.0)
        end_raw = options.get("end")
        end = min(duration, start + 5.0) if (end_raw is None or str(end_raw).strip() in ("", "end")) else _parse_time(end_raw, duration)
        fps = max(4, min(24, int(options.get("fps") or 12)))
        width = max(160, min(960, int(options.get("width") or 480)))
        out = _unique_output_path(out_dir, src.stem, ".gif", "_clip", avoid=src)
        fc = f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        cmd = [ffmpeg, "-y", "-hide_banner", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src), "-vf", fc, str(out)]
        _run_ffmpeg(cmd, max(0.1, end - start), progress_cb, 10.0, 96.0, "Exporting GIF")
        return [out], f"GIF {start:.1f}s–{end:.1f}s ({fps}fps, {width}px)"

    if op == "remove_silence":
        if not has_audio:
            raise ValueError("This video has no audio track to detect silence from.")
        noise_db = float(options.get("noise_db") if options.get("noise_db") is not None else -30.0)
        min_sil = float(options.get("min_silence") or 0.5)
        margin = float(options.get("margin_sec") if options.get("margin_sec") is not None else 0.15)
        progress_cb(12.0, "Detecting silence")
        silences = _detect_silence_ranges(ffmpeg, src, duration, noise_db, min_sil, margin)
        keeps = _complement_segments(silences, duration)
        fc_parts = []
        concat_inputs = []
        for idx, (a, b) in enumerate(keeps):
            fc_parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{idx}]")
            fc_parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{idx}]")
            concat_inputs.append(f"[v{idx}][a{idx}]")
        fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(keeps)}:v=1:a=1[outv][outa]")
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_nosilence", avoid=src)
        keep_dur = sum(b - a for a, b in keeps)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-i", str(src),
            "-filter_complex", ";".join(fc_parts),
            "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out),
        ]
        _run_ffmpeg(cmd, max(0.1, keep_dur), progress_cb, 25.0, 96.0, f"Removing {len(silences)} silent gap(s)")
        return [out], f"Removed {len(silences)} silence gap(s), {duration:.1f}s → {keep_dur:.1f}s"

    if op == "censor":
        mode = str(options.get("censor_mode") or "pixelate").lower()
        strength = max(1, min(10, int(options.get("strength") or 5)))
        cx = max(0.0, min(95.0, float(options.get("x_pct") if options.get("x_pct") is not None else 25.0)))
        cy = max(0.0, min(95.0, float(options.get("y_pct") if options.get("y_pct") is not None else 25.0)))
        cw = max(4.0, min(100.0 - cx, float(options.get("w_pct") if options.get("w_pct") is not None else 30.0)))
        ch = max(4.0, min(100.0 - cy, float(options.get("h_pct") if options.get("h_pct") is not None else 20.0)))
        px = max(0, (int(round(src_w * cx / 100.0)) // 2) * 2)
        py = max(0, (int(round(src_h * cy / 100.0)) // 2) * 2)
        pw = max(16, min(src_w - px, (int(round(src_w * cw / 100.0)) // 2) * 2))
        ph = max(16, min(src_h - py, (int(round(src_h * ch / 100.0)) // 2) * 2))

        enable_expr = ""
        start_s = str(options.get("start_sec") or "").strip()
        end_s = str(options.get("end_sec") or "").strip()
        if start_s or end_s:
            sa = _parse_time(start_s, 0.0)
            ea = duration if not end_s else _parse_time(end_s, duration)
            enable_expr = f":enable='between(t,{sa:.3f},{ea:.3f})'"

        if mode == "blur":
            r = max(2, min(20, min(pw, ph) // 4, strength * 2))
            effect = f"boxblur={r}:2"
        else:
            div = max(2, strength * 2 + 2)
            small_w = max(2, pw // div)
            small_h = max(2, ph // div)
            effect = f"scale={small_w}:{small_h}:flags=neighbor,scale={pw}:{ph}:flags=neighbor"

        fc = f"[0:v]split=2[base][tmp];[tmp]crop={pw}:{ph}:{px}:{py},{effect}[fx];[base][fx]overlay={px}:{py}{enable_expr}[outv]"
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_censored", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-filter_complex", fc, "-map", "[outv]"]
        if has_audio:
            cmd += ["-map", "0:a", "-c:a", "copy"]
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, f"Applying {mode} censor")
        return [out], f"Censored ({mode}, {pw}×{ph})"

    if op == "subtitles":
        sub_path = Path(str(options.get("extra_path") or ""))
        if not sub_path.is_file():
            raise ValueError("Select an .srt, .vtt, or .ass subtitle file.")
        fs = max(10, min(64, int(options.get("font_size") or 22)))
        mv = max(4, min(120, int(options.get("margin_v") or 24)))
        esc = _escape_ffmpeg_filter_path(sub_path)
        vf = f"subtitles='{esc}':force_style='FontSize={fs},MarginV={mv}'"
        out = _unique_output_path(out_dir, src.stem, ".mp4", "_subbed", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vf", vf]
        if has_audio:
            cmd += ["-c:a", "copy"]
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Burning in subtitles")
        return [out], f"Burned subtitles from {sub_path.name}"

    raise ValueError(f"Unknown video edit operation: '{op}'")


def _edit_audio(src: Path, out_dir: Path, op: str, options: dict[str, Any], progress_cb: ProgressCallback) -> tuple[list[Path], str]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available.")
    meta = _probe_media_ffmpeg(src)
    duration = float(meta["duration"])
    out_ext, codec_args = _audio_codec_args(src.suffix)

    if op == "trim":
        start = _parse_time(options.get("start"), 0.0)
        end_raw = options.get("end")
        end = duration if (end_raw is None or str(end_raw).strip() in ("", "end")) else _parse_time(end_raw, duration)
        if end <= start + 0.05:
            raise ValueError("End time must be greater than Start time.")
        out = _unique_output_path(out_dir, src.stem, out_ext, "_trimmed", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src), "-vn", *codec_args, str(out)]
        _run_ffmpeg(cmd, max(0.1, end - start), progress_cb, 10.0, 96.0, "Trimming audio")
        return [out], f"Trimmed {start:.2f}s–{end:.2f}s"

    if op == "split":
        mode = str(options.get("split_mode") or "interval").lower()
        points: list[float] = []
        if mode == "timestamps":
            raw = str(options.get("timestamps") or "")
            for tok in re.split(r"[,;\s]+", raw.strip()):
                if tok:
                    t = _parse_time(tok, 0.0)
                    if 0.05 < t < duration - 0.05:
                        points.append(t)
            points = sorted(set(points))
            if not points:
                raise ValueError("Enter split timestamps inside the audio duration.")
        else:
            chunk = max(1.0, float(options.get("chunk_seconds") or 30.0))
            t = chunk
            while t < duration - 0.1:
                points.append(t)
                t += chunk
        bounds = [0.0] + points + [duration]
        parts: list[Path] = []
        total = max(1, len(bounds) - 1)
        for idx in range(total):
            a, b = bounds[idx], bounds[idx + 1]
            out = _unique_output_path(out_dir, src.stem, out_ext, f"_part{idx + 1:02d}", avoid=src)
            cmd = [ffmpeg, "-y", "-hide_banner", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src), "-vn", *codec_args, str(out)]
            _run_ffmpeg(cmd, max(0.1, b - a), progress_cb, 5.0 + (idx / total) * 90.0, 5.0 + ((idx + 1) / total) * 90.0, f"Exporting part {idx + 1}/{total}")
            parts.append(out)
        return parts, f"Split into {len(parts)} parts"

    if op == "chop":
        rem = _parse_chop_ranges(str(options.get("ranges") or ""), duration)
        keeps = _complement_segments(rem, duration)
        fc = [f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]" for i, (a, b) in enumerate(keeps)]
        fc.append(f"{''.join(f'[a{i}]' for i in range(len(keeps)))}concat=n={len(keeps)}:v=0:a=1[outa]")
        out = _unique_output_path(out_dir, src.stem, out_ext, "_chopped", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-filter_complex", ";".join(fc), "-map", "[outa]", *codec_args, str(out)]
        keep_dur = sum(b - a for a, b in keeps)
        _run_ffmpeg(cmd, max(0.1, keep_dur), progress_cb, 10.0, 96.0, "Chopping audio")
        return [out], f"Chopped {len(rem)} section(s), kept {keep_dur:.1f}s"

    if op == "speed":
        speed = max(0.1, min(10.0, float(options.get("speed") or 1.0)))
        out = _unique_output_path(out_dir, src.stem, out_ext, f"_{speed:g}x", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vn", "-af", _build_atempo_chain(speed), *codec_args, str(out)]
        est = duration / speed if speed > 0 else duration
        _run_ffmpeg(cmd, max(0.1, est), progress_cb, 10.0, 96.0, f"Changing speed ({speed:g}x)")
        return [out], f"Audio speed {speed:g}x"

    if op == "volume":
        af = _build_volume_filters(options, duration)
        if not af:
            raise ValueError("Adjust volume, enable Normalize/Reverse, or set fade durations.")
        out = _unique_output_path(out_dir, src.stem, out_ext, "_edited", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vn", "-af", ",".join(af), *codec_args, str(out)]
        _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Processing audio")
        return [out], f"Applied: {', '.join(af)}"

    if op == "join_mix":
        audio_mode = str(options.get("audio_mode") or "join").lower()
        extras = [Path(p) for p in (options.get("extra_paths") or []) if Path(p).is_file()]
        single = Path(str(options.get("extra_path") or ""))
        if not extras and single.is_file():
            extras = [single]
        if not extras:
            raise ValueError("Select one or more audio files to join or mix.")

        if audio_mode == "mix":
            ov_path = extras[0]
            orig_vol = max(0.0, float(options.get("orig_volume", 100)) / 100.0)
            add_vol = max(0.0, float(options.get("add_volume", 100)) / 100.0)
            offset_ms = max(0, int(round(_parse_time(options.get("offset_sec", 0), 0.0) * 1000)))
            delay = f",adelay={offset_ms}|{offset_ms}" if offset_ms > 0 else ""
            fc = (
                f"[0:a]volume={orig_vol:.3f}[a0];"
                f"[1:a]volume={add_vol:.3f}{delay}[a1];"
                f"[a0][a1]amix=inputs=2:duration=longest:dropout_transition=2:normalize=0[outa]"
            )
            out = _unique_output_path(out_dir, src.stem, out_ext, "_mixed", avoid=src)
            cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-i", str(ov_path), "-filter_complex", fc, "-map", "[outa]", *codec_args, str(out)]
            _run_ffmpeg(cmd, max(0.1, duration), progress_cb, 10.0, 96.0, "Mixing audio")
            return [out], f"Mixed with {ov_path.name}"

        tracks = [src] + extras
        inputs = []
        fc = []
        for idx, t in enumerate(tracks):
            inputs += ["-i", str(t)]
            fc.append(f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{idx}]")
        fc.append(f"{''.join(f'[a{i}]' for i in range(len(tracks)))}concat=n={len(tracks)}:v=0:a=1[outa]")
        out = _unique_output_path(out_dir, src.stem, out_ext, "_joined", avoid=src)
        cmd = [ffmpeg, "-y", "-hide_banner", *inputs, "-filter_complex", ";".join(fc), "-map", "[outa]", *codec_args, str(out)]
        _run_ffmpeg(cmd, max(0.1, duration * len(tracks)), progress_cb, 10.0, 96.0, "Joining audio")
        return [out], f"Joined {len(tracks)} audio tracks"

    if op == "remove_silence":
        noise_db = float(options.get("noise_db") if options.get("noise_db") is not None else -30.0)
        min_sil = float(options.get("min_silence") or 0.5)
        margin = float(options.get("margin_sec") if options.get("margin_sec") is not None else 0.15)
        progress_cb(12.0, "Detecting silence")
        silences = _detect_silence_ranges(ffmpeg, src, duration, noise_db, min_sil, margin)
        keeps = _complement_segments(silences, duration)
        fc = [f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]" for i, (a, b) in enumerate(keeps)]
        fc.append(f"{''.join(f'[a{i}]' for i in range(len(keeps)))}concat=n={len(keeps)}:v=0:a=1[outa]")
        out = _unique_output_path(out_dir, src.stem, out_ext, "_nosilence", avoid=src)
        keep_dur = sum(b - a for a, b in keeps)
        cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-filter_complex", ";".join(fc), "-map", "[outa]", *codec_args, str(out)]
        _run_ffmpeg(cmd, max(0.1, keep_dur), progress_cb, 25.0, 96.0, f"Removing {len(silences)} silent gap(s)")
        return [out], f"Removed {len(silences)} silence gap(s), {duration:.1f}s → {keep_dur:.1f}s"

    raise ValueError(f"Unknown audio edit operation: '{op}'")


def _edit_image(src: Path, out_dir: Path, op: str, options: dict[str, Any], progress_cb: ProgressCallback) -> tuple[list[Path], str]:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps  # type: ignore

    _register_heif()
    progress_cb(15.0, "Opening image")
    with Image.open(src) as raw:
        img = ImageOps.exif_transpose(raw)
        img.load()

    note = op
    if op == "crop":
        aspect = str(options.get("aspect") or "1:1").lower()
        anchor = str(options.get("anchor") or "center").lower()
        if aspect == "free" or aspect == "custom":
            cx = max(0.0, min(95.0, float(options.get("crop_x", 0))))
            cy = max(0.0, min(95.0, float(options.get("crop_y", 0))))
            cw = max(5.0, min(100.0 - cx, float(options.get("crop_w", 100))))
            ch = max(5.0, min(100.0 - cy, float(options.get("crop_h", 100))))
            left = int(round(img.width * cx / 100.0))
            top = int(round(img.height * cy / 100.0))
            right = min(img.width, left + max(1, int(round(img.width * cw / 100.0))))
            bottom = min(img.height, top + max(1, int(round(img.height * ch / 100.0))))
            img = img.crop((left, top, right, bottom))
            note = f"Cropped {img.width}×{img.height}"
        elif aspect in _ASPECT_RATIOS:
            rw, rh = _ASPECT_RATIOS[aspect]
            target_r = rw / float(rh)
            src_r = img.width / float(img.height)
            if src_r > target_r:
                nw = max(1, int(round(img.height * target_r)))
                nh = img.height
            else:
                nw = img.width
                nh = max(1, int(round(img.width / target_r)))
            left = 0 if anchor == "left" else (img.width - nw if anchor == "right" else (img.width - nw) // 2)
            top = 0 if anchor == "top" else (img.height - nh if anchor == "bottom" else (img.height - nh) // 2)
            img = img.crop((left, top, left + nw, top + nh))
            note = f"Cropped {aspect} ({img.width}×{img.height})"

    elif op == "resize":
        scale_pct = float(options.get("scale_pct") or 0)
        w = int(options.get("width") or 0)
        h = int(options.get("height") or 0)
        keep = bool(options.get("keep_aspect", True))
        if scale_pct > 0 and w == 0 and h == 0:
            nw = max(1, int(round(img.width * scale_pct / 100.0)))
            nh = max(1, int(round(img.height * scale_pct / 100.0)))
        elif w > 0 and h == 0:
            nw = w
            nh = max(1, int(round(img.height * (w / img.width))))
        elif h > 0 and w == 0:
            nh = h
            nw = max(1, int(round(img.width * (h / img.height))))
        elif w > 0 and h > 0:
            if keep:
                ratio = min(w / img.width, h / img.height)
                nw = max(1, int(round(img.width * ratio)))
                nh = max(1, int(round(img.height * ratio)))
            else:
                nw, nh = w, h
        else:
            raise ValueError("Enter a width, height, or scale percentage.")
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        note = f"Resized to {nw}×{nh}"

    elif op == "rotate_flip":
        angle = float(options.get("angle") or 0)
        if abs(angle) > 0.01:
            img = img.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
        if bool(options.get("flip_h", False)):
            img = ImageOps.mirror(img)
        if bool(options.get("flip_v", False)):
            img = ImageOps.flip(img)
        note = f"Rotated {angle:g}°"

    elif op == "adjust":
        has_alpha = "A" in img.mode
        alpha = img.getchannel("A") if has_alpha else None
        work = img.convert("RGB")
        b = float(options.get("brightness", 1.0))
        c = float(options.get("contrast", 1.0))
        s = float(options.get("saturation", 1.0))
        sh = float(options.get("sharpness", 1.0))
        if abs(b - 1.0) > 0.01:
            work = ImageEnhance.Brightness(work).enhance(b)
        if abs(c - 1.0) > 0.01:
            work = ImageEnhance.Contrast(work).enhance(c)
        if abs(s - 1.0) > 0.01:
            work = ImageEnhance.Color(work).enhance(s)
        if abs(sh - 1.0) > 0.01:
            work = ImageEnhance.Sharpness(work).enhance(sh)
        if bool(options.get("grayscale", False)):
            work = ImageOps.grayscale(work).convert("RGB")
        if bool(options.get("invert", False)):
            work = ImageOps.invert(work)
        blur_r = float(options.get("blur_radius", 0.0))
        if blur_r > 0.1:
            work = work.filter(ImageFilter.GaussianBlur(radius=blur_r))
        if alpha is not None:
            work = work.convert("RGBA")
            work.putalpha(alpha)
        img = work
        note = "Adjusted image tone/filters"

    elif op == "overlay":
        base = img.convert("RGBA")
        pos = str(options.get("position") or "bottom-right").lower()
        opacity = max(0.05, min(1.0, float(options.get("opacity") or 80.0) / 100.0))
        extra_str = str(options.get("extra_path") or "").strip()
        text = str(options.get("text") or "").strip()
        pad = max(12, int(min(base.width, base.height) * 0.03))

        if extra_str and Path(extra_str).is_file():
            scale_pct = max(5.0, min(100.0, float(options.get("scale_pct") or 25.0)))
            with Image.open(extra_str) as ov_raw:
                ov = ov_raw.convert("RGBA")
            ow = max(16, int(round(base.width * scale_pct / 100.0)))
            oh = max(16, int(round(ov.height * (ow / ov.width))))
            ov = ov.resize((ow, oh), Image.Resampling.LANCZOS)
            if opacity < 0.99:
                a = ov.getchannel("A").point(lambda v: int(v * opacity))
                ov.putalpha(a)
            x = pad if "left" in pos else (base.width - ow - pad if "right" in pos else (base.width - ow) // 2)
            y = pad if "top" in pos else (base.height - oh - pad if "bottom" in pos else (base.height - oh) // 2)
            base.alpha_composite(ov, (max(0, x), max(0, y)))
            note = f"Overlaid {Path(extra_str).name}"
        elif text:
            font_size = max(14, int(options.get("font_size") or max(20, min(base.width, base.height) // 16)))
            try:
                font = ImageFont.truetype("arial.ttf", font_size)
            except Exception:
                font = ImageFont.load_default()
            layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            bbox = draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            x = pad if "left" in pos else (base.width - tw - pad if "right" in pos else (base.width - tw) // 2)
            y = pad if "top" in pos else (base.height - th - pad if "bottom" in pos else (base.height - th) // 2)
            color_hex = str(options.get("color") or "#FFFFFF").lstrip("#")
            try:
                rgb = tuple(int(color_hex[i:i + 2], 16) for i in (0, 2, 4))
            except Exception:
                rgb = (255, 255, 255)
            alpha_v = int(255 * opacity)
            draw.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0, int(alpha_v * 0.55)))
            draw.text((x, y), text, font=font, fill=(*rgb, alpha_v))
            base = Image.alpha_composite(base, layer)
            note = f"Watermark '{text[:24]}'"
        else:
            raise ValueError("Enter watermark text or pick an overlay image.")
        img = base
    elif op == "censor":
        mode = str(options.get("censor_mode") or "pixelate").lower()
        strength = max(1, min(10, int(options.get("strength") or 5)))
        cx = max(0.0, min(98.0, float(options.get("x_pct") if options.get("x_pct") is not None else 25.0)))
        cy = max(0.0, min(98.0, float(options.get("y_pct") if options.get("y_pct") is not None else 25.0)))
        cw = max(2.0, min(100.0 - cx, float(options.get("w_pct") if options.get("w_pct") is not None else 30.0)))
        ch = max(2.0, min(100.0 - cy, float(options.get("h_pct") if options.get("h_pct") is not None else 20.0)))
        x0 = max(0, int(round(img.width * cx / 100.0)))
        y0 = max(0, int(round(img.height * cy / 100.0)))
        x1 = min(img.width, x0 + max(4, int(round(img.width * cw / 100.0))))
        y1 = min(img.height, y0 + max(4, int(round(img.height * ch / 100.0))))
        region = img.crop((x0, y0, x1, y1))
        bw, bh = region.size
        if mode == "blur":
            region = region.filter(ImageFilter.GaussianBlur(radius=strength * 3))
        else:
            block = max(4, int(min(bw, bh) * strength / 40.0))
            sw = max(2, bw // block)
            sh = max(2, bh // block)
            region = region.resize((sw, sh), Image.Resampling.NEAREST).resize((bw, bh), Image.Resampling.NEAREST)
        img = img.copy()
        img.paste(region, (x0, y0))
        note = f"Censored ({mode}, {bw}×{bh})"
    else:
        raise ValueError(f"Unknown image edit operation: '{op}'")

    progress_cb(80.0, "Saving edited image")
    ext = src.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        out = _unique_output_path(out_dir, src.stem, ".jpg", "_edited", avoid=src)
        img.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
    elif ext == ".webp":
        out = _unique_output_path(out_dir, src.stem, ".webp", "_edited", avoid=src)
        img.save(out, format="WEBP", quality=90, method=5)
    else:
        out = _unique_output_path(out_dir, src.stem, ".png", "_edited", avoid=src)
        img.save(out, format="PNG", optimize=True)
    return [out], note


def _edit_pdf(src: Path, out_dir: Path, op: str, options: dict[str, Any], progress_cb: ProgressCallback) -> tuple[list[Path], str]:
    import pymupdf  # type: ignore

    progress_cb(20.0, "Opening PDF")
    doc = pymupdf.open(src)
    try:
        total_pages = doc.page_count
        if total_pages == 0:
            raise ValueError("PDF has no pages.")

        if op == "extract":
            keep = _parse_page_spec(str(options.get("pages") or "1"), total_pages)
            out_doc = pymupdf.open()
            for idx in keep:
                out_doc.insert_pdf(doc, from_page=idx, to_page=idx)
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_extracted", avoid=src)
            out_doc.save(out, deflate=True, garbage=3)
            out_doc.close()
            return [out], f"Extracted {len(keep)} page(s)"

        if op == "delete":
            rm = set(_parse_page_spec(str(options.get("pages") or ""), total_pages))
            keep = [i for i in range(total_pages) if i not in rm]
            if not keep:
                raise ValueError("Cannot delete every page of a PDF.")
            out_doc = pymupdf.open()
            for idx in keep:
                out_doc.insert_pdf(doc, from_page=idx, to_page=idx)
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_edited", avoid=src)
            out_doc.save(out, deflate=True, garbage=3)
            out_doc.close()
            return [out], f"Deleted {len(rm)} page(s), {len(keep)} left"

        if op == "split":
            chunk = max(1, int(options.get("chunk_pages") or 1))
            parts: list[Path] = []
            for start in range(0, total_pages, chunk):
                end = min(total_pages - 1, start + chunk - 1)
                part_doc = pymupdf.open()
                part_doc.insert_pdf(doc, from_page=start, to_page=end)
                out = _unique_output_path(out_dir, src.stem, ".pdf", f"_p{start + 1}-{end + 1}", avoid=src)
                part_doc.save(out, deflate=True, garbage=3)
                part_doc.close()
                parts.append(out)
                progress_cb(20.0 + ((end + 1) / total_pages) * 75.0, f"Saved pages {start + 1}-{end + 1}")
            return parts, f"Split into {len(parts)} PDF(s)"

        if op == "rotate":
            angle = int(options.get("angle") or 90)
            targets = set(_parse_page_spec(str(options.get("pages") or "all"), total_pages))
            for idx in targets:
                page = doc[idx]
                page.set_rotation((page.rotation + angle) % 360)
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_rotated", avoid=src)
            doc.save(out, deflate=True, garbage=3)
            return [out], f"Rotated {len(targets)} page(s) by {angle}°"

        if op == "reorder":
            spec = str(options.get("order") or "reverse").strip()
            order = list(reversed(range(total_pages))) if spec.lower() == "reverse" else _parse_page_spec(spec, total_pages)
            out_doc = pymupdf.open()
            for idx in order:
                out_doc.insert_pdf(doc, from_page=idx, to_page=idx)
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_reordered", avoid=src)
            out_doc.save(out, deflate=True, garbage=3)
            out_doc.close()
            return [out], f"Reordered {len(order)} page(s)"

        if op == "insert":
            extra = Path(str(options.get("extra_path") or ""))
            if not extra.is_file():
                raise ValueError("Pick a PDF file to insert.")
            pos_str = str(options.get("position") or "end").strip().lower()
            pos = -1 if pos_str in ("end", "") else max(0, min(total_pages, int(pos_str) - 1))
            extra_doc = pymupdf.open(extra)
            try:
                doc.insert_pdf(extra_doc, start_at=pos)
            finally:
                extra_doc.close()
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_merged", avoid=src)
            doc.save(out, deflate=True, garbage=3)
            return [out], f"Inserted {extra.name} ({doc.page_count} pages total)"

        if op == "watermark":
            text = str(options.get("text") or "").strip()
            add_nums = bool(options.get("add_page_numbers", False))
            if not text and not add_nums:
                raise ValueError("Enter watermark text or enable page numbers.")
            for idx, page in enumerate(doc):
                rect = page.rect
                if text:
                    page.insert_textbox(
                        rect,
                        text,
                        fontsize=max(24, int(min(rect.width, rect.height) / 14)),
                        color=(0.55, 0.55, 0.55),
                        align=pymupdf.TEXT_ALIGN_CENTER,
                        overlay=True,
                        morph=(rect.tl + (rect.width / 2, rect.height / 2), pymupdf.Matrix(35)),
                    )
                if add_nums:
                    footer = pymupdf.Rect(0, rect.height - 28, rect.width, rect.height - 8)
                    page.insert_textbox(
                        footer,
                        f"{idx + 1} / {total_pages}",
                        fontsize=9,
                        color=(0.35, 0.35, 0.35),
                        align=pymupdf.TEXT_ALIGN_CENTER,
                        overlay=True,
                    )
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_stamped", avoid=src)
            doc.save(out, deflate=True, garbage=3)
            return [out], "Stamped PDF"

        if op == "stamp_sig":
            from PIL import Image  # type: ignore

            sig_path = Path(str(options.get("extra_path") or ""))
            if not sig_path.is_file():
                raise ValueError("Select a signature PNG (or click 'Extract with Extrak…').")
            with Image.open(sig_path) as sig_im:
                sw, sh = sig_im.size
            aspect = (sh / float(sw)) if sw > 0 else 0.4

            pages_raw = str(options.get("pages") or "1").strip().lower()
            if pages_raw == "last":
                pages_raw = str(total_pages)
            targets = _parse_page_spec(pages_raw, total_pages)
            x_pct = max(0.0, min(100.0, float(options.get("x_pct") if options.get("x_pct") is not None else 75.0)))
            y_pct = max(0.0, min(100.0, float(options.get("y_pct") if options.get("y_pct") is not None else 82.0)))
            w_pct = max(5.0, min(85.0, float(options.get("width_pct") or 24.0)))

            for idx in targets:
                page = doc[idx]
                rect = page.rect
                iw = rect.width * (w_pct / 100.0)
                ih = iw * aspect
                cx = rect.x0 + rect.width * (x_pct / 100.0)
                cy = rect.y0 + rect.height * (y_pct / 100.0)
                x0 = max(rect.x0, min(rect.x1 - iw, cx - iw / 2.0))
                y0 = max(rect.y0, min(rect.y1 - ih, cy - ih / 2.0))
                place = pymupdf.Rect(x0, y0, x0 + iw, y0 + ih)
                page.insert_image(place, filename=str(sig_path), overlay=True)

            out = _unique_output_path(out_dir, src.stem, ".pdf", "_signed", avoid=src)
            doc.save(out, deflate=True, garbage=3)
            return [out], f"Signed {len(targets)} page(s) with {sig_path.name}"

        if op == "protect":
            mode = str(options.get("protect_mode") or "lock").lower()
            pw = str(options.get("password") or "")
            if not pw:
                raise ValueError("Enter a password.")
            if mode == "unlock":
                if doc.needs_pass and not doc.authenticate(pw):
                    raise ValueError("Incorrect password.")
                out = _unique_output_path(out_dir, src.stem, ".pdf", "_unlocked", avoid=src)
                doc.save(out, encryption=pymupdf.PDF_ENCRYPT_NONE, deflate=True, garbage=3)
                return [out], "Unlocked PDF password"
            out = _unique_output_path(out_dir, src.stem, ".pdf", "_locked", avoid=src)
            doc.save(out, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=pw, owner_pw=pw, deflate=True, garbage=3)
            return [out], "Locked PDF (AES-256)"

        raise ValueError(f"Unknown PDF edit operation: '{op}'")
    finally:
        doc.close()


def edid_file(
    src: Path | str,
    out_dir: Path | str,
    op: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()
    src_p = Path(src)
    if not src_p.is_file():
        raise FileNotFoundError(f"Source file not found: {src}")
    out_d = Path(out_dir) if out_dir else src_p.parent
    out_d.mkdir(parents=True, exist_ok=True)
    cat = detect_edit_category(src_p)
    op_clean = (op or "").strip().lower()

    if cat == "video":
        files, note = _edit_video(src_p, out_d, op_clean, options, cb)
    elif cat == "audio":
        files, note = _edit_audio(src_p, out_d, op_clean, options, cb)
    elif cat == "image":
        files, note = _edit_image(src_p, out_d, op_clean, options, cb)
    elif cat == "pdf":
        files, note = _edit_pdf(src_p, out_d, op_clean, options, cb)
    else:
        raise ValueError(f"Format '{src_p.suffix}' uses the built-in Text Editor panel.")

    cb(100.0, "Done")
    return _result(src_p, files, cat, op_clean, note, started)


def _parse_rgb_hex(raw: str | None) -> tuple[int, int, int]:
    s = (raw or "#FFFFFF").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return (255, 255, 255)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return (255, 255, 255)


def _render_slate_image(
    tw: int,
    th: int,
    bg_color: str,
    media_img_path: Path | None,
    fit_mode: str,
    scale_pct: float,
    x_pct: float,
    y_pct: float,
    title_text: str,
    force_opaque: bool = False,
) -> Any:
    from PIL import Image, ImageDraw, ImageFont, ImageOps  # type: ignore

    is_transp = bg_color.strip().lower() == "transparent" and not force_opaque
    if is_transp:
        canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    else:
        rgb = _parse_rgb_hex("000000" if bg_color.strip().lower() == "transparent" else bg_color)
        canvas = Image.new("RGBA", (tw, th), (*rgb, 255))

    if media_img_path is not None and media_img_path.is_file():
        _register_heif()
        with Image.open(media_img_path) as raw:
            fg = ImageOps.exif_transpose(raw).convert("RGBA")
            fg.load()
        fw, fh = fg.size
        if fit_mode == "cover":
            ratio = max(tw / float(fw), th / float(fh))
            nw, nh = max(1, int(round(fw * ratio))), max(1, int(round(fh * ratio)))
            fg = fg.resize((nw, nh), Image.Resampling.LANCZOS)
            ox = (tw - nw) // 2
            oy = (th - nh) // 2
        elif fit_mode == "custom":
            base_fit = min(tw / float(fw), th / float(fh))
            ratio = base_fit * max(0.05, scale_pct / 100.0)
            nw, nh = max(1, int(round(fw * ratio))), max(1, int(round(fh * ratio)))
            fg = fg.resize((nw, nh), Image.Resampling.LANCZOS)
            cx = tw * (x_pct / 100.0)
            cy = th * (y_pct / 100.0)
            ox = int(round(cx - nw / 2.0))
            oy = int(round(cy - nh / 2.0))
        else:
            ratio = min(tw / float(fw), th / float(fh))
            nw, nh = max(1, int(round(fw * ratio))), max(1, int(round(fh * ratio)))
            fg = fg.resize((nw, nh), Image.Resampling.LANCZOS)
            ox = (tw - nw) // 2
            oy = (th - nh) // 2
        layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        layer.paste(fg, (ox, oy), fg)
        canvas = Image.alpha_composite(canvas, layer)

    if title_text.strip():
        draw = ImageDraw.Draw(canvas)
        fs = max(16, int(min(tw, th) * 0.065))
        try:
            font = ImageFont.truetype("arial.ttf", fs)
        except Exception:
            font = ImageFont.load_default()
        text = title_text.strip()
        bbox = draw.textbbox((0, 0), text, font=font)
        tx = (tw - (bbox[2] - bbox[0])) // 2
        ty = th - (bbox[3] - bbox[1]) - max(18, int(th * 0.07)) if media_img_path else (th - (bbox[3] - bbox[1])) // 2
        r, g, b = _parse_rgb_hex(bg_color)
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        fg_col = (24, 24, 28, 255) if lum > 155 else (248, 248, 250, 255)
        draw.text((tx, ty), text, font=font, fill=fg_col)

    return canvas


def create_slate(
    out_dir: Path | str,
    options: dict[str, Any],
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Create a custom color & size slate/canvas with optional image, video, audio, and title text."""
    import tempfile

    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()

    tw = max(32, (int(options.get("width") or 1080) // 2) * 2)
    th = max(32, (int(options.get("height") or 1080) // 2) * 2)
    bg_color = str(options.get("bg_color") or "#FFFFFF").strip()
    dpi = max(72, int(options.get("dpi") or 300))
    fit_mode = str(options.get("fit_mode") or "fit").lower()
    scale_pct = max(5.0, min(300.0, float(options.get("scale_pct") if options.get("scale_pct") is not None else 90.0)))
    x_pct = max(0.0, min(100.0, float(options.get("x_pct") if options.get("x_pct") is not None else 50.0)))
    y_pct = max(0.0, min(100.0, float(options.get("y_pct") if options.get("y_pct") is not None else 50.0)))
    title_text = str(options.get("title_text") or "")
    output_type = str(options.get("output_type") or "auto").lower()
    duration_sec = max(1.0, float(options.get("duration_sec") or 5.0))
    audio_mode = str(options.get("audio_mode") or "mix").lower()

    media_raw = str(options.get("media_path") or "").strip()
    audio_raw = str(options.get("audio_path") or "").strip()
    media_p = Path(media_raw) if media_raw and Path(media_raw).is_file() else None
    extra_audio_p = Path(audio_raw) if audio_raw and Path(audio_raw).is_file() else None
    media_cat = detect_edit_category(media_p) if media_p else "none"

    out_d = Path(out_dir) if out_dir else (media_p.parent if media_p else Path.home() / "Pictures")
    out_d.mkdir(parents=True, exist_ok=True)
    stem = media_p.stem if media_p else (extra_audio_p.stem if extra_audio_p else f"slate_{tw}x{th}")

    wants_video = (
        output_type == "mp4"
        or media_cat in ("video", "audio")
        or extra_audio_p is not None
    )

    if not wants_video:
        cb(25.0, "Rendering image slate")
        img = _render_slate_image(tw, th, bg_color, media_p, fit_mode, scale_pct, x_pct, y_pct, title_text, force_opaque=(output_type == "jpg"))
        ext = ".jpg" if output_type == "jpg" else ".png"
        out_p = _unique_output_path(out_d, stem, ext, "_slate", avoid=media_p)
        if ext == ".jpg":
            img.convert("RGB").save(out_p, format="JPEG", quality=94, optimize=True, dpi=(dpi, dpi))
        else:
            img.save(out_p, format="PNG", optimize=True, dpi=(dpi, dpi))
        cb(100.0, "Done")
        return {
            "output_path": str(out_p.resolve()),
            "output_filename": out_p.name,
            "output_files": [str(out_p.resolve())],
            "output_size": out_p.stat().st_size,
            "width": tw,
            "height": th,
            "note": f"Slate {tw}×{th} ({ext.lstrip('.').upper()}, {bg_color})",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }

    # Video MP4 output
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required for video slate export.")

    rgb = _parse_rgb_hex("000000" if bg_color.lower() == "transparent" else bg_color)
    ff_hex = f"0x{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"
    out_p = _unique_output_path(out_d, stem, ".mp4", "_slate", avoid=media_p)

    # Subcase B1: video placed onto custom-color/size slate
    if media_cat == "video" and media_p is not None:
        meta = _probe_media_ffmpeg(media_p)
        dur = max(0.2, float(meta["duration"]) or duration_sec)
        has_vid_audio = bool(meta["has_audio"])

        if fit_mode == "cover":
            fg_scale = f"[1:v]scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}[fg]"
            ov_xy = "0:0"
        elif fit_mode == "custom":
            cw = max(16, (int(round(tw * scale_pct / 100.0)) // 2) * 2)
            fg_scale = f"[1:v]scale={cw}:-2[fg]"
            ov_xy = f"({tw}*{x_pct / 100.0:.4f}-w/2):({th}*{y_pct / 100.0:.4f}-h/2)"
        else:
            fg_scale = f"[1:v]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg]"
            ov_xy = "(W-w)/2:(H-h)/2"

        fc_parts = [
            f"color=c={ff_hex}:s={tw}x{th}:r=30:d={dur:.3f}[bg]",
            fg_scale.replace("[1:v]", "[0:v]"),
            f"[bg][fg]overlay={ov_xy}:shortest=1[outv]",
        ]

        inputs = ["-i", str(media_p)]
        if extra_audio_p is not None:
            inputs += ["-i", str(extra_audio_p)]
            if audio_mode == "replace" or not has_vid_audio:
                maps = ["-map", "[outv]", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
            else:
                fc_parts.append("[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[outa]")
                maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
        elif has_vid_audio:
            maps = ["-map", "[outv]", "-map", "0:a", "-c:a", "aac", "-b:a", "160k"]
        else:
            maps = ["-map", "[outv]", "-an"]

        cmd = [
            ffmpeg, "-y", "-hide_banner", *inputs,
            "-filter_complex", ";".join(fc_parts),
            *maps,
            "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out_p),
        ]
        _run_ffmpeg(cmd, dur, cb, 10.0, 96.0, "Compositing video onto slate")
        cb(100.0, "Done")
        return {
            "output_path": str(out_p.resolve()),
            "output_filename": out_p.name,
            "output_files": [str(out_p.resolve())],
            "output_size": out_p.stat().st_size,
            "width": tw,
            "height": th,
            "note": f"Video slate {tw}×{th} ({bg_color})",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }

    # Subcase B2/B3: static slate frame (+ optional image + optional title text) paired with audio or duration
    audio_src = media_p if (media_cat == "audio" and media_p is not None) else extra_audio_p
    img_src = media_p if (media_cat == "image" and media_p is not None) else None

    cb(15.0, "Rendering slate frame")
    tmp_dir = Path(tempfile.mkdtemp(prefix="edit_slate_"))
    slate_png = tmp_dir / "frame.png"
    try:
        frame = _render_slate_image(tw, th, bg_color, img_src, fit_mode, scale_pct, x_pct, y_pct, title_text, force_opaque=True)
        frame.convert("RGB").save(slate_png, format="PNG")
        if audio_src is not None:
            meta = _probe_media_ffmpeg(audio_src)
            dur = max(0.5, float(meta["duration"]) or duration_sec)
            cmd = [
                ffmpeg, "-y", "-hide_banner",
                "-loop", "1", "-r", "15", "-i", str(slate_png),
                "-i", str(audio_src),
                "-c:v", "libx264", "-tune", "stillimage", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_p),
            ]
            note = f"Audio slate MP4 {tw}×{th} ({dur:.1f}s)"
        else:
            dur = duration_sec
            cmd = [
                ffmpeg, "-y", "-hide_banner",
                "-loop", "1", "-r", "15", "-t", f"{dur:.3f}", "-i", str(slate_png),
                "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-c:v", "libx264", "-tune", "stillimage", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart", str(out_p),
            ]
            note = f"Static slate MP4 {tw}×{th} ({dur:.1f}s)"
        _run_ffmpeg(cmd, dur, cb, 25.0, 96.0, "Encoding slate MP4")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    cb(100.0, "Done")
    return {
        "output_path": str(out_p.resolve()),
        "output_filename": out_p.name,
        "output_files": [str(out_p.resolve())],
        "output_size": out_p.stat().st_size,
        "width": tw,
        "height": th,
        "note": note,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
