"""Thin lazy-loaded adapter wrapping clip_concatenator/concat_clips.py."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

from stellar_common import JobContext, JobLogHandler, JobRunner, repo_root


def _load_concat_module():
    tool_dir = str(repo_root() / "clip_concatenator")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import concat_clips as cc  # type: ignore

    return cc


_COMPARE_FIELDS = (
    ("codec", "video codec"),
    ("pix_fmt", "pixel format"),
    ("fps", "frame rate"),
    ("has_audio", "audio present"),
    ("audio_codec", "audio codec"),
    ("audio_sample_rate", "sample rate"),
    ("audio_channels", "audio channels"),
)


def _difference_reasons(infos: list[dict[str, Any]]) -> list[str]:
    """Describe in plain words which properties differ between probed clips."""
    reasons = []
    if len({(i["width"], i["height"]) for i in infos}) > 1:
        reasons.append("resolution")
    if len({i["rotation"] for i in infos}) > 1:
        reasons.append("phone orientation")
    reasons += [label for key, label in _COMPARE_FIELDS if len({i.get(key) for i in infos}) > 1]
    return reasons


def probe_clip_list(paths: list[str]) -> dict[str, Any]:
    """Probe each clip and determine whether lossless concat or re-encode will be used."""
    cc = _load_concat_module()
    if not paths:
        return {"ok": True, "clips": [], "uniform": True, "reasons": []}

    for p in paths:
        if not os.path.isfile(p):
            return {"ok": False, "error": f"Clip not found: {p}"}

    infos, uniform = cc.analyse_clips(paths)
    reasons = [] if uniform else _difference_reasons(infos)
    return {
        "ok": True,
        "clips": infos,
        "uniform": uniform,
        "reasons": reasons,
    }


def start_concat_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and launch Clip Concatenator via JobRunner."""
    raw_paths = params.get("clips") or []
    paths = [str(p).strip() for p in raw_paths if str(p).strip()]
    output = str(params.get("output_path") or "").strip()
    force_reencode = bool(params.get("force_reencode", False))

    if len(paths) < 2:
        raise ValueError("Add at least 2 video clips to concatenate.")
    for p in paths:
        if not os.path.isfile(p):
            raise ValueError(f"Clip file not found: {p}")
    if not output:
        first_dir = os.path.dirname(os.path.abspath(paths[0]))
        output = os.path.join(first_dir, "concatenated.mp4")
    if not os.path.splitext(output)[1]:
        output += ".mp4"

    abs_out = os.path.abspath(output)
    if abs_out in {os.path.abspath(p) for p in paths}:
        raise ValueError("Output file cannot overwrite one of the input clips.")

    def _run(ctx: JobContext) -> dict[str, Any]:
        cc = _load_concat_module()
        cc_logger = logging.getLogger("concat_clips")
        handler = JobLogHandler(ctx, level=logging.INFO)
        handler.setFormatter(logging.Formatter("%(message)s"))
        prev_level = cc_logger.level
        if prev_level == logging.NOTSET or prev_level > logging.INFO:
            cc_logger.setLevel(logging.INFO)
        cc_logger.addHandler(handler)

        try:
            ctx.status("Probing clips...")
            ctx.progress(0.1, f"Probing {len(paths)} clip(s)...")
            infos, uniform = cc.analyse_clips(paths)  # logs each clip's specs
            ctx.check_cancelled()
            reasons = [] if uniform else _difference_reasons(infos)
            if force_reencode:
                uniform = False
                ctx.log("Force re-encode enabled — normalizing all clips.")
            elif uniform:
                ctx.log("All clips uniform — using lossless stream copy (-c copy).")
            else:
                ctx.log("Clips differ (" + "; ".join(reasons) + ") — re-encoding to normalize.")

            ctx.progress(0.45, "Running FFmpeg concat...")
            os.makedirs(os.path.dirname(abs_out) or ".", exist_ok=True)
            if uniform:
                cc.concat_lossless(infos, abs_out, should_cancel=lambda: ctx.cancelled)
            else:
                cc.concat_reencode(infos, abs_out, should_cancel=lambda: ctx.cancelled)
            ctx.progress(1.0, "Complete.")
            return {
                "output_path": abs_out,
                "mode": "lossless" if uniform else "reencode",
                "clip_count": len(paths),
            }
        finally:
            cc_logger.removeHandler(handler)
            cc_logger.setLevel(prev_level)

    job_id = runner.start("clip_concatenator", _run)
    return {"job_id": job_id, "output_path": abs_out}
