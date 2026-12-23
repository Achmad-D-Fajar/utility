"""100% offline, unlimited, format-aware file compressor (Kompress)."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

ProgressCallback = Callable[[float, str], None]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif", ".gif"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
PDF_EXTS = {".pdf"}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx"}
TEXT_EXTS = {".json", ".xml", ".svg", ".html", ".htm", ".css", ".js", ".csv", ".txt", ".md", ".log"}
ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz"}

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_DIM_RE = re.compile(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})")
_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _subprocess_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {
            "startupinfo": si,
            "creationflags": subprocess.CREATE_NO_WINDOW,
        }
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


def detect_category(path: Path | str) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in OFFICE_EXTS:
        return "office"
    if ext in TEXT_EXTS:
        return "text"
    if ext in ARCHIVE_EXTS:
        return "archive"
    return "file"


def kompress_engines_summary() -> list[dict[str, Any]]:
    engines: list[dict[str, Any]] = []

    try:
        from PIL import Image, features  # type: ignore

        webp_ok = bool(features.check("webp"))
        heif_ok = False
        try:
            import pillow_heif  # type: ignore  # noqa: F401

            heif_ok = True
        except Exception:
            pass
        detail = f"WebP: {'yes' if webp_ok else 'no'}, HEIF/AVIF: {'yes' if heif_ok else 'no'}"
        engines.append({"name": "Pillow Images", "available": Image is not None, "detail": detail})
    except Exception as exc:
        engines.append({"name": "Pillow Images", "available": False, "detail": str(exc)})

    ffmpeg = _find_ffmpeg()
    engines.append({
        "name": "FFmpeg Video/Audio",
        "available": bool(ffmpeg),
        "detail": Path(ffmpeg).name if ffmpeg else "Not found",
    })

    try:
        import fitz  # type: ignore

        engines.append({"name": "PyMuPDF PDF", "available": True, "detail": f"v{fitz.__doc__.split()[1] if fitz.__doc__ else 'installed'}"})
    except Exception:
        engines.append({"name": "PyMuPDF PDF", "available": False, "detail": "PyMuPDF not installed"})

    engines.append({"name": "OOXML Office", "available": True, "detail": "DOCX / PPTX / XLSX image & deflate optimizer"})
    engines.append({"name": "ZIP / TAR.XZ", "available": True, "detail": "DEFLATE-9 & LZMA-9 universal packer"})
    return engines


def _unique_output_path(out_dir: Path, stem: str, suffix: str, avoid: Path | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    if not suffix.startswith("."):
        suffix = "." + suffix
    base_name = f"{stem}_compressed"
    candidate = out_dir / f"{base_name}{suffix}"
    n = 2
    while candidate.exists() or (avoid is not None and candidate.resolve() == avoid.resolve()):
        candidate = out_dir / f"{base_name}_{n}{suffix}"
        n += 1
    return candidate


def _result_payload(src: Path, out_path: Path, category: str, method: str, started: float, kept_original: bool = False) -> dict[str, Any]:
    orig = src.stat().st_size
    new_sz = out_path.stat().st_size
    saved = orig - new_sz
    pct = (saved / orig * 100.0) if orig > 0 else 0.0
    return {
        "output_path": str(out_path.resolve()),
        "output_filename": out_path.name,
        "category": category,
        "original_size": orig,
        "output_size": new_sz,
        "saved_bytes": saved,
        "saved_pct": round(pct, 1),
        "method": method,
        "kept_original": kept_original,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _resize_image_max_dim(img: Any, max_dim: int) -> Any:
    from PIL import Image  # type: ignore

    if max_dim <= 0:
        return img
    w, h = img.size
    longest = max(w, h)
    if longest <= max_dim:
        return img
    ratio = max_dim / float(longest)
    nw = max(1, int(round(w * ratio)))
    nh = max(1, int(round(h * ratio)))
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def _encode_image_bytes(img: Any, fmt: str, quality: int, preset: str, strip_meta: bool, exif: bytes | None) -> bytes:
    from PIL import Image  # type: ignore

    buf = io.BytesIO()
    fmt = fmt.upper()
    if fmt in ("JPG", "JPEG"):
        work = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        kw: dict[str, Any] = {"format": "JPEG", "quality": max(10, min(95, quality)), "optimize": True, "progressive": True}
        if not strip_meta and exif:
            kw["exif"] = exif
        work.save(buf, **kw)
        return buf.getvalue()

    if fmt == "WEBP":
        work = img
        if work.mode not in ("RGB", "RGBA", "L"):
            work = work.convert("RGBA" if "A" in work.mode else "RGB")
        kw = {"format": "WEBP", "quality": max(10, min(95, quality)), "method": 6}
        if not strip_meta and exif:
            kw["exif"] = exif
        work.save(buf, **kw)
        return buf.getvalue()

    if fmt == "PNG":
        lossless_buf = io.BytesIO()
        work = img
        work.save(lossless_buf, format="PNG", optimize=True, compress_level=9)
        lossless_data = lossless_buf.getvalue()
        if preset == "light":
            return lossless_data

        colors = 128 if preset == "strong" else 256
        try:
            q_src = work.convert("RGBA") if ("A" in work.mode or work.mode == "P") else work.convert("RGB")
            quant_method = Image.Quantize.FASTOCTREE if q_src.mode == "RGBA" else Image.Quantize.MEDIANCUT
            q_img = q_src.quantize(colors=colors, method=quant_method)
            q_buf = io.BytesIO()
            q_img.save(q_buf, format="PNG", optimize=True, compress_level=9)
            q_data = q_buf.getvalue()
            if preset == "strong":
                return q_data if len(q_data) < len(lossless_data) else lossless_data
            return q_data if len(q_data) < len(lossless_data) else lossless_data
        except Exception:
            return lossless_data

    if fmt == "TIFF":
        work = img
        if work.mode not in ("RGB", "RGBA", "L"):
            work = work.convert("RGB")
        work.save(buf, format="TIFF", compression="tiff_adobe_deflate")
        return buf.getvalue()

    if fmt == "HEIF":
        work = img.convert("RGB") if img.mode not in ("RGB", "RGBA") else img
        work.save(buf, format="HEIF", quality=max(15, min(95, quality)))
        return buf.getvalue()

    if fmt == "AVIF":
        work = img.convert("RGB") if img.mode not in ("RGB", "RGBA") else img
        work.save(buf, format="AVIF", quality=max(15, min(95, quality)))
        return buf.getvalue()

    # Fallback (BMP, GIF, etc.)
    work = img
    if work.mode not in ("RGB", "RGBA", "L", "P"):
        work = work.convert("RGBA" if "A" in work.mode else "RGB")
    work.save(buf, format="PNG", optimize=True, compress_level=9)
    return buf.getvalue()


def _compress_image(
    src: Path,
    out_dir: Path,
    preset: str,
    target_bytes: int,
    output_mode: str,
    max_dim: int,
    strip_metadata: bool,
    progress_cb: ProgressCallback,
) -> tuple[Path, str]:
    from PIL import Image, ImageOps  # type: ignore

    _register_heif()
    progress_cb(12.0, "Reading image")

    ext = src.suffix.lower()
    with Image.open(src) as raw_img:
        exif = raw_img.info.get("exif")
        img = ImageOps.exif_transpose(raw_img)
        img.load()

    if max_dim > 0:
        img = _resize_image_max_dim(img, max_dim)

    quality_map = {"light": 85, "balanced": 72, "strong": 52}
    base_q = quality_map.get(preset, 72)

    if output_mode == "webp":
        target_fmt, out_ext = "WEBP", ".webp"
    elif ext in (".jpg", ".jpeg"):
        target_fmt, out_ext = "JPEG", ".jpg"
    elif ext == ".webp":
        target_fmt, out_ext = "WEBP", ".webp"
    elif ext == ".png":
        target_fmt, out_ext = "PNG", ".png"
    elif ext in (".tiff", ".tif"):
        target_fmt, out_ext = "TIFF", ".tiff"
    elif ext in (".heic", ".heif"):
        target_fmt, out_ext = "HEIF", ext
    elif ext == ".avif":
        target_fmt, out_ext = "AVIF", ".avif"
    else:
        # BMP/GIF -> PNG usually slashes size drastically
        target_fmt, out_ext = "PNG", ".png"

    method_note = f"{target_fmt}"
    best_bytes: bytes

    if preset == "target" and target_bytes > 0:
        progress_cb(30.0, "Searching target size")
        # For target-size mode on PNG/TIFF/BMP, switch to WebP or JPEG so byte target is actually reachable
        if target_fmt in ("PNG", "TIFF"):
            if "A" in img.mode or output_mode == "webp":
                target_fmt, out_ext = "WEBP", ".webp"
            else:
                target_fmt, out_ext = "JPEG", ".jpg"
            method_note = f"{target_fmt} (target-size)"
        else:
            method_note = f"{target_fmt} (target-size)"

        work = img
        best_bytes = b""
        found = False
        for scale_pass in range(9):
            lo, hi = 16, 92
            pass_best: bytes | None = None
            pass_q = lo
            while lo <= hi:
                mid = (lo + hi) // 2
                data = _encode_image_bytes(work, target_fmt, mid, "strong", strip_metadata, exif)
                if len(data) <= target_bytes:
                    pass_best = data
                    pass_q = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if pass_best is not None:
                best_bytes = pass_best
                method_note = f"{target_fmt} q={pass_q} ({work.width}x{work.height})"
                found = True
                break
            # Even q=16 was too big; downscale 0.85x and try again
            nw = max(64, int(round(work.width * 0.85)))
            nh = max(64, int(round(work.height * 0.85)))
            if (nw, nh) == work.size:
                break
            progress_cb(min(85.0, 35.0 + scale_pass * 6.0), f"Scaling to {nw}x{nh}")
            from PIL import Image as _Image  # type: ignore

            work = work.resize((nw, nh), _Image.Resampling.LANCZOS)

        if not found:
            best_bytes = _encode_image_bytes(work, target_fmt, 16, "strong", strip_metadata, exif)
            method_note = f"{target_fmt} q=16 ({work.width}x{work.height}, min reached)"
    else:
        progress_cb(45.0, f"Encoding {target_fmt}")
        best_bytes = _encode_image_bytes(img, target_fmt, base_q, preset, strip_metadata, exif)
        if target_fmt in ("JPEG", "WEBP", "HEIF", "AVIF"):
            method_note = f"{target_fmt} q={base_q} ({preset})"
        elif target_fmt == "PNG":
            method_note = f"PNG {'lossless' if preset == 'light' else 'quantized/opt'} ({preset})"
        else:
            method_note = f"{target_fmt} ({preset})"

    out_path = _unique_output_path(out_dir, src.stem, out_ext, avoid=src)
    progress_cb(90.0, "Writing file")
    out_path.write_bytes(best_bytes)
    return out_path, method_note


def _probe_media(ffmpeg: str, src: Path) -> tuple[float, int, int]:
    """Return (duration_seconds, width, height) using ffmpeg stderr."""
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
    w, h = 0, 0
    vm = _VIDEO_DIM_RE.search(txt)
    if vm:
        w, h = int(vm.group(1)), int(vm.group(2))
    return duration, w, h


def _run_ffmpeg_with_progress(cmd: list[str], duration: float, progress_cb: ProgressCallback, p_start: float, p_end: float, stage: str) -> None:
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
        raise RuntimeError(f"FFmpeg failed (code {ret}): " + " | ".join(tail[-5:]))


def _compress_video(
    src: Path,
    out_dir: Path,
    preset: str,
    target_bytes: int,
    video_codec: str,
    max_dim: int,
    strip_metadata: bool,
    progress_cb: ProgressCallback,
) -> tuple[Path, str]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available for video compression.")

    progress_cb(6.0, "Probing video")
    duration, _w, h = _probe_media(ffmpeg, src)
    codec = "libx265" if video_codec == "h265" else "libx264"
    codec_label = "H.265" if video_codec == "h265" else "H.264"

    eff_cap = max_dim
    if eff_cap <= 0:
        if preset == "balanced" and h > 1080:
            eff_cap = 1080
        elif preset == "strong" and h > 720:
            eff_cap = 720

    out_path = _unique_output_path(out_dir, src.stem, ".mp4", avoid=src)
    meta_args = ["-map_metadata", "-1"] if strip_metadata else []
    tag_args = ["-tag:v", "hvc1"] if codec == "libx265" else []

    if preset == "target" and target_bytes > 0 and duration > 0.1:
        total_kbps = max(80, int((target_bytes * 8.0) / duration / 1000.0 * 0.94))
        if total_kbps >= 900:
            a_kbps = 128
        elif total_kbps >= 450:
            a_kbps = 96
        elif total_kbps >= 240:
            a_kbps = 64
        else:
            a_kbps = 48
        v_kbps = max(40, total_kbps - a_kbps)

        if eff_cap <= 0:
            if v_kbps < 300:
                eff_cap = 360
            elif v_kbps < 600:
                eff_cap = 480
        vf_args = ["-vf", f"scale=-2:'min(ih,{eff_cap})'"] if eff_cap > 0 else []

        tmp_dir = Path(tempfile.mkdtemp(prefix="kompress_2p_"))
        passlog = str(tmp_dir / "ffmpeg2pass")
        try:
            null_sink = "NUL" if os.name == "nt" else "/dev/null"
            cmd1 = [
                ffmpeg, "-y", "-hide_banner", "-i", str(src),
                "-c:v", codec, "-b:v", f"{v_kbps}k", "-pass", "1", "-passlogfile", passlog,
                "-preset", "medium", "-pix_fmt", "yuv420p",
                *vf_args, "-an", "-f", "null", null_sink,
            ]
            _run_ffmpeg_with_progress(cmd1, duration, progress_cb, 10.0, 48.0, f"Analyzing pass 1 ({v_kbps}k)")
            cmd2 = [
                ffmpeg, "-y", "-hide_banner", "-i", str(src),
                "-c:v", codec, "-b:v", f"{v_kbps}k", "-pass", "2", "-passlogfile", passlog,
                "-preset", "medium", "-pix_fmt", "yuv420p",
                *vf_args, *tag_args, "-c:a", "aac", "-b:a", f"{a_kbps}k",
                *meta_args, "-movflags", "+faststart", str(out_path),
            ]
            _run_ffmpeg_with_progress(cmd2, duration, progress_cb, 50.0, 96.0, f"Encoding pass 2 ({codec_label})")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return out_path, f"{codec_label} 2-pass {v_kbps}k + AAC {a_kbps}k"

    crf_map = (
        {"light": 26, "balanced": 30, "strong": 35}
        if codec == "libx265"
        else {"light": 23, "balanced": 28, "strong": 33}
    )
    a_map = {"light": "128k", "balanced": "96k", "strong": "64k"}
    crf = crf_map.get(preset, 28)
    abitrate = a_map.get(preset, "96k")
    vf_args = ["-vf", f"scale=-2:'min(ih,{eff_cap})'"] if eff_cap > 0 else []

    cmd = [
        ffmpeg, "-y", "-hide_banner", "-i", str(src),
        "-c:v", codec, "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p",
        *vf_args, *tag_args, "-c:a", "aac", "-b:a", abitrate,
        *meta_args, "-movflags", "+faststart", str(out_path),
    ]
    _run_ffmpeg_with_progress(cmd, duration, progress_cb, 10.0, 96.0, f"Compressing {codec_label} CRF {crf}")
    cap_note = f", max {eff_cap}p" if eff_cap > 0 else ""
    return out_path, f"{codec_label} CRF {crf} + AAC {abitrate}{cap_note}"


def _compress_audio(
    src: Path,
    out_dir: Path,
    preset: str,
    target_bytes: int,
    strip_metadata: bool,
    progress_cb: ProgressCallback,
) -> tuple[Path, str]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available for audio compression.")

    progress_cb(8.0, "Probing audio")
    duration, _, _ = _probe_media(ffmpeg, src)
    ext = src.suffix.lower()

    if preset == "target" and target_bytes > 0 and duration > 0.1:
        kbps = max(24, min(320, int((target_bytes * 8.0) / duration / 1000.0 * 0.94)))
    else:
        kbps = {"light": 192, "balanced": 128, "strong": 64}.get(preset, 128)

    if ext in (".wav", ".flac", ".aiff", ".aif", ".wma"):
        if preset == "strong":
            out_ext, codec_args, label = ".opus", ["-c:a", "libopus", "-b:a", f"{kbps}k"], f"Opus {kbps}k"
        else:
            out_ext, codec_args, label = ".mp3", ["-c:a", "libmp3lame", "-b:a", f"{kbps}k"], f"MP3 {kbps}k"
    elif ext == ".mp3":
        out_ext, codec_args, label = ".mp3", ["-c:a", "libmp3lame", "-b:a", f"{kbps}k"], f"MP3 {kbps}k"
    elif ext in (".m4a", ".aac"):
        out_ext, codec_args, label = ".m4a", ["-c:a", "aac", "-b:a", f"{kbps}k"], f"AAC {kbps}k"
    elif ext == ".opus":
        out_ext, codec_args, label = ".opus", ["-c:a", "libopus", "-b:a", f"{kbps}k"], f"Opus {kbps}k"
    elif ext == ".ogg":
        out_ext, codec_args, label = ".ogg", ["-c:a", "libvorbis", "-b:a", f"{kbps}k"], f"Vorbis {kbps}k"
    else:
        out_ext, codec_args, label = ".mp3", ["-c:a", "libmp3lame", "-b:a", f"{kbps}k"], f"MP3 {kbps}k"

    out_path = _unique_output_path(out_dir, src.stem, out_ext, avoid=src)
    meta_args = ["-map_metadata", "-1"] if strip_metadata else []
    cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-vn", *codec_args, *meta_args, str(out_path)]
    _run_ffmpeg_with_progress(cmd, duration, progress_cb, 12.0, 96.0, f"Encoding {label}")
    return out_path, label


def _optimize_pdf_images(doc: Any, max_dim: int, quality: int) -> int:
    from PIL import Image  # type: ignore

    replaced = 0
    seen_xrefs: set[int] = set()
    for page in doc:
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            smask = img_info[1] if len(img_info) > 1 else 0
            if xref in seen_xrefs or smask != 0:
                continue
            seen_xrefs.add(xref)
            try:
                base = doc.extract_image(xref)
                raw = base.get("image")
                w = int(base.get("width") or 0)
                h = int(base.get("height") or 0)
                if not raw or w < 80 or h < 80:
                    continue
                with Image.open(io.BytesIO(raw)) as pil_img:
                    if pil_img.mode not in ("RGB", "L"):
                        pil_img = pil_img.convert("RGB")
                    if max_dim > 0:
                        pil_img = _resize_image_max_dim(pil_img, max_dim)
                    buf = io.BytesIO()
                    pil_img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
                    new_bytes = buf.getvalue()
                if len(new_bytes) < len(raw):
                    page.replace_image(xref, stream=new_bytes)
                    replaced += 1
            except Exception:
                continue
    return replaced


def _compress_pdf(
    src: Path,
    out_dir: Path,
    preset: str,
    target_bytes: int,
    max_dim: int,
    progress_cb: ProgressCallback,
) -> tuple[Path, str]:
    import fitz  # type: ignore

    out_path = _unique_output_path(out_dir, src.stem, ".pdf", avoid=src)
    save_kw = {"garbage": 4, "deflate": True, "clean": True, "deflate_images": True, "deflate_fonts": True}

    if preset == "light":
        progress_cb(30.0, "Optimizing PDF structure")
        doc = fitz.open(src)
        try:
            doc.save(out_path, **save_kw)
        finally:
            doc.close()
        return out_path, "PDF deflate + garbage collect"

    if preset == "target" and target_bytes > 0:
        attempts = [
            (max_dim or 1600, 75),
            (min(max_dim, 1280) if max_dim else 1280, 62),
            (min(max_dim, 960) if max_dim else 960, 48),
            (min(max_dim, 720) if max_dim else 720, 34),
        ]
        last_method = "PDF optimized"
        for idx, (dim, q) in enumerate(attempts):
            progress_cb(20.0 + idx * 18.0, f"Trying PDF pass {idx + 1} (q={q})")
            doc = fitz.open(src)
            try:
                replaced = _optimize_pdf_images(doc, dim, q)
                doc.save(out_path, **save_kw)
            finally:
                doc.close()
            last_method = f"PDF q={q}, max {dim}px ({replaced} imgs)"
            if out_path.stat().st_size <= target_bytes:
                break
        return out_path, last_method

    dim = max_dim if max_dim > 0 else (1100 if preset == "strong" else 1600)
    q = 52 if preset == "strong" else 75
    progress_cb(25.0, "Recompressing PDF images")
    doc = fitz.open(src)
    try:
        replaced = _optimize_pdf_images(doc, dim, q)
        progress_cb(75.0, "Saving optimized PDF")
        doc.save(out_path, **save_kw)
    finally:
        doc.close()
    return out_path, f"PDF q={q}, max {dim}px ({replaced} images shrunk)"


def _compress_office(
    src: Path,
    out_dir: Path,
    preset: str,
    max_dim: int,
    progress_cb: ProgressCallback,
) -> tuple[Path, str]:
    from PIL import Image  # type: ignore

    out_path = _unique_output_path(out_dir, src.stem, src.suffix.lower(), avoid=src)
    q = {"light": 85, "balanced": 72, "strong": 50, "target": 58}.get(preset, 72)
    eff_dim = max_dim if max_dim > 0 else (1280 if preset == "strong" else 1920 if preset == "balanced" else 0)
    shrunk_imgs = 0

    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        infos = zin.infolist()
        total = max(1, len(infos))
        for idx, info in enumerate(infos):
            progress_cb(10.0 + (idx / total) * 84.0, f"Packing {info.filename.split('/')[-1]}")
            data = zin.read(info.filename)
            low = info.filename.lower().replace("\\", "/")
            is_media = any(low.startswith(p) for p in ("word/media/", "ppt/media/", "xl/media/"))
            ext = Path(low).suffix
            if is_media and ext in (".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif"):
                try:
                    with Image.open(io.BytesIO(data)) as pil_img:
                        pil_img.load()
                        if eff_dim > 0:
                            pil_img = _resize_image_max_dim(pil_img, eff_dim)
                        if ext in (".jpg", ".jpeg"):
                            cand = _encode_image_bytes(pil_img, "JPEG", q, preset, True, None)
                        elif ext == ".png":
                            cand = _encode_image_bytes(pil_img, "PNG", q, preset, True, None)
                        elif ext in (".tiff", ".tif"):
                            cand = _encode_image_bytes(pil_img, "TIFF", q, preset, True, None)
                        else:
                            cand = data
                        if len(cand) < len(data):
                            data = cand
                            shrunk_imgs += 1
                except Exception:
                    pass
            zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    return out_path, f"OOXML DEFLATE-9 ({shrunk_imgs} media shrunk)"


def _compress_text(src: Path, out_dir: Path, preset: str, output_mode: str, progress_cb: ProgressCallback) -> tuple[Path, str]:
    ext = src.suffix.lower()
    if output_mode in ("zip", "tar.xz"):
        return _pack_single_archive(src, out_dir, output_mode, progress_cb)

    raw_text = src.read_text(encoding="utf-8", errors="replace")
    progress_cb(45.0, "Minifying text")

    if ext == ".json":
        try:
            obj = json.loads(raw_text)
            minified = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
            out_path = _unique_output_path(out_dir, src.stem, ".json", avoid=src)
            out_path.write_text(minified, encoding="utf-8")
            return out_path, "JSON minified"
        except Exception:
            pass

    if ext in (".svg", ".xml", ".html", ".htm"):
        cleaned = re.sub(r"<!--.*?-->", "", raw_text, flags=re.DOTALL)
        cleaned = re.sub(r">\s+<", "><", cleaned).strip()
        out_path = _unique_output_path(out_dir, src.stem, ext, avoid=src)
        out_path.write_text(cleaned, encoding="utf-8")
        return out_path, f"{ext.lstrip('.').upper()} minified"

    # For generic text (.txt, .csv, .md, .log), archive with DEFLATE-9 (or tar.xz if requested)
    return _pack_single_archive(src, out_dir, "zip", progress_cb)


def _pack_single_archive(src: Path, out_dir: Path, fmt: str, progress_cb: ProgressCallback) -> tuple[Path, str]:
    progress_cb(25.0, f"Compressing to {fmt.upper()}")
    if fmt == "tar.xz":
        out_path = _unique_output_path(out_dir, src.stem, ".tar.xz", avoid=src)
        with tarfile.open(out_path, "w:xz", preset=9) as tf:
            tf.add(src, arcname=src.name)
        return out_path, "TAR.XZ (LZMA-9)"
    out_path = _unique_output_path(out_dir, src.stem, ".zip", avoid=src)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(src, arcname=src.name)
    return out_path, "ZIP (DEFLATE-9)"


def _compress_archive(src: Path, out_dir: Path, preset: str, output_mode: str, progress_cb: ProgressCallback) -> tuple[Path, str]:
    if output_mode == "tar.xz":
        return _pack_single_archive(src, out_dir, "tar.xz", progress_cb)
    if src.suffix.lower() == ".zip":
        progress_cb(20.0, "Recompressing ZIP")
        comp = zipfile.ZIP_LZMA if preset == "strong" else zipfile.ZIP_DEFLATED
        label = "ZIP (LZMA)" if preset == "strong" else "ZIP (DEFLATE-9)"
        out_path = _unique_output_path(out_dir, src.stem, ".zip", avoid=src)
        with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(out_path, "w", compression=comp, compresslevel=9 if comp == zipfile.ZIP_DEFLATED else None) as zout:
            infos = zin.infolist()
            total = max(1, len(infos))
            for idx, info in enumerate(infos):
                progress_cb(20.0 + (idx / total) * 74.0, f"Re-packing {info.filename.split('/')[-1]}")
                zout.writestr(info, zin.read(info.filename), compress_type=comp, compresslevel=9 if comp == zipfile.ZIP_DEFLATED else None)
        return out_path, label
    return _pack_single_archive(src, out_dir, "zip", progress_cb)


def compress_file(
    src: Path,
    out_dir: Path,
    options: dict[str, Any],
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(f"Source file not found: {src}")
    out_dir = Path(out_dir) if out_dir else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    preset = str(options.get("preset") or "balanced").lower()
    if preset not in ("light", "balanced", "strong", "target"):
        preset = "balanced"
    target_bytes = int(options.get("target_bytes") or 0)
    output_mode = str(options.get("output_mode") or "original").lower()
    video_codec = str(options.get("video_codec") or "h264").lower()
    max_dim = int(options.get("max_dim") or 0)
    strip_metadata = bool(options.get("strip_metadata", True))
    keep_smaller_only = bool(options.get("keep_smaller_only", True))

    category = detect_category(src)
    if output_mode in ("zip", "tar.xz"):
        out_path, method = _pack_single_archive(src, out_dir, output_mode, cb)
    elif category == "image":
        out_path, method = _compress_image(src, out_dir, preset, target_bytes, output_mode, max_dim, strip_metadata, cb)
    elif category == "video":
        out_path, method = _compress_video(src, out_dir, preset, target_bytes, video_codec, max_dim, strip_metadata, cb)
    elif category == "audio":
        out_path, method = _compress_audio(src, out_dir, preset, target_bytes, strip_metadata, cb)
    elif category == "pdf":
        out_path, method = _compress_pdf(src, out_dir, preset, target_bytes, max_dim, cb)
    elif category == "office":
        out_path, method = _compress_office(src, out_dir, preset, max_dim, cb)
    elif category == "text":
        out_path, method = _compress_text(src, out_dir, preset, output_mode, cb)
    elif category == "archive":
        out_path, method = _compress_archive(src, out_dir, preset, output_mode, cb)
    else:
        fmt = "tar.xz" if preset == "strong" else "zip"
        out_path, method = _pack_single_archive(src, out_dir, fmt, cb)

    kept_original = False
    if (
        keep_smaller_only
        and output_mode == "original"
        and out_path.is_file()
        and out_path.suffix.lower() == src.suffix.lower()
        and out_path.stat().st_size >= src.stat().st_size
    ):
        shutil.copy2(src, out_path)
        method = "Already optimal — kept original copy"
        kept_original = True

    cb(100.0, "Done")
    return _result_payload(src, out_path, category, method, started, kept_original=kept_original)


def pack_files(
    paths: list[Path],
    out_path: Path,
    fmt: str = "zip",
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()
    valid = [Path(p) for p in paths if Path(p).is_file()]
    if not valid:
        raise ValueError("No valid files to pack.")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    orig_total = sum(p.stat().st_size for p in valid)

    fmt = fmt.lower()
    if fmt == "tar.xz" or str(out_path).lower().endswith(".tar.xz"):
        with tarfile.open(out_path, "w:xz", preset=9) as tf:
            for i, p in enumerate(valid):
                cb(10.0 + (i / len(valid)) * 85.0, f"Packing {p.name}")
                tf.add(p, arcname=p.name)
        method = f"Packed {len(valid)} files (TAR.XZ LZMA-9)"
    else:
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for i, p in enumerate(valid):
                cb(10.0 + (i / len(valid)) * 85.0, f"Packing {p.name}")
                zf.write(p, arcname=p.name)
        method = f"Packed {len(valid)} files (ZIP DEFLATE-9)"

    new_sz = out_path.stat().st_size
    saved = orig_total - new_sz
    pct = (saved / orig_total * 100.0) if orig_total > 0 else 0.0
    cb(100.0, "Done")
    return {
        "output_path": str(out_path.resolve()),
        "output_filename": out_path.name,
        "category": "archive",
        "original_size": orig_total,
        "output_size": new_sz,
        "saved_bytes": saved,
        "saved_pct": round(pct, 1),
        "method": method,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
