"""
Chord Detector -> Tempo-Synced MIDI
===================================
Beat-synchronous CQT chroma + bass-weighted harmonic template matching with
Viterbi HMM smoothing, key estimation, and clean Logic-ready MIDI export
(voiced block chords + Track 0 chord markers).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np

from .audio_io import estimate_tempo_and_beats, load_audio_mono
from .midi_writer import MidiMarker, MidiNote, MidiTrackSpec, write_midi_file

ProgressFn = Callable[[float, str], None]

NOTE_NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# Chord templates: (suffix, intervals, complexity_prior_penalty)
_TRIAD_SPECS: list[tuple[str, tuple[int, ...], float]] = [
    ("", (0, 4, 7), 0.00),
    ("m", (0, 3, 7), 0.00),
    ("dim", (0, 3, 6), 0.06),
    ("aug", (0, 4, 8), 0.08),
]

_SEVENTH_SPECS: list[tuple[str, tuple[int, ...], float]] = [
    ("maj7", (0, 4, 7, 11), 0.045),
    ("7", (0, 4, 7, 10), 0.040),
    ("m7", (0, 3, 7, 10), 0.040),
    ("m7b5", (0, 3, 6, 10), 0.075),
]

# Krumhansl-Schmuckler major / minor key profiles for key estimation & spelling
_KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float64)
_KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float64)
_FLAT_MAJOR_KEYS = {1, 3, 5, 6, 8, 10}  # Db, Eb, F, Gb, Ab, Bb
_FLAT_MINOR_KEYS = {0, 2, 3, 5, 7, 8, 10}  # Cm, Dm, Ebm, Fm, Gm, Abm, Bbm


def _estimate_key(chroma_mean: np.ndarray) -> tuple[int, str, bool]:
    """Return (root_pc, mode_str, prefer_flats) via Krumhansl-Schmuckler correlation."""
    c = np.asarray(chroma_mean, dtype=np.float64)
    if np.std(c) < 1e-8:
        return 0, "Major", False
    best_score = -1e9
    best_root = 0
    best_mode = "Major"
    for r in range(12):
        maj_prof = np.roll(_KS_MAJOR, r)
        min_prof = np.roll(_KS_MINOR, r)
        s_maj = float(np.corrcoef(c, maj_prof)[0, 1])
        s_min = float(np.corrcoef(c, min_prof)[0, 1])
        if s_maj > best_score:
            best_score = s_maj
            best_root = r
            best_mode = "Major"
        if s_min > best_score:
            best_score = s_min
            best_root = r
            best_mode = "Minor"
    prefer_flats = (best_root in _FLAT_MAJOR_KEYS) if best_mode == "Major" else (best_root in _FLAT_MINOR_KEYS)
    return best_root, best_mode, prefer_flats


def _build_chord_templates(include_sevenths: bool) -> list[dict[str, Any]]:
    specs = list(_TRIAD_SPECS)
    if include_sevenths:
        specs.extend(_SEVENTH_SPECS)

    templates: list[dict[str, Any]] = []
    for root in range(12):
        for suffix, intervals, prior in specs:
            vec = np.zeros(12, dtype=np.float64)
            bass_vec = np.zeros(12, dtype=np.float64)
            for idx, iv in enumerate(intervals):
                pc = (root + iv) % 12
                # Weight root & 3rd slightly stronger than 5th/7th
                w = 1.25 if idx == 0 else (1.05 if idx == 1 else 0.90)
                vec[pc] = w
            vec /= np.linalg.norm(vec) + 1e-12
            bass_vec[root] = 1.0
            templates.append(
                {
                    "root": root,
                    "suffix": suffix,
                    "intervals": intervals,
                    "vec": vec,
                    "bass_vec": bass_vec,
                    "prior": prior,
                }
            )
    return templates


def _viterbi_decode(scores: np.ndarray, switch_penalty: float) -> np.ndarray:
    """
    Viterbi decoding over (n_steps, n_states) log-likelihood-like scores
    with a uniform penalty for changing chord state between adjacent grid steps.
    """
    n_steps, n_states = scores.shape
    dp = np.zeros((n_steps, n_states), dtype=np.float64)
    back = np.zeros((n_steps, n_states), dtype=np.int32)
    dp[0] = scores[0]

    for t in range(1, n_steps):
        prev = dp[t - 1]
        best_prev_idx = int(np.argmax(prev))
        best_prev_val = float(prev[best_prev_idx])

        # For each state s: either stay at s (cost 0) or switch from best_prev_idx (cost switch_penalty)
        stay_vals = prev
        switch_val = best_prev_val - switch_penalty
        use_stay = stay_vals >= switch_val
        dp[t] = scores[t] + np.where(use_stay, stay_vals, switch_val)
        back[t] = np.where(use_stay, np.arange(n_states, dtype=np.int32), best_prev_idx)

    path = np.zeros(n_steps, dtype=np.int32)
    path[-1] = int(np.argmax(dp[-1]))
    for t in range(n_steps - 2, -1, -1):
        path[t] = back[t + 1, path[t + 1]]
    return path


def _voice_chord_midi(root_pc: int, intervals: tuple[int, ...]) -> list[int]:
    """Build a clean piano/pad MIDI voicing: bass root (C3..B3) + upper tones around C4..E5."""
    lh = 48 + root_pc  # C3..B3
    rh_notes: list[int] = []
    cursor = max(59, lh + 3)
    for iv in intervals[1:]:
        target_pc = (root_pc + iv) % 12
        m = cursor
        while m % 12 != target_pc:
            m += 1
        rh_notes.append(m)
        cursor = m + 1
    return [lh, *rh_notes]


def detect_chords_to_midi(
    input_path: str | Path,
    output_midi_path: str | Path,
    *,
    bpm_override: float | None = None,
    beat_offset: float | None = None,
    include_sevenths: bool = True,
    grid_resolution: str = "half_bar",  # "bar" | "half_bar" | "beat"
    smoothing: float = 0.35,  # 0.0 (responsive) .. 1.0 (very smooth)
    isolate_harmonic: bool = True,
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    """Detect beat-aligned chords from audio and export a Logic-ready .mid file."""
    inp = Path(input_path)
    out_midi = Path(output_midi_path)

    if progress:
        progress(0.08, f"Loading {inp.name}...")
    y, sr, duration = load_audio_mono(inp, sr=22050)
    if duration < 0.2:
        raise ValueError("Audio file is too short for chord detection.")

    if progress:
        progress(0.20, "Estimating tempo & beat grid...")
    bpm, beat_times = estimate_tempo_and_beats(y, sr, bpm_override=bpm_override, beat_offset=beat_offset)

    if isolate_harmonic:
        if progress:
            progress(0.35, "Isolating harmonic layer for clean pitch chroma...")
        y_harm, _ = librosa.effects.hpss(y, margin=2.0)
    else:
        y_harm = y

    if progress:
        progress(0.55, "Computing full-range and bass-register CQT chroma...")
    hop_length = 512
    chroma_full = librosa.feature.chroma_cqt(
        y=y_harm, sr=sr, hop_length=hop_length, bins_per_octave=36
    )
    # Bass-weighted chroma (C1..B3 = 3 octaves starting at C1 ~ 32.7 Hz)
    cqt_bass = np.abs(
        librosa.cqt(
            y=y_harm,
            sr=sr,
            hop_length=hop_length,
            fmin=librosa.note_to_hz("C1"),
            n_bins=36,
            bins_per_octave=12,
        )
    )
    chroma_bass = np.zeros((12, cqt_bass.shape[1]), dtype=np.float64)
    for b in range(36):
        chroma_bass[b % 12] += cqt_bass[b]

    # Estimate global key for clean enharmonic chord naming
    key_root, key_mode, prefer_flats = _estimate_key(np.mean(chroma_full, axis=1))
    note_names = NOTE_NAMES_FLAT if prefer_flats else NOTE_NAMES_SHARP
    key_label = f"{note_names[key_root]} {key_mode}"

    # Build grid boundaries from beat_times according to grid_resolution
    step_beats = 4 if grid_resolution == "bar" else (2 if grid_resolution == "half_bar" else 1)
    grid_times = list(beat_times)[::step_beats]
    if grid_times and grid_times[0] > 0.15:
        grid_times.insert(0, 0.0)  # music before the first full bar keeps its own step
    if not grid_times:
        grid_times = [0.0]
    if grid_times[-1] < duration - 0.15:
        grid_times.append(duration)
    else:
        grid_times[-1] = duration
    if len(grid_times) < 2:
        grid_times = [0.0, duration]

    n_frames = chroma_full.shape[1]
    grid_frames = np.clip(librosa.time_to_frames(grid_times, sr=sr, hop_length=hop_length), 0, n_frames)

    templates = _build_chord_templates(include_sevenths=include_sevenths)
    tpl_mat = np.stack([t["vec"] for t in templates], axis=0)  # (S, 12)
    bass_mat = np.stack([t["bass_vec"] for t in templates], axis=0)  # (S, 12)
    prior_vec = np.array([t["prior"] for t in templates], dtype=np.float64)

    n_steps = len(grid_times) - 1
    scores = np.zeros((n_steps, len(templates)), dtype=np.float64)
    step_rms = np.zeros(n_steps, dtype=np.float64)

    for i in range(n_steps):
        f0 = int(grid_frames[i])
        f1 = max(f0 + 1, int(grid_frames[i + 1]))
        seg_full = np.mean(chroma_full[:, f0:f1], axis=1)
        seg_bass = np.mean(chroma_bass[:, f0:f1], axis=1)

        s0 = int(grid_times[i] * sr)
        s1 = max(s0 + 1, min(len(y_harm), int(grid_times[i + 1] * sr)))
        step_rms[i] = float(np.sqrt(np.mean(y_harm[s0:s1] ** 2))) if s1 > s0 else 0.0

        norm_f = seg_full / (np.linalg.norm(seg_full) + 1e-12)
        norm_b = seg_bass / (np.linalg.norm(seg_bass) + 1e-12)
        scores[i] = (tpl_mat @ norm_f) + 0.28 * (bass_mat @ norm_b) - prior_vec

    if progress:
        progress(0.75, "Smoothing chord progression (Viterbi decoding)...")

    switch_penalty = max(0.0, min(1.0, float(smoothing))) * 0.45
    path = _viterbi_decode(scores, switch_penalty=switch_penalty)

    rms_peak = float(np.max(step_rms)) if len(step_rms) else 0.0
    silence_thresh = rms_peak * 0.04

    # Merge adjacent identical chords into clean musical spans
    chords_timeline: list[dict[str, Any]] = []
    for i in range(n_steps):
        if step_rms[i] < silence_thresh:
            continue
        tpl = templates[int(path[i])]
        sym = f"{note_names[tpl['root']]}{tpl['suffix']}"
        t_start = float(grid_times[i])
        t_end = float(grid_times[i + 1])
        conf = float(np.clip(scores[i, int(path[i])], 0.0, 1.2))
        if chords_timeline and chords_timeline[-1]["symbol"] == sym and abs(chords_timeline[-1]["end_sec"] - t_start) < 0.08:
            chords_timeline[-1]["end_sec"] = t_end
            chords_timeline[-1]["confidence"] = round(
                0.5 * (chords_timeline[-1]["confidence"] + conf), 3
            )
        else:
            midi_notes = _voice_chord_midi(tpl["root"], tpl["intervals"])
            bar_num = int((t_start * bpm / 60.0 + 1e-6) // 4.0) + 1
            chords_timeline.append(
                {
                    "start_sec": t_start,
                    "end_sec": t_end,
                    "bar": bar_num,
                    "symbol": sym,
                    "root_pc": int(tpl["root"]),
                    "suffix": tpl["suffix"],
                    "midi_notes": midi_notes,
                    "confidence": round(conf, 3),
                }
            )

    if progress:
        progress(0.90, f"Writing {len(chords_timeline)} detected chords to MIDI...")

    notes_out: list[MidiNote] = []
    markers_out: list[MidiMarker] = []
    for ch in chords_timeline:
        markers_out.append(MidiMarker(time_sec=ch["start_sec"], text=ch["symbol"]))
        for pitch in ch["midi_notes"]:
            notes_out.append(
                MidiNote(
                    start_sec=ch["start_sec"],
                    end_sec=max(ch["start_sec"] + 0.08, ch["end_sec"] - 0.02),
                    pitch=pitch,
                    velocity=90,
                    channel=0,
                )
            )

    chord_track = MidiTrackSpec(name="Chords", notes=notes_out, channel=0, program=4)  # GM Electric Piano 1
    write_midi_file(out_midi, bpm=bpm, tracks=[chord_track], markers=markers_out)

    for ch in chords_timeline:
        ch["start_sec"] = round(ch["start_sec"], 3)
        ch["end_sec"] = round(ch["end_sec"], 3)

    if progress:
        progress(1.0, f"Detected {len(chords_timeline)} chords ({key_label} @ {bpm:.1f} BPM)")

    return {
        "ok": True,
        "midi_path": str(out_midi),
        "bpm": round(float(bpm), 2),
        "first_beat_sec": round(float(beat_times[0]), 3),
        "key": key_label,
        "duration_sec": round(duration, 2),
        "chord_count": len(chords_timeline),
        "chords": chords_timeline,
        "track_spec": chord_track,
        "markers": markers_out,
    }
