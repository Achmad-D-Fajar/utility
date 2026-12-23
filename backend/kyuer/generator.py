"""Customizable offline QR code generator with vector SVG, high-DPI PNG/PDF/WebP/JPG, and zxing-cpp scan verification."""

from __future__ import annotations

import base64
import csv
import io
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape


def _parse_hex_rgba(value: str | None, fallback: tuple[int, int, int, int] = (17, 17, 17, 255)) -> tuple[int, int, int, int]:
    if not value:
        return fallback
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s) + "FF"
    elif len(s) == 6:
        s += "FF"
    if len(s) != 8:
        return fallback
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
    except ValueError:
        return fallback


def _rgba_to_hex(rgba: tuple[int, int, int, int]) -> str:
    return f"#{rgba[0]:02X}{rgba[1]:02X}{rgba[2]:02X}"


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _chan(v: int) -> float:
        x = v / 255.0
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(rgb[0]) + 0.7152 * _chan(rgb[1]) + 0.0722 * _chan(rgb[2])


def _contrast_ratio(fg: tuple[int, int, int, int], bg: tuple[int, int, int, int]) -> float:
    l1 = _relative_luminance(fg[:3])
    l2 = _relative_luminance(bg[:3])
    lighter, darker = max(l1, l2), min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _escape_wifi(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace(":", "\\:")
        .replace('"', '\\"')
    )


def _sanitize_filename(name: str, fallback: str = "qr") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = cleaned.strip(" ._")
    return cleaned[:80] if cleaned else fallback


def kyuer_engines_summary() -> list[dict[str, Any]]:
    engines: list[dict[str, Any]] = []
    for mod_id, label, role, required in (
        ("segno", "segno", "ISO/IEC 18004 QR matrix encoder", True),
        ("PIL", "Pillow", "High-DPI raster rendering, gradients, logos & frames", True),
        ("zxingcpp", "zxing-cpp", "Offline scannability verification", False),
        ("pymupdf", "PyMuPDF", "Vector-crisp PDF sheet export", False),
    ):
        try:
            mod = __import__(mod_id)
            ver = getattr(mod, "__version__", "")
            engines.append({
                "id": mod_id.lower(),
                "name": label,
                "role": role,
                "available": True,
                "detail": f"v{ver}" if ver else "installed",
            })
        except Exception as exc:
            engines.append({
                "id": mod_id.lower(),
                "name": label,
                "role": role,
                "available": False,
                "detail": ("required: " if required else "optional: ") + str(exc),
            })
    return engines


def build_payload(payload_type: str, fields: dict[str, Any]) -> str:
    ptype = (payload_type or "url").strip().lower()
    if ptype in ("url", "text"):
        val = str(fields.get("text") or "").strip()
        if not val:
            raise ValueError("Enter text or a URL to encode.")
        return val

    if ptype == "wifi":
        ssid = str(fields.get("ssid") or "").strip()
        if not ssid:
            raise ValueError("Enter a Wi-Fi network name (SSID).")
        enc = str(fields.get("encryption") or "WPA").strip().upper()
        if enc not in ("WPA", "WEP", "NOPASS"):
            enc = "WPA"
        if enc == "NOPASS":
            enc = "nopass"
        pwd = str(fields.get("password") or "")
        hidden = "true" if bool(fields.get("hidden")) else "false"
        if enc == "nopass":
            return f"WIFI:T:nopass;S:{_escape_wifi(ssid)};H:{hidden};;"
        return f"WIFI:T:{enc};S:{_escape_wifi(ssid)};P:{_escape_wifi(pwd)};H:{hidden};;"

    if ptype == "vcard":
        fn = str(fields.get("full_name") or "").strip()
        if not fn:
            raise ValueError("Enter a full name for the vCard.")
        parts = fn.split()
        last = parts[-1] if len(parts) > 1 else ""
        first = " ".join(parts[:-1]) if len(parts) > 1 else fn
        lines = [
            "BEGIN:VCARD",
            "VERSION:3.0",
            f"N:{last};{first};;;",
            f"FN:{fn}",
        ]
        if org := str(fields.get("org") or "").strip():
            lines.append(f"ORG:{org}")
        if title := str(fields.get("title") or "").strip():
            lines.append(f"TITLE:{title}")
        if tel := str(fields.get("phone") or "").strip():
            lines.append(f"TEL;TYPE=CELL:{tel}")
        if email := str(fields.get("email") or "").strip():
            lines.append(f"EMAIL:{email}")
        if url := str(fields.get("url") or "").strip():
            lines.append(f"URL:{url}")
        lines.append("END:VCARD")
        return "\n".join(lines)

    if ptype == "whatsapp":
        digits = re.sub(r"\D+", "", str(fields.get("phone") or ""))
        if not digits:
            raise ValueError("Enter a WhatsApp phone number (with country code).")
        msg = str(fields.get("message") or "").strip()
        return f"https://wa.me/{digits}?text={quote(msg)}" if msg else f"https://wa.me/{digits}"

    if ptype == "email":
        to = str(fields.get("to") or "").strip()
        if not to:
            raise ValueError("Enter a recipient email address.")
        params: list[str] = []
        if subj := str(fields.get("subject") or "").strip():
            params.append(f"subject={quote(subj)}")
        if body := str(fields.get("body") or "").strip():
            params.append(f"body={quote(body)}")
        return f"mailto:{to}" + (f"?{'&'.join(params)}" if params else "")

    if ptype == "phone":
        num = str(fields.get("phone") or "").strip()
        if not num:
            raise ValueError("Enter a phone number.")
        return f"tel:{num}"

    if ptype == "sms":
        num = str(fields.get("phone") or "").strip()
        if not num:
            raise ValueError("Enter a phone number for SMS.")
        body = str(fields.get("message") or "").strip()
        return f"smsto:{num}:{body}"

    if ptype == "event":
        summary = str(fields.get("summary") or "").strip()
        if not summary:
            raise ValueError("Enter an event title.")
        dtstart = str(fields.get("dtstart") or "").strip()
        dtend = str(fields.get("dtend") or "").strip()
        loc = str(fields.get("location") or "").strip()
        lines = ["BEGIN:VEVENT", f"SUMMARY:{summary}"]
        if dtstart:
            lines.append(f"DTSTART:{dtstart}")
        if dtend:
            lines.append(f"DTEND:{dtend}")
        if loc:
            lines.append(f"LOCATION:{loc}")
        lines.append("END:VEVENT")
        return "\n".join(lines)

    if ptype == "geo":
        lat = str(fields.get("lat") or "").strip()
        lon = str(fields.get("lon") or "").strip()
        if not lat or not lon:
            raise ValueError("Enter both latitude and longitude.")
        return f"geo:{lat},{lon}"

    val = str(fields.get("text") or "").strip()
    if not val:
        raise ValueError("Enter text or a URL to encode.")
    return val


def _is_finder_area(r: int, c: int, n: int) -> bool:
    if r < 7 and c < 7:
        return True
    if r < 7 and c >= n - 7:
        return True
    if r >= n - 7 and c < 7:
        return True
    return False


def _finder_origins(n: int) -> list[tuple[int, int]]:
    return [(0, 0), (0, n - 7), (n - 7, 0)]


def _in_logo_zone(r: int, c: int, n: int, zone: tuple[int, int, int, int] | None) -> bool:
    if zone is None:
        return False
    r0, c0, r1, c1 = zone
    return r0 <= r <= r1 and c0 <= c <= c1


def _compute_logo_zone(n: int, has_logo: bool, clear_modules: bool, scale_pct: float) -> tuple[int, int, int, int] | None:
    if not has_logo or not clear_modules:
        return None
    frac = max(0.10, min(0.32, scale_pct / 100.0))
    span = max(3, int(math.ceil(n * frac)))
    if span % 2 != n % 2:
        span += 1
    # Never overlap finder patterns (7 modules + 1 separator = 8)
    max_span = max(3, n - 16)
    span = min(span, max_span)
    start = (n - span) // 2
    end = start + span - 1
    return (start, start, end, end)


def _load_font(size: int):
    from PIL import ImageFont

    for candidate in (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _make_gradient_image(width: int, height: int, c1: tuple[int, int, int, int], c2: tuple[int, int, int, int], mode: str):
    from PIL import Image

    if mode == "solid" or c1 == c2:
        return Image.new("RGBA", (width, height), c1)

    w = max(1, width)
    h = max(1, height)
    # Build smooth gradient using Pillow's tiny image + bilinear resize for pure-Pillow speed
    if mode == "linear_h":
        strip = Image.new("RGBA", (256, 1))
        strip.putdata([
            (
                int(c1[0] + (c2[0] - c1[0]) * i / 255),
                int(c1[1] + (c2[1] - c1[1]) * i / 255),
                int(c1[2] + (c2[2] - c1[2]) * i / 255),
                int(c1[3] + (c2[3] - c1[3]) * i / 255),
            )
            for i in range(256)
        ])
        return strip.resize((w, h), Image.Resampling.BILINEAR)
    if mode == "linear_v":
        strip = Image.new("RGBA", (1, 256))
        strip.putdata([
            (
                int(c1[0] + (c2[0] - c1[0]) * i / 255),
                int(c1[1] + (c2[1] - c1[1]) * i / 255),
                int(c1[2] + (c2[2] - c1[2]) * i / 255),
                int(c1[3] + (c2[3] - c1[3]) * i / 255),
            )
            for i in range(256)
        ])
        return strip.resize((w, h), Image.Resampling.BILINEAR)
    if mode == "radial":
        sz = 128
        img = Image.new("RGBA", (sz, sz))
        px = []
        cx = cy = (sz - 1) / 2.0
        max_d = math.hypot(cx, cy)
        for y in range(sz):
            for x in range(sz):
                t = min(1.0, math.hypot(x - cx, y - cy) / max_d)
                px.append((
                    int(c1[0] + (c2[0] - c1[0]) * t),
                    int(c1[1] + (c2[1] - c1[1]) * t),
                    int(c1[2] + (c2[2] - c1[2]) * t),
                    int(c1[3] + (c2[3] - c1[3]) * t),
                ))
        img.putdata(px)
        return img.resize((w, h), Image.Resampling.BILINEAR)
    # linear_diag
    sz = 128
    img = Image.new("RGBA", (sz, sz))
    px = []
    denom = float(2 * (sz - 1))
    for y in range(sz):
        for x in range(sz):
            t = (x + y) / denom
            px.append((
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                int(c1[3] + (c2[3] - c1[3]) * t),
            ))
    img.putdata(px)
    return img.resize((w, h), Image.Resampling.BILINEAR)


def _draw_leaf_rect(draw, box: tuple[float, float, float, float], r: float, fill: int | tuple[int, ...]) -> None:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    rad = max(0.0, min(r, w / 2.0, h / 2.0))
    draw.rounded_rectangle((x0, y0, x1, y1), radius=rad, fill=fill)
    # Square off top-right and bottom-left corners for a classic leaf look
    draw.rectangle((x1 - rad, y0, x1, y0 + rad), fill=fill)
    draw.rectangle((x0, y1 - rad, x0 + rad, y1), fill=fill)


def _draw_eye_frame_mask(draw, ox: float, oy: float, mod: float, style: str, fill: int) -> None:
    outer = (ox, oy, ox + 7 * mod, oy + 7 * mod)
    inner = (ox + mod, oy + mod, ox + 6 * mod, oy + 6 * mod)
    if style == "circle":
        draw.ellipse(outer, fill=fill)
        draw.ellipse(inner, fill=0)
    elif style == "rounded":
        draw.rounded_rectangle(outer, radius=1.9 * mod, fill=fill)
        draw.rounded_rectangle(inner, radius=1.25 * mod, fill=0)
    elif style == "leaf":
        _draw_leaf_rect(draw, outer, 2.2 * mod, fill)
        _draw_leaf_rect(draw, inner, 1.5 * mod, 0)
    else:  # square
        draw.rectangle(outer, fill=fill)
        draw.rectangle(inner, fill=0)


def _draw_eye_pupil_mask(draw, ox: float, oy: float, mod: float, style: str, fill: int) -> None:
    px0, py0 = ox + 2 * mod, oy + 2 * mod
    px1, py1 = ox + 5 * mod, oy + 5 * mod
    box = (px0, py0, px1, py1)
    cx, cy = (px0 + px1) / 2.0, (py0 + py1) / 2.0
    half = 1.5 * mod
    if style == "circle":
        draw.ellipse(box, fill=fill)
    elif style == "rounded":
        draw.rounded_rectangle(box, radius=0.85 * mod, fill=fill)
    elif style == "diamond":
        draw.polygon([(cx, cy - half), (cx + half, cy), (cx, cy + half), (cx - half, cy)], fill=fill)
    elif style == "leaf":
        _draw_leaf_rect(draw, box, 1.15 * mod, fill)
    else:
        draw.rectangle(box, fill=fill)


def _draw_module(draw, matrix: list[list[bool]], r: int, c: int, n: int, x0: float, y0: float, mod: float, style: str, zone: tuple[int, int, int, int] | None) -> None:
    x1, y1 = x0 + mod, y0 + mod
    cx, cy = x0 + mod / 2.0, y0 + mod / 2.0

    def _on(rr: int, cc: int) -> bool:
        if rr < 0 or cc < 0 or rr >= n or cc >= n:
            return False
        if _is_finder_area(rr, cc, n) or _in_logo_zone(rr, cc, n, zone):
            return False
        return bool(matrix[rr][cc])

    if style == "dots":
        pad = mod * 0.08
        draw.ellipse((x0 + pad, y0 + pad, x1 - pad, y1 - pad), fill=255)
    elif style == "rounded":
        pad = mod * 0.04
        draw.rounded_rectangle((x0 + pad, y0 + pad, x1 - pad, y1 - pad), radius=mod * 0.30, fill=255)
    elif style == "diamond":
        draw.polygon([(cx, y0 + mod * 0.04), (x1 - mod * 0.04, cy), (cx, y1 - mod * 0.04), (x0 + mod * 0.04, cy)], fill=255)
    elif style == "bars_v":
        pad_x = mod * 0.12
        top = _on(r - 1, c)
        bot = _on(r + 1, c)
        draw.rounded_rectangle((x0 + pad_x, y0, x1 - pad_x, y1), radius=mod * 0.36, fill=255)
        if top:
            draw.rectangle((x0 + pad_x, y0, x1 - pad_x, cy), fill=255)
        if bot:
            draw.rectangle((x0 + pad_x, cy, x1 - pad_x, y1), fill=255)
    elif style == "bars_h":
        pad_y = mod * 0.12
        left = _on(r, c - 1)
        right = _on(r, c + 1)
        draw.rounded_rectangle((x0, y0 + pad_y, x1, y1 - pad_y), radius=mod * 0.36, fill=255)
        if left:
            draw.rectangle((x0, y0 + pad_y, cx, y1 - pad_y), fill=255)
        if right:
            draw.rectangle((cx, y0 + pad_y, x1, y1 - pad_y), fill=255)
    elif style == "classy":
        top, bot, left, right = _on(r - 1, c), _on(r + 1, c), _on(r, c - 1), _on(r, c + 1)
        rad = mod * 0.36
        draw.rounded_rectangle((x0, y0, x1 + 0.5, y1 + 0.5), radius=rad, fill=255)
        if top or left:
            draw.rectangle((x0, y0, cx, cy), fill=255)
        if top or right:
            draw.rectangle((cx, y0, x1 + 0.5, cy), fill=255)
        if bot or left:
            draw.rectangle((x0, cy, cx, y1 + 0.5), fill=255)
        if bot or right:
            draw.rectangle((cx, cy, x1 + 0.5, y1 + 0.5), fill=255)
    else:  # square
        draw.rectangle((x0, y0, x1 + 0.5, y1 + 0.5), fill=255)


def _render_raster(matrix: list[list[bool]], options: dict[str, Any], target_size: int) -> Any:
    from PIL import Image, ImageDraw

    n = len(matrix)
    quiet = max(1, min(8, int(options.get("quiet_zone", 4))))
    total_mods = n + 2 * quiet
    ss = 2 if target_size <= 1600 else 1
    qr_px = max(256, target_size) * ss
    mod = qr_px / float(total_mods)
    offset = quiet * mod

    module_style = str(options.get("module_style") or "square").lower()
    eye_frame_style = str(options.get("eye_frame_style") or "square").lower()
    eye_pupil_style = str(options.get("eye_pupil_style") or "square").lower()

    fg1 = _parse_hex_rgba(options.get("fg_color"), (17, 17, 17, 255))
    grad_mode = str(options.get("gradient_mode") or "solid").lower()
    fg2_raw = str(options.get("fg_color2") or "").strip()
    fg2 = _parse_hex_rgba(fg2_raw, fg1) if fg2_raw else fg1
    bg = _parse_hex_rgba(options.get("bg_color"), (255, 255, 255, 255))
    transparent_bg = bool(options.get("transparent_bg"))

    eye_frame_hex = str(options.get("eye_frame_color") or "").strip()
    eye_pupil_hex = str(options.get("eye_pupil_color") or "").strip()

    logo_path_str = str(options.get("logo_path") or "").strip()
    has_logo = bool(logo_path_str) and Path(logo_path_str).is_file()
    logo_scale_pct = float(options.get("logo_scale_pct") or 22)
    logo_clear = bool(options.get("logo_clear_modules", True))
    logo_shape = str(options.get("logo_shape") or "rounded").lower()
    logo_bg_mode = str(options.get("logo_bg") or "white").lower()
    zone = _compute_logo_zone(n, has_logo, logo_clear, logo_scale_pct)

    qr_canvas = Image.new("RGBA", (qr_px, qr_px), (0, 0, 0, 0) if transparent_bg else bg)

    # Data modules mask (+ eyes if they share the main gradient/fg)
    main_mask = Image.new("L", (qr_px, qr_px), 0)
    md = ImageDraw.Draw(main_mask)
    for r in range(n):
        row = matrix[r]
        for c in range(n):
            if not row[c]:
                continue
            if _is_finder_area(r, c, n) or _in_logo_zone(r, c, n, zone):
                continue
            _draw_module(md, matrix, r, c, n, offset + c * mod, offset + r * mod, mod, module_style, zone)

    frame_mask = Image.new("L", (qr_px, qr_px), 0)
    fd = ImageDraw.Draw(frame_mask)
    pupil_mask = Image.new("L", (qr_px, qr_px), 0)
    pd = ImageDraw.Draw(pupil_mask)
    for fr, fc in _finder_origins(n):
        ox, oy = offset + fc * mod, offset + fr * mod
        _draw_eye_frame_mask(fd, ox, oy, mod, eye_frame_style, 255)
        _draw_eye_pupil_mask(pd, ox, oy, mod, eye_pupil_style, 255)

    # Paint main foreground layer
    fg_layer = _make_gradient_image(qr_px, qr_px, fg1, fg2, grad_mode)
    if not eye_frame_hex:
        from PIL import ImageChops
        main_mask = ImageChops.lighter(main_mask, frame_mask)
    if not eye_pupil_hex:
        from PIL import ImageChops
        main_mask = ImageChops.lighter(main_mask, pupil_mask)
    qr_canvas.paste(fg_layer, (0, 0), main_mask)

    if eye_frame_hex:
        ec = _parse_hex_rgba(eye_frame_hex, fg1)
        qr_canvas.paste(Image.new("RGBA", (qr_px, qr_px), ec), (0, 0), frame_mask)
    if eye_pupil_hex:
        pc = _parse_hex_rgba(eye_pupil_hex, fg1)
        qr_canvas.paste(Image.new("RGBA", (qr_px, qr_px), pc), (0, 0), pupil_mask)

    # Composite center logo
    if has_logo:
        try:
            with Image.open(logo_path_str) as raw_logo:
                logo = raw_logo.convert("RGBA")
            box_side = int(n * mod * max(0.10, min(0.32, logo_scale_pct / 100.0)))
            pad = max(4 * ss, int(box_side * 0.14))
            outer_side = box_side + pad * 2
            cx = qr_px // 2
            cy = qr_px // 2
            ox0, oy0 = cx - outer_side // 2, cy - outer_side // 2
            ox1, oy1 = ox0 + outer_side, oy0 + outer_side

            if logo_bg_mode != "transparent":
                bg_col = (255, 255, 255, 255) if logo_bg_mode == "white" else (bg[0], bg[1], bg[2], 255)
                bd = ImageDraw.Draw(qr_canvas)
                if logo_shape == "circle":
                    bd.ellipse((ox0, oy0, ox1, oy1), fill=bg_col)
                elif logo_shape == "rounded":
                    bd.rounded_rectangle((ox0, oy0, ox1, oy1), radius=int(outer_side * 0.22), fill=bg_col)
                elif logo_shape == "square":
                    bd.rectangle((ox0, oy0, ox1, oy1), fill=bg_col)

            logo.thumbnail((box_side, box_side), Image.Resampling.LANCZOS)
            lw, lh = logo.size
            if logo_shape == "circle":
                from PIL import ImageChops
                cm = Image.new("L", (lw, lh), 0)
                ImageDraw.Draw(cm).ellipse((0, 0, lw - 1, lh - 1), fill=255)
                logo.putalpha(ImageChops.multiply(logo.getchannel("A"), cm))
            elif logo_shape == "rounded":
                from PIL import ImageChops
                cm = Image.new("L", (lw, lh), 0)
                ImageDraw.Draw(cm).rounded_rectangle((0, 0, lw - 1, lh - 1), radius=max(2, int(min(lw, lh) * 0.18)), fill=255)
                logo.putalpha(ImageChops.multiply(logo.getchannel("A"), cm))
            qr_canvas.alpha_composite(logo, (cx - lw // 2, cy - lh // 2))
        except Exception:
            pass

    if ss > 1:
        qr_canvas = qr_canvas.resize((target_size, target_size), Image.Resampling.LANCZOS)

    # Frame / Banner wrapper
    frame_style = str(options.get("frame_style") or "none").lower()
    frame_text = str(options.get("frame_text") or "").strip()
    if frame_style != "none" and frame_text:
        frame_col = _parse_hex_rgba(options.get("frame_color"), fg1)
        frame_txt_col = _parse_hex_rgba(options.get("frame_text_color"), (255, 255, 255, 255))
        w = qr_canvas.width
        bar_h = max(48, int(w * 0.16))
        font_sz = max(18, int(bar_h * 0.50))
        font = _load_font(font_sz)
        pad_outer = max(12, int(w * 0.04))

        if frame_style == "card":
            cw = w + pad_outer * 2
            ch = w + pad_outer * 2 + bar_h
            card_bg = (0, 0, 0, 0) if transparent_bg else (bg[0], bg[1], bg[2], 255)
            framed = Image.new("RGBA", (cw, ch), card_bg)
            dr = ImageDraw.Draw(framed)
            dr.rounded_rectangle((2, 2, cw - 3, ch - 3), radius=max(14, int(w * 0.04)), fill=(255, 255, 255, 255) if transparent_bg else bg, outline=frame_col, width=max(4, int(w * 0.012)))
            framed.alpha_composite(qr_canvas, (pad_outer, pad_outer))
            pill_w = min(cw - pad_outer * 2, max(int(w * 0.58), int(dr.textlength(frame_text, font=font) + pad_outer * 2.5)))
            px0 = (cw - pill_w) // 2
            py0 = w + pad_outer + int(bar_h * 0.16)
            py1 = py0 + int(bar_h * 0.68)
            dr.rounded_rectangle((px0, py0, px0 + pill_w, py1), radius=(py1 - py0) // 2, fill=frame_col)
            tb = dr.textbbox((0, 0), frame_text, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            dr.text(((cw - tw) / 2, py0 + (py1 - py0 - th) / 2 - tb[1]), frame_text, font=font, fill=frame_txt_col)
            return framed

        if frame_style == "badge":
            cw = w
            ch = w + int(bar_h * 0.92)
            framed = Image.new("RGBA", (cw, ch), (0, 0, 0, 0) if transparent_bg else bg)
            framed.alpha_composite(qr_canvas, (0, 0))
            dr = ImageDraw.Draw(framed)
            pill_w = min(cw - 24, max(int(w * 0.54), int(dr.textlength(frame_text, font=font) + 44)))
            px0 = (cw - pill_w) // 2
            py0 = w + int(bar_h * 0.10)
            py1 = py0 + int(bar_h * 0.68)
            dr.rounded_rectangle((px0, py0, px0 + pill_w, py1), radius=(py1 - py0) // 2, fill=frame_col)
            tb = dr.textbbox((0, 0), frame_text, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            dr.text(((cw - tw) / 2, py0 + (py1 - py0 - th) / 2 - tb[1]), frame_text, font=font, fill=frame_txt_col)
            return framed

        # bottom_bar or top_bar
        cw, ch = w, w + bar_h
        framed = Image.new("RGBA", (cw, ch), (0, 0, 0, 0) if transparent_bg else bg)
        dr = ImageDraw.Draw(framed)
        if frame_style == "top_bar":
            dr.rectangle((0, 0, cw, bar_h), fill=frame_col)
            framed.alpha_composite(qr_canvas, (0, bar_h))
            text_y0 = 0
        else:
            framed.alpha_composite(qr_canvas, (0, 0))
            dr.rectangle((0, w, cw, ch), fill=frame_col)
            text_y0 = w
        tb = dr.textbbox((0, 0), frame_text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        dr.text(((cw - tw) / 2, text_y0 + (bar_h - th) / 2 - tb[1]), frame_text, font=font, fill=frame_txt_col)
        return framed

    return qr_canvas


def _svg_eye_frame_path(ox: float, oy: float, style: str) -> str:
    if style == "circle":
        cx, cy = ox + 3.5, oy + 3.5
        return (
            f"M {cx},{cy - 3.5} a 3.5,3.5 0 1,0 0,7 a 3.5,3.5 0 1,0 0,-7 Z "
            f"M {cx},{cy - 2.5} a 2.5,2.5 0 1,1 0,5 a 2.5,2.5 0 1,1 0,-5 Z"
        )
    if style == "rounded":
        return (
            f"M {ox + 1.8},{oy} h 3.4 a 1.8,1.8 0 0 1 1.8,1.8 v 3.4 a 1.8,1.8 0 0 1 -1.8,1.8 h -3.4 a 1.8,1.8 0 0 1 -1.8,-1.8 v -3.4 a 1.8,1.8 0 0 1 1.8,-1.8 Z "
            f"M {ox + 2.2},{oy + 1} h 2.6 a 1.2,1.2 0 0 1 1.2,1.2 v 2.6 a 1.2,1.2 0 0 1 -1.2,1.2 h -2.6 a 1.2,1.2 0 0 1 -1.2,-1.2 v -2.6 a 1.2,1.2 0 0 1 1.2,-1.2 Z"
        )
    if style == "leaf":
        return (
            f"M {ox + 2.2},{oy} h 4.8 v 4.8 a 2.2,2.2 0 0 1 -2.2,2.2 h -4.8 v -4.8 a 2.2,2.2 0 0 1 2.2,-2.2 Z "
            f"M {ox + 2.5},{oy + 1} h 3.5 v 3.5 a 1.5,1.5 0 0 1 -1.5,1.5 h -3.5 v -3.5 a 1.5,1.5 0 0 1 1.5,-1.5 Z"
        )
    return f"M {ox},{oy} h 7 v 7 h -7 Z M {ox + 1},{oy + 1} h 5 v 5 h -5 Z"


def _render_svg(matrix: list[list[bool]], options: dict[str, Any]) -> tuple[str, int, int]:
    n = len(matrix)
    quiet = max(1, min(8, int(options.get("quiet_zone", 4))))
    total = n + 2 * quiet
    px_per_mod = 16
    qr_w = total * px_per_mod

    module_style = str(options.get("module_style") or "square").lower()
    eye_frame_style = str(options.get("eye_frame_style") or "square").lower()
    eye_pupil_style = str(options.get("eye_pupil_style") or "square").lower()

    fg1 = _rgba_to_hex(_parse_hex_rgba(options.get("fg_color"), (17, 17, 17, 255)))
    grad_mode = str(options.get("gradient_mode") or "solid").lower()
    fg2_raw = str(options.get("fg_color2") or "").strip()
    fg2 = _rgba_to_hex(_parse_hex_rgba(fg2_raw, _parse_hex_rgba(fg1))) if fg2_raw else fg1
    bg_hex = _rgba_to_hex(_parse_hex_rgba(options.get("bg_color"), (255, 255, 255, 255)))
    transparent_bg = bool(options.get("transparent_bg"))
    eye_frame_hex = str(options.get("eye_frame_color") or "").strip()
    eye_pupil_hex = str(options.get("eye_pupil_color") or "").strip()

    logo_path_str = str(options.get("logo_path") or "").strip()
    has_logo = bool(logo_path_str) and Path(logo_path_str).is_file()
    logo_scale_pct = float(options.get("logo_scale_pct") or 22)
    logo_clear = bool(options.get("logo_clear_modules", True))
    logo_shape = str(options.get("logo_shape") or "rounded").lower()
    logo_bg_mode = str(options.get("logo_bg") or "white").lower()
    zone = _compute_logo_zone(n, has_logo, logo_clear, logo_scale_pct)

    frame_style = str(options.get("frame_style") or "none").lower()
    frame_text = str(options.get("frame_text") or "").strip()
    has_frame = frame_style != "none" and bool(frame_text)
    bar_mods = 3.2 if has_frame else 0.0
    extra_top = bar_mods if (has_frame and frame_style == "top_bar") else 0.0
    vb_h = total + bar_mods
    svg_h = int(round(vb_h * px_per_mod))

    defs: list[str] = []
    main_fill = fg1
    if grad_mode != "solid" and fg2 != fg1:
        if grad_mode == "linear_h":
            defs.append(f'<linearGradient id="qrGrad" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="{fg1}"/><stop offset="100%" stop-color="{fg2}"/></linearGradient>')
        elif grad_mode == "linear_v":
            defs.append(f'<linearGradient id="qrGrad" x1="0%" y1="0%" x2="0%" y2="100%"><stop offset="0%" stop-color="{fg1}"/><stop offset="100%" stop-color="{fg2}"/></linearGradient>')
        elif grad_mode == "radial":
            defs.append(f'<radialGradient id="qrGrad" cx="50%" cy="50%" r="60%"><stop offset="0%" stop-color="{fg1}"/><stop offset="100%" stop-color="{fg2}"/></radialGradient>')
        else:
            defs.append(f'<linearGradient id="qrGrad" x1="0%" y1="0%" x2="100%" y2="100%"><stop offset="0%" stop-color="{fg1}"/><stop offset="100%" stop-color="{fg2}"/></linearGradient>')
        main_fill = "url(#qrGrad)"

    body: list[str] = []
    if not transparent_bg:
        body.append(f'<rect width="{total}" height="{vb_h}" fill="{bg_hex}"/>')

    # Modules
    mod_els: list[str] = []
    for r in range(n):
        row = matrix[r]
        for c in range(n):
            if not row[c] or _is_finder_area(r, c, n) or _in_logo_zone(r, c, n, zone):
                continue
            x = quiet + c
            y = quiet + extra_top + r
            if module_style == "dots":
                mod_els.append(f'<circle cx="{x + 0.5}" cy="{y + 0.5}" r="0.44"/>')
            elif module_style == "rounded":
                mod_els.append(f'<rect x="{x + 0.04}" y="{y + 0.04}" width="0.92" height="0.92" rx="0.28"/>')
            elif module_style == "diamond":
                mod_els.append(f'<polygon points="{x + 0.5},{y + 0.04} {x + 0.96},{y + 0.5} {x + 0.5},{y + 0.96} {x + 0.04},{y + 0.5}"/>')
            elif module_style == "bars_v":
                mod_els.append(f'<rect x="{x + 0.12}" y="{y}" width="0.76" height="1.02" rx="0.34"/>')
            elif module_style == "bars_h":
                mod_els.append(f'<rect x="{x}" y="{y + 0.12}" width="1.02" height="0.76" rx="0.34"/>')
            else:
                mod_els.append(f'<rect x="{x}" y="{y}" width="1.01" height="1.01"/>')
    body.append(f'<g fill="{main_fill}">' + "".join(mod_els) + "</g>")

    # Finder eyes
    ef_fill = _rgba_to_hex(_parse_hex_rgba(eye_frame_hex)) if eye_frame_hex else main_fill
    ep_fill = _rgba_to_hex(_parse_hex_rgba(eye_pupil_hex)) if eye_pupil_hex else main_fill
    eye_els: list[str] = []
    for fr, fc in _finder_origins(n):
        ox = quiet + fc
        oy = quiet + extra_top + fr
        eye_els.append(f'<path d="{_svg_eye_frame_path(ox, oy, eye_frame_style)}" fill="{ef_fill}" fill-rule="evenodd"/>')
        px, py = ox + 2, oy + 2
        if eye_pupil_style == "circle":
            eye_els.append(f'<circle cx="{px + 1.5}" cy="{py + 1.5}" r="1.5" fill="{ep_fill}"/>')
        elif eye_pupil_style == "rounded":
            eye_els.append(f'<rect x="{px}" y="{py}" width="3" height="3" rx="0.85" fill="{ep_fill}"/>')
        elif eye_pupil_style == "diamond":
            eye_els.append(f'<polygon points="{px + 1.5},{py} {px + 3},{py + 1.5} {px + 1.5},{py + 3} {px},{py + 1.5}" fill="{ep_fill}"/>')
        elif eye_pupil_style == "leaf":
            eye_els.append(f'<path d="M {px + 1.1},{py} h 1.9 v 1.9 a 1.1,1.1 0 0 1 -1.1,1.1 h -1.9 v -1.9 a 1.1,1.1 0 0 1 1.1,-1.1 Z" fill="{ep_fill}"/>')
        else:
            eye_els.append(f'<rect x="{px}" y="{py}" width="3" height="3" fill="{ep_fill}"/>')
    body.extend(eye_els)

    # Logo
    if has_logo:
        try:
            raw_bytes = Path(logo_path_str).read_bytes()
            ext = Path(logo_path_str).suffix.lower().lstrip(".")
            mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}" if ext in ("png", "webp", "svg") else "image/png"
            if mime == "image/svg":
                mime = "image/svg+xml"
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            side = n * max(0.10, min(0.32, logo_scale_pct / 100.0))
            pad = side * 0.14
            outer = side + pad * 2
            cx = total / 2.0
            cy = extra_top + total / 2.0
            if logo_bg_mode != "transparent":
                lbg = "#FFFFFF" if logo_bg_mode == "white" else bg_hex
                if logo_shape == "circle":
                    body.append(f'<circle cx="{cx}" cy="{cy}" r="{outer / 2.0}" fill="{lbg}"/>')
                elif logo_shape == "rounded":
                    body.append(f'<rect x="{cx - outer / 2.0}" y="{cy - outer / 2.0}" width="{outer}" height="{outer}" rx="{outer * 0.22}" fill="{lbg}"/>')
                elif logo_shape == "square":
                    body.append(f'<rect x="{cx - outer / 2.0}" y="{cy - outer / 2.0}" width="{outer}" height="{outer}" fill="{lbg}"/>')
            clip_attr = ""
            if logo_shape in ("circle", "rounded"):
                if logo_shape == "circle":
                    defs.append(f'<clipPath id="logoClip"><circle cx="{cx}" cy="{cy}" r="{side / 2.0}"/></clipPath>')
                else:
                    defs.append(f'<clipPath id="logoClip"><rect x="{cx - side / 2.0}" y="{cy - side / 2.0}" width="{side}" height="{side}" rx="{side * 0.18}"/></clipPath>')
                clip_attr = ' clip-path="url(#logoClip)"'
            body.append(f'<image href="data:{mime};base64,{b64}" x="{cx - side / 2.0}" y="{cy - side / 2.0}" width="{side}" height="{side}" preserveAspectRatio="xMidYMid meet"{clip_attr}/>')
        except Exception:
            pass

    if has_frame:
        f_col = _rgba_to_hex(_parse_hex_rgba(options.get("frame_color"), _parse_hex_rgba(fg1)))
        ft_col = _rgba_to_hex(_parse_hex_rgba(options.get("frame_text_color"), (255, 255, 255, 255)))
        if frame_style == "top_bar":
            body.append(f'<rect x="0" y="0" width="{total}" height="{bar_mods}" fill="{f_col}"/>')
            ty = bar_mods * 0.68
        elif frame_style in ("card", "badge"):
            pill_w = min(total - 2, max(total * 0.56, len(frame_text) * 0.95 + 2.4))
            body.append(f'<rect x="{(total - pill_w) / 2.0}" y="{total + 0.45}" width="{pill_w}" height="{bar_mods - 0.9}" rx="{(bar_mods - 0.9) / 2.0}" fill="{f_col}"/>')
            ty = total + bar_mods * 0.66
        else:
            body.append(f'<rect x="0" y="{total}" width="{total}" height="{bar_mods}" fill="{f_col}"/>')
            ty = total + bar_mods * 0.68
        body.append(f'<text x="{total / 2.0}" y="{ty}" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-weight="700" font-size="1.55" fill="{ft_col}">{xml_escape(frame_text)}</text>')

    defs_block = f"<defs>{''.join(defs)}</defs>" if defs else ""
    svg = f'<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="{qr_w}" height="{svg_h}" viewBox="0 0 {total} {vb_h}">{defs_block}{"".join(body)}</svg>\n'
    return svg, qr_w, svg_h


def _verify_scan(pil_rgba, expected_payload: str) -> tuple[str, str]:
    try:
        import zxingcpp
        from PIL import Image
    except Exception:
        return "unavailable", ""
    try:
        bg = Image.new("RGB", pil_rgba.size, (255, 255, 255))
        if pil_rgba.mode == "RGBA":
            bg.paste(pil_rgba, (0, 0), pil_rgba.getchannel("A"))
        else:
            bg.paste(pil_rgba.convert("RGB"), (0, 0))
        results = zxingcpp.read_barcodes(bg)
        if not results:
            return "unreadable", "QR could not be decoded offline. Increase contrast, reduce logo size, or use simpler dots."
        for res in results:
            if res.text == expected_payload:
                return "verified", ""
        return "mismatch", f"Decoded text differed from expected payload ({results[0].text[:40]})."
    except Exception as exc:
        return "unavailable", str(exc)


def render_qr(options: dict[str, Any], out_path: str | Path, is_preview: bool = False) -> dict[str, Any]:
    import segno
    from PIL import Image

    payload = str(options.get("payload") or "").strip()
    if not payload:
        payload = build_payload(str(options.get("payload_type") or "url"), options.get("fields") or {})

    logo_path_str = str(options.get("logo_path") or "").strip()
    has_logo = bool(logo_path_str) and Path(logo_path_str).is_file()
    ec_req = str(options.get("ec_level") or "auto").strip().lower()
    if ec_req == "auto":
        ec = "h" if has_logo else "m"
    elif ec_req in ("l", "m", "q", "h"):
        ec = ec_req
    else:
        ec = "h" if has_logo else "m"

    qr = segno.make(payload, error=ec, micro=False)
    matrix = [[bool(cell) for cell in row] for row in qr.matrix]
    n = len(matrix)

    fg_rgba = _parse_hex_rgba(options.get("fg_color"), (17, 17, 17, 255))
    bg_rgba = (255, 255, 255, 255) if options.get("transparent_bg") else _parse_hex_rgba(options.get("bg_color"), (255, 255, 255, 255))
    contrast = _contrast_ratio(fg_rgba, bg_rgba)

    out_format = str(options.get("out_format") or Path(out_path).suffix.lstrip(".") or "png").strip().lower()
    if out_format == "jpeg":
        out_format = "jpg"

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    target_size = 560 if is_preview else max(256, min(4096, int(options.get("size") or 1024)))
    dpi = max(72, min(600, int(options.get("dpi") or 300)))

    verify_warning = ""
    if out_format == "svg" and not is_preview:
        svg_text, w, h = _render_svg(matrix, options)
        out_file.write_text(svg_text, encoding="utf-8")
        # Also render compact raster strictly for offline zxing-cpp verification
        verify_img = _render_raster(matrix, options, 512)
        scan_status, verify_warning = _verify_scan(verify_img, payload)
    else:
        img = _render_raster(matrix, options, target_size)
        w, h = img.size
        scan_status, verify_warning = _verify_scan(img, payload)

        if out_format == "jpg":
            flat = Image.new("RGB", img.size, bg_rgba[:3])
            flat.paste(img, (0, 0), img.getchannel("A") if img.mode == "RGBA" else None)
            flat.save(out_file, format="JPEG", quality=95, dpi=(dpi, dpi))
        elif out_format == "webp":
            img.save(out_file, format="WEBP", lossless=True)
        elif out_format == "pdf":
            buf = io.BytesIO()
            img.save(buf, format="PNG", dpi=(dpi, dpi))
            png_bytes = buf.getvalue()
            try:
                import pymupdf
                doc = pymupdf.open()
                pw = (w / dpi) * 72.0
                ph = (h / dpi) * 72.0
                pg = doc.new_page(width=pw, height=ph)
                pg.insert_image(pymupdf.Rect(0, 0, pw, ph), stream=png_bytes)
                doc.save(out_file)
                doc.close()
            except Exception:
                img.convert("RGB").save(out_file, format="PDF", resolution=float(dpi))
        else:
            img.save(out_file, format="PNG", dpi=(dpi, dpi))

    warning_parts: list[str] = []
    if contrast < 3.0:
        warning_parts.append(f"Low contrast ({contrast}:1). Dark foreground on light background scans best.")
    if verify_warning:
        warning_parts.append(verify_warning)

    return {
        "output_path": str(out_file.resolve()),
        "output_size": out_file.stat().st_size,
        "width": w,
        "height": h,
        "qr_version": qr.version,
        "matrix_size": n,
        "ec_level": ec.upper(),
        "payload": payload,
        "scan_status": scan_status,
        "contrast_ratio": contrast,
        "warning": " ".join(warning_parts),
    }


def generate_batch_csv(
    csv_path: str | Path,
    out_dir: str | Path,
    options: dict[str, Any],
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    src = Path(csv_path)
    if not src.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    raw_text = src.read_text(encoding="utf-8-sig")
    lines = [ln for ln in raw_text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("CSV file is empty.")

    rows: list[tuple[str, str, str | None]] = []
    reader = csv.reader(lines)
    all_rows = list(reader)
    header = [h.strip().lower() for h in all_rows[0]]
    content_keys = ("content", "url", "text", "payload", "data", "link")
    label_keys = ("filename", "name", "label", "title", "id")

    content_idx = next((i for i, h in enumerate(header) if h in content_keys), None)
    if content_idx is not None:
        label_idx = next((i for i, h in enumerate(header) if h in label_keys), None)
        frame_idx = header.index("frame_text") if "frame_text" in header else None
        for idx, r in enumerate(all_rows[1:], start=1):
            if content_idx >= len(r) or not r[content_idx].strip():
                continue
            lbl = r[label_idx].strip() if (label_idx is not None and label_idx < len(r) and r[label_idx].strip()) else f"qr_{idx:03d}"
            ft = r[frame_idx].strip() if (frame_idx is not None and frame_idx < len(r) and r[frame_idx].strip()) else None
            rows.append((r[content_idx].strip(), lbl, ft))
    else:
        for idx, r in enumerate(all_rows, start=1):
            if not r or not r[0].strip():
                continue
            lbl = r[1].strip() if len(r) > 1 and r[1].strip() else f"qr_{idx:03d}"
            rows.append((r[0].strip(), lbl, None))

    if not rows:
        raise ValueError("No valid QR content rows found in CSV.")

    out_fmt = str(options.get("out_format") or "png").strip().lower()
    if out_fmt == "jpeg":
        out_fmt = "jpg"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_dir = Path(out_dir) / f"kyuer_batch_{stamp}"
    batch_dir.mkdir(parents=True, exist_ok=True)

    output_files: list[str] = []
    failed_rows: list[str] = []
    verified = 0
    total = len(rows)

    for i, (payload, label, frame_override) in enumerate(rows, start=1):
        if progress_cb:
            progress_cb((i - 1) / total * 100.0, f"Generating {i}/{total}: {label}")
        stem = _sanitize_filename(label, f"qr_{i:03d}")
        out_file = batch_dir / f"{stem}.{out_fmt}"
        suffix = 2
        while out_file.exists():
            out_file = batch_dir / f"{stem}_{suffix}.{out_fmt}"
            suffix += 1
        row_opts = dict(options)
        row_opts["payload"] = payload
        row_opts["out_format"] = out_fmt
        if frame_override is not None:
            row_opts["frame_text"] = frame_override
            if row_opts.get("frame_style", "none") == "none":
                row_opts["frame_style"] = "bottom_bar"
        try:
            res = render_qr(row_opts, out_file, is_preview=False)
            output_files.append(res["output_path"])
            if res["scan_status"] == "verified":
                verified += 1
        except Exception as exc:
            failed_rows.append(f"Row {i} ({label}): {exc}")

    if progress_cb:
        progress_cb(100.0, f"Done: {len(output_files)} QR code(s)")

    return {
        "output_dir": str(batch_dir.resolve()),
        "output_files": output_files,
        "count": len(output_files),
        "verified_count": verified,
        "failed_rows": failed_rows,
    }
