"""Thin lazy-loaded adapter wrapping sync_audio_video/syncer.py."""

from __future__ import annotations

import logging
import math
import os
import sys
from typing import Any

from stellar_common import JobContext, JobLogHandler, JobRunner, detect_exact_bpm, parse_time, repo_root


def _load_syncer_module():
    tool_dir = str(repo_root() / "sync_audio_video")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import syncer as sync_mod  # type: ignore

    return sync_mod


def suggest_output_path(video_path: str) -> str:
    """Suggest <stem>_synced.mp4 next to the selected video file."""
    if not video_path:
        return ""
    directory = os.path.dirname(os.path.abspath(video_path))
    stem, _ = os.path.splitext(os.path.basename(video_path))
    return os.path.join(directory, f"{stem}_synced.mp4")


def detect_audio_bpm(audio_path: str) -> dict[str, Any]:
    """Detect exact BPM using stellar_common's high-resolution harmonic ACF estimator."""
    if not audio_path or not os.path.isfile(audio_path):
        return {"ok": False, "bpm": None, "error": "Audio file not found."}
    try:
        info = detect_exact_bpm(audio_path)
        bpm = float(info["bpm"])
        if not math.isfinite(bpm) or bpm <= 0:
            return {"ok": False, "bpm": None, "error": "Could not detect steady tempo."}
        return {
            "ok": True,
            "bpm": bpm,
            "confidence": info.get("confidence", 0.0),
            "tempo_change_detected": info.get("tempo_change_detected", False),
            "error": None,
        }
    except Exception as exc:
        return {"ok": False, "bpm": None, "error": str(exc)}


def start_sync_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and launch AudioVideoSyncer in the shared JobRunner."""
    video_path = str(params.get("video_path") or "").strip()
    audio_path = str(params.get("audio_path") or "").strip()
    output_path = str(params.get("output_path") or "").strip()

    if not video_path:
        raise ValueError("Select a recorded video file.")
    if not os.path.isfile(video_path):
        raise ValueError(f"Video file not found: {video_path}")
    if not audio_path:
        raise ValueError("Select a mastered audio file.")
    if not os.path.isfile(audio_path):
        raise ValueError(f"Audio file not found: {audio_path}")
    if not output_path:
        output_path = suggest_output_path(video_path)

    if os.path.abspath(output_path) in (
        os.path.abspath(video_path),
        os.path.abspath(audio_path),
    ):
        raise ValueError("Output path cannot overwrite an input file.")

    try:
        pre_roll_bars = float(params.get("pre_roll_bars", 0.0) or 0.0)
        beats_per_bar = int(params.get("beats_per_bar", 4) or 4)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid pre-roll or time signature: {exc}") from exc

    if not math.isfinite(pre_roll_bars) or pre_roll_bars < 0:
        raise ValueError("Pre-roll bars must be 0 or greater.")
    if beats_per_bar <= 0:
        raise ValueError("Beats per bar must be a positive integer.")

    raw_bpm = params.get("bpm")
    bpm: float | None = None
    if raw_bpm not in (None, ""):
        try:
            bpm = float(raw_bpm)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid BPM value: {raw_bpm!r}") from exc
        if not math.isfinite(bpm) or bpm <= 0:
            raise ValueError("BPM must be a positive number.")

    if pre_roll_bars > 0 and bpm is None:
        raise ValueError("BPM is required when pre-roll bars > 0.")

    frame_accurate = bool(params.get("frame_accurate", True))

    raw_takes = str(params.get("take_starts") or "").strip()
    take_starts: list[float] = []
    if raw_takes:
        for chunk in raw_takes.split(","):
            chunk = chunk.strip()
            if chunk:
                take_starts.append(parse_time(chunk))

    def _run(ctx: JobContext) -> dict[str, Any]:
        sync_mod = _load_syncer_module()
        syncer_logger = logging.getLogger("syncer")
        handler = JobLogHandler(ctx, level=logging.INFO)
        handler.setFormatter(logging.Formatter("%(message)s"))
        prev_level = syncer_logger.level
        if prev_level == logging.NOTSET or prev_level > logging.INFO:
            syncer_logger.setLevel(logging.INFO)
        syncer_logger.addHandler(handler)

        try:
            ctx.status("Running Audio / Video Sync...")
            ctx.progress(0.05, "Checking FFmpeg and preparing audio...")
            syncer = sync_mod.AudioVideoSyncer(should_cancel=lambda: ctx.cancelled)

            if take_starts:
                if not frame_accurate:
                    ctx.log(
                        "Note: --copy-video / stream copy is ignored when take start hints are used.",
                        level="warning",
                    )
                if pre_roll_bars > 0:
                    ctx.log(
                        "Note: Pre-roll bars are only used in whole-clip mode (ignored with take start hints).",
                        level="warning",
                    )
                takes = [(video_path, t) for t in take_starts]
                res = syncer.sync_takes(takes, audio_path, output_path)
                ctx.progress(1.0, "Complete.")
                return {
                    "mode": "takes",
                    "output_path": res.output_path,
                    "output_folder": os.path.dirname(os.path.abspath(res.output_path)),
                    "duration": round(res.duration, 3),
                    "segments": [
                        {
                            "start": round(a, 3),
                            "end": round(b, 3),
                            "take": None if idx is None else idx + 1,
                        }
                        for a, b, idx in res.segments
                    ],
                    "warnings": list(res.warnings),
                }

            res = syncer.sync(
                video_path=video_path,
                audio_path=audio_path,
                output_path=output_path,
                pre_roll_bars=pre_roll_bars,
                bpm=bpm,
                beats_per_bar=beats_per_bar,
                frame_accurate=frame_accurate,
            )
            ctx.progress(1.0, "Complete.")
            return {
                "mode": "whole",
                "output_path": res.output_path,
                "output_folder": os.path.dirname(os.path.abspath(res.output_path)),
                "offset_sec": round(res.offset_sec, 4),
                "confidence": round(res.confidence, 2),
                "final_duration": round(res.final_duration, 3),
                "actual_pre_roll": round(res.actual_pre_roll, 3),
                "warnings": list(res.warnings),
            }
        finally:
            syncer_logger.removeHandler(handler)
            syncer_logger.setLevel(prev_level)

    job_id = runner.start("sync_audio_video", _run)
    return {"job_id": job_id, "output_path": output_path}
