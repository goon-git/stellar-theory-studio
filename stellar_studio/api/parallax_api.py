"""Thin lazy-loaded adapter wrapping parallax/parallax_engine.py & parallax_asset_gen.py."""

from __future__ import annotations

import base64
import io
import os
import sys
from pathlib import Path
from typing import Any

from stellar_common import JobContext, JobRunner, parse_time, repo_root


def _load_parallax_modules():
    tool_dir = str(repo_root() / "parallax")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import parallax_asset_gen as ag  # type: ignore
    import parallax_engine as pe  # type: ignore

    return pe, ag


def get_parallax_presets() -> dict[str, Any]:
    """Return available built-in scene packs and sprites inside parallax/."""
    root = repo_root() / "parallax"
    presets = []
    starter_scenes = root / "scenes"
    if starter_scenes.is_dir():
        presets.append({
            "id": "starter",
            "label": "Starter Biomes (4 scenes)",
            "scenes_dir": str(starter_scenes),
            "sprite_path": str(root / "sprites" / "character_run.png")
            if (root / "sprites" / "character_run.png").is_file()
            else "",
        })
    delainey_scenes = root / "packs" / "delainey" / "scenes"
    if delainey_scenes.is_dir():
        presets.append({
            "id": "delainey",
            "label": "Delainey Pack (6 scenes)",
            "scenes_dir": str(delainey_scenes),
            "sprite_path": "",
        })
    return {"ok": True, "presets": presets, "default_dir": str(root)}


def _build_config(pe, params: dict[str, Any]):
    scale = int(params.get("scale", 6))
    fps = int(params.get("fps", 24))
    beats_per_scene = int(params.get("beats_per_scene", 16))
    transition_beats = float(params.get("transition_beats", 0.0))
    if scale <= 0 or scale > 12:
        raise ValueError("Scale must be between 1 and 12.")
    if fps <= 0 or fps > 60:
        raise ValueError("FPS must be between 1 and 60.")
    if beats_per_scene <= 0:
        raise ValueError("Beats per scene must be positive.")

    return pe.VisualizerConfig(
        scale=scale,
        fps=fps,
        beats_per_scene=beats_per_scene,
        transition_beats=max(0.0, transition_beats),
        enable_crt=bool(params.get("enable_crt", True)),
        enable_chroma=bool(params.get("enable_chroma", True)),
        enable_screen_bump=bool(params.get("enable_screen_bump", True)),
        show_hud=bool(params.get("show_hud", True)),
        track_title=str(params.get("track_title") or "STELLAR THEORY").strip() or "STELLAR THEORY",
        scanline_darkness=max(0.0, min(1.0, float(params.get("scanline_darkness", 0.28)))),
        vignette_strength=max(0.0, min(1.0, float(params.get("vignette_strength", 0.15)))),
    )


def render_parallax_preview_frame(params: dict[str, Any]) -> dict[str, Any]:
    """Render a single preview PNG (base64 data URL) at timestamp `preview_sec` without pygame."""
    try:
        import numpy as np

        pe, _ = _load_parallax_modules()
        scenes_dir = str(params.get("scenes_dir") or "").strip()
        if not scenes_dir or not os.path.isdir(scenes_dir):
            return {"ok": False, "error": "Select a valid scenes folder first."}

        cfg = _build_config(pe, params)
        # Render preview at 2x (640x360) for snappy UI feedback
        preview_cfg = pe.VisualizerConfig(**{**cfg.__dict__, "scale": 2})
        scenes = pe.load_scenes(scenes_dir, preview_cfg.base_w, preview_cfg.base_h)
        metas = pe.load_scene_meta(scenes_dir)

        sprite_path = str(params.get("sprite_path") or "").strip()
        sprites = (
            pe.load_sprite_strip(sprite_path)
            if sprite_path and os.path.isfile(sprite_path)
            else []
        )

        audio_path = str(params.get("audio_path") or "").strip()
        preview_sec = max(0.0, float(params.get("preview_sec", 2.0) or 0.0))

        # Use real audio analysis if audio exists and is fast, or synthetic beat grid for instant preview
        if audio_path and os.path.isfile(audio_path):
            audio_data = pe.analyze_audio(audio_path)
            preview_sec = min(preview_sec, max(0.0, audio_data["duration"] - 0.1))
        else:
            dur = max(30.0, preview_sec + 5.0)
            audio_data = {
                "duration": dur,
                "bpm": 120.0,
                "beat_times": np.arange(0.0, dur, 0.5),
                "bass_norm": np.full(int(dur * 20), 0.35, dtype=np.float32),
                "bass_times": np.linspace(0.0, dur, int(dur * 20)),
            }

        font = pe.load_font(preview_cfg.font_path)
        crt_mask = (
            pe.create_crt_mask(
                preview_cfg.out_w,
                preview_cfg.out_h,
                preview_cfg.scanline_darkness,
                preview_cfg.vignette_strength,
            )
            if preview_cfg.enable_crt
            else None
        )
        base = pe.render_scene_at(scenes, sprites, audio_data, preview_sec, preview_cfg, font, metas)
        bass = pe.get_bass_intensity(preview_sec, audio_data, preview_cfg.bass_sensitivity)
        raw_rgb = pe.finalize_export_frame(base, preview_cfg, crt_mask, bass)

        from PIL import Image

        im = Image.frombytes("RGB", (preview_cfg.out_w, preview_cfg.out_h), raw_rgb)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "ok": True,
            "data_url": f"data:image/png;base64,{b64}",
            "scene_count": len(scenes),
            "bpm": round(float(audio_data["bpm"]), 1),
            "duration": round(float(audio_data["duration"]), 2),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def start_parallax_generate_assets(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Generate procedural starter scenes and sprites via parallax_asset_gen.py."""
    base_dir = str(params.get("base_dir") or str(repo_root() / "parallax")).strip()
    abs_base = os.path.abspath(base_dir)

    def _run(ctx: JobContext) -> dict[str, Any]:
        _, ag = _load_parallax_modules()
        ctx.status("Generating starter pixel-art scenes & sprites...")
        ctx.progress(0.2, "Rendering 4 procedural biomes + sprite strips...")
        scenes_dir = Path(abs_base) / "scenes"
        sprites_dir = Path(abs_base) / "sprites"
        ag.generate_all_starter_assets(str(scenes_dir), str(sprites_dir))
        ctx.log(f"Scenes generated : {scenes_dir}")
        ctx.log(f"Sprites generated: {sprites_dir}")
        ctx.progress(1.0, "Complete.")
        return {
            "scenes_dir": str(scenes_dir),
            "sprite_path": str(sprites_dir / "character_run.png"),
        }

    job_id = runner.start("parallax", _run)
    return {"job_id": job_id}


def start_parallax_export_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and export a beat-synced Parallax MP4 via JobRunner."""
    pe, _ = _load_parallax_modules()
    audio_path = str(params.get("audio_path") or "").strip()
    scenes_dir = str(params.get("scenes_dir") or "").strip()
    sprite_path = str(params.get("sprite_path") or "").strip()
    output_path = str(params.get("output_path") or "").strip()

    if not audio_path or not os.path.isfile(audio_path):
        raise ValueError("Select a valid audio file (WAV/MP3).")
    if not scenes_dir or not os.path.isdir(scenes_dir):
        raise ValueError("Select a valid scenes folder.")
    if sprite_path and not os.path.isfile(sprite_path):
        raise ValueError(f"Sprite file not found: {sprite_path}")
    if not output_path:
        stem = os.path.splitext(os.path.basename(audio_path))[0]
        output_path = os.path.join(os.path.dirname(os.path.abspath(audio_path)), f"{stem}_parallax.mp4")

    cfg = _build_config(pe, params)
    start_sec = parse_time(params["start_time"]) if str(params.get("start_time") or "").strip() else 0.0
    end_sec = parse_time(params["end_time"]) if str(params.get("end_time") or "").strip() else None
    if end_sec is not None and end_sec <= start_sec:
        raise ValueError("End time must be after start time.")

    abs_out = os.path.abspath(output_path)

    def _run(ctx: JobContext) -> dict[str, Any]:
        ctx.status("Analyzing audio & loading scenes...")
        ctx.progress(0.05, "Analyzing BPM and sub-bass envelope...")
        scenes = pe.load_scenes(scenes_dir, cfg.base_w, cfg.base_h)
        metas = pe.load_scene_meta(scenes_dir)
        sprites = pe.load_sprite_strip(sprite_path) if sprite_path else []
        audio_data = pe.analyze_audio(audio_path)
        ctx.log(
            f"Loaded {len(scenes)} scene(s) | BPM={audio_data['bpm']:.1f} | "
            f"Output={cfg.out_w}x{cfg.out_h} @ {cfg.fps}fps"
        )

        pe.run_export(
            audio_path=audio_path,
            scenes=scenes,
            sprites=sprites,
            audio_data=audio_data,
            cfg=cfg,
            output_file=abs_out,
            start_sec=start_sec,
            end_sec=end_sec,
            progress_cb=lambda frac, msg: ctx.progress(frac, msg),
            should_cancel=lambda: ctx.cancelled,
            metas=metas,
        )
        if ctx.cancelled:
            raise InterruptedError("Parallax export cancelled by user.")
        return {
            "output_path": abs_out,
            "output_folder": os.path.dirname(abs_out),
            "bpm": round(float(audio_data["bpm"]), 1),
        }

    job_id = runner.start("parallax", _run)
    return {"job_id": job_id, "output_path": abs_out}
