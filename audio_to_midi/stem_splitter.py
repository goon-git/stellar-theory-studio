"""
Stem Splitter (Built-in DSP Fast Split + Optional Demucs AI Engine)
===================================================================
Splits a stereo audio file into WAV stems for Chords, Melody/Bass, and Drums.
  - Built-in DSP engine ("dsp"): Zero extra dependencies; uses stereo HPSS +
    zero-phase Linkwitz-Riley / Butterworth crossovers to isolate:
      * drums.wav (percussive layer)
      * bass.wav (harmonic low-end <= 220 Hz)
      * harmonic.wav (harmonic mid/high >= 200 Hz — ideal for chords & lead)
      * lead_center.wav (center-channel mid/upper harmonic — ideal for melody)
  - Optional AI engine ("demucs_4s" / "demucs_6s"): Uses Meta's Demucs if
    installed on the system (htdemucs 4-stem or htdemucs_6s 6-stem).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np
import soundfile as sf
from scipy import signal

from stellar_common.tools import find_tool, subprocess_kwargs

from .audio_io import load_audio_stereo_native

ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool]


def _find_demucs_command() -> list[str] | None:
    # find_tool also checks Homebrew and pipx folders, which an app opened from Finder
    # does not have on its PATH.
    exe = find_tool("demucs", extra_mac_paths=(str(Path.home() / ".local" / "bin" / "demucs"),))
    if os.path.isfile(exe):
        return [exe]
    if not getattr(sys, "frozen", False) and importlib.util.find_spec("demucs") is not None:
        return [sys.executable, "-m", "demucs"]
    return None


def detect_stem_backends() -> dict[str, Any]:
    """Return available stem splitting engines and install status."""
    demucs_cmd = _find_demucs_command()
    demucs_ok = demucs_cmd is not None
    backends = [
        {
            "id": "dsp",
            "name": "Built-in DSP Fast Split (Drums / Bass / Harmonic / Lead)",
            "available": True,
            "stems": ["drums", "bass", "harmonic", "lead_center"],
        },
        {
            "id": "demucs_4s",
            "name": "Demucs AI 4-Stem (Drums / Bass / Vocals / Other)",
            "available": demucs_ok,
            "stems": ["drums", "bass", "vocals", "other"],
        },
        {
            "id": "demucs_6s",
            "name": "Demucs AI 6-Stem (+ Guitar & Piano)",
            "available": demucs_ok,
            "stems": ["drums", "bass", "vocals", "guitar", "piano", "other"],
        },
    ]
    return {
        "ok": True,
        "demucs_available": demucs_ok,
        "demucs_hint": ""
        if demucs_ok
        else "Optional AI separation: install Demucs (`pip install demucs`) to unlock 4-stem & 6-stem AI splitting.",
        "backends": backends,
    }


def _zero_phase_filter(audio_2d: np.ndarray, sr: int, cutoff_hz: float, btype: str) -> np.ndarray:
    nyq = 0.5 * sr
    norm = max(1e-4, min(0.99, cutoff_hz / nyq))
    sos = signal.butter(4, norm, btype=btype, output="sos")
    out = np.empty_like(audio_2d, dtype=np.float32)
    for ch in range(audio_2d.shape[1]):
        out[:, ch] = signal.sosfiltfilt(sos, audio_2d[:, ch].astype(np.float64)).astype(np.float32)
    return out


def _split_dsp(
    input_path: Path,
    output_dir: Path,
    margin: float = 2.5,
    bass_crossover_hz: float = 220.0,
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    if progress:
        progress(0.08, f"Loading {input_path.name}...")
    audio, sr = load_audio_stereo_native(input_path)
    n_samples, n_ch = audio.shape
    if n_samples == 0:
        raise ValueError("Input audio file is empty.")

    if progress:
        progress(0.25, "Running harmonic / percussive separation (HPSS)...")

    harmonic = np.empty_like(audio, dtype=np.float32)
    percussive = np.empty_like(audio, dtype=np.float32)
    for ch in range(n_ch):
        h_ch, p_ch = librosa.effects.hpss(audio[:, ch], margin=float(margin))
        harmonic[:, ch] = h_ch.astype(np.float32)
        percussive[:, ch] = p_ch.astype(np.float32)

    if progress:
        progress(0.60, "Splitting harmonic layer into Bass, Chords/Harmonic & Center Lead...")

    bass = _zero_phase_filter(harmonic, sr, bass_crossover_hz, "lowpass")
    upper_harm = _zero_phase_filter(harmonic, sr, max(120.0, bass_crossover_hz * 0.9), "highpass")

    # Center-channel extraction (Mid minus scaled Side) for solo/lead instruments
    if n_ch >= 2:
        mid = 0.5 * (upper_harm[:, 0] + upper_harm[:, 1])
        side = 0.5 * (upper_harm[:, 0] - upper_harm[:, 1])
        # Soft center emphasis via spectral mask
        stft_m = librosa.stft(mid)
        stft_s = librosa.stft(side)
        mag_m = np.abs(stft_m)
        mag_s = np.abs(stft_s)
        mask = np.clip((mag_m - 0.85 * mag_s) / (mag_m + 1e-7), 0.0, 1.0)
        lead_mono = librosa.istft(stft_m * mask, length=n_samples).astype(np.float32)
        lead_2d = np.column_stack([lead_mono, lead_mono])
    else:
        lead_2d = upper_harm.copy()

    # Band-focus lead stem to typical melody range (200 Hz .. 6000 Hz)
    lead_2d = _zero_phase_filter(lead_2d, sr, 200.0, "highpass")
    if sr > 13000:
        lead_2d = _zero_phase_filter(lead_2d, sr, 6000.0, "lowpass")

    stem_folder = output_dir / f"{input_path.stem}_stems"
    stem_folder.mkdir(parents=True, exist_ok=True)

    if progress:
        progress(0.82, "Writing WAV stems...")

    stem_specs = [
        ("drums", "Drums (Percussive)", percussive, "drums"),
        ("bass", "Bass (Low Harmonic)", bass, "melody"),
        ("harmonic", "Harmonic (Chords & Keys/Guitar)", upper_harm, "chords"),
        ("lead_center", "Lead / Melody (Center Focus)", lead_2d, "melody"),
    ]
    stems_out: dict[str, dict[str, Any]] = {}
    for key, label, buf, role in stem_specs:
        peak = float(np.max(np.abs(buf)))
        if peak > 0.98:
            buf = (buf * (0.98 / peak)).astype(np.float32)
        out_file = stem_folder / f"{input_path.stem}_{key}.wav"
        sf.write(str(out_file), buf, sr, subtype="PCM_24")
        stems_out[key] = {
            "key": key,
            "label": label,
            "path": str(out_file),
            "role": role,
        }

    if progress:
        progress(1.0, f"Saved {len(stems_out)} stems to {stem_folder.name}")

    return {
        "ok": True,
        "engine": "dsp",
        "output_dir": str(stem_folder),
        "sample_rate": sr,
        "duration_sec": round(n_samples / float(sr), 2),
        "stems": stems_out,
    }


def _split_demucs(
    input_path: Path,
    output_dir: Path,
    model_name: str,
    progress: ProgressFn | None = None,
    should_cancel: CancelFn | None = None,
) -> dict[str, Any]:
    cmd_base = _find_demucs_command()
    if cmd_base is None:
        raise RuntimeError(
            "Demucs is not installed. Select 'Built-in DSP Fast Split' or install Demucs (`pip install demucs`)."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    if progress:
        progress(0.10, f"Running Demucs ({model_name}) on {input_path.name}...")

    cmd = [*cmd_base, "-n", model_name, "-o", str(output_dir), str(input_path)]
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **subprocess_kwargs(text=True)
    ) as proc:
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if should_cancel is not None and should_cancel():
                    proc.kill()
                    raise InterruptedError("Cancelled by user") from None
    if proc.returncode != 0:
        err_tail = (err or out or "").strip().splitlines()[-4:]
        raise RuntimeError(f"Demucs failed: {' | '.join(err_tail)}")

    stem_folder = output_dir / model_name / input_path.stem
    if not stem_folder.is_dir():
        raise RuntimeError(f"Demucs completed but expected stem folder was not found: {stem_folder}")

    role_map = {
        "drums": ("Drums (AI)", "drums"),
        "bass": ("Bass (AI)", "melody"),
        "vocals": ("Vocals / Lead (AI)", "melody"),
        "guitar": ("Guitar (AI)", "chords"),
        "piano": ("Piano / Keys (AI)", "chords"),
        "other": ("Other / Chords (AI)", "chords"),
    }
    stems_out: dict[str, dict[str, Any]] = {}
    for wav in sorted(stem_folder.glob("*.wav")):
        key = wav.stem.lower()
        label, role = role_map.get(key, (key.title(), "chords"))
        stems_out[key] = {
            "key": key,
            "label": label,
            "path": str(wav),
            "role": role,
        }

    if progress:
        progress(1.0, f"Demucs produced {len(stems_out)} AI stems in {stem_folder.name}")

    return {
        "ok": True,
        "engine": model_name,
        "output_dir": str(stem_folder),
        "stems": stems_out,
    }


def split_audio_stems(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    engine: str = "dsp",
    margin: float = 2.5,
    bass_crossover_hz: float = 220.0,
    progress: ProgressFn | None = None,
    should_cancel: CancelFn | None = None,
) -> dict[str, Any]:
    """Split an audio file into WAV stems using built-in DSP or optional Demucs."""
    inp = Path(input_path)
    out = Path(output_dir)
    if not inp.is_file():
        raise FileNotFoundError(f"Input audio file not found: {inp}")
    if engine == "demucs_4s":
        return _split_demucs(inp, out, "htdemucs", progress=progress, should_cancel=should_cancel)
    if engine == "demucs_6s":
        return _split_demucs(inp, out, "htdemucs_6s", progress=progress, should_cancel=should_cancel)
    return _split_dsp(
        inp,
        out,
        margin=margin,
        bass_crossover_hz=bass_crossover_hz,
        progress=progress,
    )
