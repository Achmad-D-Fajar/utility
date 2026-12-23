"""End-to-end tests for Utility's unified Python CLI (Konvert + Grappost + BgDel)."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "backend" / "cli.py"


def _run_cli(args: list[str], timeout: int = 180) -> list[dict]:
    res = subprocess.run(
        [sys.executable, "-u", str(CLI)] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    events = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if line:
            events.append(json.loads(line))
    assert res.returncode == 0, f"CLI failed ({res.returncode}): stdout={res.stdout} stderr={res.stderr}"
    return events


def test_unified_health() -> None:
    events = _run_cli(["--cmd", "health"])
    health = events[-1]
    assert health["event"] == "health"
    assert health["konvert"]["total_formats"] >= 50
    assert health["konvert"]["total_pairs"] >= 1000
    assert health["grappost"]["active_engines"] >= 3
    assert len(health["bgdel"]["models"]) >= 5
    assert health["kompress"]["active_engines"] >= 4
    assert health["edid"]["active_engines"] >= 4
    assert health["extrak"]["active_engines"] >= 5
    assert health["kyuer"]["active_engines"] >= 3


def test_konvert_png_to_pdf(tmp_path: Path) -> None:
    src = tmp_path / "card.png"
    Image.new("RGB", (200, 120), (30, 110, 90)).save(src)
    events = _run_cli([
        "--cmd", "konvert-run",
        "--src", str(src),
        "--dst-ext", "pdf",
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"page_size": "a4"}),
    ])
    done = events[-1]
    assert done["event"] == "done"
    assert Path(done["output_path"]).is_file()
    assert done["output_size"] > 0


def test_grappost_parse_urls() -> None:
    raw = "https://www.youtube.com/watch?v=abc\nhttps://www.instagram.com/p/XYZ123/\nhttps://vxtwitter.com/u/status/99"
    b64 = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    events = _run_cli(["--cmd", "grappost-parse", "--text-b64", b64])
    items = events[-1]["items"]
    assert len(items) == 3
    assert items[0]["platform"] == "youtube"
    assert items[1]["platform"] == "instagram"
    assert items[2]["platform"] == "twitter"


def test_bgdel_models_and_remove(tmp_path: Path) -> None:
    # Create a clear synthetic subject on a contrasting background
    src = tmp_path / "subject.png"
    img = Image.new("RGB", (256, 256), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    draw.ellipse((64, 48, 192, 208), fill=(180, 40, 40))
    img.save(src)

    models_ev = _run_cli(["--cmd", "bgdel-models"])
    assert models_ev[-1]["event"] == "models"

    events = _run_cli([
        "--cmd", "bgdel-remove",
        "--src", str(src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "model": "u2netp",
            "bg_mode": "transparent",
            "out_format": "png",
            "decontaminate": True,
            "auto_crop": False,
        }),
    ], timeout=240)
    done = events[-1]
    assert done["event"] == "done"
    out_path = Path(done["output_path"])
    assert out_path.is_file() and done["output_size"] > 0

    with Image.open(out_path) as out_img:
        assert out_img.mode == "RGBA"
        alpha = np.asarray(out_img)[:, :, 3]
        assert alpha.shape == (256, 256)

    # Also test solid white ID background + auto-crop
    events2 = _run_cli([
        "--cmd", "bgdel-remove",
        "--src", str(src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "model": "u2netp",
            "bg_mode": "white",
            "out_format": "jpg",
            "decontaminate": False,
            "auto_crop": True,
        }),
    ], timeout=240)
    done2 = events2[-1]
    assert done2["event"] == "done"
    assert Path(done2["output_path"]).suffix.lower() == ".jpg"


def test_grappost_low_res_selectors() -> None:
    sys.path.insert(0, str(ROOT))
    from backend.grappost.downloader import _build_format_selector

    for q in ("144", "240", "360"):
        sel = _build_format_selector(q, "mp4")
        assert f"[height<={q}]" in sel
        assert "wv*" in sel
        assert sel.index("wv*") < sel.index("/best")

    worst_mp4 = _build_format_selector("worst", "mp4")
    assert worst_mp4.startswith("wv*")
    assert "best" not in worst_mp4

    worst_webm = _build_format_selector("worst", "webm")
    assert worst_webm.startswith("wv*")
    assert "ext=webm" in worst_webm

    best_mp4 = _build_format_selector("best", "mp4")
    assert best_mp4.startswith("bv*")


def test_kompress_image_and_target_size(tmp_path: Path) -> None:
    rng = np.random.default_rng(42)
    arr = rng.integers(0, 256, size=(600, 800, 3), dtype=np.uint8)
    src = tmp_path / "noisy.jpg"
    Image.fromarray(arr).save(src, format="JPEG", quality=95)
    orig_size = src.stat().st_size

    ev_bal = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "balanced", "strip_metadata": True}),
    ])
    done_bal = ev_bal[-1]
    assert done_bal["event"] == "done"
    assert Path(done_bal["output_path"]).is_file()
    assert done_bal["output_size"] < orig_size

    ev_tgt = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "target", "target_bytes": 25000, "strip_metadata": True}),
    ])
    done_tgt = ev_tgt[-1]
    assert done_tgt["event"] == "done"
    assert Path(done_tgt["output_path"]).is_file()
    assert done_tgt["output_size"] <= 25000


def test_kompress_pdf_office_and_text(tmp_path: Path) -> None:
    import fitz
    import zipfile

    # PDF with large noisy embedded RGB image
    rng = np.random.default_rng(7)
    big_img_path = tmp_path / "big.png"
    Image.fromarray(rng.integers(0, 256, size=(700, 900, 3), dtype=np.uint8)).save(big_img_path)

    pdf_src = tmp_path / "doc.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(fitz.Rect(20, 20, 580, 480), filename=str(big_img_path))
    doc.save(pdf_src)
    doc.close()

    ev_pdf = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(pdf_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "strong"}),
    ])
    done_pdf = ev_pdf[-1]
    assert done_pdf["event"] == "done"
    assert Path(done_pdf["output_path"]).is_file()
    assert done_pdf["output_size"] < pdf_src.stat().st_size

    # Minimal DOCX-like OOXML archive containing a large uncompressed BMP/JPEG in word/media/
    docx_src = tmp_path / "sample.docx"
    jpg_bytes_path = tmp_path / "media.jpg"
    Image.fromarray(rng.integers(0, 256, size=(700, 900, 3), dtype=np.uint8)).save(jpg_bytes_path, format="JPEG", quality=98)
    with zipfile.ZipFile(docx_src, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<document><body>hello</body></document>")
        zf.write(jpg_bytes_path, arcname="word/media/image1.jpg")

    ev_doc = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(docx_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "strong"}),
    ])
    done_doc = ev_doc[-1]
    assert done_doc["event"] == "done"
    assert done_doc["output_size"] < docx_src.stat().st_size

    # JSON minify
    json_src = tmp_path / "data.json"
    json_src.write_text(json.dumps({"items": [{"id": i, "label": f"item {i}"} for i in range(40)]}, indent=4), encoding="utf-8")
    ev_json = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(json_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "balanced"}),
    ])
    done_json = ev_json[-1]
    assert done_json["event"] == "done"
    assert done_json["output_size"] < json_src.stat().st_size

    # Multi-file pack to ZIP
    pack_out = tmp_path / "bundle.zip"
    ev_pack = _run_cli([
        "--cmd", "kompress-pack",
        "--files-json", json.dumps([str(json_src), str(pdf_src)]),
        "--out-path", str(pack_out),
        "--options", json.dumps({"format": "zip"}),
    ])
    done_pack = ev_pack[-1]
    assert done_pack["event"] == "done"
    assert pack_out.is_file() and pack_out.stat().st_size > 0


def test_kompress_video_and_audio(tmp_path: Path) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    vid_src = tmp_path / "tiny.mp4"
    aud_src = tmp_path / "tone.wav"

    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2:size=640x360:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            str(vid_src),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-ar", "44100", "-ac", "2",
            str(aud_src),
        ],
        check=True,
    )

    ev_vid = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(vid_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "strong"}),
    ], timeout=120)
    done_vid = ev_vid[-1]
    assert done_vid["event"] == "done"
    assert Path(done_vid["output_path"]).is_file()
    assert done_vid["output_size"] < vid_src.stat().st_size

    ev_aud = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(aud_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "balanced"}),
    ], timeout=120)
    done_aud = ev_aud[-1]
    assert done_aud["event"] == "done"
    assert Path(done_aud["output_path"]).is_file()
    assert done_aud["output_size"] < aud_src.stat().st_size


def test_edid_video_operations(tmp_path: Path) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    vid = tmp_path / "clip.mp4"
    aud = tmp_path / "bgm.wav"
    logo = tmp_path / "logo.png"

    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=4:size=640x360:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
            "-c:v", "libx264", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(vid),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
            str(aud),
        ],
        check=True,
    )
    Image.new("RGBA", (80, 40), (220, 40, 40, 200)).save(logo)

    # Probe
    p = _run_cli(["--cmd", "edid-probe", "--src", str(vid)])[-1]["data"]
    assert p["category"] == "video" and p["has_audio"] and abs(p["duration"] - 4.0) < 0.3

    # Trim (1s-3s -> ~2s)
    t_res = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "trim", "start": "00:01", "end": "00:03"})])[-1]
    assert t_res["event"] == "done" and Path(t_res["output_path"]).is_file()
    t_probe = _run_cli(["--cmd", "edid-probe", "--src", t_res["output_path"]])[-1]["data"]
    assert 1.7 <= t_probe["duration"] <= 2.3

    # Split (interval 2s -> 2 files)
    sp_res = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "split", "split_mode": "interval", "chunk_seconds": 2})])[-1]
    assert sp_res["event"] == "done" and len(sp_res["output_files"]) == 2

    # Chop (remove 00:01-00:02 -> ~3s)
    ch_res = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "chop", "ranges": "00:01-00:02"})])[-1]
    assert ch_res["event"] == "done"
    ch_probe = _run_cli(["--cmd", "edid-probe", "--src", ch_res["output_path"]])[-1]["data"]
    assert 2.6 <= ch_probe["duration"] <= 3.4

    # Speed 2x (~2s) and 0.5x (~8s)
    s2 = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "speed", "speed": 2.0})])[-1]
    assert s2["event"] == "done"
    s2_probe = _run_cli(["--cmd", "edid-probe", "--src", s2["output_path"]])[-1]["data"]
    assert 1.6 <= s2_probe["duration"] <= 2.4

    sh = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "speed", "speed": 0.5})])[-1]
    assert sh["event"] == "done"
    sh_probe = _run_cli(["--cmd", "edid-probe", "--src", sh["output_path"]])[-1]["data"]
    assert 7.2 <= sh_probe["duration"] <= 8.8

    # Reframe 9:16 with blur background -> portrait
    rf = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "reframe", "aspect": "9:16", "reframe_mode": "blur"})])[-1]
    assert rf["event"] == "done"
    rf_probe = _run_cli(["--cmd", "edid-probe", "--src", rf["output_path"]])[-1]["data"]
    assert rf_probe["height"] > rf_probe["width"]

    # Add media: overlay PNG logo, mix audio, join clip
    ov = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "add_media", "media_mode": "overlay", "extra_path": str(logo), "position": "top-right", "scale_pct": 20, "opacity": 80})])[-1]
    assert ov["event"] == "done" and Path(ov["output_path"]).is_file()

    mx = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "add_media", "media_mode": "audio", "extra_path": str(aud), "audio_mode": "mix", "orig_volume": 80, "add_volume": 100})])[-1]
    assert mx["event"] == "done" and Path(mx["output_path"]).is_file()

    jn = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "add_media", "media_mode": "join", "extra_paths": [str(logo)], "image_duration": 1.5})])[-1]
    assert jn["event"] == "done"
    jn_probe = _run_cli(["--cmd", "edid-probe", "--src", jn["output_path"]])[-1]["data"]
    assert jn_probe["duration"] >= 5.0

    # Volume boost + normalize
    vl = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "volume", "volume_pct": 180, "normalize": True})])[-1]
    assert vl["event"] == "done" and Path(vl["output_path"]).is_file()


def test_edid_audio_operations(tmp_path: Path) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    aud = tmp_path / "voice.wav"
    aud2 = tmp_path / "bed.wav"
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(aud)], check=True)
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=2", str(aud2)], check=True)

    tr = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "trim", "start": "1", "end": "3"})])[-1]
    assert tr["event"] == "done" and Path(tr["output_path"]).is_file()

    ch = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "chop", "ranges": "1-2"})])[-1]
    assert ch["event"] == "done"
    assert 2.6 <= _run_cli(["--cmd", "edid-probe", "--src", ch["output_path"]])[-1]["data"]["duration"] <= 3.4

    # 0.25x requires chained atempo=0.5,atempo=0.5
    sp_slow = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "speed", "speed": 0.25})])[-1]
    assert sp_slow["event"] == "done"
    assert _run_cli(["--cmd", "edid-probe", "--src", sp_slow["output_path"]])[-1]["data"]["duration"] >= 14.0

    vl = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "volume", "volume_pct": 180, "fade_in": "0.5", "fade_out": "0.5"})])[-1]
    assert vl["event"] == "done"

    sp = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "split", "split_mode": "interval", "chunk_seconds": 2})])[-1]
    assert sp["event"] == "done" and len(sp["output_files"]) == 2

    jm = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "join_mix", "audio_mode": "mix", "extra_path": str(aud2), "orig_volume": 100, "add_volume": 70})])[-1]
    assert jm["event"] == "done"


def test_edid_image_and_pdf(tmp_path: Path) -> None:
    import pymupdf

    img = tmp_path / "photo.png"
    Image.new("RGB", (400, 200), (80, 120, 160)).save(img)

    cr = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "crop", "aspect": "1:1", "anchor": "center"})])[-1]
    assert cr["event"] == "done"
    with Image.open(cr["output_path"]) as im:
        assert im.size == (200, 200)

    rs = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "resize", "width": 100, "height": 0})])[-1]
    assert rs["event"] == "done"
    with Image.open(rs["output_path"]) as im:
        assert im.size == (100, 50)

    rt = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "rotate_flip", "angle": 90, "flip_h": True})])[-1]
    assert rt["event"] == "done"
    with Image.open(rt["output_path"]) as im:
        assert im.size == (200, 400)

    ad = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "adjust", "brightness": 1.2, "contrast": 1.1, "grayscale": True})])[-1]
    assert ad["event"] == "done"

    wm = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "overlay", "text": "DRAFT", "position": "bottom-right", "opacity": 80})])[-1]
    assert wm["event"] == "done"

    # PDF with 4 pages
    pdf = tmp_path / "book.pdf"
    doc = pymupdf.open()
    for i in range(4):
        pg = doc.new_page(width=400, height=500)
        pg.insert_text((60, 80), f"Page {i + 1}")
    doc.save(pdf)
    doc.close()

    pv = _run_cli(["--cmd", "edid-pdf-preview", "--src", str(pdf), "--out-path", str(tmp_path / "prev.png"), "--options", json.dumps({"page": 2})])[-1]
    assert pv["event"] == "preview" and Path(pv["preview_path"]).is_file() and pv["page_count"] == 4

    ex = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "extract", "pages": "1, 3-4"})])[-1]
    assert ex["event"] == "done" and pymupdf.open(ex["output_path"]).page_count == 3

    dl = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "delete", "pages": "2"})])[-1]
    assert dl["event"] == "done" and pymupdf.open(dl["output_path"]).page_count == 3

    ps = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "split", "chunk_pages": 2})])[-1]
    assert ps["event"] == "done" and len(ps["output_files"]) == 2

    pr = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "rotate", "pages": "all", "angle": 90})])[-1]
    assert pr["event"] == "done"

    pw = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "watermark", "text": "CONFIDENTIAL", "add_page_numbers": True})])[-1]
    assert pw["event"] == "done"


def test_edid_silence_censor_subs_and_pdf_sign_lock(tmp_path: Path) -> None:
    import imageio_ffmpeg
    import pymupdf

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    # Audio with 1s tone -> 1.5s silence -> 1s tone (3.5s total)
    aud = tmp_path / "speech_gap.wav"
    subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100:d=1.5",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[outa]",
        "-map", "[outa]", str(aud),
    ], check=True)
    rs_aud = _run_cli(["--cmd", "edid-run", "--src", str(aud), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "remove_silence", "noise_db": -35, "min_silence": 0.4, "margin_sec": 0.1})])[-1]
    assert rs_aud["event"] == "done"
    rs_aud_dur = _run_cli(["--cmd", "edid-probe", "--src", rs_aud["output_path"]])[-1]["data"]["duration"]
    assert 1.8 <= rs_aud_dur <= 2.6

    # Video with silent gap + subtitle burn-in + censor
    vid = tmp_path / "gap.mp4"
    subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=duration=3.5:size=320x240:rate=24",
        "-i", str(aud),
        "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(vid),
    ], check=True)
    rs_vid = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "remove_silence", "noise_db": -35, "min_silence": 0.4, "margin_sec": 0.1})])[-1]
    assert rs_vid["event"] == "done"
    rs_vid_dur = _run_cli(["--cmd", "edid-probe", "--src", rs_vid["output_path"]])[-1]["data"]["duration"]
    assert 1.8 <= rs_vid_dur <= 2.7

    vc = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "censor", "censor_mode": "pixelate", "strength": 5, "x_pct": 20, "y_pct": 20, "w_pct": 40, "h_pct": 40})])[-1]
    assert vc["event"] == "done" and Path(vc["output_path"]).is_file()

    srt = tmp_path / "test.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,500\nHello Utility!\n", encoding="utf-8")
    vs = _run_cli(["--cmd", "edid-run", "--src", str(vid), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "subtitles", "extra_path": str(srt), "font_size": 20, "margin_v": 16})])[-1]
    assert vs["event"] == "done" and Path(vs["output_path"]).is_file()

    # Image censor (blur & pixelate)
    img = tmp_path / "face.png"
    im = Image.new("RGB", (200, 200), (240, 240, 240))
    ImageDraw.Draw(im).rectangle((60, 60, 140, 140), fill=(20, 80, 180))
    im.save(img)
    ic = _run_cli(["--cmd", "edid-run", "--src", str(img), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "censor", "censor_mode": "blur", "strength": 6, "x_pct": 25, "y_pct": 25, "w_pct": 50, "h_pct": 50})])[-1]
    assert ic["event"] == "done" and Path(ic["output_path"]).is_file()

    # Real Extrak signature extraction -> Edit PDF stamp_sig -> PDF protect lock & unlock
    sig_scan = tmp_path / "scan.png"
    paper = Image.new("RGB", (400, 200), (242, 240, 234))
    dr = ImageDraw.Draw(paper)
    dr.line([(60, 140), (140, 60), (210, 130), (300, 80), (340, 120)], fill=(15, 25, 95), width=6)
    paper.save(sig_scan)

    sig_ev = _run_cli(["--cmd", "extrak-run", "--src", str(sig_scan), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "signature", "ink_color": "blue", "sensitivity": 50, "auto_crop": True})])[-1]
    assert sig_ev["event"] == "done"
    sig_png = sig_ev["output_path"]
    assert Path(sig_png).is_file()

    pdf = tmp_path / "contract.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=500, height=700)
    pg.insert_text((60, 100), "Agreement")
    doc.save(pdf)
    doc.close()

    signed = _run_cli(["--cmd", "edid-run", "--src", str(pdf), "--out-dir", str(tmp_path), "--options", json.dumps({"op": "stamp_sig", "extra_path": sig_png, "pages": "last", "x_pct": 75, "y_pct": 82, "width_pct": 28})])[-1]
    assert signed["event"] == "done" and Path(signed["output_path"]).is_file()

    locked = _run_cli(["--cmd", "edid-run", "--src", signed["output_path"], "--out-dir", str(tmp_path), "--options", json.dumps({"op": "protect", "protect_mode": "lock", "password": "secret123"})])[-1]
    assert locked["event"] == "done"
    ldoc = pymupdf.open(locked["output_path"])
    assert ldoc.needs_pass
    ldoc.close()

    unlocked = _run_cli(["--cmd", "edid-run", "--src", locked["output_path"], "--out-dir", str(tmp_path), "--options", json.dumps({"op": "protect", "protect_mode": "unlock", "password": "secret123"})])[-1]
    assert unlocked["event"] == "done"
    udoc = pymupdf.open(unlocked["output_path"])
    assert not udoc.needs_pass
    udoc.close()


def test_grappost_expanded_sources_and_transcript(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from backend.grappost.downloader import _parse_clip_time, _vtt_srt_to_clean_txt
    from backend.grappost.router import choose_engine, detect_platform

    cases = [
        ("https://www.tiktok.com/@u/video/123", "tiktok", "video", "yt-dlp"),
        ("https://www.reddit.com/r/pics/gallery/abc", "reddit", "video", "gallery-dl"),
        ("https://www.reddit.com/r/videos/comments/xyz", "reddit", "video", "yt-dlp"),
        ("https://fb.watch/abcd/", "facebook", "video", "yt-dlp"),
        ("https://www.threads.net/@u/post/123", "threads", "post", "gallery-dl"),
        ("https://pin.it/abc123", "pinterest", "video", "gallery-dl"),
        ("https://www.twitch.tv/videos/123", "twitch", "video", "yt-dlp"),
        ("https://soundcloud.com/a/b", "soundcloud", "audio", "yt-dlp"),
        ("https://www.bilibili.com/video/BV1xx", "bilibili", "video", "yt-dlp"),
        ("https://bsky.app/profile/u/post/1", "bluesky", "post", "gallery-dl"),
        ("https://www.youtube.com/watch?v=abc", "youtube", "transcript", "yt-dlp"),
    ]
    for url, plat, mode, eng in cases:
        assert detect_platform(url)["platform"] == plat
        assert choose_engine(url, mode) == eng

    assert _parse_clip_time("02:15") == 135.0
    assert _parse_clip_time("1:02:15") == 3735.0
    assert _parse_clip_time("") is None

    vtt = tmp_path / "cap.vtt"
    vtt.write_text(
        "WEBVTT\nKind: captions\nLanguage: en\n\n"
        "00:00:00.000 --> 00:00:02.000\n<c>Hello</c> world\n\n"
        "00:00:02.000 --> 00:00:04.000\nHello world\n\n"
        "00:00:04.000 --> 00:00:06.000\nSecond line &amp; more\n",
        encoding="utf-8",
    )
    txt = _vtt_srt_to_clean_txt(vtt)
    assert txt.read_text(encoding="utf-8").splitlines() == ["Hello world", "Second line & more"]


def test_kompress_keep_smaller_guard(tmp_path: Path) -> None:
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (16, 16), (120, 120, 120)).save(tiny, format="PNG", optimize=True, compress_level=9)
    orig_sz = tiny.stat().st_size
    res = _run_cli([
        "--cmd", "kompress-run",
        "--src", str(tiny),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"preset": "light", "output_mode": "original", "keep_smaller_only": True}),
    ])[-1]
    assert res["event"] == "done"
    assert res["output_size"] <= orig_sz


def test_bgdel_sticker_outline_and_shadow(tmp_path: Path) -> None:
    src = tmp_path / "obj.png"
    im = Image.new("RGB", (200, 200), (245, 245, 245))
    ImageDraw.Draw(im).ellipse((50, 40, 150, 160), fill=(190, 40, 40))
    im.save(src)

    res = _run_cli([
        "--cmd", "bgdel-remove",
        "--src", str(src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "model": "u2netp",
            "bg_mode": "transparent",
            "out_format": "png",
            "decontaminate": False,
            "sticker_outline": 8,
            "outline_color": "#FFFFFF",
            "drop_shadow": True,
        }),
    ], timeout=180)[-1]
    assert res["event"] == "done"
    with Image.open(res["output_path"]) as out_im:
        assert out_im.mode == "RGBA"
        # Padded for outline + drop shadow so dimensions exceed source 200x200
        assert out_im.width > 200 and out_im.height > 200
        arr = np.asarray(out_im)
        # Verify opaque white sticker outline pixels exist
        white_opaque = (arr[:, :, 0] > 240) & (arr[:, :, 1] > 240) & (arr[:, :, 2] > 240) & (arr[:, :, 3] > 200)
        assert int(white_opaque.sum()) > 50


def test_edid_slate_image_video_and_audio(tmp_path: Path) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    # 1. Image cutout -> Pas Foto 3x4 (354x472) red JPG @ 300 DPI
    portrait = tmp_path / "cutout.png"
    p_im = Image.new("RGBA", (300, 400), (0, 0, 0, 0))
    ImageDraw.Draw(p_im).ellipse((60, 40, 240, 320), fill=(210, 170, 140, 255))
    p_im.save(portrait)

    r_img = _run_cli([
        "--cmd", "edid-slate",
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "width": 354,
            "height": 472,
            "bg_color": "#DB1514",
            "dpi": 300,
            "media_path": str(portrait),
            "fit_mode": "cover",
            "output_type": "jpg",
        }),
    ])[-1]
    assert r_img["event"] == "done"
    with Image.open(r_img["output_path"]) as o_im:
        assert o_im.size == (354, 472)
        assert round(o_im.info.get("dpi", (0, 0))[0]) == 300

    # 2. Video -> placed onto 720x1280 blue vertical slate MP4
    vid = tmp_path / "land.mp4"
    subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=duration=2:size=640x360:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(vid),
    ], check=True)

    r_vid = _run_cli([
        "--cmd", "edid-slate",
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "width": 720,
            "height": 1280,
            "bg_color": "#0B4FA8",
            "media_path": str(vid),
            "fit_mode": "fit",
            "output_type": "auto",
        }),
    ], timeout=120)[-1]
    assert r_vid["event"] == "done"
    v_probe = _run_cli(["--cmd", "edid-probe", "--src", r_vid["output_path"]])[-1]["data"]
    assert v_probe["width"] == 720 and v_probe["height"] == 1280 and v_probe["has_audio"]

    # 3. Audio + cover image + title -> 640x640 slate MP4
    aud = tmp_path / "track.wav"
    subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "sine=frequency=330:duration=2",
        str(aud),
    ], check=True)

    r_aud = _run_cli([
        "--cmd", "edid-slate",
        "--out-dir", str(tmp_path),
        "--options", json.dumps({
            "width": 640,
            "height": 640,
            "bg_color": "#1A1A2E",
            "media_path": str(portrait),
            "audio_path": str(aud),
            "fit_mode": "fit",
            "title_text": "Audio Slate",
            "output_type": "auto",
        }),
    ], timeout=120)[-1]
    assert r_aud["event"] == "done"
    a_probe = _run_cli(["--cmd", "edid-probe", "--src", r_aud["output_path"]])[-1]["data"]
    assert a_probe["width"] == 640 and a_probe["height"] == 640 and a_probe["has_video"] and a_probe["has_audio"]


def test_extrak_palette_signature_and_metadata(tmp_path: Path) -> None:
    # 3-color striped PNG
    pal_src = tmp_path / "stripes.png"
    arr = np.zeros((180, 180, 3), dtype=np.uint8)
    arr[:, :60] = (220, 40, 40)
    arr[:, 60:120] = (40, 180, 90)
    arr[:, 120:] = (30, 80, 210)
    Image.fromarray(arr).save(pal_src)

    pal_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(pal_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "palette", "count": 3, "save_swatch": True}),
    ])[-1]
    assert pal_res["event"] == "done"
    assert pal_res["count"] == 3
    assert Path(pal_res["output_path"]).is_file()
    assert "--color-1:" in pal_res["css_vars"]

    # Signature scan with shaded paper gradient + dark ink stroke
    sig_src = tmp_path / "sig_paper.png"
    h, w = 220, 420
    grad = np.linspace(195, 245, w, dtype=np.uint8)[None, :, None]
    paper = np.broadcast_to(grad, (h, w, 3)).copy()
    sig_img = Image.fromarray(paper)
    draw = ImageDraw.Draw(sig_img)
    draw.line([(40, 140), (110, 70), (180, 160), (260, 80), (360, 130)], fill=(20, 25, 35), width=6)
    sig_img.save(sig_src)

    sig_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(sig_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "signature", "ink_color": "blue", "sensitivity": 55, "auto_crop": False}),
    ])[-1]
    assert sig_res["event"] == "done"
    out_sig = Path(sig_res["output_path"])
    assert out_sig.is_file()
    with Image.open(out_sig) as im:
        assert im.mode == "RGBA"
        a = np.asarray(im)[:, :, 3]
        assert int(a[5, 5]) == 0
        assert int(a.max()) > 200

    # Metadata & Hashes
    meta_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(pal_src),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "metadata"}),
    ])[-1]
    assert meta_res["event"] == "done"
    assert len(meta_res["sha256"]) == 64
    assert len(meta_res["md5"]) == 32
    assert "180 × 180" in meta_res["report_text"]


def test_extrak_qr_doc_assets_smart_data_and_video(tmp_path: Path) -> None:
    import imageio_ffmpeg
    import pymupdf

    # QR code smoke test (zxing-cpp path executes cleanly even if synthetic image has no code)
    blank = tmp_path / "blank.png"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(blank)
    qr_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(blank),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "qr"}),
    ])[-1]
    assert qr_res["event"] == "done"
    assert isinstance(qr_res["codes"], list)

    # PDF with embedded image + contact info + URL
    emb = tmp_path / "embed.png"
    Image.new("RGB", (100, 100), (15, 140, 180)).save(emb)
    pdf = tmp_path / "info.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=500, height=500)
    pg.insert_image(pymupdf.Rect(20, 20, 120, 120), filename=str(emb))
    pg.insert_text((20, 180), "Contact: hello@example.com  https://example.org/docs  +62 812-3456-7890")
    doc.save(pdf)
    doc.close()

    ast_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(pdf),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "doc_assets", "extract_images": True, "extract_tables": True, "extract_text": True, "extract_links": True}),
    ])[-1]
    assert ast_res["event"] == "done"
    assert ast_res["image_count"] >= 1
    assert "hello@example.com" in ast_res["smart_data"]["emails"]
    assert "https://example.org/docs" in ast_res["smart_data"]["urls"]

    # Smart data directly from base64 text (OCR path)
    b64 = base64.b64encode("Email bob@test.id or call 0812-9876-5432 on 2026-12-23 for Rp 50.000".encode("utf-8")).decode("ascii")
    sd_res = _run_cli([
        "--cmd", "extrak-run",
        "--text-b64", b64,
        "--options", json.dumps({"op": "smart_data"}),
    ])[-1]
    assert sd_res["event"] == "done"
    assert "bob@test.id" in sd_res["emails"]
    assert len(sd_res["dates"]) >= 1
    assert len(sd_res["amounts"]) >= 1

    # Synthetic MP4 frame_at and keyframes contact sheet
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    vid = tmp_path / "sample.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=12",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(vid),
        ],
        check=True,
    )
    fr_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(vid),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "video_extract", "mode": "frame_at", "timestamp": "00:00:01"}),
    ])[-1]
    assert fr_res["event"] == "done" and Path(fr_res["output_path"]).is_file()

    kf_res = _run_cli([
        "--cmd", "extrak-run",
        "--src", str(vid),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"op": "video_extract", "mode": "keyframes", "interval_sec": 0.6, "max_frames": 4}),
    ])[-1]
    assert kf_res["event"] == "done" and kf_res["count"] >= 2 and Path(kf_res["output_path"]).name == "contact_sheet.png"


def test_extrak_whisper_models_listing() -> None:
    res = _run_cli(["--cmd", "extrak-models"])[-1]
    assert res["event"] == "models"
    ids = {m["id"] for m in res["models"]}
    assert {"tiny", "base", "small", "medium"}.issubset(ids)


def test_konvert_contact_sheet(tmp_path: Path) -> None:
    import pymupdf

    files = []
    colors = [(220, 60, 60), (60, 180, 90), (50, 100, 220), (220, 180, 40), (160, 60, 200)]
    for i, col in enumerate(colors, start=1):
        p = tmp_path / f"img_{i}.png"
        Image.new("RGB", (320, 200), col).save(p)
        files.append(str(p))

    out_pdf = tmp_path / "sheet.pdf"
    ev_pdf = _run_cli([
        "--cmd", "konvert-contact-sheet",
        "--files-json", json.dumps(files),
        "--out-path", str(out_pdf),
        "--options", json.dumps({"cols": 2, "rows": 2, "show_captions": True, "out_format": "pdf"}),
    ])[-1]
    assert ev_pdf["event"] == "done"
    assert out_pdf.is_file()
    doc = pymupdf.open(out_pdf)
    assert doc.page_count == 2
    doc.close()

    out_png = tmp_path / "sheet.png"
    ev_png = _run_cli([
        "--cmd", "konvert-contact-sheet",
        "--files-json", json.dumps(files),
        "--out-path", str(out_png),
        "--options", json.dumps({"cols": 2, "rows": 2, "show_captions": True, "out_format": "png"}),
    ])[-1]
    assert ev_png["event"] == "done"
    assert out_png.is_file()
    assert (tmp_path / "sheet_p2.png").is_file()


def test_health_filtered_apps() -> None:
    events = _run_cli(["--cmd", "health", "--apps", "grappost,edid"])
    health = events[-1]
    assert health["event"] == "health"
    assert "grappost" in health
    assert "edid" in health
    for omitted in ("konvert", "bgdel", "kompress", "extrak", "kyuer"):
        assert omitted not in health


def test_kyuer_custom_qr_svg_pdf_and_batch(tmp_path: Path) -> None:
    import pymupdf

    logo = tmp_path / "logo.png"
    lg = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ImageDraw.Draw(lg).ellipse((8, 8, 120, 120), fill=(11, 79, 168, 255))
    lg.save(logo)

    out_png = tmp_path / "styled.png"
    ev_png = _run_cli([
        "--cmd", "kyuer-export",
        "--out-path", str(out_png),
        "--options", json.dumps({
            "payload_type": "url",
            "fields": {"text": "https://github.com/Achmad-D-Fajar/utility"},
            "module_style": "dots",
            "eye_frame_style": "leaf",
            "eye_pupil_style": "diamond",
            "gradient_mode": "linear_diag",
            "fg_color": "#0B4FA8",
            "fg_color2": "#6D28D9",
            "bg_color": "#FFFFFF",
            "logo_path": str(logo),
            "logo_scale_pct": 20,
            "logo_shape": "circle",
            "logo_bg": "white",
            "frame_style": "card",
            "frame_text": "SCAN ME",
            "frame_color": "#0B4FA8",
            "frame_text_color": "#FFFFFF",
            "size": 600,
            "out_format": "png",
        }),
    ])[-1]
    assert ev_png["event"] == "done"
    assert out_png.is_file()
    assert ev_png["scan_status"] == "verified"
    assert ev_png["width"] >= 600

    out_svg = tmp_path / "wifi.svg"
    ev_svg = _run_cli([
        "--cmd", "kyuer-export",
        "--out-path", str(out_svg),
        "--options", json.dumps({
            "payload_type": "wifi",
            "fields": {"ssid": "CampusNet", "password": "secret;pw", "encryption": "WPA"},
            "module_style": "rounded",
            "gradient_mode": "linear_h",
            "fg_color": "#111111",
            "fg_color2": "#0E7C5B",
            "out_format": "svg",
        }),
    ])[-1]
    assert ev_svg["event"] == "done"
    svg_text = out_svg.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "linearGradient" in svg_text
    assert ev_svg["scan_status"] == "verified"

    out_pdf = tmp_path / "sheet.pdf"
    ev_pdf = _run_cli([
        "--cmd", "kyuer-export",
        "--out-path", str(out_pdf),
        "--options", json.dumps({
            "payload_type": "vcard",
            "fields": {"full_name": "Achmad Fajar", "email": "hello@example.com"},
            "out_format": "pdf",
            "size": 512,
        }),
    ])[-1]
    assert ev_pdf["event"] == "done"
    assert out_pdf.is_file()
    doc = pymupdf.open(out_pdf)
    assert doc.page_count == 1
    doc.close()

    csv_file = tmp_path / "links.csv"
    csv_file.write_text(
        "url,label,frame_text\n"
        "https://example.com/1,table_one,TABLE 1\n"
        "https://example.com/2,table_two,TABLE 2\n"
        "https://example.com/3,table_three,TABLE 3\n",
        encoding="utf-8",
    )
    ev_batch = _run_cli([
        "--cmd", "kyuer-batch",
        "--src", str(csv_file),
        "--out-dir", str(tmp_path),
        "--options", json.dumps({"module_style": "rounded", "size": 512, "out_format": "png"}),
    ])[-1]
    assert ev_batch["event"] == "done"
    assert ev_batch["count"] == 3
    assert ev_batch["verified_count"] == 3
    assert len(ev_batch["output_files"]) == 3
