"""Offline AI background removal engine (rembg + ONNX + PyMatting decontamination)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

ProgressCallback = Callable[[float, str], None]

# Persist all downloaded ONNX models locally under %LOCALAPPDATA%\Utility\models
_LOCAL_DATA = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".utility"))
MODELS_DIR = _LOCAL_DATA / "Utility" / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("U2NET_HOME", str(MODELS_DIR))

MODELS: dict[str, dict[str, str]] = {
    "birefnet-general-lite": {
        "label": "BiRefNet Lite (Best balance)",
        "file": "birefnet-general-lite.onnx",
        "desc": "Sharp hair & edges, fast on Ryzen CPU",
    },
    "birefnet-general": {
        "label": "BiRefNet General (Max quality)",
        "file": "birefnet-general.onnx",
        "desc": "Highest detail for complex scenes",
    },
    "birefnet-portrait": {
        "label": "BiRefNet Portrait (Hair & people)",
        "file": "birefnet-portrait.onnx",
        "desc": "Tuned for human portraits and wispy hair",
    },
    "isnet-general-use": {
        "label": "ISNet General (Fast)",
        "file": "isnet-general-use.onnx",
        "desc": "Clean fast cutouts for objects & products",
    },
    "isnet-anime": {
        "label": "ISNet Anime (Illustrations)",
        "file": "isnet-anime.onnx",
        "desc": "Best for anime, art, and flat graphics",
    },
    "u2netp": {
        "label": "U2Net Tiny (Ultra-fast)",
        "file": "u2netp.onnx",
        "desc": "Tiny 4 MB model for instant previews",
    },
}

_BG_PRESETS: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "black": (16, 16, 18),
    "red": (196, 30, 58),    # Classic ID photo red
    "blue": (28, 78, 168),   # Classic ID photo blue
}

_SESSION_CACHE: dict[str, Any] = {}
_HEIF_READY = False


def _ensure_heif() -> None:
    global _HEIF_READY
    if _HEIF_READY:
        return
    try:
        import pillow_heif  # type: ignore

        pillow_heif.register_heif_opener()
    except Exception:
        pass
    _HEIF_READY = True


def _parse_hex_rgb(hex_str: str | None) -> tuple[int, int, int]:
    s = (hex_str or "#FFFFFF").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return (255, 255, 255)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return (255, 255, 255)


def list_models() -> list[dict[str, Any]]:
    """Return all supported BgDel models and whether each is cached locally."""
    out: list[dict[str, Any]] = []
    for mid, meta in MODELS.items():
        onnx_path = MODELS_DIR / meta["file"]
        cached = onnx_path.is_file() and onnx_path.stat().st_size > 100_000
        out.append({
            "id": mid,
            "label": meta["label"],
            "desc": meta["desc"],
            "cached": cached,
            "size_mb": round(onnx_path.stat().st_size / (1024 * 1024), 1) if cached else 0.0,
        })
    return out


def _unique_output(out_dir: Path, stem: str, ext: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = out_dir / f"{stem}_nobg.{ext}"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        alt = out_dir / f"{stem}_nobg_{idx}.{ext}"
        if not alt.exists():
            return alt
        idx += 1


def _decontaminate_foreground(orig_rgb: Any, alpha_u8: Any) -> Any:
    """Strip background color spill/halos along semi-transparent edges using PyMatting."""
    import numpy as np
    from pymatting import estimate_foreground_ml  # type: ignore
    from PIL import Image  # type: ignore

    h, w = alpha_u8.shape
    # Avoid excessive memory on very large images; run foreground estimation up to 2048px
    max_dim = 2048
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        sw, sh = max(1, int(w * scale)), max(1, int(h * scale))
        rgb_s = np.asarray(Image.fromarray(orig_rgb).resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float64) / 255.0
        a_s = np.asarray(Image.fromarray(alpha_u8).resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float64) / 255.0
        fg_s = estimate_foreground_ml(rgb_s, a_s)
        fg_s_u8 = np.clip(fg_s * 255.0, 0, 255).astype(np.uint8)
        fg_u8 = np.asarray(Image.fromarray(fg_s_u8).resize((w, h), Image.Resampling.BILINEAR), dtype=np.uint8)
        # Keep original crisp RGB in fully opaque interior pixels
        interior = alpha_u8 >= 250
        fg_u8[interior] = orig_rgb[interior]
        return fg_u8

    rgb_f = orig_rgb.astype(np.float64) / 255.0
    a_f = alpha_u8.astype(np.float64) / 255.0
    fg_f = estimate_foreground_ml(rgb_f, a_f)
    return np.clip(fg_f * 255.0, 0, 255).astype(np.uint8)


def remove_background(
    src_path: Path,
    out_dir: Path,
    options: dict[str, Any] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Remove background offline with optional alpha matting, decontamination, BG fill, and auto-crop."""
    import numpy as np
    from PIL import Image, ImageOps  # type: ignore
    from rembg import new_session, remove  # type: ignore

    _ensure_heif()
    opts = options or {}
    cb = progress_cb or (lambda _p, _s: None)
    started = time.monotonic()

    model_name = str(opts.get("model") or "birefnet-general-lite")
    if model_name not in MODELS:
        model_name = "birefnet-general-lite"
    use_matting = bool(opts.get("alpha_matting", False))
    decontaminate = bool(opts.get("decontaminate", True))
    auto_crop = bool(opts.get("auto_crop", False))
    sticker_outline = max(0, min(64, int(opts.get("sticker_outline") or 0)))
    outline_color = str(opts.get("outline_color") or "#FFFFFF")
    drop_shadow = bool(opts.get("drop_shadow", False))
    bg_mode = str(opts.get("bg_mode") or "transparent").lower()
    bg_color = str(opts.get("bg_color") or "#FFFFFF")
    out_format = str(opts.get("out_format") or "png").lower()
    if out_format not in ("png", "webp", "jpg"):
        out_format = "png"
    # JPEG cannot store alpha channel — composite onto white if transparent was selected
    if out_format == "jpg" and bg_mode == "transparent":
        bg_mode = "white"

    cb(8.0, "Loading image")
    with Image.open(str(src_path)) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        orig_rgb = np.asarray(img, dtype=np.uint8)

    cached = (MODELS_DIR / MODELS[model_name]["file"]).is_file()
    cb(20.0, f"Loading {model_name}" if cached else f"Downloading {model_name} (one-time)")
    session = _SESSION_CACHE.get(model_name)
    if session is None:
        session = new_session(model_name)
        _SESSION_CACHE[model_name] = session

    cb(45.0, "Running AI matting")
    cutout = remove(
        img,
        session=session,
        alpha_matting=use_matting,
        alpha_matting_foreground_threshold=240,
        alpha_matting_background_threshold=10,
        alpha_matting_erode_size=10,
        post_process_mask=True,
    )
    if not isinstance(cutout, Image.Image):
        cutout = Image.open(cutout)
    rgba = np.asarray(cutout.convert("RGBA"), dtype=np.uint8).copy()
    alpha_u8 = rgba[:, :, 3]

    if decontaminate:
        cb(74.0, "Decontaminating edges")
        try:
            clean_rgb = _decontaminate_foreground(orig_rgb, alpha_u8)
            rgba[:, :, :3] = clean_rgb
        except Exception:
            pass

    result_img = Image.fromarray(rgba, mode="RGBA")

    if sticker_outline > 0 or drop_shadow:
        cb(81.0, "Applying sticker outline / shadow")
        from scipy import ndimage  # type: ignore

        min_dim = min(result_img.width, result_img.height)
        sh_dx = max(4, min_dim // 80) if drop_shadow else 0
        sh_dy = max(6, min_dim // 60) if drop_shadow else 0
        sh_sigma = max(4.0, min_dim / 70.0) if drop_shadow else 0.0
        pad = sticker_outline + (int(sh_sigma * 2.5) + max(sh_dx, sh_dy) if drop_shadow else 0) + 4

        pw = result_img.width + pad * 2
        ph = result_img.height + pad * 2
        padded = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        padded.paste(result_img, (pad, pad))
        p_arr = np.asarray(padded, dtype=np.uint8)
        p_alpha = p_arr[:, :, 3]

        fg_layer = padded
        eff_alpha = p_alpha.astype(np.float32) / 255.0

        if sticker_outline > 0:
            dist = ndimage.distance_transform_edt(p_alpha < 128)
            border_a = np.clip(sticker_outline + 0.5 - dist, 0.0, 1.0)
            or_c, og_c, ob_c = _parse_hex_rgb(outline_color)
            outline_rgba = np.zeros((ph, pw, 4), dtype=np.uint8)
            outline_rgba[:, :, 0] = or_c
            outline_rgba[:, :, 1] = og_c
            outline_rgba[:, :, 2] = ob_c
            outline_rgba[:, :, 3] = np.clip(border_a * 255.0, 0, 255).astype(np.uint8)
            outline_img = Image.fromarray(outline_rgba, mode="RGBA")
            fg_layer = Image.alpha_composite(outline_img, padded)
            eff_alpha = np.maximum(eff_alpha, border_a)

        if drop_shadow:
            shifted = ndimage.shift(eff_alpha, shift=(sh_dy, sh_dx), order=1, mode="constant", cval=0.0)
            blurred = ndimage.gaussian_filter(shifted, sigma=sh_sigma)
            shadow_rgba = np.zeros((ph, pw, 4), dtype=np.uint8)
            shadow_rgba[:, :, 3] = np.clip(blurred * 0.42 * 255.0, 0, 255).astype(np.uint8)
            shadow_img = Image.fromarray(shadow_rgba, mode="RGBA")
            fg_layer = Image.alpha_composite(shadow_img, fg_layer)

        result_img = fg_layer
        alpha_u8 = np.asarray(result_img, dtype=np.uint8)[:, :, 3]

    if auto_crop:
        cb(86.0, "Auto-cropping subject")
        mask = alpha_u8 > 8
        ys, xs = np.where(mask)
        if len(xs) > 0 and len(ys) > 0:
            pad = 12
            x0 = max(0, int(xs.min()) - pad)
            y0 = max(0, int(ys.min()) - pad)
            x1 = min(result_img.width, int(xs.max()) + 1 + pad)
            y1 = min(result_img.height, int(ys.max()) + 1 + pad)
            result_img = result_img.crop((x0, y0, x1, y1))

    if bg_mode != "transparent":
        cb(90.0, "Applying background")
        fill = _BG_PRESETS.get(bg_mode) or _parse_hex_rgb(bg_color)
        canvas = Image.new("RGB", result_img.size, fill)
        canvas.paste(result_img, mask=result_img.split()[-1])
        result_img = canvas

    cb(95.0, "Saving output")
    dst = _unique_output(out_dir, src_path.stem, out_format)
    if out_format == "png":
        result_img.save(str(dst), format="PNG", optimize=True)
    elif out_format == "webp":
        result_img.save(str(dst), format="WEBP", quality=92, method=4)
    else:
        result_img.convert("RGB").save(str(dst), format="JPEG", quality=94, optimize=True)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    cb(100.0, "Done")
    return {
        "output_path": str(dst.resolve()),
        "output_filename": dst.name,
        "output_size": dst.stat().st_size,
        "width": result_img.width,
        "height": result_img.height,
        "model": model_name,
        "elapsed_ms": elapsed_ms,
    }
