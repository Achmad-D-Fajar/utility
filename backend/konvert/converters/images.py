"""Image <-> Image, Image <-> PDF, SVG, and multi-file PDF merge (Priorities 2 & 3)."""

from __future__ import annotations

import shutil
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

from ..engines import detect_engines
from .graph import ConversionCancelled, ConversionGraph, ProgressCallback, normalize_ext

RASTER_FORMATS = ["png", "jpg", "webp", "bmp", "tiff", "gif", "ico", "tga", "ppm"]
INPUT_ONLY_RASTER: list[str] = []

_PILLOW_FORMAT_MAP: dict[str, str] = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIFF",
    "gif": "GIF",
    "ico": "ICO",
    "avif": "AVIF",
    "heic": "HEIF",
    "heif": "HEIF",
    "tga": "TGA",
    "ppm": "PPM",
}

_RGB_ONLY_TARGETS = {"jpg", "jpeg", "jfif", "bmp", "ppm"}

_MM_TO_PT = 72.0 / 25.4
_PAGE_SIZES_PT: dict[str, tuple[float, float]] = {
    "a4": (595.28, 841.89),
    "letter": (612.0, 792.0),
}
_MARGINS_PT: dict[str, float] = {
    "none": 0.0,
    "small": 24.0,
    "medium": 48.0,
}

_HEIF_REGISTERED = False


def _ensure_pillow_plugins() -> tuple[bool, bool]:
    """Register pillow-heif opener once and report (heif_ok, avif_ok)."""
    global _HEIF_REGISTERED
    if not _HEIF_REGISTERED:
        try:
            import pillow_heif  # type: ignore

            pillow_heif.register_heif_opener()
            _HEIF_REGISTERED = True
        except Exception:
            pass
    from PIL import Image  # type: ignore

    exts = {v.upper() for v in Image.registered_extensions().values()}
    heif_ok = "HEIF" in exts or _HEIF_REGISTERED
    avif_ok = "AVIF" in exts
    return heif_ok, avif_ok


def _flatten_to_rgb(img: Any, bg: tuple[int, int, int] = (255, 255, 255)) -> Any:
    from PIL import Image  # type: ignore

    if img.mode == "RGB":
        return img
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, bg)
        canvas.paste(rgba, mask=rgba.split()[-1])
        return canvas
    return img.convert("RGB")


def _apply_resize(img: Any, options: dict[str, Any]) -> Any:
    from PIL import Image  # type: ignore

    max_w = options.get("max_width")
    max_h = options.get("max_height")
    try:
        mw = int(max_w) if max_w else 0
        mh = int(max_h) if max_h else 0
    except (ValueError, TypeError):
        return img
    if mw <= 0 and mh <= 0:
        return img
    w, h = img.size
    box_w = mw if mw > 0 else w
    box_h = mh if mh > 0 else h
    if w > box_w or h > box_h:
        resized = img.copy()
        resized.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
        return resized
    return img


def _parse_quality(val: Any, default: int = 90) -> int:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        return max(1, min(100, int(val)))
    s = str(val).strip().lower()
    presets = {"lossless": 100, "high": 95, "balanced": 88, "compact": 72}
    if s in presets:
        return presets[s]
    try:
        return max(1, min(100, int(float(s))))
    except (ValueError, TypeError):
        return default


def _save_pillow_image(img: Any, dst: Path, dst_ext: str, options: dict[str, Any]) -> None:
    fmt = _PILLOW_FORMAT_MAP.get(dst_ext, dst_ext.upper())
    quality = _parse_quality(options.get("quality"), 90)

    dst.parent.mkdir(parents=True, exist_ok=True)

    # Preserve animation for gif <-> webp when multi-frame
    is_anim = bool(getattr(img, "is_animated", False)) and getattr(img, "n_frames", 1) > 1
    if is_anim and dst_ext in ("gif", "webp"):
        save_kwargs: dict[str, Any] = {"save_all": True, "loop": img.info.get("loop", 0)}
        if dst_ext == "webp":
            save_kwargs["quality"] = quality
        img.save(str(dst), format=fmt, **save_kwargs)
        return

    out_img = _apply_resize(img, options)
    if dst_ext in _RGB_ONLY_TARGETS:
        out_img = _flatten_to_rgb(out_img)
    elif dst_ext == "png" and out_img.mode == "P":
        out_img = out_img.convert("RGBA") if "transparency" in out_img.info else out_img.convert("RGB")

    save_kwargs = {}
    if dst_ext in ("jpg", "jpeg"):
        save_kwargs.update({"quality": quality, "optimize": True})
    elif dst_ext == "webp":
        save_kwargs.update({"quality": quality, "method": 4})
    elif dst_ext == "avif":
        save_kwargs.update({"quality": quality})
    elif dst_ext == "heic":
        save_kwargs.update({"quality": quality})
    elif dst_ext == "png":
        save_kwargs.update({"optimize": True})
    elif dst_ext == "ico":
        rgba = out_img.convert("RGBA")
        w, h = rgba.size
        base_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        sizes = [s for s in base_sizes if s[0] <= max(w, h)] or [(min(w, 256), min(h, 256))]
        # Pad non-square image onto transparent square canvas
        side = max(w, h)
        if w != h:
            from PIL import Image  # type: ignore

            sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            sq.paste(rgba, ((side - w) // 2, (side - h) // 2))
            rgba = sq
        rgba.save(str(dst), format="ICO", sizes=sizes)
        return

    out_img.save(str(dst), format=fmt, **save_kwargs)


def _image_to_image(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    from PIL import Image, ImageOps  # type: ignore

    _ensure_pillow_plugins()
    progress_cb(20.0, f"Opening {src_ext.upper()}")
    with Image.open(str(src)) as img:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled.")
        if not getattr(img, "is_animated", False):
            img = ImageOps.exif_transpose(img)
        progress_cb(60.0, f"Saving {dst_ext.upper()}")
        _save_pillow_image(img, dst, dst_ext, options)
    progress_cb(95.0, "Done")
    return dst


def _image_to_pdf(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pymupdf as fitz  # type: ignore
    from PIL import Image, ImageOps  # type: ignore

    _ensure_pillow_plugins()
    progress_cb(20.0, "Preparing image")
    dst.parent.mkdir(parents=True, exist_ok=True)

    page_size = str(options.get("page_size") or "fit").lower()
    orientation = str(options.get("orientation") or "auto").lower()
    margin = _MARGINS_PT.get(str(options.get("margin") or "none").lower(), 0.0)

    with Image.open(str(src)) as raw_img:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled.")
        img = ImageOps.exif_transpose(raw_img)
        img = _apply_resize(img, options)
        # Flatten transparency onto clean white background for universal PDF viewers
        img_rgb = _flatten_to_rgb(img)
        img_w, img_h = img_rgb.size

        # Try lossless img2pdf when fitting page directly with no margin
        eng = detect_engines()
        if eng["img2pdf"] and page_size == "fit" and margin == 0.0 and src_ext in ("jpg", "png") and not options.get("max_width") and not options.get("max_height"):
            try:
                import img2pdf  # type: ignore
                import io

                buf = io.BytesIO()
                img_rgb.save(buf, format="JPEG" if src_ext == "jpg" else "PNG", quality=95)
                progress_cb(65.0, "Embedding losslessly")
                dst.write_bytes(img2pdf.convert(buf.getvalue()))
                return dst
            except Exception:
                pass

        # Use PyMuPDF for exact page size / orientation / margins
        import io

        buf = io.BytesIO()
        quality = _parse_quality(options.get("quality"), 92)
        if src_ext == "png" and img_w * img_h <= 16_000_000:
            img_rgb.save(buf, format="PNG")
        else:
            img_rgb.save(buf, format="JPEG", quality=max(60, min(98, quality)))
        img_bytes = buf.getvalue()

        progress_cb(65.0, "Building PDF page")
        pdf = fitz.open()
        try:
            if page_size in _PAGE_SIZES_PT:
                pw, ph = _PAGE_SIZES_PT[page_size]
                want_landscape = (orientation == "landscape") or (orientation == "auto" and img_w > img_h)
                if want_landscape and pw < ph:
                    pw, ph = ph, pw
                elif orientation == "portrait" and pw > ph:
                    pw, ph = ph, pw
                page = pdf.new_page(width=pw, height=ph)
                avail_w = max(10.0, pw - 2 * margin)
                avail_h = max(10.0, ph - 2 * margin)
                scale = min(avail_w / img_w, avail_h / img_h)
                draw_w = img_w * scale
                draw_h = img_h * scale
                x0 = (pw - draw_w) / 2.0
                y0 = (ph - draw_h) / 2.0
                rect = fitz.Rect(x0, y0, x0 + draw_w, y0 + draw_h)
            else:
                # Fit page directly to image aspect (72 dpi points, capped if huge)
                dpi = float(img.info.get("dpi", (96, 96))[0] or 96)
                dpi = max(72.0, min(300.0, dpi))
                pw = img_w * 72.0 / dpi
                ph = img_h * 72.0 / dpi
                page = pdf.new_page(width=pw + 2 * margin, height=ph + 2 * margin)
                rect = fitz.Rect(margin, margin, margin + pw, margin + ph)

            page.insert_image(rect, stream=img_bytes)
            pdf.save(str(dst), deflate=True)
        finally:
            pdf.close()

    progress_cb(95.0, "Done")
    return dst


def _pdf_to_images(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pymupdf as fitz  # type: ignore
    from PIL import Image  # type: ignore

    _ensure_pillow_plugins()
    dpi = int(options.get("dpi") or 200)
    dpi = max(72, min(600, dpi))
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)

    pdf = fitz.open(str(src))
    try:
        total = max(len(pdf), 1)
        if total == 1:
            progress_cb(40.0, f"Rendering at {dpi} DPI")
            pix = pdf[0].get_pixmap(matrix=mat, alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            _save_pillow_image(img, dst, dst_ext, options)
            return dst

        # Multi-page TIFF natively holds all pages
        if dst_ext == "tiff":
            pages: list[Any] = []
            for i, page in enumerate(pdf):
                if cancel_event.is_set():
                    raise ConversionCancelled("Cancelled.")
                progress_cb(10.0 + (i / total) * 80.0, f"Rendering page {i + 1}/{total}")
                pix = page.get_pixmap(matrix=mat, alpha=False)
                pages.append(_apply_resize(Image.frombytes("RGB", [pix.width, pix.height], pix.samples), options))
            dst.parent.mkdir(parents=True, exist_ok=True)
            pages[0].save(str(dst), format="TIFF", save_all=True, append_images=pages[1:])
            return dst

        # Multiple pages -> bundle cleanly into <stem>_pages.zip
        zip_path = dst.parent / f"{dst.stem}_pages.zip"
        dst.parent.mkdir(parents=True, exist_ok=True)
        temp_dir = dst.parent / f".pdfimgs_{uuid.uuid4().hex[:8]}"
        temp_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_STORED if dst_ext in ("jpg", "webp", "png") else zipfile.ZIP_DEFLATED) as zf:
                for i, page in enumerate(pdf):
                    if cancel_event.is_set():
                        raise ConversionCancelled("Cancelled.")
                    progress_cb(10.0 + (i / total) * 85.0, f"Rendering page {i + 1}/{total}")
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    page_file = temp_dir / f"page_{i + 1:03d}.{dst_ext}"
                    _save_pillow_image(img, page_file, dst_ext, options)
                    zf.write(str(page_file), arcname=page_file.name)
            return zip_path
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
    finally:
        pdf.close()


def _svg_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pymupdf as fitz  # type: ignore
    from PIL import Image  # type: ignore

    _ensure_pillow_plugins()
    dpi = int(options.get("dpi") or 200)
    dpi = max(72, min(600, dpi))
    progress_cb(25.0, "Rendering SVG")
    svg_doc = fitz.open(str(src))
    try:
        pdf_bytes = svg_doc.convert_to_pdf()
    finally:
        svg_doc.close()

    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst_ext == "pdf":
        dst.write_bytes(pdf_bytes)
        return dst

    pdf = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        zoom = dpi / 72.0
        want_alpha = dst_ext in ("png", "webp", "ico", "tiff")
        pix = pdf[0].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=want_alpha)
        mode = "RGBA" if want_alpha else "RGB"
        img = Image.frombytes(mode, [pix.width, pix.height], pix.samples)
        _save_pillow_image(img, dst, dst_ext, options)
        return dst
    finally:
        pdf.close()


def merge_to_pdf(
    file_items: list[tuple[Path, str]],
    out_path: Path,
    options: dict[str, Any],
    graph: ConversionGraph,
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    """Merge any ordered list of (path, original_filename) into a single PDF."""
    import pymupdf as fitz  # type: ignore

    if not file_items:
        raise ValueError("No files provided to merge.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = out_path.parent / f".merge_{uuid.uuid4().hex[:8]}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    merged = fitz.open()
    total = len(file_items)

    try:
        for idx, (src_path, orig_name) in enumerate(file_items):
            if cancel_event.is_set():
                raise ConversionCancelled("Merge cancelled.")
            ext = normalize_ext(Path(orig_name).suffix)
            base_pct = (idx / total) * 90.0
            span_pct = 90.0 / total
            progress_cb(base_pct, f"Adding {idx + 1}/{total}: {orig_name}")

            if ext == "pdf":
                pdf_path = src_path
            else:
                def _sub_cb(p: float, s: str, _b: float = base_pct, _sp: float = span_pct) -> None:
                    progress_cb(_b + (p / 100.0) * _sp, f"{idx + 1}/{total} · {s}")

                res = graph.execute(
                    src_path=src_path,
                    dst_ext="pdf",
                    out_dir=temp_dir / f"item_{idx}",
                    options=options,
                    progress_cb=_sub_cb,
                    cancel_event=cancel_event,
                    original_filename=orig_name,
                )
                pdf_path = res.output_path

            with fitz.open(str(pdf_path)) as part:
                merged.insert_pdf(part)

        progress_cb(94.0, "Saving merged PDF")
        merged.save(str(out_path), deflate=True)
        progress_cb(100.0, "Done")
        return out_path
    finally:
        merged.close()
        shutil.rmtree(temp_dir, ignore_errors=True)


def register_image_converters(graph: ConversionGraph) -> None:
    eng = detect_engines()
    if not eng["pillow"]:
        return

    heif_ok, avif_ok = _ensure_pillow_plugins()
    formats = list(RASTER_FORMATS)
    if heif_ok:
        formats.extend(["heic", "heif"])
    if avif_ok:
        formats.append("avif")

    # Priority 3: Image <-> Image (also allows same-format re-encode/resize)
    graph.register(
        formats,
        formats,
        _image_to_image,
        engine="Pillow",
        weight=1,
        category="images",
        allow_same=True,
    )

    if eng["pymupdf"]:
        # Priority 2: Image -> PDF
        graph.register(
            formats,
            ["pdf"],
            _image_to_pdf,
            engine="img2pdf / PyMuPDF",
            weight=1,
            category="images",
        )
        # PDF -> Image
        pdf_img_targets = ["png", "jpg", "webp", "bmp", "tiff"]
        graph.register(
            ["pdf"],
            pdf_img_targets,
            _pdf_to_images,
            engine="PyMuPDF",
            weight=1,
            category="images",
        )
        # SVG -> PDF & raster images
        graph.register(
            ["svg"],
            ["pdf"] + formats,
            _svg_convert,
            engine="PyMuPDF (SVG)",
            weight=1,
            category="images",
        )


def create_contact_sheet(
    paths: list[Path],
    out_path: Path,
    options: dict[str, Any] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Pack images into an A4 contact sheet grid (multi-page PDF or PNG)."""
    import math
    import time
    from PIL import Image, ImageDraw, ImageFont, ImageOps  # type: ignore

    _ensure_pillow_plugins()
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()
    opts = options or {}

    valid = [Path(p) for p in paths if Path(p).is_file()]
    if not valid:
        raise ValueError("Select at least one valid image file.")

    cols = max(1, min(8, int(opts.get("cols") or 2)))
    rows = max(1, min(8, int(opts.get("rows") or 2)))
    orientation = str(opts.get("orientation") or "portrait").lower()
    show_captions = bool(opts.get("show_captions", True))
    out_fmt = str(opts.get("out_format") or out_path.suffix.lstrip(".") or "pdf").lower()
    if out_fmt not in ("pdf", "png"):
        out_fmt = "pdf"

    page_w, page_h = (1754, 1240) if orientation == "landscape" else (1240, 1754)
    margin = 56
    gap = 24
    caption_h = 28 if show_captions else 0
    cell_w = (page_w - 2 * margin - gap * (cols - 1)) // cols
    cell_h = (page_h - 2 * margin - gap * (rows - 1)) // rows
    per_page = cols * rows
    total_pages = math.ceil(len(valid) / per_page)

    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except Exception:
        font = ImageFont.load_default()

    pages: list[Any] = []
    for p_idx in range(total_pages):
        sheet = Image.new("RGB", (page_w, page_h), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        chunk = valid[p_idx * per_page : (p_idx + 1) * per_page]
        for idx, img_path in enumerate(chunk):
            r = idx // cols
            c = idx % cols
            x0 = margin + c * (cell_w + gap)
            y0 = margin + r * (cell_h + gap)
            img_box_h = max(20, cell_h - caption_h)

            draw.rectangle((x0, y0, x0 + cell_w, y0 + img_box_h), outline=(216, 208, 196), width=2)
            try:
                with Image.open(img_path) as raw:
                    im = _flatten_to_rgb(ImageOps.exif_transpose(raw))
                    im.load()
                avail_w = max(10, cell_w - 12)
                avail_h = max(10, img_box_h - 12)
                scale = min(avail_w / im.width, avail_h / im.height)
                nw, nh = max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))
                im = im.resize((nw, nh), Image.Resampling.LANCZOS)
                px = x0 + (cell_w - nw) // 2
                py = y0 + (img_box_h - nh) // 2
                sheet.paste(im, (px, py))
            except Exception:
                draw.text((x0 + 12, y0 + 12), "Unreadable", fill=(160, 40, 40), font=font)

            if show_captions:
                label = img_path.name
                if len(label) > 28:
                    label = label[:25] + "…"
                bbox = draw.textbbox((0, 0), label, font=font)
                tw = bbox[2] - bbox[0]
                draw.text((x0 + max(0, (cell_w - tw) // 2), y0 + img_box_h + 6), label, fill=(64, 56, 48), font=font)

            done_i = p_idx * per_page + idx + 1
            cb(10.0 + (done_i / len(valid)) * 82.0, f"Placing {done_i}/{len(valid)}")
        pages.append(sheet)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    saved_files: list[str] = []
    if out_fmt == "pdf":
        if out_path.suffix.lower() != ".pdf":
            out_path = out_path.with_suffix(".pdf")
        pages[0].save(out_path, format="PDF", resolution=150.0, save_all=True, append_images=pages[1:])
        saved_files.append(str(out_path.resolve()))
    else:
        for idx, page in enumerate(pages):
            dst = out_path if idx == 0 else out_path.with_name(f"{out_path.stem}_p{idx + 1}{out_path.suffix or '.png'}")
            page.save(dst, format="PNG", optimize=True)
            saved_files.append(str(dst.resolve()))

    cb(100.0, "Done")
    return {
        "output_path": saved_files[0],
        "output_filename": Path(saved_files[0]).name,
        "output_files": saved_files,
        "output_size": sum(Path(f).stat().st_size for f in saved_files),
        "page_count": len(pages),
        "image_count": len(valid),
        "route": f"Contact sheet {cols}×{rows} ({len(pages)}p) → {out_fmt.upper()}",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
