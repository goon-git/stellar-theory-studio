"""
Hybrid Drum One-Shot & Playable GM Drum Kit Engine
==================================================
Extracts multi-velocity, round-robin acoustic drum kits from:
  1. Hybrid Mode (default): Uses comped close-mic drum tracks inside QuickMix_AudioFiles.zip
     as high-accuracy onset & isolation triggers, then slices isolated hits straight out of
     the pro-mixed Deliverables/Drums Stem.wav.
  2. Polished Close-Mic Mode: Slices close-mic blends (Kick In+Out, Snare Top+Bottom, etc.)
     with gentle per-piece studio polish (HPF, tone shaping, soft tape punch).
  3. Dry Close-Mic Mode: Untouched close-mic slices.
  4. Stereo Stem Fallback: Spectral onset slicing & frequency-band classification when no
     close-mic tracks are available.

Auto-generates playable General MIDI (GM) mapped instrument presets:
  - `.sfz` (Sforzando / ARIA / LinuxSampler — free AU in Logic Pro)
  - `.dspreset` (Decent Sampler — free AU in Logic Pro)
  - GM note-prefixed WAV filenames (`036_C1_Kick_V3_Hard_RR1.wav`, etc.) for easy Logic
    Sampler drag-and-drop auto-mapping and instant e-kit / MIDI keyboard playability.
"""

from __future__ import annotations

import io
import math
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape as xml_escape

import numpy as np
import soundfile as sf
from scipy import signal

from stellar_common import find_zero_crossing, sanitize_filename

# Standard General MIDI (GM) Drum Map — universal for MIDI keyboards, e-kits & Logic Pro
GM_DRUM_MAP: dict[str, dict[str, Any]] = {
    "kick": {"note": 36, "note_name": "C1", "label": "Kick", "folder": "Kicks", "choke_group": 0, "max_len_s": 0.85},
    "snare": {"note": 38, "note_name": "D1", "label": "Snare", "folder": "Snares", "choke_group": 0, "max_len_s": 0.95},
    "hihat_closed": {"note": 42, "note_name": "F#1", "label": "HiHatClosed", "folder": "HiHats_Closed", "choke_group": 1, "max_len_s": 0.35},
    "hihat_open": {"note": 46, "note_name": "A#1", "label": "HiHatOpen", "folder": "HiHats_Open", "choke_group": 1, "max_len_s": 1.30},
    "tom": {"note": 45, "note_name": "A1", "label": "RackTom", "folder": "Toms", "choke_group": 0, "max_len_s": 1.25},
    "floor_tom": {"note": 41, "note_name": "F1", "label": "FloorTom", "folder": "Toms", "choke_group": 0, "max_len_s": 1.45},
    "perc": {"note": 39, "note_name": "D#1", "label": "Perc", "folder": "Perc", "choke_group": 0, "max_len_s": 0.70},
}

VELOCITY_TIER_NAMES = {
    1: ["Full"],
    2: ["Soft", "Hard"],
    3: ["Soft", "Med", "Hard"],
    4: ["Soft", "MedSoft", "MedHard", "Hard"],
}


@dataclass
class DrumHitCandidate:
    id: str
    song_name: str
    piece: str  # kick, snare, hihat_closed, hihat_open, tom, floor_tom, perc
    time_sec: float
    duration_sec: float
    peak_db: float
    brightness_hz: float
    velocity_score: float
    isolation_score: float
    vel_tier: int = 1
    vel_tier_name: str = "Full"
    rr_index: int = 1
    source_mode: str = "hybrid_mixed"
    drummer: str = ""
    # Internal audio reference (not serialized in JSON summary)
    audio: Optional[np.ndarray] = None
    sr: int = 44100

    def to_meta_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("audio", None)
        gm = GM_DRUM_MAP.get(self.piece, GM_DRUM_MAP["perc"])
        d["gm_note"] = gm["note"]
        d["gm_note_name"] = gm["note_name"]
        d["piece_label"] = gm["label"]
        return d


def _read_wav_from_zip(zip_path: str | Path, member: str) -> tuple[np.ndarray, int]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        raw = zf.read(member)
    data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    return data, int(sr)


def _resample_if_needed(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or dst_sr <= 0:
        return audio
    g = math.gcd(int(src_sr), int(dst_sr))
    return signal.resample_poly(audio.astype(np.float64), int(dst_sr) // g, int(src_sr) // g, axis=0).astype(np.float32)


def _align_offset_samples(ref_mono: np.ndarray, target_mono: np.ndarray, sr: int) -> int:
    """Estimate sample shift so target[i - offset] aligns with ref[i] (clamped +/- 2s)."""
    decim = max(1, sr // 4000)
    max_s = min(len(ref_mono), len(target_mono), sr * 40)
    if max_s < sr:
        return 0
    r = ref_mono[:max_s:decim].astype(np.float64)
    t = target_mono[:max_s:decim].astype(np.float64)
    r -= np.mean(r)
    t -= np.mean(t)
    n_fft = 1 << (len(r) + len(t) - 1).bit_length()
    cc = np.fft.irfft(np.fft.rfft(r, n=n_fft) * np.conj(np.fft.rfft(t, n=n_fft)), n=n_fft)
    max_lag = min(int(2.0 * (sr / decim)), len(r) // 2)
    pos_cc = cc[: max_lag + 1]
    neg_cc = cc[-max_lag:]
    bp = int(np.argmax(pos_cc))
    bn = int(np.argmax(neg_cc))
    lag_ds = bp if pos_cc[bp] >= neg_cc[bn] else (bn - max_lag)
    return int(lag_ds * decim)


def _detect_close_mic_onsets(mono: np.ndarray, sr: int, min_gap_sec: float = 0.085) -> tuple[np.ndarray, np.ndarray]:
    """
    Detect crisp drum hits on a close-mic channel using rectified RMS envelope + positive delta.
    Returns (sample_indices, local_peak_amplitudes).
    """
    if len(mono) < sr // 2:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)

    # Fast 4ms RMS envelope
    hop = max(64, int(round(sr * 0.004)))
    n_frames = len(mono) // hop
    if n_frames < 8:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)

    frames = mono[: n_frames * hop].reshape(n_frames, hop)
    env = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    max_env = float(np.max(env))
    if max_env < 1e-4:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)

    # Positive rise highlights true attacks even over decay tails
    rise = np.maximum(0.0, np.diff(env, prepend=0.0))
    noise_floor = float(np.percentile(env, 45))
    height = max(noise_floor * 2.8, max_env * 0.07)
    prom = max(noise_floor * 1.8, max_env * 0.04)
    min_dist = max(1, int(round(min_gap_sec * sr / hop)))

    peaks, _ = signal.find_peaks(rise, distance=min_dist, height=height * 0.45, prominence=prom * 0.45)
    if len(peaks) == 0:
        peaks, _ = signal.find_peaks(env, distance=min_dist, height=height, prominence=prom)

    # Refine each peak back to exact transient onset (where waveform first exceeds 12% of local peak)
    refined: list[int] = []
    amps: list[float] = []
    pre_win = int(round(0.015 * sr))
    post_win = int(round(0.025 * sr))
    for p in peaks:
        center = int(p * hop)
        lo = max(0, center - pre_win)
        hi = min(len(mono), center + post_win)
        seg = np.abs(mono[lo:hi])
        local_pk = float(np.max(seg)) if len(seg) else 0.0
        if local_pk < max_env * 0.06:
            continue
        above = np.flatnonzero(seg >= local_pk * 0.14)
        onset_idx = lo + int(above[0]) if len(above) else center
        refined.append(onset_idx)
        amps.append(local_pk)

    return np.asarray(refined, dtype=np.int64), np.asarray(amps, dtype=np.float32)


def _trim_drum_hit(
    audio: np.ndarray,
    sr: int,
    onset_idx: int,
    max_len_s: float,
    next_onset_idx: Optional[int] = None,
    pre_lookback_ms: float = 3.0,
) -> np.ndarray:
    """
    Slice one hit with a 3ms pre-transient lookback, natural decay-floor tail trim,
    and clean zero-crossing + micro fade-out so hits never click or cut off attacks.
    """
    n_total = audio.shape[0]
    lookback = int(round((pre_lookback_ms / 1000.0) * sr))
    s0 = max(0, onset_idx - lookback)
    s0 = find_zero_crossing(audio, s0, search_radius=min(32, max(8, lookback // 2)))

    max_end = min(n_total, s0 + int(round(max_len_s * sr)))
    if next_onset_idx is not None and next_onset_idx > onset_idx + int(0.05 * sr):
        # Stop cleanly 6ms before the next hit begins
        max_end = min(max_end, max(s0 + int(0.06 * sr), next_onset_idx - int(0.006 * sr)))

    seg = audio[s0:max_end].copy()
    if seg.shape[0] < int(0.04 * sr):
        return seg

    # Find natural decay floor (-52 dB below hit's own peak) using 10ms RMS windows
    mono = seg.mean(axis=1) if seg.ndim > 1 else seg
    win = max(64, int(round(0.01 * sr)))
    n_w = len(mono) // win
    if n_w > 6:
        w_rms = np.sqrt(np.mean(mono[: n_w * win].reshape(n_w, win) ** 2, axis=1) + 1e-12)
        pk_rms = float(np.max(w_rms))
        floor = pk_rms * (10.0 ** (-48.0 / 20.0))
        # Stay at least 70ms after onset before checking floor
        min_w = max(4, int(round(0.07 * sr / win)))
        quiet = np.flatnonzero(w_rms[min_w:] < floor)
        if len(quiet) > 0:
            cut_w = min_w + int(quiet[0]) + 2
            cut_n = min(seg.shape[0], cut_w * win)
            seg = seg[:cut_n].copy()

    # Tiny 1ms attack ramp only if s0 wasn't near zero, plus smooth 12-30ms tail fade-out
    fade_in = min(int(round(0.001 * sr)), seg.shape[0] // 8)
    if fade_in > 2:
        seg[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)[:, None]

    fade_out = min(int(round(0.025 * sr)), max(32, seg.shape[0] // 5))
    if fade_out > 4:
        curve = np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, fade_out, dtype=np.float32)) ** 2
        seg[-fade_out:] *= curve[:, None]

    return seg.astype(np.float32)


def _polish_close_mic_hit(hit: np.ndarray, sr: int, piece: str) -> np.ndarray:
    """Subtle, musical studio polish for dry close-mic hits (HPF + per-drum tone + soft tape warmth)."""
    arr = hit.astype(np.float64)
    nyq = sr * 0.5
    # High-pass rumble cleanup
    hpf_hz = 28.0 if piece == "kick" else (75.0 if piece in ("snare", "floor_tom") else (110.0 if piece == "tom" else 280.0))
    if hpf_hz < nyq * 0.8:
        sos_hp = signal.butter(2, hpf_hz / nyq, btype="highpass", output="sos")
        arr = signal.sosfilt(sos_hp, arr, axis=0)

    # Subtle gentle soft-clip / tape saturation for punch
    pk = float(np.max(np.abs(arr))) + 1e-12
    norm = arr / pk
    drive = 1.35 if piece in ("kick", "snare") else 1.15
    sat = np.tanh(norm * drive) / math.tanh(drive)
    return (sat * pk).astype(np.float32)


def _hit_spectral_centroid(hit: np.ndarray, sr: int) -> float:
    mono = hit.mean(axis=1) if hit.ndim > 1 else hit
    n = min(len(mono), int(0.12 * sr))
    if n < 64:
        return 1000.0
    seg = mono[:n] * np.hanning(n)
    mag = np.abs(np.fft.rfft(seg))
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    return float(np.sum(freqs * mag) / (np.sum(mag) + 1e-12))


def _hit_decay_duration_sec(hit: np.ndarray, sr: int) -> float:
    """Measure effective decay time (where RMS drops 24 dB below hit peak) — separates closed vs open hi-hat."""
    mono = hit.mean(axis=1) if hit.ndim > 1 else hit
    win = max(64, int(round(0.01 * sr)))
    n_w = len(mono) // win
    if n_w < 3:
        return len(mono) / float(sr)
    rms = np.sqrt(np.mean(mono[: n_w * win].reshape(n_w, win) ** 2, axis=1) + 1e-12)
    pk_idx = int(np.argmax(rms[: min(n_w, 12)]))
    pk_val = float(rms[pk_idx])
    thresh = pk_val * (10.0 ** (-22.0 / 20.0))
    below = np.flatnonzero(rms[pk_idx:] < thresh)
    if len(below) > 0:
        return float((pk_idx + int(below[0])) * win) / float(sr)
    return len(mono) / float(sr)


def _cluster_velocity_and_rr(
    hits: list[DrumHitCandidate],
    velocity_layers: int = 3,
    round_robins: int = 3,
) -> list[DrumHitCandidate]:
    """
    Select clean, non-fake velocity layers and round robins for a single drum piece.
    Ranks hits by real performance velocity (loudness + brightness) while preferring high isolation.
    """
    if not hits:
        return []

    # Keep the cleaner upper half by isolation score (always keep at least enough to fill layers)
    min_needed = velocity_layers * round_robins
    hits_sorted_iso = sorted(hits, key=lambda h: h.isolation_score, reverse=True)
    pool_size = max(min_needed * 2, min(len(hits_sorted_iso), max(12, int(len(hits_sorted_iso) * 0.65))))
    pool = hits_sorted_iso[:pool_size]

    # Sort pool by velocity_score (soft -> hard)
    pool.sort(key=lambda h: h.velocity_score)

    # Don't fake layers when few real hits exist (e.g. toms in a single song)
    actual_layers = min(velocity_layers, len(pool))
    if actual_layers > 1:
        vel_span = pool[-1].velocity_score - pool[0].velocity_score
        if vel_span < 0.08:
            actual_layers = 1

    tier_names = VELOCITY_TIER_NAMES.get(actual_layers, [f"V{i}" for i in range(1, actual_layers + 1)])
    selected: list[DrumHitCandidate] = []

    edges = np.linspace(0, len(pool), actual_layers + 1, dtype=int)
    for tier_idx in range(actual_layers):
        bucket = pool[edges[tier_idx] : edges[tier_idx + 1]]
        if not bucket:
            continue
        # Within each velocity tier, pick the most isolated hits as Round Robins
        bucket.sort(key=lambda h: h.isolation_score, reverse=True)
        chosen = bucket[:round_robins]
        for rr_i, hit in enumerate(chosen, start=1):
            hit.vel_tier = tier_idx + 1
            hit.vel_tier_name = tier_names[tier_idx]
            hit.rr_index = rr_i
            selected.append(hit)

    return selected


def extract_drum_hits_from_song(
    *,
    song_name: str,
    drums_stem_path: Optional[str] = None,
    quickmix_zip: Optional[str] = None,
    close_mic_drums: Optional[dict[str, list[str]]] = None,
    drummer: str = "",
    source_mode: str = "hybrid_mixed",
    velocity_layers: int = 3,
    round_robins: int = 3,
    target_sr: int = 44100,
) -> list[DrumHitCandidate]:
    """
    Extract isolated, velocity-tiered drum hits from one song.
    Supports `hybrid_mixed` (close-mic trigger -> mixed Drums Stem slice),
    `close_mic_polished`, `close_mic_dry`, and automatic `stereo_stem` fallback.
    """
    has_close_mics = bool(quickmix_zip and Path(quickmix_zip).is_file() and close_mic_drums)
    has_stem = bool(drums_stem_path and Path(drums_stem_path).is_file())

    if not has_close_mics and not has_stem:
        return []

    if has_close_mics and source_mode in ("hybrid_mixed", "close_mic_polished", "close_mic_dry"):
        return _extract_via_close_mics(
            song_name=song_name,
            drums_stem_path=drums_stem_path if has_stem else None,
            quickmix_zip=str(quickmix_zip),
            close_mic_drums=close_mic_drums or {},
            drummer=drummer,
            source_mode=source_mode if (has_stem or source_mode != "hybrid_mixed") else "close_mic_polished",
            velocity_layers=velocity_layers,
            round_robins=round_robins,
            target_sr=target_sr,
        )

    # Fallback: stereo drum stem onset detection + spectral classification
    return _extract_from_stereo_stem(
        song_name=song_name,
        drums_stem_path=str(drums_stem_path),
        drummer=drummer,
        velocity_layers=velocity_layers,
        round_robins=round_robins,
        target_sr=target_sr,
    )


def _extract_via_close_mics(
    *,
    song_name: str,
    drums_stem_path: Optional[str],
    quickmix_zip: str,
    close_mic_drums: dict[str, list[str]],
    drummer: str,
    source_mode: str,
    velocity_layers: int,
    round_robins: int,
    target_sr: int,
) -> list[DrumHitCandidate]:
    # Load close-mic groups (sum pairs like Kick In + Kick Out, Snare Top + Snare Bottom)
    piece_roles = ("kick", "snare", "hihat", "tom", "floor_tom")
    mic_tracks: dict[str, np.ndarray] = {}
    base_sr: Optional[int] = None

    for role in piece_roles:
        members = close_mic_drums.get(role) or []
        if not members:
            continue
        summed: Optional[np.ndarray] = None
        for mem in members:
            try:
                data, sr = _read_wav_from_zip(quickmix_zip, mem)
            except Exception:
                continue
            if base_sr is None:
                base_sr = sr
            elif sr != base_sr:
                data = _resample_if_needed(data, sr, base_sr)
            mono = data.mean(axis=1)
            if summed is None:
                summed = np.zeros_like(mono, dtype=np.float64)
            if len(mono) > len(summed):
                summed = np.pad(summed, (0, len(mono) - len(summed)))
            summed[: len(mono)] += mono
        if summed is not None and float(np.max(np.abs(summed))) > 1e-4:
            mic_tracks[role] = (summed / max(1, len(members))).astype(np.float32)

    if not mic_tracks or base_sr is None:
        return []

    # Optional overheads for stereo close-mic polish blend
    oh_stereo: Optional[np.ndarray] = None
    if source_mode == "close_mic_polished" and close_mic_drums.get("overhead"):
        oh_members = sorted(close_mic_drums["overhead"])[:2]
        oh_chans = []
        for mem in oh_members:
            try:
                d, sr = _read_wav_from_zip(quickmix_zip, mem)
                if sr != base_sr:
                    d = _resample_if_needed(d, sr, base_sr)
                oh_chans.append(d.mean(axis=1))
            except Exception:
                continue
        if len(oh_chans) == 2:
            min_l = min(len(oh_chans[0]), len(oh_chans[1]))
            oh_stereo = np.column_stack([oh_chans[0][:min_l], oh_chans[1][:min_l]]).astype(np.float32)
        elif len(oh_chans) == 1:
            oh_stereo = np.column_stack([oh_chans[0], oh_chans[0]]).astype(np.float32)

    # Load and time-align mixed Drums Stem if using hybrid_mixed mode
    mixed_stem: Optional[np.ndarray] = None
    stem_offset = 0
    if source_mode == "hybrid_mixed" and drums_stem_path:
        st_data, st_sr = sf.read(drums_stem_path, dtype="float32", always_2d=True)
        if st_sr != base_sr:
            st_data = _resample_if_needed(st_data, st_sr, base_sr)
        if st_data.shape[1] == 1:
            st_data = np.repeat(st_data, 2, axis=1)
        mixed_stem = st_data
        # Sum close mics to align precisely with mixed Drums Stem
        max_len = max(len(m) for m in mic_tracks.values())
        mic_sum = np.zeros(max_len, dtype=np.float32)
        for m in mic_tracks.values():
            mic_sum[: len(m)] += m
        stem_offset = _align_offset_samples(mixed_stem.mean(axis=1), mic_sum, base_sr)

    # Build fast normalized 10ms RMS envelopes for every close mic to score hit isolation
    env_hop = max(64, int(round(base_sr * 0.01)))
    mic_envs: dict[str, np.ndarray] = {}
    for role, m in mic_tracks.items():
        n_f = len(m) // env_hop
        if n_f < 4:
            continue
        e = np.sqrt(np.mean(m[: n_f * env_hop].reshape(n_f, env_hop) ** 2, axis=1) + 1e-12)
        p95 = float(np.percentile(e, 95)) + 1e-9
        mic_envs[role] = (e / p95).astype(np.float32)

    # Detect onsets per close mic and collect raw candidate hits
    all_onsets_union: list[int] = []
    role_onsets: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for role, m in mic_tracks.items():
        idxs, amps = _detect_close_mic_onsets(m, base_sr)
        role_onsets[role] = (idxs, amps)
        all_onsets_union.extend(int(i) for i in idxs)
    all_onsets_sorted = np.sort(np.unique(np.asarray(all_onsets_union, dtype=np.int64)))

    by_piece: dict[str, list[DrumHitCandidate]] = {}
    hit_counter = 0

    for role, (idxs, amps) in role_onsets.items():
        if len(idxs) == 0:
            continue
        max_amp = float(np.max(amps)) + 1e-9
        for onset_i, amp in zip(idxs, amps):
            onset_int = int(onset_i)
            ef = onset_int // env_hop

            # Score isolation: compare target mic's normalized burst vs max other mic within +/- 30ms
            self_e = float(np.max(mic_envs[role][max(0, ef - 1) : ef + 3])) if role in mic_envs else 1.0
            other_max = 0.0
            for other_r, oe in mic_envs.items():
                if other_r == role:
                    continue
                lo_e = max(0, ef - 3)
                hi_e = min(len(oe), ef + 4)
                if hi_e > lo_e:
                    other_max = max(other_max, float(np.max(oe[lo_e:hi_e])))

            isolation = float(self_e / (self_e + other_max * 1.15 + 1e-6))

            # Find next hit on ANY mic (for hybrid mixed) or same mic (for close mic) to avoid overlapping tails
            next_pos = int(np.searchsorted(all_onsets_sorted, onset_int + int(0.05 * base_sr)))
            next_any = int(all_onsets_sorted[next_pos]) if next_pos < len(all_onsets_sorted) else None

            # Determine audio source to slice
            if source_mode == "hybrid_mixed" and mixed_stem is not None:
                src_audio = mixed_stem
                slice_onset = onset_int + stem_offset
                slice_next = (next_any + stem_offset) if next_any is not None else None
                if slice_onset < 0 or slice_onset >= src_audio.shape[0] - int(0.05 * base_sr):
                    continue
            else:
                close_mono = mic_tracks[role]
                src_audio = np.column_stack([close_mono, close_mono]).astype(np.float32)
                if source_mode == "close_mic_polished" and oh_stereo is not None:
                    common = min(src_audio.shape[0], oh_stereo.shape[0])
                    src_audio[:common] = src_audio[:common] * 0.86 + oh_stereo[:common] * 0.24
                slice_onset = onset_int
                slice_next = next_any

            # Classify hi-hat into Closed vs Open based on close-mic decay length
            piece = role
            if role == "hihat":
                probe_seg = _trim_drum_hit(
                    np.column_stack([mic_tracks[role], mic_tracks[role]]),
                    base_sr,
                    onset_int,
                    max_len_s=1.2,
                    next_onset_idx=next_any,
                )
                decay_s = _hit_decay_duration_sec(probe_seg, base_sr)
                piece = "hihat_open" if decay_s >= 0.19 else "hihat_closed"

            gm_info = GM_DRUM_MAP.get(piece, GM_DRUM_MAP["perc"])
            hit_audio = _trim_drum_hit(
                src_audio,
                base_sr,
                slice_onset,
                max_len_s=float(gm_info["max_len_s"]),
                next_onset_idx=slice_next,
            )
            if hit_audio.shape[0] < int(0.04 * base_sr):
                continue

            if source_mode == "close_mic_polished":
                hit_audio = _polish_close_mic_hit(hit_audio, base_sr, piece)
            if target_sr and base_sr != target_sr:
                hit_audio = _resample_if_needed(hit_audio, base_sr, target_sr)
                hit_sr = target_sr
            else:
                hit_sr = base_sr

            pk_val = float(np.max(np.abs(hit_audio))) + 1e-12
            peak_db = 20.0 * math.log10(pk_val)
            centroid = _hit_spectral_centroid(hit_audio, hit_sr)
            # Combine normalized hit amplitude (75%) + brightness crack (25%) for real velocity score
            rel_amp = float(amp / max_amp)
            bright_norm = float(np.clip((centroid - 400.0) / 5000.0, 0.0, 1.0))
            vel_score = 0.78 * rel_amp + 0.22 * bright_norm

            hit_counter += 1
            cand = DrumHitCandidate(
                id=f"drum_{sanitize_filename(song_name)}_{piece}_{hit_counter:04d}",
                song_name=song_name,
                piece=piece,
                time_sec=round(onset_int / float(base_sr), 3),
                duration_sec=round(hit_audio.shape[0] / float(hit_sr), 3),
                peak_db=round(peak_db, 2),
                brightness_hz=round(centroid, 1),
                velocity_score=round(vel_score, 4),
                isolation_score=round(isolation, 3),
                source_mode=source_mode,
                drummer=drummer,
                audio=hit_audio,
                sr=hit_sr,
            )
            by_piece.setdefault(piece, []).append(cand)

    final_hits: list[DrumHitCandidate] = []
    for piece, plist in by_piece.items():
        final_hits.extend(_cluster_velocity_and_rr(plist, velocity_layers=velocity_layers, round_robins=round_robins))
    return final_hits


def _extract_from_stereo_stem(
    *,
    song_name: str,
    drums_stem_path: str,
    drummer: str,
    velocity_layers: int,
    round_robins: int,
    target_sr: int,
) -> list[DrumHitCandidate]:
    """Fallback drum one-shot extractor when only a stereo drum stem is available."""
    audio, sr = sf.read(drums_stem_path, dtype="float32", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    mono = audio.mean(axis=1)
    idxs, amps = _detect_close_mic_onsets(mono, sr, min_gap_sec=0.11)
    if len(idxs) == 0:
        return []

    max_amp = float(np.max(amps)) + 1e-9
    by_piece: dict[str, list[DrumHitCandidate]] = {}

    for i, (onset_i, amp) in enumerate(zip(idxs, amps)):
        onset_int = int(onset_i)
        next_i = int(idxs[i + 1]) if i + 1 < len(idxs) else None
        hit = _trim_drum_hit(audio, sr, onset_int, max_len_s=0.85, next_onset_idx=next_i)
        if hit.shape[0] < int(0.045 * sr):
            continue

        # Spectral band classification (Kick vs Snare vs Hi-Hat vs Perc)
        m_hit = hit.mean(axis=1)
        n_fft = min(2048, len(m_hit))
        spec = np.abs(np.fft.rfft(m_hit[:n_fft] * np.hanning(n_fft))) ** 2
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
        tot = float(np.sum(spec)) + 1e-12
        low_r = float(np.sum(spec[freqs < 160.0]) / tot)
        mid_r = float(np.sum(spec[(freqs >= 160.0) & (freqs < 2500.0)]) / tot)
        hi_r = float(np.sum(spec[freqs >= 3500.0]) / tot)
        decay_s = _hit_decay_duration_sec(hit, sr)

        if low_r >= 0.45:
            piece = "kick"
        elif hi_r >= 0.35 and low_r < 0.15:
            piece = "hihat_open" if decay_s >= 0.19 else "hihat_closed"
        elif mid_r >= 0.30:
            piece = "snare"
        else:
            piece = "perc"

        if target_sr and sr != target_sr:
            hit = _resample_if_needed(hit, sr, target_sr)
            hit_sr = target_sr
        else:
            hit_sr = sr

        pk_val = float(np.max(np.abs(hit))) + 1e-12
        centroid = _hit_spectral_centroid(hit, hit_sr)
        rel_amp = float(amp / max_amp)
        vel_score = 0.78 * rel_amp + 0.22 * float(np.clip((centroid - 400.0) / 5000.0, 0.0, 1.0))

        # Estimate isolation by how cleanly one frequency band dominates
        iso = float(max(low_r, mid_r, hi_r))
        cand = DrumHitCandidate(
            id=f"drum_{sanitize_filename(song_name)}_{piece}_{i + 1:04d}",
            song_name=song_name,
            piece=piece,
            time_sec=round(onset_int / float(sr), 3),
            duration_sec=round(hit.shape[0] / float(hit_sr), 3),
            peak_db=round(20.0 * math.log10(pk_val), 2),
            brightness_hz=round(centroid, 1),
            velocity_score=round(vel_score, 4),
            isolation_score=round(iso, 3),
            source_mode="stereo_stem",
            drummer=drummer,
            audio=hit,
            sr=hit_sr,
        )
        by_piece.setdefault(piece, []).append(cand)

    final_hits: list[DrumHitCandidate] = []
    for plist in by_piece.values():
        final_hits.extend(_cluster_velocity_and_rr(plist, velocity_layers=velocity_layers, round_robins=round_robins))
    return final_hits


def _velocity_ranges(n_layers: int) -> list[tuple[int, int]]:
    """Split MIDI velocity 1..127 into `n_layers` contiguous ranges."""
    if n_layers <= 1:
        return [(1, 127)]
    bounds = np.linspace(1, 128, n_layers + 1, dtype=int)
    ranges = []
    for i in range(n_layers):
        lo = int(bounds[i])
        hi = int(bounds[i + 1] - 1) if i < n_layers - 1 else 127
        ranges.append((lo, max(lo, hi)))
    return ranges


def write_sfz_kit(kit_path: Path, kit_name: str, mapped_samples: list[dict[str, Any]]) -> Path:
    """Write a standard GM-mapped .sfz drum kit (velocity layers + round robins + hi-hat choke)."""
    lines = [
        f"// {kit_name} — Generated by Stellar Theory Pack Generator",
        "// General MIDI (GM) Drum Map: C1(36) Kick, D1(38) Snare, F#1(42) Closed HH, A#1(46) Open HH, A1(45)/F1(41) Toms",
        "<control>",
        "default_path=",
        "",
        "<global>",
        "loop_mode=one_shot",
        "ampeg_release=0.04",
        "",
    ]

    # Group by (piece, vel_tier) to emit seq_length cleanly
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in mapped_samples:
        groups.setdefault((item["piece"], item["vel_tier"]), []).append(item)

    for (piece, _tier), entries in sorted(groups.items()):
        gm = GM_DRUM_MAP.get(piece, GM_DRUM_MAP["perc"])
        seq_len = len(entries)
        choke = gm["choke_group"]
        lines.append(f"<group> // {gm['label']} V{entries[0]['vel_tier']} ({entries[0]['vel_tier_name']})")
        lines.append(f"key={gm['note']}")
        lines.append(f"lovel={entries[0]['lovel']} hivel={entries[0]['hivel']}")
        if choke:
            lines.append(f"group={choke} off_by={choke} off_mode=normal")
        if seq_len > 1:
            lines.append(f"seq_length={seq_len}")
        for rr_idx, entry in enumerate(entries, start=1):
            rr_part = f" seq_position={rr_idx}" if seq_len > 1 else ""
            lines.append(f"<region> sample={entry['rel_path']}{rr_part}")
        lines.append("")

    kit_path.parent.mkdir(parents=True, exist_ok=True)
    kit_path.write_text("\n".join(lines), encoding="utf-8")
    return kit_path


def write_decent_sampler_kit(kit_path: Path, kit_name: str, mapped_samples: list[dict[str, Any]]) -> Path:
    """Write a Decent Sampler (.dspreset) XML drum kit ready for Logic Pro (free AU plugin)."""
    groups_xml: list[str] = []
    by_piece_tier: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in mapped_samples:
        by_piece_tier.setdefault((item["piece"], item["vel_tier"]), []).append(item)

    for (piece, _tier), entries in sorted(by_piece_tier.items()):
        gm = GM_DRUM_MAP.get(piece, GM_DRUM_MAP["perc"])
        seq_attr = ' seqMode="round_robin"' if len(entries) > 1 else ""
        choke_attr = ' tags="hihat" silencedByTags="hihat" silencingMode="fast"' if gm["choke_group"] == 1 else ""
        groups_xml.append(
            f'    <group name="{xml_escape(gm["label"])}_V{entries[0]["vel_tier"]}"{seq_attr}{choke_attr}>'
        )
        for rr_idx, entry in enumerate(entries, start=1):
            seq_pos = f' seqPosition="{rr_idx}"' if len(entries) > 1 else ""
            groups_xml.append(
                f'      <sample path="{xml_escape(entry["rel_path"])}" '
                f'rootNote="{gm["note"]}" loNote="{gm["note"]}" hiNote="{gm["note"]}" '
                f'loVel="{entry["lovel"]}" hiVel="{entry["hivel"]}"{seq_pos} />'
            )
        groups_xml.append("    </group>")

    xml = "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<DecentSampler minVersion=\"1.0.0\">",
            '  <ui width="640" height="220" bgColor="FF1E2025" layoutMode="relative">',
            '    <tab name="main">',
            f'      <label x="24" y="18" width="590" height="32" text="{xml_escape(kit_name)}" textColor="FFFAF9F5" textSize="24" hAlign="left" />',
            '      <label x="24" y="52" width="590" height="20" text="General MIDI Drum Map: C1 Kick | D1 Snare | F#1/A#1 Hi-Hat (Choke) | A1/F1 Toms" textColor="FFB4C6E7" textSize="12" hAlign="left" />',
            '      <labeled-knob x="28" y="92" width="90" textSize="13" textColor="FFEAE8E2" trackForegroundColor="FFD49488" trackBackgroundColor="FF3B3E48" label="Volume" type="float" minValue="0.0" maxValue="1.5" value="1.0">',
            '        <binding type="amp" level="instrument" position="0" parameter="AMP_VOLUME" />',
            "      </labeled-knob>",
            '      <labeled-knob x="148" y="92" width="90" textSize="13" textColor="FFEAE8E2" trackForegroundColor="FF82A0D6" trackBackgroundColor="FF3B3E48" label="Tone" type="float" minValue="800" maxValue="20000" value="18000">',
            '        <binding type="effect" level="instrument" position="0" parameter="FX_FILTER_FREQUENCY" />',
            "      </labeled-knob>",
            "    </tab>",
            "  </ui>",
            "  <effects>",
            '    <effect type="lowpass" frequency="18000" />',
            "  </effects>",
            "  <groups>",
            *groups_xml,
            "  </groups>",
            "</DecentSampler>",
            "",
        ]
    )
    kit_path.parent.mkdir(parents=True, exist_ok=True)
    kit_path.write_text(xml, encoding="utf-8")
    return kit_path


def export_drum_kit_bundle(
    *,
    hits: list[DrumHitCandidate],
    kit_dir: Path,
    kit_name: str,
    prefix: str = "ST",
    playable_dynamics: bool = True,
    bit_depth: int = 16,
    export_sfz: bool = True,
    export_dspreset: bool = True,
) -> dict[str, Any]:
    """
    Write velocity-tiered, round-robin drum hits + .sfz and .dspreset playable kit files.
    - When `playable_dynamics=True`: normalizes each drum piece together so Soft hits remain
      naturally quieter than Hard hits (ideal for MIDI keyboard / e-kit playability).
    - When `playable_dynamics=False`: peak-normalizes each hit individually to -1 dBFS
      (ideal for sample browser one-shot packs).
    """
    if not hits:
        return {"kit_name": kit_name, "sample_count": 0, "files": [], "sfz_path": None, "dspreset_path": None}

    kit_dir.mkdir(parents=True, exist_ok=True)
    samples_root = kit_dir / "Samples"
    ceiling = float(10.0 ** (-1.0 / 20.0))  # -1.0 dBFS
    subtype = "PCM_16" if bit_depth == 16 else "PCM_24"
    safe_prefix = sanitize_filename(prefix, fallback="ST")

    # Compute group normalization gain per drum piece (for natural playable dynamics)
    piece_max_peak: dict[str, float] = {}
    piece_tiers: dict[str, set[int]] = {}
    for h in hits:
        if h.audio is None:
            continue
        pk = float(np.max(np.abs(h.audio)))
        piece_max_peak[h.piece] = max(piece_max_peak.get(h.piece, 0.0), pk)
        piece_tiers.setdefault(h.piece, set()).add(h.vel_tier)

    # Map each piece's actual tier indices to MIDI 1..127 velocity zones
    piece_vel_map: dict[tuple[str, int], tuple[int, int]] = {}
    for piece, tiers in piece_tiers.items():
        ordered = sorted(tiers)
        ranges = _velocity_ranges(len(ordered))
        for t_val, (lo, hi) in zip(ordered, ranges):
            piece_vel_map[(piece, t_val)] = (lo, hi)

    written_files: list[str] = []
    mapped_samples: list[dict[str, Any]] = []

    for h in hits:
        if h.audio is None:
            continue
        gm = GM_DRUM_MAP.get(h.piece, GM_DRUM_MAP["perc"])
        arr = np.ascontiguousarray(h.audio, dtype=np.float32)

        if playable_dynamics:
            ref_pk = piece_max_peak.get(h.piece, 0.0)
            gain = (ceiling / ref_pk) if ref_pk > 1e-6 else 1.0
        else:
            local_pk = float(np.max(np.abs(arr)))
            gain = (ceiling / local_pk) if local_pk > 1e-6 else 1.0

        scaled = np.clip(arr * gain, -ceiling, ceiling).astype(np.float32)
        if bit_depth == 16:
            rng = np.random.default_rng(101)
            lsb = 1.0 / 32768.0
            dither = (rng.uniform(-lsb, lsb, size=scaled.shape) + rng.uniform(-lsb, lsb, size=scaled.shape)).astype(np.float32)
            scaled = np.clip(scaled + dither, -1.0, 0.999969).astype(np.float32)

        lovel, hivel = piece_vel_map.get((h.piece, h.vel_tier), (1, 127))
        sub_folder = gm["folder"]
        fname = (
            f"{gm['note']:03d}_{gm['note_name']}_{safe_prefix}_{gm['label']}_"
            f"V{h.vel_tier}_{h.vel_tier_name}_RR{h.rr_index}.wav"
        )
        out_path = samples_root / sub_folder / fname
        out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_path), scaled, h.sr, subtype=subtype, format="WAV")
        written_files.append(str(out_path))

        rel_path = f"Samples/{sub_folder}/{fname}"
        mapped_samples.append(
            {
                "piece": h.piece,
                "vel_tier": h.vel_tier,
                "vel_tier_name": h.vel_tier_name,
                "rr_index": h.rr_index,
                "lovel": lovel,
                "hivel": hivel,
                "rel_path": rel_path,
                "abs_path": str(out_path),
                "song_name": h.song_name,
                "gm_note": gm["note"],
                "gm_note_name": gm["note_name"],
                "duration_sec": h.duration_sec,
            }
        )

    safe_kit = sanitize_filename(kit_name, fallback="Stellar_Drum_Kit")
    sfz_path = write_sfz_kit(kit_dir / f"{safe_kit}.sfz", kit_name, mapped_samples) if export_sfz else None
    ds_path = write_decent_sampler_kit(kit_dir / f"{safe_kit}.dspreset", kit_name, mapped_samples) if export_dspreset else None

    return {
        "kit_name": kit_name,
        "kit_dir": str(kit_dir),
        "sample_count": len(mapped_samples),
        "pieces": sorted({m["piece"] for m in mapped_samples}),
        "sfz_path": str(sfz_path) if sfz_path else None,
        "dspreset_path": str(ds_path) if ds_path else None,
        "samples": mapped_samples,
        "files": written_files,
    }
