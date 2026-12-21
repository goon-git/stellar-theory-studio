"""
Sample Pack Engine (Stem Loops, Pitch-Labeled One-Notes, Chord Stabs & Playable Drum Kits)
==========================================================================================
Extracts DAW-ready loops, pitch-tagged melodic one-notes, chord stabs, and velocity-layered
GM drum kits from single songs or an entire catalog.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import soundfile as sf
from scipy import signal

from stellar_common import (
    align_beat_grid,
    detect_exact_bpm,
    detect_key,
    find_zero_crossing,
    sanitize_filename,
)

from .drum_kit import (
    DrumHitCandidate,
    _cluster_velocity_and_rr,
    _resample_if_needed,
    export_drum_kit_bundle,
    extract_drum_hits_from_song,
)

_NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


@dataclass
class SampleCandidate:
    id: str
    song_name: str
    category: str  # "drum_break" | "melodic_loop" | "chord_loop" | "bass_loop" | "one_note" | "chord_stab"
    instrument: str  # e.g. "Drums", "Bass", "Guitar", "Keys", "Violin"
    label: str  # Human summary e.g. "4-bar Loop (Bars 8-12)" or "One-Note A4"
    bpm: float
    key: str
    start_sec: float
    duration_sec: float
    bars: Optional[int] = None
    pitch_note: Optional[str] = None
    pitch_confidence: float = 0.0
    score: float = 0.0
    audio: Optional[np.ndarray] = None
    sr: int = 44100

    def to_meta_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("audio", None)
        return d


def _pretty_instrument_name(stem_path: str, role: str) -> str:
    """Derive a clean instrument label (e.g. 'Violin', 'Sax', 'Guitar', 'Keys', 'Drums')."""
    low = Path(stem_path).stem.lower()
    for token, pretty in (
        ("violin", "Violin"),
        ("sax", "Sax"),
        ("trumpet", "Trumpet"),
        ("flute", "Flute"),
        ("horn", "Horns"),
        ("cello", "Cello"),
        ("rhodes", "Rhodes"),
        ("organ", "Organ"),
        ("piano", "Piano"),
        ("synth", "Synth"),
        ("gtr", "Guitar"),
        ("guitar", "Guitar"),
        ("bass", "Bass"),
        ("key", "Keys"),
        ("drum", "Drums"),
    ):
        if token in low:
            return pretty
    return role.capitalize()


def _estimate_pitch_yin(mono: np.ndarray, sr: int, fmin: float = 45.0, fmax: float = 1100.0) -> tuple[Optional[str], Optional[int], float]:
    """
    Fast autocorrelation/YIN-style pitch estimator for monophonic note segments.
    Returns (note_name_with_octave, midi_number, confidence 0..1).
    """
    n = len(mono)
    if n < int(0.08 * sr):
        return None, None, 0.0

    # Analyze steady body (skip first 20ms attack transient)
    start = min(int(0.02 * sr), n // 4)
    seg = mono[start : min(n, start + int(0.28 * sr))].astype(np.float64)
    seg -= np.mean(seg)
    energy = float(np.sum(seg * seg))
    if energy < 1e-8:
        return None, None, 0.0

    # FFT-accelerated difference function d(tau)
    m = len(seg)
    n_fft = 1 << (2 * m - 1).bit_length()
    F = np.fft.rfft(seg, n=n_fft)
    acf = np.fft.irfft(F * np.conj(F), n=n_fft)[:m]

    tau_min = max(2, int(sr / fmax))
    tau_max = min(m // 2, int(sr / fmin))
    if tau_max <= tau_min + 2:
        return None, None, 0.0

    # Cumulative squared energy terms for YIN difference function
    sq = seg * seg
    cs = np.concatenate(([0.0], np.cumsum(sq)))
    taus = np.arange(tau_min, tau_max)
    # d(tau) = sum_{j=0}^{W-1} (x[j] - x[j+tau])^2 over W = m - tau_max
    w = m - tau_max
    if w < 32:
        return None, None, 0.0

    # Compute exact autocorrelation over window w
    seg_w = seg[:w]
    Fw = np.fft.rfft(seg_w, n=n_fft)
    Fx = np.fft.rfft(seg, n=n_fft)
    # Cross-correlation sum_{j=0}^{w-1} x[j] * x[j+tau]
    xcorr = np.fft.irfft(np.conj(Fw) * Fx, n=n_fft)[:tau_max]
    e0 = cs[w]
    e_tau = cs[taus + w] - cs[taus]
    diff = np.maximum(0.0, e0 + e_tau - 2.0 * xcorr[taus])

    # Cumulative mean normalized difference (CMND)
    cmnd = np.ones_like(diff)
    running = np.cumsum(diff)
    idx = np.arange(1, len(diff) + 1, dtype=np.float64)
    cmnd = np.where(running > 1e-12, diff * idx / running, 1.0)

    # First local minimum below 0.28, or global minimum
    below = np.flatnonzero(cmnd < 0.28)
    if len(below) > 0:
        best_i = int(below[0])
        while best_i + 1 < len(cmnd) and cmnd[best_i + 1] < cmnd[best_i]:
            best_i += 1
    else:
        best_i = int(np.argmin(cmnd))

    min_val = float(cmnd[best_i])
    conf = float(np.clip(1.0 - min_val, 0.0, 1.0))
    tau = float(taus[best_i])

    # Parabolic interpolation around best_i for sub-sample frequency accuracy
    if 0 < best_i < len(cmnd) - 1:
        y0, y1, y2 = cmnd[best_i - 1], cmnd[best_i], cmnd[best_i + 1]
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-12:
            tau += 0.5 * (y0 - y2) / denom

    freq = sr / max(1.0, tau)
    if freq < fmin or freq > fmax:
        return None, None, 0.0

    midi_f = 69.0 + 12.0 * math.log2(freq / 440.0)
    midi_int = int(round(midi_f))
    cents_off = abs(midi_f - midi_int) * 100.0
    if cents_off > 45.0:
        conf *= 0.7

    octave = (midi_int // 12) - 1
    note_str = f"{_NOTE_NAMES[midi_int % 12]}{octave}"
    return note_str, midi_int, round(conf, 3)


def _window_signature(mono: np.ndarray, sr: int) -> np.ndarray:
    """Compact 20-dim spectral + rhythmic signature for loop deduplication."""
    if len(mono) < 256:
        return np.zeros(20, dtype=np.float64)
    n_fft = min(4096, len(mono))
    starts = np.linspace(0, max(0, len(mono) - n_fft), 4, dtype=int)
    win = np.hanning(n_fft)
    spec = np.mean([np.abs(np.fft.rfft(mono[s : s + n_fft] * win)) for s in starts], axis=0)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    # 12 chroma + 8 energy envelope bins
    vec = np.zeros(20, dtype=np.float64)
    valid = (freqs >= 65.41) & (freqs <= 2093.0)
    pcs = np.round(69.0 + 12.0 * np.log2(freqs[valid] / 440.0)).astype(int) % 12
    for pc, mag in zip(pcs, spec[valid]):
        vec[pc] += float(mag)
    chunks = np.array_split(mono, 8)
    for idx, ch in enumerate(chunks):
        vec[12 + idx] = float(np.sqrt(np.mean(ch * ch) + 1e-12))
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-12 else vec


def extract_stem_loops(
    *,
    song_name: str,
    stem_path: str,
    role: str,
    bpm: float,
    key: str,
    bar_times: np.ndarray,
    loop_bars: int = 4,
    max_loops: int = 3,
    target_sr: int = 44100,
) -> list[SampleCandidate]:
    """Extract top distinct, grid-aligned short loops (2/4/8 bars) from a single stem."""
    audio, sr = sf.read(stem_path, dtype="float32", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    mono = audio.mean(axis=1)
    duration = len(mono) / float(sr)
    instrument = _pretty_instrument_name(stem_path, role)

    if len(bar_times) < loop_bars + 1:
        return []

    bar_sec = 60.0 / float(bpm) * 4.0
    exact_len = int(round(loop_bars * bar_sec * sr))
    if exact_len < int(sr * 0.5):
        return []

    # Step in half-loop increments (minimum 2 bars) to find strong musical phrases
    step_bars = max(2, loop_bars // 2)
    raw_cands: list[tuple[float, int, np.ndarray, np.ndarray]] = []  # (score, start_bar, sig, seg)

    # Global active RMS reference
    overall_rms = float(np.sqrt(np.mean(mono * mono) + 1e-12))
    if overall_rms < 1e-4:
        return []

    max_start_bar = len(bar_times) - loop_bars - 1
    for sb in range(0, max(1, max_start_bar), step_bars):
        start_sec = float(bar_times[sb])
        if start_sec + loop_bars * bar_sec > duration - 0.05:
            break
        s0 = max(0, int(round(start_sec * sr)) - int(0.002 * sr))
        s1 = s0 + exact_len
        if s1 > audio.shape[0]:
            break
        seg_mono = mono[s0:s1]
        rms = float(np.sqrt(np.mean(seg_mono * seg_mono) + 1e-12))
        # Skip silent or near-empty stem regions (e.g. violin only enters in chorus)
        if rms < overall_rms * 0.35:
            continue

        # Check active coverage across sub-bars so half-empty phrases score lower
        sub_rms = [float(np.sqrt(np.mean(ch * ch) + 1e-12)) for ch in np.array_split(seg_mono, loop_bars)]
        active_frac = sum(1 for r in sub_rms if r >= rms * 0.25) / float(loop_bars)
        if active_frac < 0.65:
            continue

        # Subtle onset activity (prefers interesting phrases over flat drones)
        hop = max(128, int(round(sr * 0.01)))
        n_f = len(seg_mono) // hop
        env = np.sqrt(np.mean(seg_mono[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)
        flux = float(np.mean(np.maximum(0.0, np.diff(env, prepend=env[0])))) / (rms + 1e-9)

        score = 0.55 * (rms / (overall_rms * 2.0 + 1e-9)) + 0.30 * active_frac + 0.15 * min(1.0, flux * 2.5)
        sig = _window_signature(seg_mono, sr)
        raw_cands.append((score, sb, sig, audio[s0:s1].copy()))

    raw_cands.sort(key=lambda x: x[0], reverse=True)

    cat_map = {
        "drums": "drum_break",
        "bass": "bass_loop",
        "lead": "melodic_loop",
        "guitar": "chord_loop",
        "keys": "chord_loop",
    }
    category = cat_map.get(role, "melodic_loop")

    chosen: list[SampleCandidate] = []
    chosen_sigs: list[np.ndarray] = []
    chosen_starts: list[int] = []

    for score, sb, sig, seg in raw_cands:
        # Skip overlapping windows or near-identical repeated bars
        if any(abs(sb - prev_sb) < loop_bars for prev_sb in chosen_starts):
            continue
        if any(float(np.dot(sig, ps)) > 0.94 for ps in chosen_sigs):
            continue

        # Clean 3ms micro-fade at loop edges so DAW grid loops never click
        edge = min(int(round(0.003 * sr)), seg.shape[0] // 16)
        if edge > 2:
            ramp = np.linspace(0.0, 1.0, edge, dtype=np.float32)[:, None]
            seg[:edge] *= ramp
            seg[-edge:] *= ramp[::-1]

        out_sr = sr
        if target_sr and sr != target_sr:
            seg = _resample_if_needed(seg, sr, target_sr)
            out_sr = target_sr

        chosen_sigs.append(sig)
        chosen_starts.append(sb)
        idx = len(chosen) + 1
        chosen.append(
            SampleCandidate(
                id=f"loop_{sanitize_filename(song_name)}_{sanitize_filename(instrument)}_{loop_bars}b_{idx:02d}",
                song_name=song_name,
                category=category,
                instrument=instrument,
                label=f"{instrument} {loop_bars}-Bar Loop (Bars {sb}–{sb + loop_bars})",
                bpm=round(float(bpm), 2),
                key=key,
                start_sec=round(float(bar_times[sb]), 3),
                duration_sec=round(seg.shape[0] / float(out_sr), 3),
                bars=loop_bars,
                score=round(float(score), 3),
                audio=seg.astype(np.float32),
                sr=out_sr,
            )
        )
        if len(chosen) >= max_loops:
            break

    return chosen


def extract_one_notes_and_stabs(
    *,
    song_name: str,
    stem_path: str,
    role: str,
    bpm: float,
    key: str,
    max_notes: int = 8,
    target_sr: int = 44100,
) -> list[SampleCandidate]:
    """
    Extract isolated, pitch-labeled One-Notes (Lead, Bass, Guitar, Keys) and Chord Stabs
    from a melodic/harmonic stem.
    """
    if role == "drums":
        return []
    audio, sr = sf.read(stem_path, dtype="float32", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    mono = audio.mean(axis=1)
    instrument = _pretty_instrument_name(stem_path, role)

    if len(mono) < sr:
        return []

    # Onset detection via 10ms RMS rise
    hop = max(128, int(round(sr * 0.01)))
    n_f = len(mono) // hop
    if n_f < 16:
        return []
    env = np.sqrt(np.mean(mono[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)
    max_env = float(np.max(env))
    if max_env < 1e-4:
        return []
    rise = np.maximum(0.0, np.diff(env, prepend=0.0))
    peaks, _ = signal.find_peaks(
        rise,
        distance=max(1, int(round(0.28 * sr / hop))),
        height=max_env * 0.08,
        prominence=max_env * 0.05,
    )
    if len(peaks) == 0:
        return []

    fmin = 41.0 if role == "bass" else 75.0
    fmax = 350.0 if role == "bass" else 1150.0

    # Keep the best candidate per distinct pitch (for One-Notes) + top Chord Stabs for Keys/Guitar
    best_by_pitch: dict[str, SampleCandidate] = {}
    stabs: list[SampleCandidate] = []

    for i, pk_f in enumerate(peaks):
        onset_idx = max(0, int(pk_f * hop) - int(0.005 * sr))
        onset_idx = find_zero_crossing(audio, onset_idx, search_radius=48)
        next_idx = int(peaks[i + 1] * hop) - int(0.015 * sr) if i + 1 < len(peaks) else len(mono)
        max_end = min(len(mono), onset_idx + int(1.6 * sr), next_idx)
        seg = audio[onset_idx:max_end].copy()
        dur_s = seg.shape[0] / float(sr)
        if dur_s < 0.22:
            continue

        seg_mono = seg.mean(axis=1)
        rms = float(np.sqrt(np.mean(seg_mono * seg_mono) + 1e-12))
        if rms < max_env * 0.12:
            continue

        # Smooth 4ms attack + 35ms release fade
        fi = min(int(0.004 * sr), seg.shape[0] // 8)
        fo = min(int(0.035 * sr), seg.shape[0] // 4)
        if fi > 2:
            seg[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
        if fo > 4:
            curve = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, fo, dtype=np.float32)) ** 2
            seg[-fo:] *= curve[:, None]

        note_str, _midi_n, conf = _estimate_pitch_yin(seg_mono, sr, fmin=fmin, fmax=fmax)

        out_sr = sr
        out_seg = seg
        if target_sr and sr != target_sr:
            out_seg = _resample_if_needed(seg, sr, target_sr)
            out_sr = target_sr

        if note_str and conf >= 0.72:
            cand = SampleCandidate(
                id=f"note_{sanitize_filename(song_name)}_{sanitize_filename(instrument)}_{note_str}_{i + 1:03d}",
                song_name=song_name,
                category="one_note",
                instrument=instrument,
                label=f"{instrument} One-Note {note_str} ({dur_s:.2f}s)",
                bpm=round(float(bpm), 2),
                key=key,
                start_sec=round(onset_idx / float(sr), 3),
                duration_sec=round(out_seg.shape[0] / float(out_sr), 3),
                pitch_note=note_str,
                pitch_confidence=conf,
                score=round(conf * (0.6 + 0.4 * min(1.0, dur_s / 0.8)), 3),
                audio=out_seg.astype(np.float32),
                sr=out_sr,
            )
            prev = best_by_pitch.get(note_str)
            if prev is None or cand.score > prev.score:
                best_by_pitch[note_str] = cand
        elif role in ("keys", "guitar") and dur_s >= 0.25:
            stabs.append(
                SampleCandidate(
                    id=f"stab_{sanitize_filename(song_name)}_{sanitize_filename(instrument)}_{i + 1:03d}",
                    song_name=song_name,
                    category="chord_stab",
                    instrument=instrument,
                    label=f"{instrument} Chord Stab ({dur_s:.2f}s)",
                    bpm=round(float(bpm), 2),
                    key=key,
                    start_sec=round(onset_idx / float(sr), 3),
                    duration_sec=round(out_seg.shape[0] / float(out_sr), 3),
                    pitch_confidence=conf,
                    score=round(float(rms / (max_env + 1e-9)), 3),
                    audio=out_seg.astype(np.float32),
                    sr=out_sr,
                )
            )

    notes_sorted = sorted(best_by_pitch.values(), key=lambda c: c.score, reverse=True)[:max_notes]
    stabs_sorted = sorted(stabs, key=lambda c: c.score, reverse=True)[: max(2, max_notes // 2)]
    return notes_sorted + stabs_sorted


def scan_song_sample_candidates(
    *,
    song: dict[str, Any],
    drum_source_mode: str = "hybrid_mixed",
    velocity_layers: int = 3,
    round_robins: int = 3,
    loop_bars: int = 4,
    max_loops_per_stem: int = 3,
    max_notes_per_stem: int = 6,
    include_drum_kit: bool = True,
    include_loops: bool = True,
    include_one_notes: bool = True,
    target_sr: int = 44100,
) -> dict[str, Any]:
    """
    Scan one song's stems + drum close-mics into reviewable in-memory SampleCandidate &
    DrumHitCandidate lists for interactive audition & cherry-picking.
    """
    song_name = str(song.get("name") or "Track")
    stems: dict[str, list[str]] = song.get("stems") or {}
    master_wav = song.get("master_wav")

    # Resolve BPM, key, and beat grid once for the song
    ref_audio_path = (stems.get("drums") or [None])[0] or master_wav
    if not ref_audio_path:
        for paths in stems.values():
            if paths:
                ref_audio_path = paths[0]
                break

    bpm = song.get("bpm")
    key = song.get("key")
    beats_per_bar = int(song.get("beats_per_bar") or 4)
    bar_times = np.zeros(0, dtype=np.float64)

    if ref_audio_path and Path(ref_audio_path).is_file():
        ref_data, ref_sr = sf.read(ref_audio_path, dtype="float32", always_2d=True)
        ref_mono = ref_data.mean(axis=1)
        if not bpm or float(bpm) <= 0:
            bpm = detect_exact_bpm(ref_mono, sr=ref_sr)["bpm"]
        else:
            bpm = float(bpm)
        if not key or str(key).lower() == "unknown":
            key_path = master_wav if (master_wav and Path(master_wav).is_file()) else ref_audio_path
            key = detect_key(key_path)["key"]
        grid = align_beat_grid(ref_mono, ref_sr, bpm, beats_per_bar=beats_per_bar)
        bar_times = grid["bar_times"]
    else:
        bpm = float(bpm or 120.0)
        key = str(key or "Unknown")

    drum_hits: list[DrumHitCandidate] = []
    if include_drum_kit:
        drums_stem = (stems.get("drums") or [None])[0]
        drum_hits = extract_drum_hits_from_song(
            song_name=song_name,
            drums_stem_path=drums_stem,
            quickmix_zip=song.get("quickmix_zip"),
            close_mic_drums=song.get("close_mic_drums"),
            drummer=str(song.get("drummer") or ""),
            source_mode=drum_source_mode,
            velocity_layers=velocity_layers,
            round_robins=round_robins,
            target_sr=target_sr,
        )

    samples: list[SampleCandidate] = []
    if include_loops or include_one_notes:
        for role, paths in stems.items():
            for st_path in paths:
                if not Path(st_path).is_file():
                    continue
                if include_loops and len(bar_times) >= loop_bars + 1:
                    samples.extend(
                        extract_stem_loops(
                            song_name=song_name,
                            stem_path=st_path,
                            role=role,
                            bpm=bpm,
                            key=key,
                            bar_times=bar_times,
                            loop_bars=loop_bars,
                            max_loops=max_loops_per_stem,
                            target_sr=target_sr,
                        )
                    )
                if include_one_notes and role != "drums":
                    samples.extend(
                        extract_one_notes_and_stabs(
                            song_name=song_name,
                            stem_path=st_path,
                            role=role,
                            bpm=bpm,
                            key=key,
                            max_notes=max_notes_per_stem,
                            target_sr=target_sr,
                        )
                    )

    return {
        "song_name": song_name,
        "bpm": round(float(bpm), 2),
        "key": key,
        "drum_hits": drum_hits,
        "samples": samples,
    }


def render_audio_preview_wav_bytes(audio: np.ndarray, sr: int) -> bytes:
    """Encode an in-memory sample or drum hit to normalized 16-bit WAV bytes for UI audition."""
    arr = np.ascontiguousarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, None]
    pk = float(np.max(np.abs(arr)))
    if pk > 1e-6:
        arr = np.clip(arr * (0.89 / pk), -0.95, 0.95).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, arr, sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _write_normalized_sample_wav(audio: np.ndarray, sr: int, out_path: Path, bit_depth: int = 16) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, None]
    ceiling = float(10.0 ** (-1.0 / 20.0))  # -1.0 dBFS
    pk = float(np.max(np.abs(arr)))
    if pk > 1e-6:
        arr = np.clip(arr * (ceiling / pk), -ceiling, ceiling).astype(np.float32)
    if bit_depth == 16:
        rng = np.random.default_rng(77)
        lsb = 1.0 / 32768.0
        dither = (rng.uniform(-lsb, lsb, size=arr.shape) + rng.uniform(-lsb, lsb, size=arr.shape)).astype(np.float32)
        arr = np.clip(arr + dither, -1.0, 0.999969).astype(np.float32)
    subtype = "PCM_16" if bit_depth == 16 else "PCM_24"
    sf.write(str(out_path), arr, sr, subtype=subtype, format="WAV")


def export_sample_pack(
    *,
    songs: list[dict[str, Any]],
    output_dir: str | Path,
    pack_name: str = "Sample & Drum Kit Pack",
    prefix: str = "ST",
    drum_source_mode: str = "hybrid_mixed",
    kit_grouping: str = "by_drummer",  # "by_drummer" | "per_song" | "combined"
    velocity_layers: int = 3,
    round_robins: int = 3,
    playable_dynamics: bool = True,
    export_sfz: bool = True,
    export_dspreset: bool = True,
    loop_bars: int = 4,
    max_loops_per_stem: int = 3,
    max_notes_per_stem: int = 6,
    include_drum_kit: bool = True,
    include_loops: bool = True,
    include_one_notes: bool = True,
    sample_rate: int = 44100,
    bit_depth: int = 16,
    pre_scanned_by_song: Optional[dict[str, dict[str, Any]]] = None,
    approved_ids: Optional[set[str]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """
    Export a complete Sample Pack + Playable GM Drum Kit bundle (.sfz + .dspreset)
    across 1 song or an entire catalog.
    """
    if not songs:
        raise ValueError("Select at least one song to build a Sample / Drum Kit Pack.")

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    safe_prefix = sanitize_filename(prefix, fallback="ST")

    manifest_rows: list[list[Any]] = []
    pooled_drum_hits: dict[str, list[DrumHitCandidate]] = {}
    exported_loops = 0
    exported_notes = 0
    exported_kits: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    folder_by_cat = {
        "drum_break": "01_Drum_Breaks",
        "melodic_loop": "02_Melodic_Loops",
        "chord_loop": "03_Chord_And_Rhythm_Loops",
        "bass_loop": "04_Bass_Loops",
        "one_note": "05_One_Notes_And_Stabs",
        "chord_stab": "05_One_Notes_And_Stabs",
    }

    for idx, song in enumerate(songs, start=1):
        if should_cancel and should_cancel():
            raise InterruptedError("Sample Pack export cancelled.")
        song_name = str(song.get("name") or f"Track_{idx:02d}")
        if progress_cb:
            progress_cb((idx - 1) / (len(songs) + 1), f"[{idx}/{len(songs)}] Extracting {song_name}...")

        try:
            if pre_scanned_by_song and song_name in pre_scanned_by_song:
                scanned = pre_scanned_by_song[song_name]
            else:
                if log_cb:
                    log_cb(f"[{idx}/{len(songs)}] Scanning stems & drum mics for {song_name}...")
                scanned = scan_song_sample_candidates(
                    song=song,
                    drum_source_mode=drum_source_mode,
                    velocity_layers=velocity_layers,
                    round_robins=round_robins,
                    loop_bars=loop_bars,
                    max_loops_per_stem=max_loops_per_stem,
                    max_notes_per_stem=max_notes_per_stem,
                    include_drum_kit=include_drum_kit,
                    include_loops=include_loops,
                    include_one_notes=include_one_notes,
                    target_sr=sample_rate,
                )

            safe_song = sanitize_filename(song_name, fallback="Track")
            bpm_tag = f"{int(round(scanned['bpm'])):03d}bpm"
            key_tag = sanitize_filename(scanned["key"] or "Key", fallback="Key")

            # Export approved Stem Loops, One-Notes & Chord Stabs
            counters: dict[tuple[str, str], int] = {}
            for item in scanned["samples"]:
                if approved_ids is not None and item.id not in approved_ids:
                    continue
                if item.audio is None:
                    continue
                sub_dir = folder_by_cat.get(item.category, "02_Melodic_Loops")
                safe_inst = sanitize_filename(item.instrument, fallback="Stem")
                if item.category in ("drum_break", "melodic_loop", "chord_loop", "bass_loop"):
                    ckey = (item.category, safe_inst)
                    counters[ckey] = counters.get(ckey, 0) + 1
                    fname = f"{safe_prefix}_{safe_song}_{bpm_tag}_{key_tag}_{safe_inst}_Loop_{item.bars}bar_{counters[ckey]:02d}.wav"
                    exported_loops += 1
                elif item.category == "one_note":
                    note_tag = sanitize_filename(item.pitch_note or "Note", fallback="Note")
                    ckey = ("one_note", f"{safe_inst}_{note_tag}")
                    counters[ckey] = counters.get(ckey, 0) + 1
                    fname = f"{safe_prefix}_{safe_song}_{bpm_tag}_{key_tag}_{safe_inst}_OneNote_{note_tag}_{counters[ckey]:02d}.wav"
                    exported_notes += 1
                else:
                    ckey = ("chord_stab", safe_inst)
                    counters[ckey] = counters.get(ckey, 0) + 1
                    fname = f"{safe_prefix}_{safe_song}_{bpm_tag}_{key_tag}_{safe_inst}_ChordStab_{counters[ckey]:02d}.wav"
                    exported_notes += 1

                dest = out_root / sub_dir / fname
                _write_normalized_sample_wav(item.audio, item.sr, dest, bit_depth=bit_depth)
                manifest_rows.append(
                    [
                        song_name,
                        item.category,
                        item.instrument,
                        f"{sub_dir}/{fname}",
                        scanned["bpm"],
                        scanned["key"],
                        item.bars or "",
                        item.pitch_note or "",
                        item.duration_sec,
                    ]
                )

            # Collect drum hits into requested kit grouping
            song_hits = [
                h for h in scanned["drum_hits"] if (approved_ids is None or h.id in approved_ids)
            ]
            if song_hits:
                if kit_grouping == "per_song":
                    grp_key = f"{safe_prefix}_{safe_song}_Kit"
                elif kit_grouping == "combined":
                    grp_key = f"{safe_prefix}_Combined_Kit"
                else:
                    drummer_name = str(song.get("drummer") or "").strip()
                    grp_key = (
                        f"{safe_prefix}_{sanitize_filename(drummer_name)}_Kit"
                        if drummer_name
                        else f"{safe_prefix}_{safe_song}_Kit"
                    )
                pooled_drum_hits.setdefault(grp_key, []).extend(song_hits)

            if log_cb:
                log_cb(
                    f"  -> {song_name}: {len(song_hits)} drum hit(s), "
                    f"{sum(1 for x in scanned['samples'] if x.bars)} loop(s), "
                    f"{sum(1 for x in scanned['samples'] if not x.bars)} one-note/stab(s)"
                )
        except Exception as exc:
            errors.append({"song_name": song_name, "error": str(exc)})
            if log_cb:
                log_cb(f"  [!] Failed {song_name}: {exc}")

    # Build Playable GM Drum Kits (re-clustering velocity tiers & round robins when pooled across songs!)
    if include_drum_kit and pooled_drum_hits:
        if progress_cb:
            progress_cb(0.88, f"Building {len(pooled_drum_hits)} Playable GM Drum Kit(s)...")
        kits_root = out_root / "06_Playable_Drum_Kits"
        for kit_key, raw_hits in pooled_drum_hits.items():
            # When hits are pooled across multiple songs, re-cluster per piece so the deepest,
            # cleanest Soft/Med/Hard velocity layers + Round Robins win across the entire pool!
            by_piece: dict[str, list[DrumHitCandidate]] = {}
            for h in raw_hits:
                by_piece.setdefault(h.piece, []).append(h)

            clustered: list[DrumHitCandidate] = []
            for plist in by_piece.values():
                if len({h.song_name for h in plist}) > 1:
                    clustered.extend(_cluster_velocity_and_rr(plist, velocity_layers=velocity_layers, round_robins=round_robins))
                else:
                    clustered.extend(plist)

            kit_title = kit_key.replace("_", " ")
            bundle = export_drum_kit_bundle(
                hits=clustered,
                kit_dir=kits_root / kit_key,
                kit_name=kit_title,
                prefix=prefix,
                playable_dynamics=playable_dynamics,
                bit_depth=bit_depth,
                export_sfz=export_sfz,
                export_dspreset=export_dspreset,
            )
            exported_kits.append(bundle)
            for s_meta in bundle["samples"]:
                manifest_rows.append(
                    [
                        s_meta["song_name"],
                        f"drum_kit:{s_meta['piece']}",
                        f"MIDI {s_meta['gm_note']} ({s_meta['gm_note_name']})",
                        f"06_Playable_Drum_Kits/{kit_key}/{s_meta['rel_path']}",
                        "",
                        "",
                        "",
                        f"V{s_meta['vel_tier']} RR{s_meta['rr_index']} ({s_meta['lovel']}-{s_meta['hivel']})",
                        s_meta["duration_sec"],
                    ]
                )
            if log_cb:
                log_cb(
                    f"  -> Drum Kit '{kit_title}': {bundle['sample_count']} hits across "
                    f"{', '.join(bundle['pieces'])} (.sfz + .dspreset ready)"
                )

    # Write Pack_Manifest.csv
    csv_path = out_root / "Pack_Manifest.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Song", "Category", "Instrument / MIDI", "Relative Path", "BPM", "Key", "Bars", "Pitch / Velocity", "Duration (s)"])
        w.writerows(manifest_rows)

    # Write README.txt with Logic Pro / MIDI Keyboard / E-Kit instructions
    readme_path = out_root / "README.txt"
    lines = [
        pack_name,
        "=" * len(pack_name),
        "",
        "FORMAT SPECIFICATIONS",
        f"- Audio Format  : {sample_rate / 1000:.1f} kHz / {bit_depth}-bit PCM WAV",
        f"- Drum Source   : {drum_source_mode} | Velocity Layers: up to {velocity_layers} | Round Robins: up to {round_robins}",
        f"- Drum Dynamics : {'Natural Playable Kit (e-kit / MIDI keyboard)' if playable_dynamics else 'Peak-Normalized One-Shots (-1 dBFS)'}",
        "",
        "HOW TO PLAY YOUR DRUM KITS IN LOGIC PRO (MIDI KEYBOARD OR E-KIT)",
        "- Option A (Decent Sampler - Free AU): Load any .dspreset file from 06_Playable_Drum_Kits/.",
        "- Option B (Sforzando - Free AU)     : Drag any .sfz file from 06_Playable_Drum_Kits/ onto Sforzando.",
        "- General MIDI (GM) Drum Map         : C1(36) Kick | D1(38) Snare | F#1(42) Closed HH (Choke) | A#1(46) Open HH (Choke) | A1(45) Rack Tom | F1(41) Floor Tom.",
        "- Electronic Drum Kits               : Roland / Alesis / Yamaha e-kits send standard GM MIDI notes over USB out of the box.",
        "",
        f"SUMMARY: {exported_loops} loops | {exported_notes} one-notes & stabs | {len(exported_kits)} playable drum kit(s)",
    ]
    readme_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if progress_cb:
        progress_cb(1.0, "Complete.")

    return {
        "output_folder": str(out_root),
        "exported_loops": exported_loops,
        "exported_notes": exported_notes,
        "exported_kits": len(exported_kits),
        "total_drum_hits": sum(k["sample_count"] for k in exported_kits),
        "kits": [
            {
                "kit_name": k["kit_name"],
                "sample_count": k["sample_count"],
                "pieces": k["pieces"],
                "sfz_path": k["sfz_path"],
                "dspreset_path": k["dspreset_path"],
            }
            for k in exported_kits
        ],
        "error_count": len(errors),
        "errors": errors,
        "manifest_csv": str(csv_path),
        "readme_txt": str(readme_path),
    }
