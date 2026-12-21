"""
Core DSP Calibration Engine for Rough Mix & Logic Pro Template Generator.

Pipeline:
  1. Multitrack & Reference Stem Loading (folder mode OR direct Musiversal song mode)
  2. 2-Stage Track Fader, Stereo Pan & Polarity Recovery (FFT latency alignment + signed
     Ridge least-squares + phase-invariant 15ms envelope NNLS fallback)
  3. Per-Bus Analysis (ITU-R BS.1770-4 LUFS, True Peak, Crest Factor, 1/3-octave spectrum,
     Mid/Side ratio, Sub-120Hz phase correlation)
  4. Relative LUFS Bus Leveling + Safe Headroom Staging (-6.0 dBFS True Peak default)
  5. Analytical RBJ 8-Band Logic Channel EQ Curve Fitting (±4 dB & Q 0.5-2.5 safety caps)
  6. Crest-Factor Bus Compression (+2.5 dB post-master headroom buffer) & M/S Stereo Width
  7. Offline Rendering via pedalboard (built-in DSP or TDR Nova VST3) + Loudness-Matched A/B
"""

from __future__ import annotations

import io
import math
import re
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pedalboard as pb
import pyloudnorm as pyln
import soundfile as sf
from scipy import optimize, signal

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stellar_common import sanitize_filename  # noqa: E402

try:
    from .plugins import (  # noqa: E402
        PLUGIN_AU_META,
        build_tdr_nova_plugin,
        build_uad_compressor_plugin,
        build_uad_oxide_tape_plugin,
        build_uad_pultec_plugin,
        install_aupreset_to_logic,
        install_vstpreset_to_daw,
        write_aupreset_from_juce_state,
        write_tdr_nova_xml_preset,
        write_vstpreset_file,
    )
except ImportError:
    from plugins import (  # noqa: E402
        PLUGIN_AU_META,
        build_tdr_nova_plugin,
        build_uad_compressor_plugin,
        build_uad_oxide_tape_plugin,
        build_uad_pultec_plugin,
        install_aupreset_to_logic,
        install_vstpreset_to_daw,
        write_aupreset_from_juce_state,
        write_tdr_nova_xml_preset,
        write_vstpreset_file,
    )

AUDIO_EXTS = {".wav", ".aif", ".aiff", ".flac"}

# Canonical bus aliasing so e.g. 'Keys' matches 'Keyboards Stem.wav' or 'Live Lost Keyboards.wav'
# and flat-zip drum close mics ('Kick In_01.wav', 'OH Left_01.wav', 'Hi-Hat_01.wav') map to 'drums'.
_PRIMARY_BUS_ALIASES: dict[str, str] = {
    "drum": "drums",
    "drums": "drums",
    "drm": "drums",
    "kit": "drums",
    "kick": "drums",
    "bdrum": "drums",
    "bd": "drums",
    "snare": "drums",
    "tom": "drums",
    "toms": "drums",
    "hihat": "drums",
    "hat": "drums",
    "hh": "drums",
    "oh": "drums",
    "ohl": "drums",
    "ohr": "drums",
    "overhead": "drums",
    "overheads": "drums",
    "cymbal": "drums",
    "cymbals": "drums",
    "ride": "drums",
    "bass": "bass",
    "gtr": "guitar",
    "gtrs": "guitar",
    "gts": "guitar",
    "guitar": "guitar",
    "guitars": "guitar",
    "key": "keys",
    "keys": "keys",
    "keyboard": "keys",
    "keyboards": "keys",
    "piano": "keys",
    "rhodes": "keys",
    "organ": "keys",
    "synth": "keys",
    "sax": "sax",
    "saxophone": "sax",
    "horn": "horns",
    "horns": "horns",
    "trumpet": "horns",
    "trombone": "horns",
    "string": "strings",
    "strings": "strings",
    "flute": "flutes",
    "flutes": "flutes",
    "perc": "percussion",
    "percussion": "percussion",
    "vox": "vocals",
    "vocal": "vocals",
    "vocals": "vocals",
}
_SECONDARY_BUS_ALIASES: dict[str, str] = {
    "violin": "lead",
    "lead": "lead",
}

# Bus-specific compression defaults (Logic Compressor model + UAD/Arturia equivalent)
BUS_COMP_DEFAULTS: dict[str, dict[str, Any]] = {
    "drums": {"attack_ms": 25.0, "release_ms": 100.0, "ratio": 3.0, "logic_model": "Studio VCA", "alt_plugin": "UAD API 2500 / Arturia Comp VCA-65"},
    "bass": {"attack_ms": 20.0, "release_ms": 120.0, "ratio": 3.0, "logic_model": "Vintage Opto", "alt_plugin": "UAD Teletronix LA-2A Silver / 1176"},
    "guitar": {"attack_ms": 15.0, "release_ms": 100.0, "ratio": 2.5, "logic_model": "Studio FET", "alt_plugin": "UAD 1176LN / Arturia Bus FORCE"},
    "keys": {"attack_ms": 20.0, "release_ms": 120.0, "ratio": 2.0, "logic_model": "Vintage Opto", "alt_plugin": "UAD Teletronix LA-2A / Ghz Tupe 3"},
    "sax": {"attack_ms": 10.0, "release_ms": 80.0, "ratio": 3.0, "logic_model": "Studio FET", "alt_plugin": "UAD Teletronix LA-2A / 1176"},
    "horns": {"attack_ms": 12.0, "release_ms": 90.0, "ratio": 3.0, "logic_model": "Vintage VCA", "alt_plugin": "UAD API 2500 / LA-2A"},
    "lead": {"attack_ms": 10.0, "release_ms": 80.0, "ratio": 3.0, "logic_model": "Studio FET", "alt_plugin": "UAD LA-2A / 1176"},
}

# Standard 1/3-octave ISO center frequencies (25 Hz .. 16 kHz -> 29 bands)
THIRD_OCTAVE_FREQS = np.array(
    [
        25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200,
        250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000,
        2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000,
    ],
    dtype=np.float64,
)


def canonical_bus_name(name: str) -> str:
    """Normalize a folder or stem filename into a canonical bus key (drums, bass, guitar, keys, sax...)."""
    s = Path(name).stem.lower()
    # Strip common Musiversal prefixes/suffixes like 'Artist-SongName-QuickMixGM__' or 'Song Name ' or ' Stem'
    if "__" in s:
        s = s.split("__")[-1]
    s = re.sub(r"\bstem\b", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    tokens = s.split()
    # Check primary instrument/mic tokens left-to-right first (so 'Keys Lead' -> 'keys', 'Kick In' -> 'drums')
    for tok in tokens:
        if tok in _PRIMARY_BUS_ALIASES:
            return _PRIMARY_BUS_ALIASES[tok]
    for tok in reversed(tokens):
        if tok in _SECONDARY_BUS_ALIASES:
            return _SECONDARY_BUS_ALIASES[tok]
    return tokens[-1] if tokens else "other"


@dataclass
class TrackRecovery:
    filename: str
    channels: int
    gain_db: float
    pan_norm: float  # -1.0 (full L) to +1.0 (full R)
    logic_pan: int  # -64 to +63
    polarity_inverted: bool
    method: str  # "waveform_ridge" | "envelope_nnls" | "nominal_fallback"
    fit_r2: float


@dataclass
class BusMetrics:
    lufs: float
    lra_lu: float
    rms_dbfs: float
    sample_peak_dbfs: float
    true_peak_dbtp: float
    crest_factor_db: float
    ms_ratio_db: float
    sub120_correlation: float
    spectrum_db: list[float] = field(default_factory=list)


# ── Audio Loading & Musiversal Session Discovery ─────────────────────────────


def _load_audio(path: Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return data, int(sr)


def _load_audio_from_zip(zip_path: Path, member: str) -> tuple[np.ndarray, int]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        raw = zf.read(member)
    data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    return data, int(sr)


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return audio
    g = math.gcd(src_sr, dst_sr)
    return signal.resample_poly(audio.astype(np.float64), dst_sr // g, src_sr // g, axis=0).astype(np.float32)


def _pad_or_trim(audio: np.ndarray, target_len: int) -> np.ndarray:
    if audio.shape[0] == target_len:
        return audio
    if audio.shape[0] > target_len:
        return audio[:target_len]
    pad = np.zeros((target_len - audio.shape[0], audio.shape[1]), dtype=audio.dtype)
    return np.vstack([audio, pad])


def load_pairs_from_folders(raw_dir: Path, ref_dir: Path) -> tuple[dict[str, dict[str, Any]], int]:
    """Load raw_tracks/<bus>/*.wav paired with ref_stems/<bus>.wav."""
    ref_map: dict[str, Path] = {}
    for f in sorted(ref_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in AUDIO_EXTS and not f.name.startswith("."):
            key = canonical_bus_name(f.name)
            ref_map[key] = f

    busses: dict[str, dict[str, Any]] = {}
    native_sr: Optional[int] = None

    for sub in sorted(raw_dir.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        bus_key = canonical_bus_name(sub.name)
        if bus_key not in ref_map:
            continue
        raw_files = sorted(
            [f for f in sub.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS and not f.name.startswith(".")]
        )
        if not raw_files:
            continue

        ref_audio, ref_sr = _load_audio(ref_map[bus_key])
        if native_sr is None:
            native_sr = ref_sr
        elif ref_sr != native_sr:
            ref_audio = _resample(ref_audio, ref_sr, native_sr)
        if ref_audio.shape[1] == 1:
            ref_audio = np.repeat(ref_audio, 2, axis=1)

        raw_tracks = []
        for rf in raw_files:
            arr, sr = _load_audio(rf)
            if sr != native_sr:
                arr = _resample(arr, sr, native_sr)
            raw_tracks.append({"name": rf.name, "audio": arr, "channels": arr.shape[1]})

        busses[bus_key] = {
            "bus_name": bus_key,
            "ref_path": str(ref_map[bus_key]),
            "ref_audio": ref_audio,
            "raw_tracks": raw_tracks,
        }

    if not busses or native_sr is None:
        raise ValueError(f"No matching bus folders in '{raw_dir}' paired with stems in '{ref_dir}'.")
    return busses, native_sr


def load_pairs_from_musiversal_song(song_dir: Path, session_hint: Optional[str] = None) -> tuple[dict[str, dict[str, Any]], int, str]:
    """
    Directly load raw multitracks (from QuickMix_AudioFiles*.zip) and engineer group stems
    (from Quick Mix*/Deliverables/) for any Musiversal song folder without manual copying.
    """
    qm_dirs = sorted(
        [d for d in song_dir.iterdir() if d.is_dir() and "quick mix" in d.name.lower()],
        key=lambda d: d.name,
        reverse=True,  # latest date first (e.g. 2026-09-29 before 2026-03-31)
    )
    if session_hint:
        matched = [d for d in qm_dirs if session_hint.lower() in d.name.lower()]
        if matched:
            qm_dirs = matched

    chosen_qm: Optional[Path] = None
    chosen_zip: Optional[Path] = None
    for qd in qm_dirs:
        deliv = qd / "Deliverables"
        uploads = qd / "My_Audio_Uploads"
        zips = sorted(uploads.glob("*.zip")) if uploads.is_dir() else []
        wavs = [f for f in (deliv.glob("*.wav") if deliv.is_dir() else []) if not f.name.startswith(".")]
        if zips and len(wavs) >= 2:
            chosen_qm = qd
            chosen_zip = zips[0]
            break

    if chosen_qm is None or chosen_zip is None:
        raise ValueError(f"No complete Quick Mix session (with stems + QuickMix zip) found in {song_dir}")

    # Map engineer stems in Deliverables/ (skip full combined mix like '<Song>.wav' or '*Mix*.wav')
    song_low = song_dir.name.lower()
    ref_map: dict[str, Path] = {}
    for f in sorted((chosen_qm / "Deliverables").glob("*.wav")):
        if f.name.startswith("."):
            continue
        stem_l = f.stem.lower()
        if stem_l == song_low or ("mix" in stem_l and "__" not in stem_l) or stem_l.endswith("full"):
            continue
        if "__mix" in stem_l or "__full" in stem_l:
            continue
        bkey = canonical_bus_name(f.name)
        ref_map[bkey] = f

    # Group WAV members inside QuickMix_AudioFiles*.zip by subfolder or filename
    zip_groups: dict[str, list[str]] = {}
    with zipfile.ZipFile(chosen_zip, "r") as zf:
        for mem in sorted(zf.namelist()):
            if "__MACOSX" in mem or mem.endswith("/") or not mem.lower().endswith(".wav"):
                continue
            base = Path(mem).name
            if base.startswith(".") or "roughmix" in base.lower() or "soundefx" in base.lower():
                continue
            parts = Path(mem).parts
            # If organized in subfolders like ZipRoot/Drums/Kick.wav -> subfolder is parts[-2]
            if len(parts) >= 3:
                bkey = canonical_bus_name(parts[-2])
            else:
                bkey = canonical_bus_name(base)
            # Map sax -> horns if engineer bounced combined horns stem, or vice-versa
            if bkey not in ref_map:
                if bkey in ("sax", "trumpet", "horns") and "horns" in ref_map:
                    bkey = "horns"
                elif bkey in ("sax", "trumpet", "horns") and "sax" in ref_map:
                    bkey = "sax"
                elif bkey in ("sax", "violin", "trumpet", "lead") and "lead" in ref_map:
                    bkey = "lead"
            if bkey in ref_map:
                zip_groups.setdefault(bkey, []).append(mem)

    busses: dict[str, dict[str, Any]] = {}
    native_sr: Optional[int] = None

    for bkey, members in sorted(zip_groups.items()):
        ref_audio, ref_sr = _load_audio(ref_map[bkey])
        if native_sr is None:
            native_sr = ref_sr
        elif ref_sr != native_sr:
            ref_audio = _resample(ref_audio, ref_sr, native_sr)
        if ref_audio.shape[1] == 1:
            ref_audio = np.repeat(ref_audio, 2, axis=1)

        raw_tracks = []
        for mem in members:
            arr, sr = _load_audio_from_zip(chosen_zip, mem)
            if sr != native_sr:
                arr = _resample(arr, sr, native_sr)
            raw_tracks.append({"name": Path(mem).name, "audio": arr, "channels": arr.shape[1]})

        busses[bkey] = {
            "bus_name": bkey,
            "ref_path": str(ref_map[bkey]),
            "ref_audio": ref_audio,
            "raw_tracks": raw_tracks,
        }

    if not busses or native_sr is None:
        raise ValueError(f"Could not match raw tracks in {chosen_zip.name} to stems in {chosen_qm.name}.")
    return busses, native_sr, chosen_qm.name


# ── Step 2: 2-Stage Latency, Polarity, Fader & Pan Recovery ──────────────────


def _estimate_macro_offset_samples(
    ref_mono: np.ndarray,
    raw_tracks_mono: list[np.ndarray],
    sr: int,
    max_shift_sec: float = 15.0,
) -> tuple[int, float]:
    """
    Polarity-invariant 10ms RMS envelope cross-correlation over +/- `max_shift_sec`
    (handles DAW bounce count-in trims like -2.03s cleanly!).
    Returns (macro_offset_samples, normalized_correlation).
    """
    if not raw_tracks_mono:
        return 0, 0.0
    max_s = min(len(ref_mono), min(len(x) for x in raw_tracks_mono), sr * 120)
    if max_s < sr:
        return 0, 0.0

    # Combine track energy envelopes (sum of squares = polarity-invariant total bus activity!)
    hop = max(64, int(round(sr * 0.01)))
    n_f = max_s // hop
    r_env = np.sqrt(np.mean(ref_mono[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)
    a_pwr = np.zeros(n_f, dtype=np.float64)
    for x in raw_tracks_mono:
        a_pwr += np.mean(x[: n_f * hop].reshape(n_f, hop) ** 2, axis=1)
    a_env = np.sqrt(a_pwr + 1e-12)

    r_c = r_env - np.mean(r_env)
    a_c = a_env - np.mean(a_env)
    denom = float(np.linalg.norm(r_c) * np.linalg.norm(a_c)) + 1e-12
    n_fft = 1 << (len(r_c) + len(a_c) - 1).bit_length()
    cc = np.fft.irfft(np.fft.rfft(r_c, n=n_fft) * np.conj(np.fft.rfft(a_c, n=n_fft)), n=n_fft)

    max_lag = min(int(max_shift_sec / 0.01), len(r_c) // 2)
    pos = cc[: max_lag + 1]
    neg = cc[-max_lag:]
    bp = int(np.argmax(pos))
    bn = int(np.argmax(neg))
    if pos[bp] >= neg[bn]:
        lag_f = bp
        corr = float(pos[bp] / denom)
    else:
        lag_f = bn - max_lag
        corr = float(neg[bn] / denom)
    return int(lag_f * hop), float(np.clip(corr, 0.0, 1.0))


def _refine_sample_offset(
    ref_mono: np.ndarray,
    raw_tracks_mono: list[np.ndarray],
    sr: int,
    coarse_smp: int,
    search_rad: int = 480,
) -> int:
    """
    Refine a macro sample offset around `coarse_smp`:
      1. Try sample-accurate waveform correlation; only accept if normalized |r| >= 0.25
         (dry/linearly processed tracks or synthetic stems).
      2. Otherwise refine with a fine 2ms RMS-envelope correlation so EQ/reverb phase shifts
         never drag the global offset off by 10-20ms.
    """
    if not raw_tracks_mono:
        return coarse_smp
    max_s = min(len(ref_mono), min(len(x) for x in raw_tracks_mono))
    if max_s < sr:
        return coarse_smp

    anchor = max(raw_tracks_mono, key=lambda x: float(np.mean(x[: min(max_s, sr * 45)] ** 2)))
    win_start = min(max(0, max_s // 4), max(0, max_s - sr * 22))
    win_len = min(sr * 20, max_s - win_start - abs(coarse_smp) - search_rad - 10)
    if win_len < sr:
        return coarse_smp

    def _norm_wave_corr(lag: int) -> float:
        r0 = win_start + max(0, lag)
        a0 = win_start + max(0, -lag)
        n_ov = min(win_len, len(ref_mono) - r0, len(anchor) - a0)
        if n_ov < sr // 2:
            return 0.0
        rv = ref_mono[r0 : r0 + n_ov].astype(np.float64)
        av = anchor[a0 : a0 + n_ov].astype(np.float64)
        denom = float(np.linalg.norm(rv) * np.linalg.norm(av)) + 1e-12
        return abs(float(np.dot(rv, av))) / denom

    best_lag = coarse_smp
    best_val = _norm_wave_corr(coarse_smp)
    if abs(coarse_smp) <= 240:
        v0 = _norm_wave_corr(0)
        if v0 >= max(best_val * 0.92, 0.25):
            return 0

    for d in range(-search_rad, search_rad + 1, 4):
        v = _norm_wave_corr(coarse_smp + d)
        if v > best_val:
            best_val = v
            best_lag = coarse_smp + d
    for d in range(-4, 5):
        v = _norm_wave_corr(best_lag + d)
        if v > best_val:
            best_val = v
            best_lag = best_lag + d

    if best_val >= 0.25:
        if abs(best_lag) <= 12 and _norm_wave_corr(0) >= best_val * 0.95:
            return 0
        return best_lag

    # Fallback: fine 2ms RMS-envelope refinement around coarse_smp (immune to EQ/reverb phase!)
    hop = max(32, int(round(sr * 0.002)))
    r_sub = ref_mono[: min(max_s, sr * 90)]
    a_sub = anchor[: min(max_s, sr * 90)]
    n_f = len(r_sub) // hop
    if n_f < 50:
        return coarse_smp
    r_env = np.sqrt(np.mean(r_sub[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)
    a_env = np.sqrt(np.mean(a_sub[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)
    r_c = r_env - np.mean(r_env)
    a_c = a_env - np.mean(a_env)
    c_f = int(round(coarse_smp / hop))
    rad_f = max(4, int(round(search_rad / hop)))
    best_f = c_f
    best_ec = -1.0
    for f_lag in range(c_f - rad_f, c_f + rad_f + 1):
        r0 = max(0, f_lag)
        a0 = max(0, -f_lag)
        n_ov = min(len(r_c) - r0, len(a_c) - a0)
        if n_ov < 50:
            continue
        rv = r_c[r0 : r0 + n_ov]
        av = a_c[a0 : a0 + n_ov]
        ec = float(np.dot(rv, av)) / (float(np.linalg.norm(rv) * np.linalg.norm(av)) + 1e-12)
        if ec > best_ec:
            best_ec = ec
            best_f = f_lag
    return int(best_f * hop)


def _shift_audio(audio: np.ndarray, offset: int, target_len: int) -> np.ndarray:
    out = np.zeros((target_len, audio.shape[1]), dtype=np.float32)
    if offset >= 0:
        copy_n = min(target_len - offset, audio.shape[0])
        if copy_n > 0:
            out[offset : offset + copy_n] = audio[:copy_n]
    else:
        src0 = -offset
        copy_n = min(target_len, audio.shape[0] - src0)
        if copy_n > 0:
            out[:copy_n] = audio[src0 : src0 + copy_n]
    return out


def _active_slice_bounds(ref_stereo: np.ndarray, sr: int, max_sec: float = 40.0) -> tuple[int, int]:
    """Find the most active continuous window (up to `max_sec`) for fast, clean least-squares fitting."""
    n = ref_stereo.shape[0]
    win = min(n, int(round(max_sec * sr)))
    if n <= win:
        return 0, n
    mono = ref_stereo.mean(axis=1)
    step = sr * 2
    best_s = 0
    best_e = -1.0
    for s0 in range(0, n - win + 1, step):
        e = float(np.mean(mono[s0 : s0 + win] ** 2))
        if e > best_e:
            best_e = e
            best_s = s0
    return best_s, best_s + win


def _rms_envelope(sig: np.ndarray, sr: int, hop_ms: float = 15.0) -> np.ndarray:
    hop = max(64, int(round(sr * (hop_ms / 1000.0))))
    n_f = len(sig) // hop
    if n_f < 8:
        return np.abs(sig).astype(np.float64)
    return np.sqrt(np.mean(sig[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12).astype(np.float64)


def recover_bus_faders_and_pan(
    raw_tracks: list[dict[str, Any]],
    ref_stereo: np.ndarray,
    sr: int,
    forced_offset_samples: Optional[int] = None,
) -> tuple[np.ndarray, list[TrackRecovery], int, str]:
    """
    2-stage individual track fader, stereo pan, and polarity recovery:
      Stage A: Align global DAW latency (or use song-wide consensus offset), then solve signed
               Ridge least-squares against ref_L and ref_R (detects polarity flips on Snare Bottom / DI!).
      Stage B: If waveform R^2 < 0.20 (heavy EQ/reverb/mic phase shift), solve phase-invariant
               15ms RMS-envelope NNLS.
      Stage C: If fit is still poor, fall back to safe -18 dBFS RMS nominal gain staging.
    Returns (summed_raw_bus_stereo, recoveries, latency_offset_samples, method_used).
    """
    target_len = max(ref_stereo.shape[0], *(t["audio"].shape[0] for t in raw_tracks))
    ref_aligned = _pad_or_trim(ref_stereo, target_len)

    # Estimate global DAW bounce latency offset (or use song-wide consensus offset so all busses stay sample-locked!)
    raw_monos = [_pad_or_trim(t["audio"], target_len).mean(axis=1) for t in raw_tracks]
    if forced_offset_samples is not None:
        latency_offset = int(forced_offset_samples)
    else:
        macro_lag, _corr = _estimate_macro_offset_samples(ref_aligned.mean(axis=1), raw_monos, sr)
        latency_offset = _refine_sample_offset(ref_aligned.mean(axis=1), raw_monos, sr, macro_lag)

    aligned_tracks: list[np.ndarray] = [_shift_audio(t["audio"], latency_offset, target_len) for t in raw_tracks]
    s0, s1 = _active_slice_bounds(ref_aligned, sr, max_sec=35.0)

    # Build mono design matrix X (for stereo raw tracks, keep L and R channels or mono sum for fader + pan)
    ref_l = ref_aligned[s0:s1, 0].astype(np.float64)
    ref_r = ref_aligned[s0:s1, 1].astype(np.float64)

    # Stage A: Signed Ridge Least-Squares on downsampled (~12 kHz) waveform
    decim = max(1, sr // 12000)
    y_l = ref_l[::decim]
    y_r = ref_r[::decim]
    X_cols = [arr[s0:s1:decim].mean(axis=1).astype(np.float64) for arr in aligned_tracks]
    X = np.column_stack(X_cols)
    n_t = X.shape[1]

    # Small Tikhonov regularization prevents bleed-induced blowup on correlated drum mics
    reg = 1e-4 * float(np.mean(np.sum(X * X, axis=0)) + 1e-9)
    xtx = X.T @ X + reg * np.eye(n_t)
    w_l_signed = np.linalg.solve(xtx, X.T @ y_l)
    w_r_signed = np.linalg.solve(xtx, X.T @ y_r)

    pred_l = X @ w_l_signed
    pred_r = X @ w_r_signed
    ss_res = float(np.sum((y_l - pred_l) ** 2) + np.sum((y_r - pred_r) ** 2))
    ss_tot = float(np.sum(y_l ** 2) + np.sum(y_r ** 2)) + 1e-12
    r2_wave = max(0.0, 1.0 - ss_res / ss_tot)

    # Stage B: Phase-invariant 15ms RMS-Envelope Tikhonov-Regularized NNLS
    # (immune to mic phase shifts, EQ & reverb; mild L2 ridge prevents zeroing out correlated drum overheads / bass amp!)
    env_l = _rms_envelope(ref_l, sr, hop_ms=15.0)
    env_r = _rms_envelope(ref_r, sr, hop_ms=15.0)
    X_env_l = np.column_stack([_rms_envelope(arr[s0:s1, 0], sr, hop_ms=15.0) for arr in aligned_tracks])
    X_env_r = np.column_stack(
        [_rms_envelope(arr[s0:s1, 1 if arr.shape[1] > 1 else 0], sr, hop_ms=15.0) for arr in aligned_tracks]
    )
    if n_t > 1:
        # Mild L2 ridge distributes correlated bleed realistically across overheads & paired mics
        col_norm = float(np.sqrt(np.mean(np.sum(X_env_l ** 2, axis=0)) + 1e-12))
        lam = 0.14 * col_norm
        A_l = np.vstack([X_env_l, lam * np.eye(n_t)])
        A_r = np.vstack([X_env_r, lam * np.eye(n_t)])
        b_l = np.concatenate([env_l, np.zeros(n_t)])
        b_r = np.concatenate([env_r, np.zeros(n_t)])
        w_l_env, _ = optimize.nnls(A_l, b_l)
        w_r_env, _ = optimize.nnls(A_r, b_r)
    else:
        w_l_env, _ = optimize.nnls(X_env_l, env_l)
        w_r_env, _ = optimize.nnls(X_env_r, env_r)

    pred_el = X_env_l @ w_l_env
    pred_er = X_env_r @ w_r_env
    ss_res_e = float(np.sum((env_l - pred_el) ** 2) + np.sum((env_r - pred_er) ** 2))
    ss_tot_e = float(np.sum((env_l - np.mean(env_l)) ** 2) + np.sum((env_r - np.mean(env_r)) ** 2)) + 1e-12
    r2_env = max(0.0, 1.0 - ss_res_e / ss_tot_e)
    # On single-track busses with stereo reverb tails, check envelope correlation r^2 too
    if n_t == 1 and r2_env < 0.20:
        r_m = 0.5 * (env_l + env_r)
        p_m = 0.5 * (pred_el + pred_er)
        if np.std(r_m) > 1e-9 and np.std(p_m) > 1e-9:
            corr_1 = float(np.corrcoef(r_m, p_m)[0, 1])
            if math.isfinite(corr_1) and corr_1 > 0.0:
                r2_env = max(r2_env, corr_1 * corr_1)

    # Select best solver stage
    recoveries: list[TrackRecovery] = []
    summed = np.zeros((target_len, 2), dtype=np.float64)

    if r2_wave >= 0.20:
        method = "waveform_ridge"
        fit_r2 = r2_wave
        weights_l = w_l_signed
        weights_r = w_r_signed
    elif r2_env >= 0.20:
        method = "envelope_nnls"
        fit_r2 = r2_env
        # Use envelope magnitudes, but borrow polarity sign from Stage A when strongly negative
        signs = np.where((w_l_signed + w_r_signed) < -0.12 * np.maximum(w_l_env + w_r_env, 1e-6), -1.0, 1.0)
        weights_l = w_l_env * signs
        weights_r = w_r_env * signs
    else:
        method = "nominal_fallback"
        fit_r2 = max(r2_wave, r2_env)
        weights_l = np.ones(n_t, dtype=np.float64)
        weights_r = np.ones(n_t, dtype=np.float64)

    # Normalize overall recovered weights so the summed bus stays in a clean gain range
    for i, (t_meta, arr) in enumerate(zip(raw_tracks, aligned_tracks)):
        ch = int(t_meta["channels"])
        if method == "nominal_fallback":
            # Level active segments to -18 dBFS RMS
            mono = arr.mean(axis=1)
            active = mono[np.abs(mono) > 10.0 ** (-50.0 / 20.0)]
            rms = float(np.sqrt(np.mean(active * active) + 1e-12)) if len(active) else 0.1
            target_rms = 10.0 ** (-18.0 / 20.0)
            g = float(np.clip(target_rms / max(rms, 1e-6), 0.05, 8.0))
            pan_norm = 0.0
            pol_inv = False
            if ch == 2:
                summed += arr.astype(np.float64) * g
            else:
                summed[:, 0] += arr[:, 0].astype(np.float64) * g * 0.7071
                summed[:, 1] += arr[:, 0].astype(np.float64) * g * 0.7071
            gain_db = 20.0 * math.log10(max(g, 1e-6))
        else:
            wl = float(weights_l[i])
            wr = float(weights_r[i])
            pol_inv = (wl + wr) < 0.0 and (abs(wl) + abs(wr)) > 0.02
            al, ar = abs(wl), abs(wr)
            # Clamp extreme outlier weights (e.g. silent mic) cleanly
            mag = math.hypot(al, ar)
            if mag < 1e-4:
                gain_db = -60.0
                pan_norm = 0.0
                al, ar = 0.0, 0.0
            else:
                # Cap insane boost (> +18 dB) from noisy/quiet mics
                if mag > 8.0:
                    scale = 8.0 / mag
                    al *= scale
                    ar *= scale
                    mag = 8.0
                pan_norm = float(np.clip((ar - al) / (ar + al + 1e-12), -1.0, 1.0))
                # Equal-power pan law gain equivalent
                gain_lin = mag / math.sqrt(2.0)
                gain_db = 20.0 * math.log10(max(gain_lin, 1e-6))

            sign = -1.0 if pol_inv else 1.0
            if ch == 2:
                # Preserve stereo tracks' natural L/R image while applying recovered L/R balance
                summed[:, 0] += arr[:, 0].astype(np.float64) * (al * sign)
                summed[:, 1] += arr[:, 1].astype(np.float64) * (ar * sign)
            else:
                m = arr[:, 0].astype(np.float64)
                summed[:, 0] += m * (al * sign)
                summed[:, 1] += m * (ar * sign)

        logic_pan = int(round(pan_norm * 63)) if pan_norm >= 0 else int(round(pan_norm * 64))
        recoveries.append(
            TrackRecovery(
                filename=t_meta["name"],
                channels=ch,
                gain_db=round(gain_db, 2),
                pan_norm=round(pan_norm, 3),
                logic_pan=max(-64, min(63, logic_pan)),
                polarity_inverted=pol_inv,
                method=method,
                fit_r2=round(fit_r2, 3),
            )
        )

    return summed.astype(np.float32), recoveries, latency_offset, method


# ── Step 3: Per-Bus Audio Analysis ───────────────────────────────────────────


def _measure_true_peak_dbtp(audio: np.ndarray) -> float:
    """4x oversampled True Peak estimate (dBTP)."""
    if audio.size == 0:
        return -120.0
    # Compute on loudest 20% blocks for speed on long 48kHz files while remaining exact
    mono_abs = np.max(np.abs(audio), axis=1)
    pk_sample = float(np.max(mono_abs))
    if pk_sample < 1e-8:
        return -120.0
    # Oversample 4x around the top 16 peak neighborhoods
    top_idx = np.argpartition(mono_abs, -min(16, len(mono_abs)))[-min(16, len(mono_abs)) :]
    tp = pk_sample
    for idx in top_idx:
        lo = max(0, int(idx) - 64)
        hi = min(audio.shape[0], int(idx) + 64)
        seg = audio[lo:hi]
        if seg.shape[0] >= 8:
            up = signal.resample_poly(seg.astype(np.float64), 4, 1, axis=0)
            tp = max(tp, float(np.max(np.abs(up))))
    return float(20.0 * math.log10(max(tp, 1e-12)))


def _third_octave_spectrum_db(audio: np.ndarray, sr: int) -> np.ndarray:
    """Compute long-term average 1/3-octave power spectrum (dB) over active regions (> -50 dBFS)."""
    mono = audio.mean(axis=1).astype(np.float64)
    n_fft = 8192
    hop = 4096
    if len(mono) < n_fft:
        mono = np.pad(mono, (0, n_fft - len(mono)))
    freqs, _t, zxx = signal.stft(mono, fs=sr, window="hann", nperseg=n_fft, noverlap=n_fft - hop, boundary=None, padded=False)
    pwr = np.abs(zxx) ** 2
    frame_rms = np.sqrt(np.mean(pwr, axis=0) + 1e-20)
    thresh = 10.0 ** (-50.0 / 20.0) * math.sqrt(n_fft) * 0.05
    active = frame_rms > thresh
    mean_pwr = np.mean(pwr[:, active], axis=1) if np.any(active) else np.mean(pwr, axis=1)

    bands_db = np.zeros(len(THIRD_OCTAVE_FREQS), dtype=np.float64)
    factor = 2.0 ** (1.0 / 6.0)
    for i, fc in enumerate(THIRD_OCTAVE_FREQS):
        flo, fhi = fc / factor, fc * factor
        mask = (freqs >= flo) & (freqs <= fhi)
        val = float(np.mean(mean_pwr[mask])) if np.any(mask) else 1e-16
        bands_db[i] = 10.0 * math.log10(max(val, 1e-16))
    return bands_db


def analyze_bus(audio: np.ndarray, sr: int) -> BusMetrics:
    """Compute LUFS, LRA, active RMS, peaks, crest factor, 1/3-octave spectrum, M/S ratio, and sub-120Hz correlation."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])

    meter = pyln.Meter(sr)
    try:
        lufs = float(meter.integrated_loudness(arr))
        if not math.isfinite(lufs) or lufs < -70.0:
            lufs = -70.0
    except Exception:
        lufs = -70.0

    try:
        lra = float(meter.loudness_range(arr))
        if not math.isfinite(lra):
            lra = 0.0
    except Exception:
        lra = 0.0

    # Active RMS (> -50 dBFS) for accurate musical crest factor
    mono = arr.mean(axis=1)
    active = mono[np.abs(mono) > 10.0 ** (-50.0 / 20.0)]
    rms = float(np.sqrt(np.mean(active * active) + 1e-12)) if len(active) > 100 else float(np.sqrt(np.mean(mono * mono) + 1e-12))
    rms_db = 20.0 * math.log10(max(rms, 1e-12))

    sample_peak = float(np.max(np.abs(arr)))
    sample_peak_db = 20.0 * math.log10(max(sample_peak, 1e-12))
    true_peak_db = _measure_true_peak_dbtp(arr.astype(np.float32))
    crest_db = max(0.0, sample_peak_db - rms_db)

    # Mid / Side ratio (dB)
    mid = 0.5 * (arr[:, 0] + arr[:, 1])
    side = 0.5 * (arr[:, 0] - arr[:, 1])
    mid_rms = float(np.sqrt(np.mean(mid * mid) + 1e-14))
    side_rms = float(np.sqrt(np.mean(side * side) + 1e-14))
    ms_ratio_db = float(20.0 * math.log10(max(side_rms, 1e-10) / max(mid_rms, 1e-10)))

    # Sub-120 Hz phase correlation (-1 .. +1)
    nyq = sr * 0.5
    sos_lp = signal.butter(4, min(120.0 / nyq, 0.9), btype="lowpass", output="sos")
    sub_l = signal.sosfilt(sos_lp, arr[:, 0])
    sub_r = signal.sosfilt(sos_lp, arr[:, 1])
    denom = float(np.linalg.norm(sub_l) * np.linalg.norm(sub_r))
    sub_corr = float(np.dot(sub_l, sub_r) / denom) if denom > 1e-9 else 1.0

    spec_db = _third_octave_spectrum_db(arr.astype(np.float32), sr)

    return BusMetrics(
        lufs=round(lufs, 2),
        lra_lu=round(lra, 2),
        rms_dbfs=round(rms_db, 2),
        sample_peak_dbfs=round(sample_peak_db, 2),
        true_peak_dbtp=round(true_peak_db, 2),
        crest_factor_db=round(crest_db, 2),
        ms_ratio_db=round(ms_ratio_db, 2),
        sub120_correlation=round(float(np.clip(sub_corr, -1.0, 1.0)), 3),
        spectrum_db=[round(float(v), 2) for v in spec_db],
    )


# ── Step 5: Analytical RBJ 8-Band Logic Channel EQ Curve Fitting ─────────────


def _biquad_mag_db(freqs: np.ndarray, sr: int, ftype: str, fc: float, gain_db: float, q: float) -> np.ndarray:
    """Exact RBJ Audio EQ Cookbook magnitude response (dB) at `freqs`."""
    w0 = 2.0 * math.pi * fc / sr
    cos_w0 = math.cos(w0)
    sin_w0 = math.sin(w0)
    A = 10.0 ** (gain_db / 40.0)

    if ftype == "highpass":
        alpha = sin_w0 / (2.0 * max(q, 0.2))
        b0 = (1.0 + cos_w0) / 2.0
        b1 = -(1.0 + cos_w0)
        b2 = (1.0 + cos_w0) / 2.0
        a0 = 1.0 + alpha
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha
    elif ftype == "lowpass":
        alpha = sin_w0 / (2.0 * max(q, 0.2))
        b0 = (1.0 - cos_w0) / 2.0
        b1 = 1.0 - cos_w0
        b2 = (1.0 - cos_w0) / 2.0
        a0 = 1.0 + alpha
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha
    elif ftype == "low_shelf":
        alpha = sin_w0 / 2.0 * math.sqrt(max(0.01, (A + 1.0 / A) * (1.0 / max(q, 0.2) - 1.0) + 2.0))
        sqA = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) - (A - 1.0) * cos_w0 + sqA)
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) - (A - 1.0) * cos_w0 - sqA)
        a0 = (A + 1.0) + (A - 1.0) * cos_w0 + sqA
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cos_w0)
        a2 = (A + 1.0) + (A - 1.0) * cos_w0 - sqA
    elif ftype == "high_shelf":
        alpha = sin_w0 / 2.0 * math.sqrt(max(0.01, (A + 1.0 / A) * (1.0 / max(q, 0.2) - 1.0) + 2.0))
        sqA = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cos_w0 + sqA)
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) + (A - 1.0) * cos_w0 - sqA)
        a0 = (A + 1.0) - (A - 1.0) * cos_w0 + sqA
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cos_w0)
        a2 = (A + 1.0) - (A - 1.0) * cos_w0 - sqA
    else:  # bell / peaking
        alpha = sin_w0 / (2.0 * max(q, 0.2))
        b0 = 1.0 + alpha * A
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * A
        a0 = 1.0 + alpha / A
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / A

    w = 2.0 * np.pi * freqs / sr
    z_inv = np.exp(-1j * w)
    z_inv2 = z_inv * z_inv
    num = (b0 / a0) + (b1 / a0) * z_inv + (b2 / a0) * z_inv2
    den = 1.0 + (a1 / a0) * z_inv + (a2 / a0) * z_inv2
    mag = np.abs(num) / np.maximum(np.abs(den), 1e-12)
    return 20.0 * np.log10(np.maximum(mag, 1e-8))


def fit_logic_channel_eq(
    raw_spec_db: np.ndarray,
    ref_spec_db: np.ndarray,
    sr: int,
    bus_name: str,
    max_eq_db: float = 4.0,
) -> tuple[list[dict[str, Any]], float, float]:
    """
    Fit spectral delta (Ref - Raw) to Logic Pro's 8-band Channel EQ topology:
      Band 1: Low Cut (HPF, optional when ref has significantly less sub energy)
      Band 2: Low Shelf (40-150 Hz)
      Bands 3-6: 4 Parametric Bells (Q in [0.5, 2.5], gain in [-max_eq_db, +max_eq_db])
      Band 7: High Shelf (4-12 kHz)
      Band 8: High Cut (LPF, optional when ref rolls off > 12 kHz)
    Returns (eq_bands, rms_error_before_db, rms_error_after_db).
    """
    freqs = THIRD_OCTAVE_FREQS
    delta = np.asarray(ref_spec_db, dtype=np.float64) - np.asarray(raw_spec_db, dtype=np.float64)

    # Mean-center delta over core musical body (150 Hz - 4 kHz) so EQ shapes tone, not broadband gain
    core_mask = (freqs >= 150.0) & (freqs <= 4000.0)
    delta_centered = delta - float(np.median(delta[core_mask]))
    # Clip extreme noise-floor outliers at spectrum edges
    delta_target = np.clip(delta_centered, -12.0, 12.0)

    # Perceptual weighting: weight 63 Hz .. 10 kHz most heavily
    weights = np.where((freqs >= 60.0) & (freqs <= 10000.0), 1.0, 0.55)
    err_before = float(np.sqrt(np.mean((delta_target * weights) ** 2)))

    # Band 1: Optional HPF if sub-energy (< 60 Hz) drops > 3.5 dB in reference (skip aggressive HPF on bass/drums)
    hp_active = False
    hp_freq = 30.0
    sub_drop = float(np.mean(delta_target[freqs <= 50.0]))
    if sub_drop < -3.5:
        hp_active = True
        hp_freq = 35.0 if bus_name in ("drums", "bass") else 80.0
        if bus_name not in ("drums", "bass") and float(np.mean(delta_target[freqs <= 80.0])) < -4.5:
            hp_freq = 100.0

    # Band 8: Optional LPF if ultra-high (> 12 kHz) drops > 4.0 dB in reference
    lp_active = False
    lp_freq = 16000.0
    hi_drop = float(np.mean(delta_target[freqs >= 12000.0]))
    if hi_drop < -4.0:
        lp_active = True
        lp_freq = 13500.0 if bus_name == "bass" else 15500.0

    fixed_curve = np.zeros_like(freqs)
    if hp_active:
        fixed_curve += _biquad_mag_db(freqs, sr, "highpass", hp_freq, 0.0, 0.707)
    if lp_active:
        fixed_curve += _biquad_mag_db(freqs, sr, "lowpass", lp_freq, 0.0, 0.707)

    # Keep low shelf above HPF corner so they never fight each other
    ls_min_freq = max(40.0, hp_freq * 1.45) if hp_active else 40.0
    ls_max_freq = max(150.0, ls_min_freq + 30.0)
    ls_init_freq = min(max(85.0, ls_min_freq + 10.0), ls_max_freq - 5.0)

    # Optimize 6 tonal bands:
    # [ls_f, ls_g, b1_f, b1_g, b1_q, b2_f, b2_g, b2_q, b3_f, b3_g, b3_q, b4_f, b4_g, b4_q, hs_f, hs_g]
    x0 = np.array(
        [
            ls_init_freq, 0.0,    # Low Shelf
            220.0, 0.0, 1.0,      # Bell 1 (low-mid)
            650.0, 0.0, 1.2,      # Bell 2 (mid)
            2000.0, 0.0, 1.2,     # Bell 3 (presence)
            4500.0, 0.0, 1.2,     # Bell 4 (bite/air)
            8000.0, 0.0,          # High Shelf
        ],
        dtype=np.float64,
    )
    lb = np.array(
        [
            ls_min_freq, -max_eq_db,
            max(110.0, ls_min_freq), -max_eq_db, 0.5,
            350.0, -max_eq_db, 0.5,
            1000.0, -max_eq_db, 0.5,
            2600.0, -max_eq_db, 0.5,
            4500.0, -max_eq_db,
        ],
        dtype=np.float64,
    )
    ub = np.array(
        [
            ls_max_freq, max_eq_db,
            380.0, max_eq_db, 2.5,
            1100.0, max_eq_db, 2.5,
            2800.0, max_eq_db, 2.5,
            6500.0, max_eq_db, 2.5,
            12000.0, max_eq_db,
        ],
        dtype=np.float64,
    )

    def _eval_curve(p: np.ndarray) -> np.ndarray:
        c = fixed_curve.copy()
        c += _biquad_mag_db(freqs, sr, "low_shelf", p[0], p[1], 0.71)
        c += _biquad_mag_db(freqs, sr, "bell", p[2], p[3], p[4])
        c += _biquad_mag_db(freqs, sr, "bell", p[5], p[6], p[7])
        c += _biquad_mag_db(freqs, sr, "bell", p[8], p[9], p[10])
        c += _biquad_mag_db(freqs, sr, "bell", p[11], p[12], p[13])
        c += _biquad_mag_db(freqs, sr, "high_shelf", p[14], p[15], 0.71)
        return c

    def _residuals(p: np.ndarray) -> np.ndarray:
        curve = _eval_curve(p)
        # Allow a tiny DC offset float during fitting + mild L2 penalty on gain so flat bands stay near 0 dB
        diff = (curve - delta_target) * weights
        gains = np.array([p[1], p[3], p[6], p[9], p[12], p[15]])
        return np.concatenate([diff, gains * 0.08])

    sol = optimize.least_squares(_residuals, x0, bounds=(lb, ub), max_nfev=350)
    p = sol.x
    fitted_curve = _eval_curve(p)
    err_after = float(np.sqrt(np.mean(((fitted_curve - delta_target) * weights) ** 2)))

    # Assemble generic 8-band Logic Channel EQ structure
    bands: list[dict[str, Any]] = [
        {"band": 1, "type": "highpass", "active": bool(hp_active), "freq_hz": round(hp_freq, 1), "gain_db": 0.0, "q": 0.71, "slope": 12},
        {"band": 2, "type": "low_shelf", "active": bool(abs(p[1]) >= 0.3), "freq_hz": round(float(p[0]), 1), "gain_db": round(float(p[1]), 2), "q": 0.71},
        {"band": 3, "type": "bell", "active": bool(abs(p[3]) >= 0.3), "freq_hz": round(float(p[2]), 1), "gain_db": round(float(p[3]), 2), "q": round(float(p[4]), 2)},
        {"band": 4, "type": "bell", "active": bool(abs(p[6]) >= 0.3), "freq_hz": round(float(p[5]), 1), "gain_db": round(float(p[6]), 2), "q": round(float(p[7]), 2)},
        {"band": 5, "type": "bell", "active": bool(abs(p[9]) >= 0.3), "freq_hz": round(float(p[8]), 1), "gain_db": round(float(p[9]), 2), "q": round(float(p[10]), 2)},
        {"band": 6, "type": "bell", "active": bool(abs(p[12]) >= 0.3), "freq_hz": round(float(p[11]), 1), "gain_db": round(float(p[12]), 2), "q": round(float(p[13]), 2)},
        {"band": 7, "type": "high_shelf", "active": bool(abs(p[15]) >= 0.3), "freq_hz": round(float(p[14]), 1), "gain_db": round(float(p[15]), 2), "q": 0.71},
        {"band": 8, "type": "lowpass", "active": bool(lp_active), "freq_hz": round(lp_freq, 1), "gain_db": 0.0, "q": 0.71, "slope": 12},
    ]
    return bands, round(err_before, 2), round(err_after, 2)


def fit_tdr_nova_eq(
    raw_spec_db: np.ndarray,
    ref_spec_db: np.ndarray,
    sr: int,
    bus_name: str,
    max_eq_db: float = 4.0,
) -> tuple[list[dict[str, Any]], float, float]:
    """
    Directly optimize TDR Nova Free's exact 4-band + HPF + LPF topology so all 4 bands
    work together cleanly (never dropping 2 bands from a 6-band fit!).
      - HPF (optional 12 dB/oct)
      - Band 1: Low Shelf (above HPF corner)
      - Band 2: Low-Mid Bell (160 Hz - 900 Hz)
      - Band 3: Presence Bell (950 Hz - 4200 Hz)
      - Band 4: High Shelf (4200 Hz - 11000 Hz)
      - LPF (optional 12 dB/oct)
    """
    freqs = THIRD_OCTAVE_FREQS
    delta = np.asarray(ref_spec_db, dtype=np.float64) - np.asarray(raw_spec_db, dtype=np.float64)
    core_mask = (freqs >= 150.0) & (freqs <= 4000.0)
    delta_target = np.clip(delta - float(np.median(delta[core_mask])), -12.0, 12.0)
    weights = np.where((freqs >= 60.0) & (freqs <= 10000.0), 1.0, 0.55)
    err_before = float(np.sqrt(np.mean((delta_target * weights) ** 2)))

    hp_active = False
    hp_freq = 30.0
    if float(np.mean(delta_target[freqs <= 50.0])) < -3.5:
        hp_active = True
        hp_freq = 35.0 if bus_name in ("drums", "bass") else 80.0
        if bus_name not in ("drums", "bass") and float(np.mean(delta_target[freqs <= 80.0])) < -4.5:
            hp_freq = 100.0

    lp_active = False
    lp_freq = 16000.0
    if float(np.mean(delta_target[freqs >= 12000.0])) < -4.0:
        lp_active = True
        lp_freq = 13500.0 if bus_name == "bass" else 15500.0

    fixed = np.zeros_like(freqs)
    if hp_active:
        fixed += _biquad_mag_db(freqs, sr, "highpass", hp_freq, 0.0, 0.707)
    if lp_active:
        fixed += _biquad_mag_db(freqs, sr, "lowpass", lp_freq, 0.0, 0.707)

    ls_min = max(45.0, hp_freq * 1.45) if hp_active else 45.0
    ls_max = max(160.0, ls_min + 35.0)
    ls_init = min(max(95.0, ls_min + 12.0), ls_max - 5.0)

    # [ls_f, ls_g, b1_f, b1_g, b1_q, b2_f, b2_g, b2_q, hs_f, hs_g]
    # Guardrail: on stereo Drums busses, cap upper-mid presence bell boost (950-4200 Hz) at +1.0 dB
    # so close-mic snare crack/ring never turns harsh or aggressive when applied to new songs!
    drums_pres_max = min(max_eq_db, 1.0) if bus_name == "drums" else max_eq_db
    x0 = np.array([ls_init, 0.0, 380.0, 0.0, 1.0, 2200.0, 0.0, 1.1, 6500.0, 0.0], dtype=np.float64)
    lb = np.array([ls_min, -max_eq_db, max(160.0, ls_min + 20.0), -max_eq_db, 0.5, 950.0, -max_eq_db, 0.5, 4200.0, -max_eq_db], dtype=np.float64)
    ub = np.array([ls_max, max_eq_db, 900.0, max_eq_db, 2.5, 4200.0, drums_pres_max, 2.5, 11000.0, max_eq_db], dtype=np.float64)

    def _eval(p: np.ndarray) -> np.ndarray:
        c = fixed.copy()
        c += _biquad_mag_db(freqs, sr, "low_shelf", p[0], p[1], 0.71)
        c += _biquad_mag_db(freqs, sr, "bell", p[2], p[3], p[4])
        c += _biquad_mag_db(freqs, sr, "bell", p[5], p[6], p[7])
        c += _biquad_mag_db(freqs, sr, "high_shelf", p[8], p[9], 0.71)
        return c

    def _res(p: np.ndarray) -> np.ndarray:
        diff = (_eval(p) - delta_target) * weights
        gains = np.array([p[1], p[3], p[6], p[9]])
        return np.concatenate([diff, gains * 0.08])

    sol = optimize.least_squares(_res, x0, bounds=(lb, ub), max_nfev=300)
    p = sol.x
    err_after = float(np.sqrt(np.mean(((_eval(p) - delta_target) * weights) ** 2)))

    bands: list[dict[str, Any]] = [
        {"band": 1, "type": "highpass", "active": bool(hp_active), "freq_hz": round(hp_freq, 1), "gain_db": 0.0, "q": 0.71, "slope": 12},
        {"band": 2, "type": "low_shelf", "active": bool(abs(p[1]) >= 0.3), "freq_hz": round(float(p[0]), 1), "gain_db": round(float(p[1]), 2), "q": 0.71},
        {"band": 3, "type": "bell", "active": bool(abs(p[3]) >= 0.3), "freq_hz": round(float(p[2]), 1), "gain_db": round(float(p[3]), 2), "q": round(float(p[4]), 2)},
        {"band": 4, "type": "bell", "active": bool(abs(p[6]) >= 0.3), "freq_hz": round(float(p[5]), 1), "gain_db": round(float(p[6]), 2), "q": round(float(p[7]), 2)},
        {"band": 5, "type": "high_shelf", "active": bool(abs(p[9]) >= 0.3), "freq_hz": round(float(p[8]), 1), "gain_db": round(float(p[9]), 2), "q": 0.71},
        {"band": 6, "type": "lowpass", "active": bool(lp_active), "freq_hz": round(lp_freq, 1), "gain_db": 0.0, "q": 0.71, "slope": 12},
    ]
    return bands, round(err_before, 2), round(err_after, 2)


# ── Step 6: Dynamics & Stereo Width Estimation ───────────────────────────────


def estimate_bus_compression(
    raw_metrics: BusMetrics,
    ref_metrics: BusMetrics,
    bus_name: str,
    post_master_buffer_db: float = 2.5,
) -> dict[str, Any]:
    """
    Estimate gentle bus compression using Crest Factor difference with a +2.5 dB
    post-master headroom buffer so transients stay alive for future mastering.
    """
    defaults = BUS_COMP_DEFAULTS.get(
        bus_name,
        {"attack_ms": 15.0, "release_ms": 100.0, "ratio": 2.5, "logic_model": "Studio VCA", "alt_plugin": "UAD API 2500"},
    )
    target_crest = ref_metrics.crest_factor_db + post_master_buffer_db
    crest_excess = raw_metrics.crest_factor_db - target_crest

    if crest_excess <= 0.8:
        return {
            "enabled": False,
            "reason": "Raw bus dynamics already within safe +2.5 dB range of reference.",
            "logic_model": defaults["logic_model"],
            "alt_plugin": defaults["alt_plugin"],
            "threshold_db": 0.0,
            "ratio": defaults["ratio"],
            "attack_ms": defaults["attack_ms"],
            "release_ms": defaults["release_ms"],
            "target_gr_db": 0.0,
            "makeup_db": 0.0,
        }

    # Conservative bus glue: target 2.0 to 4.0 dB average gain reduction
    target_gr = float(np.clip(crest_excess * 0.65, 1.5, 4.0))
    ratio = float(defaults["ratio"])
    # Threshold placed below active RMS/peak window to achieve target_gr
    over_needed = target_gr / (1.0 - 1.0 / ratio)
    # Place threshold relative to active RMS + ~45% of crest
    est_level = raw_metrics.rms_dbfs + min(6.0, raw_metrics.crest_factor_db * 0.42)
    threshold_db = float(np.clip(est_level - over_needed, -36.0, -6.0))
    makeup_db = round(target_gr * 0.75, 1)

    return {
        "enabled": True,
        "reason": f"Raw crest ({raw_metrics.crest_factor_db} dB) exceeds buffered target ({target_crest:.1f} dB).",
        "logic_model": defaults["logic_model"],
        "alt_plugin": defaults["alt_plugin"],
        "threshold_db": round(threshold_db, 1),
        "ratio": ratio,
        "attack_ms": defaults["attack_ms"],
        "release_ms": defaults["release_ms"],
        "target_gr_db": round(target_gr, 1),
        "makeup_db": makeup_db,
    }


def estimate_stereo_width(raw_metrics: BusMetrics, ref_metrics: BusMetrics, bus_name: str) -> dict[str, Any]:
    """Calculate Logic Direction Mixer spread % and flag sub-120 Hz mono-summing if needed."""
    ms_diff_db = ref_metrics.ms_ratio_db - raw_metrics.ms_ratio_db
    # Only adjust width when M/S difference > 1.5 dB and raw has real stereo side info (> -26 dB)
    if abs(ms_diff_db) > 1.5 and raw_metrics.ms_ratio_db > -28.0:
        side_gain_db = float(np.clip(ms_diff_db * 0.75, -6.0, 4.5))
        side_mult = 10.0 ** (side_gain_db / 20.0)
        spread_pct = int(round(np.clip(side_mult * 100.0, 20.0, 165.0)))
        enabled = True
    else:
        side_gain_db = 0.0
        side_mult = 1.0
        spread_pct = 100
        enabled = False

    mono_sub_recommended = (raw_metrics.sub120_correlation < 0.75) or (bus_name == "bass" and raw_metrics.sub120_correlation < 0.90)
    reverb_side_note = (
        f"Reference has +{ms_diff_db:.1f} dB more stereo side energy (likely room/plate reverb or delay send)."
        if ms_diff_db > 2.5
        else ""
    )
    return {
        "enabled": enabled,
        "spread_pct": spread_pct,
        "side_gain_db": round(side_gain_db, 2),
        "side_multiplier": round(side_mult, 3),
        "mono_sub_120hz": mono_sub_recommended,
        "reverb_side_note": reverb_side_note,
    }


def _apply_ms_width_and_sub_mono(audio: np.ndarray, sr: int, width_cfg: dict[str, Any]) -> np.ndarray:
    arr = audio.astype(np.float64)
    if not width_cfg.get("enabled") and not width_cfg.get("mono_sub_120hz"):
        return audio

    mid = 0.5 * (arr[:, 0] + arr[:, 1])
    side = 0.5 * (arr[:, 0] - arr[:, 1])

    if width_cfg.get("enabled"):
        side = side * float(width_cfg.get("side_multiplier", 1.0))

    if width_cfg.get("mono_sub_120hz"):
        nyq = sr * 0.5
        sos_hp = signal.butter(4, min(120.0 / nyq, 0.9), btype="highpass", output="sos")
        side = signal.sosfilt(sos_hp, side)

    out = np.column_stack([mid + side, mid - side])
    return out.astype(np.float32)


# ── Step 7: Offline Pedalboard Processing & Calibration Pipeline ─────────────


def process_bus_audio(
    raw_bus: np.ndarray,
    sr: int,
    trim_db: float,
    eq_bands: list[dict[str, Any]],
    comp_cfg: dict[str, Any],
    width_cfg: dict[str, Any],
    use_tdr_nova: bool = True,
    comp_engine: str = "clean",
    bus_name: str = "bus",
) -> tuple[np.ndarray, dict[str, Any]]:
    """
    Process a stereo bus through pedalboard DSP:
      - EQ: TDR Nova VST3 (default) or pedalboard built-in biquads
      - Compression (`comp_engine`):
          * "clean" -> transparent pedalboard.Compressor
          * "nova"  -> TDR Nova built-in W-Band wideband compressor (1 plugin per bus!)
          * "uad"   -> UADx API 2500 (Drums/Guitar) or UADx LA-2A Silver (Bass/Keys/Sax),
                       auto-calibrated to hit target GR with automatic fallback to "clean"
      - Stereo Width: M/S width + optional sub-120 Hz mono-summing
    """
    comp_engine = (comp_engine or "clean").strip().lower()
    pre_plugins: list[Any] = [pb.Gain(gain_db=float(trim_db))]
    tdr_applied: dict[str, Any] = {}
    used_tdr = False
    nova_handles_comp = bool(use_tdr_nova and comp_engine == "nova" and comp_cfg.get("enabled"))

    if use_tdr_nova:
        try:
            nova, applied = build_tdr_nova_plugin(
                eq_bands,
                comp_cfg=comp_cfg if nova_handles_comp else None,
                prefer_format="VST3",
            )
            if nova is not None:
                pre_plugins.append(nova)
                tdr_applied = applied
                used_tdr = True
        except Exception:
            used_tdr = False
            nova_handles_comp = False

    if not used_tdr:
        for b in eq_bands:
            if not b.get("active"):
                continue
            t = b["type"]
            f = float(b["freq_hz"])
            g = float(b.get("gain_db", 0.0))
            q = float(b.get("q", 0.71))
            if t == "highpass":
                pre_plugins.append(pb.HighpassFilter(cutoff_frequency_hz=f))
            elif t == "lowpass":
                pre_plugins.append(pb.LowpassFilter(cutoff_frequency_hz=f))
            elif t == "low_shelf":
                pre_plugins.append(pb.LowShelfFilter(cutoff_frequency_hz=f, gain_db=g, q=q))
            elif t == "high_shelf":
                pre_plugins.append(pb.HighShelfFilter(cutoff_frequency_hz=f, gain_db=g, q=q))
            elif t == "bell":
                pre_plugins.append(pb.PeakFilter(cutoff_frequency_hz=f, gain_db=g, q=q))

    # Run Gain + EQ stage first so UAD compressor calibration sees the exact post-EQ bus level
    post_eq = pb.Pedalboard(pre_plugins)(np.ascontiguousarray(raw_bus, dtype=np.float32), sr)

    comp_engine_used = "bypassed"
    uad_comp_info: dict[str, Any] = {}
    uad_juce_state: Optional[bytes] = None
    processed = post_eq

    if comp_cfg.get("enabled"):
        if nova_handles_comp:
            comp_engine_used = "nova_wideband"
        elif comp_engine == "uad":
            uad_plug, uad_meta, uad_state = build_uad_compressor_plugin(bus_name, comp_cfg, post_eq, sr)
            if uad_plug is not None:
                processed = pb.Pedalboard([uad_plug])(np.ascontiguousarray(post_eq, dtype=np.float32), sr)
                comp_engine_used = uad_meta.get("plugin_name", "UAD")
                uad_comp_info = uad_meta
                uad_juce_state = uad_state
            else:
                # Graceful fallback to clean pedalboard Compressor if UAD iLok isn't reachable
                uad_comp_info = uad_meta
                comp_plugins: list[Any] = [
                    pb.Compressor(
                        threshold_db=float(comp_cfg["threshold_db"]),
                        ratio=float(comp_cfg["ratio"]),
                        attack_ms=float(comp_cfg["attack_ms"]),
                        release_ms=float(comp_cfg["release_ms"]),
                    )
                ]
                if abs(float(comp_cfg.get("makeup_db", 0.0))) >= 0.1:
                    comp_plugins.append(pb.Gain(gain_db=float(comp_cfg["makeup_db"])))
                processed = pb.Pedalboard(comp_plugins)(np.ascontiguousarray(post_eq, dtype=np.float32), sr)
                comp_engine_used = "clean_fallback"
        else:
            comp_plugins = [
                pb.Compressor(
                    threshold_db=float(comp_cfg["threshold_db"]),
                    ratio=float(comp_cfg["ratio"]),
                    attack_ms=float(comp_cfg["attack_ms"]),
                    release_ms=float(comp_cfg["release_ms"]),
                )
            ]
            if abs(float(comp_cfg.get("makeup_db", 0.0))) >= 0.1:
                comp_plugins.append(pb.Gain(gain_db=float(comp_cfg["makeup_db"])))
            processed = pb.Pedalboard(comp_plugins)(np.ascontiguousarray(post_eq, dtype=np.float32), sr)
            comp_engine_used = "pedalboard_clean"

    processed = _apply_ms_width_and_sub_mono(processed, sr, width_cfg)
    processed = np.nan_to_num(processed, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    return processed, {
        "used_tdr_nova": used_tdr,
        "tdr_nova_settings": tdr_applied,
        "comp_engine_used": comp_engine_used,
        "uad_comp_settings": uad_comp_info,
        "uad_juce_state": uad_juce_state,
    }


def _level_match_to_lufs(audio: np.ndarray, sr: int, target_lufs: float = -14.0, ceiling_db: float = -0.5) -> np.ndarray:
    arr = audio.astype(np.float64)
    meter = pyln.Meter(sr)
    cur_lufs = float(meter.integrated_loudness(arr))
    if not math.isfinite(cur_lufs) or cur_lufs <= -69.0:
        return audio.astype(np.float32)
    gain_db = float(np.clip(target_lufs - cur_lufs, -24.0, 24.0))
    scaled = arr * (10.0 ** (gain_db / 20.0))
    ceil_lin = 10.0 ** (ceiling_db / 20.0)
    pk = float(np.max(np.abs(scaled)))
    if pk > ceil_lin:
        # Preserve exact relative balance by limiting only tiny overshoots softly
        knee = ceil_lin * 0.93
        abs_s = np.abs(scaled)
        over = abs_s > knee
        if np.any(over):
            ex = (abs_s[over] - knee) / max(1e-9, ceil_lin - knee)
            scaled[over] = np.sign(scaled[over]) * (knee + (ceil_lin - knee) * np.tanh(ex))
        scaled = np.clip(scaled, -ceil_lin, ceil_lin)
    return scaled.astype(np.float32)


def run_calibration(
    *,
    busses: dict[str, dict[str, Any]],
    sr: int,
    output_dir: Path,
    song_name: str = "Song",
    headroom_db: float = -6.0,
    max_eq_db: float = 4.0,
    use_tdr_nova: bool = True,
    comp_engine: str = "clean",
    warmth: str = "off",
    daw: str = "logic",
    install_presets: bool = False,
    ab_target_lufs: float = -14.0,
    log_cb: Optional[Callable[[str], None]] = None,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """
    Execute the full multitrack-to-bus calibration pipeline and export all WAVs & DAW presets.
    `check_cancelled` may raise to stop the run; it is not called while presets are being
    installed, so a cancelled run never leaves a half-updated set in the DAW folders.
    """
    out_root = Path(output_dir)
    busses_dir = out_root / "processed_busses"
    ab_dir = out_root / "ab_test"
    nova_dir = out_root / "tdr_nova_presets"
    aupreset_dir = out_root / "logic_aupresets"
    vstpreset_dir = out_root / "vst3_presets"
    daw = (daw or "logic").strip().lower()
    export_au = daw in ("logic", "all")
    export_vst3 = daw in ("vst3", "all")
    busses_dir.mkdir(parents=True, exist_ok=True)
    ab_dir.mkdir(parents=True, exist_ok=True)

    # 1. Estimate a single song-wide consensus DAW bounce offset across all busses
    #    (so if the engineer trimmed a 2s count-in, ALL busses shift identically and stay 100% locked!)
    macro_votes: list[tuple[float, int, str]] = []
    for bname, binfo in busses.items():
        ref_m_mono = binfo["ref_audio"].mean(axis=1)
        raw_monos = [t["audio"].mean(axis=1) for t in binfo["raw_tracks"]]
        if check_cancelled:
            check_cancelled()
        mlag, mcorr = _estimate_macro_offset_samples(ref_m_mono, raw_monos, sr)
        macro_votes.append((mcorr, mlag, bname))

    # Pick consensus offset: median across all high-confidence busses (corr >= 0.65),
    # then refine using the strongest anchor bus (waveform if |r|>=0.25 else fine 2ms envelope).
    macro_votes.sort(key=lambda x: x[0], reverse=True)
    best_corr, best_macro, best_bus = macro_votes[0]
    strong_lags = [lag for corr, lag, _bn in macro_votes if corr >= 0.65]
    seed_macro = int(round(float(np.median(strong_lags)))) if strong_lags else best_macro
    if best_corr >= 0.45:
        b_ref = busses[best_bus]["ref_audio"].mean(axis=1)
        b_raws = [t["audio"].mean(axis=1) for t in busses[best_bus]["raw_tracks"]]
        consensus_offset = _refine_sample_offset(b_ref, b_raws, sr, seed_macro, search_rad=int(sr * 0.015))
    else:
        consensus_offset = 0

    if log_cb:
        log_cb(
            f"[SYNC] Global DAW bounce alignment: {consensus_offset} samples "
            f"({consensus_offset / float(sr):+.4f}s, anchor={best_bus}, env_corr={best_corr:.2f})"
        )

    # 2. Recover individual track faders/pans & sum each bus (all locked to consensus_offset!)
    bus_work: dict[str, dict[str, Any]] = {}
    max_len = 0

    for bname, binfo in busses.items():
        if check_cancelled:
            check_cancelled()
        if log_cb:
            log_cb(f"[{bname.upper()}] Recovering faders/pans for {len(binfo['raw_tracks'])} track(s)...")
        raw_bus, recoveries, latency_samples, method = recover_bus_faders_and_pan(
            binfo["raw_tracks"], binfo["ref_audio"], sr, forced_offset_samples=consensus_offset
        )
        max_len = max(max_len, raw_bus.shape[0], binfo["ref_audio"].shape[0])
        raw_m = analyze_bus(raw_bus, sr)
        ref_m = analyze_bus(binfo["ref_audio"], sr)
        bus_work[bname] = {
            "bus_name": bname,
            "ref_path": binfo["ref_path"],
            "raw_bus": raw_bus,
            "ref_audio": binfo["ref_audio"],
            "recoveries": recoveries,
            "latency_samples": latency_samples,
            "recovery_method": method,
            "raw_metrics": raw_m,
            "ref_metrics": ref_m,
        }
        if log_cb:
            log_cb(
                f"  -> Method: {method} (R^2={recoveries[0].fit_r2:.2f}, latency={latency_samples} smp) | "
                f"Raw {raw_m.lufs} LUFS vs Ref {ref_m.lufs} LUFS"
            )

    # 2. Compute relative LUFS bus trims (preserve engineer's inter-bus balance!)
    ref_lufs_vals = [bw["ref_metrics"].lufs for bw in bus_work.values() if bw["ref_metrics"].lufs > -65.0]
    anchor_ref_lufs = max(ref_lufs_vals) if ref_lufs_vals else -14.0
    # Nominal starting bus anchor at -20 LUFS before master headroom scaling
    nominal_bus_lufs = -20.0

    if check_cancelled:
        check_cancelled()
    for bname, bw in bus_work.items():
        if check_cancelled and not install_presets:
            check_cancelled()
        rel_offset = bw["ref_metrics"].lufs - anchor_ref_lufs
        desired_bus_lufs = nominal_bus_lufs + rel_offset
        if bw["raw_metrics"].lufs > -65.0:
            trim_db = float(np.clip(desired_bus_lufs - bw["raw_metrics"].lufs, -24.0, 24.0))
        else:
            trim_db = 0.0
        bw["initial_trim_db"] = round(trim_db, 2)

        # Optional Step A (Analog Warmth Pre-EQ): UADx Pultec EQP-1A + UADx Oxide Tape (CCIR)
        # run BEFORE fitting TDR Nova so TDR Nova automatically cleans up any tape low-mid bump
        # while keeping 100% of the tube/tape harmonic richness & transient rounding!
        bus_for_eq = bw["raw_bus"]
        spec_for_eq = np.asarray(bw["raw_metrics"].spectrum_db)
        pultec_meta: dict[str, Any] = {}
        pultec_state: Optional[bytes] = None
        tape_meta: dict[str, Any] = {}
        tape_state: Optional[bytes] = None
        pre_analog_changed = False

        if warmth in ("subtle", "warm") and bname in ("bass", "drums"):
            pultec_plug, p_meta, p_state = build_uad_pultec_plugin(bname, warmth=warmth)
            if pultec_plug is not None:
                bus_for_eq = pb.Pedalboard([pultec_plug])(np.ascontiguousarray(bus_for_eq, dtype=np.float32), sr)
                pultec_meta = p_meta
                pultec_state = p_state
                pre_analog_changed = True

        if warmth in ("subtle", "warm"):
            tape_plug, t_meta, t_state = build_uad_oxide_tape_plugin(bname, warmth=warmth)
            if tape_plug is not None:
                # Feed tape at nominal bus level (~-20 LUFS) then undo trim so downstream gain-staging stays identical
                trimmed_for_tape = bus_for_eq * float(10.0 ** (trim_db / 20.0))
                taped = pb.Pedalboard([tape_plug])(np.ascontiguousarray(trimmed_for_tape, dtype=np.float32), sr)
                bus_for_eq = (taped * float(10.0 ** (-trim_db / 20.0))).astype(np.float32)
                tape_meta = t_meta
                tape_state = t_state
                pre_analog_changed = True

        if pre_analog_changed:
            spec_for_eq = np.asarray(analyze_bus(bus_for_eq, sr).spectrum_db)

        # Store mean-centered 1/3-octave spectral delta (Ref - PreEQ) for multi-song template averaging
        core_mask = (THIRD_OCTAVE_FREQS >= 150.0) & (THIRD_OCTAVE_FREQS <= 4000.0)
        raw_delta = np.asarray(bw["ref_metrics"].spectrum_db, dtype=np.float64) - np.asarray(spec_for_eq, dtype=np.float64)
        centered_delta = np.clip(raw_delta - float(np.median(raw_delta[core_mask])), -12.0, 12.0)
        bw["spectral_delta_db"] = [round(float(v), 3) for v in centered_delta]
        bw["relative_ref_lufs_db"] = round(float(rel_offset), 3)

        # Fit 8-band Logic Channel EQ (reference table) + dedicated optimal 4-band TDR Nova EQ
        eq_bands, err_before, err_after = fit_logic_channel_eq(
            spec_for_eq,
            np.asarray(bw["ref_metrics"].spectrum_db),
            sr=sr,
            bus_name=bname,
            max_eq_db=max_eq_db,
        )
        tdr_eq_bands, _tdr_eb, _tdr_ea = fit_tdr_nova_eq(
            spec_for_eq,
            np.asarray(bw["ref_metrics"].spectrum_db),
            sr=sr,
            bus_name=bname,
            max_eq_db=max_eq_db,
        )
        # Analyze level-trimmed bus for accurate compressor threshold placement
        trimmed_raw = bus_for_eq * (10.0 ** (trim_db / 20.0))
        trimmed_m = analyze_bus(trimmed_raw, sr)
        comp_cfg = estimate_bus_compression(trimmed_m, bw["ref_metrics"], bname)
        width_cfg = estimate_stereo_width(bw["raw_metrics"], bw["ref_metrics"], bname)

        processed, dsp_info = process_bus_audio(
            bus_for_eq,
            sr=sr,
            trim_db=trim_db,
            eq_bands=tdr_eq_bands if use_tdr_nova else eq_bands,
            comp_cfg=comp_cfg,
            width_cfg=width_cfg,
            use_tdr_nova=use_tdr_nova,
            comp_engine=comp_engine,
            bus_name=bname,
        )

        dsp_info["pultec_settings"] = pultec_meta
        dsp_info["tape_settings"] = tape_meta

        # Re-align processed bus LUFS tightly to desired_bus_lufs so EQ/comp/tape never breaks relative bus balance
        proc_m_pre = analyze_bus(processed, sr)
        if proc_m_pre.lufs > -65.0:
            fine_trim = float(np.clip(desired_bus_lufs - proc_m_pre.lufs, -12.0, 12.0))
            processed = processed * float(10.0 ** (fine_trim / 20.0))
        else:
            fine_trim = 0.0

        bw["eq_bands"] = eq_bands
        bw["spectral_error_before_db"] = err_before
        bw["spectral_error_after_fit_db"] = err_after
        bw["comp_cfg"] = comp_cfg
        bw["width_cfg"] = width_cfg
        bw["dsp_info"] = dsp_info
        bw["processed_bus"] = _pad_or_trim(processed, max_len)
        bw["total_trim_db"] = round(trim_db + fine_trim, 2)

        safe_song = sanitize_filename(song_name)
        suffix_tag = f" ({warmth.title()})" if warmth in ("subtle", "warm") else ""
        preset_label = f"{safe_song} - {bname.title()}{suffix_tag}"
        installed_presets: list[str] = []

        def _export_multi_daw(plugin_key: str, juce_state: Optional[bytes], vst_bytes: Optional[bytes]) -> tuple[Optional[str], Optional[str]]:
            au_out: Optional[str] = None
            vst_out: Optional[str] = None
            meta = PLUGIN_AU_META[plugin_key]
            if export_au and juce_state:
                au_path = aupreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{preset_label}.aupreset"
                write_aupreset_from_juce_state(au_path, preset_label, plugin_key, juce_state)
                au_out = str(au_path)
                if install_presets:
                    inst = install_aupreset_to_logic(au_path, plugin_key)
                    if inst:
                        installed_presets.append(str(inst))
            if export_vst3 and vst_bytes:
                vp_path = vstpreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{preset_label}.vstpreset"
                write_vstpreset_file(vp_path, vst_bytes)
                vst_out = str(vp_path)
                if install_presets:
                    inst = install_vstpreset_to_daw(vp_path, plugin_key)
                    if inst:
                        installed_presets.append(str(inst))
            return au_out, vst_out

        # Export TDR Nova XML + Logic `.aupreset` + cross-DAW `.vstpreset`
        tdr_settings = dsp_info.get("tdr_nova_settings") or {}
        if tdr_settings:
            preset_file = nova_dir / f"{safe_song}_{bname}_TDR_Nova.xml"
            write_tdr_nova_xml_preset(preset_file, tdr_settings)
            bw["tdr_nova_preset_path"] = str(preset_file)
            au_p, vst_p = _export_multi_daw("tdr_nova", tdr_settings.get("juce_state"), tdr_settings.get("vstpreset_bytes"))
            bw["tdr_nova_aupreset_path"] = au_p
            bw["tdr_nova_vstpreset_path"] = vst_p
        else:
            bw["tdr_nova_preset_path"] = None
            bw["tdr_nova_aupreset_path"] = None
            bw["tdr_nova_vstpreset_path"] = None

        # Export UAD Compressor presets if engaged
        uad_state = dsp_info.get("uad_juce_state")
        uad_meta = dsp_info.get("uad_comp_settings") or {}
        if uad_meta.get("plugin_key") and (uad_state or uad_meta.get("vstpreset_bytes")):
            au_p, vst_p = _export_multi_daw(uad_meta["plugin_key"], uad_state, uad_meta.get("vstpreset_bytes"))
            bw["comp_aupreset_path"] = au_p
            bw["comp_vstpreset_path"] = vst_p
        else:
            bw["comp_aupreset_path"] = None
            bw["comp_vstpreset_path"] = None

        # Export UAD Pultec EQP-1A & UAD Oxide Tape presets if engaged
        if pultec_state or pultec_meta.get("vstpreset_bytes"):
            au_p, vst_p = _export_multi_daw("uad_pultec_eqp1a", pultec_state, pultec_meta.get("vstpreset_bytes"))
            bw["pultec_aupreset_path"] = au_p
            bw["pultec_vstpreset_path"] = vst_p
        else:
            bw["pultec_aupreset_path"] = None
            bw["pultec_vstpreset_path"] = None

        if tape_state or tape_meta.get("vstpreset_bytes"):
            au_p, vst_p = _export_multi_daw("uad_oxide_tape", tape_state, tape_meta.get("vstpreset_bytes"))
            bw["tape_aupreset_path"] = au_p
            bw["tape_vstpreset_path"] = vst_p
        else:
            bw["tape_aupreset_path"] = None
            bw["tape_vstpreset_path"] = None

        bw["installed_aupresets"] = installed_presets

    # 3. Sum all processed busses and apply uniform master headroom trim to hit `headroom_db` True Peak!
    raw_sum = np.zeros((max_len, 2), dtype=np.float64)
    ref_sum = np.zeros((max_len, 2), dtype=np.float64)
    for bw in bus_work.values():
        raw_sum += bw["processed_bus"].astype(np.float64)
        ref_sum += _pad_or_trim(bw["ref_audio"], max_len).astype(np.float64)

    sum_tp_db = _measure_true_peak_dbtp(raw_sum.astype(np.float32))
    master_trim_db = float(headroom_db - sum_tp_db) if sum_tp_db > -60.0 else 0.0
    master_trim_lin = float(10.0 ** (master_trim_db / 20.0))

    rough_mix = (raw_sum * master_trim_lin).astype(np.float32)

    # Export each processed bus (scaled by the exact same uniform master_trim so summing them equals rough_mix!)
    report_busses: dict[str, Any] = {}
    for bname, bw in bus_work.items():
        final_bus = (bw["processed_bus"] * master_trim_lin).astype(np.float32)
        bus_wav = busses_dir / f"{bname}.wav"
        sf.write(str(bus_wav), final_bus, sr, subtype="PCM_24", format="WAV")

        proc_m = analyze_bus(final_bus, sr)
        # Compute ACTUAL post-DSP RMS spectral error (mean-centered over 150Hz-4kHz)
        core = (THIRD_OCTAVE_FREQS >= 150.0) & (THIRD_OCTAVE_FREQS <= 4000.0)
        wts = np.where((THIRD_OCTAVE_FREQS >= 60.0) & (THIRD_OCTAVE_FREQS <= 10000.0), 1.0, 0.55)
        d_post = np.asarray(bw["ref_metrics"].spectrum_db) - np.asarray(proc_m.spectrum_db)
        d_post -= float(np.median(d_post[core]))
        actual_err_after = round(float(np.sqrt(np.mean((np.clip(d_post, -12.0, 12.0) * wts) ** 2))), 2)

        final_trim = round(bw["total_trim_db"] + master_trim_db, 2)
        _strip_keys = ("live_xml", "juce_state", "vstpreset_bytes")
        clean_tdr = {k: v for k, v in (bw["dsp_info"].get("tdr_nova_settings") or {}).items() if k not in _strip_keys}
        clean_uad_comp = {k: v for k, v in (bw["dsp_info"].get("uad_comp_settings") or {}).items() if k not in _strip_keys}
        clean_pultec = {k: v for k, v in (bw["dsp_info"].get("pultec_settings") or {}).items() if k not in _strip_keys}
        clean_tape = {k: v for k, v in (bw["dsp_info"].get("tape_settings") or {}).items() if k not in _strip_keys}
        report_busses[bname] = {
            "bus_name": bname,
            "ref_path": bw["ref_path"],
            "processed_wav": str(bus_wav),
            "tdr_nova_preset": bw["tdr_nova_preset_path"],
            "tdr_nova_aupreset": bw.get("tdr_nova_aupreset_path"),
            "tdr_nova_vstpreset": bw.get("tdr_nova_vstpreset_path"),
            "comp_aupreset": bw.get("comp_aupreset_path"),
            "comp_vstpreset": bw.get("comp_vstpreset_path"),
            "pultec_aupreset": bw.get("pultec_aupreset_path"),
            "pultec_vstpreset": bw.get("pultec_vstpreset_path"),
            "tape_aupreset": bw.get("tape_aupreset_path"),
            "tape_vstpreset": bw.get("tape_vstpreset_path"),
            "installed_aupresets": bw.get("installed_aupresets", []),
            "used_tdr_nova": bool(bw["dsp_info"].get("used_tdr_nova")),
            "tdr_nova_settings": clean_tdr,
            "comp_engine_used": bw["dsp_info"].get("comp_engine_used", "bypassed"),
            "uad_comp_settings": clean_uad_comp,
            "pultec_settings": clean_pultec,
            "tape_settings": clean_tape,
            "latency_samples": bw["latency_samples"],
            "recovery_method": bw["recovery_method"],
            "track_recoveries": [asdict(r) for r in bw["recoveries"]],
            "bus_trim_db": final_trim,
            "relative_ref_lufs_db": bw.get("relative_ref_lufs_db", 0.0),
            "spectral_delta_db": bw.get("spectral_delta_db", []),
            "eq_bands": bw["eq_bands"],
            "comp": bw["comp_cfg"],
            "width": bw["width_cfg"],
            "raw_metrics": asdict(bw["raw_metrics"]),
            "processed_metrics": asdict(proc_m),
            "ref_metrics": asdict(bw["ref_metrics"]),
            "spectral_error_before_db": bw["spectral_error_before_db"],
            "spectral_error_after_db": actual_err_after,
        }
        if log_cb:
            c_eng = bw["dsp_info"].get("comp_engine_used", "bypassed")
            log_cb(
                f"  [{bname.upper()}] Processed ({c_eng}) -> {proc_m.lufs} LUFS | Crest {proc_m.crest_factor_db} dB "
                f"(Ref {bw['ref_metrics'].crest_factor_db} dB) | Spectral Err: {bw['spectral_error_before_db']} -> {actual_err_after} dB"
            )

    # Export rough_mix.wav (-6 dBFS True Peak) + loudness-matched A/B files
    rough_wav = out_root / "rough_mix.wav"
    sf.write(str(rough_wav), rough_mix, sr, subtype="PCM_24", format="WAV")

    rough_ab = _level_match_to_lufs(rough_mix, sr, target_lufs=ab_target_lufs, ceiling_db=-0.5)
    ref_ab = _level_match_to_lufs(ref_sum.astype(np.float32), sr, target_lufs=ab_target_lufs, ceiling_db=-0.5)
    rough_ab_wav = ab_dir / "rough_mix_lufs_matched.wav"
    ref_ab_wav = ab_dir / "ref_sum_lufs_matched.wav"
    sf.write(str(rough_ab_wav), rough_ab, sr, subtype="PCM_24", format="WAV")
    sf.write(str(ref_ab_wav), ref_ab, sr, subtype="PCM_24", format="WAV")

    rough_m = analyze_bus(rough_mix, sr)
    ref_sum_m = analyze_bus(ref_sum.astype(np.float32), sr)

    if log_cb:
        log_cb(
            f"[SUM] rough_mix.wav -> {rough_m.lufs} LUFS | True Peak {rough_m.true_peak_dbtp} dBTP | "
            f"Crest {rough_m.crest_factor_db} dB (Ref Sum Crest: {ref_sum_m.crest_factor_db} dB)"
        )

    return {
        "song_name": song_name,
        "sample_rate": sr,
        "headroom_target_db": headroom_db,
        "max_eq_db": max_eq_db,
        "comp_engine": comp_engine,
        "warmth": warmth,
        "daw": daw,
        "install_presets": install_presets,
        "ab_target_lufs": ab_target_lufs,
        "master_trim_db": round(master_trim_db, 2),
        "outputs": {
            "rough_mix_wav": str(rough_wav),
            "ab_rough_wav": str(rough_ab_wav),
            "ab_ref_wav": str(ref_ab_wav),
            "aupreset_dir": str(aupreset_dir) if export_au else None,
            "vstpreset_dir": str(vstpreset_dir) if export_vst3 else None,
        },
        "sum_metrics": {
            "rough_mix": asdict(rough_m),
            "ref_sum": asdict(ref_sum_m),
        },
        "busses": report_busses,
    }
