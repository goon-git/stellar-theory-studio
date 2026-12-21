"""Shared media probing and safe time-formatting/parsing utilities."""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from typing import Optional

from .tools import find_ffprobe, subprocess_kwargs


@dataclass(frozen=True)
class MediaInfo:
    path: str
    duration: float
    has_video: bool = False
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: Optional[str] = None
    pix_fmt: Optional[str] = None
    rotation: int = 0
    has_audio: bool = False
    audio_codec: Optional[str] = None
    sample_rate: int = 0
    channels: int = 0


def format_time(seconds: float) -> str:
    """Format seconds as HH:MM:SS.mmm using integer milliseconds (never emits :60.000)."""
    if not math.isfinite(seconds):
        raise ValueError(f"seconds must be finite (got {seconds!r})")
    ms = int(round(max(0.0, float(seconds)) * 1000.0))
    total_sec, rem_ms = divmod(ms, 1000)
    minutes, sec = divmod(total_sec, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{sec:02d}.{rem_ms:03d}"


def parse_time(text: str | int | float) -> float:
    """Parse 'SS', 'MM:SS', or 'HH:MM:SS.mmm' (or numeric seconds) into non-negative float seconds."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        val = float(text)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"time must be a non-negative finite number (got {text!r})")
        return val

    raw = str(text).strip()
    if not raw:
        raise ValueError("empty time string")

    parts = raw.split(":")
    if not 1 <= len(parts) <= 3 or any(p.strip() == "" for p in parts):
        raise ValueError(f"invalid time format: {text!r} (expected SS, MM:SS, or HH:MM:SS)")

    total = 0.0
    for part in parts:
        val = float(part)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"time components must be non-negative finite numbers: {text!r}")
        total = total * 60.0 + val
    return total


def _parse_rate(rate_str: Optional[str]) -> Optional[float]:
    if not rate_str:
        return None
    try:
        if "/" in str(rate_str):
            num_s, den_s = str(rate_str).split("/", 1)
            num, den = float(num_s), float(den_s)
            if den == 0 or num <= 0:
                return None
            val = num / den
        else:
            val = float(rate_str)
        return val if math.isfinite(val) and 0 < val <= 240 else None
    except (ValueError, TypeError):
        return None


def probe_media(path: str, ffprobe_bin: Optional[str] = None) -> MediaInfo:
    """Probe container, video (with rotation), and audio metadata via ffprobe."""
    ffprobe = ffprobe_bin or find_ffprobe()
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True, **subprocess_kwargs(text=True))
    data = json.loads(proc.stdout or "{}")

    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = 0.0
    for cand in (
        fmt.get("duration"),
        v_stream.get("duration") if v_stream else None,
        a_stream.get("duration") if a_stream else None,
    ):
        try:
            if cand is not None and float(cand) > 0:
                duration = float(cand)
                break
        except (ValueError, TypeError):
            pass

    width = height = rotation = 0
    fps = 0.0
    video_codec = pix_fmt = None
    if v_stream:
        width = int(v_stream.get("width") or 0)
        height = int(v_stream.get("height") or 0)
        video_codec = v_stream.get("codec_name")
        pix_fmt = v_stream.get("pix_fmt")
        for sd in v_stream.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rotation = int(round(float(sd["rotation"])))
                    break
                except (ValueError, TypeError):
                    pass
        if rotation == 0:
            tag_rot = (v_stream.get("tags") or {}).get("rotate")
            if tag_rot is not None:
                try:
                    rotation = int(round(float(tag_rot)))
                except (ValueError, TypeError):
                    pass
        if abs(rotation) % 180 == 90:
            width, height = height, width
        fps = (
            _parse_rate(v_stream.get("avg_frame_rate"))
            or _parse_rate(v_stream.get("r_frame_rate"))
            or 0.0
        )

    audio_codec = None
    sample_rate = channels = 0
    if a_stream:
        audio_codec = a_stream.get("codec_name")
        try:
            sample_rate = int(a_stream.get("sample_rate") or 0)
        except (ValueError, TypeError):
            sample_rate = 0
        try:
            channels = int(a_stream.get("channels") or 0)
        except (ValueError, TypeError):
            channels = 0

    return MediaInfo(
        path=str(path),
        duration=duration,
        has_video=v_stream is not None,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_codec,
        pix_fmt=pix_fmt,
        rotation=rotation,
        has_audio=a_stream is not None,
        audio_codec=audio_codec,
        sample_rate=sample_rate,
        channels=channels,
    )
