"""Thin lazy-loaded adapter wrapping pack_generator/ for Stellar Theory Studio."""

from __future__ import annotations

import base64
import os
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from stellar_common import JobContext, JobRunner, repo_root


# Lightweight in-memory LRU cache of interactively scanned song sample candidates
# so the user can audition & cherry-pick before exporting without re-extracting.
_SAMPLE_CACHE_LOCK = threading.Lock()
_SCANNED_SONGS_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_CANDIDATE_AUDIO_INDEX: dict[str, tuple[Any, int]] = {}
_MAX_CACHED_SONGS = 6


def _load_pack_modules():
    root = str(repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from pack_generator import catalog, game_pack, sample_pack  # type: ignore

    return catalog, game_pack, sample_pack


def get_default_catalog_path() -> str:
    """An optional starting folder for Pack Generator, from the STELLAR_CATALOG_DIR environment variable."""
    path = os.path.expanduser(os.environ.get("STELLAR_CATALOG_DIR", "").strip())
    return path if path and os.path.isdir(path) else ""


def scan_pack_catalog(source_path: str) -> dict[str, Any]:
    """Scan a single WAV, song folder, or Musiversal catalog directory."""
    catalog, _, _ = _load_pack_modules()
    path_str = str(source_path or "").strip()
    if not path_str:
        return {"ok": False, "error": "Select a master WAV, song folder, or catalog folder."}
    try:
        songs = catalog.scan_catalog(path_str)
        return {
            "ok": True,
            "source_path": str(Path(path_str).expanduser().resolve()),
            "count": len(songs),
            "songs": [s.to_dict() for s in songs],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def analyze_pack_game_track(params: dict[str, Any]) -> dict[str, Any]:
    """Analyze one track and return exact BPM, key, bar grid, and top loop candidates."""
    _, game_pack, _ = _load_pack_modules()
    master_wav = str(params.get("master_wav") or "").strip()
    if not master_wav or not os.path.isfile(master_wav):
        return {"ok": False, "error": "Master WAV file not found."}
    try:
        raw_bpm = params.get("bpm")
        bpm = float(raw_bpm) if raw_bpm not in (None, "", 0, "0") else None
        key = str(params.get("key") or "").strip() or None
        beats_per_bar = int(params.get("beats_per_bar") or 4)
        raw_bars = params.get("loop_bars")
        loop_bars = int(raw_bars) if raw_bars not in (None, "", "auto", 0, "0") else None
        midi_sections = params.get("midi_sections") or None
        analysis = game_pack.analyze_game_track(
            master_wav,
            bpm=bpm,
            key=key,
            beats_per_bar=beats_per_bar,
            loop_bars=loop_bars,
            midi_sections=midi_sections,
            top_k=3,
        )
        return {"ok": True, **analysis}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def audition_pack_seam(params: dict[str, Any]) -> dict[str, Any]:
    """Render a 6-second seamless seam audition clip as a base64 WAV data URL."""
    _, game_pack, _ = _load_pack_modules()
    master_wav = str(params.get("master_wav") or "").strip()
    if not master_wav or not os.path.isfile(master_wav):
        return {"ok": False, "error": "Master WAV file not found."}
    try:
        start_sec = float(params["start_sec"])
        end_sec = float(params["end_sec"])
        tail_wrap_ms = float(params.get("tail_wrap_ms", 1200.0))
        crossfade_ms = float(params.get("crossfade_ms", 20.0))
        target_lufs = float(params.get("target_lufs", -14.0))
        wav_bytes = game_pack.render_seam_preview_wav(
            master_wav,
            start_sec=start_sec,
            end_sec=end_sec,
            tail_wrap_ms=tail_wrap_ms,
            crossfade_ms=crossfade_ms,
            target_lufs=target_lufs,
            preview_half_sec=3.0,
        )
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        return {
            "ok": True,
            "audio_data_url": f"data:audio/wav;base64,{b64}",
            "seam_at_sec": 3.0,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def start_game_pack_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and export a Game Audio Pack via JobRunner."""
    _, game_pack, _ = _load_pack_modules()
    tracks = params.get("tracks") or []
    if not tracks:
        raise ValueError("Select at least one track to export.")

    output_dir = str(params.get("output_dir") or "").strip()
    if not output_dir:
        first_dir = os.path.dirname(os.path.abspath(str(tracks[0].get("master_wav") or ".")))
        output_dir = os.path.join(first_dir, "Stellar_Game_Pack")

    abs_out = os.path.abspath(output_dir)
    pack_name = str(params.get("pack_name") or "Game Music Pack").strip()
    composer = str(params.get("composer") or "").strip()
    prefix = str(params.get("prefix") or "").strip()
    include_bpm_key_in_name = bool(params.get("include_bpm_key_in_name", False))
    target_lufs = float(params.get("target_lufs", -14.0))
    true_peak_db = float(params.get("true_peak_db", -0.5))
    tail_wrap_ms = float(params.get("tail_wrap_ms", 1200.0))
    crossfade_ms = float(params.get("crossfade_ms", 20.0))
    export_wav = bool(params.get("export_wav", True))
    export_ogg = bool(params.get("export_ogg", False))
    bit_depth = int(params.get("bit_depth", 16))
    raw_sr = params.get("sample_rate", 44100)
    sample_rate = int(raw_sr) if raw_sr not in (None, "", 0, "0", "original") else None
    include_non_loop = bool(params.get("include_non_loop", True))
    include_intro_outro = bool(params.get("include_intro_outro", False))
    include_no_drums = bool(params.get("include_no_drums", params.get("include_calm_layer", True)))
    include_drums_only = bool(params.get("include_drums_only", True))
    include_no_melody = bool(params.get("include_no_melody", True))
    include_sampler_preview = bool(params.get("include_sampler_preview", True))

    if not export_wav and not export_ogg:
        raise ValueError("Enable at least one export format (WAV or OGG Vorbis).")

    def _run(ctx: JobContext) -> dict[str, Any]:
        ctx.status(f"Exporting {len(tracks)} track(s) to Game Audio Pack...")
        ctx.log(
            f"Pack   : {pack_name} | Spec: {sample_rate or 'orig'}Hz/{bit_depth}-bit | "
            f"{target_lufs} LUFS (ceiling {true_peak_db} dB)"
        )
        ctx.log(f"Output : {abs_out}")
        res = game_pack.export_game_pack(
            tracks=tracks,
            output_dir=abs_out,
            pack_name=pack_name,
            composer=composer,
            prefix=prefix,
            include_bpm_key_in_name=include_bpm_key_in_name,
            target_lufs=target_lufs,
            true_peak_db=true_peak_db,
            tail_wrap_ms=tail_wrap_ms,
            crossfade_ms=crossfade_ms,
            export_wav=export_wav,
            export_ogg=export_ogg,
            bit_depth=bit_depth,
            sample_rate=sample_rate,
            include_non_loop=include_non_loop,
            include_intro_outro=include_intro_outro,
            include_no_drums=include_no_drums,
            include_drums_only=include_drums_only,
            include_no_melody=include_no_melody,
            include_sampler_preview=include_sampler_preview,
            progress_cb=lambda frac, msg: ctx.progress(frac, msg),
            log_cb=lambda msg: ctx.log(msg),
            should_cancel=lambda: ctx.cancelled,
        )
        return res

    job_id = runner.start("pack_generator", _run)
    return {"job_id": job_id, "output_folder": abs_out}


# ── Phase 2: Sample Pack & Playable GM Drum Kit Endpoints ────────────────────


def scan_song_samples(params: dict[str, Any]) -> dict[str, Any]:
    """Scan one song's stems & close-mic drums into reviewable audition candidates."""
    _, _, sample_pack = _load_pack_modules()
    song = params.get("song") or {}
    song_name = str(song.get("name") or "").strip()
    if not song_name:
        return {"ok": False, "error": "Select a song to inspect samples."}
    try:
        scanned = sample_pack.scan_song_sample_candidates(
            song=song,
            drum_source_mode=str(params.get("drum_source_mode") or "hybrid_mixed"),
            velocity_layers=int(params.get("velocity_layers") or 3),
            round_robins=int(params.get("round_robins") or 3),
            loop_bars=int(params.get("loop_bars") or 4),
            max_loops_per_stem=int(params.get("max_loops_per_stem") or 3),
            max_notes_per_stem=int(params.get("max_notes_per_stem") or 6),
            include_drum_kit=bool(params.get("include_drum_kit", True)),
            include_loops=bool(params.get("include_loops", True)),
            include_one_notes=bool(params.get("include_one_notes", True)),
            target_sr=int(params.get("sample_rate") or 44100),
        )
        with _SAMPLE_CACHE_LOCK:
            _SCANNED_SONGS_CACHE[song_name] = scanned
            _SCANNED_SONGS_CACHE.move_to_end(song_name)
            while len(_SCANNED_SONGS_CACHE) > _MAX_CACHED_SONGS:
                _SCANNED_SONGS_CACHE.popitem(last=False)
            _CANDIDATE_AUDIO_INDEX.clear()
            for sc in _SCANNED_SONGS_CACHE.values():
                for h in sc["drum_hits"]:
                    if h.audio is not None:
                        _CANDIDATE_AUDIO_INDEX[h.id] = (h.audio, h.sr)
                for item in sc["samples"]:
                    if item.audio is not None:
                        _CANDIDATE_AUDIO_INDEX[item.id] = (item.audio, item.sr)

        return {
            "ok": True,
            "song_name": scanned["song_name"],
            "bpm": scanned["bpm"],
            "key": scanned["key"],
            "drum_hits": [h.to_meta_dict() for h in scanned["drum_hits"]],
            "samples": [item.to_meta_dict() for item in scanned["samples"]],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def audition_sample_candidate(candidate_id: str) -> dict[str, Any]:
    """Render an interactively scanned sample or drum hit as a base64 WAV data URL."""
    _, _, sample_pack = _load_pack_modules()
    cid = str(candidate_id or "").strip()
    with _SAMPLE_CACHE_LOCK:
        entry = _CANDIDATE_AUDIO_INDEX.get(cid)
    if entry is None:
        return {"ok": False, "error": "Sample preview expired — click Inspect Samples again."}
    try:
        audio, sr = entry
        wav_bytes = sample_pack.render_audio_preview_wav_bytes(audio, sr)
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        return {"ok": True, "audio_data_url": f"data:audio/wav;base64,{b64}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def start_sample_pack_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and export a Sample Pack & Playable GM Drum Kit via JobRunner."""
    _, _, sample_pack = _load_pack_modules()
    songs = params.get("songs") or []
    if not songs:
        raise ValueError("Select at least one song to export.")

    output_dir = str(params.get("output_dir") or "").strip()
    if not output_dir:
        first_dir = str(songs[0].get("song_dir") or ".")
        output_dir = os.path.join(os.path.abspath(first_dir), "Stellar_Sample_Pack")
    abs_out = os.path.abspath(output_dir)

    pack_name = str(params.get("pack_name") or "Sample & Drum Kit Pack").strip()
    prefix = str(params.get("prefix") or "ST").strip() or "ST"
    drum_source_mode = str(params.get("drum_source_mode") or "hybrid_mixed")
    kit_grouping = str(params.get("kit_grouping") or "by_drummer")
    velocity_layers = max(1, min(4, int(params.get("velocity_layers") or 3)))
    round_robins = max(1, min(4, int(params.get("round_robins") or 3)))
    playable_dynamics = bool(params.get("playable_dynamics", True))
    export_sfz = bool(params.get("export_sfz", True))
    export_dspreset = bool(params.get("export_dspreset", True))
    loop_bars = int(params.get("loop_bars") or 4)
    max_loops_per_stem = int(params.get("max_loops_per_stem") or 3)
    max_notes_per_stem = int(params.get("max_notes_per_stem") or 6)
    include_drum_kit = bool(params.get("include_drum_kit", True))
    include_loops = bool(params.get("include_loops", True))
    include_one_notes = bool(params.get("include_one_notes", True))
    sample_rate = int(params.get("sample_rate") or 44100)
    bit_depth = int(params.get("bit_depth") or 16)

    if not include_drum_kit and not include_loops and not include_one_notes:
        raise ValueError("Enable at least one output type (Drum Kit, Stem Loops, or One-Notes).")

    raw_approved = params.get("approved_ids")
    approved_ids = set(raw_approved) if isinstance(raw_approved, list) else None
    use_cached = bool(params.get("use_cached", False))

    cached_snapshot: dict[str, dict[str, Any]] = {}
    if use_cached:
        with _SAMPLE_CACHE_LOCK:
            cached_snapshot = dict(_SCANNED_SONGS_CACHE)

    def _run(ctx: JobContext) -> dict[str, Any]:
        ctx.status(f"Exporting Sample & Drum Kit Pack ({len(songs)} song(s))...")
        ctx.log(
            f"Pack   : {pack_name} | Drum Source: {drum_source_mode} | "
            f"Grouping: {kit_grouping} | {sample_rate}Hz/{bit_depth}-bit"
        )
        ctx.log(f"Output : {abs_out}")
        return sample_pack.export_sample_pack(
            songs=songs,
            output_dir=abs_out,
            pack_name=pack_name,
            prefix=prefix,
            drum_source_mode=drum_source_mode,
            kit_grouping=kit_grouping,
            velocity_layers=velocity_layers,
            round_robins=round_robins,
            playable_dynamics=playable_dynamics,
            export_sfz=export_sfz,
            export_dspreset=export_dspreset,
            loop_bars=loop_bars,
            max_loops_per_stem=max_loops_per_stem,
            max_notes_per_stem=max_notes_per_stem,
            include_drum_kit=include_drum_kit,
            include_loops=include_loops,
            include_one_notes=include_one_notes,
            sample_rate=sample_rate,
            bit_depth=bit_depth,
            pre_scanned_by_song=cached_snapshot if cached_snapshot else None,
            approved_ids=approved_ids,
            progress_cb=lambda frac, msg: ctx.progress(frac, msg),
            log_cb=lambda msg: ctx.log(msg),
            should_cancel=lambda: ctx.cancelled,
        )

    job_id = runner.start("sample_pack_generator", _run)
    return {"job_id": job_id, "output_folder": abs_out}
