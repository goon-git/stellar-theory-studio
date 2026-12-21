"""
engine.py  —  Stellar Theory Lead Sheet Generator
==================================================
Self-contained engine: MIDI parsing → chord identification →
LilyPond source generation.  No UI imports; no print statements.
Call from cli.py or gui.py.

Public API
----------
engine = LeadSheetEngine()
result = engine.run(
    midi_path   = "MySong.mid",
    out_dir     = "/path/to/output",
    title       = "My Song",
    composer    = "Your Name",
    instrument  = "tenor_sax",      # see INSTRUMENTS dict for keys
)
# result.ly_path      — path to the generated .ly file
# result.markers      — {measure: label} detected from MIDI
# result.bpm          — detected tempo
# result.total_measures
# result.instrument   — InstrumentDef namedtuple

engine.run() also accepts a progress callback:
    on_progress(message: str, level: str)   level in ("info","warn","error","success")
"""

import os, re, struct, subprocess, sys
from collections import defaultdict, namedtuple
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple


# ─────────────────────────────────────────────────────────────────────────────
# Data types
# ─────────────────────────────────────────────────────────────────────────────

InstrumentDef = namedtuple("InstrumentDef", ["key", "display", "lily_trans", "semitones_up"])

@dataclass
class EngineResult:
    ly_path:        str
    bpm:            int
    total_measures: int
    markers:        Dict[int, str]          # {measure_number: label}
    instrument:     InstrumentDef
    warnings:       List[str] = field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# Instrument table
# ─────────────────────────────────────────────────────────────────────────────

_INST_TABLE: Dict[str, InstrumentDef] = {k: InstrumentDef(k, *v) for k, v in {
    # key: (display, lily_trans, semitones_up)
    "c":             ("C (Concert)",         None,   0),
    "concert":       ("C (Concert)",         None,   0),
    "piano":         ("Piano",               None,   0),
    "flute":         ("Flute",               None,   0),
    "violin":        ("Violin",              None,   0),
    "viola":         ("Viola",               None,   0),
    "cello":         ("Cello",               None,   0),
    "guitar":        ("Guitar",              None,   0),
    "trombone":      ("Trombone",            None,   0),
    "bb":            ("Bb Instrument",       "bes",  2),
    "trumpet":       ("Trumpet in Bb",       "bes",  2),
    "clarinet":      ("Clarinet in Bb",      "bes",  2),
    "bb_clarinet":   ("Clarinet in Bb",      "bes",  2),
    "tenor_sax":     ("Tenor Saxophone",     "bes",  2),
    "soprano_sax":   ("Soprano Saxophone",   "bes",  2),
    "flugelhorn":    ("Flugelhorn",          "bes",  2),
    "cornet":        ("Cornet in Bb",        "bes",  2),
    "eb":            ("Eb Instrument",       "ees",  9),
    "alto_sax":      ("Alto Saxophone",      "ees",  9),
    "bari_sax":      ("Baritone Saxophone",  "ees",  9),
    "baritone_sax":  ("Baritone Saxophone",  "ees",  9),
    "eb_clarinet":   ("Clarinet in Eb",      "ees",  9),
    "f":             ("F Instrument",        "f",    7),
    "horn":          ("French Horn in F",    "f",    7),
    "french_horn":   ("French Horn in F",    "f",    7),
    "english_horn":  ("English Horn in F",   "f",    7),
}.items()}

# Key signatures for transposed instruments (semitones_up → LilyPond key stmt)
_TRANSPOSED_KEYS: Dict[int, str] = {
    0: r"\key c \major",
    2: r"\key d \major",
    7: r"\key g \major",
    9: r"\key a \major",
}

def get_instrument(name: str) -> InstrumentDef:
    """Resolve instrument by key or display name (case-insensitive, hyphen/space tolerant)."""
    raw = name.strip()
    key = raw.lower().replace(" ", "_").replace("-", "_")
    if key in _INST_TABLE:
        return _INST_TABLE[key]

    # Exact display name match (case-insensitive)
    norm_disp = raw.lower()
    for v in _INST_TABLE.values():
        if v.display.lower() == norm_disp:
            return v

    # Token-level matching: prefer longer/more-specific keys first
    tokens = {t for t in re.split(r"[^a-z0-9]+", norm_disp) if t}
    items_by_len = sorted(_INST_TABLE.items(), key=lambda kv: len(kv[0]), reverse=True)

    # First check multi-character keys (>= 3 chars) at token level
    for k, v in items_by_len:
        if len(k) < 3:
            continue
        k_tokens = set(k.split("_"))
        if k_tokens <= tokens:
            return v

    # Next check short keys (1-2 chars like 'bb', 'eb', 'f', 'c') only as exact tokens
    for k, v in items_by_len:
        if len(k) < 3 and k in tokens:
            return v

    # Finally allow substring matching only for keys of length >= 3
    for k, v in items_by_len:
        if len(k) >= 3 and (k in key or (len(key) >= 3 and key in k)):
            return v

    return _INST_TABLE["c"]  # default: concert pitch

def instrument_display_names() -> List[str]:
    """Return sorted list of unique display names for UI dropdowns."""
    seen = set(); out = []
    for v in _INST_TABLE.values():
        if v.display not in seen:
            seen.add(v.display); out.append(v.display)
    return sorted(out)

def instrument_by_display(display: str) -> InstrumentDef:
    """Look up instrument by its display name."""
    for v in _INST_TABLE.values():
        if v.display == display:
            return v
    return _INST_TABLE["c"]


# ─────────────────────────────────────────────────────────────────────────────
# MIDI parsing
# ─────────────────────────────────────────────────────────────────────────────

def _read_varlen(data: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    while True:
        b = data[pos]; pos += 1; val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            break
    return val, pos

def _parse_raw_track(data: bytes) -> List[tuple]:
    """Parse one MIDI track into a flat list of event tuples."""
    events = []; pos = 0; abs_tick = 0; rs = 0
    n = len(data)
    while pos < n:
        delta, pos = _read_varlen(data, pos); abs_tick += delta
        if pos >= n:
            break
        b = data[pos]
        if b == 0xFF:                               # Meta event
            rs = 0
            if pos + 2 > n:
                break
            pos += 1; mt = data[pos]; pos += 1
            ml, pos = _read_varlen(data, pos)
            md = data[pos:pos+ml]; pos += ml
            if mt == 0x03:
                events.append(("name",   abs_tick, md.decode("latin1", "replace")))
            elif mt == 0x06:
                events.append(("marker", abs_tick, md.decode("latin1", "replace").strip()))
            elif mt == 0x51 and len(md) >= 3:
                events.append(("tempo",  abs_tick, struct.unpack(">I", b"\x00" + md[:3])[0]))
            elif mt == 0x58 and len(md) >= 2:
                num = md[0]
                den = 1 << md[1]
                events.append(("timesig", abs_tick, num, den))
        elif b in (0xF0, 0xF7):                     # SysEx event
            rs = 0
            pos += 1
            sl, pos = _read_varlen(data, pos)
            pos += sl
        elif b >= 0xF0:                             # Other system common / realtime
            if b < 0xF8:
                rs = 0
            pos += 1
            if b in (0xF1, 0xF3):
                pos += 1
            elif b == 0xF2:
                pos += 2
        elif b & 0x80:                              # Channel status byte
            rs = b; pos += 1; st = b & 0xF0
            if st in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if pos + 2 > n:
                    break
                p1 = data[pos]; pos += 1
                p2 = data[pos]; pos += 1
                if st == 0x90 and p2 > 0:
                    events.append(("on",  abs_tick, p1, p2))
                elif st == 0x80 or (st == 0x90 and p2 == 0):
                    events.append(("off", abs_tick, p1))
            elif st in (0xC0, 0xD0):
                pos += 1
        else:                                       # Running status
            st = rs & 0xF0
            if st in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if pos + 2 > n:
                    break
                p1 = b; pos += 1
                p2 = data[pos]; pos += 1
                if st == 0x90 and p2 > 0:
                    events.append(("on",  abs_tick, p1, p2))
                elif st == 0x80 or (st == 0x90 and p2 == 0):
                    events.append(("off", abs_tick, p1))
            else:
                pos += 1
    return events

def _normalize_type0(track_data: bytes) -> List[List[tuple]]:
    """
    Split a Type 0 (single-track) MIDI into three virtual tracks matching
    the Type 1 layout the engine expects:
        [0] tempo / marker track
        [1] chords track
        [2] melody track

    Three splitting strategies are tried in order:
      1. Multi-channel  — notes on different MIDI channels → split by channel
      2. Region         — single channel, split at track-name (0x03) meta boundaries
      3. Chord-density  — segment with most simultaneous notes = chords

    Track names (e.g. "Chords", "Tenor_Sax") are used to assign chord vs melody
    when they match known keywords; chord density is the fallback.
    """
    # ── Parse all events into rich dicts ──────────────────────────────────
    raw: List[dict] = []
    pos = 0; abs_tick = 0; rs = 0
    n = len(track_data)

    while pos < n:
        delta, pos = _read_varlen(track_data, pos); abs_tick += delta
        if pos >= n:
            break
        b = track_data[pos]

        if b == 0xFF:
            rs = 0
            if pos + 2 > n:
                break
            pos += 1; mt = track_data[pos]; pos += 1
            ml, pos = _read_varlen(track_data, pos)
            md = track_data[pos:pos+ml]; pos += ml
            if mt != 0x2F:  # skip end-of-track
                raw.append({"kind": "meta", "tick": abs_tick, "mt": mt, "data": md})
        elif b in (0xF0, 0xF7):
            rs = 0
            pos += 1
            sl, pos = _read_varlen(track_data, pos)
            pos += sl
        elif b >= 0xF0:
            if b < 0xF8:
                rs = 0
            pos += 1
            if b in (0xF1, 0xF3):
                pos += 1
            elif b == 0xF2:
                pos += 2
        elif b & 0x80:
            rs = b; pos += 1; st = b & 0xF0; ch = b & 0x0F
            if st in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if pos + 2 > n:
                    break
                p1 = track_data[pos]; pos += 1
                p2 = track_data[pos]; pos += 1
                if st in (0x80, 0x90):
                    raw.append({"kind": "note", "tick": abs_tick,
                                "st": st, "ch": ch, "p1": p1, "p2": p2})
            elif st in (0xC0, 0xD0):
                pos += 1
        else:
            st = rs & 0xF0; ch = rs & 0x0F
            if st in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if pos + 2 > n:
                    break
                p1 = b; pos += 1
                p2 = track_data[pos]; pos += 1
                if st in (0x80, 0x90):
                    raw.append({"kind": "note", "tick": abs_tick,
                                "st": st, "ch": ch, "p1": p1, "p2": p2})
            else:
                pos += 1

    # ── Choose splitting strategy ──────────────────────────────────────────
    note_channels = set(
        e["ch"] for e in raw if e["kind"] == "note"
    )

    segments: Dict[object, List[dict]] = {}
    global_meta: List[dict] = []

    if len(note_channels) >= 2:
        # Strategy 1: split by MIDI channel number
        for ch in sorted(note_channels):
            segments[ch] = [e for e in raw
                            if e["kind"] == "note" and e["ch"] == ch]
        global_meta = [e for e in raw
                       if e["kind"] == "meta"
                       and e["mt"] in (0x51, 0x06, 0x54, 0x58, 0x59)]

    else:
        # Strategy 2: split by track-name meta event regions
        name_ticks = sorted(set(
            e["tick"] for e in raw
            if e["kind"] == "meta" and e["mt"] == 0x03
        ))
        if len(name_ticks) >= 2:
            for i, start in enumerate(name_ticks):
                end = name_ticks[i + 1] if i + 1 < len(name_ticks) else float("inf")
                segments[i] = [e for e in raw
                               if e["tick"] >= start and e["tick"] < end]
        else:
            # Degenerate: only one region found — put everything in segment 0
            segments[0] = [e for e in raw if e["kind"] == "note"]

        global_meta = [e for e in raw
                       if e["kind"] == "meta"
                       and e["mt"] in (0x51, 0x06, 0x58, 0x59)]

    # ── Identify which segment is chords vs melody ─────────────────────────
    _CHORD_KW  = {"chord", "chords", "harm", "comp", "comping", "voicing"}
    _MELODY_KW = {"lead", "melody", "sax", "trumpet", "vocal", "flute",
                  "solo", "tenor", "alto", "bari", "soprano", "horn",
                  "clarinet", "oboe", "violin", "sing", "vox"}

    # Collect track names per segment (check both segment events and global meta)
    seg_names: Dict[object, str] = {}
    for key, evts in segments.items():
        for e in evts:
            if e.get("kind") == "meta" and e["mt"] == 0x03:
                seg_names[key] = e["data"].decode("latin1", "replace").lower()
                break

    # Also check global meta for track names tagged with MIDI Channel Prefix (0x20)
    # Logic Pro embeds: 0x20 ch=N  followed by  0x03 name="Chords"
    current_prefix = None
    for e in raw:
        if e.get("kind") == "meta":
            if e["mt"] == 0x20 and e["data"]:
                current_prefix = e["data"][0]
            elif e["mt"] == 0x03 and current_prefix is not None:
                name = e["data"].decode("latin1", "replace").lower()
                # Map prefix channel to whichever segment key matches
                for key in segments:
                    if key == current_prefix and key not in seg_names:
                        seg_names[key] = name
                current_prefix = None

    chord_key = None; melody_key = None

    # Pass 1: name-based assignment (most reliable — never overridden by heuristics)
    for key, name in seg_names.items():
        words = set(name.replace("_", " ").replace("-", " ").split())
        if words & _CHORD_KW and chord_key is None:
            chord_key = key
        elif words & _MELODY_KW and melody_key is None:
            melody_key = key

    matched_by_name = (chord_key is not None or melody_key is not None)

    # Pass 2: if one is named but not the other, assign the remaining segment
    keys = list(segments.keys())
    if chord_key is not None and melody_key is None:
        remaining = [k for k in keys if k != chord_key]
        melody_key = remaining[0] if remaining else chord_key
    elif melody_key is not None and chord_key is None:
        remaining = [k for k in keys if k != melody_key]
        chord_key = remaining[0] if remaining else melody_key

    # Pass 3: polyphony density (simultaneous notes) — best heuristic when unnamed
    if chord_key is None and len(keys) >= 2:
        density: Dict[object, int] = {}
        for key, evts in segments.items():
            tick_counts: Dict[int, int] = defaultdict(int)
            for e in evts:
                if e.get("kind") == "note" and e["st"] == 0x90 and e["p2"] > 0:
                    tick_counts[e["tick"]] += 1
            density[key] = sum(1 for c in tick_counts.values() if c >= 2)
        if density and max(density.values()) > min(density.values()):
            chord_key = max(density, key=lambda k: density[k])
            remaining = [k for k in keys if k != chord_key]
            melody_key = remaining[0] if remaining else chord_key

    # Pass 4: note-count fallback if polyphony density was tied / zero
    if chord_key is None:
        note_counts: Dict[object, int] = {
            key: sum(1 for e in evts
                     if e.get("kind") == "note" and e["st"] == 0x90 and e["p2"] > 0)
            for key, evts in segments.items()
        }
        if note_counts:
            chord_key = max(note_counts, key=lambda k: note_counts[k])
        remaining = [k for k in keys if k != chord_key]
        melody_key = remaining[0] if remaining else chord_key

    if chord_key is None and keys:
        chord_key = keys[0]
    if melody_key is None:
        melody_key = keys[-1] if len(keys) > 1 else chord_key

    # ── Convert rich dicts → engine tuple format ───────────────────────────
    def _to_tuples(evts: List[dict]) -> List[tuple]:
        out: List[tuple] = []
        for e in evts:
            if e["kind"] == "meta":
                mt, md = e["mt"], e["data"]
                if mt == 0x03:
                    out.append(("name",   e["tick"], md.decode("latin1", "replace")))
                elif mt == 0x06:
                    out.append(("marker", e["tick"], md.decode("latin1", "replace").strip()))
                elif mt == 0x51 and len(md) >= 3:
                    out.append(("tempo",  e["tick"],
                                struct.unpack(">I", b"\x00" + md[:3])[0]))
                elif mt == 0x58 and len(md) >= 2:
                    out.append(("timesig", e["tick"], md[0], 1 << md[1]))
            elif e["kind"] == "note":
                if e["st"] == 0x90 and e["p2"] > 0:
                    out.append(("on",  e["tick"], e["p1"], e["p2"]))
                elif e["st"] == 0x80 or (e["st"] == 0x90 and e["p2"] == 0):
                    out.append(("off", e["tick"], e["p1"]))
        return out

    return [
        _to_tuples(global_meta),           # track 0: tempo + markers
        _to_tuples(segments[chord_key]),   # track 1: chords
        _to_tuples(segments[melody_key]),  # track 2: melody
    ]


def _identify_chord_melody_tracks(
    note_tracks: List[List[tuple]],
) -> Tuple[int, int]:
    """
    Given a list of parsed note tracks (tuple format), identify which index
    is chords and which is melody.  Applies keyword, polyphony density, and
    note-count passes without overriding explicit track names.
    Returns (chord_idx, melody_idx).
    """
    _CHORD_KW  = {"chord", "chords", "harm", "comp", "comping", "voicing"}
    _MELODY_KW = {"lead", "melody", "sax", "trumpet", "vocal", "flute",
                  "solo", "tenor", "alto", "bari", "soprano", "horn",
                  "clarinet", "oboe", "violin", "sing", "vox"}

    keys = list(range(len(note_tracks)))
    chord_idx: Optional[int] = None
    melody_idx: Optional[int] = None

    # Pass 1: track-name keywords (never overridden by heuristics)
    for i, track in enumerate(note_tracks):
        name_evt = next((e for e in track if e[0] == "name"), None)
        if name_evt:
            name  = name_evt[2].lower()
            words = set(name.replace("_", " ").replace("-", " ").split())
            if words & _CHORD_KW and chord_idx is None:
                chord_idx = i
            elif words & _MELODY_KW and melody_idx is None:
                melody_idx = i

    # Pass 2: if one named, assign remaining
    if chord_idx is not None and melody_idx is None:
        remaining  = [k for k in keys if k != chord_idx]
        melody_idx = remaining[0] if remaining else chord_idx
    elif melody_idx is not None and chord_idx is None:
        remaining = [k for k in keys if k != melody_idx]
        chord_idx = remaining[0] if remaining else melody_idx

    # Pass 3: polyphony density (simultaneous notes)
    if chord_idx is None and len(keys) >= 2:
        density: Dict[int, int] = {}
        for i, track in enumerate(note_tracks):
            tick_counts: Dict[int, int] = defaultdict(int)
            for e in track:
                if e[0] == "on":
                    tick_counts[e[1]] += 1
            density[i] = sum(1 for c in tick_counts.values() if c >= 2)
        if density and max(density.values()) > min(density.values()):
            chord_idx = max(density, key=lambda k: density[k])
            remaining  = [k for k in keys if k != chord_idx]
            melody_idx = remaining[0] if remaining else chord_idx

    # Pass 4: note-count fallback when polyphony density didn't separate tracks
    if chord_idx is None:
        note_counts = {i: sum(1 for e in t if e[0] == "on")
                       for i, t in enumerate(note_tracks)}
        if note_counts:
            chord_idx = max(note_counts, key=lambda k: note_counts[k])
        remaining  = [k for k in keys if k != chord_idx]
        melody_idx = remaining[0] if remaining else chord_idx

    if chord_idx is None:
        chord_idx = 0
    if melody_idx is None:
        melody_idx = min(1, len(note_tracks) - 1)

    return chord_idx, melody_idx


def parse_midi_file(path: str) -> Tuple[int, List[List[tuple]]]:
    """
    Parse a MIDI file and return (ticks_per_beat, [track0, track1, track2]).

    Handles both export formats from Logic Pro X:
      - Type 1 (multi-track): used when exporting individual tracks separately.
        Track order is detected automatically via name/density analysis.
      - Type 0 (single-track): produced by Logic's "Export Selection as MIDI".
        Automatically split into three virtual tracks by MIDI channel,
        track-name meta regions, or chord density — whichever applies.

    Always returns exactly three tracks in the order:
        [0] tempo / marker events
        [1] chords
        [2] melody / lead instrument
    """
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"MThd":
        raise ValueError(f"Not a valid MIDI file: {path}")

    hdr_len = struct.unpack(">I", data[4:8])[0]
    fmt     = struct.unpack(">H", data[8:10])[0]
    ntracks = struct.unpack(">H", data[10:12])[0]
    tpb     = struct.unpack(">H", data[12:14])[0]
    if tpb & 0x8000:
        raise ValueError("SMPTE timecode MIDI division is not supported; export with PPQ ticks-per-beat.")
    if tpb <= 0:
        raise ValueError(f"Invalid MIDI ticks-per-beat value: {tpb}")
    pos = 8 + hdr_len

    # Read raw track bytes
    raw_tracks: List[bytes] = []
    for _ in range(ntracks):
        if data[pos:pos+4] != b"MTrk":
            raise ValueError("Malformed MIDI: missing MTrk header")
        tlen = struct.unpack(">I", data[pos+4:pos+8])[0]
        raw_tracks.append(data[pos+8:pos+8+tlen])
        pos += 8 + tlen

    if fmt == 0:
        # Type 0: single merged track — split into 3 virtual tracks
        if len(raw_tracks) != 1:
            raise ValueError(f"Type 0 MIDI should have 1 track, found {len(raw_tracks)}")
        tracks = _normalize_type0(raw_tracks[0])

    else:
        # Type 1 (or Type 2): tracks already separate
        parsed = [_parse_raw_track(t) for t in raw_tracks]
        if len(parsed) < 3:
            raise ValueError(
                f"Expected at least 3 MIDI tracks (tempo, chords, melody), "
                f"found {len(parsed)}.\n"
                f"If you exported from Logic Pro X using 'Export Selection as MIDI', "
                f"this tool handles that automatically. "
                f"If you used a different export method, ensure your MIDI has "
                f"separate tracks for chords and melody."
            )
        # Track 0 is always the tempo/marker track; identify chord vs melody in rest
        tempo_track  = parsed[0]
        note_tracks  = parsed[1:]
        ci, mi       = _identify_chord_melody_tracks(note_tracks)
        tracks       = [tempo_track, note_tracks[ci], note_tracks[mi]]

    return tpb, tracks


# ─────────────────────────────────────────────────────────────────────────────
# Chord identification
# ─────────────────────────────────────────────────────────────────────────────

_CHORD_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

_CHORD_MAP: Dict[frozenset, str] = {
    frozenset([0, 4, 7, 11]): "maj7",
    frozenset([0, 4, 7]):     "",
    frozenset([0, 3, 7, 10]): "m7",
    frozenset([0, 3, 7]):     "m",
    frozenset([0, 4, 7, 10]): "7",
    frozenset([0, 2, 4, 7, 11]): "maj9",
}

def identify_chord(pitches: List[int]) -> str:
    """Identify chord name from a list of MIDI pitch values."""
    pcs = frozenset(p % 12 for p in pitches)
    for root in sorted(pcs):
        ivs = frozenset((pc - root) % 12 for pc in pcs)
        if ivs in _CHORD_MAP:
            return _CHORD_NAMES[root] + _CHORD_MAP[ivs]
        if frozenset([0, 3, 7, 10]) <= ivs:
            extra = ivs - frozenset([0, 3, 7, 10])
            return _CHORD_NAMES[root] + ("m7(add13)" if 9 in extra else "m7")
        if frozenset([0, 4, 7, 11]) <= ivs:
            return _CHORD_NAMES[root] + "maj7"
    return _CHORD_NAMES[min(pitches) % 12] + "?"


# ─────────────────────────────────────────────────────────────────────────────
# Duration quantization
# ─────────────────────────────────────────────────────────────────────────────

_DURATIONS: List[Tuple[float, str]] = [
    (4.0,   "1"),
    (3.0,   "2."),
    (2.0,   "2"),
    (1.5,   "4."),
    (1.0,   "4"),
    (0.75,  "8."),
    (0.5,   "8"),
    (0.375, "16."),
    (0.25,  "16"),
    (0.125, "32"),
]

def quantize_duration(beats: float) -> Tuple[str, float]:
    """
    Map a duration in beats to the nearest LilyPond duration token.
    Returns (lily_token, quantized_beats) e.g. ("4.", 1.5)
    """
    best = min(_DURATIONS, key=lambda d: abs(d[0] - beats))
    return best[1], best[0]

def duration_beats(lily_token: str) -> float:
    """Return the beat value of a LilyPond duration token."""
    return next(d[0] for d in _DURATIONS if d[1] == lily_token)


def _decompose_duration(beats: float, eps: float = 0.05) -> List[Tuple[str, float]]:
    """Break an arbitrary positive beat duration into valid LilyPond duration tokens."""
    out: List[Tuple[str, float]] = []
    rem = beats
    while rem > eps:
        chosen = None
        for dur_val, tok in _DURATIONS:
            if dur_val <= rem + 1e-4:
                chosen = (tok, dur_val)
                break
        if chosen is None:
            if not out or rem >= _DURATIONS[-1][0] / 2:
                out.append((_DURATIONS[-1][1], _DURATIONS[-1][0]))
            break
        out.append(chosen)
        rem -= chosen[1]
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Pitch utilities
# ─────────────────────────────────────────────────────────────────────────────

_LILY_NOTES = ["c", "cis", "d", "ees", "e", "f", "fis", "g", "aes", "a", "bes", "b"]

def pitch_to_lily(midi_pitch: int) -> str:
    """Convert a MIDI pitch number to a LilyPond absolute note name."""
    pc     = midi_pitch % 12
    octave = midi_pitch // 12 - 1      # MIDI octave: C4 = 60 → octave 4
    note   = _LILY_NOTES[pc]
    if octave >= 4:
        return note + "'" * (octave - 3)
    return note + "," * max(0, 3 - octave)

def chord_str_to_lily(chord: str, semitones_up: int = 0) -> Tuple[str, str]:
    """
    Parse a chord string like 'Fmaj7' or 'Dm7' into
    (lily_root_note, lily_quality_suffix) for use in \\chordmode.
    Applies optional semitones_up transposition.
    e.g. 'Fmaj7' → ("f'", "maj7")
    """
    m = re.match(r"^([A-G][#b]?)(.*)", chord)
    if not m:
        return "c'", ""
    root_str, quality = m.group(1), m.group(2)
    _root_map = {
        "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
        "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8,
        "A": 9, "A#": 10, "Bb": 10, "B": 11,
    }
    pc   = (_root_map.get(root_str, 0) + semitones_up) % 12
    note = _LILY_NOTES[pc] + "'"
    _qual_map = {
        "maj7": "maj7", "maj9": "maj9", "m7": "m7", "m": "m",
        "7": "7", "": "", "m7(add13)": "m7",
    }
    lily_q = _qual_map.get(quality, "maj7" if "maj" in quality else "m7" if "m" in quality else "")
    return note, lily_q


# ─────────────────────────────────────────────────────────────────────────────
# MIDI data extraction
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class MidiData:
    bpm:               int
    tpb:               int
    ppm:               int                         # ticks per measure
    markers:           Dict[int, str]              # {measure: label}
    measure_chords:    Dict[int, List[Tuple[float, str]]]   # {measure: [(beat, chord)]}
    melody_raw:        List[Tuple[int, int, int]]  # [(tick, pitch, dur_ticks)]
    total_measures:    int
    track_names:       List[str]                   # track names from MIDI
    time_sig_num:      int   = 4
    time_sig_den:      int   = 4
    beats_per_measure: float = 4.0

def extract_midi_data(tpb: int, tracks: List[List[tuple]]) -> MidiData:
    """
    Extract all musical data from parsed MIDI tracks.
    Expects: tracks[0] = tempo/marker track, tracks[1] = chords, tracks[2] = melody.
    """
    if tpb <= 0:
        raise ValueError(f"Invalid ticks-per-beat: {tpb}")

    # ── Time signature, tempo, and markers from track 0 ───────────────────
    t0_events = tracks[0]
    ts_evt = next(
        (e for t in tracks for e in t
         if e[0] == "timesig" and e[2] > 0 and e[3] in (1, 2, 4, 8, 16, 32)),
        None,
    )
    time_sig_num = ts_evt[2] if ts_evt else 4
    time_sig_den = ts_evt[3] if ts_evt else 4
    beats_per_measure = time_sig_num * (4.0 / time_sig_den)
    ppm = max(1, int(round(tpb * beats_per_measure)))

    tempo_us   = next((e[2] for e in t0_events if e[0] == "tempo" and e[2] > 0), 500000)
    bpm        = max(1, round(60_000_000 / tempo_us))
    markers    = {
        e[1] // ppm + 1: e[2]
        for e in t0_events if e[0] == "marker"
    }

    # ── Track names ────────────────────────────────────────────────────────
    track_names = []
    for track in tracks:
        name_evt = next((e for e in track if e[0] == "name"), None)
        track_names.append(name_evt[2] if name_evt else "")

    # ── Chords from track 1 (cluster humanized notes within small tolerance) ─
    chord_ons = sorted((e[1], e[2]) for e in tracks[1] if e[0] == "on")
    clusters: List[Tuple[int, List[int]]] = []
    chord_tol = max(1, tpb // 16)
    for tick, pitch in chord_ons:
        if clusters and tick - clusters[-1][0] <= chord_tol:
            clusters[-1][1].append(pitch)
        else:
            clusters.append((tick, [pitch]))

    measure_chords: Dict[int, List[Tuple[float, str]]] = defaultdict(list)
    for tick, pitches in clusters:
        m    = tick // ppm + 1
        beat = (tick % ppm) / tpb + 1
        measure_chords[m].append((beat, identify_chord(pitches)))

    # ── Melody from track 2 (chronological matching: offs before ons at same tick) ─
    mel_events = [
        (e[1], 0 if e[0] == "off" else 1, e[0], e[2])
        for e in tracks[2]
        if e[0] in ("on", "off")
    ]
    mel_events.sort(key=lambda item: (item[0], item[1]))

    active: Dict[int, List[int]] = defaultdict(list)
    melody_raw: List[Tuple[int, int, int]] = []
    min_dur = tpb * 0.1

    for tick, _order, kind, pitch in mel_events:
        if kind == "off":
            if active[pitch]:
                start_tick = active[pitch].pop(0)
                dur_ticks = tick - start_tick
                if dur_ticks >= min_dur:
                    melody_raw.append((start_tick, pitch, dur_ticks))
        else:
            # Close any dangling same-pitch note if retriggered without explicit off
            if active[pitch] and tick > active[pitch][0]:
                start_tick = active[pitch].pop(0)
                dur_ticks = tick - start_tick
                if dur_ticks >= min_dur:
                    melody_raw.append((start_tick, pitch, dur_ticks))
            active[pitch].append(tick)

    # Close any unclosed notes at end of track with a 1-beat default
    for pitch, starts in active.items():
        for start_tick in starts:
            melody_raw.append((start_tick, pitch, tpb))

    melody_raw.sort(key=lambda item: (item[0], item[1]))

    total_measures = max(
        list(measure_chords.keys()) + [t // ppm + 1 for t, _, _ in melody_raw],
        default=1
    )

    return MidiData(
        bpm=bpm, tpb=tpb, ppm=ppm,
        markers=markers,
        measure_chords=dict(measure_chords),
        melody_raw=melody_raw,
        total_measures=total_measures,
        track_names=track_names,
        time_sig_num=time_sig_num,
        time_sig_den=time_sig_den,
        beats_per_measure=beats_per_measure,
    )


# ─────────────────────────────────────────────────────────────────────────────
# LilyPond source generation
# ─────────────────────────────────────────────────────────────────────────────

def _build_chord_voice(data: MidiData, semitones_up: int = 0) -> List[str]:
    """Build the \\chordmode voice lines, one comment+chord per measure."""
    bar_beats = data.beats_per_measure
    bar_end   = 1.0 + bar_beats
    lines = []
    for m in range(1, data.total_measures + 1):
        chords = data.measure_chords.get(m, [])
        if not chords:
            if data.time_sig_num == 4 and data.time_sig_den == 4:
                lines.append(f"    % m{m}\n    s1")
            else:
                lines.append(f"    % m{m}\n    s1*{data.time_sig_num}/{data.time_sig_den}")
            continue
        parts = []
        # Emit leading spacer rest(s) if the first chord starts after beat 1
        first_beat = chords[0][0]
        if first_beat > 1.05:
            for tok, _ in _decompose_duration(first_beat - 1.0):
                parts.append(f"s{tok}")
        for i, (beat, chord) in enumerate(chords):
            next_beat = chords[i + 1][0] if i < len(chords) - 1 else bar_end
            dur_beats = max(0.125, next_beat - beat)
            note, qual = chord_str_to_lily(chord, semitones_up=semitones_up)
            qual_str = f":{qual}" if qual else ""
            for lily_dur, _ in _decompose_duration(dur_beats):
                parts.append(f"{note}{lily_dur}{qual_str}")
        lines.append(f"    % m{m}\n    " + " ".join(parts))
    return lines

def _build_melody_notes(data: MidiData, semitones_up: int) -> Dict[int, List[dict]]:
    """
    Expand melody_raw into per-measure note dicts, clamping overlapping notes
    for monophonic clarity, applying transposition, decomposing compound
    durations, and splitting notes that cross barlines with ties.
    Returns {measure: [note_dict, ...]}
    """
    # Deduplicate simultaneous onsets (keep highest pitch) and clamp overlaps
    sorted_raw = sorted(data.melody_raw, key=lambda x: (x[0], -x[1]))
    deduped: List[Tuple[int, int, int]] = []
    onset_tol = max(1, int(data.tpb * 0.05))
    for tick, pitch, dur_ticks in sorted_raw:
        if deduped and tick - deduped[-1][0] < onset_tol:
            continue
        deduped.append((tick, pitch, dur_ticks))

    clamped: List[Tuple[int, int, int]] = []
    for i, (tick, pitch, dur_ticks) in enumerate(deduped):
        if i + 1 < len(deduped):
            max_dur = deduped[i + 1][0] - tick
            if dur_ticks > max_dur:
                dur_ticks = max_dur
        if dur_ticks >= data.tpb * 0.1:
            clamped.append((tick, pitch, dur_ticks))

    mel_by_m: Dict[int, List[dict]] = defaultdict(list)

    for tick, pitch, dur_ticks in clamped:
        written_pitch = pitch + semitones_up
        remaining     = dur_ticks
        current_tick  = tick
        note_name     = pitch_to_lily(written_pitch)

        while remaining > 0:
            measure_idx  = current_tick // data.ppm + 1
            measure_end  = measure_idx * data.ppm
            chunk        = min(remaining, measure_end - current_tick)
            crosses_bar  = remaining > chunk
            sub_tokens   = _decompose_duration(chunk / data.tpb)
            sub_tick     = current_tick
            for j, (lily_dur, dur_b) in enumerate(sub_tokens):
                tie_here = (j < len(sub_tokens) - 1) or crosses_bar
                mel_by_m[measure_idx].append({
                    "tick":    sub_tick,
                    "note":    note_name,
                    "dur":     lily_dur,
                    "tie":     tie_here,
                    "measure": measure_idx,
                    "beat":    (sub_tick % data.ppm) / data.tpb + 1,
                })
                sub_tick += int(round(dur_b * data.tpb))
            remaining    -= chunk
            current_tick += chunk

    # Sort each measure's notes by tick
    return {m: sorted(notes, key=lambda n: n["tick"]) for m, notes in mel_by_m.items()}

def _melody_measure_lines(
    measure: int,
    notes: List[dict],
    markers: Dict[int, str],
    beats_per_measure: float = 4.0,
    time_sig_num: int = 4,
    time_sig_den: int = 4,
) -> List[str]:
    """Render one measure of melody to LilyPond lines, injecting section marks."""
    lines = []
    if measure in markers:
        label = markers[measure].replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'  \\mark \\markup {{ \\bold "{label}" }}')

    if not notes:
        if time_sig_num == 4 and time_sig_den == 4:
            lines.append("  R1 |")
        else:
            lines.append(f"  R1*{time_sig_num}/{time_sig_den} |")
        return lines

    content  = []
    beat_pos = 1.0
    bar_end  = 1.0 + beats_per_measure

    for note in notes:
        if beat_pos >= bar_end - 0.05:
            break
        gap = note["beat"] - beat_pos
        if gap > 0.05:
            for rest_dur, consumed in _decompose_duration(min(gap, bar_end - beat_pos)):
                content.append(f"r{rest_dur}")
                beat_pos += consumed
        if beat_pos >= bar_end - 0.05:
            break
        note_beats = duration_beats(note["dur"])
        avail = bar_end - beat_pos
        if note_beats > avail + 0.05:
            # Clamp note so the measure never overflows bar length
            sub_tokens = _decompose_duration(avail)
            for j, (tok, db) in enumerate(sub_tokens):
                tie = "~" if (j < len(sub_tokens) - 1 or note["tie"]) else ""
                content.append(f"{note['note']}{tok}{tie}")
                beat_pos += db
        else:
            tie = "~" if note["tie"] else ""
            content.append(f"{note['note']}{note['dur']}{tie}")
            beat_pos += note_beats

    # Fill tail with decomposed rests if needed
    remaining = bar_end - beat_pos
    if remaining > 0.05:
        for rest_dur, _ in _decompose_duration(remaining):
            content.append(f"r{rest_dur}")

    lines.append("  " + " ".join(content) + " |")
    return lines

def generate_ly(
    data:       MidiData,
    instrument: InstrumentDef,
    title:      str,
    composer:   str,
) -> str:
    """
    Assemble and return the complete LilyPond source string.
    Produces two \\book blocks: ChordChart (concert pitch) and LeadSheet
    (transposed melody and chords for transposing instruments).
    """
    semitones_up = instrument.semitones_up
    key_stmt     = _TRANSPOSED_KEYS.get(semitones_up, r"\key c \major")
    time_stmt    = f"\\time {data.time_sig_num}/{data.time_sig_den}"

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    chord_lines = _build_chord_voice(data, semitones_up=0)
    trans_chord_lines = (
        _build_chord_voice(data, semitones_up=semitones_up)
        if semitones_up != 0 else None
    )
    mel_by_m = _build_melody_notes(data, semitones_up)

    ly = []

    # ── Header ────────────────────────────────────────────────────────────
    ly += [
        r'\version "2.24.0"',
        "",
        r"\header {",
        f'  title    = "{esc(title)}"',
        f'  composer = "{esc(composer)}"',
        r"  tagline  = ##f",
        "}",
        "",
    ]

    # ── Global block (concert-pitch key + time) ────────────────────────────
    ly += [
        r"global = {",
        f"  {time_stmt}",
        f"  \\tempo 4 = {data.bpm}",
        r"  \key c \major",
        "}",
        "",
    ]

    # ── Chord sequence (concert pitch) ─────────────────────────────────────
    ly += [r"chordSeq = \chordmode {", r"  \global"]
    ly += chord_lines
    ly += ["}", ""]

    # ── Transposed chord sequence for LeadSheet when transposing ───────────
    if trans_chord_lines is not None:
        ly += [r"chordSeqTransposed = \chordmode {", f"  {time_stmt}"]
        ly += trans_chord_lines
        ly += ["}", ""]

    # ── Melody voice (absolute pitch mode) ────────────────────────────────
    ly.append(r"melodyVoice = {")
    if semitones_up == 0:
        ly.append(r"  \global")
    else:
        ly += [f"  {time_stmt}", f"  \\tempo 4 = {data.bpm}", f"  {key_stmt}"]
    ly.append(r"  \clef treble")

    for m in range(1, data.total_measures + 1):
        ly.append(f"  % Measure {m}")
        ly += _melody_measure_lines(
            m,
            mel_by_m.get(m, []),
            data.markers,
            beats_per_measure=data.beats_per_measure,
            time_sig_num=data.time_sig_num,
            time_sig_den=data.time_sig_den,
        )

    ly += ["}", ""]

    # ── Chord Chart book (concert pitch) ───────────────────────────────────
    invisible_overrides = [
        "Clef", "TimeSignature", "KeySignature", "NoteHead", "Stem",
        "Beam", "Rest", "MultiMeasureRest", "Flag", "Tie", "Accidental", "Dots",
    ]
    ly += [
        r"\book {",
        r'  \bookOutputSuffix "ChordChart"',
        r"  \paper {",
        r"    #(set-paper-size " + r'"letter")',
        r"    left-margin   = 15\mm",
        r"    right-margin  = 15\mm",
        r"    top-margin    = 15\mm",
        r"    bottom-margin = 15\mm",
        r"    indent        = 0",
        r"    ragged-last   = ##t",
        r"  }",
        r"  \score {",
        r"    <<",
        r"      \new ChordNames {",
        r"        \set chordChanges = ##t",
        r"        \chordSeq",
        r"      }",
        r"      \new Staff {",
    ]
    for ov in invisible_overrides:
        ly.append(f"        \\override Staff.{ov}.stencil = ##f")
    ly += [
        r"        \melodyVoice",
        r"      }",
        r"    >>",
        r"    \layout {",
        r"      \context {",
        r"        \ChordNames",
        r"        \override ChordName.font-size = #1",
        r"      }",
        r"    }",
        r"  }",
        r"}",
        "",
    ]

    # ── Lead Sheet book (transposed chords + melody for transposing inst) ──
    lead_chord_ref = r"\chordSeqTransposed" if trans_chord_lines is not None else r"\chordSeq"
    ly += [
        r"\book {",
        r'  \bookOutputSuffix "LeadSheet"',
        r"  \paper {",
        r"    #(set-paper-size " + r'"letter")',
        r"    left-margin   = 15\mm",
        r"    right-margin  = 15\mm",
        r"    top-margin    = 15\mm",
        r"    bottom-margin = 15\mm",
        r"    indent        = 15\mm",
        r"    ragged-last   = ##t",
        r"  }",
        r"  \score {",
        r"    <<",
        r"      \new ChordNames {",
        r"        \set chordChanges = ##t",
        f"        {lead_chord_ref}",
        r"      }",
    ]
    if instrument.lily_trans:
        ly += [
            r"      \new Staff \with {",
            f'        instrumentName = "{esc(instrument.display)}"',
            f"        \\transposition {instrument.lily_trans}",
            r"      } {",
        ]
    else:
        ly.append(r"      \new Staff {")
    ly += [
        r"        \melodyVoice",
        r"      }",
        r"    >>",
        r"    \layout {",
        r"      \context {",
        r"        \ChordNames",
        r"        \override ChordName.font-size = #1",
        r"      }",
        r"    }",
        r"  }",
        r"}",
    ]

    return "\n".join(ly)


# ─────────────────────────────────────────────────────────────────────────────
# LilyPond runner
# ─────────────────────────────────────────────────────────────────────────────

def find_lilypond() -> Optional[str]:
    """
    Locate the lilypond executable.
    Checks PATH first, then common install locations on macOS and Windows.
    Returns the full path or None if not found.
    """
    import shutil
    # 1. On PATH
    found = shutil.which("lilypond")
    if found:
        return found
    # 2. macOS Homebrew & app bundle locations
    mac_paths = [
        "/opt/homebrew/bin/lilypond",
        "/usr/local/bin/lilypond",
        "/Applications/LilyPond.app/Contents/Resources/bin/lilypond",
        os.path.expanduser("~/Applications/LilyPond.app/Contents/Resources/bin/lilypond"),
    ]
    # 3. Windows typical install
    win_paths = [
        r"C:\Program Files (x86)\LilyPond\usr\bin\lilypond.exe",
        r"C:\Program Files\LilyPond\usr\bin\lilypond.exe",
    ]
    for p in mac_paths + win_paths:
        if os.path.isfile(p):
            return p
    return None

def compile_lilypond(
    ly_path:     str,
    on_progress: Optional[Callable[[str, str], None]] = None,
) -> List[str]:
    """
    Run LilyPond on *ly_path*.  Returns list of output PDF paths.
    Raises RuntimeError if LilyPond is not found or compilation fails.
    Calls on_progress(message, level) if provided.
    """
    def log(msg: str, level: str = "info"):
        if on_progress:
            on_progress(msg, level)

    lily = find_lilypond()
    if not lily:
        raise RuntimeError(
            "LilyPond not found.\n"
            "Download free at: https://lilypond.org/download.html\n"
            "After installing, relaunch this tool."
        )

    log(f"LilyPond found: {lily}", "info")
    log("Compiling — this may take a few seconds…", "info")

    ly_abs  = os.path.abspath(ly_path)
    out_dir = os.path.dirname(ly_abs)
    sub_kw  = (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW")
        else {}
    )
    result  = subprocess.run(
        [lily, "--output", out_dir, ly_abs],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        **sub_kw,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"LilyPond compilation failed:\n{result.stderr or result.stdout}"
        )

    # Collect output PDFs (LilyPond appends -ChordChart.pdf / -LeadSheet.pdf)
    base   = os.path.splitext(ly_abs)[0]
    pdfs   = [p for p in [f"{base}-ChordChart.pdf", f"{base}-LeadSheet.pdf"]
              if os.path.isfile(p)]

    if pdfs:
        log(f"Generated {len(pdfs)} PDF(s).", "success")
    else:
        log("Compilation succeeded but no PDFs were found — check output folder.", "warn")

    return pdfs


# ─────────────────────────────────────────────────────────────────────────────
# Public engine class
# ─────────────────────────────────────────────────────────────────────────────

class LeadSheetEngine:
    """
    High-level façade used by both CLI and GUI.

    Usage:
        engine = LeadSheetEngine()
        result = engine.run(
            midi_path   = "MySong.mid",
            out_dir     = "/path/to/output",
            title       = "My Song",
            composer    = "Your Name",
            instrument  = "tenor_sax",
            on_progress = lambda msg, lvl: print(msg),
        )
    """

    def run(
        self,
        midi_path:   str,
        out_dir:     str,
        title:       str                                   = "",
        composer:    str                                   = "",
        instrument:  str                                   = "c",
        on_progress: Optional[Callable[[str, str], None]] = None,
    ) -> EngineResult:

        def log(msg: str, level: str = "info"):
            if on_progress:
                on_progress(msg, level)

        # ── Resolve instrument ─────────────────────────────────────────────
        inst = get_instrument(instrument)

        # Default title: filename with underscores → spaces, no extension
        if not title:
            title = os.path.splitext(os.path.basename(midi_path))[0].replace("_", " ")

        log(f"Reading MIDI: {os.path.basename(midi_path)}", "info")

        # ── Parse MIDI ─────────────────────────────────────────────────────
        tpb, tracks = parse_midi_file(midi_path)
        if len(tracks) < 3:
            raise ValueError(
                f"Expected at least 3 MIDI tracks (tempo, chords, melody), "
                f"found {len(tracks)}."
            )

        # ── Extract musical data ───────────────────────────────────────────
        data = extract_midi_data(tpb, tracks)

        log(f"BPM: {data.bpm}  |  Measures: {data.total_measures}", "info")
        if data.markers:
            marks_str = ", ".join(f"m{m}={v}" for m, v in sorted(data.markers.items()))
            log(f"Markers: {marks_str}", "info")
        if inst.semitones_up > 0:
            key = _TRANSPOSED_KEYS.get(inst.semitones_up, "?")
            log(f"Instrument: {inst.display}  (transposing +{inst.semitones_up} semitones)", "info")
        else:
            log(f"Instrument: {inst.display}", "info")

        # ── Generate LilyPond source ───────────────────────────────────────
        log("Generating LilyPond source…", "info")
        ly_source = generate_ly(data, inst, title, composer)

        base_name = os.path.splitext(os.path.basename(midi_path))[0]
        ly_path   = os.path.join(out_dir, base_name + ".ly")
        os.makedirs(out_dir, exist_ok=True)
        with open(ly_path, "w", encoding="utf-8") as f:
            f.write(ly_source)
        log(f"LilyPond file written: {os.path.basename(ly_path)}", "success")

        return EngineResult(
            ly_path        = ly_path,
            bpm            = data.bpm,
            total_measures = data.total_measures,
            markers        = data.markers,
            instrument     = inst,
        )

    def compile(
        self,
        ly_path:     str,
        on_progress: Optional[Callable[[str, str], None]] = None,
    ) -> List[str]:
        """Compile a .ly file with LilyPond. Returns list of PDF paths."""
        return compile_lilypond(ly_path, on_progress)

    def run_and_compile(
        self,
        midi_path:   str,
        out_dir:     str,
        title:       str                                   = "",
        composer:    str                                   = "",
        instrument:  str                                   = "c",
        on_progress: Optional[Callable[[str, str], None]] = None,
    ) -> Tuple[EngineResult, List[str]]:
        """Convenience: run() then compile() in one call. Returns (result, pdf_list)."""
        result = self.run(
            midi_path=midi_path, out_dir=out_dir,
            title=title, composer=composer,
            instrument=instrument, on_progress=on_progress,
        )
        pdfs = self.compile(result.ly_path, on_progress)
        return result, pdfs
