"""Archive converters (ZIP, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, and 7Z)."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any

from ..engines import detect_engines, subprocess_kwargs
from .graph import ConversionCancelled, ConversionGraph, ProgressCallback

ARCHIVE_FORMATS = ["zip", "tar", "tar.gz", "tar.bz2", "tar.xz"]

_TAR_READ_MODES = {
    "tar": "r:",
    "tar.gz": "r:gz",
    "tar.bz2": "r:bz2",
    "tar.xz": "r:xz",
}
_TAR_WRITE_MODES = {
    "tar": "w:",
    "tar.gz": "w:gz",
    "tar.bz2": "w:bz2",
    "tar.xz": "w:xz",
}


def _safe_resolve_under(base: Path, member_name: str) -> Path:
    """Prevent Zip-Slip / Tar-Slip directory traversal."""
    base_resolved = base.resolve()
    target = (base_resolved / member_name).resolve()
    if base_resolved != target and base_resolved not in target.parents:
        raise ValueError(f"Unsafe archive entry path rejected: {member_name}")
    return target


def _extract_archive(src: Path, src_ext: str, dest: Path) -> None:
    if src_ext == "zip":
        with zipfile.ZipFile(str(src), "r") as zf:
            for member in zf.infolist():
                _safe_resolve_under(dest, member.filename)
            zf.extractall(str(dest))
        return

    if src_ext in _TAR_READ_MODES:
        with tarfile.open(str(src), _TAR_READ_MODES[src_ext]) as tf:
            for member in tf.getmembers():
                _safe_resolve_under(dest, member.name)
            tf.extractall(str(dest))
        return

    if src_ext == "7z":
        eng = detect_engines()
        sevenzip = eng["sevenzip_path"]
        if not sevenzip:
            raise RuntimeError("7-Zip is required to read .7z archives.")
        res = subprocess.run(
            [sevenzip, "x", str(src.resolve()), f"-o{dest.resolve()}", "-y"],
            capture_output=True,
            text=True,
            timeout=300,
            **subprocess_kwargs(),
        )
        if res.returncode != 0:
            raise RuntimeError(f"7-Zip extraction failed: {res.stderr or res.stdout}")
        return

    raise ValueError(f"Unsupported archive input: .{src_ext}")


def _pack_archive(src_dir: Path, dst: Path, dst_ext: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst_ext == "zip":
        with zipfile.ZipFile(str(dst), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in src_dir.rglob("*"):
                if item.is_file():
                    zf.write(str(item), arcname=item.relative_to(src_dir).as_posix())
        return

    if dst_ext in _TAR_WRITE_MODES:
        with tarfile.open(str(dst), _TAR_WRITE_MODES[dst_ext]) as tf:
            for item in sorted(src_dir.iterdir()):
                tf.add(str(item), arcname=item.name)
        return

    if dst_ext == "7z":
        eng = detect_engines()
        sevenzip = eng["sevenzip_path"]
        if not sevenzip:
            raise RuntimeError("7-Zip is required to create .7z archives.")
        if dst.exists():
            dst.unlink()
        res = subprocess.run(
            [sevenzip, "a", "-t7z", str(dst.resolve()), "*"],
            cwd=str(src_dir.resolve()),
            capture_output=True,
            text=True,
            timeout=300,
            **subprocess_kwargs(),
        )
        if res.returncode != 0:
            raise RuntimeError(f"7-Zip compression failed: {res.stderr or res.stdout}")
        return

    raise ValueError(f"Unsupported archive output: .{dst_ext}")


def _archive_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    progress_cb(15.0, f"Extracting {src_ext.upper()}")
    with tempfile.TemporaryDirectory(prefix="omni_arc_") as td:
        tmp_path = Path(td)
        _extract_archive(src, src_ext, tmp_path)
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled.")
        progress_cb(60.0, f"Packing {dst_ext.upper()}")
        _pack_archive(tmp_path, dst, dst_ext)
    progress_cb(95.0, "Done")
    return dst


def register_archive_converters(graph: ConversionGraph) -> None:
    eng = detect_engines()
    formats = list(ARCHIVE_FORMATS)
    if eng["sevenzip_path"]:
        formats.append("7z")
    graph.register(
        formats,
        formats,
        _archive_convert,
        engine="ZIP / TAR / 7-Zip" if eng["sevenzip_path"] else "ZIP / TAR",
        weight=2,
        category="archives",
    )
