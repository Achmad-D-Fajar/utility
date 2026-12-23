"""Offline binary and library discovery for OmniConvert."""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_OFFICE_ROOTS = [
    Path(r"C:\Program Files\Microsoft Office\root\Office16"),
    Path(r"C:\Program Files (x86)\Microsoft Office\root\Office16"),
    Path(r"C:\Program Files\Microsoft Office\Office16"),
    Path(r"C:\Program Files (x86)\Microsoft Office\Office16"),
    Path(r"C:\Program Files\Microsoft Office\root\Office15"),
    Path(r"C:\Program Files (x86)\Microsoft Office\Office15"),
]

_LIBREOFFICE_PATHS = [
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
]

_BROWSER_PATHS = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]

_SEVENZIP_PATHS = [
    Path(r"C:\Program Files\7-Zip\7z.exe"),
    Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
]


def subprocess_kwargs() -> dict[str, Any]:
    """Return platform kwargs that suppress console windows on Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _first_existing(paths: list[Path]) -> str | None:
    for p in paths:
        if p.is_file():
            return str(p)
    return None


def _can_import(module_name: str) -> bool:
    try:
        __import__(module_name)
        return True
    except Exception:
        return False


def _probe_ffmpeg() -> tuple[str | None, str | None, set[str]]:
    local_bin = PROJECT_ROOT / "bin" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    ffmpeg_path: str | None = None
    source: str | None = None

    if local_bin.is_file():
        ffmpeg_path = str(local_bin)
        source = "bundled ./bin"
    else:
        try:
            import imageio_ffmpeg  # type: ignore

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                ffmpeg_path = str(exe)
                source = "imageio-ffmpeg"
        except Exception:
            pass

    if not ffmpeg_path:
        found = shutil.which("ffmpeg")
        if found:
            ffmpeg_path = found
            source = "PATH"

    encoders: set[str] = set()
    if ffmpeg_path:
        try:
            res = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=15,
                **subprocess_kwargs(),
            )
            for line in res.stdout.splitlines():
                m = re.match(r"^\s*[VAS\.][F\.][S\.][X\.][B\.][D\.]\s+([a-zA-Z0-9_]+)\s", line)
                if m:
                    encoders.add(m.group(1))
        except Exception:
            pass

    return ffmpeg_path, source, encoders


def _probe_version(cmd: list[str]) -> str | None:
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            **subprocess_kwargs(),
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return out[0] if out else None
    except Exception:
        return None


def _office_exe(name: str) -> str | None:
    return _first_existing([root / name for root in _OFFICE_ROOTS])


@functools.lru_cache(maxsize=1)
def detect_engines() -> dict[str, Any]:
    """Detect all locally available offline conversion engines (cached)."""
    ffmpeg_path, ffmpeg_source, ffmpeg_encoders = _probe_ffmpeg()
    ffmpeg_version = None
    if ffmpeg_path:
        raw = _probe_version([ffmpeg_path, "-version"])
        if raw:
            ffmpeg_version = raw.split(" Copyright")[0].strip()

    has_pywin32 = sys.platform == "win32" and _can_import("win32com.client") and _can_import("pythoncom")
    word_exe = _office_exe("WINWORD.EXE") if has_pywin32 else None
    excel_exe = _office_exe("EXCEL.EXE") if has_pywin32 else None
    ppt_exe = _office_exe("POWERPNT.EXE") if has_pywin32 else None

    soffice_path = shutil.which("soffice") or shutil.which("libreoffice") or _first_existing(_LIBREOFFICE_PATHS)
    browser_path = _first_existing(_BROWSER_PATHS)
    browser_name = None
    if browser_path:
        browser_name = "Microsoft Edge" if "msedge" in browser_path.lower() else "Google Chrome"

    sevenzip_path = _first_existing(_SEVENZIP_PATHS) or shutil.which("7z")

    has_pillow = _can_import("PIL.Image")
    has_heif = _can_import("pillow_heif")
    has_fitz = _can_import("pymupdf")
    has_img2pdf = _can_import("img2pdf")
    has_docx = _can_import("docx")
    has_pptx = _can_import("pptx")
    has_reportlab = _can_import("reportlab")
    has_bs4 = _can_import("bs4")
    has_md = _can_import("markdown_it")
    has_pandas = _can_import("pandas")
    has_openpyxl = _can_import("openpyxl")
    has_xlsxwriter = _can_import("xlsxwriter")
    has_pyarrow = _can_import("pyarrow")
    has_yaml = _can_import("yaml")
    has_pypdf = _can_import("pypdf")
    has_tk = _can_import("tkinter")

    return {
        "ffmpeg_path": ffmpeg_path,
        "ffmpeg_source": ffmpeg_source,
        "ffmpeg_version": ffmpeg_version,
        "ffmpeg_encoders": ffmpeg_encoders,
        "pywin32": has_pywin32,
        "word_exe": word_exe,
        "excel_exe": excel_exe,
        "ppt_exe": ppt_exe,
        "soffice_path": soffice_path,
        "browser_path": browser_path,
        "browser_name": browser_name,
        "sevenzip_path": sevenzip_path,
        "pillow": has_pillow,
        "pillow_heif": has_heif,
        "pymupdf": has_fitz,
        "img2pdf": has_img2pdf,
        "python_docx": has_docx,
        "python_pptx": has_pptx,
        "reportlab": has_reportlab,
        "bs4": has_bs4,
        "markdown_it": has_md,
        "pandas": has_pandas,
        "openpyxl": has_openpyxl,
        "xlsxwriter": has_xlsxwriter,
        "pyarrow": has_pyarrow,
        "pyyaml": has_yaml,
        "pypdf": has_pypdf,
        "tkinter": has_tk,
    }


def engines_summary() -> list[dict[str, Any]]:
    """Return UI-friendly engine diagnostics list without raw sets."""
    e = detect_engines()
    enc = e["ffmpeg_encoders"]
    codec_highlights = [c for c in ("libx264", "libx265", "libvpx-vp9", "libmp3lame", "aac", "flac", "libvorbis", "libopus") if c in enc]

    items = [
        {
            "id": "ffmpeg",
            "name": "FFmpeg",
            "role": "Video, audio, extraction, GIF, waveforms",
            "available": bool(e["ffmpeg_path"]),
            "detail": f"{e['ffmpeg_version'] or 'Ready'} ({len(enc)} encoders)" if e["ffmpeg_path"] else "Not found",
            "codecs": codec_highlights,
        },
        {
            "id": "word_com",
            "name": "Microsoft Word COM",
            "role": "DOC, DOCX, RTF, ODT to PDF and PDF reflow",
            "available": bool(e["word_exe"]),
            "detail": os.path.basename(e["word_exe"]) if e["word_exe"] else "Not available",
        },
        {
            "id": "excel_com",
            "name": "Microsoft Excel COM",
            "role": "XLS, XLSX, ODS, CSV to PDF",
            "available": bool(e["excel_exe"]),
            "detail": os.path.basename(e["excel_exe"]) if e["excel_exe"] else "Not available",
        },
        {
            "id": "ppt_com",
            "name": "Microsoft PowerPoint COM",
            "role": "PPT, PPTX, ODP to PDF",
            "available": bool(e["ppt_exe"]),
            "detail": os.path.basename(e["ppt_exe"]) if e["ppt_exe"] else "Not available",
        },
        {
            "id": "libreoffice",
            "name": "LibreOffice",
            "role": "Optional Office document fallback",
            "available": bool(e["soffice_path"]),
            "detail": e["soffice_path"] or "Not installed (optional)",
        },
        {
            "id": "browser_pdf",
            "name": e["browser_name"] or "Headless Browser",
            "role": "HTML and Markdown to print-ready PDF",
            "available": bool(e["browser_path"]),
            "detail": os.path.basename(e["browser_path"]) if e["browser_path"] else "Not found",
        },
        {
            "id": "pymupdf",
            "name": "PyMuPDF",
            "role": "PDF rendering, SVG, text extraction, merge",
            "available": bool(e["pymupdf"]),
            "detail": "Ready" if e["pymupdf"] else "Not installed",
        },
        {
            "id": "pillow",
            "name": "Pillow + HEIF + img2pdf",
            "role": "Raster images, HEIC, AVIF, ICO, lossless PDF",
            "available": bool(e["pillow"]),
            "detail": "Ready (HEIF enabled)" if (e["pillow"] and e["pillow_heif"]) else ("Ready" if e["pillow"] else "Not installed"),
        },
        {
            "id": "reportlab",
            "name": "ReportLab & Office Python",
            "role": "Pure-Python PDF, DOCX, PPTX fallbacks",
            "available": bool(e["reportlab"] and e["python_docx"] and e["python_pptx"]),
            "detail": "Ready" if (e["reportlab"] and e["python_docx"] and e["python_pptx"]) else "Partial",
        },
        {
            "id": "data",
            "name": "Pandas, OpenPyXL, PyArrow",
            "role": "Spreadsheets, JSON, YAML, XML, Parquet",
            "available": bool(e["pandas"] and e["openpyxl"] and e["pyyaml"]),
            "detail": "Ready (with Parquet)" if (e["pandas"] and e["pyarrow"]) else ("Ready" if e["pandas"] else "Partial"),
        },
        {
            "id": "sevenzip",
            "name": "7-Zip",
            "role": "7Z archives and extraction",
            "available": bool(e["sevenzip_path"]),
            "detail": os.path.basename(e["sevenzip_path"]) if e["sevenzip_path"] else "ZIP and TAR built in",
        },
    ]
    return items
