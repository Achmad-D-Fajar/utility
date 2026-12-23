"""Directed conversion graph with Dijkstra shortest-path routing."""

from __future__ import annotations

import heapq
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ProgressCallback = Callable[[float, str], None]
ConverterFn = Callable[[Path, Path, str, str, dict[str, Any], ProgressCallback, threading.Event], Path]

# Compound extensions checked longest-first before falling back to Path.suffix
COMPOUND_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz")

EXT_ALIASES: dict[str, str] = {
    "jpeg": "jpg",
    "jfif": "jpg",
    "tif": "tiff",
    "htm": "html",
    "yml": "yaml",
    "mpg": "mpeg",
    "tgz": "tar.gz",
    "tbz2": "tar.bz2",
    "txz": "tar.xz",
    "wave": "wav",
    "oga": "ogg",
    "m4v": "mp4",
}

FORMAT_LABELS: dict[str, str] = {
    # Documents
    "pdf": "PDF",
    "doc": "DOC",
    "docx": "DOCX",
    "rtf": "RTF",
    "odt": "ODT",
    "txt": "TXT",
    "md": "Markdown",
    "html": "HTML",
    "htm": "HTM",
    "ppt": "PPT",
    "pptx": "PPTX",
    "odp": "ODP",
    "xls": "XLS",
    "xlsx": "XLSX",
    "ods": "ODS",
    # Images
    "png": "PNG",
    "jpg": "JPG",
    "jpeg": "JPEG",
    "webp": "WebP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIF",
    "gif": "GIF",
    "ico": "ICO",
    "avif": "AVIF",
    "heic": "HEIC",
    "heif": "HEIF",
    "svg": "SVG",
    "tga": "TGA",
    "ppm": "PPM",
    # Video
    "mp4": "MP4",
    "mkv": "MKV",
    "webm": "WebM",
    "mov": "MOV",
    "avi": "AVI",
    "flv": "FLV",
    "wmv": "WMV",
    "m4v": "M4V",
    "mpeg": "MPEG",
    "mpg": "MPG",
    "3gp": "3GP",
    "ts": "TS",
    "ogv": "OGV",
    # Audio
    "mp3": "MP3",
    "wav": "WAV",
    "flac": "FLAC",
    "aac": "AAC",
    "ogg": "OGG",
    "m4a": "M4A",
    "opus": "Opus",
    "wma": "WMA",
    "aiff": "AIFF",
    "ac3": "AC3",
    "amr": "AMR",
    "mka": "MKA",
    # Data
    "csv": "CSV",
    "tsv": "TSV",
    "json": "JSON",
    "yaml": "YAML",
    "yml": "YML",
    "xml": "XML",
    "parquet": "Parquet",
    # Archives
    "zip": "ZIP",
    "tar": "TAR",
    "tar.gz": "TAR.GZ",
    "tar.bz2": "TAR.BZ2",
    "tar.xz": "TAR.XZ",
    "7z": "7Z",
}

FORMAT_CATEGORIES: dict[str, str] = {
    # Documents
    **{ext: "documents" for ext in ("pdf", "doc", "docx", "rtf", "odt", "txt", "md", "html", "htm", "ppt", "pptx", "odp")},
    # Images
    **{ext: "images" for ext in ("png", "jpg", "jpeg", "jfif", "webp", "bmp", "tiff", "tif", "gif", "ico", "avif", "heic", "heif", "svg", "tga", "ppm")},
    # Video
    **{ext: "video" for ext in ("mp4", "mkv", "webm", "mov", "avi", "flv", "wmv", "m4v", "mpeg", "mpg", "3gp", "ts", "ogv")},
    # Audio
    **{ext: "audio" for ext in ("mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma", "aiff", "ac3", "amr", "mka")},
    # Data & Spreadsheets
    **{ext: "data" for ext in ("csv", "tsv", "xls", "xlsx", "ods", "json", "yaml", "yml", "xml", "parquet")},
    # Archives
    **{ext: "archives" for ext in ("zip", "tar", "tar.gz", "tgz", "tar.bz2", "tbz2", "tar.xz", "txz", "7z")},
}

# Preferred default targets for quick-convert presets
CATEGORY_PRIORITY_TARGETS: dict[str, list[str]] = {
    "documents": ["pdf", "docx", "txt", "html", "md", "png", "jpg"],
    "images": ["pdf", "png", "jpg", "webp", "bmp", "tiff", "gif", "ico", "avif"],
    "video": ["mp4", "mkv", "webm", "mov", "avi", "gif", "mp3", "wav", "flac", "m4a", "ogg", "aac"],
    "audio": ["mp3", "wav", "flac", "m4a", "ogg", "opus", "aac", "wma", "aiff", "mp4"],
    "data": ["xlsx", "csv", "json", "yaml", "xml", "parquet", "html", "md", "pdf"],
    "archives": ["zip", "tar.gz", "tar", "tar.bz2", "tar.xz", "7z"],
}

# Distinct output formats exposed in the UI target dropdown per category
CANONICAL_TARGETS: dict[str, list[str]] = {
    "documents": ["pdf", "docx", "doc", "rtf", "odt", "txt", "md", "html"],
    "images": ["png", "jpg", "webp", "bmp", "tiff", "gif", "ico", "avif", "heic", "tga", "ppm"],
    "video": ["mp4", "mkv", "webm", "mov", "avi", "flv", "wmv", "mpeg", "3gp", "ts", "ogv", "gif"],
    "audio": ["mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma", "aiff", "ac3", "mka"],
    "data": ["xlsx", "csv", "tsv", "json", "yaml", "xml", "parquet", "html", "md"],
    "archives": ["zip", "tar.gz", "tar", "tar.bz2", "tar.xz", "7z"],
}


def normalize_ext(ext: str) -> str:
    """Normalize extension string (strip leading dot, lowercase)."""
    clean = ext.strip().lower().lstrip(".")
    return EXT_ALIASES.get(clean, clean)


def raw_ext_from_path(filename_or_path: str | Path) -> str:
    """Extract lowercase extension (preserving compound tar.* extensions)."""
    name = Path(filename_or_path).name.lower()
    for compound in COMPOUND_EXTS:
        if name.endswith(compound):
            return compound.lstrip(".")
    if name.endswith(".tgz"):
        return "tgz"
    if name.endswith(".tbz2"):
        return "tbz2"
    if name.endswith(".txz"):
        return "txz"
    return Path(name).suffix.lstrip(".")


def stem_from_filename(filename_or_path: str | Path) -> str:
    """Return stem removing compound tar.* extensions cleanly."""
    name = Path(filename_or_path).name
    low = name.lower()
    for compound in COMPOUND_EXTS:
        if low.endswith(compound):
            return name[: -len(compound)]
    return Path(name).stem


def get_category(ext: str) -> str:
    norm = normalize_ext(ext)
    return FORMAT_CATEGORIES.get(norm, FORMAT_CATEGORIES.get(ext.lower().lstrip("."), "other"))


class ConversionCancelled(Exception):
    """Raised when a user cancels an active conversion job."""


@dataclass
class ConversionEdge:
    src: str
    dst: str
    fn: ConverterFn
    engine: str
    weight: int = 10
    category: str = "other"


@dataclass
class ConversionResult:
    output_path: Path
    output_filename: str
    route: str
    hops: int
    engine: str


class ConversionGraph:
    """Directed weighted graph supporting direct and multi-hop offline conversions."""

    def __init__(self) -> None:
        self._edges: dict[str, list[ConversionEdge]] = {}
        self._known_formats: set[str] = set()

    def register(
        self,
        src_exts: list[str] | tuple[str, ...],
        dst_exts: list[str] | tuple[str, ...],
        fn: ConverterFn,
        engine: str,
        weight: int = 10,
        category: str = "other",
        allow_same: bool = False,
    ) -> None:
        norm_srcs = list(dict.fromkeys(normalize_ext(s) for s in src_exts))
        norm_dsts = list(dict.fromkeys(normalize_ext(d) for d in dst_exts))
        for s in norm_srcs:
            self._known_formats.add(s)
            bucket = self._edges.setdefault(s, [])
            for d in norm_dsts:
                self._known_formats.add(d)
                if s == d and not allow_same:
                    continue
                bucket.append(ConversionEdge(src=s, dst=d, fn=fn, engine=engine, weight=weight, category=category))

    def _best_direct_edge(self, src: str, dst: str) -> ConversionEdge | None:
        candidates = [e for e in self._edges.get(src, []) if e.dst == dst]
        if not candidates:
            return None
        return min(candidates, key=lambda e: e.weight)

    def find_path(self, src_ext: str, dst_ext: str, max_hops: int = 3) -> list[ConversionEdge] | None:
        src = normalize_ext(src_ext)
        dst = normalize_ext(dst_ext)

        # Allow explicit re-encode (same format, e.g. mp4 -> mp4 compression, jpg -> jpg resize)
        if src == dst:
            same_edge = self._best_direct_edge(src, dst)
            return [same_edge] if same_edge else None

        # Dijkstra with hop limit
        counter = 0
        # Heap items: (total_weight, hops, tie_breaker, current_node, path)
        heap: list[tuple[int, int, int, str, list[ConversionEdge]]] = [(0, 0, 0, src, [])]
        best_cost: dict[tuple[str, int], int] = {(src, 0): 0}

        while heap:
            cost, hops, _, node, path = heapq.heappop(heap)
            if node == dst and path:
                return path
            if hops >= max_hops:
                continue
            if cost > best_cost.get((node, hops), float("inf")):
                continue

            # Pick lowest-weight edge per destination from this node
            per_dst: dict[str, ConversionEdge] = {}
            for edge in self._edges.get(node, []):
                if edge.dst == node:
                    continue
                prev = per_dst.get(edge.dst)
                if prev is None or edge.weight < prev.weight:
                    per_dst[edge.dst] = edge

            for nxt, edge in per_dst.items():
                if any(step.src == nxt for step in path):
                    continue
                new_cost = cost + edge.weight
                new_hops = hops + 1
                state = (nxt, new_hops)
                if new_cost < best_cost.get(state, float("inf")):
                    best_cost[state] = new_cost
                    counter += 1
                    heapq.heappush(heap, (new_cost, new_hops, counter, nxt, path + [edge]))

        return None

    def get_all_formats(self) -> dict[str, Any]:
        """Return known formats grouped by category and graph edge statistics."""
        grouped: dict[str, list[dict[str, str]]] = {
            "documents": [],
            "images": [],
            "video": [],
            "audio": [],
            "data": [],
            "archives": [],
        }
        for ext in sorted(self._known_formats):
            cat = get_category(ext)
            if cat in grouped:
                grouped[cat].append({"ext": ext, "label": FORMAT_LABELS.get(ext, ext.upper())})

        # Compute total reachable pairs (including multi-hop up to 3)
        pair_count = 0
        for s in self._known_formats:
            pair_count += len(self._reachable_map(s, max_hops=3))

        return {
            "categories": grouped,
            "total_formats": len(self._known_formats),
            "total_pairs": pair_count,
        }

    def _reachable_map(self, src_ext: str, max_hops: int = 3) -> dict[str, list[ConversionEdge]]:
        """BFS/Dijkstra map of every reachable destination from src_ext within max_hops."""
        src = normalize_ext(src_ext)
        result: dict[str, list[ConversionEdge]] = {}
        best_cost: dict[str, int] = {}

        # Include same-format re-encode if registered
        same = self._best_direct_edge(src, src)
        if same:
            result[src] = [same]

        counter = 0
        heap: list[tuple[int, int, int, str, list[ConversionEdge]]] = [(0, 0, 0, src, [])]
        visited_states: dict[tuple[str, int], int] = {(src, 0): 0}

        while heap:
            cost, hops, _, node, path = heapq.heappop(heap)
            if cost > visited_states.get((node, hops), float("inf")):
                continue
            if node != src and path:
                if node not in best_cost or cost < best_cost[node]:
                    best_cost[node] = cost
                    result[node] = path
            if hops >= max_hops:
                continue

            per_dst: dict[str, ConversionEdge] = {}
            for edge in self._edges.get(node, []):
                if edge.dst == node:
                    continue
                prev = per_dst.get(edge.dst)
                if prev is None or edge.weight < prev.weight:
                    per_dst[edge.dst] = edge

            for nxt, edge in per_dst.items():
                if nxt == src or any(step.src == nxt for step in path):
                    continue
                new_cost = cost + edge.weight
                new_hops = hops + 1
                state = (nxt, new_hops)
                if new_cost < visited_states.get(state, float("inf")):
                    visited_states[state] = new_cost
                    counter += 1
                    heapq.heappush(heap, (new_cost, new_hops, counter, nxt, path + [edge]))

        return result

    def get_targets(self, src_ext: str) -> dict[str, Any]:
        """Return reachable targets grouped cleanly for UI display."""
        norm_src = normalize_ext(src_ext)
        src_cat = get_category(norm_src)
        reachable = self._reachable_map(norm_src, max_hops=3)

        def _entry(ext: str) -> dict[str, Any]:
            path = reachable[ext]
            route_desc = path[0].engine if len(path) == 1 else " → ".join([norm_src] + [p.dst for p in path])
            return {
                "ext": ext,
                "label": FORMAT_LABELS.get(ext, ext.upper()),
                "category": get_category(ext),
                "hops": len(path),
                "engine": path[0].engine if len(path) == 1 else f"{len(path)} steps",
                "route": route_desc,
                "reencode": ext == norm_src,
            }

        priority_list: list[dict[str, Any]] = []
        seen_priority: set[str] = set()
        for ext in CATEGORY_PRIORITY_TARGETS.get(src_cat, []):
            if ext in reachable and ext not in seen_priority:
                priority_list.append(_entry(ext))
                seen_priority.add(ext)

        groups: dict[str, list[dict[str, Any]]] = {}
        order = ["documents", "images", "video", "audio", "data", "archives"]
        for cat in order:
            ordered_exts = [e for e in CANONICAL_TARGETS.get(cat, []) if e in reachable]
            extras = sorted(e for e in reachable if get_category(e) == cat and e not in ordered_exts)
            items = [_entry(e) for e in ordered_exts + extras]
            if items:
                groups[cat] = items

        return {
            "src_ext": norm_src,
            "category": src_cat,
            "priority": priority_list,
            "groups": groups,
            "total": len(reachable),
        }

    def execute(
        self,
        src_path: Path,
        dst_ext: str,
        out_dir: Path,
        options: dict[str, Any] | None = None,
        progress_cb: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
        original_filename: str | None = None,
    ) -> ConversionResult:
        opts = options or {}
        cancel = cancel_event or threading.Event()
        raw_src = raw_ext_from_path(original_filename or src_path)
        norm_src = normalize_ext(raw_src)
        norm_dst = normalize_ext(dst_ext)

        path = self.find_path(norm_src, norm_dst, max_hops=3)
        if not path:
            raise ValueError(f"No offline conversion route found from .{norm_src} to .{norm_dst}.")

        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir = out_dir / f".work_{uuid.uuid4().hex[:8]}"
        work_dir.mkdir(parents=True, exist_ok=True)

        stem = stem_from_filename(original_filename or src_path)
        total_hops = len(path)
        current_path = src_path
        current_ext = norm_src
        engines_used: list[str] = []

        def _noop(_p: float, _msg: str) -> None:
            pass

        cb = progress_cb or _noop

        try:
            for idx, edge in enumerate(path):
                if cancel.is_set():
                    raise ConversionCancelled("Conversion cancelled.")

                is_last = idx == total_hops - 1
                hop_base = (idx / total_hops) * 100.0
                hop_span = 100.0 / total_hops

                def _scaled(pct: float, stage: str, _b: float = hop_base, _s: float = hop_span) -> None:
                    clamped = max(0.0, min(100.0, pct))
                    cb(_b + (clamped / 100.0) * _s, stage)

                hop_dir = out_dir if is_last else (work_dir / f"hop_{idx}")
                hop_dir.mkdir(parents=True, exist_ok=True)
                target_out = hop_dir / f"{stem}.{edge.dst}"

                hop_label = f"{edge.engine}" if total_hops == 1 else f"Step {idx + 1}/{total_hops} · {edge.engine}"
                _scaled(2.0, hop_label)

                produced = edge.fn(current_path, target_out, current_ext, edge.dst, opts, _scaled, cancel)
                if not produced or not produced.exists():
                    raise RuntimeError(f"{edge.engine} did not produce output for .{current_ext} -> .{edge.dst}.")

                engines_used.append(edge.engine)
                current_path = produced
                current_ext = raw_ext_from_path(produced)

                if cancel.is_set():
                    raise ConversionCancelled("Conversion cancelled.")

            # Ensure final file sits directly inside out_dir
            if current_path.parent != out_dir:
                final_path = out_dir / current_path.name
                shutil.move(str(current_path), str(final_path))
                current_path = final_path

            cb(100.0, "Done")
            route_str = engines_used[0] if total_hops == 1 else " → ".join([norm_src] + [e.dst for e in path])
            return ConversionResult(
                output_path=current_path,
                output_filename=current_path.name,
                route=route_str,
                hops=total_hops,
                engine=engines_used[-1],
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
