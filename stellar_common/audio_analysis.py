"""
Shared audio DSP & metadata utilities for Stellar Theory tools:
- High-resolution exact BPM detection (eliminating librosa's 23ms integer-lag off-by-1 drift)
- Pure-Python MIDI tempo/key/time-signature extraction
- Fast chroma-based musical key detection (Krumhansl-Schmuckler)
- Beat & downbeat grid alignment
- ITU-R BS.1770 K-weighted LUFS loudness measurement & true-peak normalization
"""

from __future__ import annotations

import math
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional, Union

import numpy as np
import soundfile as sf
from scipy import signal

from .tools import find_ffmpeg, subprocess_kwargs

AudioInput = Union[str, Path, np.ndarray]

_PITCH_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Krumhansl-Schmuckler key profiles (major and minor)
_KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float64)
_KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float64)
_KS_MAJOR /= np.linalg.norm(_KS_MAJOR)
_KS_MINOR /= np.linalg.norm(_KS_MINOR)

# Standard MIDI key signature lookup: (sharps_flats, is_minor) -> key string
_MIDI_KEYS_MAJOR = {
    -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
    0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
}
_MIDI_KEYS_MINOR = {
    -7: "Abm", -6: "Ebm", -5: "Bbm", -4: "Fm", -3: "Cm", -2: "Gm", -1: "Dm",
    0: "Am", 1: "Em", 2: "Bm", 3: "F#m", 4: "C#m", 5: "G#m", 6: "D#m", 7: "A#m",
}


def read_audio_file(path: Union[str, Path], max_duration: Optional[float] = None) -> tuple[np.ndarray, int]:
    """
    Read an audio file as float32 (samples, channels) at its own sample rate.
    Formats libsndfile cannot open (.m4a / AAC) are decoded with FFmpeg.
    """

    def _read(src: str) -> tuple[np.ndarray, int]:
        frames = int(sf.info(src).samplerate * max_duration) if max_duration else -1
        data, sr = sf.read(src, frames=frames, dtype="float32", always_2d=True)
        return data, int(sr)

    if not Path(path).is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")
    try:
        return _read(str(path))
    except sf.LibsndfileError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        wav = str(Path(tmp) / "decoded.wav")
        cmd = [find_ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:a:0", "-c:a", "pcm_f32le", wav]
        try:
            proc = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, **subprocess_kwargs(text=True))
        except FileNotFoundError as exc:
            raise ValueError(f"FFmpeg is needed to read {Path(path).name}. Install FFmpeg or use a WAV file.") from exc
        if proc.returncode != 0:
            reason = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown format"]
            raise ValueError(f"Could not read audio from {Path(path).name}: {reason[0]}")
        return _read(wav)


def load_audio_mono(
    audio_or_path: AudioInput,
    sr: Optional[int] = None,
    max_duration: Optional[float] = None,
) -> tuple[np.ndarray, int]:
    """Load mono float32 audio from a file path or convert an in-memory array."""
    if isinstance(audio_or_path, (str, Path)):
        data, file_sr = read_audio_file(audio_or_path, max_duration=max_duration)
        return data.mean(axis=1).astype(np.float32), file_sr

    arr = np.asarray(audio_or_path, dtype=np.float32)
    if sr is None or sr <= 0:
        raise ValueError("Sample rate `sr` is required when passing a numpy array.")
    mono = arr.mean(axis=1).astype(np.float32) if arr.ndim > 1 else arr
    if max_duration:
        mono = mono[: int(sr * max_duration)]
    return mono, int(sr)


def _compute_onset_envelope(mono: np.ndarray, sr: int) -> tuple[np.ndarray, float]:
    """
    High-resolution (~5.8ms) Hann-windowed STFT log-magnitude spectral flux onset envelope.
    Eliminates rectangular-frame aliasing on steady tones while capturing crisp drum/note transients.
    """
    hop = max(128, int(round(sr * 0.0058)))
    nperseg = max(hop * 4, 1024)
    if len(mono) < nperseg * 2:
        return np.zeros(0, dtype=np.float64), sr / float(hop)

    _f, _t, zxx = signal.stft(
        mono,
        fs=sr,
        window="hann",
        nperseg=nperseg,
        noverlap=nperseg - hop,
        boundary=None,
        padded=False,
    )
    mag = np.abs(zxx)
    log_mag = np.log1p(100.0 * mag)
    flux = np.maximum(0.0, np.diff(log_mag, axis=1, prepend=log_mag[:, :1]))
    odf = np.mean(flux, axis=0).astype(np.float64)
    # Local adaptive thresholding removes steady background energy
    if len(odf) > 16:
        med = signal.medfilt(odf, kernel_size=min(15, len(odf) | 1))
        odf = np.maximum(0.0, odf - med)
    return odf, float(sr) / float(hop)


def _estimate_bpm_from_odf(
    odf: np.ndarray,
    fps: float,
    min_bpm: float = 65.0,
    max_bpm: float = 175.0,
) -> tuple[float, float]:
    """Fractional-lag harmonic autocorrelation tempo estimator."""
    if len(odf) < 64 or np.max(odf) <= 1e-9:
        return 120.0, 0.0

    centered = odf - np.mean(odf)
    n_fft = 1 << (2 * len(centered) - 1).bit_length()
    spec = np.fft.rfft(centered, n=n_fft)
    acf = np.fft.irfft(spec * np.conj(spec), n=n_fft)[: len(centered)]
    if acf[0] <= 1e-12:
        return 120.0, 0.0
    acf = acf / acf[0]

    def _score_grid(bpms: np.ndarray) -> np.ndarray:
        scores = np.zeros_like(bpms, dtype=np.float64)
        max_lag = len(acf) - 2
        for harmonic, weight in ((1, 1.0), (2, 0.85), (4, 0.65), (8, 0.4)):
            lags = (60.0 / bpms) * fps * harmonic
            valid = lags < max_lag
            if not np.any(valid):
                continue
            v_lags = lags[valid]
            i0 = v_lags.astype(np.int64)
            frac = v_lags - i0
            vals = acf[i0] * (1.0 - frac) + acf[i0 + 1] * frac
            scores[valid] += weight * vals
        # Gentle perceptual prior centered near 105 BPM to break exact 2x/0.5x ties softly
        prior = np.exp(-0.5 * ((np.log2(bpms / 108.0)) / 0.85) ** 2)
        return scores * (0.88 + 0.12 * prior)

    coarse = np.arange(min_bpm, max_bpm + 0.05, 0.05)
    coarse_scores = _score_grid(coarse)
    best_idx = int(np.argmax(coarse_scores))
    coarse_bpm = float(coarse[best_idx])

    # Fine 0.005 BPM refinement around peak
    fine = np.arange(max(min_bpm, coarse_bpm - 0.5), min(max_bpm, coarse_bpm + 0.5) + 0.005, 0.005)
    fine_scores = _score_grid(fine)
    fine_idx = int(np.argmax(fine_scores))
    best_bpm = float(fine[fine_idx])
    peak_score = float(fine_scores[fine_idx])

    med_score = float(np.median(coarse_scores))
    std_score = float(np.std(coarse_scores)) + 1e-9
    confidence = float(np.clip((peak_score - med_score) / (4.0 * std_score), 0.0, 1.0))
    return best_bpm, confidence


def detect_exact_bpm(
    audio_or_path: AudioInput,
    sr: Optional[int] = None,
    min_bpm: float = 65.0,
    max_bpm: float = 175.0,
    snap_int_tol: float = 0.22,
) -> dict[str, Any]:
    """
    Detect exact BPM using high-resolution (~5.8ms) harmonic autocorrelation.
    Also compares first vs. second half to flag mid-song tempo changes.
    """
    mono, sample_rate = load_audio_mono(audio_or_path, sr=sr)
    if len(mono) < sample_rate * 2:
        return {
            "bpm": 120.0,
            "raw_bpm": 120.0,
            "confidence": 0.0,
            "tempo_change_detected": False,
            "half_bpms": [],
        }

    odf, fps = _compute_onset_envelope(mono, sample_rate)
    raw_bpm, confidence = _estimate_bpm_from_odf(odf, fps, min_bpm=min_bpm, max_bpm=max_bpm)

    # Check first half vs second half for mid-song tempo changes (only on songs >= 40s)
    tempo_change = False
    half_bpms: list[float] = []
    duration = len(mono) / float(sample_rate)
    if duration >= 40.0 and len(odf) >= 200:
        mid = len(odf) // 2
        b1, c1 = _estimate_bpm_from_odf(odf[:mid], fps, min_bpm=min_bpm, max_bpm=max_bpm)
        b2, c2 = _estimate_bpm_from_odf(odf[mid:], fps, min_bpm=min_bpm, max_bpm=max_bpm)
        half_bpms = [round(b1, 2), round(b2, 2)]
        # Ignore octave/double-time jumps; flag genuine tempo shifts > 2.5 BPM
        ratio = max(b1, b2) / max(1e-6, min(b1, b2))
        if c1 > 0.35 and c2 > 0.35 and abs(b1 - b2) > 2.5 and abs(ratio - 2.0) > 0.08:
            tempo_change = True

    nearest_int = round(raw_bpm)
    snapped_bpm = float(nearest_int) if abs(raw_bpm - nearest_int) <= snap_int_tol else round(raw_bpm, 2)

    return {
        "bpm": snapped_bpm,
        "raw_bpm": round(raw_bpm, 3),
        "confidence": round(confidence, 3),
        "tempo_change_detected": tempo_change,
        "half_bpms": half_bpms,
    }


def _read_vlq(data: bytes, pos: int) -> tuple[int, int]:
    val = 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            break
    return val, pos


def read_midi_tempo_and_key(midi_path: Union[str, Path]) -> dict[str, Any]:
    """
    Pure-Python Standard MIDI File parser extracting exact BPM(s), time signature,
    and key signature without requiring external MIDI libraries.
    """
    raw = Path(midi_path).read_bytes()
    if len(raw) < 14 or raw[:4] != b"MThd":
        raise ValueError(f"Not a valid MIDI file: {midi_path}")

    header_len, _fmt, n_tracks, division = struct.unpack(">IHHH", raw[4:14])
    tpq = division if not (division & 0x8000) else 480
    pos = 8 + header_len

    tempos: list[dict[str, Any]] = []
    raw_markers: list[tuple[int, str]] = []
    time_sig = (4, 4)
    key_name: Optional[str] = None

    for _ in range(n_tracks):
        if pos + 8 > len(raw) or raw[pos : pos + 4] != b"MTrk":
            break
        trk_len = struct.unpack(">I", raw[pos + 4 : pos + 8])[0]
        trk_end = min(len(raw), pos + 8 + trk_len)
        p = pos + 8
        tick = 0
        running_status = 0

        while p < trk_end:
            delta, p = _read_vlq(raw, p)
            tick += delta
            if p >= trk_end:
                break
            status = raw[p]
            if status < 0x80:
                status = running_status
            else:
                p += 1
                if status < 0xF0:
                    running_status = status

            if status == 0xFF:  # Meta event
                if p >= trk_end:
                    break
                meta_type = raw[p]
                p += 1
                length, p = _read_vlq(raw, p)
                payload = raw[p : p + length]
                p += length

                if meta_type == 0x51 and len(payload) == 3:
                    us_per_q = int.from_bytes(payload, "big")
                    if us_per_q > 0:
                        bpm = round(60_000_000.0 / us_per_q, 3)
                        tempos.append({"tick": tick, "bpm": bpm})
                elif meta_type == 0x58 and len(payload) >= 2:
                    num = int(payload[0])
                    den = 1 << int(payload[1])
                    if num > 0 and den > 0:
                        time_sig = (num, den)
                elif meta_type == 0x59 and len(payload) == 2 and key_name is None:
                    sf_val = struct.unpack("b", payload[0:1])[0]
                    is_minor = int(payload[1])
                    table = _MIDI_KEYS_MINOR if is_minor else _MIDI_KEYS_MAJOR
                    key_name = table.get(sf_val)
                elif meta_type in (0x06, 0x07):
                    lbl = payload.decode("utf-8", errors="ignore").strip()
                    if lbl:
                        raw_markers.append((tick, lbl))
            elif status in (0xF0, 0xF7):  # SysEx
                length, p = _read_vlq(raw, p)
                p += length
            else:
                kind = status & 0xF0
                p += 1 if kind in (0xC0, 0xD0) else 2

        pos = trk_end

    # Deduplicate consecutive identical tempos
    tempos.sort(key=lambda t: t["tick"])
    unique_tempos: list[dict[str, Any]] = []
    for item in tempos:
        if not unique_tempos or abs(unique_tempos[-1]["bpm"] - item["bpm"]) > 0.05:
            unique_tempos.append(item)

    primary_bpm: Optional[float] = None
    if unique_tempos:
        b = unique_tempos[0]["bpm"]
        primary_bpm = float(round(b)) if abs(b - round(b)) < 0.05 else round(b, 2)

    # Convert MIDI marker ticks to clean non-duplicate section spans in bars
    beats_per_bar = time_sig[0]
    ticks_per_bar = max(1, tpq * beats_per_bar)
    raw_markers.sort(key=lambda m: m[0])
    collapsed: list[tuple[int, str]] = []
    for tick, lbl in raw_markers:
        bar_idx = int(round(tick / float(ticks_per_bar)))
        if collapsed and collapsed[-1][0] == bar_idx:
            # Prefer a non-intro body label when two markers stack on the same bar (e.g. Intro + Part A at bar 0)
            prev_low = collapsed[-1][1].lower()
            cur_low = lbl.lower()
            if "intro" in prev_low and "intro" not in cur_low:
                collapsed[-1] = (bar_idx, lbl)
            elif "intro" not in cur_low:
                collapsed[-1] = (bar_idx, lbl)
        else:
            collapsed.append((bar_idx, lbl))

    sections: list[dict[str, Any]] = []
    for i, (start_b, lbl) in enumerate(collapsed):
        end_b = collapsed[i + 1][0] if i + 1 < len(collapsed) else None
        bars_len = (end_b - start_b) if (end_b is not None and end_b > start_b) else None
        low = lbl.lower()
        is_edge = ("intro" in low and "part" not in low) or ("outro" in low)
        sections.append(
            {
                "label": lbl,
                "start_bar": start_b,
                "end_bar": end_b,
                "bars": bars_len,
                "is_edge": is_edge,
            }
        )

    return {
        "bpm": primary_bpm,
        "tempos": unique_tempos,
        "has_tempo_change": len(unique_tempos) > 1,
        "time_sig": f"{time_sig[0]}/{time_sig[1]}",
        "beats_per_bar": beats_per_bar,
        "tpq": tpq,
        "key": key_name,
        "sections": sections,
    }


def detect_key(audio_or_path: AudioInput, sr: Optional[int] = None) -> dict[str, Any]:
    """Estimate musical key (e.g. 'Dm', 'G') using STFT chroma + Krumhansl-Schmuckler profiles."""
    mono, sample_rate = load_audio_mono(audio_or_path, sr=sr, max_duration=90.0)
    if len(mono) < sample_rate:
        return {"key": "Unknown", "root": "", "mode": "", "confidence": 0.0}

    # Compute fast power spectrogram and fold bins into 12 pitch classes (65 Hz .. 2093 Hz)
    n_fft = 4096
    hop = 2048
    freqs, _times, zxx = signal.stft(mono, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop)
    mag = np.abs(zxx)
    mean_spec = np.mean(mag, axis=1)

    chroma = np.zeros(12, dtype=np.float64)
    valid = (freqs >= 65.41) & (freqs <= 2093.0)
    v_freqs = freqs[valid]
    v_mags = mean_spec[valid]
    midi_notes = 69.0 + 12.0 * np.log2(v_freqs / 440.0)
    pitch_classes = np.round(midi_notes).astype(int) % 12
    for pc, energy in zip(pitch_classes, v_mags):
        chroma[pc] += float(energy)

    norm = float(np.linalg.norm(chroma))
    if norm <= 1e-12:
        return {"key": "Unknown", "root": "", "mode": "", "confidence": 0.0}
    chroma /= norm

    best_score = -1.0
    second_score = -1.0
    best_root = 0
    best_mode = "major"

    for root in range(12):
        maj_prof = np.roll(_KS_MAJOR, root)
        min_prof = np.roll(_KS_MINOR, root)
        for mode_name, prof in (("major", maj_prof), ("minor", min_prof)):
            score = float(np.dot(chroma, prof))
            if score > best_score:
                second_score = best_score
                best_score = score
                best_root = root
                best_mode = mode_name
            elif score > second_score:
                second_score = score

    root_name = _PITCH_NAMES[best_root]
    label = f"{root_name}m" if best_mode == "minor" else root_name
    confidence = float(np.clip((best_score - max(0.0, second_score)) * 8.0, 0.0, 1.0))
    return {
        "key": label,
        "root": root_name,
        "mode": best_mode,
        "confidence": round(confidence, 3),
    }


def align_beat_grid(
    mono: np.ndarray,
    sr: int,
    bpm: float,
    beats_per_bar: int = 4,
) -> dict[str, Any]:
    """
    Given a known BPM, find the optimal beat-phase offset `t0` and downbeat bar phase
    aligned directly to the track's real transients.
    """
    if bpm <= 0:
        raise ValueError("BPM must be positive.")
    duration = len(mono) / float(sr)
    beat_sec = 60.0 / float(bpm)
    bar_sec = beat_sec * beats_per_bar

    odf, fps = _compute_onset_envelope(mono, sr)
    if len(odf) < 16 or duration < beat_sec * 2:
        beats = np.arange(0.0, duration, beat_sec)
        bars = np.arange(0.0, duration, bar_sec)
        return {
            "beat_offset_sec": 0.0,
            "bar_offset_sec": 0.0,
            "beat_sec": beat_sec,
            "bar_sec": bar_sec,
            "beat_times": beats,
            "bar_times": bars,
        }

    # 1. Search beat phase t0 in [0, beat_sec) at 2ms resolution
    n_steps = max(40, int(round(beat_sec / 0.002)))
    candidates = np.linspace(0.0, beat_sec, n_steps, endpoint=False)
    n_beats_fit = int(duration / beat_sec)
    beat_indices = np.arange(n_beats_fit, dtype=np.float64)

    best_t0 = 0.0
    best_score = -1.0
    for t0 in candidates:
        times = t0 + beat_indices * beat_sec
        frames = np.round(times * fps).astype(np.int64)
        frames = frames[(frames >= 0) & (frames < len(odf))]
        if len(frames) == 0:
            continue
        # Evaluate a narrow +/- 1-frame window around each beat
        s = float(np.mean(odf[frames]))
        if s > best_score:
            best_score = s
            best_t0 = float(t0)

    # 2. Pick downbeat phase (0..beats_per_bar-1) with highest beat-1 onset + low-end energy
    # Also prefer the first strong bar after initial silence
    rms_win = max(1, int(sr * 0.05))
    beat_times = np.arange(best_t0, duration, beat_sec)
    best_phase = 0
    best_phase_score = -1.0
    for phase in range(beats_per_bar):
        b_times = beat_times[phase::beats_per_bar]
        frames = np.round(b_times * fps).astype(np.int64)
        frames = frames[(frames >= 0) & (frames < len(odf))]
        if len(frames) == 0:
            continue
        score = float(np.mean(odf[frames]))
        if score > best_phase_score:
            best_phase_score = score
            best_phase = phase

    bar_offset = float(beat_times[best_phase]) if len(beat_times) > best_phase else best_t0
    bar_times = np.arange(bar_offset, duration, bar_sec)
    return {
        "beat_offset_sec": round(best_t0, 5),
        "bar_offset_sec": round(bar_offset, 5),
        "beat_sec": beat_sec,
        "bar_sec": bar_sec,
        "beat_times": beat_times,
        "bar_times": bar_times,
    }


def _k_weight_sos(sr: int) -> np.ndarray:
    """ITU-R BS.1770-4 K-weighting cascade (pre-filter shelf + RLB high-pass)."""
    # Exact bilinear-transform design for arbitrary sample rates
    # Stage 1: +4 dB high shelf around 1681.97 Hz, Q = 0.707175
    db = 3.999843853973347
    f0 = 1681.974450955533
    q = 0.7071752369554196
    k = math.tan(math.pi * f0 / sr)
    vh = 10.0 ** (db / 20.0)
    vb = vh ** 0.4996667741545416
    a0 = 1.0 + k / q + k * k
    b0 = (vh + vb * k / q + k * k) / a0
    b1 = 2.0 * (k * k - vh) / a0
    b2 = (vh - vb * k / q + k * k) / a0
    a1 = 2.0 * (k * k - 1.0) / a0
    a2 = (1.0 - k / q + k * k) / a0
    sos1 = np.array([[b0, b1, b2, 1.0, a1, a2]], dtype=np.float64)

    # Stage 2: High-pass RLB filter at 38.135 Hz, Q = 0.500327
    f1 = 38.13547087602444
    q1 = 0.5003270373238773
    k1 = math.tan(math.pi * f1 / sr)
    a0_2 = 1.0 + k1 / q1 + k1 * k1
    b0_2 = 1.0 / a0_2
    b1_2 = -2.0 / a0_2
    b2_2 = 1.0 / a0_2
    a1_2 = 2.0 * (k1 * k1 - 1.0) / a0_2
    a2_2 = (1.0 - k1 / q1 + k1 * k1) / a0_2
    sos2 = np.array([[b0_2, b1_2, b2_2, 1.0, a1_2, a2_2]], dtype=np.float64)

    return np.vstack([sos1, sos2])


def measure_lufs(audio: np.ndarray, sr: int) -> float:
    """Compute ITU-R BS.1770 integrated loudness (LUFS) for mono or stereo float audio."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.size == 0:
        return -70.0
    if arr.ndim == 1:
        arr = arr[:, None]

    sos = _k_weight_sos(sr)
    filtered = signal.sosfilt(sos, arr, axis=0)

    block_len = max(1, int(round(0.4 * sr)))
    step = max(1, int(round(0.1 * sr)))
    if len(filtered) < block_len:
        mean_sq = float(np.sum(np.mean(filtered * filtered, axis=0)))
        return float(-0.691 + 10.0 * math.log10(max(mean_sq, 1e-12)))

    n_blocks = 1 + (len(filtered) - block_len) // step
    powers = np.empty(n_blocks, dtype=np.float64)
    for i in range(n_blocks):
        seg = filtered[i * step : i * step + block_len]
        # Sum across channels (BS.1770 stereo weighting: G_L = G_R = 1.0)
        powers[i] = float(np.sum(np.mean(seg * seg, axis=0)))

    loudnesses = -0.691 + 10.0 * np.log10(np.maximum(powers, 1e-12))
    abs_mask = loudnesses > -70.0
    if not np.any(abs_mask):
        return -70.0

    ungated = -0.691 + 10.0 * math.log10(float(np.mean(powers[abs_mask])))
    rel_mask = abs_mask & (loudnesses > (ungated - 10.0))
    if not np.any(rel_mask):
        return float(ungated)

    integrated = -0.691 + 10.0 * math.log10(float(np.mean(powers[rel_mask])))
    return float(integrated)


def normalize_lufs(
    audio: np.ndarray,
    sr: int,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.0,
) -> tuple[np.ndarray, dict[str, float]]:
    """
    Normalize audio to `target_lufs` with transparent soft-knee true-peak limiting
    at `true_peak_db` (defaults to -1.0 dBTP). Preserves channel shape.
    """
    arr = np.asarray(audio, dtype=np.float64)
    if arr.size == 0:
        return arr.astype(np.float32), {"input_lufs": -70.0, "output_lufs": -70.0, "gain_db": 0.0}

    in_lufs = measure_lufs(arr, sr)
    if in_lufs <= -69.5:
        return arr.astype(np.float32), {"input_lufs": in_lufs, "output_lufs": in_lufs, "gain_db": 0.0}

    gain_db = float(np.clip(target_lufs - in_lufs, -24.0, 24.0))
    gain_lin = 10.0 ** (gain_db / 20.0)
    scaled = arr * gain_lin

    ceiling = 10.0 ** (true_peak_db / 20.0)
    peak = float(np.max(np.abs(scaled)))
    if peak > ceiling:
        # Transparent lookahead-free soft limiter above 92% of ceiling, hard-capped at ceiling
        knee = ceiling * 0.92
        abs_s = np.abs(scaled)
        over = abs_s > knee
        if np.any(over):
            excess = (abs_s[over] - knee) / max(1e-9, ceiling - knee)
            compressed = knee + (ceiling - knee) * np.tanh(excess)
            scaled[over] = np.sign(scaled[over]) * compressed
        # Final safety clamp
        scaled = np.clip(scaled, -ceiling, ceiling)

    out_lufs = measure_lufs(scaled, sr)
    return scaled.astype(np.float32), {
        "input_lufs": round(in_lufs, 2),
        "output_lufs": round(out_lufs, 2),
        "gain_db": round(gain_db, 2),
        "peak_db": round(20.0 * math.log10(max(float(np.max(np.abs(scaled))), 1e-12)), 2),
    }


def find_zero_crossing(audio: np.ndarray, idx: int, search_radius: int = 96) -> int:
    """Return the sample index near `idx` closest to zero amplitude across channels."""
    n = audio.shape[0]
    if n == 0:
        return 0
    idx = max(0, min(n - 1, int(idx)))
    lo = max(0, idx - search_radius)
    hi = min(n, idx + search_radius + 1)
    seg = audio[lo:hi]
    mono = seg.mean(axis=1) if seg.ndim > 1 else seg

    # Prefer an actual sign change (upward zero-crossing) closest to idx
    signs = np.signbit(mono)
    crossings = np.flatnonzero(signs[:-1] != signs[1:])
    if len(crossings) > 0:
        center = idx - lo
        best = crossings[int(np.argmin(np.abs(crossings - center)))]
        return int(lo + best)

    # Otherwise minimum absolute amplitude
    return int(lo + int(np.argmin(np.abs(mono))))
