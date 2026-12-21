"""
Catalog Scanner for Pack Generator.

Supports both:
1. Musiversal catalog layout (e.g. ~/Music/musiversal_files/downloads):
   Auto-discovers Stereo Mastering WAVs, Quick Mix Deliverables stems,
   QuickMix_AudioFiles.zip close-mic drum tracks, Acoustic Drums drummer credit,
   MIDI tempo/key files, and Written Materials PDF charts.
2. Generic single-file or folder layout (any WAV master or folder of masters/stems).
"""

from __future__ import annotations

import os
import re
import zipfile
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from stellar_common import read_midi_tempo_and_key

AUDIO_EXTS = {".wav", ".aif", ".aiff", ".flac", ".ogg"}

_STEM_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("drums", ("drum", "drm", "kit", "percussion")),
    ("bass", ("bass", "sub")),
    ("guitar", ("gtr", "guitar")),
    ("keys", ("key", "piano", "organ", "rhodes", "synth", "wurli", "pad", "strings")),
    ("lead", ("sax", "violin", "trumpet", "flute", "horn", "clarinet", "cello", "lead", "melody", "solo", "vox", "vocal")),
]

_DRUM_MIC_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("kick", ("bdrum", "bd out", "bd_out", "bd in", "kick", "kik", "bass drum")),
    ("snare", ("snare", "snr")),
    ("hihat", ("hihat", "hi-hat", "hi_hat", "hh_", "hh ", "hat")),
    ("floor_tom", ("floor tom", "floortom", "ftom", "low tom")),
    ("tom", ("tom", "rack tom", "mid tom", "high tom")),
    ("overhead", ("ohl", "ohr", "overhead", "oh_", "oh ", "room", "amb")),
]


@dataclass
class CatalogSong:
    """Normalized representation of a song's available pack-generation assets."""

    name: str
    song_dir: str
    source_type: str  # "musiversal" | "generic"
    master_wav: Optional[str] = None
    mix_wav: Optional[str] = None
    stems: dict[str, list[str]] = field(default_factory=dict)
    quickmix_zip: Optional[str] = None
    close_mic_drums: dict[str, list[str]] = field(default_factory=dict)
    drummer: Optional[str] = None
    live_instruments: list[str] = field(default_factory=list)
    midi_path: Optional[str] = None
    midi_sections: list[dict[str, Any]] = field(default_factory=list)
    chart_pdfs: list[str] = field(default_factory=list)
    bpm: Optional[float] = None
    bpm_source: str = "audio"  # "midi" | "chart" | "audio" | "manual"
    has_tempo_change: bool = False
    beats_per_bar: int = 4
    key: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["stem_count"] = sum(len(v) for v in self.stems.values())
        d["close_mic_count"] = sum(len(v) for v in self.close_mic_drums.values())
        d["has_master"] = bool(self.master_wav)
        d["has_stems"] = d["stem_count"] > 0
        d["has_drum_mics"] = d["close_mic_count"] > 0
        return d


def _is_valid_audio_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if path.name.startswith(".") or path.name.startswith("._"):
        return False
    return path.suffix.lower() in AUDIO_EXTS


def _score_master_wav(path: Path) -> int:
    """Rank mastering WAV deliverables: prefer 24-bit 44.1kHz > 24-bit 48kHz > 16-bit."""
    name = path.name.lower()
    score = 0
    if "processed_uploads" in [p.lower() for p in path.parts]:
        return -1000
    if "44.1k@24" in name or "24-44" in name or "24_44" in name or "44k24" in name:
        score += 100
    elif "48k@24" in name or "24-48" in name or "24_48" in name or "48k24" in name:
        score += 90
    elif "44.1k@16" in name or "16-44" in name or "16_44" in name:
        score += 70
    elif "48k@16" in name or "16-48" in name or "16_48" in name:
        score += 65
    else:
        score += 40
    if "mst" in name or "master" in name:
        score += 15
    if "alt" in name or "inst" in name or "tv" in name:
        score -= 10
    return score


def _classify_stem_role(filename: str, song_name: str) -> str:
    stem_low = Path(filename).stem.lower()
    song_low = song_name.lower()
    # Identify combined mix tracks first
    if re.search(r"(\bmix\b|__mix|quickmix|roughmix|full\s*mix|master)", stem_low) and not any(
        tok in stem_low for tok in ("drum", "bass", "gtr", "guitar", "key", "violin", "sax", "horn", "lead")
    ):
        return "mix"
    if stem_low.strip() == song_low.strip():
        return "mix"
    for role, tokens in _STEM_PATTERNS:
        if any(tok in stem_low for tok in tokens):
            return role
    return "other"


def _classify_drum_mic(member_name: str) -> Optional[str]:
    base = os.path.basename(member_name).lower()
    if base.startswith(".") or base.startswith("._") or not base.endswith(".wav"):
        return None
    for role, tokens in _DRUM_MIC_PATTERNS:
        if any(tok in base for tok in tokens):
            return role
    return None


def _inspect_quickmix_zip(zip_path: Path) -> dict[str, list[str]]:
    """List close-mic drum WAV members inside a QuickMix_AudioFiles.zip without extracting."""
    mics: dict[str, list[str]] = {}
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for name in zf.namelist():
                if "__MACOSX" in name or name.endswith("/"):
                    continue
                role = _classify_drum_mic(name)
                if role:
                    mics.setdefault(role, []).append(name)
    except Exception:
        return {}
    return mics


def _extract_bpm_from_pdf(pdf_path: Path) -> Optional[float]:
    """Best-effort BPM lookup inside uncompressed or FlateDecode PDF streams."""
    try:
        raw = pdf_path.read_bytes()
    except Exception:
        return None

    chunks = [raw]
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        try:
            chunks.append(zlib.decompress(m.group(1)))
        except Exception:
            pass

    for blob in chunks:
        text = blob.decode("latin1", errors="ignore")
        # Look for explicit BPM / tempo annotations like "BPM: 97", "97 BPM", "q = 97", "= 97"
        for pat in (
            r"(?i)\b(?:bpm|tempo)\s*[:=]?\s*(\d{2,3}(?:\.\d+)?)\b",
            r"(?i)\b(\d{2,3}(?:\.\d+)?)\s*bpm\b",
        ):
            match = re.search(pat, text)
            if match:
                val = float(match.group(1))
                if 50.0 <= val <= 220.0:
                    return val
    return None


def _is_musiversal_song_dir(song_dir: Path) -> bool:
    if not song_dir.is_dir():
        return False
    for child in song_dir.iterdir():
        if child.is_dir():
            low = child.name.lower()
            if "mastering" in low or "quick mix" in low or "deliverables" in low:
                return True
    return False


def _scan_musiversal_song(song_dir: Path) -> CatalogSong:
    song = CatalogSong(name=song_dir.name, song_dir=str(song_dir), source_type="musiversal")
    session_dirs = sorted([d for d in song_dir.iterdir() if d.is_dir() and not d.name.startswith(".")])

    master_candidates: list[Path] = []
    midi_candidates: list[Path] = []
    pdf_candidates: list[Path] = []

    for sess in session_dirs:
        low = sess.name.lower()

        # Parse live instrument & drummer credits from Musiversal session folders
        # e.g. "2026-02-18_Violin_Kimberly Durflinger_s177711"
        parts = sess.name.split("_")
        if len(parts) >= 2:
            sess_inst = parts[1].strip()
            if sess_inst and not any(skip in sess_inst.lower() for skip in ("mastering", "quick mix", "mixing")):
                if sess_inst not in song.live_instruments:
                    song.live_instruments.append(sess_inst)
        if "drum" in low and song.drummer is None and len(parts) >= 3:
            song.drummer = parts[2].strip()

        deliv = sess / "Deliverables"
        uploads = sess / "My_Audio_Uploads"
        written = sess / "Written_Materials"

        if "mastering" in low and deliv.is_dir():
            for f in deliv.iterdir():
                if _is_valid_audio_file(f) and f.suffix.lower() == ".wav":
                    master_candidates.append(f)

        if "quick mix" in low:
            if deliv.is_dir():
                for f in sorted(deliv.iterdir()):
                    if not _is_valid_audio_file(f):
                        continue
                    role = _classify_stem_role(f.name, song.name)
                    if role == "mix":
                        if song.mix_wav is None:
                            song.mix_wav = str(f)
                    else:
                        song.stems.setdefault(role, []).append(str(f))
            if uploads.is_dir():
                zips = sorted(
                    [z for z in uploads.iterdir() if z.is_file() and z.suffix.lower() == ".zip" and not z.name.startswith(".")]
                )
                if zips:
                    song.quickmix_zip = str(zips[0])
                    song.close_mic_drums = _inspect_quickmix_zip(zips[0])

        if uploads.is_dir():
            for f in uploads.iterdir():
                if f.is_file() and f.suffix.lower() in (".mid", ".midi") and not f.name.startswith("."):
                    midi_candidates.append(f)

        if written.is_dir():
            for f in written.iterdir():
                if f.is_file() and f.suffix.lower() == ".pdf" and not f.name.startswith("."):
                    pdf_candidates.append(f)

    if master_candidates:
        master_candidates.sort(key=_score_master_wav, reverse=True)
        song.master_wav = str(master_candidates[0])
    elif song.mix_wav:
        song.master_wav = song.mix_wav

    song.chart_pdfs = [str(p) for p in pdf_candidates]

    # Tier 1 BPM, Key & Sections: inspect all MIDI files and pick the richest one (tempo + section markers)
    best_midi_meta: Optional[tuple[Path, dict[str, Any]]] = None
    best_midi_score = -1
    for mid in midi_candidates:
        try:
            meta = read_midi_tempo_and_key(mid)
            score = (10 if meta.get("bpm") else 0) + (5 if meta.get("key") else 0) + min(20, len(meta.get("sections") or []) * 3)
            if score > best_midi_score:
                best_midi_score = score
                best_midi_meta = (mid, meta)
        except Exception:
            continue

    if best_midi_meta is not None:
        mid, meta = best_midi_meta
        song.midi_path = str(mid)
        if meta.get("bpm"):
            song.bpm = float(meta["bpm"])
            song.bpm_source = "midi"
            song.has_tempo_change = bool(meta.get("has_tempo_change"))
            song.beats_per_bar = int(meta.get("beats_per_bar") or 4)
        if meta.get("key"):
            song.key = str(meta["key"])
        if meta.get("sections"):
            song.midi_sections = list(meta["sections"])

    # Tier 2 BPM: Written PDF chart metadata
    if song.bpm is None:
        for pdf in pdf_candidates:
            pdf_bpm = _extract_bpm_from_pdf(pdf)
            if pdf_bpm is not None:
                song.bpm = pdf_bpm
                song.bpm_source = "chart"
                break

    return song


def _scan_generic_folder(folder: Path) -> list[CatalogSong]:
    """Scan a generic folder of audio masters or per-song subfolders."""
    audio_files = sorted([f for f in folder.iterdir() if _is_valid_audio_file(f)])
    subdirs = sorted([d for d in folder.iterdir() if d.is_dir() and not d.name.startswith((".", "_"))])

    songs: list[CatalogSong] = []

    # Check if subdirectories are Musiversal song folders or generic per-song folders
    if subdirs and not audio_files:
        for sub in subdirs:
            if _is_musiversal_song_dir(sub):
                s = _scan_musiversal_song(sub)
                if s.master_wav or s.stems:
                    songs.append(s)
            else:
                sub_audio = sorted([f for f in sub.iterdir() if _is_valid_audio_file(f)])
                if not sub_audio:
                    continue
                s = CatalogSong(name=sub.name, song_dir=str(sub), source_type="generic")
                for f in sub_audio:
                    role = _classify_stem_role(f.name, sub.name)
                    if role == "mix":
                        s.mix_wav = str(f)
                        if s.master_wav is None:
                            s.master_wav = str(f)
                    else:
                        s.stems.setdefault(role, []).append(str(f))
                if s.master_wav is None and len(sub_audio) == 1:
                    s.master_wav = str(sub_audio[0])
                songs.append(s)
        return songs

    # Flat folder of masters (or stems of one song)
    for f in audio_files:
        s = CatalogSong(
            name=f.stem,
            song_dir=str(folder),
            source_type="generic",
            master_wav=str(f),
        )
        songs.append(s)
    return songs


def scan_catalog(target_path: str | Path) -> list[CatalogSong]:
    """
    Scan a single audio file, a single song folder (Musiversal or generic),
    or a full catalog directory (e.g. ~/Music/musiversal_files/downloads).
    """
    p = Path(target_path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Path does not exist: {p}")

    if p.is_file():
        if not _is_valid_audio_file(p):
            raise ValueError(f"Unsupported audio file: {p.name}")
        return [
            CatalogSong(
                name=p.stem,
                song_dir=str(p.parent),
                source_type="generic",
                master_wav=str(p),
            )
        ]

    # Single Musiversal song folder
    if _is_musiversal_song_dir(p):
        return [_scan_musiversal_song(p)]

    # Catalog root (may contain Musiversal song folders or generic masters/subfolders)
    return _scan_generic_folder(p)
