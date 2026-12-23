"""Video and audio converters via local FFmpeg (Priorities 4, 5 & 6)."""

from __future__ import annotations

import re
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Any

from ..engines import detect_engines, subprocess_kwargs
from .graph import ConversionCancelled, ConversionGraph, ProgressCallback

VIDEO_FORMATS = ["mp4", "mkv", "webm", "mov", "avi", "flv", "wmv", "mpeg", "3gp", "ts", "ogv", "gif"]
AUDIO_FORMATS = ["mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma", "aiff", "ac3", "amr", "mka"]
IMAGE_FRAME_TARGETS = ["png", "jpg", "webp"]
IMAGE_TO_VIDEO_SOURCES = ["png", "jpg", "webp", "bmp", "tiff"]
IMAGE_TO_VIDEO_TARGETS = ["mp4", "mkv", "webm", "mov"]
AUDIO_TO_VIDEO_TARGETS = ["mp4", "mkv", "webm", "mov"]

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def _probe_duration(ffmpeg: str, src: Path) -> float:
    """Parse total media duration in seconds using ffmpeg stderr (no ffprobe needed)."""
    try:
        res = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True,
            text=True,
            timeout=20,
            **subprocess_kwargs(),
        )
        m = _DURATION_RE.search(res.stderr or "")
        if m:
            hours, minutes, seconds = float(m.group(1)), float(m.group(2)), float(m.group(3))
            return hours * 3600.0 + minutes * 60.0 + seconds
    except Exception:
        pass
    return 0.0


def _pick_encoder(available: set[str], candidates: list[str], fallback: str | None = None) -> str:
    for c in candidates:
        if c in available:
            return c
    if fallback:
        return fallback
    return candidates[0]


def _audio_codec_args(dst_ext: str, enc: set[str], options: dict[str, Any]) -> list[str]:
    bitrate = str(options.get("audio_bitrate") or "192k")
    if bitrate not in ("320k", "256k", "192k", "128k", "96k", "64k"):
        bitrate = "192k"

    sample_rate = str(options.get("sample_rate") or "original")
    channels = str(options.get("channels") or "original")

    args: list[str] = []
    if dst_ext == "mp3":
        args += ["-c:a", _pick_encoder(enc, ["libmp3lame", "mp3"]), "-b:a", bitrate]
    elif dst_ext == "wav":
        args += ["-c:a", "pcm_s16le"]
    elif dst_ext == "aiff":
        args += ["-c:a", "pcm_s16be"]
    elif dst_ext == "flac":
        args += ["-c:a", "flac"]
    elif dst_ext in ("m4a", "aac"):
        args += ["-c:a", _pick_encoder(enc, ["aac"]), "-b:a", bitrate]
    elif dst_ext == "ogg":
        args += ["-c:a", _pick_encoder(enc, ["libvorbis", "vorbis"]), "-b:a", bitrate]
    elif dst_ext == "opus":
        args += ["-c:a", _pick_encoder(enc, ["libopus", "opus"]), "-b:a", bitrate]
    elif dst_ext == "wma":
        args += ["-c:a", _pick_encoder(enc, ["wmav2", "wmav1"]), "-b:a", bitrate]
    elif dst_ext == "ac3":
        args += ["-c:a", _pick_encoder(enc, ["ac3"]), "-b:a", bitrate]
    elif dst_ext == "amr":
        args += ["-c:a", _pick_encoder(enc, ["libopencore_amrnb", "amr_nb"]), "-ar", "8000", "-ac", "1", "-b:a", "12.2k"]
        return args
    elif dst_ext == "mka":
        args += ["-c:a", _pick_encoder(enc, ["libmp3lame", "aac", "flac"]), "-b:a", bitrate]
    else:
        args += ["-c:a", _pick_encoder(enc, ["aac"]), "-b:a", bitrate]

    if sample_rate in ("48000", "44100", "22050", "16000"):
        args += ["-ar", sample_rate]
    if channels in ("1", "2"):
        args += ["-ac", channels]
    return args


def _video_codec_args(dst_ext: str, enc: set[str], options: dict[str, Any]) -> list[str]:
    quality = str(options.get("quality") or "balanced").lower()
    crf_h264 = {"lossless": "0", "high": "18", "balanced": "23", "compact": "28"}.get(quality, "23")
    crf_vp = {"lossless": "10", "high": "18", "balanced": "28", "compact": "36"}.get(quality, "28")

    # Fast stream-copy option when user explicitly selects it
    if quality == "copy" and dst_ext in ("mp4", "mkv", "mov", "ts", "m4v"):
        return ["-c", "copy"]

    args: list[str] = []
    if dst_ext in ("mp4", "mov", "mkv", "ts"):
        vcodec = _pick_encoder(enc, ["libx264", "mpeg4"])
        args += ["-c:v", vcodec]
        if vcodec == "libx264":
            args += ["-crf", crf_h264, "-preset", "fast" if quality != "high" else "medium", "-pix_fmt", "yuv420p"]
        else:
            args += ["-q:v", "4"]
        if dst_ext == "mkv":
            args += ["-c:a", _pick_encoder(enc, ["aac", "libmp3lame"]), "-b:a", "192k"]
        elif dst_ext == "ts":
            args += ["-c:a", _pick_encoder(enc, ["aac", "mp2", "ac3"]), "-b:a", "192k"]
        else:
            args += ["-c:a", _pick_encoder(enc, ["aac"]), "-b:a", "192k", "-movflags", "+faststart"]
    elif dst_ext == "webm":
        vcodec = _pick_encoder(enc, ["libvpx-vp9", "libvpx"])
        args += ["-c:v", vcodec]
        if vcodec == "libvpx-vp9":
            args += ["-crf", crf_vp, "-b:v", "0", "-row-mt", "1"]
        else:
            v_bitrate = {"lossless": "4M", "high": "2500k", "balanced": "1200k", "compact": "650k"}.get(quality, "1200k")
            args += ["-b:v", v_bitrate, "-crf", crf_vp]
        acodec = _pick_encoder(enc, ["libopus", "libvorbis"])
        args += ["-c:a", acodec, "-b:a", "128k"]
    elif dst_ext == "avi":
        args += ["-c:v", _pick_encoder(enc, ["mpeg4", "libx264"]), "-q:v", "4", "-c:a", _pick_encoder(enc, ["libmp3lame", "mp3"]), "-b:a", "192k"]
    elif dst_ext == "flv":
        args += ["-c:v", _pick_encoder(enc, ["flv", "libx264"]), "-q:v", "5", "-c:a", _pick_encoder(enc, ["libmp3lame", "aac"]), "-ar", "44100", "-b:a", "128k"]
    elif dst_ext == "wmv":
        args += ["-c:v", _pick_encoder(enc, ["wmv2", "wmv1"]), "-q:v", "4", "-c:a", _pick_encoder(enc, ["wmav2", "wmav1"]), "-b:a", "192k"]
    elif dst_ext == "mpeg":
        args += ["-c:v", _pick_encoder(enc, ["mpeg2video", "mpeg1video"]), "-q:v", "4", "-c:a", _pick_encoder(enc, ["mp2", "ac3"]), "-b:a", "192k"]
    elif dst_ext == "3gp":
        args += ["-c:v", _pick_encoder(enc, ["mpeg4", "libx264"]), "-q:v", "6", "-c:a", _pick_encoder(enc, ["aac", "libopencore_amrnb"]), "-ar", "16000", "-ac", "1", "-b:a", "64k"]
    elif dst_ext == "ogv":
        args += ["-c:v", _pick_encoder(enc, ["libtheora"]), "-q:v", "6", "-c:a", _pick_encoder(enc, ["libvorbis"]), "-b:a", "128k"]
    else:
        args += ["-c:v", _pick_encoder(enc, ["libx264", "mpeg4"]), "-pix_fmt", "yuv420p", "-c:a", _pick_encoder(enc, ["aac"])]

    # Optional resolution & fps (always keep even dimensions)
    vf_parts: list[str] = []
    res = str(options.get("resolution") or "original").lower()
    if res in ("2160", "1080", "720", "480", "360"):
        vf_parts.append(f"scale=-2:min({res}\\,ih)")
    elif dst_ext == "3gp":
        vf_parts.append("scale=352:288")
    else:
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")

    fps = str(options.get("fps") or "original").lower()
    if fps in ("60", "30", "24", "15"):
        args += ["-r", fps]

    if vf_parts and "-c" not in args:
        args += ["-vf", ",".join(vf_parts)]
    return args


def _run_ffmpeg_streaming(
    cmd: list[str],
    duration: float,
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
    label: str = "FFmpeg",
) -> None:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **subprocess_kwargs(),
    )

    stderr_tail: deque[str] = deque(maxlen=40)

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            stripped = line.strip()
            if stripped:
                stderr_tail.append(stripped)

    t = threading.Thread(target=_drain_stderr, daemon=True)
    t.start()

    speed_str = ""
    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise ConversionCancelled("FFmpeg conversion cancelled.")

                line = raw_line.strip()
                if line.startswith("speed="):
                    val = line.split("=", 1)[1].strip()
                    if val and val != "N/A":
                        speed_str = val
                elif line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    raw_val = line.split("=", 1)[1].strip()
                    try:
                        us = int(raw_val)
                    except ValueError:
                        continue
                    if duration > 0:
                        pct = max(2.0, min(99.0, (us / 1_000_000.0 / duration) * 100.0))
                        stage = f"{label} ({speed_str})" if speed_str else label
                        progress_cb(pct, stage)
                    else:
                        progress_cb(50.0, f"{label} ({speed_str})" if speed_str else label)
                elif line == "progress=end":
                    progress_cb(99.0, "Finalizing")

        ret = proc.wait()
        t.join(timeout=3)
        if cancel_event.is_set():
            raise ConversionCancelled("FFmpeg conversion cancelled.")
        if ret != 0:
            err_msg = "\n".join(list(stderr_tail)[-10:]) or f"FFmpeg exited with code {ret}."
            raise RuntimeError(err_msg)
    finally:
        if proc.poll() is None:
            proc.terminate()


def _media_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    eng = detect_engines()
    ffmpeg = eng["ffmpeg_path"]
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available offline.")
    enc: set[str] = eng["ffmpeg_encoders"]

    dst.parent.mkdir(parents=True, exist_ok=True)
    duration = _probe_duration(ffmpeg, src)
    base_cmd = [ffmpeg, "-y", "-hide_banner", "-nostats", "-progress", "pipe:1"]

    # Case 1: Video -> GIF (palettegen + paletteuse for crisp colors)
    if src_ext in VIDEO_FORMATS and dst_ext == "gif":
        fps = str(options.get("fps") or "12")
        if fps not in ("60", "30", "24", "15", "12", "10"):
            fps = "12"
        width = {"2160": "1280", "1080": "960", "720": "720", "480": "480", "360": "360"}.get(
            str(options.get("resolution") or "original"), "720"
        )
        vf = f"fps={fps},scale=min({width}\\,iw):-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
        cmd = base_cmd + ["-i", str(src), "-vf", vf, "-loop", "0", str(dst)]
        _run_ffmpeg_streaming(cmd, duration, progress_cb, cancel_event, "Creating GIF")
        return dst

    # Case 2: Video -> Still image frame
    if src_ext in VIDEO_FORMATS and dst_ext in IMAGE_FRAME_TARGETS:
        seek = max(0.0, duration * 0.1) if duration > 1.0 else 0.0
        cmd = base_cmd + ["-ss", f"{seek:.2f}", "-i", str(src), "-vframes", "1", "-q:v", "2", str(dst)]
        _run_ffmpeg_streaming(cmd, 0.0, progress_cb, cancel_event, "Extracting frame")
        return dst

    # Case 3: Image -> Video clip (5s default)
    if src_ext in IMAGE_TO_VIDEO_SOURCES and dst_ext in IMAGE_TO_VIDEO_TARGETS:
        clip_secs = 5.0
        v_args = _video_codec_args(dst_ext, enc, {**options, "quality": options.get("quality") or "balanced"})
        # Remove audio args since input is a still image
        cleaned: list[str] = []
        skip_next = False
        for tok in v_args:
            if skip_next:
                skip_next = False
                continue
            if tok in ("-c:a", "-b:a", "-ar", "-ac"):
                skip_next = True
                continue
            cleaned.append(tok)
        cmd = base_cmd + ["-loop", "1", "-i", str(src), "-t", str(clip_secs)] + cleaned + ["-an", str(dst)]
        _run_ffmpeg_streaming(cmd, clip_secs, progress_cb, cancel_event, "Rendering clip")
        return dst

    # Case 4: Audio -> Video (waveform visualization)
    if src_ext in AUDIO_FORMATS and dst_ext in AUDIO_TO_VIDEO_TARGETS:
        v_args = _video_codec_args(dst_ext, enc, {**options, "quality": "balanced"})
        # Remove -vf from v_args because filter_complex drives video output
        filtered_v: list[str] = []
        skip_next = False
        for tok in v_args:
            if skip_next:
                skip_next = False
                continue
            if tok in ("-vf",):
                skip_next = True
                continue
            filtered_v.append(tok)
        fc = (
            "[0:a]showwaves=s=1280x720:mode=cline:colors=0x2e9c6f:rate=30[wave];"
            "color=c=0x16201c:s=1280x720:r=30[bg];"
            "[bg][wave]overlay=format=auto[v]"
        )
        cmd = (
            base_cmd
            + ["-i", str(src), "-filter_complex", fc, "-map", "[v]", "-map", "0:a", "-shortest"]
            + filtered_v
            + [str(dst)]
        )
        _run_ffmpeg_streaming(cmd, duration, progress_cb, cancel_event, "Rendering waveform")
        return dst

    # Case 5: Audio -> Audio OR Video -> Audio extraction
    if dst_ext in AUDIO_FORMATS:
        a_args = _audio_codec_args(dst_ext, enc, options)
        cmd = base_cmd + ["-i", str(src), "-vn"] + a_args + [str(dst)]
        label = "Extracting audio" if src_ext in VIDEO_FORMATS else "Converting audio"
        _run_ffmpeg_streaming(cmd, duration, progress_cb, cancel_event, label)
        return dst

    # Case 6: Video -> Video
    v_args = _video_codec_args(dst_ext, enc, options)
    cmd = base_cmd + ["-i", str(src)] + v_args + [str(dst)]
    _run_ffmpeg_streaming(cmd, duration, progress_cb, cancel_event, f"Encoding {dst_ext.upper()}")
    return dst


def register_media_converters(graph: ConversionGraph) -> None:
    eng = detect_engines()
    if not eng["ffmpeg_path"]:
        return

    # Priority 4: Video <-> Video (also allows re-encode / compression / resize)
    graph.register(
        VIDEO_FORMATS,
        VIDEO_FORMATS,
        _media_convert,
        engine="FFmpeg",
        weight=1,
        category="video",
        allow_same=True,
    )

    # Priority 5: Audio <-> Audio (also allows re-encode / bitrate change)
    graph.register(
        AUDIO_FORMATS,
        AUDIO_FORMATS,
        _media_convert,
        engine="FFmpeg",
        weight=1,
        category="audio",
        allow_same=True,
    )

    # Priority 6: Video -> Audio extraction
    graph.register(
        VIDEO_FORMATS,
        AUDIO_FORMATS,
        _media_convert,
        engine="FFmpeg (extract audio)",
        weight=1,
        category="audio",
    )

    # Extended: Audio -> Video (waveform)
    graph.register(
        AUDIO_FORMATS,
        AUDIO_TO_VIDEO_TARGETS,
        _media_convert,
        engine="FFmpeg (waveform)",
        weight=3,
        category="video",
    )

    # Extended: Video -> Image frame
    graph.register(
        VIDEO_FORMATS,
        IMAGE_FRAME_TARGETS,
        _media_convert,
        engine="FFmpeg (frame)",
        weight=2,
        category="images",
    )

    # Extended: Image -> Video clip
    graph.register(
        IMAGE_TO_VIDEO_SOURCES,
        IMAGE_TO_VIDEO_TARGETS,
        _media_convert,
        engine="FFmpeg (image clip)",
        weight=3,
        category="video",
    )
