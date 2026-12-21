"""Thin lazy-loaded adapter wrapping audio_to_midi/ for ST-12 Audio to MIDI."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from stellar_common import JobContext, JobRunner, repo_root


def _load_a2m():
    root = str(repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import audio_to_midi as a2m  # type: ignore

    return a2m


def _parse_optional_bpm(raw: Any) -> float | None:
    if raw is None or str(raw).strip() == "":
        return None
    val = float(raw)
    return val if val > 0 else None


def _default_output_midi(input_path: str, out_raw: str, suffix: str) -> str:
    if out_raw and out_raw.strip():
        p = Path(out_raw.strip())
        if p.suffix.lower() in (".mid", ".midi"):
            return str(p)
        return str(p / f"{Path(input_path).stem}_{suffix}.mid")
    inp = Path(input_path)
    return str(inp.parent / f"{inp.stem}_{suffix}.mid")


def _strip_internal_fields(res: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in res.items() if k not in ("track_spec", "markers")}


def _progress_callback(ctx: JobContext, start: float = 0.0, span: float = 1.0, log: bool = False):
    """Progress reporter that also stops the job between steps once Cancel is pressed."""

    def report(frac: float, msg: str) -> None:
        if frac < 1.0:  # at 1.0 the step's file is already written
            ctx.check_cancelled()
        ctx.progress(start + frac * span, msg)
        if log:
            ctx.log(msg)

    return report


def a2m_get_capabilities() -> dict[str, Any]:
    a2m = _load_a2m()
    caps = a2m.detect_stem_backends()
    from audio_to_midi.melody_detector import RANGE_PRESETS  # type: ignore

    caps["range_presets"] = [
        {"id": k, "label": v["label"]} for k, v in RANGE_PRESETS.items()
    ]
    return caps


def start_a2m_split_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file (.wav, .mp3, .flac, .aiff, .m4a).")
    out_dir = str(params.get("output_dir") or "").strip() or str(Path(input_path).parent)
    engine = str(params.get("engine") or "dsp").strip()
    margin = float(params.get("margin", 2.5))
    bass_crossover_hz = float(params.get("bass_crossover_hz", 220.0))

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        ctx.status("Splitting audio into stems...")

        on_prog = _progress_callback(ctx, log=True)

        res = a2m.split_audio_stems(
            input_path,
            out_dir,
            engine=engine,
            margin=margin,
            bass_crossover_hz=bass_crossover_hz,
            progress=on_prog,
            should_cancel=lambda: ctx.cancelled,
        )
        return res

    job_id = runner.start("a2m_split", _run)
    return {"job_id": job_id}


def start_a2m_chords_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file for chord detection.")
    out_midi = _default_output_midi(input_path, str(params.get("output_path") or ""), "chords")
    bpm_override = _parse_optional_bpm(params.get("bpm"))
    include_sevenths = bool(params.get("include_sevenths", True))
    grid_resolution = str(params.get("grid_resolution") or "half_bar").strip()
    smoothing = float(params.get("smoothing", 0.35))
    isolate_harmonic = bool(params.get("isolate_harmonic", True))

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        ctx.status("Detecting chords & building MIDI...")

        on_prog = _progress_callback(ctx, log=True)

        res = a2m.detect_chords_to_midi(
            input_path,
            out_midi,
            bpm_override=bpm_override,
            include_sevenths=include_sevenths,
            grid_resolution=grid_resolution,
            smoothing=smoothing,
            isolate_harmonic=isolate_harmonic,
            progress=on_prog,
        )
        ctx.log(f"Saved Chords MIDI -> {res['midi_path']}")
        return _strip_internal_fields(res)

    job_id = runner.start("a2m_chords", _run)
    return {"job_id": job_id}


def start_a2m_melody_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file for melody detection.")
    range_preset = str(params.get("range_preset") or "lead").strip()
    out_midi = _default_output_midi(input_path, str(params.get("output_path") or ""), "melody")
    bpm_override = _parse_optional_bpm(params.get("bpm"))
    quantize_subdiv = int(params.get("quantize_subdiv", 0))
    min_note_ms = int(params.get("min_note_ms", 80))
    confidence = float(params.get("confidence_threshold", 0.35))
    isolate_harmonic = bool(params.get("isolate_harmonic", False))

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        ctx.status("Tracking melody pitch & building MIDI...")

        on_prog = _progress_callback(ctx, log=True)

        res = a2m.detect_melody_to_midi(
            input_path,
            out_midi,
            range_preset=range_preset,
            bpm_override=bpm_override,
            quantize_subdiv=quantize_subdiv,
            min_note_ms=min_note_ms,
            confidence_threshold=confidence,
            isolate_harmonic=isolate_harmonic,
            progress=on_prog,
        )
        ctx.log(f"Saved {res['track_name']} MIDI -> {res['midi_path']}")
        return _strip_internal_fields(res)

    job_id = runner.start("a2m_melody", _run)
    return {"job_id": job_id}


def start_a2m_bass_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file for bass detection.")
    range_preset = str(params.get("range_preset") or "bass4").strip()
    out_midi = _default_output_midi(input_path, str(params.get("output_path") or ""), "bass")
    bpm_override = _parse_optional_bpm(params.get("bpm"))
    quantize_subdiv = int(params.get("quantize_subdiv", 0))
    min_note_ms = int(params.get("min_note_ms", 80))
    confidence = float(params.get("confidence_threshold", 0.35))
    isolate_harmonic = bool(params.get("isolate_harmonic", False))

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        ctx.status("Tracking bassline pitch & building MIDI...")

        on_prog = _progress_callback(ctx, log=True)

        res = a2m.detect_melody_to_midi(
            input_path,
            out_midi,
            range_preset=range_preset,
            bpm_override=bpm_override,
            quantize_subdiv=quantize_subdiv,
            min_note_ms=min_note_ms,
            confidence_threshold=confidence,
            isolate_harmonic=isolate_harmonic,
            progress=on_prog,
        )
        ctx.log(f"Saved Bass MIDI -> {res['midi_path']}")
        return _strip_internal_fields(res)

    job_id = runner.start("a2m_bass", _run)
    return {"job_id": job_id}


def start_a2m_drums_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file for drum detection.")
    out_midi = _default_output_midi(input_path, str(params.get("output_path") or ""), "drums")
    bpm_override = _parse_optional_bpm(params.get("bpm"))
    quantize_subdiv = int(params.get("quantize_subdiv", 0))
    sensitivity = float(params.get("sensitivity", 0.55))
    isolate_percussive = bool(params.get("isolate_percussive", True))
    enabled_pieces = params.get("enabled_pieces")

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        ctx.status("Detecting multi-band drum hits & building GM MIDI...")

        on_prog = _progress_callback(ctx, log=True)

        res = a2m.detect_drums_to_midi(
            input_path,
            out_midi,
            bpm_override=bpm_override,
            quantize_subdiv=quantize_subdiv,
            sensitivity=sensitivity,
            isolate_percussive=isolate_percussive,
            enabled_pieces=enabled_pieces,
            progress=on_prog,
        )
        ctx.log(f"Saved Drums MIDI -> {res['midi_path']}")
        return _strip_internal_fields(res)

    job_id = runner.start("a2m_drums", _run)
    return {"job_id": job_id}


def start_a2m_combined_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """
    1-click pipeline: Split stems (DSP or Demucs) -> Detect Chords + Melody + Bass + Drums ->
    Export 4 individual .mid files AND a combined 4-track Logic & ST-06 compatible .mid!
    """
    input_path = str(params.get("input_path") or "").strip()
    if not input_path or not os.path.isfile(input_path):
        raise ValueError("Select a valid input audio file.")
    out_dir = Path(str(params.get("output_dir") or "").strip() or str(Path(input_path).parent))
    engine = str(params.get("engine") or "dsp").strip()
    bpm_override = _parse_optional_bpm(params.get("bpm"))
    include_sevenths = bool(params.get("include_sevenths", True))
    bass_preset = str(params.get("bass_preset") or "bass4").strip()
    melody_preset = str(params.get("melody_preset") or "lead").strip()

    def _run(ctx: JobContext) -> dict[str, Any]:
        a2m = _load_a2m()
        inp = Path(input_path)
        out_dir.mkdir(parents=True, exist_ok=True)

        ctx.status("Step 1/5: Splitting audio into stems...")
        split_res = a2m.split_audio_stems(
            inp,
            out_dir,
            engine=engine,
            progress=_progress_callback(ctx, 0.0, 0.25),
            should_cancel=lambda: ctx.cancelled,
        )
        stems = split_res["stems"]
        ctx.log(f"Stems ready in {split_res['output_dir']}")

        chord_src = (
            stems.get("harmonic", {}).get("path")
            or stems.get("piano", {}).get("path")
            or stems.get("other", {}).get("path")
            or str(inp)
        )
        melody_src = (
            stems.get("lead_center", {}).get("path")
            or stems.get("vocals", {}).get("path")
            or stems.get("other", {}).get("path")
            or str(inp)
        )
        bass_src = stems.get("bass", {}).get("path") or str(inp)
        drum_src = stems.get("drums", {}).get("path") or str(inp)

        midi_folder = out_dir / f"{inp.stem}_midi"
        midi_folder.mkdir(parents=True, exist_ok=True)

        # Measure tempo once on the full mix: single stems often suggest a different one
        song_bpm, first_beat = a2m.detect_tempo(inp, bpm_override=bpm_override)

        ctx.status("Step 2/5: Detecting chords...")
        chords_res = a2m.detect_chords_to_midi(
            chord_src,
            midi_folder / f"{inp.stem}_chords.mid",
            bpm_override=song_bpm,
            beat_offset=first_beat,
            include_sevenths=include_sevenths,
            isolate_harmonic=False,
            progress=_progress_callback(ctx, 0.25, 0.18),
        )
        ctx.log(f"Chords: {chords_res['chord_count']} chords ({chords_res['key']} @ {song_bpm} BPM)")

        ctx.status("Step 3/5: Extracting melody...")
        melody_res = a2m.detect_melody_to_midi(
            melody_src,
            midi_folder / f"{inp.stem}_melody.mid",
            range_preset=melody_preset,
            bpm_override=song_bpm,
            isolate_harmonic=False,
            progress=_progress_callback(ctx, 0.43, 0.18),
        )
        ctx.log(f"Melody: {melody_res['note_count']} notes ({melody_res['pitch_range']})")

        ctx.status("Step 4/5: Extracting bassline...")
        bass_res = a2m.detect_melody_to_midi(
            bass_src,
            midi_folder / f"{inp.stem}_bass.mid",
            range_preset=bass_preset,
            bpm_override=song_bpm,
            isolate_harmonic=False,
            progress=_progress_callback(ctx, 0.61, 0.18),
        )
        ctx.log(f"Bass: {bass_res['note_count']} notes ({bass_res['pitch_range']})")

        ctx.status("Step 5/5: Detecting drums & building combined 4-track MIDI...")
        drums_res = a2m.detect_drums_to_midi(
            drum_src,
            midi_folder / f"{inp.stem}_drums.mid",
            bpm_override=song_bpm,
            isolate_percussive=False,
            progress=_progress_callback(ctx, 0.79, 0.18),
        )
        ctx.log(f"Drums: {drums_res['hit_count']} hits detected")

        combined_path = midi_folder / f"{inp.stem}_combined.mid"
        a2m.write_midi_file(
            combined_path,
            bpm=song_bpm,
            tracks=[
                chords_res["track_spec"],
                melody_res["track_spec"],
                bass_res["track_spec"],
                drums_res["track_spec"],
            ],
            markers=chords_res["markers"],
        )
        ctx.progress(1.0, f"Combined 4-track MIDI ready: {combined_path.name}")
        ctx.log(f"Saved Combined 4-Track MIDI -> {combined_path}")

        return {
            "ok": True,
            "bpm": song_bpm,
            "first_beat_sec": chords_res["first_beat_sec"],
            "key": chords_res["key"],
            "stems_dir": split_res["output_dir"],
            "stems": stems,
            "midi_dir": str(midi_folder),
            "combined_midi_path": str(combined_path),
            "chords": _strip_internal_fields(chords_res),
            "melody": _strip_internal_fields(melody_res),
            "bass": _strip_internal_fields(bass_res),
            "drums": _strip_internal_fields(drums_res),
        }

    job_id = runner.start("a2m_combined", _run)
    return {"job_id": job_id}
