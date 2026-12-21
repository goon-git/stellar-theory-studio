"""End-to-end tests for audio_to_midi/ (Stem Splitter, Chords, Melody/Bass, Drums, SMF writer)."""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from audio_to_midi import (  # noqa: E402
    detect_chords_to_midi,
    detect_drums_to_midi,
    detect_melody_to_midi,
    detect_stem_backends,
    split_audio_stems,
)
from stellar_common.tools import find_ffmpeg  # noqa: E402


def _synth_chord_progression_wav(path: Path, sr: int = 22050, bpm: float = 120.0) -> None:
    """Synthesize a clean 4-bar C - F - G - C progression (1 bar = 2.0s @ 120 BPM)."""
    bar_sec = 4.0 * 60.0 / bpm
    chords = [
        [48, 60, 64, 67],  # C major (C3, C4, E4, G4)
        [53, 60, 65, 69],  # F major (F3, C4, F4, A4)
        [55, 59, 62, 67],  # G major (G3, B3, D4, G4)
        [48, 60, 64, 67],  # C major
    ]
    n_bar = int(bar_sec * sr)
    t = np.arange(n_bar, dtype=np.float64) / sr
    env = np.minimum(1.0, t / 0.02) * np.exp(-t * 0.45)
    segs = []
    for notes in chords:
        sig = np.zeros(n_bar, dtype=np.float64)
        for idx, m in enumerate(notes):
            f = 440.0 * (2.0 ** ((m - 69) / 12.0))
            amp = 0.25 if idx == 0 else 0.18
            sig += amp * (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t))
        segs.append((sig * env).astype(np.float32))
    audio = np.concatenate(segs)
    sf.write(str(path), np.column_stack([audio, audio]), sr, subtype="PCM_16")


def _synth_bassline_wav(path: Path, sr: int = 22050, bpm: float = 120.0) -> None:
    """Synthesize a clean 4-note E1 - G1 - A1 - B1 bassline (each note 0.5s)."""
    notes = [40, 43, 45, 47]  # E2, G2, A2, B2
    dur = 0.5
    n_note = int(dur * sr)
    t = np.arange(n_note, dtype=np.float64) / sr
    env = np.minimum(1.0, t / 0.015) * np.exp(-t * 1.6)
    segs = []
    for m in notes:
        f = 440.0 * (2.0 ** ((m - 69) / 12.0))
        sig = 0.5 * np.sin(2 * np.pi * f * t) + 0.18 * np.sin(2 * np.pi * 2 * f * t)
        segs.append((sig * env).astype(np.float32))
    audio = np.concatenate(segs)
    sf.write(str(path), audio, sr, subtype="PCM_16")


def _synth_drum_groove_wav(path: Path, sr: int = 44100, bpm: float = 120.0) -> None:
    """Synthesize a 2-bar rock groove: Kick on 1&3, Snare on 2&4, Closed Hi-Hat on 8ths."""
    rng = np.random.default_rng(42)
    beat_sec = 60.0 / bpm
    total_sec = 8.0 * beat_sec
    y = np.zeros(int(total_sec * sr), dtype=np.float64)

    def add_kick(t_sec: float):
        n = int(0.18 * sr)
        t = np.arange(n) / sr
        f = 55.0 + 95.0 * np.exp(-t / 0.025)
        phase = 2.0 * np.pi * np.cumsum(f) / sr
        hit = 0.85 * np.sin(phase) * np.exp(-t / 0.055)
        s0 = int(t_sec * sr)
        s1 = min(len(y), s0 + n)
        y[s0:s1] += hit[: s1 - s0]

    def add_snare(t_sec: float):
        n = int(0.16 * sr)
        t = np.arange(n) / sr
        body = 0.35 * np.sin(2 * np.pi * 210.0 * t) * np.exp(-t / 0.03)
        noise = 0.55 * rng.standard_normal(n) * np.exp(-t / 0.045)
        hit = body + noise
        s0 = int(t_sec * sr)
        s1 = min(len(y), s0 + n)
        y[s0:s1] += hit[: s1 - s0]

    def add_hihat(t_sec: float):
        n = int(0.06 * sr)
        t = np.arange(n) / sr
        # High-passed metallic noise (> 7 kHz)
        raw = rng.standard_normal(n)
        hp = raw - np.convolve(raw, np.ones(5) / 5.0, mode="same")
        hit = 0.38 * hp * np.exp(-t / 0.018)
        s0 = int(t_sec * sr)
        s1 = min(len(y), s0 + n)
        y[s0:s1] += hit[: s1 - s0]

    for beat in range(8):
        t_b = beat * beat_sec
        if beat % 2 == 0:
            add_kick(t_b)
        else:
            add_snare(t_b)
        add_hihat(t_b)
        add_hihat(t_b + 0.5 * beat_sec)

    y /= max(1.0, float(np.max(np.abs(y))) * 1.05)
    sf.write(str(path), y.astype(np.float32), sr, subtype="PCM_16")


def _assert_valid_midi(path: Path, min_tracks: int = 2) -> None:
    raw = path.read_bytes()
    assert raw[:4] == b"MThd"
    hdr_len, fmt, ntracks, tpq = struct.unpack(">IHHH", raw[4:14])
    assert hdr_len == 6
    assert fmt == 1
    assert ntracks >= min_tracks
    assert tpq == 480


def test_stem_backends_and_dsp_split(tmp_path):
    caps = detect_stem_backends()
    assert caps["ok"] is True
    assert any(b["id"] == "dsp" and b["available"] for b in caps["backends"])

    wav = tmp_path / "song.wav"
    _synth_chord_progression_wav(wav)
    res = split_audio_stems(wav, tmp_path / "out", engine="dsp")
    assert res["ok"] is True
    assert {"drums", "bass", "harmonic", "lead_center"}.issubset(set(res["stems"].keys()))
    for st in res["stems"].values():
        assert Path(st["path"]).is_file()


def test_chord_detection_to_midi(tmp_path):
    wav = tmp_path / "chords.wav"
    _synth_chord_progression_wav(wav, bpm=120.0)
    out_mid = tmp_path / "chords.mid"

    res = detect_chords_to_midi(
        wav,
        out_mid,
        bpm_override=120.0,
        include_sevenths=False,
        grid_resolution="bar",
        smoothing=0.25,
        isolate_harmonic=False,
    )
    assert res["ok"] is True
    assert out_mid.is_file()
    _assert_valid_midi(out_mid, min_tracks=2)
    symbols = [c["symbol"] for c in res["chords"]]
    assert symbols == ["C", "F", "G", "C"]
    assert res["key"] == "C Major"


def test_melody_bass_detection_to_midi(tmp_path):
    wav = tmp_path / "bass.wav"
    _synth_bassline_wav(wav, bpm=120.0)
    out_mid = tmp_path / "bass.mid"

    res = detect_melody_to_midi(
        wav,
        out_mid,
        range_preset="bass",
        bpm_override=120.0,
        quantize_subdiv=2,
        min_note_ms=80,
        isolate_harmonic=False,
    )
    assert res["ok"] is True
    assert out_mid.is_file()
    _assert_valid_midi(out_mid, min_tracks=2)
    detected_pitches = [n["midi"] for n in res["notes"]]
    assert detected_pitches == [40, 43, 45, 47]


def test_drum_detection_simultaneous_hits_to_midi(tmp_path):
    wav = tmp_path / "drums.wav"
    _synth_drum_groove_wav(wav, bpm=120.0)
    out_mid = tmp_path / "drums.mid"

    res = detect_drums_to_midi(
        wav,
        out_mid,
        bpm_override=120.0,
        quantize_subdiv=4,
        sensitivity=0.55,
        isolate_percussive=False,
    )
    assert res["ok"] is True
    assert out_mid.is_file()
    _assert_valid_midi(out_mid, min_tracks=2)
    by_piece = {row["piece"]: row["count"] for row in res["summary"]}
    # Expect Kick (4 hits), Snare (4 hits), and Hi-Hats (>= 8 hits) detected simultaneously
    assert by_piece.get("kick", 0) >= 3
    assert by_piece.get("snare", 0) >= 3
    assert (by_piece.get("hihat_closed", 0) + by_piece.get("hihat_open", 0)) >= 8


# ── Tempo, DAW grid alignment and .m4a input ────────────────────────────────


def _read_midi(path: Path) -> tuple[float, list[int]]:
    """Return (tempo, note-on ticks) from a file made by write_midi_file."""
    raw = path.read_bytes()
    at = raw.index(b"\xff\x51\x03") + 3
    bpm = 60_000_000.0 / int.from_bytes(raw[at : at + 3], "big")
    ticks: list[int] = []
    pos = 14
    while pos < len(raw):
        end = pos + 8 + struct.unpack(">I", raw[pos + 4 : pos + 8])[0]
        pos += 8
        tick = 0
        while pos < end:
            delta = 0
            while True:
                byte = raw[pos]
                pos += 1
                delta = (delta << 7) | (byte & 0x7F)
                if byte < 0x80:
                    break
            tick += delta
            status = raw[pos]
            if status == 0xFF:
                pos += 3 + raw[pos + 2]
            elif status & 0xF0 == 0xC0:
                pos += 2
            else:
                if status & 0xF0 == 0x90:
                    ticks.append(tick)
                pos += 3
    return bpm, ticks


def _loop(src: Path, dest: Path, times: int, lead_in: float = 0.0) -> Path:
    audio, sr = sf.read(str(src), dtype="float32", always_2d=True)
    lead = np.zeros((int(lead_in * sr), audio.shape[1]), dtype=np.float32)
    sf.write(str(dest), np.concatenate([lead, *[audio] * times]), sr, subtype="PCM_16")
    return dest


@pytest.mark.parametrize("bpm", [88.0, 97.0, 128.0, 151.0])
def test_tempo_is_detected_and_drums_land_on_the_grid(tmp_path, bpm):
    _synth_drum_groove_wav(tmp_path / "bar.wav", bpm=bpm)
    wav = _loop(tmp_path / "bar.wav", tmp_path / "song.wav", 4)
    res = detect_drums_to_midi(wav, tmp_path / "d.mid", quantize_subdiv=2, isolate_percussive=False)
    file_bpm, ticks = _read_midi(tmp_path / "d.mid")
    assert res["bpm"] == bpm and abs(file_bpm - bpm) < 0.01
    assert res["grid_shift_sec"] == 0.0
    assert len(ticks) >= 32 and all(t % 240 == 0 for t in ticks)


def test_lead_in_before_the_first_beat(tmp_path):
    _synth_drum_groove_wav(tmp_path / "bar.wav", bpm=97.0)
    wav = _loop(tmp_path / "bar.wav", tmp_path / "song.wav", 4, lead_in=0.25)

    res = detect_drums_to_midi(wav, tmp_path / "q.mid", quantize_subdiv=2, isolate_percussive=False)
    _bpm, ticks = _read_midi(tmp_path / "q.mid")
    assert all(t % 240 == 0 for t in ticks)
    # the reported nudge puts the audio's first beat on the next beat line
    assert abs((0.25 + res["grid_shift_sec"]) - 60.0 / 97.0) < 0.025

    res = detect_drums_to_midi(wav, tmp_path / "n.mid", isolate_percussive=False)
    assert res["grid_shift_sec"] == 0.0
    assert abs(res["hits"][0]["time_sec"] - 0.25) < 0.03  # natural timing still follows the audio


def test_chords_start_on_bar_lines_without_a_bpm(tmp_path):
    _synth_chord_progression_wav(tmp_path / "bars.wav", bpm=97.0)
    wav = _loop(tmp_path / "bars.wav", tmp_path / "song.wav", 2)
    res = detect_chords_to_midi(
        wav, tmp_path / "c.mid", include_sevenths=False, grid_resolution="bar", isolate_harmonic=False
    )
    _bpm, ticks = _read_midi(tmp_path / "c.mid")
    assert res["bpm"] == 97.0 and res["first_beat_sec"] == 0.0
    assert [c["symbol"] for c in res["chords"]] == ["C", "F", "G", "C", "F", "G", "C"]
    assert all(t % 1920 == 0 for t in ticks)


@pytest.mark.skipif(not shutil.which(find_ffmpeg()), reason="needs FFmpeg")
def test_m4a_input(tmp_path):
    _synth_drum_groove_wav(tmp_path / "bar.wav", bpm=97.0)
    wav = _loop(tmp_path / "bar.wav", tmp_path / "song.wav", 4)
    m4a = tmp_path / "song.m4a"
    subprocess.run([find_ffmpeg(), "-v", "error", "-i", str(wav), "-c:a", "aac", str(m4a)], check=True)
    assert detect_drums_to_midi(m4a, tmp_path / "d.mid", isolate_percussive=False)["bpm"] == 97.0
    assert split_audio_stems(m4a, tmp_path / "out")["ok"]

    broken = tmp_path / "broken.m4a"
    broken.write_bytes(b"not audio")
    with pytest.raises(ValueError, match="broken.m4a"):
        detect_drums_to_midi(broken, tmp_path / "b.mid")
