"""
Multi-Band Drum Detector -> GM Channel 10 MIDI
==============================================
Detects simultaneous drum hits using 3 independent frequency bands so a Kick,
Snare, and Hi-Hat landing on the exact same beat are all captured cleanly:
  - Low band (30–140 Hz)   -> Kick (GM 36)
  - Mid band (180–2800 Hz) -> Snare (GM 38) vs Low/Mid/High Toms (GM 45/47/50)
  - High band (5–16 kHz)   -> Closed Hat (GM 42), Open Hat (GM 46), Crash/Ride (GM 49/51)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np
from scipy import signal

from .audio_io import estimate_tempo_and_beats, grid_shift, load_audio_mono, quantize_time
from .midi_writer import MidiNote, MidiTrackSpec, write_midi_file

ProgressFn = Callable[[float, str], None]

GM_DRUM_MAP: dict[str, tuple[int, str]] = {
    "kick": (36, "Kick"),
    "snare": (38, "Snare"),
    "hihat_closed": (42, "Closed Hi-Hat"),
    "hihat_open": (46, "Open Hi-Hat"),
    "tom_low": (45, "Low Tom"),
    "tom_mid": (47, "Mid Tom"),
    "tom_high": (50, "High Tom"),
    "crash": (49, "Crash"),
    "ride": (51, "Ride"),
}


def _bandpass(y: np.ndarray, sr: int, lo_hz: float, hi_hz: float) -> np.ndarray:
    nyq = 0.5 * sr
    lo = max(1e-4, min(0.98, lo_hz / nyq))
    hi = max(lo + 1e-4, min(0.99, hi_hz / nyq))
    sos = signal.butter(4, [lo, hi], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, y.astype(np.float64)).astype(np.float32)


def _detect_band_onsets(
    y_band: np.ndarray,
    sr: int,
    hop_length: int,
    delta: float,
    min_gap_sec: float,
) -> list[tuple[float, float]]:
    """Return list of (time_sec, normalized_strength) for onsets in a frequency band."""
    # Log-compressed RMS derivative prevents loud crashes/snares from masking softer hi-hats
    rms = librosa.feature.rms(y=y_band, frame_length=1024, hop_length=hop_length)[0].astype(np.float64)
    rms_max = float(np.max(rms)) if len(rms) else 0.0
    if len(rms) < 3 or rms_max < 1e-6:
        return []
    rms_log = np.log1p(12.0 * (rms / rms_max))
    diff = np.maximum(0.0, np.diff(rms_log, prepend=rms_log[0]))
    spec_env = librosa.onset.onset_strength(y=y_band, sr=sr, hop_length=hop_length).astype(np.float64)
    min_len = min(len(diff), len(spec_env))
    diff = diff[:min_len]
    spec_env = spec_env[:min_len]
    d_max = float(np.max(diff))
    s_max = float(np.max(spec_env))
    if d_max < 1e-7 or s_max < 1e-7:
        return []
    env = 0.72 * (diff / d_max) + 0.28 * (spec_env / s_max)
    env /= float(np.max(env)) + 1e-9

    wait_frames = max(1, int(round(min_gap_sec * sr / hop_length)))
    frames = librosa.onset.onset_detect(
        onset_envelope=env,
        sr=sr,
        hop_length=hop_length,
        wait=wait_frames,
        pre_max=2,
        post_max=2,
        pre_avg=3,
        post_avg=3,
        delta=float(delta),
        backtrack=False,
    )
    times = librosa.frames_to_time(frames, sr=sr, hop_length=hop_length)
    band_peak = float(np.max(np.abs(y_band))) + 1e-9
    out: list[tuple[float, float]] = []
    for f_idx, t in zip(frames, times):
        strength = float(env[min(int(f_idx), len(env) - 1)])
        s0 = max(0, int((t - 0.005) * sr))
        s1 = min(len(y_band), int((t + 0.035) * sr))
        local_peak = float(np.max(np.abs(y_band[s0:s1]))) if s1 > s0 else 0.0
        if local_peak / band_peak >= 0.07:
            out.append((float(t), float(np.clip(strength, 0.1, 1.0))))
    return out


def _measure_decay_sec(y_band: np.ndarray, sr: int, onset_sec: float, max_window_sec: float = 0.55) -> float:
    """Estimate single-hit energy decay duration (time from peak until first drop below 22%)."""
    s0 = max(0, int(onset_sec * sr))
    s1 = min(len(y_band), int((onset_sec + max_window_sec) * sr))
    seg = np.abs(y_band[s0:s1])
    if len(seg) < 64:
        return 0.05
    win = max(8, int(0.010 * sr))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env = np.convolve(seg, kernel, mode="same")
    # Locate the attack peak within the first 45ms so a later hit isn't mistaken for this hit's tail
    atk_end = min(len(env), max(16, int(0.045 * sr)))
    pk_idx = int(np.argmax(env[:atk_end]))
    pk = float(env[pk_idx])
    if pk < 1e-7:
        return 0.05
    thresh = pk * 0.22
    tail = env[pk_idx:]
    below = np.where(tail < thresh)[0]
    if len(below) == 0:
        return float(len(tail)) / float(sr)
    return float(pk_idx + int(below[0])) / float(sr)


def detect_drums_to_midi(
    input_path: str | Path,
    output_midi_path: str | Path,
    *,
    bpm_override: float | None = None,
    quantize_subdiv: int = 0,  # 0=off, 2=1/8, 4=1/16
    sensitivity: float = 0.55,  # 0.0 (strict) .. 1.0 (sensitive)
    isolate_percussive: bool = True,
    enabled_pieces: list[str] | None = None,  # ["kick", "snare", "hihat", "toms", "cymbals"]
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    """Detect multi-band drum hits and export a GM Channel 10 .mid file."""
    inp = Path(input_path)
    out_midi = Path(output_midi_path)
    pieces = set(enabled_pieces or ["kick", "snare", "hihat", "toms", "cymbals"])

    if progress:
        progress(0.08, f"Loading {inp.name}...")
    y, sr, duration = load_audio_mono(inp, sr=44100)
    if duration < 0.15:
        raise ValueError("Audio file is too short for drum detection.")

    if progress:
        progress(0.18, "Estimating tempo & beat grid...")
    bpm, beat_times = estimate_tempo_and_beats(y, sr, bpm_override=bpm_override)
    phase0 = float(beat_times[0]) if len(beat_times) else 0.0
    shift = grid_shift(bpm, phase0) if quantize_subdiv > 0 else 0.0

    if isolate_percussive:
        if progress:
            progress(0.32, "Isolating percussive layer (HPSS)...")
        _, y_perc = librosa.effects.hpss(y, margin=2.2)
    else:
        y_perc = y

    if progress:
        progress(0.50, "Running 3-band drum onset & spectral classification...")

    hop_length = 256
    # Map sensitivity (0..1) -> onset delta (0.28 strict .. 0.06 sensitive)
    sens = max(0.0, min(1.0, float(sensitivity)))
    base_delta = 0.28 - sens * 0.22

    y_low = _bandpass(y_perc, sr, 30.0, 140.0)
    y_mid = _bandpass(y_perc, sr, 150.0, 1600.0)
    y_wire = _bandpass(y_perc, sr, 2200.0, 7000.0)
    y_high = _bandpass(y_perc, sr, 7000.0, 17500.0)

    hits: list[dict[str, Any]] = []

    # 1. Low Band -> Kick (GM 36)
    kick_times: list[float] = []
    if "kick" in pieces:
        for t, strength in _detect_band_onsets(y_low, sr, hop_length, delta=base_delta, min_gap_sec=0.075):
            s0 = max(0, int((t - 0.005) * sr))
            s1 = min(len(y_perc), int((t + 0.045) * sr))
            e_low = float(np.sqrt(np.mean(y_low[s0:s1] ** 2))) + 1e-9
            e_wire = float(np.sqrt(np.mean(y_wire[s0:s1] ** 2))) + 1e-9
            # Reject snare-only wideband bleed masquerading as kick
            if e_low < e_wire * 0.45:
                continue
            kick_times.append(t)
            vel = int(np.clip(round(58 + 66 * strength), 45, 127))
            hits.append({"time_sec": t, "piece": "kick", "midi": 36, "velocity": vel})

    # 2. Mid Band -> Snare (GM 38) vs Toms (GM 45/47/50)
    snare_times: list[float] = []
    if "snare" in pieces or "toms" in pieces:
        mid_onsets = _detect_band_onsets(y_mid, sr, hop_length, delta=base_delta * 1.05, min_gap_sec=0.075)
        for t, strength in mid_onsets:
            s0 = max(0, int((t - 0.005) * sr))
            s1 = min(len(y_perc), int((t + 0.060) * sr))
            seg_mid = y_mid[s0:s1]
            seg_wire = y_wire[s0:s1]
            seg_low = y_low[s0:s1]

            e_mid = float(np.sqrt(np.mean(seg_mid**2))) + 1e-9
            e_wire = float(np.sqrt(np.mean(seg_wire**2))) + 1e-9
            e_low = float(np.sqrt(np.mean(seg_low**2))) + 1e-9

            # Skip pure kick bleed if kick hit simultaneously and snare-wire energy is negligible
            near_kick = any(abs(t - kt) < 0.025 for kt in kick_times)
            wire_ratio = e_wire / e_mid
            if near_kick and wire_ratio < 0.22 and e_low > e_mid * 1.15:
                continue

            # Distinguish Snare (broadband snare-wire snap) vs Tom (tonal mid resonance, low wire)
            if wire_ratio >= 0.28:
                if "snare" in pieces:
                    snare_times.append(t)
                    vel = int(np.clip(round(56 + 68 * strength), 42, 127))
                    hits.append({"time_sec": t, "piece": "snare", "midi": 38, "velocity": vel})
            elif "toms" in pieces:
                # Estimate dominant tom fundamental via FFT peak in 85..360 Hz
                seg_raw = y_perc[s0 : min(len(y_perc), s0 + 2048)]
                spec = np.abs(np.fft.rfft(seg_raw * np.hanning(len(seg_raw))))
                freqs = np.fft.rfftfreq(len(seg_raw), d=1.0 / sr)
                mask = (freqs >= 85.0) & (freqs <= 360.0)
                dom_hz = float(freqs[mask][int(np.argmax(spec[mask]))]) if np.any(mask) else 150.0
                if dom_hz < 130.0:
                    piece_key, gm_note = "tom_low", 45
                elif dom_hz < 195.0:
                    piece_key, gm_note = "tom_mid", 47
                else:
                    piece_key, gm_note = "tom_high", 50
                vel = int(np.clip(round(54 + 66 * strength), 40, 125))
                hits.append({"time_sec": t, "piece": piece_key, "midi": gm_note, "velocity": vel})

    # 3. High Band -> Closed Hat (42), Open Hat (46), Crash (49) / Ride (51)
    if "hihat" in pieces or "cymbals" in pieces:
        hi_onsets = _detect_band_onsets(y_high, sr, hop_length, delta=base_delta * 0.95, min_gap_sec=0.055)
        for t, strength in hi_onsets:
            # Skip snare-wire splash unless high-band energy is strong relative to snare
            near_snare = any(abs(t - st) < 0.020 for st in snare_times)
            if near_snare and strength < 0.35:
                continue

            decay = _measure_decay_sec(y_high, sr, t, max_window_sec=0.55)
            vel = int(np.clip(round(48 + 72 * strength), 35, 124))
            if decay >= 0.34 and "cymbals" in pieces:
                piece_key = "crash" if strength >= 0.58 else "ride"
                gm_note = 49 if piece_key == "crash" else 51
                hits.append({"time_sec": t, "piece": piece_key, "midi": gm_note, "velocity": vel})
            elif "hihat" in pieces:
                if decay >= 0.13:
                    hits.append({"time_sec": t, "piece": "hihat_open", "midi": 46, "velocity": vel})
                else:
                    hits.append({"time_sec": t, "piece": "hihat_closed", "midi": 42, "velocity": vel})

    if progress:
        progress(0.84, f"Quantizing & writing {len(hits)} drum hits to GM Ch 10 MIDI...")

    hits.sort(key=lambda h: (h["time_sec"], h["midi"]))

    counts: dict[str, int] = {}
    midi_notes: list[MidiNote] = []
    hits_clean: list[dict[str, Any]] = []
    for h in hits:
        t_q = quantize_time(h["time_sec"], bpm, quantize_subdiv, phase_sec=phase0) + shift if quantize_subdiv > 0 else h["time_sec"]
        piece_key = h["piece"]
        counts[piece_key] = counts.get(piece_key, 0) + 1
        note_dur = 0.25 if piece_key in ("crash", "ride", "hihat_open") else 0.10
        midi_notes.append(
            MidiNote(
                start_sec=t_q,
                end_sec=t_q + note_dur,
                pitch=h["midi"],
                velocity=h["velocity"],
                channel=9,  # GM Drum Channel 10 (0-based 9)
            )
        )
        hits_clean.append(
            {
                "time_sec": round(t_q, 3),
                "piece": piece_key,
                "label": GM_DRUM_MAP[piece_key][1],
                "midi": h["midi"],
                "velocity": h["velocity"],
            }
        )

    drum_track = MidiTrackSpec(name="Drums", notes=midi_notes, channel=9, program=None)
    write_midi_file(out_midi, bpm=bpm, tracks=[drum_track])

    summary_rows = [
        {"piece": k, "label": GM_DRUM_MAP[k][1], "midi": GM_DRUM_MAP[k][0], "count": counts[k]}
        for k in GM_DRUM_MAP
        if counts.get(k, 0) > 0
    ]

    if progress:
        progress(1.0, f"Detected {len(hits_clean)} drum hits across {len(summary_rows)} kit pieces")

    return {
        "ok": True,
        "midi_path": str(out_midi),
        "bpm": round(float(bpm), 2),
        "grid_shift_sec": round(shift, 3),
        "duration_sec": round(duration, 2),
        "hit_count": len(hits_clean),
        "summary": summary_rows,
        "hits": hits_clean[:300],
        "track_spec": drum_track,
    }
