"""100% offline, unlimited extractor for colors, signatures, QR/barcodes, document assets, video frames/subtitles, metadata, smart data, and Whisper speech-to-text."""

from __future__ import annotations

import base64
import colorsys
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import numpy as np

ProgressCallback = Callable[[float, str], None]

WHISPER_MODELS_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "Utility" / "whisper-models"

WHISPER_CATALOG: list[dict[str, Any]] = [
    {"id": "tiny", "label": "Tiny (~75 MB, Fastest)", "size_mb": 75, "repo": "Systran/faster-whisper-tiny"},
    {"id": "base", "label": "Base (~145 MB, Balanced)", "size_mb": 145, "repo": "Systran/faster-whisper-base"},
    {"id": "small", "label": "Small (~465 MB, High Accuracy)", "size_mb": 465, "repo": "Systran/faster-whisper-small"},
    {"id": "medium", "label": "Medium (~1.5 GB, Max Accuracy)", "size_mb": 1500, "repo": "Systran/faster-whisper-medium"},
]

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif", ".gif"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
PDF_EXTS = {".pdf"}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx"}
TEXT_EXTS = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".css", ".js", ".py"}

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(r"Stream #(\d+:\d+).*?Video:\s*([^,\n]+)(?:.*?,\s*(\d{2,5})x(\d{2,5}))?")
_AUDIO_STREAM_RE = re.compile(r"Stream #(\d+:\d+).*?Audio:\s*([^,\n]+)")
_SUB_STREAM_RE = re.compile(r"Stream #(\d+:\d+)(?:\(([^)]+)\))?:\s*Subtitle:\s*([^\s(,]+)")

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"\b(?:https?://|www\.)[^\s<>\"')\]]+", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?)\d{3,4}[\s.\-]?\d{3,4}(?!\w)")
_DATE_RE = re.compile(r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|(?:\d{1,2}\s+)?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{2,4})\b", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"(?:Rp\.?\s?|IDR\s?|USD\s?|\$|€|£)\s?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?")
_HANDLE_RE = re.compile(r"(?<![\w.])@[A-Za-z0-9_]{2,30}\b")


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


def _is_whisper_model_cached(model_id: str) -> bool:
    if not WHISPER_MODELS_DIR.exists():
        return False
    direct = WHISPER_MODELS_DIR / f"models--Systran--faster-whisper-{model_id}"
    if direct.exists():
        snaps = direct / "snapshots"
        if snaps.exists() and any(p.is_file() and p.name == "model.bin" for p in snaps.rglob("model.bin")):
            return True
    alt = WHISPER_MODELS_DIR / model_id
    return alt.exists() and (alt / "model.bin").is_file()


def list_whisper_models() -> list[dict[str, Any]]:
    return [
        {
            "id": m["id"],
            "label": m["label"],
            "size_mb": m["size_mb"],
            "cached": _is_whisper_model_cached(m["id"]),
        }
        for m in WHISPER_CATALOG
    ]


def extrak_engines_summary() -> list[dict[str, Any]]:
    engines: list[dict[str, Any]] = []
    try:
        import zxingcpp  # type: ignore  # noqa: F401

        engines.append({"name": "zxing-cpp QR & Barcodes", "available": True, "detail": "QR, EAN, UPC, Code128, DataMatrix, PDF417"})
    except Exception as exc:
        engines.append({"name": "zxing-cpp QR & Barcodes", "available": False, "detail": str(exc)})

    try:
        from PIL import Image  # type: ignore  # noqa: F401
        from scipy import ndimage  # type: ignore  # noqa: F401

        engines.append({"name": "Color & Signature (Pillow/SciPy)", "available": True, "detail": "K-means palette + illumination-corrected signature"})
    except Exception as exc:
        engines.append({"name": "Color & Signature (Pillow/SciPy)", "available": False, "detail": str(exc)})

    try:
        import faster_whisper  # type: ignore  # noqa: F401

        cached = sum(1 for m in list_whisper_models() if m["cached"])
        engines.append({"name": "Faster-Whisper Speech-to-Text", "available": True, "detail": f"INT8 CPU offline ({cached}/4 models cached)"})
    except Exception as exc:
        engines.append({"name": "Faster-Whisper Speech-to-Text", "available": False, "detail": str(exc)})

    try:
        import pymupdf  # type: ignore  # noqa: F401

        engines.append({"name": "PyMuPDF & Office Assets", "available": True, "detail": "PDF/DOCX/PPTX/XLSX images, tables, text, links, fonts"})
    except Exception as exc:
        engines.append({"name": "PyMuPDF & Office Assets", "available": False, "detail": str(exc)})

    ffmpeg = _find_ffmpeg()
    engines.append({
        "name": "FFmpeg Frames & Subtitles",
        "available": bool(ffmpeg),
        "detail": Path(ffmpeg).name if ffmpeg else "Not found",
    })

    engines.append({"name": "Metadata & Hash Inspector", "available": True, "detail": "EXIF, GPS, codecs, MD5 / SHA-1 / SHA-256"})
    return engines


def _unique_output_path(out_dir: Path, stem: str, suffix: str, avoid: Path | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    if not suffix.startswith("."):
        suffix = "." + suffix
    candidate = out_dir / f"{stem}{suffix}"
    n = 2
    while candidate.exists() or (avoid is not None and candidate.resolve() == avoid.resolve()):
        candidate = out_dir / f"{stem}_{n}{suffix}"
        n += 1
    return candidate


def _unique_dir(parent: Path, name: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    candidate = parent / name
    n = 2
    while candidate.exists():
        candidate = parent / f"{name}_{n}"
        n += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _apply_norm_crop(img: Any, crop: Any) -> Any:
    if not crop or not isinstance(crop, (list, tuple)) or len(crop) != 4:
        return img
    try:
        cx, cy, cw, ch = [float(v) for v in crop]
    except Exception:
        return img
    if cw <= 0.01 or ch <= 0.01:
        return img
    w, h = img.size
    x0 = max(0, min(w - 1, int(round(cx * w))))
    y0 = max(0, min(h - 1, int(round(cy * h))))
    x1 = max(x0 + 1, min(w, int(round((cx + cw) * w))))
    y1 = max(y0 + 1, min(h, int(round((cy + ch) * h))))
    return img.crop((x0, y0, x1, y1))


def _load_visual_image(src: Path, page_num: int = 1, dpi: int = 150) -> Any:
    from PIL import Image, ImageOps  # type: ignore

    _register_heif()
    if src.suffix.lower() == ".pdf":
        import pymupdf  # type: ignore

        doc = pymupdf.open(src)
        try:
            idx = max(0, min(len(doc) - 1, int(page_num) - 1))
            pix = doc[idx].get_pixmap(dpi=dpi, alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        finally:
            doc.close()
    with Image.open(src) as raw:
        img = ImageOps.exif_transpose(raw)
        img.load()
        return img.copy()


def _rgb_to_formats(r: int, g: int, b: int) -> dict[str, str]:
    r, g, b = max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b)))
    hx = f"#{r:02X}{g:02X}{b:02X}"
    h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    k = 1.0 - max(rf, gf, bf)
    if k >= 0.9999:
        c = m = y = 0.0
    else:
        c = (1.0 - rf - k) / (1.0 - k)
        m = (1.0 - gf - k) / (1.0 - k)
        y = (1.0 - bf - k) / (1.0 - k)
    return {
        "hex": hx,
        "rgb": f"rgb({r}, {g}, {b})",
        "hsl": f"hsl({int(round(h * 360))}, {int(round(s * 100))}%, {int(round(l * 100))}%)",
        "cmyk": f"cmyk({int(round(c * 100))}%, {int(round(m * 100))}%, {int(round(y * 100))}%, {int(round(k * 100))}%)",
    }


def _op_palette(src: Path, out_dir: Path, options: dict[str, Any], cb: ProgressCallback) -> dict[str, Any]:
    from PIL import Image, ImageDraw  # type: ignore

    cb(10.0, "Loading image for palette")
    count = max(3, min(16, int(options.get("count") or 6)))
    page_num = int(options.get("page") or 1)
    save_swatch = bool(options.get("save_swatch", False))

    img = _load_visual_image(src, page_num=page_num, dpi=150)
    img = _apply_norm_crop(img, options.get("crop"))
    img.thumbnail((180, 180), Image.Resampling.LANCZOS)
    rgba = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    mask = rgba[:, :, 3] > 128
    pixels = rgba[:, :, :3][mask].astype(np.float32)
    if len(pixels) == 0:
        pixels = rgba[:, :, :3].reshape(-1, 3).astype(np.float32)

    cb(35.0, f"Clustering {count} dominant colors")
    k = min(count, max(1, len(np.unique(pixels.reshape(-1, 3), axis=0))))
    rng = np.random.default_rng(42)

    # K-means++ initialization for deterministic, distinct swatches
    first_idx = int(rng.integers(0, len(pixels)))
    centers = [pixels[first_idx]]
    for _ in range(1, k):
        dists = np.min(np.stack([np.sum((pixels - c) ** 2, axis=1) for c in centers], axis=1), axis=1)
        total = float(dists.sum())
        if total <= 1e-6:
            centers.append(pixels[int(rng.integers(0, len(pixels)))])
        else:
            probs = dists / total
            centers.append(pixels[int(rng.choice(len(pixels), p=probs))])
    centers_arr = np.stack(centers, axis=0)

    labels = np.zeros(len(pixels), dtype=np.int32)
    for _ in range(14):
        dists = np.sum((pixels[:, None, :] - centers_arr[None, :, :]) ** 2, axis=2)
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for ci in range(k):
            pts = pixels[labels == ci]
            if len(pts) > 0:
                centers_arr[ci] = pts.mean(axis=0)

    counts = np.bincount(labels, minlength=k)
    order = np.argsort(-counts)
    total_px = float(max(1, counts.sum()))

    colors: list[dict[str, Any]] = []
    for ci in order:
        if counts[ci] == 0:
            continue
        r, g, b = [int(round(v)) for v in centers_arr[ci]]
        fmts = _rgb_to_formats(r, g, b)
        colors.append({**fmts, "pct": round(float(counts[ci]) / total_px * 100.0, 1)})

    css_lines = [":root {"] + [f"  --color-{i + 1}: {c['hex']};" for i, c in enumerate(colors)] + ["}"]
    css_vars = "\n".join(css_lines)
    json_palette = json.dumps(colors, indent=2)

    out_path_str = ""
    if save_swatch and colors:
        cb(80.0, "Rendering PNG swatch card")
        sw_w = 140
        card_w = sw_w * len(colors)
        card_h = 160
        card = Image.new("RGB", (card_w, card_h), (245, 240, 232))
        draw = ImageDraw.Draw(card)
        for i, c in enumerate(colors):
            x0 = i * sw_w
            h_hex = c["hex"].lstrip("#")
            rgb = (int(h_hex[0:2], 16), int(h_hex[2:4], 16), int(h_hex[4:6], 16))
            draw.rectangle([x0, 0, x0 + sw_w - 1, 110], fill=rgb)
            draw.rectangle([x0, 0, x0 + sw_w - 1, card_h - 1], outline=(60, 50, 40))
            draw.text((x0 + 8, 118), c["hex"], fill=(30, 25, 20))
            draw.text((x0 + 8, 136), f"{c['pct']:.1f}%", fill=(95, 85, 75))
        out_path = _unique_output_path(out_dir, f"{src.stem}_palette", ".png", avoid=src)
        card.save(out_path, format="PNG")
        out_path_str = str(out_path.resolve())

    cb(100.0, "Done")
    return {
        "op": "palette",
        "colors": colors,
        "count": len(colors),
        "css_vars": css_vars,
        "json_palette": json_palette,
        "output_path": out_path_str,
        "output_filename": Path(out_path_str).name if out_path_str else "",
    }


def _op_signature(src: Path, out_dir: Path, options: dict[str, Any], cb: ProgressCallback) -> dict[str, Any]:
    from PIL import Image  # type: ignore
    from scipy import ndimage  # type: ignore

    cb(10.0, "Loading signature scan")
    sensitivity = max(5.0, min(95.0, float(options.get("sensitivity") or 50.0)))
    ink_color = str(options.get("ink_color") or "black").lower()
    auto_crop = bool(options.get("auto_crop", True))
    smooth = bool(options.get("smooth", True))

    img = _load_visual_image(src, page_num=int(options.get("page") or 1), dpi=200)
    img = _apply_norm_crop(img, options.get("crop"))
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape

    cb(35.0, "Removing paper background")
    sigma = max(12.0, min(60.0, min(w, h) * 0.045))
    bg = np.stack([ndimage.gaussian_filter(rgb[:, :, c], sigma=sigma, mode="nearest") for c in range(3)], axis=2)

    luma = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    bg_luma = 0.299 * bg[:, :, 0] + 0.587 * bg[:, :, 1] + 0.114 * bg[:, :, 2]

    dark_diff = np.clip(bg_luma - luma, 0.0, 255.0)
    chroma_diff = np.max(np.abs(bg - rgb), axis=2)
    ink_score = np.maximum(dark_diff, chroma_diff * 0.92)

    # Higher sensitivity => lower threshold (captures fainter pen strokes)
    low_thr = max(6.0, 62.0 - sensitivity * 0.56)
    high_thr = low_thr + 28.0
    alpha = np.clip((ink_score - low_thr) / (high_thr - low_thr), 0.0, 1.0)
    if smooth:
        alpha = ndimage.gaussian_filter(alpha, sigma=0.45)
        alpha = np.clip((alpha - 0.08) / 0.84, 0.0, 1.0)
    alpha_u8 = (alpha * 255.0).astype(np.uint8)

    cb(68.0, "Recoloring ink cleanly")
    if ink_color == "black":
        out_rgb = np.broadcast_to(np.array([12, 12, 15], dtype=np.uint8), (h, w, 3)).copy()
    elif ink_color == "blue":
        out_rgb = np.broadcast_to(np.array([18, 52, 148], dtype=np.uint8), (h, w, 3)).copy()
    elif ink_color == "red":
        out_rgb = np.broadcast_to(np.array([175, 28, 32], dtype=np.uint8), (h, w, 3)).copy()
    else:
        # Decontaminated original ink color relative to paper illumination
        safe_bg = np.maximum(bg, 32.0)
        decontam = np.clip((rgb / safe_bg) * 235.0, 0.0, 255.0)
        out_rgb = decontam.astype(np.uint8)

    rgba = np.dstack([out_rgb, alpha_u8])
    out_img = Image.fromarray(rgba, mode="RGBA")

    if auto_crop:
        ys, xs = np.where(alpha_u8 > 14)
        if len(xs) > 0 and len(ys) > 0:
            pad = 12
            x0 = max(0, int(xs.min()) - pad)
            y0 = max(0, int(ys.min()) - pad)
            x1 = min(w, int(xs.max()) + 1 + pad)
            y1 = min(h, int(ys.max()) + 1 + pad)
            out_img = out_img.crop((x0, y0, x1, y1))

    out_path = _unique_output_path(out_dir, f"{src.stem}_signature", ".png", avoid=src)
    cb(90.0, "Saving transparent PNG")
    out_img.save(out_path, format="PNG")
    cb(100.0, "Done")
    return {
        "op": "signature",
        "output_path": str(out_path.resolve()),
        "output_filename": out_path.name,
        "output_size": out_path.stat().st_size,
        "width": out_img.width,
        "height": out_img.height,
        "ink_color": ink_color,
    }


def _classify_qr_payload(text: str) -> tuple[str, str]:
    s = text.strip()
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return "url", s
    if s.upper().startswith("WIFI:"):
        m_ssid = re.search(r"S:([^;]*)", s)
        m_pass = re.search(r"P:([^;]*)", s)
        m_type = re.search(r"T:([^;]*)", s)
        ssid = m_ssid.group(1) if m_ssid else "?"
        pw = m_pass.group(1) if m_pass else ""
        sec = m_type.group(1) if m_type else "WPA"
        return "wifi", f"Wi-Fi '{ssid}' ({sec})" + (f" · Password: {pw}" if pw else "")
    if low.startswith("mailto:") or _EMAIL_RE.fullmatch(s):
        return "email", s
    if low.startswith("tel:"):
        return "phone", s
    if "BEGIN:VCARD" in s.upper():
        m_fn = re.search(r"FN:(.+)", s)
        return "vcard", f"Contact: {m_fn.group(1).strip()}" if m_fn else "vCard Contact"
    return "text", s


def _op_qr(src: Path, _out_dir: Path, options: dict[str, Any], cb: ProgressCallback) -> dict[str, Any]:
    import zxingcpp  # type: ignore
    from PIL import Image, ImageOps  # type: ignore

    cb(12.0, "Scanning for QR & barcodes")
    codes: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()

    def _scan_image(pil_img: Any, page_no: int) -> None:
        results = zxingcpp.read_barcodes(pil_img)
        if not results:
            # Retry with 2x upscaled contrast-normalized grayscale for small/faint codes
            gray = ImageOps.autocontrast(pil_img.convert("L"))
            up = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.BICUBIC)
            results = zxingcpp.read_barcodes(up)
        for r in results:
            txt = r.text or ""
            fmt = str(r.format).replace("BarcodeFormat.", "")
            key = (fmt, txt, page_no)
            if key in seen or not txt:
                continue
            seen.add(key)
            kind, summary = _classify_qr_payload(txt)
            codes.append({"format": fmt, "text": txt, "kind": kind, "summary": summary, "page": page_no})

    if src.suffix.lower() == ".pdf":
        import pymupdf  # type: ignore

        doc = pymupdf.open(src)
        try:
            max_pages = min(len(doc), 10)
            for i in range(max_pages):
                cb(15.0 + (i / max(1, max_pages)) * 80.0, f"Scanning PDF page {i + 1}/{max_pages}")
                pix = doc[i].get_pixmap(dpi=200, alpha=False)
                pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                _scan_image(pil_img, i + 1)
        finally:
            doc.close()
    else:
        img = _load_visual_image(src)
        img = _apply_norm_crop(img, options.get("crop"))
        _scan_image(img, 1)

    cb(100.0, "Done")
    return {"op": "qr", "codes": codes, "count": len(codes)}


def _extract_smart_data(text: str) -> dict[str, Any]:
    def _dedupe(items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for it in items:
            s = it.strip().rstrip(".,;:")
            k = s.lower()
            if s and k not in seen:
                seen.add(k)
                out.append(s)
        return out

    emails = _dedupe(_EMAIL_RE.findall(text))
    urls = _dedupe(_URL_RE.findall(text))
    raw_phones = _PHONE_RE.findall(text)
    phones = _dedupe([p for p in raw_phones if 7 <= sum(ch.isdigit() for ch in p) <= 15])
    dates = _dedupe(_DATE_RE.findall(text))
    amounts = _dedupe(_AMOUNT_RE.findall(text))
    handles = _dedupe([h for h in _HANDLE_RE.findall(text) if not any(h in e for e in emails)])

    lines: list[str] = []
    for label, arr in [
        ("Emails", emails),
        ("URLs", urls),
        ("Phones", phones),
        ("Dates", dates),
        ("Amounts", amounts),
        ("Handles", handles),
    ]:
        if arr:
            lines.append(f"=== {label} ({len(arr)}) ===")
            lines.extend(arr)
            lines.append("")

    summary = "\n".join(lines).strip() if lines else "No emails, URLs, phones, dates, amounts, or handles found."
    return {
        "emails": emails,
        "urls": urls,
        "phones": phones,
        "dates": dates,
        "amounts": amounts,
        "handles": handles,
        "total_count": len(emails) + len(urls) + len(phones) + len(dates) + len(amounts) + len(handles),
        "summary_text": summary,
    }


def _read_text_from_file(src: Path) -> str:
    ext = src.suffix.lower()
    if ext == ".pdf":
        import pymupdf  # type: ignore

        doc = pymupdf.open(src)
        try:
            return "\n\n".join(p.get_text("text") for p in doc)
        finally:
            doc.close()
    if ext == ".docx":
        import docx  # type: ignore

        d = docx.Document(str(src))
        parts = [p.text for p in d.paragraphs if p.text]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    if ext == ".pptx":
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(src))
        parts: list[str] = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
                if shape.has_table:
                    for row in shape.table.rows:
                        parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    if ext == ".xlsx":
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(str(src), data_only=True, read_only=True)
        parts = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) for v in row if v is not None]
                if vals:
                    parts.append(" | ".join(vals))
        wb.close()
        return "\n".join(parts)
    return src.read_text(encoding="utf-8", errors="replace")


def _op_smart_data(src: Path | None, text_b64: str, cb: ProgressCallback) -> dict[str, Any]:
    cb(20.0, "Scanning text patterns")
    if text_b64:
        raw = base64.b64decode(text_b64.encode("ascii")).decode("utf-8", errors="replace")
    elif src and src.is_file():
        raw = _read_text_from_file(src)
    else:
        raw = ""
    res = _extract_smart_data(raw)
    cb(100.0, "Done")
    return {"op": "smart_data", **res}


def _op_doc_assets(src: Path, out_dir: Path, options: dict[str, Any], cb: ProgressCallback) -> dict[str, Any]:
    want_images = bool(options.get("extract_images", True))
    want_tables = bool(options.get("extract_tables", True))
    want_text = bool(options.get("extract_text", True))
    want_links = bool(options.get("extract_links", True))

    ext = src.suffix.lower()
    assets_dir = _unique_dir(out_dir, f"{src.stem}_extracted") if (want_images or want_tables or want_text) else out_dir
    images_out: list[str] = []
    tables_out: list[str] = []
    links: list[str] = []
    fonts: list[str] = []
    full_text = ""

    if ext == ".pdf":
        import pymupdf  # type: ignore

        doc = pymupdf.open(src)
        try:
            seen_xrefs: set[int] = set()
            seen_fonts: set[str] = set()
            seen_links: set[str] = set()
            text_parts: list[str] = []

            if want_images:
                img_dir = assets_dir / "images"
                img_dir.mkdir(parents=True, exist_ok=True)
            if want_tables:
                tbl_dir = assets_dir / "tables"
                tbl_dir.mkdir(parents=True, exist_ok=True)

            total_pages = max(1, len(doc))
            for pi, page in enumerate(doc):
                cb(10.0 + (pi / total_pages) * 80.0, f"Extracting PDF page {pi + 1}/{total_pages}")
                if want_text:
                    text_parts.append(page.get_text("text"))
                if want_links:
                    for lnk in page.get_links() or []:
                        uri = lnk.get("uri")
                        if uri and uri not in seen_links:
                            seen_links.add(uri)
                            links.append(uri)
                    for f in page.get_fonts() or []:
                        fname = str(f[3]) if len(f) > 3 else ""
                        if fname and fname not in seen_fonts:
                            seen_fonts.add(fname)
                            fonts.append(fname)
                if want_images:
                    for img_info in page.get_images(full=True):
                        xref = img_info[0]
                        if xref in seen_xrefs:
                            continue
                        seen_xrefs.add(xref)
                        try:
                            base = doc.extract_image(xref)
                            img_bytes = base.get("image")
                            img_ext = base.get("ext") or "png"
                            if img_bytes:
                                dest = img_dir / f"p{pi + 1}_img{len(images_out) + 1}.{img_ext}"
                                dest.write_bytes(img_bytes)
                                images_out.append(str(dest.resolve()))
                        except Exception:
                            continue
                if want_tables:
                    try:
                        found_tables = page.find_tables()
                        for ti, tbl in enumerate(found_tables.tables or []):
                            rows = tbl.extract()
                            if rows:
                                dest = tbl_dir / f"p{pi + 1}_table{ti + 1}.csv"
                                with dest.open("w", encoding="utf-8-sig", newline="") as fp:
                                    writer = csv.writer(fp)
                                    writer.writerows(rows)
                                tables_out.append(str(dest.resolve()))
                    except Exception:
                        continue
            full_text = "\n\n".join(text_parts)
        finally:
            doc.close()

    elif ext in OFFICE_EXTS:
        cb(20.0, f"Extracting {ext.upper()} media & content")
        if want_images:
            img_dir = assets_dir / "images"
            with zipfile.ZipFile(src, "r") as zf:
                for info in zf.infolist():
                    low = info.filename.lower().replace("\\", "/")
                    if any(low.startswith(p) for p in ("word/media/", "ppt/media/", "xl/media/")) and not info.is_dir():
                        img_dir.mkdir(parents=True, exist_ok=True)
                        dest = img_dir / Path(info.filename).name
                        dest.write_bytes(zf.read(info.filename))
                        images_out.append(str(dest.resolve()))
        if want_tables:
            tbl_dir = assets_dir / "tables"
            if ext == ".docx":
                import docx  # type: ignore

                d = docx.Document(str(src))
                for ti, t in enumerate(d.tables):
                    tbl_dir.mkdir(parents=True, exist_ok=True)
                    dest = tbl_dir / f"table_{ti + 1}.csv"
                    with dest.open("w", encoding="utf-8-sig", newline="") as fp:
                        w = csv.writer(fp)
                        for row in t.rows:
                            w.writerow([c.text.strip() for c in row.cells])
                    tables_out.append(str(dest.resolve()))
            elif ext == ".pptx":
                from pptx import Presentation  # type: ignore

                prs = Presentation(str(src))
                for si, slide in enumerate(prs.slides):
                    for shape in slide.shapes:
                        if shape.has_table:
                            tbl_dir.mkdir(parents=True, exist_ok=True)
                            dest = tbl_dir / f"slide{si + 1}_table{len(tables_out) + 1}.csv"
                            with dest.open("w", encoding="utf-8-sig", newline="") as fp:
                                w = csv.writer(fp)
                                for row in shape.table.rows:
                                    w.writerow([c.text.strip() for c in row.cells])
                            tables_out.append(str(dest.resolve()))
            elif ext == ".xlsx":
                import openpyxl  # type: ignore

                wb = openpyxl.load_workbook(str(src), data_only=True, read_only=True)
                for ws in wb.worksheets:
                    tbl_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = re.sub(r"[^A-Za-z0-9_\-]", "_", ws.title) or "sheet"
                    dest = tbl_dir / f"{safe_name}.csv"
                    with dest.open("w", encoding="utf-8-sig", newline="") as fp:
                        w = csv.writer(fp)
                        for row in ws.iter_rows(values_only=True):
                            w.writerow(["" if v is None else str(v) for v in row])
                    tables_out.append(str(dest.resolve()))
                wb.close()
        if want_text or want_links:
            full_text = _read_text_from_file(src)
    else:
        full_text = _read_text_from_file(src)

    text_file = ""
    if want_text and full_text.strip():
        tf = assets_dir / f"{src.stem}_text.txt"
        tf.write_text(full_text, encoding="utf-8")
        text_file = str(tf.resolve())

    smart = _extract_smart_data(full_text)
    if want_links:
        for u in smart["urls"]:
            if u not in links:
                links.append(u)

    cb(100.0, "Done")
    return {
        "op": "doc_assets",
        "output_dir": str(assets_dir.resolve()),
        "text_file": text_file,
        "image_count": len(images_out),
        "table_count": len(tables_out),
        "link_count": len(links),
        "font_count": len(fonts),
        "images": images_out[:50],
        "tables": tables_out[:50],
        "links": links[:100],
        "fonts": sorted(fonts)[:100],
        "text": full_text[:12000],
        "text_truncated": len(full_text) > 12000,
        "smart_data": smart,
    }


def _probe_ffmpeg_info(ffmpeg: str, src: Path) -> tuple[str, float, list[tuple[str, str, str]]]:
    res = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(src)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        **_subprocess_kwargs(),
    )
    txt = res.stderr or ""
    dur = 0.0
    dm = _DURATION_RE.search(txt)
    if dm:
        dur = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
    subs = [(m.group(1), m.group(2) or "und", m.group(3)) for m in _SUB_STREAM_RE.finditer(txt)]
    return txt, dur, subs


def _op_video_extract(src: Path, out_dir: Path, options: dict[str, Any], cb: ProgressCallback) -> dict[str, Any]:
    from PIL import Image, ImageDraw  # type: ignore

    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available.")

    mode = str(options.get("mode") or "keyframes").lower()
    cb(8.0, "Probing video")
    _stderr, duration, subs = _probe_ffmpeg_info(ffmpeg, src)

    if mode == "subtitles":
        if not subs:
            return {"op": "video_extract", "mode": mode, "files": [], "count": 0, "summary": "No embedded subtitle tracks found in this video."}
        saved: list[str] = []
        for idx, (stream_id, lang, codec) in enumerate(subs):
            if codec.lower() in ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle"):
                continue
            cb(20.0 + (idx / len(subs)) * 70.0, f"Extracting subtitle {lang} ({stream_id})")
            dest = _unique_output_path(out_dir, f"{src.stem}_{lang}_sub{idx + 1}", ".srt", avoid=src)
            r = subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-i", str(src), "-map", stream_id, str(dest)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **_subprocess_kwargs(),
            )
            if r.returncode == 0 and dest.is_file() and dest.stat().st_size > 0:
                saved.append(str(dest.resolve()))
        cb(100.0, "Done")
        return {
            "op": "video_extract",
            "mode": mode,
            "output_path": saved[0] if saved else "",
            "output_dir": str(out_dir.resolve()),
            "files": saved,
            "count": len(saved),
            "summary": f"Extracted {len(saved)} subtitle track(s)." if saved else "Only image-based subtitle tracks were found (not convertible to .srt).",
        }

    if mode == "frame_at":
        ts = str(options.get("timestamp") or "00:00:01").strip()
        dest = _unique_output_path(out_dir, f"{src.stem}_frame", ".png", avoid=src)
        cb(45.0, f"Extracting frame at {ts}")
        r = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-ss", ts, "-i", str(src), "-frames:v", "1", str(dest)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **_subprocess_kwargs(),
        )
        if r.returncode != 0 or not dest.is_file():
            raise RuntimeError(f"Could not extract frame at {ts}: {(r.stderr or '')[-300:]}")
        cb(100.0, "Done")
        return {
            "op": "video_extract",
            "mode": mode,
            "output_path": str(dest.resolve()),
            "output_filename": dest.name,
            "output_dir": str(out_dir.resolve()),
            "files": [str(dest.resolve())],
            "count": 1,
            "summary": f"Saved frame at {ts} → {dest.name}",
        }

    # keyframes + contact sheet
    interval = max(0.5, float(options.get("interval_sec") or 0))
    if interval <= 0:
        interval = max(1.0, duration / 12.0) if duration > 0 else 2.0
    max_frames = min(24, max(2, int(options.get("max_frames") or 12)))
    frames_dir = _unique_dir(out_dir, f"{src.stem}_frames")

    cb(25.0, "Extracting keyframes")
    fps_expr = f"1/{interval:.3f}"
    r = subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-i", str(src),
            "-vf", f"fps={fps_expr},scale=640:-2",
            "-frames:v", str(max_frames),
            str(frames_dir / "frame_%02d.png"),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **_subprocess_kwargs(),
    )
    frame_files = sorted(str(p.resolve()) for p in frames_dir.glob("frame_*.png"))
    if not frame_files:
        raise RuntimeError(f"No frames extracted: {(r.stderr or '')[-300:]}")

    cb(80.0, "Building contact sheet")
    tw, th = 320, 180
    cols = min(4, len(frame_files))
    rows = math.ceil(len(frame_files) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for i, fp in enumerate(frame_files):
        with Image.open(fp) as im:
            thumb = im.convert("RGB")
            thumb.thumbnail((tw, th), Image.Resampling.LANCZOS)
            cx = (i % cols) * tw + (tw - thumb.width) // 2
            cy = (i // cols) * th + (th - thumb.height) // 2
            sheet.paste(thumb, (cx, cy))
            ts_sec = int(i * interval)
            mm, ss = divmod(ts_sec, 60)
            draw.rectangle([(i % cols) * tw + 4, (i // cols) * th + 4, (i % cols) * tw + 54, (i // cols) * th + 22], fill=(0, 0, 0))
            draw.text(((i % cols) * tw + 9, (i // cols) * th + 7), f"{mm:02d}:{ss:02d}", fill=(255, 255, 255))

    sheet_path = frames_dir / "contact_sheet.png"
    sheet.save(sheet_path, format="PNG")
    cb(100.0, "Done")
    return {
        "op": "video_extract",
        "mode": "keyframes",
        "output_path": str(sheet_path.resolve()),
        "output_filename": sheet_path.name,
        "output_dir": str(frames_dir.resolve()),
        "files": frame_files + [str(sheet_path.resolve())],
        "count": len(frame_files),
        "summary": f"Extracted {len(frame_files)} frames + contact_sheet.png into {frames_dir.name}",
    }


def _rational_to_float(val: Any) -> float:
    try:
        return float(val)
    except Exception:
        return float(val[0]) / float(val[1])


def _gps_to_decimal(gps_info: dict[Any, Any]) -> tuple[float, float] | None:
    try:
        lat_vals = gps_info.get(2)
        lat_ref = gps_info.get(1)
        lon_vals = gps_info.get(4)
        lon_ref = gps_info.get(3)
        if not lat_vals or not lon_vals:
            return None
        lat = _rational_to_float(lat_vals[0]) + _rational_to_float(lat_vals[1]) / 60.0 + _rational_to_float(lat_vals[2]) / 3600.0
        lon = _rational_to_float(lon_vals[0]) + _rational_to_float(lon_vals[1]) / 60.0 + _rational_to_float(lon_vals[2]) / 3600.0
        if str(lat_ref).upper() == "S":
            lat = -lat
        if str(lon_ref).upper() == "W":
            lon = -lon
        return round(lat, 6), round(lon, 6)
    except Exception:
        return None


def _op_metadata(src: Path, _out_dir: Path, cb: ProgressCallback) -> dict[str, Any]:
    cb(15.0, "Computing file hashes")
    st = src.stat()
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    sha256 = hashlib.sha256()
    with src.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            md5.update(chunk)
            sha1.update(chunk)
            sha256.update(chunk)

    sections: list[dict[str, Any]] = [
        {
            "title": "File & Hashes",
            "items": [
                {"key": "Name", "value": src.name},
                {"key": "Extension", "value": src.suffix.lower() or "(none)"},
                {"key": "Size", "value": f"{st.st_size:,} bytes ({st.st_size / 1024 / 1024:.2f} MB)" if st.st_size >= 1024 * 1024 else f"{st.st_size:,} bytes"},
                {"key": "Modified", "value": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")},
                {"key": "MD5", "value": md5.hexdigest()},
                {"key": "SHA-1", "value": sha1.hexdigest()},
                {"key": "SHA-256", "value": sha256.hexdigest()},
            ],
        }
    ]

    ext = src.suffix.lower()
    if ext in IMAGE_EXTS:
        cb(55.0, "Reading image EXIF & GPS")
        from PIL import ExifTags, Image  # type: ignore

        _register_heif()
        with Image.open(src) as img:
            img_items = [
                {"key": "Format", "value": str(img.format or ext.lstrip(".").upper())},
                {"key": "Dimensions", "value": f"{img.width} × {img.height} px"},
                {"key": "Color Mode", "value": img.mode},
                {"key": "DPI", "value": str(img.info.get("dpi", "n/a"))},
                {"key": "ICC Profile", "value": "Yes" if img.info.get("icc_profile") else "No"},
            ]
            sections.append({"title": "Image Properties", "items": img_items})

            exif_items: list[dict[str, str]] = []
            try:
                exif = img.getexif()
                if exif:
                    for tag_id, val in exif.items():
                        tag_name = str(ExifTags.TAGS.get(tag_id, tag_id))
                        if tag_name == "GPSInfo":
                            continue
                        val_str = str(val)
                        if len(val_str) > 120:
                            val_str = val_str[:117] + "…"
                        exif_items.append({"key": tag_name, "value": val_str})
                    gps_ifd = exif.get_ifd(0x8825) if hasattr(exif, "get_ifd") else None
                    if gps_ifd:
                        coords = _gps_to_decimal(gps_ifd)
                        if coords:
                            lat, lon = coords
                            exif_items.append({"key": "GPS Coordinates", "value": f"{lat}, {lon}"})
                            exif_items.append({"key": "Google Maps", "value": f"https://maps.google.com/?q={lat},{lon}"})
            except Exception:
                pass
            if exif_items:
                sections.append({"title": "EXIF & GPS", "items": exif_items[:40]})

    elif ext in VIDEO_EXTS or ext in AUDIO_EXTS:
        cb(55.0, "Probing media streams")
        ffmpeg = _find_ffmpeg()
        if ffmpeg:
            stderr, dur, subs = _probe_ffmpeg_info(ffmpeg, src)
            m_items = [{"key": "Duration", "value": f"{dur:.2f} s"}]
            bm = re.search(r"bitrate:\s*([^\n,]+)", stderr)
            if bm:
                m_items.append({"key": "Bitrate", "value": bm.group(1).strip()})
            for vm in _VIDEO_STREAM_RE.finditer(stderr):
                res = f" {vm.group(3)}×{vm.group(4)}" if vm.group(3) else ""
                m_items.append({"key": f"Video {vm.group(1)}", "value": f"{vm.group(2).strip()}{res}"})
            for am in _AUDIO_STREAM_RE.finditer(stderr):
                m_items.append({"key": f"Audio {am.group(1)}", "value": am.group(2).strip()})
            if subs:
                m_items.append({"key": "Subtitles", "value": f"{len(subs)} track(s): " + ", ".join(f"{l} ({c})" for _, l, c in subs)})
            sections.append({"title": "Media Streams", "items": m_items})

    elif ext == ".pdf":
        cb(55.0, "Reading PDF properties")
        import pymupdf  # type: ignore

        doc = pymupdf.open(src)
        try:
            pdf_items = [
                {"key": "Pages", "value": str(len(doc))},
                {"key": "Encrypted", "value": "Yes" if doc.is_encrypted else "No"},
            ]
            for k, v in (doc.metadata or {}).items():
                if v:
                    pdf_items.append({"key": k.capitalize(), "value": str(v)})
            sections.append({"title": "PDF Metadata", "items": pdf_items})
        finally:
            doc.close()

    elif ext in OFFICE_EXTS or ext == ".zip":
        cb(55.0, "Inspecting archive entries")
        with zipfile.ZipFile(src, "r") as zf:
            names = zf.namelist()
            media = [n for n in names if "/media/" in n.lower()]
            sections.append({
                "title": "Container Contents",
                "items": [
                    {"key": "Entries", "value": str(len(names))},
                    {"key": "Embedded Media", "value": str(len(media))},
                ],
            })

    report_lines: list[str] = []
    for sec in sections:
        report_lines.append(f"=== {sec['title']} ===")
        for it in sec["items"]:
            report_lines.append(f"{it['key']:<18}: {it['value']}")
        report_lines.append("")

    cb(100.0, "Done")
    return {
        "op": "metadata",
        "sections": sections,
        "md5": md5.hexdigest(),
        "sha1": sha1.hexdigest(),
        "sha256": sha256.hexdigest(),
        "report_text": "\n".join(report_lines).strip(),
    }


def _fmt_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_vtt_ts(seconds: float) -> str:
    return _fmt_srt_ts(seconds).replace(",", ".")


def _fmt_short_ts(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60.0)
    return f"{int(m):02d}:{s:04.1f}"


def transcribe_media(
    src: Path | str,
    out_dir: Path | str,
    options: dict[str, Any],
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()
    src_path = Path(src)
    if not src_path.is_file():
        raise FileNotFoundError(f"Media file not found: {src_path}")
    out_path_dir = Path(out_dir) if out_dir else src_path.parent
    out_path_dir.mkdir(parents=True, exist_ok=True)

    model_id = str(options.get("model") or "base").lower()
    if model_id not in {m["id"] for m in WHISPER_CATALOG}:
        model_id = "base"
    language = str(options.get("language") or "auto").lower()
    lang_arg = None if language in ("", "auto") else language
    output_format = str(options.get("output_format") or "txt").lower()

    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required to decode audio/video for transcription.")

    WHISPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="extrak_stt_"))
    wav_path = tmp_dir / "audio_16k.wav"

    try:
        cb(5.0, "Extracting 16 kHz audio track")
        r = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-i", str(src_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, **_subprocess_kwargs(),
        )
        if r.returncode != 0 or not wav_path.is_file():
            raise RuntimeError(f"Could not extract audio track: {(r.stderr or '')[-300:]}")

        _, duration, _ = _probe_ffmpeg_info(ffmpeg, wav_path)

        cached = _is_whisper_model_cached(model_id)
        cb(12.0, f"Loading Whisper '{model_id}'" + ("" if cached else " (downloading once locally…)"))
        from faster_whisper import WhisperModel  # type: ignore

        model = WhisperModel(
            model_id,
            device="cpu",
            compute_type="int8",
            cpu_threads=min(8, os.cpu_count() or 4),
            download_root=str(WHISPER_MODELS_DIR),
        )

        cb(20.0, "Transcribing speech locally")
        segments_iter, info = model.transcribe(
            str(wav_path),
            language=lang_arg,
            beam_size=5,
            vad_filter=True,
        )

        plain_parts: list[str] = []
        ts_lines: list[str] = []
        srt_blocks: list[str] = []
        vtt_blocks: list[str] = ["WEBVTT", ""]

        seg_idx = 0
        for seg in segments_iter:
            txt = (seg.text or "").strip()
            if not txt:
                continue
            seg_idx += 1
            plain_parts.append(txt)
            ts_lines.append(f"[{_fmt_short_ts(seg.start)} - {_fmt_short_ts(seg.end)}] {txt}")
            srt_blocks.append(f"{seg_idx}\n{_fmt_srt_ts(seg.start)} --> {_fmt_srt_ts(seg.end)}\n{txt}\n")
            vtt_blocks.append(f"{_fmt_vtt_ts(seg.start)} --> {_fmt_vtt_ts(seg.end)}\n{txt}\n")
            if duration > 0.1:
                pct = 20.0 + min(1.0, seg.end / duration) * 74.0
                cb(pct, f"Transcribed {_fmt_short_ts(seg.end)} / {_fmt_short_ts(duration)}")

        plain_text = " ".join(plain_parts).strip()
        timestamped_text = "\n".join(ts_lines).strip()
        srt_text = "\n".join(srt_blocks).strip()
        vtt_text = "\n".join(vtt_blocks).strip()

        saved_files: list[str] = []
        if output_format in ("txt", "all"):
            p = _unique_output_path(out_path_dir, f"{src_path.stem}_transcript", ".txt", avoid=src_path)
            p.write_text(plain_text, encoding="utf-8")
            saved_files.append(str(p.resolve()))
        if output_format in ("timestamped", "all"):
            p = _unique_output_path(out_path_dir, f"{src_path.stem}_timestamps", ".txt", avoid=src_path)
            p.write_text(timestamped_text, encoding="utf-8")
            saved_files.append(str(p.resolve()))
        if output_format in ("srt", "all"):
            p = _unique_output_path(out_path_dir, src_path.stem, ".srt", avoid=src_path)
            p.write_text(srt_text, encoding="utf-8")
            saved_files.append(str(p.resolve()))
        if output_format in ("vtt", "all"):
            p = _unique_output_path(out_path_dir, src_path.stem, ".vtt", avoid=src_path)
            p.write_text(vtt_text, encoding="utf-8")
            saved_files.append(str(p.resolve()))

        primary_path = saved_files[0] if saved_files else ""
        cb(100.0, "Done")
        return {
            "op": "transcribe",
            "output_path": primary_path,
            "output_filename": Path(primary_path).name if primary_path else "",
            "output_files": saved_files,
            "language": info.language or (lang_arg or "unknown"),
            "language_probability": round(float(info.language_probability or 0.0), 3),
            "duration": round(float(duration or info.duration or 0.0), 2),
            "segment_count": seg_idx,
            "plain_text": plain_text,
            "timestamped_text": timestamped_text,
            "srt_text": srt_text,
            "vtt_text": vtt_text,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def run_extrak(
    src: Path | str | None,
    out_dir: Path | str | None,
    op: str,
    options: dict[str, Any] | None = None,
    progress_cb: ProgressCallback | None = None,
    text_b64: str = "",
) -> dict[str, Any]:
    cb = progress_cb or (lambda _p, _s: None)
    opts = options or {}
    op_low = (op or "").lower().strip()

    if op_low == "smart_data":
        s_path = Path(src) if src else None
        return _op_smart_data(s_path, text_b64, cb)

    if not src:
        raise ValueError("Source file path is required.")
    src_path = Path(src)
    if not src_path.is_file():
        raise FileNotFoundError(f"Source file not found: {src_path}")
    out_path_dir = Path(out_dir) if out_dir else src_path.parent
    out_path_dir.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    if op_low == "palette":
        res = _op_palette(src_path, out_path_dir, opts, cb)
    elif op_low == "signature":
        res = _op_signature(src_path, out_path_dir, opts, cb)
    elif op_low == "qr":
        res = _op_qr(src_path, out_path_dir, opts, cb)
    elif op_low == "doc_assets":
        res = _op_doc_assets(src_path, out_path_dir, opts, cb)
    elif op_low == "video_extract":
        res = _op_video_extract(src_path, out_path_dir, opts, cb)
    elif op_low == "metadata":
        res = _op_metadata(src_path, out_path_dir, cb)
    else:
        raise ValueError(f"Unknown Extrak operation: {op}")

    res["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return res
