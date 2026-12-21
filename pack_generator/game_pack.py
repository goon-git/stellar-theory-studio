"""
Game Audio Pack Engine
======================
Creates game-engine-ready seamless loops, Intro/Loop/Outro splits, and optional
adaptive Calm (NoDrums) layers from mastered WAVs and Quick Mix stems.

Key design guarantees:
- Sample-exact seamless looping with Reverb Tail-Wrap (folds post-end decay onto loop start
  with zero-crossing & micro-boundary blend so there is zero click and zero dry cut-off).
- Exports WAV (16/24-bit) + OGG Vorbis via `soundfile` (no MP3 loop-gap bug, no FFmpeg needed).
- Consistent ITU-R BS.1770 LUFS loudness normalization (-14 or -16 LUFS, -1.0 dBTP ceiling).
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
    normalize_lufs,
    sanitize_filename,
)


@dataclass
class GameLoopCandidate:
    rank: int
    start_bar: int
    end_bar: int
    bars: int
    start_sec: float
    end_sec: float
    duration_sec: float
    seam_score: float
    energy_score: float
    total_score: float
    section_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load_stereo_or_mono(path: str | Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return data, int(sr)


def _resample_audio(audio: np.ndarray, src_sr: int, target_sr: int) -> np.ndarray:
    """High-quality polyphase sample rate conversion preserving channel layout."""
    if not target_sr or target_sr <= 0 or src_sr == target_sr:
        return audio
    g = math.gcd(int(src_sr), int(target_sr))
    up = int(target_sr) // g
    down = int(src_sr) // g
    return signal.resample_poly(audio.astype(np.float64), up, down, axis=0).astype(np.float32)


def classify_game_mood(
    mono: np.ndarray,
    sr: int,
    bpm: float = 100.0,
    rms_vals: Optional[np.ndarray] = None,
) -> dict[str, Any]:
    """
    Estimate whether a track fits 'exploration' or 'battle' in a game soundtrack
    based on acoustic aggression & rhythmic drive (NOT raw BPM, so heavy half-time
    grooves like 89 BPM battle tracks aren't penalized and chill double-time tracks
    aren't misclassified):
      - Mean spectral flux (continuous rhythmic/percussive drive)
      - 95th-percentile spectral flux (transient impact / punch)
      - Spectral centroid (edge / bite vs. warm atmospheric tone)
      - Spectral flatness (grit / crunch / cymbal density vs. smooth tonal pads)
    """
    if len(mono) < sr:
        return {"mood": "exploration", "intensity": 0.35}

    seg = mono[: min(len(mono), sr * 90)].astype(np.float32)
    # Normalize RMS so quiet vs loud masters are judged on acoustic texture/drive, not mastering gain
    rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
    if rms > 1e-6:
        seg = seg * (0.18 / rms)

    nperseg = 2048
    hop = 512
    freqs, _t, zxx = signal.stft(
        seg,
        fs=sr,
        window="hann",
        nperseg=nperseg,
        noverlap=nperseg - hop,
        boundary=None,
        padded=False,
    )
    mag = np.abs(zxx)
    mean_mag = np.mean(mag, axis=1) + 1e-12
    pwr = np.mean(mag * mag, axis=1) + 1e-12

    # 1. Continuous percussive/rhythmic drive (mean log-magnitude spectral flux)
    log_mag = np.log1p(80.0 * mag)
    flux = np.mean(np.maximum(0.0, np.diff(log_mag, axis=1, prepend=log_mag[:, :1])), axis=0)
    flux_mean = float(np.mean(flux))
    flux_p95 = float(np.percentile(flux, 95))

    drive_score = float(np.clip((flux_mean - 0.0055) / 0.0065, 0.0, 1.0))
    punch_score = float(np.clip((flux_p95 - 0.017) / 0.020, 0.0, 1.0))

    # 2. Spectral centroid (warm/mellow ~1300-1700 Hz vs edgy/aggressive ~2300-2900+ Hz)
    centroid = float(np.sum(freqs * mean_mag) / np.sum(mean_mag))
    edge_score = float(np.clip((centroid - 1500.0) / 1300.0, 0.0, 1.0))

    # 3. Spectral flatness (tonal smoothness ~0.0005-0.0018 vs gritty/cymbal-dense ~0.0035+)
    flatness = float(np.exp(np.mean(np.log(pwr))) / np.mean(pwr))
    grit_score = float(np.clip((flatness - 0.0014) / 0.0040, 0.0, 1.0))

    intensity = 0.36 * drive_score + 0.28 * punch_score + 0.24 * edge_score + 0.12 * grit_score
    mood = "battle" if intensity >= 0.62 else "exploration"
    return {
        "mood": mood,
        "intensity": round(float(intensity), 3),
        "centroid_hz": round(centroid, 1),
        "flux_mean": round(flux_mean, 4),
    }


_VALID_MOODS = ("menu", "exploration", "battle", "town", "boss", "other")


def _normalize_mood(mood: Optional[str]) -> str:
    m = str(mood or "").strip().lower()
    if m in _VALID_MOODS:
        return m
    return "exploration"


_TIMBRE_BANDS = (
    (40.0, 120.0),
    (120.0, 300.0),
    (300.0, 750.0),
    (750.0, 1800.0),
    (1800.0, 4500.0),
    (4500.0, 11000.0),
)


def _bar_features(mono: np.ndarray, sr: int, bar_times: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute per-bar 12-bin chroma, 6-band log spectral timbre, and RMS energy."""
    n_bars = max(0, len(bar_times) - 1)
    chromas = np.zeros((n_bars, 12), dtype=np.float64)
    timbres = np.zeros((n_bars, len(_TIMBRE_BANDS)), dtype=np.float64)
    rms_vals = np.zeros(n_bars, dtype=np.float64)
    if n_bars == 0:
        return chromas, timbres, rms_vals

    for i in range(n_bars):
        s0 = int(round(bar_times[i] * sr))
        s1 = int(round(bar_times[i + 1] * sr))
        seg = mono[max(0, s0) : min(len(mono), s1)]
        if len(seg) < 64:
            continue
        rms_vals[i] = float(np.sqrt(np.mean(seg * seg) + 1e-12))

        n_fft = min(4096, len(seg))
        win = np.hanning(n_fft)
        if len(seg) <= n_fft:
            spec = np.abs(np.fft.rfft(seg * win))
        else:
            starts = np.linspace(0, len(seg) - n_fft, 4, dtype=int)
            spec = np.mean([np.abs(np.fft.rfft(seg[st : st + n_fft] * win)) for st in starts], axis=0)
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)

        # 12-bin chroma (harmonic profile)
        valid = (freqs >= 65.41) & (freqs <= 2093.0)
        v_f = freqs[valid]
        v_m = spec[valid]
        pcs = np.round(69.0 + 12.0 * np.log2(v_f / 440.0)).astype(int) % 12
        c = np.zeros(12, dtype=np.float64)
        for pc, mag in zip(pcs, v_m):
            c[pc] += float(mag)
        c_norm = float(np.linalg.norm(c))
        if c_norm > 1e-12:
            chromas[i] = c / c_norm

        # 6-band log spectral timbre (catches instrumentation / arrangement shifts)
        tb = np.zeros(len(_TIMBRE_BANDS), dtype=np.float64)
        for b_idx, (flo, fhi) in enumerate(_TIMBRE_BANDS):
            mask = (freqs >= flo) & (freqs < fhi)
            if np.any(mask):
                tb[b_idx] = math.log1p(float(np.mean(spec[mask])))
        tb_norm = float(np.linalg.norm(tb))
        if tb_norm > 1e-12:
            timbres[i] = tb / tb_norm

    return chromas, timbres, rms_vals


def _detect_audio_sections(
    chromas: np.ndarray,
    timbres: np.ndarray,
    rms_vals: np.ndarray,
) -> tuple[list[dict[str, Any]], set[int]]:
    """
    Detect musical section boundaries using bar-level Self-Similarity Matrix +
    multi-scale Foote Checkerboard Novelty Curve (4-bar & 6-bar kernels) and RMS framing.
    """
    n_bars = len(rms_vals)
    if n_bars < 8:
        return (
            [{"label": "Section 1", "start_bar": 0, "end_bar": n_bars, "bars": n_bars, "is_edge": False}],
            {0, n_bars},
        )

    max_rms = float(np.max(rms_vals)) or 1.0
    rms_norm = rms_vals / max_rms

    # Joint harmonic + timbral + energy feature matrix per bar
    feats = np.hstack([chromas * 0.60, timbres * 0.32, rms_norm[:, None] * 0.25])
    norms = np.linalg.norm(feats, axis=1, keepdims=True) + 1e-12
    feats = feats / norms
    ssm = feats @ feats.T  # n_bars x n_bars cosine self-similarity

    # Multi-scale Foote checkerboard novelty curve (L=4 captures 8/16-bar forms; L=6 captures 12/24-bar forms)
    novelty = np.zeros(n_bars, dtype=np.float64)
    for half_k in (4, 6):
        k = 2 * half_k
        if n_bars < k + 2:
            continue
        # Gaussian-tapered checkerboard kernel
        g = np.exp(-0.5 * (np.linspace(-1.5, 1.5, k) ** 2))
        gauss2d = np.outer(g, g)
        checker = np.ones((k, k), dtype=np.float64)
        checker[:half_k, half_k:] = -1.0
        checker[half_k:, :half_k] = -1.0
        kernel = checker * gauss2d
        kernel /= np.sum(np.abs(kernel)) + 1e-12

        nov_k = np.zeros(n_bars, dtype=np.float64)
        for i in range(half_k, n_bars - half_k):
            patch = ssm[i - half_k : i + half_k, i - half_k : i + half_k]
            nov_k[i] = max(0.0, float(np.sum(patch * kernel)))
        std = float(np.std(nov_k))
        if std > 1e-9:
            novelty += (nov_k / std) * (0.6 if half_k == 4 else 0.4)

    # Pick prominent novelty peaks separated by at least 4 bars
    pos_nov = novelty[novelty > 0]
    thresh = float(np.mean(pos_nov) + 0.35 * np.std(pos_nov)) if len(pos_nov) else 0.5
    peaks, _props = signal.find_peaks(novelty, distance=4, height=thresh)
    boundaries: list[int] = [0]
    for p in peaks:
        b = int(p)
        # Snap weak off-by-1 boundary to nearest even bar when within 1 bar and novelty is close
        if b % 2 == 1 and 2 <= b < n_bars - 2:
            if novelty[b - 1] >= 0.78 * novelty[b]:
                b -= 1
            elif novelty[b + 1] >= 0.78 * novelty[b]:
                b += 1
        if b - boundaries[-1] >= 4 and (n_bars - b) >= 4:
            boundaries.append(b)
    if boundaries[-1] != n_bars:
        boundaries.append(n_bars)

    # Classify sections; mark leading/trailing low-energy sections as Intro/Outro
    sections: list[dict[str, Any]] = []
    body_idx = 0
    for i in range(len(boundaries) - 1):
        a, b = boundaries[i], boundaries[i + 1]
        sec_rms = float(np.mean(rms_norm[a:b]))
        is_first = i == 0
        is_last = i == len(boundaries) - 2
        if is_first and len(boundaries) > 3 and (sec_rms < 0.55 or (b - a) <= 8 and rms_norm[a] < 0.35):
            lbl = "Intro"
            is_edge = True
        elif is_last and len(boundaries) > 3 and (sec_rms < 0.58 or float(np.min(rms_norm[max(a, b - 2) : b])) < 0.25):
            lbl = "Outro"
            is_edge = True
        else:
            body_idx += 1
            lbl = f"Part {chr(64 + body_idx)}" if body_idx <= 8 else f"Section {body_idx}"
            is_edge = False
        sections.append(
            {
                "label": lbl,
                "start_bar": a,
                "end_bar": b,
                "bars": b - a,
                "is_edge": is_edge,
            }
        )

    return sections, set(boundaries)


def _midi_preferred_spans(midi_sections: Optional[list[dict[str, Any]]]) -> tuple[dict[int, str], set[int]]:
    """
    Build preferred 1-part and 2-part bar lengths from MIDI chart markers, e.g.:
      {24: 'Part A', 20: 'Part A + Part B', 12: 'Part A'}
    Also returns exact MIDI section lengths for scoring bonuses.
    """
    if not midi_sections:
        return {}, set()
    body = [s for s in midi_sections if not s.get("is_edge") and s.get("bars") and 4 <= int(s["bars"]) <= 36]
    by_bars: dict[int, str] = {}
    preferred: set[int] = set()

    # 1-part sections
    for s in body:
        bl = int(s["bars"])
        if 6 <= bl <= 36:
            preferred.add(bl)
            by_bars.setdefault(bl, f"1 Part ({s['label']})")

    # Consecutive 2-part sections (e.g., Part A + Part B — ideal 1-2 min binary form)
    for i in range(len(body) - 1):
        s1, s2 = body[i], body[i + 1]
        if s1.get("end_bar") == s2.get("start_bar"):
            bl = int(s1["bars"]) + int(s2["bars"])
            if 8 <= bl <= 56:
                preferred.add(bl)
                by_bars[bl] = f"2 Parts ({s1['label']} + {s2['label']})"

    return by_bars, preferred


def analyze_game_track(
    master_path: str | Path,
    bpm: Optional[float] = None,
    key: Optional[str] = None,
    beats_per_bar: int = 4,
    loop_bars: Optional[int] = None,
    midi_sections: Optional[list[dict[str, Any]]] = None,
    top_k: int = 3,
) -> dict[str, Any]:
    """
    Analyze a mastered track and return exact BPM, musical key, detected sections,
    auto-recommended bar length (covering 1 or 2 clean musical parts when `loop_bars` is None/auto),
    and the top seamless loop candidates.
    """
    audio, sr = _load_stereo_or_mono(master_path)
    mono = audio.mean(axis=1)
    duration = len(mono) / float(sr)

    if bpm is not None and float(bpm) > 0:
        resolved_bpm = float(bpm)
        bpm_source = "provided"
        bpm_confidence = 1.0
        tempo_change = False
    else:
        bpm_info = detect_exact_bpm(mono, sr=sr)
        resolved_bpm = float(bpm_info["bpm"])
        bpm_source = "audio"
        bpm_confidence = float(bpm_info["confidence"])
        tempo_change = bool(bpm_info["tempo_change_detected"])

    if key and str(key).strip() and str(key).strip().lower() != "unknown":
        resolved_key = str(key).strip()
    else:
        resolved_key = detect_key(mono, sr=sr)["key"]

    grid = align_beat_grid(mono, sr, resolved_bpm, beats_per_bar=beats_per_bar)
    bar_times = grid["bar_times"]
    bar_sec = float(grid["bar_sec"])
    n_bars = max(0, len(bar_times) - 1)

    chromas, timbres, rms_vals = _bar_features(mono, sr, bar_times)
    max_rms = float(np.max(rms_vals)) if len(rms_vals) else 1.0
    if max_rms <= 1e-9:
        max_rms = 1.0

    audio_sections, audio_boundaries = _detect_audio_sections(chromas, timbres, rms_vals)
    midi_bar_labels, midi_bar_lengths = _midi_preferred_spans(midi_sections)
    auto_mode = loop_bars is None or int(loop_bars) <= 0

    # Determine candidate (start_bar, end_bar, span_tag, is_exact_section_span) tuples
    candidate_specs: dict[tuple[int, int], tuple[str, float]] = {}

    def _register(sb: int, eb: int, label: str, section_fit: float) -> None:
        if sb < 0 or eb >= len(bar_times) or eb <= sb:
            return
        if float(bar_times[eb]) > duration - 0.05:
            return
        prev = candidate_specs.get((sb, eb))
        if prev is None or section_fit > prev[1]:
            candidate_specs[(sb, eb)] = (label, section_fit)

    if auto_mode:
        # 1. Exact 1-part & 2-part spans from detected audio sections (snapped to musical
        #    4-bar multiples unless an explicit MIDI chart section has another bar length)
        def _snap_musical_bars(raw_len: int) -> int:
            if raw_len in midi_bar_lengths or raw_len % 4 == 0:
                return raw_len
            snapped = int(round(raw_len / 4.0) * 4)
            return max(4, snapped)

        body_secs = [s for s in audio_sections if not s.get("is_edge")]
        for s in body_secs:
            bl = _snap_musical_bars(int(s["bars"]))
            if 6 <= bl <= 36:
                is_midi_len = bl in midi_bar_lengths
                lbl = midi_bar_labels.get(bl, f"1 Part ({s['label']})")
                _register(int(s["start_bar"]), int(s["start_bar"]) + bl, lbl, 0.92 + (0.28 if is_midi_len else 0.0))
        for i in range(len(body_secs) - 1):
            s1, s2 = body_secs[i], body_secs[i + 1]
            if s1["end_bar"] == s2["start_bar"]:
                bl = _snap_musical_bars(int(s1["bars"]) + int(s2["bars"]))
                if 8 <= bl <= 56:
                    is_midi_len = bl in midi_bar_lengths
                    lbl = midi_bar_labels.get(bl, f"2 Parts ({s1['label']} + {s2['label']})")
                    _register(int(s1["start_bar"]), int(s1["start_bar"]) + bl, lbl, 0.98 + (0.30 if is_midi_len else 0.0))

        # 2. Musical form lengths (including 1-2 min binary forms: 20, 24, 32, 36, 40, 48 + MIDI lengths)
        #    anchored to detected audio boundaries and 4-bar phrases
        bar_lengths = sorted({8, 12, 16, 20, 24, 32, 36, 40, 48} | midi_bar_lengths)
        bar_lengths = [bl for bl in bar_lengths if 4 <= bl <= max(4, n_bars - 1)]
        if not bar_lengths and n_bars >= 2:
            bar_lengths = [max(2, n_bars - 1)]

        for bl in bar_lengths:
            is_midi_len = bl in midi_bar_lengths
            max_start = max(1, n_bars - bl)
            for sb in range(0, max_start):
                eb = sb + bl
                on_start = sb in audio_boundaries
                on_end = eb in audio_boundaries
                if not (on_start or on_end or sb % 4 == 0):
                    continue
                fit = (0.42 if on_start else 0.0) + (0.42 if on_end else 0.0) + (0.40 if is_midi_len else 0.0)
                if bl in midi_bar_labels:
                    lbl = midi_bar_labels[bl]
                elif on_start and on_end:
                    lbl = f"Section-Aligned ({bl} bars)"
                else:
                    lbl = f"Phrase Grid ({bl} bars)"
                _register(sb, eb, lbl, fit)
    else:
        effective_bars = int(loop_bars)
        while effective_bars > 4 and n_bars < effective_bars + 2:
            effective_bars //= 2
        effective_bars = max(2, min(effective_bars, max(2, n_bars - 1)))
        max_start = max(1, n_bars - effective_bars)
        for sb in range(0, max_start):
            eb = sb + effective_bars
            on_start = sb in audio_boundaries
            on_end = eb in audio_boundaries
            fit = (0.45 if on_start else 0.0) + (0.45 if on_end else 0.0)
            lbl = midi_bar_labels.get(effective_bars, f"Fixed {effective_bars} bars")
            _register(sb, eb, lbl, fit)

    scored: list[GameLoopCandidate] = []
    for (start_bar, end_bar), (sec_label, section_fit) in candidate_specs.items():
        bars_len = end_bar - start_bar
        start_sec = float(bar_times[start_bar])
        end_sec = float(bar_times[end_bar])
        loop_dur = end_sec - start_sec

        # 1. Energy & arrangement fullness (skip quiet intros/outros and penalize starting in a quiet intro)
        win_rms = rms_vals[start_bar:end_bar]
        mean_energy = float(np.mean(win_rms)) / max_rms
        min_energy = float(np.min(win_rms)) / max_rms
        if mean_energy < 0.22:
            continue
        start_energy_ratio = float(rms_vals[start_bar]) / (float(np.mean(win_rms)) + 1e-9)
        intro_penalty = 0.18 if start_energy_ratio < 0.50 else 0.0
        energy_score = 0.65 * mean_energy + 0.35 * min_energy

        # 2. Seam continuity: compare start_bar against the bar right after end_bar-1
        if end_bar < n_bars:
            chroma_sim = float(np.dot(chromas[start_bar], chromas[end_bar]))
            timbre_sim = float(np.dot(timbres[start_bar], timbres[end_bar]))
            rms_diff = abs(rms_vals[start_bar] - rms_vals[end_bar]) / max_rms
            energy_match = max(0.0, 1.0 - rms_diff * 1.8)
            seam_score = 0.48 * chroma_sim + 0.24 * timbre_sim + 0.28 * energy_match
        else:
            seam_score = float(np.dot(chromas[start_bar], chromas[end_bar - 1])) * 0.7

        # 3. Game-loop duration sweet spot: workshop standard 1–2 min (50–115s) binary A->B loop,
        #    with smooth falloff for shorter/longer tracks so short cues still score cleanly.
        if auto_mode:
            if 50.0 <= loop_dur <= 115.0:
                dur_score = 1.0
            elif loop_dur < 50.0:
                dur_score = max(0.25, 0.35 + 0.65 * (loop_dur / 50.0))
            else:
                dur_score = max(0.25, math.exp(-0.5 * ((loop_dur - 115.0) / 35.0) ** 2))
        else:
            dur_score = 1.0

        # 4. Phrase alignment + natural reverb tail headroom bonus
        phrase_bonus = 0.05 if (start_bar % 4 == 0) else (0.02 if start_bar % 2 == 0 else 0.0)
        tail_bonus = 0.06 if (duration - end_sec) >= 1.2 else 0.0

        # Normalize section_fit into [0, 1] and keep MIDI chart section match as an unclipped bonus
        fit_norm = min(1.0, max(0.0, section_fit))
        midi_bonus = 0.14 if (auto_mode and bars_len in midi_bar_lengths) else 0.0
        total = (
            0.38 * seam_score
            + 0.22 * fit_norm
            + 0.16 * energy_score
            + 0.12 * dur_score
            + midi_bonus
            + phrase_bonus
            + tail_bonus
            - intro_penalty
        )

        scored.append(
            GameLoopCandidate(
                rank=0,
                start_bar=start_bar,
                end_bar=end_bar,
                bars=bars_len,
                start_sec=round(start_sec, 4),
                end_sec=round(end_sec, 4),
                duration_sec=round(loop_dur, 4),
                seam_score=round(float(seam_score), 3),
                energy_score=round(float(energy_score), 3),
                total_score=round(float(total), 3),
                section_label=sec_label,
            )
        )

    scored.sort(key=lambda c: c.total_score, reverse=True)

    # Pick top_k diverse candidates (distinct start bar OR distinct bar length)
    picked: list[GameLoopCandidate] = []
    for cand in scored:
        if all((abs(cand.start_bar - p.start_bar) >= 2 or cand.bars != p.bars) for p in picked):
            cand.rank = len(picked) + 1
            picked.append(cand)
            if len(picked) >= top_k:
                break

    if not picked:
        fallback_bars = max(2, min(16, max(2, n_bars - 1)))
        s0 = float(bar_times[0]) if len(bar_times) else 0.0
        s1 = min(duration, s0 + bar_sec * fallback_bars)
        picked.append(
            GameLoopCandidate(
                rank=1,
                start_bar=0,
                end_bar=fallback_bars,
                bars=fallback_bars,
                start_sec=round(s0, 4),
                end_sec=round(s1, 4),
                duration_sec=round(max(0.1, s1 - s0), 4),
                seam_score=0.5,
                energy_score=0.5,
                total_score=0.5,
                section_label=f"Default ({fallback_bars} bars)",
            )
        )

    mood_info = classify_game_mood(mono, sr, resolved_bpm, rms_vals=rms_vals)

    return {
        "master_path": str(master_path),
        "sr": sr,
        "duration_sec": round(duration, 3),
        "bpm": resolved_bpm,
        "bpm_source": bpm_source,
        "bpm_confidence": round(bpm_confidence, 3),
        "tempo_change_detected": tempo_change,
        "key": resolved_key,
        "beats_per_bar": beats_per_bar,
        "bar_offset_sec": round(float(grid["bar_offset_sec"]), 5),
        "bar_sec": round(bar_sec, 5),
        "total_bars": n_bars,
        "recommended_bars": picked[0].bars,
        "recommended_mood": mood_info["mood"],
        "mood_intensity": mood_info["intensity"],
        "section_source": "midi+audio" if midi_bar_lengths else "audio",
        "sections": audio_sections,
        "midi_sections": midi_sections or [],
        "candidates": [c.to_dict() for c in picked],
    }


def render_seamless_loop(
    audio: np.ndarray,
    sr: int,
    start_sec: float,
    end_sec: float,
    tail_wrap_ms: float = 1200.0,
    crossfade_ms: float = 20.0,
    pre_transient_ms: float = 3.0,
) -> np.ndarray:
    """
    Slice [start_sec, end_sec] into a sample-exact, click-free seamless loop using
    Reverb Tail-Wrap:
      1. Offsets the loop splice slightly before beat 1 (`pre_transient_ms`) so the
         beat-1 transient is preserved intact after micro-smoothing.
      2. Folds up to `tail_wrap_ms` of the natural audio *after* `end_sec` back onto
         the beginning of the loop with a smooth cos^2 decay taper.
      3. Applies a tiny micro-splice ramp (`crossfade_ms` capped to preserve attack)
         so loop[-1] flows continuously into loop[0] with zero DC step / zero click.
    """
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[:, None]
    n_total = arr.shape[0]

    lookback = int(round((max(0.0, pre_transient_ms) / 1000.0) * sr))
    s0 = max(0, int(round(start_sec * sr)) - lookback)
    s1 = min(n_total, int(round(end_sec * sr)) - lookback)
    loop_len = s1 - s0
    if loop_len < max(64, int(sr * 0.2)):
        raise ValueError("Loop region is too short.")

    # Gentle zero-crossing adjustment on s1 while preserving exact loop_len
    s1_zc = find_zero_crossing(arr, s1, search_radius=min(48, loop_len // 16))
    shift = s1_zc - s1
    if 0 <= s0 + shift and s1 + shift <= n_total:
        s0 += shift
        s1 += shift

    loop = arr[s0:s1].copy()

    # 1. Reverb Tail-Wrap: fold post-end audio onto the start of the loop
    avail_tail = max(0, n_total - s1)
    tail_n = min(avail_tail, int(round((max(0.0, tail_wrap_ms) / 1000.0) * sr)), loop_len // 2)
    xf_n = min(max(16, int(round((max(2.0, crossfade_ms) / 1000.0) * sr))), loop_len // 8)

    if tail_n >= 32:
        tail = arr[s1 : s1 + tail_n].copy()
        # Smooth cos^2 decay curve: starts at 1.0 right at the seam (continuous with loop[-1]!)
        # and tapers gently to 0.0 over tail_wrap_ms.
        t_curve = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, tail_n, dtype=np.float64)) ** 2
        tail *= t_curve[:, None]

        # Tiny fade-in on loop[0:xf_n] (<= 6ms to protect beat-1 punch) so at sample 0,
        # output[0] == tail[0] == audio[s1], guaranteeing exact continuity with loop[-1] == audio[s1-1]!
        attack_xf = min(xf_n, max(16, int(round(0.005 * sr))), tail_n)
        in_ramp = np.sin(0.5 * np.pi * np.linspace(0.0, 1.0, attack_xf, dtype=np.float64)) ** 2
        loop[:attack_xf] *= in_ramp[:, None]
        loop[:tail_n] += tail
    else:
        # No post-end audio available -> classic equal-power internal loop crossfade
        half_xf = min(xf_n, loop_len // 6)
        fade_in = np.sin(0.5 * np.pi * np.linspace(0.0, 1.0, half_xf, dtype=np.float64))
        fade_out = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, half_xf, dtype=np.float64))
        head = loop[:half_xf].copy()
        tail_seg = loop[-half_xf:].copy()
        loop[:half_xf] = head * fade_in[:, None] + tail_seg * fade_out[:, None]
        loop = loop[:-half_xf]

    return loop.astype(np.float32)


def render_seam_preview_wav(
    master_path: str | Path,
    start_sec: float,
    end_sec: float,
    tail_wrap_ms: float = 1200.0,
    crossfade_ms: float = 20.0,
    target_lufs: float = -14.0,
    preview_half_sec: float = 3.0,
) -> bytes:
    """
    Render a ~6-second in-memory WAV audition clip showing the exact loop seam:
    [last 3s of loop] -> SEAM WRAP -> [first 3s of loop].
    """
    audio, sr = _load_stereo_or_mono(master_path)
    loop = render_seamless_loop(
        audio,
        sr,
        start_sec=start_sec,
        end_sec=end_sec,
        tail_wrap_ms=tail_wrap_ms,
        crossfade_ms=crossfade_ms,
    )
    loop_norm, _ = normalize_lufs(loop, sr, target_lufs=target_lufs, true_peak_db=-1.0)

    half_n = min(loop_norm.shape[0] // 2, int(round(preview_half_sec * sr)))
    if half_n < 128:
        preview = np.vstack([loop_norm, loop_norm])
    else:
        preview = np.vstack([loop_norm[-half_n:], loop_norm[:half_n]])

    # Gentle 25ms outer edge fades so the preview clip starts/stops cleanly
    edge = min(int(round(0.025 * sr)), preview.shape[0] // 8)
    if edge > 4:
        ramp = np.linspace(0.0, 1.0, edge, dtype=np.float32)[:, None]
        preview[:edge] *= ramp
        preview[-edge:] *= ramp[::-1]

    buf = io.BytesIO()
    sf.write(buf, preview, sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _align_stem_offset_samples(master_mono: np.ndarray, stem_mono: np.ndarray, sr: int) -> int:
    """
    Estimate integer sample offset between a Quick Mix stem and a Stereo Master
    via downsampled FFT cross-correlation (clamped to +/- 2 seconds).
    """
    decim = max(1, sr // 4000)
    max_s = min(len(master_mono), len(stem_mono), sr * 45)
    m_ds = master_mono[:max_s:decim].astype(np.float64)
    s_ds = stem_mono[:max_s:decim].astype(np.float64)
    if len(m_ds) < 128 or len(s_ds) < 128:
        return 0
    m_ds -= np.mean(m_ds)
    s_ds -= np.mean(s_ds)
    n_fft = 1 << (len(m_ds) + len(s_ds) - 1).bit_length()
    cc = np.fft.irfft(np.fft.rfft(m_ds, n=n_fft) * np.conj(np.fft.rfft(s_ds, n=n_fft)), n=n_fft)
    max_lag = min(int(2.0 * (sr / decim)), len(m_ds) // 2)
    pos_cc = cc[: max_lag + 1]
    neg_cc = cc[-max_lag:]
    best_pos = int(np.argmax(pos_cc))
    best_neg = int(np.argmax(neg_cc))
    if pos_cc[best_pos] >= neg_cc[best_neg]:
        lag_ds = best_pos
    else:
        lag_ds = best_neg - max_lag
    return int(lag_ds * decim)


def _build_aligned_variation_mix(
    master_audio: np.ndarray,
    sr: int,
    stems: dict[str, list[str]],
    variation: str,
) -> Optional[np.ndarray]:
    """
    Build an alternate mix version aligned sample-accurately to the master timeline:
      - 'no_drums'   : all tracks except drums
      - 'drums_only' : drums track only
      - 'no_melody'  : all tracks except lead/melody (only exported when a lead track exists)
    """
    if not stems:
        return None
    if variation == "no_drums":
        paths = [p for role, plist in stems.items() if role != "drums" for p in plist]
    elif variation == "drums_only":
        paths = list(stems.get("drums") or [])
    elif variation == "no_melody":
        if not stems.get("lead"):
            return None
        paths = [p for role, plist in stems.items() if role != "lead" for p in plist]
    else:
        return None

    if not paths:
        return None

    summed: Optional[np.ndarray] = None
    for p in paths:
        try:
            st_data, s_sr = _load_stereo_or_mono(p)
        except Exception:
            continue
        if s_sr != sr:
            st_data = _resample_audio(st_data, s_sr, sr)
        if st_data.shape[1] == 1 and master_audio.shape[1] == 2:
            st_data = np.repeat(st_data, 2, axis=1)
        elif st_data.shape[1] > master_audio.shape[1]:
            st_data = st_data[:, : master_audio.shape[1]]

        if summed is None:
            summed = np.zeros_like(st_data, dtype=np.float64)
        if st_data.shape[0] > summed.shape[0]:
            pad = np.zeros((st_data.shape[0] - summed.shape[0], summed.shape[1]), dtype=np.float64)
            summed = np.vstack([summed, pad])
        summed[: st_data.shape[0]] += st_data

    if summed is None or float(np.max(np.abs(summed))) <= 1e-6:
        return None

    offset = _align_stem_offset_samples(master_audio.mean(axis=1), summed.mean(axis=1), sr)
    aligned = np.zeros((master_audio.shape[0], summed.shape[1]), dtype=np.float32)
    if offset >= 0:
        copy_n = min(master_audio.shape[0] - offset, summed.shape[0])
        if copy_n > 0:
            aligned[offset : offset + copy_n] = summed[:copy_n].astype(np.float32)
    else:
        src_start = -offset
        copy_n = min(master_audio.shape[0], summed.shape[0] - src_start)
        if copy_n > 0:
            aligned[:copy_n] = summed[src_start : src_start + copy_n].astype(np.float32)
    return aligned


def _extract_best_10s_highlight(audio: np.ndarray, sr: int, clip_sec: float = 10.0) -> np.ndarray:
    """Pick the highest-energy 10-second highlight window from a track loop for the store sampler."""
    n = audio.shape[0]
    target_n = int(round(clip_sec * sr))
    if n <= target_n:
        return audio.copy()

    mono = audio.mean(axis=1)
    step = max(1, int(round(0.5 * sr)))
    best_start = 0
    best_rms = -1.0
    # Scan from 0 to n - target_n in 0.5s steps (skip very first 1s if track is long)
    first_cand = int(sr * 1.0) if n > target_n + int(sr * 2.0) else 0
    for s0 in range(first_cand, n - target_n + 1, step):
        seg = mono[s0 : s0 + target_n]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        if rms > best_rms:
            best_rms = rms
            best_start = s0
    return audio[best_start : best_start + target_n].copy()


def _build_sampler_preview(
    highlights: list[dict[str, Any]],
    out_path: Path,
    sr: int,
    bit_depth: int = 16,
    target_lufs: float = -14.0,
    true_peak_db: float = -0.5,
    xfade_sec: float = 0.35,
) -> tuple[Optional[Path], list[dict[str, Any]]]:
    """
    Build the workshop 10-second-per-track Sampler Preview WAV, ordered strongest/highest-energy
    tracks first so buyers hear the punchiest cues within the first 25 seconds.
    """
    if not highlights:
        return None, []

    # Sort strongest / highest-intensity tracks first (Battle tracks lead!)
    ordered = sorted(highlights, key=lambda h: (1 if h["mood"] in ("battle", "boss") else 0, h["intensity"]), reverse=True)

    xf_n = max(64, int(round(xfade_sec * sr)))
    fade_in = np.sin(0.5 * np.pi * np.linspace(0.0, 1.0, xf_n, dtype=np.float32))[:, None]
    fade_out = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, xf_n, dtype=np.float32))[:, None]

    combined: Optional[np.ndarray] = None
    chapters: list[dict[str, Any]] = []

    for item in ordered:
        clip = item["clip"].astype(np.float32)
        if clip.shape[1] == 1:
            clip = np.repeat(clip, 2, axis=1)
        if combined is None:
            start_t = 0.0
            fi = min(int(0.05 * sr), clip.shape[0] // 8)
            if fi > 4:
                clip[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
            combined = clip.copy()
        else:
            ov = min(xf_n, combined.shape[0] // 3, clip.shape[0] // 3)
            start_t = (combined.shape[0] - ov) / float(sr)
            fi_c = np.sin(0.5 * np.pi * np.linspace(0.0, 1.0, ov, dtype=np.float32))[:, None]
            fo_c = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, ov, dtype=np.float32))[:, None]
            overlap = combined[-ov:] * fo_c + clip[:ov] * fi_c
            combined = np.vstack([combined[:-ov], overlap, clip[ov:]])

        m = int(start_t // 60)
        s = int(round(start_t % 60))
        if s == 60:
            m += 1
            s = 0
        chapters.append(
            {
                "timestamp": f"{m}:{s:02d}",
                "song_name": item["song_name"],
                "mood_label": item["mood_label"],
            }
        )

    assert combined is not None
    # Smooth 0.4s tail fade-out at end of sampler
    fo = min(int(0.4 * sr), combined.shape[0] // 6)
    if fo > 4:
        combined[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]

    sampler_norm, _ = normalize_lufs(combined, sr, target_lufs=target_lufs, true_peak_db=true_peak_db)
    _write_audio_formats(sampler_norm, sr, wav_path=out_path, ogg_path=None, bit_depth=bit_depth, target_sr=sr)
    return out_path, chapters


def _write_audio_formats(
    audio: np.ndarray,
    sr: int,
    wav_path: Optional[Path],
    ogg_path: Optional[Path],
    bit_depth: int = 16,
    target_sr: Optional[int] = 44100,
) -> list[str]:
    """
    Write WAV and/or OGG Vorbis safely in fixed-size contiguous blocks,
    with optional resampling (default 44.1 kHz) and subtle TPDF dithering for 16-bit PCM.
    Chunked writing avoids a known libsndfile/libvorbis segfault (`_preextrapolate_helper`)
    when encoding multi-minute buffers in a single `sf.write()` call.
    """
    written: list[str] = []
    clean = np.ascontiguousarray(np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32)
    if clean.ndim == 1:
        clean = clean[:, None]

    out_sr = int(target_sr) if (target_sr and int(target_sr) > 0) else int(sr)
    if out_sr != sr:
        clean = np.ascontiguousarray(_resample_audio(clean, sr, out_sr), dtype=np.float32)
        clean = np.clip(clean, -0.9999, 0.9999)

    channels = int(clean.shape[1])
    chunk_frames = 16384

    subtype = "PCM_16" if bit_depth == 16 else "PCM_24"
    if wav_path is not None:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_data = clean
        if bit_depth == 16:
            # 1-LSB TPDF triangular dither keeps quiet reverb tails smooth in 16-bit PCM
            rng = np.random.default_rng(42)
            lsb = 1.0 / 32768.0
            dither = (rng.uniform(-lsb, lsb, size=clean.shape) + rng.uniform(-lsb, lsb, size=clean.shape)).astype(np.float32)
            wav_data = np.clip(clean + dither, -1.0, 0.999969).astype(np.float32)
        with sf.SoundFile(str(wav_path), mode="w", samplerate=out_sr, channels=channels, subtype=subtype, format="WAV") as f:
            for start in range(0, wav_data.shape[0], chunk_frames):
                f.write(wav_data[start : start + chunk_frames])
        written.append(str(wav_path))
    if ogg_path is not None:
        ogg_path.parent.mkdir(parents=True, exist_ok=True)
        with sf.SoundFile(str(ogg_path), mode="w", samplerate=out_sr, channels=channels, subtype="VORBIS", format="OGG") as f:
            for start in range(0, clean.shape[0], chunk_frames):
                f.write(clean[start : start + chunk_frames])
        written.append(str(ogg_path))
    return written


def export_game_track(
    *,
    song_name: str,
    master_path: str | Path,
    output_dir: str | Path,
    start_sec: float,
    end_sec: float,
    bpm: float,
    key: str,
    bars: int,
    mood: Optional[str] = None,
    prefix: str = "",
    include_bpm_key_in_name: bool = False,
    target_lufs: float = -14.0,
    true_peak_db: float = -0.5,
    tail_wrap_ms: float = 1200.0,
    crossfade_ms: float = 20.0,
    export_wav: bool = True,
    export_ogg: bool = False,
    bit_depth: int = 16,
    sample_rate: Optional[int] = 44100,
    include_non_loop: bool = True,
    include_intro_outro: bool = False,
    include_no_drums: bool = True,
    include_drums_only: bool = True,
    include_no_melody: bool = True,
    # Backwards-compatible alias for include_no_drums
    include_calm_layer: Optional[bool] = None,
    stems: Optional[dict[str, list[str]]] = None,
) -> dict[str, Any]:
    """
    Export one track to Unity/Fab/itch.io Game Pack specifications:
      - Setting-first filenames: `<GameplaySetting>_<TrackTitle>_<Variation>.wav`
      - 44.1 kHz / 16-bit WAV, -14 to -12 LUFS, ceiling <= -0.3 dB (default -0.5 dB)
      - Variations: Loop, Non_Loop, No_Drums, Drums_Only, No_Melody (+ optional Intro/Outro & OGG)
    """
    if include_calm_layer is not None:
        include_no_drums = bool(include_calm_layer)

    out_root = Path(output_dir)
    audio, sr = _load_stereo_or_mono(master_path)
    out_sr = int(sample_rate) if (sample_rate and int(sample_rate) > 0) else sr

    mood_info = classify_game_mood(audio.mean(axis=1), sr, bpm)
    resolved_mood = (
        _normalize_mood(mood)
        if mood and str(mood).strip().lower() in _VALID_MOODS
        else mood_info["mood"]
    )
    mood_label = resolved_mood.capitalize()

    safe_song = sanitize_filename(song_name, fallback="Track").replace(" ", "_")
    safe_prefix = sanitize_filename(prefix, fallback="").replace(" ", "_") if str(prefix or "").strip() else ""
    parts = [mood_label, safe_song]
    if safe_prefix:
        parts.insert(0, safe_prefix)
    if include_bpm_key_in_name:
        parts.append(f"{int(round(bpm)):03d}bpm")
        parts.append(sanitize_filename(key or "Key", fallback="Key"))
    base_name = "_".join(parts)

    # 1. Seamless main loop (reverb tail-wrapped)
    loop = render_seamless_loop(
        audio,
        sr,
        start_sec=start_sec,
        end_sec=end_sec,
        tail_wrap_ms=tail_wrap_ms,
        crossfade_ms=crossfade_ms,
    )
    loop_norm, loud_stats = normalize_lufs(loop, sr, target_lufs=target_lufs, true_peak_db=true_peak_db)
    loop_name = f"{base_name}_Loop"

    files = _write_audio_formats(
        loop_norm,
        sr,
        (out_root / "01_Loops" / f"{loop_name}.wav") if export_wav else None,
        (out_root / "05_OGG_Web" / f"{loop_name}.ogg") if export_ogg else None,
        bit_depth=bit_depth,
        target_sr=out_sr,
    )

    # Extract 10s highlight clip in output sample rate for the pack-level Sampler Preview
    loop_out_sr = _resample_audio(loop_norm, sr, out_sr) if out_sr != sr else loop_norm
    highlight_10s = _extract_best_10s_highlight(loop_out_sr, out_sr, clip_sec=10.0)

    # 2. Full Non-Loop version (trimmed leading dead silence, clean ending)
    non_loop_exported = False
    if include_non_loop:
        full_raw = audio.copy()
        mono_f = np.abs(full_raw.mean(axis=1))
        active_f = np.flatnonzero(mono_f > 10.0 ** (-55.0 / 20.0))
        if len(active_f) > 0:
            t0 = max(0, int(active_f[0]) - int(0.015 * sr))
            t1 = min(full_raw.shape[0], int(active_f[-1]) + int(0.35 * sr))
            full_raw = full_raw[t0:t1]
        full_norm, _ = normalize_lufs(full_raw, sr, target_lufs=target_lufs, true_peak_db=true_peak_db)
        fi = min(int(0.005 * sr), full_norm.shape[0] // 8)
        fo = min(int(0.04 * sr), full_norm.shape[0] // 6)
        if fi > 2:
            full_norm[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
        if fo > 2:
            full_norm[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
        non_loop_name = f"{base_name}_Non_Loop"
        files += _write_audio_formats(
            full_norm,
            sr,
            (out_root / "02_Non_Loop" / f"{non_loop_name}.wav") if export_wav else None,
            (out_root / "05_OGG_Web" / f"{non_loop_name}.ogg") if export_ogg else None,
            bit_depth=bit_depth,
            target_sr=out_sr,
        )
        non_loop_exported = True

    # 3. Alternate Loop Versions (No_Drums, Drums_Only, No_Melody) — sample-exact same length as main Loop!
    exported_variations: list[str] = []
    variation_specs = [
        ("no_drums", "No_Drums", include_no_drums, target_lufs - 1.0),
        ("drums_only", "Drums_Only", include_drums_only, target_lufs - 1.0),
        ("no_melody", "No_Melody", include_no_melody, target_lufs - 0.5),
    ]
    for var_key, var_suffix, enabled, var_lufs in variation_specs:
        if not enabled or not stems:
            continue
        var_timeline = _build_aligned_variation_mix(audio, sr, stems, var_key)
        if var_timeline is None:
            continue
        var_loop = render_seamless_loop(
            var_timeline,
            sr,
            start_sec=start_sec,
            end_sec=end_sec,
            tail_wrap_ms=tail_wrap_ms,
            crossfade_ms=crossfade_ms,
        )
        target_n = loop_norm.shape[0]
        if var_loop.shape[0] > target_n:
            var_loop = var_loop[:target_n]
        elif var_loop.shape[0] < target_n:
            pad = np.zeros((target_n - var_loop.shape[0], var_loop.shape[1]), dtype=np.float32)
            var_loop = np.vstack([var_loop, pad])
        var_norm, _ = normalize_lufs(var_loop, sr, target_lufs=var_lufs, true_peak_db=true_peak_db)
        var_name = f"{base_name}_{var_suffix}_Loop"
        files += _write_audio_formats(
            var_norm,
            sr,
            (out_root / "03_Alternate_Versions" / var_suffix / f"{var_name}.wav") if export_wav else None,
            (out_root / "05_OGG_Web" / var_suffix / f"{var_name}.ogg") if export_ogg else None,
            bit_depth=bit_depth,
            target_sr=out_sr,
        )
        exported_variations.append(var_suffix)

    # 4. Optional Intro + Outro split
    gain_lin = float(10.0 ** (loud_stats["gain_db"] / 20.0))
    ceiling = float(10.0 ** (true_peak_db / 20.0))
    intro_exported = False
    outro_exported = False

    if include_intro_outro:
        s0 = max(0, int(round(start_sec * sr)))
        s1 = min(audio.shape[0], int(round(end_sec * sr)))

        if s0 >= int(sr * 1.0):
            intro_raw = audio[:s0].copy()
            mono_i = np.abs(intro_raw.mean(axis=1))
            active = np.flatnonzero(mono_i > 10.0 ** (-55.0 / 20.0))
            if len(active) > 0:
                trim_start = max(0, int(active[0]) - int(0.01 * sr))
                intro_raw = intro_raw[trim_start:]
            intro_scaled = np.clip(intro_raw * gain_lin, -ceiling, ceiling).astype(np.float32)
            fi = min(int(0.005 * sr), intro_scaled.shape[0] // 4)
            if fi > 2:
                intro_scaled[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
            files += _write_audio_formats(
                intro_scaled,
                sr,
                (out_root / "04_Intro_Outro" / f"{base_name}_Intro.wav") if export_wav else None,
                (out_root / "05_OGG_Web" / f"{base_name}_Intro.ogg") if export_ogg else None,
                bit_depth=bit_depth,
                target_sr=out_sr,
            )
            intro_exported = True

        if audio.shape[0] - s1 >= int(sr * 1.0):
            outro_raw = audio[s1:].copy()
            mono_o = np.abs(outro_raw.mean(axis=1))
            active = np.flatnonzero(mono_o > 10.0 ** (-60.0 / 20.0))
            if len(active) > 0:
                trim_end = min(outro_raw.shape[0], int(active[-1]) + int(0.25 * sr))
                outro_raw = outro_raw[:trim_end]
            outro_scaled = np.clip(outro_raw * gain_lin, -ceiling, ceiling).astype(np.float32)
            fo = min(int(0.03 * sr), outro_scaled.shape[0] // 4)
            if fo > 2:
                outro_scaled[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
            files += _write_audio_formats(
                outro_scaled,
                sr,
                (out_root / "04_Intro_Outro" / f"{base_name}_Outro.wav") if export_wav else None,
                (out_root / "05_OGG_Web" / f"{base_name}_Outro.ogg") if export_ogg else None,
                bit_depth=bit_depth,
                target_sr=out_sr,
            )
            outro_exported = True

    out_loop_samples = int(loop_out_sr.shape[0])

    return {
        "song_name": song_name,
        "mood": resolved_mood,
        "mood_label": mood_label,
        "mood_intensity": mood_info["intensity"],
        "loop_filename": loop_name,
        "bpm": round(float(bpm), 2),
        "key": key,
        "bars": bars,
        "start_sec": round(float(start_sec), 3),
        "end_sec": round(float(end_sec), 3),
        "loop_duration_sec": round(loop_norm.shape[0] / float(sr), 4),
        "loop_samples": out_loop_samples,
        "sample_rate": out_sr,
        "bit_depth": bit_depth,
        "lufs": loud_stats["output_lufs"],
        "peak_db": loud_stats["peak_db"],
        "non_loop_exported": non_loop_exported,
        "intro_exported": intro_exported,
        "outro_exported": outro_exported,
        "calm_layer_exported": "No_Drums" in exported_variations,
        "variations_exported": exported_variations,
        "files": files,
        "_highlight_10s": highlight_10s,
    }


def _write_eula_license(path: Path, pack_name: str, composer: str = "") -> Path:
    composer = composer.strip()
    composer_line = f"Composer : {composer}\n" if composer else ""
    contact = composer if composer else "the composer"
    text = f"""END USER LICENSE AGREEMENT (NON-EXCLUSIVE GAME AUDIO LICENSE)
==============================================================
Product  : {pack_name}
{composer_line}
GRANT OF LICENSE
Upon purchase, you are granted a worldwide, perpetual, royalty-free, NON-EXCLUSIVE
license to synchronize and use the audio files in this pack in:
  - Commercial and non-commercial video games (PC, console, mobile, web)
  - Game trailers, promotional videos, store pages, and social media marketing
  - YouTube / Twitch gameplay streams and Let's Play videos featuring your game

RESTRICTIONS (NOT PERMITTED)
  - You may NOT claim authorship or copyright ownership of the music.
  - You may NOT resell, redistribute, or repackage the standalone audio files as
    part of another music pack, asset pack, or stock library.
  - You may NOT upload the music as a standalone album, single, or soundtrack to
    Spotify, Apple Music, YouTube Content ID, or other streaming distributors.

CONTENT ID & STREAMER SAFETY
All tracks in this pack are cleared for YouTube / Twitch gameplay videos and trailers.
For licensing inquiries or custom bespoke game scoring, contact {contact}.
"""
    path.write_text(text, encoding="utf-8")
    return path


def _write_store_listing_copy(
    path: Path,
    *,
    pack_name: str,
    results: list[dict[str, Any]],
    total_audio_files: int,
    sample_rate: int,
    bit_depth: int,
    target_lufs: float,
    true_peak_db: float,
    live_instruments: list[str],
    sampler_chapters: list[dict[str, Any]],
) -> Path:
    def _fmt_dur(sec: float) -> str:
        m = int(sec // 60)
        s = int(round(sec % 60))
        if s == 60:
            m += 1
            s = 0
        return f"{m}:{s:02d}"

    inst_line = (
        f"Performed by real live studio musicians ({', '.join(live_instruments)}) — "
        "standing out from 100% synthetic stock VST packs."
        if live_instruments
        else "Crafted with real studio instruments and organic performances."
    )

    lines = [
        f"# {pack_name} — Store Listing Copy (Unity / Fab / itch.io / GameDev Market)",
        "",
        "## Headline Summary",
        f"{len(results)} original seamless game music tracks ({total_audio_files} total audio files including alternate versions) "
        f"ready for drag-and-drop looping in Unity, Unreal Engine, Godot, and RPG Maker.",
        inst_line,
        "",
        "## Key Features",
        f"- {len(results)} Seamless Looping Cues (1–2 min binary form, reverb tail-wrapped for click-free infinite looping)",
        "- Full Non-Loop Versions with clean natural endings for trailers, cutscenes, and credits",
        "- Alternate Versions Included (No Drums, Drums Only, No Melody) to double scene versatility without middleware",
        "- Setting-First Naming (`Exploration_`, `Battle_`, `Menu_`) for instant engine organization",
        "- 100% Non-Exclusive, Royalty-Free & YouTube/Twitch Streamer Safe (Content-ID Free)",
        "",
        "## Technical Specifications",
        f"- Format       : Uncompressed WAV ({sample_rate / 1000:.1f} kHz / {bit_depth}-bit PCM Stereo)",
        f"- Loudness     : ~{target_lufs:.1f} LUFS integrated | Peak Ceiling <= {true_peak_db:.1f} dB",
        "- Looping      : Sample-exact seamless loops (drop directly into Unity/Unreal/Godot and tick Loop)",
        "",
        f"## Complete Tracklist ({len(results)} Tracks)",
    ]
    for i, r in enumerate(results, start=1):
        vars_list = ["Loop"]
        if r.get("non_loop_exported"):
            vars_list.append("Non-Loop")
        vars_list.extend(v.replace("_", " ") for v in (r.get("variations_exported") or []))
        lines.append(
            f"{i:02d}. [{r['mood_label']}] {r['song_name']} — {_fmt_dur(r['loop_duration_sec'])} loop "
            f"({r['bpm']} BPM, Key: {r['key']}) | Versions: {', '.join(vars_list)}"
        )

    if sampler_chapters:
        lines += [
            "",
            "## 10-Second Sampler Video Timestamps (Preview_Sampler_10s.wav)",
        ]
        for ch in sampler_chapters:
            lines.append(f"{ch['timestamp']} — [{ch['mood_label']}] {ch['song_name']}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def export_game_pack(
    *,
    tracks: list[dict[str, Any]],
    output_dir: str | Path,
    pack_name: str = "Game Music Pack",
    composer: str = "",
    prefix: str = "",
    include_bpm_key_in_name: bool = False,
    target_lufs: float = -14.0,
    true_peak_db: float = -0.5,
    tail_wrap_ms: float = 1200.0,
    crossfade_ms: float = 20.0,
    export_wav: bool = True,
    export_ogg: bool = False,
    bit_depth: int = 16,
    sample_rate: Optional[int] = 44100,
    include_non_loop: bool = True,
    include_intro_outro: bool = False,
    include_no_drums: bool = True,
    include_drums_only: bool = True,
    include_no_melody: bool = True,
    include_sampler_preview: bool = True,
    # Backwards-compatible alias
    include_calm_layer: Optional[bool] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """
    Batch-export a complete Marketplace-Ready Game Audio Pack (Unity / Fab / itch.io / GameDev Market)
    with setting-first WAVs, alternate versions, 10s Sampler Preview, Tracklist.csv, README.txt,
    EULA_License.txt, and Store_Listing_Copy.txt.
    """
    if include_calm_layer is not None:
        include_no_drums = bool(include_calm_layer)
    if not tracks:
        raise ValueError("No tracks selected for Game Pack export.")
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    highlights: list[dict[str, Any]] = []
    live_instruments: list[str] = []
    errors: list[dict[str, str]] = []

    for idx, item in enumerate(tracks, start=1):
        if should_cancel and should_cancel():
            raise InterruptedError("Game Pack export cancelled.")

        song_name = str(item.get("name") or f"Track_{idx:02d}")
        master_path = str(item.get("master_wav") or "")
        for inst in item.get("live_instruments") or []:
            if inst not in live_instruments:
                live_instruments.append(inst)

        if progress_cb:
            progress_cb((idx - 1) / (len(tracks) + 1), f"[{idx}/{len(tracks)}] Exporting {song_name}...")

        try:
            if not master_path:
                raise ValueError("Missing master WAV path.")

            raw_mood = str(item.get("mood") or "").strip().lower()
            resolved_mood: Optional[str] = raw_mood if raw_mood in _VALID_MOODS else None

            if item.get("start_sec") is not None and item.get("end_sec") is not None:
                start_sec = float(item["start_sec"])
                end_sec = float(item["end_sec"])
                bpm = float(item.get("bpm") or 120.0)
                key = str(item.get("key") or "Unknown")
                bars = int(item.get("bars") or 16)
            else:
                if log_cb:
                    log_cb(f"[{idx}/{len(tracks)}] Analyzing {song_name} (BPM, key, sections & setting)...")
                raw_bars = item.get("loop_bars")
                parsed_bars = int(raw_bars) if raw_bars not in (None, "", "auto", 0, "0") else None
                analysis = analyze_game_track(
                    master_path,
                    bpm=item.get("bpm"),
                    key=item.get("key"),
                    beats_per_bar=int(item.get("beats_per_bar") or 4),
                    loop_bars=parsed_bars,
                    midi_sections=item.get("midi_sections"),
                )
                best = analysis["candidates"][0]
                start_sec = float(best["start_sec"])
                end_sec = float(best["end_sec"])
                bpm = float(analysis["bpm"])
                key = str(analysis["key"])
                bars = int(best["bars"])
                if resolved_mood is None:
                    resolved_mood = analysis.get("recommended_mood", "exploration")
                if log_cb and best.get("section_label"):
                    log_cb(
                        f"  -> Recommended: {resolved_mood.capitalize()} | {bars} bars "
                        f"({best['section_label']}, {best['duration_sec']:.1f}s, seam {round(best['seam_score']*100)}%)"
                    )

            res = export_game_track(
                song_name=song_name,
                master_path=master_path,
                output_dir=out_root,
                start_sec=start_sec,
                end_sec=end_sec,
                bpm=bpm,
                key=key,
                bars=bars,
                mood=resolved_mood,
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
                stems=item.get("stems"),
            )
            clip_10s = res.pop("_highlight_10s", None)
            if clip_10s is not None:
                highlights.append(
                    {
                        "song_name": res["song_name"],
                        "mood": res["mood"],
                        "mood_label": res["mood_label"],
                        "intensity": res["mood_intensity"],
                        "clip": clip_10s,
                    }
                )
            results.append(res)

            extras = []
            if res["non_loop_exported"]:
                extras.append("Non-Loop")
            extras.extend(v.replace("_", " ") for v in res["variations_exported"])
            if res["intro_exported"] or res["outro_exported"]:
                extras.append("Intro/Outro")
            extra_str = f" + {', '.join(extras)}" if extras else ""
            if log_cb:
                log_cb(
                    f"  -> {res['loop_filename']}.wav ({res['loop_duration_sec']:.1f}s, "
                    f"{res['sample_rate']}Hz/{bit_depth}-bit, {res['lufs']} LUFS, peak {res['peak_db']} dB){extra_str}"
                )
        except Exception as exc:
            errors.append({"song_name": song_name, "error": str(exc)})
            if log_cb:
                log_cb(f"  [!] Failed {song_name}: {exc}")

    # Build 10-second-per-track Sampler Preview WAV (strongest tracks first)
    sampler_path: Optional[Path] = None
    sampler_chapters: list[dict[str, Any]] = []
    out_sr_effective = int(sample_rate) if (sample_rate and int(sample_rate) > 0) else (results[0]["sample_rate"] if results else 44100)
    if include_sampler_preview and highlights:
        if progress_cb:
            progress_cb(0.92, "Rendering 10-second-per-track Preview Sampler WAV...")
        sampler_path, sampler_chapters = _build_sampler_preview(
            highlights,
            out_root / "Preview_Sampler_10s.wav",
            sr=out_sr_effective,
            bit_depth=bit_depth,
            target_lufs=target_lufs,
            true_peak_db=true_peak_db,
        )
        if log_cb and sampler_path:
            log_cb(f"  -> Preview Sampler rendered: {sampler_path.name} ({len(sampler_chapters)} tracks, highest-energy first)")

    total_audio_files = sum(len(r["files"]) for r in results)

    # Write Tracklist.csv
    csv_path = out_root / "Tracklist.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "Track",
                "Gameplay Setting",
                "Loop Filename",
                "BPM",
                "Key",
                "Bars",
                "Loop Duration (s)",
                "Sample Rate",
                "Bit Depth",
                "Loop Samples",
                "Loudness (LUFS)",
                "Peak (dBFS)",
                "Non-Loop",
                "Alternate Versions",
                "Intro/Outro",
            ]
        )
        for r in results:
            writer.writerow(
                [
                    r["song_name"],
                    r["mood_label"],
                    r["loop_filename"],
                    r["bpm"],
                    r["key"],
                    r["bars"],
                    r["loop_duration_sec"],
                    r["sample_rate"],
                    r["bit_depth"],
                    r["loop_samples"],
                    r["lufs"],
                    r["peak_db"],
                    "Yes" if r["non_loop_exported"] else "No",
                    ", ".join(r["variations_exported"]) or "None",
                    "Yes" if (r["intro_exported"] or r["outro_exported"]) else "No",
                ]
            )

    # Write developer-friendly README.txt (zero 'stems' jargon!)
    readme_path = out_root / "README.txt"
    sr_label = f"{out_sr_effective / 1000:.1f} kHz"
    fmt_list = [f for f, on in ((f"WAV ({sr_label} / {bit_depth}-bit PCM)", export_wav), ("OGG Vorbis", export_ogg)) if on]
    lines = [
        f"{pack_name}",
        "=" * len(pack_name),
        "",
        "TECHNICAL SPECIFICATIONS (UNITY / UNREAL FAB / GODOT / ITCH.IO READY)",
        f"- Formats       : {', '.join(fmt_list)}",
        f"- Loudness      : ~{target_lufs:.1f} LUFS integrated | Peak Ceiling <= {true_peak_db:.1f} dB",
        f"- Loop Technique: Reverb tail-wrapped ({int(tail_wrap_ms)} ms) for click-free infinite looping",
        "- Quick Usage   : Drop any file from 01_Loops/ or 03_Alternate_Versions/ into Unity, Unreal, or Godot and enable Loop.",
        "- Folder Guide  :",
        "    01_Loops/               - Main seamless looping cues (setting-first filenames)",
        "    02_Non_Loop/            - Full-length versions with clean natural endings",
        "    03_Alternate_Versions/  - Matched No Drums, Drums Only, and No Melody loop versions",
        "    Preview_Sampler_10s.wav - 10-second-per-track showcase (highest energy first)",
        "    EULA_License.txt        - Non-exclusive game license (ready for itch.io)",
        "    Store_Listing_Copy.txt  - Ready-to-paste marketplace description & timestamps",
        "",
        f"TRACKLIST ({len(results)} tracks, {total_audio_files} audio files)",
        "-" * 50,
    ]
    for i, r in enumerate(results, start=1):
        vars_txt = ", ".join(v.replace("_", " ") for v in r["variations_exported"])
        lines.append(
            f"{i:02d}. [{r['mood_label']}] {r['song_name']} — {r['bpm']} BPM | Key: {r['key']} | "
            f"{r['bars']} bars ({r['loop_duration_sec']:.1f}s)"
            + (f" | Alternate Versions: {vars_txt}" if vars_txt else "")
        )
    readme_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Write EULA_License.txt & Store_Listing_Copy.txt
    eula_path = _write_eula_license(out_root / "EULA_License.txt", pack_name, composer)
    copy_path = _write_store_listing_copy(
        out_root / "Store_Listing_Copy.txt",
        pack_name=pack_name,
        results=results,
        total_audio_files=total_audio_files,
        sample_rate=out_sr_effective,
        bit_depth=bit_depth,
        target_lufs=target_lufs,
        true_peak_db=true_peak_db,
        live_instruments=live_instruments,
        sampler_chapters=sampler_chapters,
    )

    if progress_cb:
        progress_cb(1.0, "Complete.")

    return {
        "output_folder": str(out_root),
        "exported_count": len(results),
        "total_audio_files": total_audio_files,
        "error_count": len(errors),
        "tracks": results,
        "errors": errors,
        "sampler_preview_wav": str(sampler_path) if sampler_path else None,
        "sampler_chapters": sampler_chapters,
        "tracklist_csv": str(csv_path),
        "readme_txt": str(readme_path),
        "eula_txt": str(eula_path),
        "store_listing_txt": str(copy_path),
    }
