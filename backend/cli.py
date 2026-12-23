"""Unified JSON-lines CLI bridge for the native Utility WPF desktop suite."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _cmd_health(apps_csv: str = "") -> int:
    all_apps = ("konvert", "grappost", "bgdel", "kompress", "edid", "extrak", "kyuer")
    if apps_csv.strip():
        requested = [a.strip().lower() for a in apps_csv.split(",") if a.strip().lower() in all_apps]
        # preserve order, dedupe
        seen: set[str] = set()
        selected = [a for a in requested if not (a in seen or seen.add(a))]
    else:
        selected = list(all_apps)

    payload: dict[str, Any] = {"event": "health"}

    if "konvert" in selected:
        try:
            from backend.konvert.converters import build_graph
            from backend.konvert.engines import engines_summary as k_summary

            graph = build_graph()
            fmt = graph.get_all_formats()
            k_eng = k_summary()
            payload["konvert"] = {
                "active_engines": sum(1 for e in k_eng if e["available"]),
                "total_engines": len(k_eng),
                "total_formats": fmt["total_formats"],
                "total_pairs": fmt["total_pairs"],
                "engines": k_eng,
            }
        except Exception as exc:
            payload["konvert"] = {"available": False, "error": str(exc)}

    if "grappost" in selected:
        try:
            from backend.grappost.engines import engines_summary as g_summary

            g_eng = g_summary()
            payload["grappost"] = {
                "active_engines": sum(1 for e in g_eng if e["available"]),
                "total_engines": len(g_eng),
                "engines": g_eng,
            }
        except Exception as exc:
            payload["grappost"] = {"available": False, "error": str(exc)}

    if "bgdel" in selected:
        try:
            from backend.bgdel.remover import MODELS_DIR, list_models

            models = list_models()
            payload["bgdel"] = {
                "models_dir": str(MODELS_DIR),
                "cached_count": sum(1 for m in models if m["cached"]),
                "models": models,
            }
        except Exception as exc:
            payload["bgdel"] = {"available": False, "error": str(exc)}

    if "kompress" in selected:
        try:
            from backend.kompress.compressor import kompress_engines_summary as c_summary

            c_eng = c_summary()
            payload["kompress"] = {
                "active_engines": sum(1 for e in c_eng if e["available"]),
                "total_engines": len(c_eng),
                "engines": c_eng,
            }
        except Exception as exc:
            payload["kompress"] = {"available": False, "error": str(exc)}

    if "edid" in selected:
        try:
            from backend.edid.editor import edid_engines_summary as e_summary

            e_eng = e_summary()
            payload["edid"] = {
                "active_engines": sum(1 for e in e_eng if e["available"]),
                "total_engines": len(e_eng),
                "engines": e_eng,
            }
        except Exception as exc:
            payload["edid"] = {"available": False, "error": str(exc)}

    if "extrak" in selected:
        try:
            from backend.extrak.extractor import WHISPER_MODELS_DIR, extrak_engines_summary as x_summary, list_whisper_models

            x_eng = x_summary()
            w_models = list_whisper_models()
            payload["extrak"] = {
                "active_engines": sum(1 for e in x_eng if e["available"]),
                "total_engines": len(x_eng),
                "engines": x_eng,
                "whisper_dir": str(WHISPER_MODELS_DIR),
                "whisper_cached": sum(1 for m in w_models if m["cached"]),
                "whisper_models": w_models,
            }
        except Exception as exc:
            payload["extrak"] = {"available": False, "error": str(exc)}

    if "kyuer" in selected:
        try:
            from backend.kyuer.generator import kyuer_engines_summary as q_summary

            q_eng = q_summary()
            payload["kyuer"] = {
                "active_engines": sum(1 for e in q_eng if e["available"]),
                "total_engines": len(q_eng),
                "engines": q_eng,
            }
        except Exception as exc:
            payload["kyuer"] = {"available": False, "error": str(exc)}

    _emit(payload)
    return 0


def _cmd_konvert_targets(ext: str) -> int:
    from backend.konvert.converters import build_graph

    _emit({"event": "targets", "data": build_graph().get_targets(ext)})
    return 0


def _cmd_konvert_run(src_str: str, dst_ext: str, out_dir_str: str, options_json: str) -> int:
    from backend.konvert.converters import build_graph

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"Source file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    options = json.loads(options_json) if options_json else {}

    started = time.monotonic()
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = build_graph().execute(src, dst_ext, out_dir, options, _cb, threading.Event(), src.name)
        _emit({
            "event": "done",
            "output_path": str(res.output_path.resolve()),
            "output_filename": res.output_filename,
            "output_size": res.output_path.stat().st_size,
            "route": res.route,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        })
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_konvert_merge_pdf(files_json: str, out_path_str: str, options_json: str) -> int:
    from backend.konvert.converters import build_graph
    from backend.konvert.converters.images import merge_to_pdf

    raw_paths = json.loads(files_json)
    items = [(Path(p), Path(p).name) for p in raw_paths if Path(p).is_file()]
    if len(items) < 2:
        _emit({"event": "error", "error": "Select at least two existing files to merge."})
        return 1
    out_path = Path(out_path_str)
    options = json.loads(options_json) if options_json else {}
    started = time.monotonic()
    try:
        produced = merge_to_pdf(items, out_path, options, build_graph(), lambda p, s: _emit({"event": "progress", "progress": round(p, 1), "stage": s}), threading.Event())
        _emit({
            "event": "done",
            "output_path": str(produced.resolve()),
            "output_filename": produced.name,
            "output_size": produced.stat().st_size,
            "route": f"Merged {len(items)} files → PDF",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        })
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_konvert_contact_sheet(files_json: str, out_path_str: str, options_json: str) -> int:
    from backend.konvert.converters.images import create_contact_sheet

    raw_paths = json.loads(files_json)
    paths = [Path(p) for p in raw_paths if Path(p).is_file()]
    if not paths:
        _emit({"event": "error", "error": "Select at least one image for the contact sheet."})
        return 1
    out_path = Path(out_path_str)
    options = json.loads(options_json) if options_json else {}
    try:
        res = create_contact_sheet(paths, out_path, options, lambda p, s: _emit({"event": "progress", "progress": round(p, 1), "stage": s}))
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_grappost_parse(text_b64: str) -> int:
    from backend.grappost.router import choose_engine, detect_platform, parse_urls

    text = base64.b64decode(text_b64.encode("ascii")).decode("utf-8", errors="replace") if text_b64 else ""
    items = []
    for u in parse_urls(text):
        info = detect_platform(u)
        items.append({"url": u, "platform": info["platform"], "platform_label": info["label"], "engine_hint": choose_engine(u, "video")})
    _emit({"event": "urls", "items": items})
    return 0


def _cmd_grappost_probe(raw_url: str, settings_json: str) -> int:
    from backend.grappost.downloader import probe_url
    from backend.grappost.router import validate_url

    try:
        info = probe_url(validate_url(raw_url), json.loads(settings_json) if settings_json else {})
        _emit({"event": "probe", "data": info})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_grappost_download(raw_url: str, out_dir_str: str, options_json: str, settings_json: str) -> int:
    from backend.grappost.downloader import execute_download
    from backend.grappost.router import validate_url

    try:
        url = validate_url(raw_url)
    except Exception as exc:
        _emit({"event": "error", "error": str(exc)})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else (Path.home() / "Downloads" / "Grappost")
    out_dir.mkdir(parents=True, exist_ok=True)
    options = json.loads(options_json) if options_json else {}
    settings = json.loads(settings_json) if settings_json else {}

    started = time.monotonic()
    last_emit = 0.0

    def _cb(pct: float, stage: str, speed: str, eta: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage, "speed": speed, "eta": eta})

    try:
        res = execute_download(url, out_dir, options, settings, _cb, threading.Event())
        _emit({
            "event": "done",
            "title": res.title,
            "files": res.files,
            "folder": res.folder,
            "engine": res.engine,
            "media_count": res.media_count,
            "total_size": res.total_size,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        })
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_bgdel_models() -> int:
    from backend.bgdel.remover import MODELS_DIR, list_models

    _emit({"event": "models", "models_dir": str(MODELS_DIR), "models": list_models()})
    return 0


def _cmd_bgdel_remove(src_str: str, out_dir_str: str, options_json: str) -> int:
    from backend.bgdel.remover import remove_background

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"Image file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    options = json.loads(options_json) if options_json else {}
    try:
        res = remove_background(src, out_dir, options, lambda p, s: _emit({"event": "progress", "progress": round(p, 1), "stage": s}))
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_kompress_run(src_str: str, out_dir_str: str, options_json: str) -> int:
    from backend.kompress.compressor import compress_file

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"Source file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    options = json.loads(options_json) if options_json else {}
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = compress_file(src, out_dir, options, _cb, threading.Event())
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_kompress_pack(files_json: str, out_path_str: str, options_json: str) -> int:
    from backend.kompress.compressor import pack_files

    raw_paths = json.loads(files_json)
    paths = [Path(p) for p in raw_paths if Path(p).is_file()]
    if not paths:
        _emit({"event": "error", "error": "Select at least one existing file to pack."})
        return 1
    options = json.loads(options_json) if options_json else {}
    fmt = str(options.get("format") or "zip").lower()
    out_path = Path(out_path_str)
    try:
        res = pack_files(paths, out_path, fmt, lambda p, s: _emit({"event": "progress", "progress": round(p, 1), "stage": s}))
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_edid_probe(src_str: str) -> int:
    from backend.edid.editor import probe_file

    try:
        info = probe_file(src_str)
        _emit({"event": "probe", "data": info})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_edid_pdf_preview(src_str: str, out_path_str: str, options_json: str) -> int:
    from backend.edid.editor import render_pdf_page

    opts = json.loads(options_json) if options_json else {}
    page_idx = int(opts.get("page") or 1)
    dpi = int(opts.get("dpi") or 110)
    try:
        res = render_pdf_page(src_str, page_idx, out_path_str, dpi=dpi)
        _emit({"event": "preview", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_edid_run(src_str: str, out_dir_str: str, options_json: str) -> int:
    from backend.edid.editor import edid_file

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"Source file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    options = json.loads(options_json) if options_json else {}
    op = str(options.get("op") or "")
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = edid_file(src, out_dir, op, options, _cb)
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_edid_slate(out_dir_str: str, options_json: str) -> int:
    from backend.edid.editor import create_slate

    options = json.loads(options_json) if options_json else {}
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = create_slate(out_dir_str, options, _cb)
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_extrak_models() -> int:
    from backend.extrak.extractor import WHISPER_MODELS_DIR, list_whisper_models

    _emit({"event": "models", "models_dir": str(WHISPER_MODELS_DIR), "models": list_whisper_models()})
    return 0


def _cmd_extrak_run(src_str: str, out_dir_str: str, options_json: str, text_b64: str) -> int:
    from backend.extrak.extractor import run_extrak

    options = json.loads(options_json) if options_json else {}
    op = str(options.get("op") or "")
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.08:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = run_extrak(src_str or None, out_dir_str or None, op, options, _cb, text_b64=text_b64)
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_extrak_transcribe(src_str: str, out_dir_str: str, options_json: str) -> int:
    from backend.extrak.extractor import transcribe_media

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"Media file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    options = json.loads(options_json) if options_json else {}
    last_emit = 0.0

    def _cb(pct: float, stage: str) -> None:
        nonlocal last_emit
        now = time.monotonic()
        if pct < 100.0 and (now - last_emit) < 0.12:
            return
        last_emit = now
        _emit({"event": "progress", "progress": round(pct, 1), "stage": stage})

    try:
        res = transcribe_media(src, out_dir, options, _cb)
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_kyuer_render(out_path_str: str, options_json: str, is_preview: bool) -> int:
    from backend.kyuer.generator import render_qr

    options = json.loads(options_json) if options_json else {}
    if not out_path_str:
        _emit({"event": "error", "error": "Missing --out-path."})
        return 1
    try:
        res = render_qr(options, out_path_str, is_preview=is_preview)
        _emit({"event": "preview" if is_preview else "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def _cmd_kyuer_batch(src_str: str, out_dir_str: str, options_json: str) -> int:
    from backend.kyuer.generator import generate_batch_csv

    src = Path(src_str)
    if not src.is_file():
        _emit({"event": "error", "error": f"CSV file not found: {src_str}"})
        return 1
    out_dir = Path(out_dir_str) if out_dir_str else src.parent
    options = json.loads(options_json) if options_json else {}
    try:
        res = generate_batch_csv(src, out_dir, options, lambda p, s: _emit({"event": "progress", "progress": round(p, 1), "stage": s}))
        _emit({"event": "done", **res})
        return 0
    except Exception as exc:
        _emit({"event": "error", "error": str(exc) or exc.__class__.__name__})
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Utility unified Python CLI bridge.")
    parser.add_argument(
        "--cmd",
        required=True,
        choices=[
            "health",
            "konvert-targets",
            "konvert-run",
            "konvert-merge-pdf",
            "konvert-contact-sheet",
            "grappost-parse",
            "grappost-probe",
            "grappost-download",
            "bgdel-models",
            "bgdel-remove",
            "kompress-run",
            "kompress-pack",
            "edid-probe",
            "edid-pdf-preview",
            "edid-run",
            "edid-slate",
            "extrak-models",
            "extrak-run",
            "extrak-transcribe",
            "kyuer-preview",
            "kyuer-export",
            "kyuer-batch",
        ],
    )
    parser.add_argument("--ext", default="")
    parser.add_argument("--src", default="")
    parser.add_argument("--dst-ext", default="")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--out-path", default="")
    parser.add_argument("--files-json", default="[]")
    parser.add_argument("--text-b64", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--options", default="{}")
    parser.add_argument("--settings", default="{}")
    parser.add_argument("--apps", default="")
    args = parser.parse_args()

    if args.cmd == "health":
        return _cmd_health(args.apps)
    if args.cmd == "konvert-targets":
        return _cmd_konvert_targets(args.ext)
    if args.cmd == "konvert-run":
        return _cmd_konvert_run(args.src, args.dst_ext, args.out_dir, args.options)
    if args.cmd == "konvert-merge-pdf":
        return _cmd_konvert_merge_pdf(args.files_json, args.out_path, args.options)
    if args.cmd == "konvert-contact-sheet":
        return _cmd_konvert_contact_sheet(args.files_json, args.out_path, args.options)
    if args.cmd == "grappost-parse":
        return _cmd_grappost_parse(args.text_b64)
    if args.cmd == "grappost-probe":
        return _cmd_grappost_probe(args.url, args.settings)
    if args.cmd == "grappost-download":
        return _cmd_grappost_download(args.url, args.out_dir, args.options, args.settings)
    if args.cmd == "bgdel-models":
        return _cmd_bgdel_models()
    if args.cmd == "bgdel-remove":
        return _cmd_bgdel_remove(args.src, args.out_dir, args.options)
    if args.cmd == "kompress-run":
        return _cmd_kompress_run(args.src, args.out_dir, args.options)
    if args.cmd == "kompress-pack":
        return _cmd_kompress_pack(args.files_json, args.out_path, args.options)
    if args.cmd == "edid-probe":
        return _cmd_edid_probe(args.src)
    if args.cmd == "edid-pdf-preview":
        return _cmd_edid_pdf_preview(args.src, args.out_path, args.options)
    if args.cmd == "edid-run":
        return _cmd_edid_run(args.src, args.out_dir, args.options)
    if args.cmd == "edid-slate":
        return _cmd_edid_slate(args.out_dir, args.options)
    if args.cmd == "extrak-models":
        return _cmd_extrak_models()
    if args.cmd == "extrak-run":
        return _cmd_extrak_run(args.src, args.out_dir, args.options, args.text_b64)
    if args.cmd == "extrak-transcribe":
        return _cmd_extrak_transcribe(args.src, args.out_dir, args.options)
    if args.cmd == "kyuer-preview":
        return _cmd_kyuer_render(args.out_path, args.options, is_preview=True)
    if args.cmd == "kyuer-export":
        return _cmd_kyuer_render(args.out_path, args.options, is_preview=False)
    if args.cmd == "kyuer-batch":
        return _cmd_kyuer_batch(args.src, args.out_dir, args.options)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
