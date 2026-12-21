"""Thin lazy-loaded adapter wrapping silent_buffer/silent_buffer.py."""

from __future__ import annotations

import os
import sys
from typing import Any

from stellar_common import JobContext, JobRunner, repo_root


def _load_silent_buffer_module():
    tool_dir = str(repo_root() / "silent_buffer")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import silent_buffer as sb  # type: ignore

    return sb


def start_silent_buffer_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and launch silent_buffer in the shared JobRunner."""
    target_path = str(params.get("target_path") or "").strip()
    mode = str(params.get("mode") or "folder").strip().lower()
    if mode not in ("file", "folder"):
        raise ValueError("Mode must be 'file' or 'folder'.")
    if not target_path:
        raise ValueError("Select a WAV file or folder first.")
    if mode == "file" and not os.path.isfile(target_path):
        raise ValueError(f"WAV file not found: {target_path}")
    if mode == "folder" and not os.path.isdir(target_path):
        raise ValueError(f"Folder not found: {target_path}")

    try:
        buffer_ms = int(params.get("buffer_ms", 500))
        fade_ms = int(params.get("fade_ms", 10))
        threshold_db = float(params.get("threshold_db", -60.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric parameter: {exc}") from exc

    if buffer_ms <= 0:
        raise ValueError("Buffer duration must be greater than 0 ms.")
    if fade_ms < 0:
        raise ValueError("Micro fade-in must be 0 ms or greater.")

    generate_mp3 = bool(params.get("generate_mp3", True))
    bitrate = str(params.get("bitrate", "320k")).strip().lower()
    if bitrate not in ("128k", "192k", "256k", "320k"):
        raise ValueError(f"Unsupported MP3 bitrate: {bitrate}")

    output_folder = (
        os.path.join(os.path.dirname(os.path.abspath(target_path)), "processed_uploads")
        if mode == "file"
        else os.path.join(os.path.abspath(target_path), "processed_uploads")
    )

    def _run(ctx: JobContext) -> dict[str, Any]:
        sb = _load_silent_buffer_module()
        backend = "soundfile + numpy" if getattr(sb, "_HAS_SOUNDFILE", False) else "pydub"
        ctx.status(f"Running Silent Buffer ({mode.upper()})...")
        ctx.log(f"Backend: {backend}")
        ctx.log(f"Target : {target_path}")
        ctx.log(
            f"Specs  : buffer={buffer_ms}ms, fade={fade_ms}ms, threshold={threshold_db:.1f} dBFS, "
            f"mp3={'ON (' + bitrate + ')' if generate_mp3 else 'OFF'}"
        )

        if mode == "folder":
            wavs = [
                f
                for f in sorted(os.listdir(target_path))
                if sb.filename_is_wav(f) and os.path.isfile(os.path.join(target_path, f))
            ]
            if not wavs:
                ctx.log("No .wav files found in the selected folder.", level="warning")
                return {"output_folder": output_folder, "processed": 0, "errors": 0}

            os.makedirs(output_folder, exist_ok=True)
            errors = 0
            for idx, filename in enumerate(wavs, start=1):
                ctx.check_cancelled()
                ctx.progress((idx - 1) / len(wavs), f"Processing {filename} ({idx}/{len(wavs)})")
                file_path = os.path.join(target_path, filename)
                try:
                    sb.process_single_wav(
                        file_path,
                        output_folder,
                        target_buffer_ms=buffer_ms,
                        fade_ms=fade_ms,
                        silence_threshold_db=threshold_db,
                        generate_mp3=generate_mp3,
                        mp3_bitrate=bitrate,
                        on_log=lambda line: ctx.log(line),
                    )
                except Exception as exc:
                    errors += 1
                    ctx.log(f"[!] ERROR processing '{filename}': {exc}", level="error")
            ctx.progress(1.0, "Complete.")
            return {
                "output_folder": output_folder,
                "processed": len(wavs) - errors,
                "errors": errors,
            }

        ctx.progress(0.1, f"Processing {os.path.basename(target_path)}")
        sb.run_audio_pipeline(
            target_path,
            mode="file",
            target_buffer_ms=buffer_ms,
            fade_ms=fade_ms,
            silence_threshold_db=threshold_db,
            generate_mp3=generate_mp3,
            mp3_bitrate=bitrate,
            on_log=lambda line: ctx.log(line),
        )
        ctx.progress(1.0, "Complete.")
        return {"output_folder": output_folder, "processed": 1, "errors": 0}

    job_id = runner.start("silent_buffer", _run)
    return {"job_id": job_id, "output_folder": output_folder}
