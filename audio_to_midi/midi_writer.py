"""
Pure-Python Standard MIDI File (SMF Type 1) writer.
Zero external dependencies; outputs tempo-synced multi-track .mid files
compatible with Logic Pro, all major DAWs, and ST-06 MIDI Transcriber.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


@dataclass
class MidiNote:
    start_sec: float
    end_sec: float
    pitch: int
    velocity: int = 96
    channel: int = 0  # 0-based (9 = GM Drums / Ch 10)


@dataclass
class MidiTrackSpec:
    name: str
    notes: list[MidiNote] = field(default_factory=list)
    channel: int = 0
    program: int | None = None  # GM Program Change (0..127), skipped on drum ch 9


@dataclass
class MidiMarker:
    time_sec: float
    text: str


def _encode_vlq(value: int) -> bytes:
    value = max(0, int(value))
    out = [value & 0x7F]
    value >>= 7
    while value > 0:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.reverse()
    return bytes(out)


def _meta_event(meta_type: int, payload: bytes) -> bytes:
    return bytes([0xFF, meta_type]) + _encode_vlq(len(payload)) + payload


def _build_track_chunk(events: list[tuple[int, int, bytes]]) -> bytes:
    """
    Build an MTrk chunk from (abs_tick, sort_priority, raw_bytes) tuples.
    Lower sort_priority runs first at the exact same tick (e.g. meta < note_off < note_on).
    """
    events_sorted = sorted(events, key=lambda e: (e[0], e[1]))
    body = bytearray()
    last_tick = 0
    for abs_tick, _prio, raw in events_sorted:
        delta = max(0, abs_tick - last_tick)
        body.extend(_encode_vlq(delta))
        body.extend(raw)
        last_tick = abs_tick
    # End of Track meta event
    body.extend(b"\x00\xFF\x2F\x00")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _sec_to_tick(sec: float, bpm: float, tpq: int) -> int:
    beats = max(0.0, float(sec)) * (float(bpm) / 60.0)
    return int(round(beats * tpq))


def write_midi_file(
    out_path: str | Path,
    bpm: float,
    tracks: Iterable[MidiTrackSpec],
    *,
    time_sig: tuple[int, int] = (4, 4),
    markers: Iterable[MidiMarker] = (),
    tpq: int = 480,
) -> Path:
    """Write a Standard MIDI File (Type 1) with a dedicated Track 0 tempo/marker track."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    bpm = max(30.0, min(300.0, float(bpm)))
    us_per_beat = int(round(60_000_000.0 / bpm))
    num, den = time_sig
    den_pow = 0
    d = max(1, int(den))
    while d > 1:
        d >>= 1
        den_pow += 1

    # Track 0: Tempo, Time Signature, and Marker events (Chord / Section labels)
    t0_events: list[tuple[int, int, bytes]] = [
        (0, 0, _meta_event(0x03, b"Tempo & Markers")),
        (0, 1, _meta_event(0x58, bytes([int(num), den_pow, 24, 8]))),
        (0, 2, _meta_event(0x51, us_per_beat.to_bytes(3, "big"))),
    ]
    for mk in markers:
        tick = _sec_to_tick(mk.time_sec, bpm, tpq)
        txt = mk.text.encode("utf-8", errors="replace")
        # Write both Marker (0x06) and Text (0x01) for wide DAW compatibility
        t0_events.append((tick, 3, _meta_event(0x06, txt)))

    chunks = [_build_track_chunk(t0_events)]

    for tr in tracks:
        ch = max(0, min(15, int(tr.channel)))
        ev: list[tuple[int, int, bytes]] = [
            (0, 0, _meta_event(0x03, tr.name.encode("utf-8", errors="replace"))),
        ]
        if tr.program is not None and ch != 9:
            prog = max(0, min(127, int(tr.program)))
            ev.append((0, 1, bytes([0xC0 | ch, prog])))

        # Prevent overlapping identical pitches on the same channel (clean for DAWs & synths)
        by_pitch: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        for n in tr.notes:
            n_ch = max(0, min(15, int(n.channel)))
            pitch = max(0, min(127, int(n.pitch)))
            vel = max(1, min(127, int(n.velocity)))
            t_start = _sec_to_tick(n.start_sec, bpm, tpq)
            t_end = _sec_to_tick(n.end_sec, bpm, tpq)
            if t_end <= t_start:
                t_end = t_start + max(24, tpq // 16)
            by_pitch.setdefault((n_ch, pitch), []).append((t_start, t_end, vel))

        for (n_ch, pitch), spans in by_pitch.items():
            spans.sort(key=lambda s: s[0])
            for idx, (t_start, t_end, vel) in enumerate(spans):
                if idx + 1 < len(spans):
                    next_start = spans[idx + 1][0]
                    if t_end >= next_start:
                        t_end = max(t_start + 12, next_start - 4)
                ev.append((t_start, 3, bytes([0x90 | n_ch, pitch, vel])))
                ev.append((t_end, 2, bytes([0x80 | n_ch, pitch, 0])))

        chunks.append(_build_track_chunk(ev))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), tpq)
    out.write_bytes(header + b"".join(chunks))
    return out
