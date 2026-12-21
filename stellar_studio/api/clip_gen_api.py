"""Thin lazy-loaded adapter wrapping clip_generator/clip_generator.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from stellar_common import JobContext, JobRunner, repo_root, subprocess_kwargs


def _load_clip_gen_module():
    tool_dir = str(repo_root() / "clip_generator")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import clip_generator as cg  # type: ignore

    return cg


def load_yaml_clips(path: str) -> dict[str, Any]:
    cg = _load_clip_gen_module()
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    try:
        cfg = cg.load_config(p) or {}
        clips = cg.parse_clips(cfg)
        return {
            "ok": True,
            "clips": clips,
            "default_effects": cfg.get("default_effects") or {},
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def load_yaml_captions(path: str) -> dict[str, Any]:
    cg = _load_clip_gen_module()
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    try:
        cfg = cg.load_config(p) or {}
        captions = cg.parse_captions(cfg)
        return {
            "ok": True,
            "captions": captions,
            "style": cfg.get("style") or {},
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def save_yaml_file(path: str, data: dict[str, Any]) -> dict[str, Any]:
    try:
        import yaml

        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)
        return {"ok": True, "path": str(p)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


_CROP_OFFSETS = {"left": 0.0, "center": 0.5, "right": 1.0}


def _engine_effects(effects: dict[str, Any]) -> dict[str, Any]:
    """Translate the UI's single strength numbers into the engine's per-effect settings."""
    fx = dict(effects)
    if isinstance(fx.get("vintage"), (int, float)) and not isinstance(fx["vintage"], bool):
        v = max(0.0, min(1.0, float(fx["vintage"])))
        fx["vintage"] = {"warmth": v, "sepia": 0.8 * v, "fade": 0.5 * v}
    if isinstance(fx.get("vignette"), (int, float)) and not isinstance(fx["vignette"], bool):
        fx["vignette"] = {"angle": max(0.0, min(1.5, float(fx["vignette"])))}
    if isinstance(fx.get("grain"), (int, float)) and not isinstance(fx["grain"], bool):
        fx["grain"] = {"strength": int(max(0, min(100, float(fx["grain"]))))}
    return fx


def _engine_style(params: dict[str, Any], vertical_mode: str) -> dict[str, Any]:
    """Translate the UI's flat style/framing fields into the engine's style dict."""
    style = dict(params.get("style") or {})
    logo_path = str(style.pop("logo_path", "") or "").strip()
    logo_position = style.pop("logo_position", None) or "bottom_right"
    logo_opacity = style.pop("logo_opacity", None)
    if logo_path:
        if not os.path.isfile(logo_path):
            raise ValueError(f"Logo file not found: {logo_path}")
        style["logo"] = {
            "file": logo_path,
            "position": logo_position,
            "opacity": 1.0 if logo_opacity is None else float(logo_opacity),
        }
    crop_x = str(params.get("crop_x") or "center").strip().lower()
    if crop_x not in _CROP_OFFSETS:
        raise ValueError(f"Unsupported crop focus: {crop_x}")
    style["fit_mode"] = vertical_mode
    style["crop_offset_x"] = _CROP_OFFSETS[crop_x]
    return style


def start_clip_generator_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and batch-render short-form clips via clip_generator.py."""
    cg = _load_clip_gen_module()

    video_path = str(params.get("video_path") or "").strip()
    output_dir = str(params.get("output_dir") or "").strip()
    if not video_path or not os.path.isfile(video_path):
        raise ValueError("Select a valid source video file.")
    if not output_dir:
        output_dir = os.path.join(os.path.dirname(os.path.abspath(video_path)), "clips_out")

    raw_clips = params.get("clips") or []
    if not raw_clips:
        raise ValueError("Add at least one clip with start and end times.")

    global_effects = params.get("effects") or {}
    # Clean zero/empty effect entries
    clean_fx: dict[str, Any] = {}
    for k, v in global_effects.items():
        if v is None or v is False or v == "" or (k == "speed" and float(v) == 1.0):
            continue
        clean_fx[k] = v
    clean_fx = _engine_effects(clean_fx)

    parsed_clips = []
    for i, item in enumerate(raw_clips, start=1):
        start = cg.parse_time(item.get("start"))
        end = cg.parse_time(item.get("end"))
        if start is None or end is None:
            raise ValueError(f"Clip #{i}: start and end times are required (e.g. 0:15).")
        if end <= start:
            raise ValueError(f"Clip #{i}: end time must be after start time.")
        label = str(item.get("label") or f"clip_{i:02d}").strip()
        hook = str(item.get("hook") or "").strip()
        caption = str(item.get("caption") or "").strip()
        parsed_clips.append({
            "index": i,
            "label": label,
            "start": start,
            "end": end,
            "duration": end - start,
            "hook": hook,
            "caption": caption,
            "effects": dict(clean_fx),
        })

    vertical_mode = str(params.get("vertical_mode") or "crop").strip()
    if vertical_mode not in ("crop", "fit", "blur_fill", "none"):
        raise ValueError(f"Unsupported vertical mode: {vertical_mode}")

    style = _engine_style(params, vertical_mode)

    abs_out_dir = os.path.abspath(output_dir)

    def _run(ctx: JobContext) -> dict[str, Any]:
        ctx.status("Probing source video...")
        ctx.progress(0.03, "Probing video dimensions and audio stream...")
        vid_w, vid_h = cg.get_video_dimensions(Path(video_path))
        has_audio = cg.video_has_audio(Path(video_path))
        ctx.log(f"Source : {os.path.basename(video_path)} ({vid_w}x{vid_h}, audio={'yes' if has_audio else 'no'})")
        ctx.log(f"Mode   : {vertical_mode} | Clips: {len(parsed_clips)} | Output: {abs_out_dir}")
        os.makedirs(abs_out_dir, exist_ok=True)

        outputs = []
        errors = 0
        for idx, clip in enumerate(parsed_clips, start=1):
            ctx.check_cancelled()
            ctx.progress((idx - 1) / len(parsed_clips), f"Rendering {clip['label']} ({idx}/{len(parsed_clips)})...")
            safe_stem = cg.sanitize_label(clip["label"], fallback=f"clip_{idx:02d}")
            out_file = Path(abs_out_dir) / f"{idx:02d}_{safe_stem}.mp4"
            cmd = cg.build_ffmpeg_command(
                video_path=Path(video_path),
                output_path=out_file,
                start=clip["start"],
                duration=clip["duration"],
                hook=clip["hook"],
                caption=clip["caption"],
                video_width=vid_w,
                video_height=vid_h,
                style=style,
                effects=clip["effects"],
                has_audio=has_audio,
            )
            ctx.log(f"[{idx}/{len(parsed_clips)}] Rendering {out_file.name} ({clip['start']:.1f}s -> {clip['end']:.1f}s)...")
            proc = subprocess.run(cmd, capture_output=True, **subprocess_kwargs(text=True))
            if proc.returncode != 0:
                errors += 1
                err_tail = (proc.stderr or "").strip().splitlines()[-4:]
                ctx.log(f"  [!] Failed {out_file.name}: {' | '.join(err_tail)}", level="error")
            else:
                outputs.append(str(out_file))
                ctx.log(f"  -> Saved {out_file.name}")

        if not outputs:
            raise RuntimeError("No clips could be rendered. See the console log for the FFmpeg error.")

        ctx.progress(1.0, "Complete.")
        return {
            "output_folder": abs_out_dir,
            "rendered": len(outputs),
            "errors": errors,
            "outputs": outputs,
        }

    job_id = runner.start("clip_generator", _run)
    return {"job_id": job_id, "output_folder": abs_out_dir}
