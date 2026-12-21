"""Audio loading and beat-grid helpers for audio_to_midi."""

from __future__ import annotations

from pathlib import Path
from typing import Tuple

import librosa
import numpy as np

from stellar_common import detect_exact_bpm, read_audio_file


def load_audio_mono(path: str | Path, sr: int = 22050) -> Tuple[np.ndarray, int, float]:
    """Load audio as float32 mono at target sample rate, returning (y, sr, duration_sec)."""
    data, orig_sr = read_audio_file(path)
    y = np.mean(data, axis=1, dtype=np.float32)
    if orig_sr != sr:
        y = librosa.resample(y, orig_sr=orig_sr, target_sr=sr).astype(np.float32)
    duration = float(len(y)) / float(sr) if len(y) else 0.0
    return y, int(sr), duration


def load_audio_stereo_native(path: str | Path) -> Tuple[np.ndarray, int]:
    """Load audio preserving original sample rate and channels as shape (samples, channels) float32."""
    return read_audio_file(path)


def _estimate_beat_phase(y: np.ndarray, sr: int, bpm: float) -> float:
    """
    Seconds from the start of the audio to its first beat, for a steady tempo.
    Returns exactly 0.0 when the recording starts on the beat (a bounce from bar 1),
    so small detection errors don't push everything slightly off the grid.
    """
    hop = 128
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    period = 60.0 / bpm
    n_beats = int(len(y) / sr / period)
    if n_beats < 2 or float(np.max(env)) <= 1e-9:
        return 0.0
    phases = np.arange(0.0, period, hop / sr)
    # beats x phases: the onset strength found by a beat grid starting at each phase
    times = np.arange(n_beats)[:, None] * period + phases[None, :]
    frames = np.minimum(np.round(times * sr / hop).astype(int), len(env) - 1)
    scores = env[frames].mean(axis=0)

    distance_from_zero = np.minimum(phases, period - phases)
    near_zero = distance_from_zero <= 0.035
    if float(scores[near_zero].max()) >= 0.7 * float(scores.max()):
        return 0.0
    return float(phases[int(np.argmax(scores))])


def estimate_tempo_and_beats(
    y: np.ndarray,
    sr: int,
    bpm_override: float | None = None,
    beat_offset: float | None = None,
) -> Tuple[float, np.ndarray]:
    """
    Estimate BPM and beat timestamps (seconds).
    A `bpm_override` (>0) is used as given, and `beat_offset` places the first beat
    when it is already known, e.g. measured on the full mix instead of one stem.
    Songs whose tempo changes get individually tracked beats instead of a steady grid.
    """
    duration = len(y) / float(sr) if len(y) else 0.0
    if duration <= 0.1:
        return float(bpm_override or 120.0), np.array([0.0], dtype=np.float64)

    if bpm_override is not None and bpm_override > 0:
        bpm = max(30.0, min(300.0, float(bpm_override)))
    else:
        info = detect_exact_bpm(y, sr=sr)
        bpm = float(info["bpm"])
        if info["tempo_change_detected"]:
            _, beat_frames = librosa.beat.beat_track(y=y, sr=sr, start_bpm=bpm)
            if len(beat_frames) >= 2:
                return bpm, librosa.frames_to_time(beat_frames, sr=sr).astype(np.float64)

    phase = _estimate_beat_phase(y, sr, bpm) if beat_offset is None else float(beat_offset)
    return bpm, np.arange(phase, duration + 1e-6, 60.0 / bpm, dtype=np.float64)


def detect_tempo(path: str | Path, bpm_override: float | None = None) -> Tuple[float, float]:
    """Return (bpm, seconds to the first beat) for an audio file."""
    y, sr, _duration = load_audio_mono(path)
    bpm, beats = estimate_tempo_and_beats(y, sr, bpm_override=bpm_override)
    return bpm, float(beats[0])


def grid_shift(bpm: float, phase_sec: float) -> float:
    """
    Seconds to add to quantized notes so the song's beats land on a DAW's beat lines.
    Zero when the recording starts on the beat; otherwise the audio needs the same nudge.
    """
    return (60.0 / bpm) - phase_sec if phase_sec > 0 else 0.0


def quantize_time(sec: float, bpm: float, grid_subdivision: int, phase_sec: float = 0.0) -> float:
    """
    Quantize a timestamp in seconds to a rhythmic subdivision of a beat.
    grid_subdivision: 0=off, 2=eighth notes, 4=sixteenth notes, 1=quarter notes.
    """
    if grid_subdivision <= 0 or bpm <= 0:
        return max(0.0, float(sec))
    step = (60.0 / float(bpm)) / float(grid_subdivision)
    snapped = phase_sec + round((sec - phase_sec) / step) * step
    return max(0.0, float(snapped))
