"""
Melody & Bass Pitch Detector -> Tempo-Synced MIDI
=================================================
Uses probabilistic YIN (librosa.pyin) + onset-assisted note re-articulation,
median pitch stabilization, instrument range presets, and optional grid
quantization to export clean monophonic Melody or Bass MIDI tracks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np

from .audio_io import estimate_tempo_and_beats, grid_shift, load_audio_mono, quantize_time
from .midi_writer import MidiNote, MidiTrackSpec, write_midi_file

ProgressFn = Callable[[float, str], None]

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

RANGE_PRESETS: dict[str, dict[str, Any]] = {
    "bass": {"label": "4-String Bass (E1 – G4)", "fmin": "E1", "fmax": "G4", "program": 33, "channel": 2, "track_name": "Bass", "is_bass": True},
    "bass4": {"label": "4-String Bass (E1 – G4)", "fmin": "E1", "fmax": "G4", "program": 33, "channel": 2, "track_name": "Bass", "is_bass": True},
    "bass5": {"label": "5-String Bass (B0 – G4)", "fmin": "B0", "fmax": "G4", "program": 33, "channel": 2, "track_name": "Bass", "is_bass": True},
    "bass_sub": {"label": "Synth / Sub Bass (C1 – C4)", "fmin": "C1", "fmax": "C4", "program": 38, "channel": 2, "track_name": "Bass", "is_bass": True},
    "lead": {"label": "Sax / Vocals / Lead (C3 – C6)", "fmin": "C3", "fmax": "C6", "program": 66, "channel": 1, "track_name": "Melody", "is_bass": False},
    "guitar": {"label": "Guitar (E2 – E6)", "fmin": "E2", "fmax": "E6", "program": 27, "channel": 1, "track_name": "Guitar", "is_bass": False},
    "keys": {"label": "Keys / Upper Melody (C3 – C7)", "fmin": "C3", "fmax": "C7", "program": 4, "channel": 1, "track_name": "Melody", "is_bass": False},
    "full": {"label": "Full Range (E2 – C7)", "fmin": "E2", "fmax": "C7", "program": 0, "channel": 1, "track_name": "Melody", "is_bass": False},
}


def _midi_to_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{(midi // 12) - 1}"


def detect_melody_to_midi(
    input_path: str | Path,
    output_midi_path: str | Path,
    *,
    range_preset: str = "lead",  # "bass" | "guitar" | "lead" | "full"
    bpm_override: float | None = None,
    quantize_subdiv: int = 0,  # 0=off, 2=1/8, 4=1/16
    min_note_ms: int = 80,
    confidence_threshold: float = 0.35,
    isolate_harmonic: bool = False,
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    """Extract monophonic melody or bassline notes from audio and write a .mid file."""
    inp = Path(input_path)
    out_midi = Path(output_midi_path)
    preset = RANGE_PRESETS.get(range_preset, RANGE_PRESETS["lead"])

    if progress:
        progress(0.08, f"Loading {inp.name}...")
    y, sr, duration = load_audio_mono(inp, sr=22050)
    if duration < 0.15:
        raise ValueError("Audio file is too short for melody detection.")

    if progress:
        progress(0.18, "Estimating tempo & beat phase...")
    bpm, beat_times = estimate_tempo_and_beats(y, sr, bpm_override=bpm_override)
    phase0 = float(beat_times[0]) if len(beat_times) else 0.0
    shift = grid_shift(bpm, phase0) if quantize_subdiv > 0 else 0.0

    if isolate_harmonic:
        if progress:
            progress(0.30, "Isolating harmonic layer...")
        y_work, _ = librosa.effects.hpss(y, margin=2.0)
        if preset.get("is_bass"):
            from scipy import signal as _sig

            sos = _sig.butter(4, min(0.95, 240.0 / (0.5 * sr)), btype="lowpass", output="sos")
            y_work = _sig.sosfiltfilt(sos, y_work.astype(np.float64)).astype(np.float32)
    else:
        y_work = y

    hop_length = 256
    frame_length = 4096 if preset.get("is_bass") else 2048
    if progress:
        progress(0.45, f"Tracking pitch ({preset['label']}) via pYIN...")

    f0, voiced_flag, voiced_prob = librosa.pyin(
        y_work,
        fmin=librosa.note_to_hz(preset["fmin"]),
        fmax=librosa.note_to_hz(preset["fmax"]),
        sr=sr,
        frame_length=frame_length,
        hop_length=hop_length,
    )

    if progress:
        progress(0.74, "Segmenting & stabilizing notes...")

    frame_times = librosa.frames_to_time(np.arange(len(f0)), sr=sr, hop_length=hop_length)
    rms = librosa.feature.rms(y=y_work, frame_length=frame_length, hop_length=hop_length)[0]
    rms_peak = float(np.max(rms)) if len(rms) else 1.0
    rms_gate = rms_peak * 0.045

    # Detect onsets so repeated same-pitch notes re-articulate cleanly
    onset_frames = set(
        int(x)
        for x in librosa.onset.onset_detect(
            y=y_work, sr=sr, hop_length=hop_length, backtrack=False, delta=0.12
        )
    )

    # Convert valid pitch frames to quantized semitone numbers (-1 = unvoiced/silent)
    n_frames = len(f0)
    midi_frames = np.full(n_frames, -1, dtype=np.int32)
    for i in range(n_frames):
        if (
            bool(voiced_flag[i])
            and np.isfinite(f0[i])
            and f0[i] > 0
            and float(voiced_prob[i]) >= float(confidence_threshold)
            and (i < len(rms) and float(rms[i]) >= rms_gate)
        ):
            midi_frames[i] = int(np.clip(round(librosa.hz_to_midi(float(f0[i]))), 21, 108))

    # Median smooth tiny 1-frame pitch glitches while preserving silence (-1)
    smoothed = midi_frames.copy()
    for i in range(1, n_frames - 1):
        if midi_frames[i - 1] >= 0 and midi_frames[i - 1] == midi_frames[i + 1] and midi_frames[i] != midi_frames[i - 1]:
            smoothed[i] = midi_frames[i - 1]

    min_dur_sec = max(0.03, float(min_note_ms) / 1000.0)
    raw_notes: list[dict[str, Any]] = []

    seg_start = -1
    seg_pitches: list[int] = []

    def _flush_segment(end_idx: int) -> None:
        nonlocal seg_start, seg_pitches
        if seg_start < 0 or not seg_pitches:
            seg_start = -1
            seg_pitches = []
            return
        t0 = float(frame_times[seg_start])
        t1 = float(frame_times[min(end_idx, n_frames - 1)]) + (hop_length / float(sr))
        if t1 - t0 >= min_dur_sec:
            pitch = int(round(float(np.median(seg_pitches))))
            seg_rms = float(np.mean(rms[seg_start : min(end_idx + 1, len(rms))]))
            vel = int(np.clip(round(45 + 78 * (seg_rms / (rms_peak + 1e-8))), 35, 124))
            q_start = quantize_time(t0, bpm, quantize_subdiv, phase_sec=phase0) + shift if quantize_subdiv > 0 else t0
            q_end = quantize_time(t1, bpm, quantize_subdiv, phase_sec=phase0) + shift if quantize_subdiv > 0 else t1
            if q_end <= q_start:
                step = (60.0 / bpm) / float(max(1, quantize_subdiv or 4))
                q_end = q_start + max(min_dur_sec, step)
            raw_notes.append(
                {
                    "start_sec": q_start,
                    "end_sec": q_end,
                    "midi": pitch,
                    "note_name": _midi_to_name(pitch),
                    "velocity": vel,
                }
            )
        seg_start = -1
        seg_pitches = []

    for i in range(n_frames):
        p = int(smoothed[i])
        if p < 0:
            _flush_segment(i)
            continue
        if seg_start < 0:
            seg_start = i
            seg_pitches = [p]
            continue
        # Split on pitch change OR strong re-articulation onset after >= min_dur_sec
        elapsed = float(frame_times[i] - frame_times[seg_start])
        cur_med = int(round(float(np.median(seg_pitches))))
        if p != cur_med or (i in onset_frames and elapsed >= max(0.09, min_dur_sec)):
            _flush_segment(i)
            seg_start = i
            seg_pitches = [p]
        else:
            seg_pitches.append(p)
    _flush_segment(n_frames - 1)

    if progress:
        progress(0.90, f"Writing {len(raw_notes)} notes to MIDI...")

    midi_ch = int(preset.get("channel", 1))
    midi_notes = [
        MidiNote(
            start_sec=n["start_sec"],
            end_sec=n["end_sec"],
            pitch=n["midi"],
            velocity=n["velocity"],
            channel=midi_ch,
        )
        for n in raw_notes
    ]
    track_spec = MidiTrackSpec(
        name=preset["track_name"],
        notes=midi_notes,
        channel=midi_ch,
        program=preset["program"],
    )
    write_midi_file(out_midi, bpm=bpm, tracks=[track_spec])

    pitch_min = _midi_to_name(min(n["midi"] for n in raw_notes)) if raw_notes else "-"
    pitch_max = _midi_to_name(max(n["midi"] for n in raw_notes)) if raw_notes else "-"

    if progress:
        progress(1.0, f"Extracted {len(raw_notes)} {preset['track_name']} notes ({pitch_min}–{pitch_max})")

    return {
        "ok": True,
        "midi_path": str(out_midi),
        "bpm": round(float(bpm), 2),
        "grid_shift_sec": round(shift, 3),
        "duration_sec": round(duration, 2),
        "range_preset": range_preset,
        "track_name": preset["track_name"],
        "note_count": len(raw_notes),
        "pitch_range": f"{pitch_min} – {pitch_max}" if raw_notes else "None",
        "notes": [
            {**n, "start_sec": round(n["start_sec"], 3), "end_sec": round(n["end_sec"], 3)}
            for n in raw_notes[:300]
        ],
        "track_spec": track_spec,
    }
