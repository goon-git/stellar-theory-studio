"""
ST-03 MIDI Output Engine (macOS CoreMIDI + Windows WinMM + rtmidi fallback)
===========================================================================
Transmits live MIDI notes, chords, scales, and All-Notes-Off panic messages from
ST Theory to:
  1. macOS: Native CoreMIDI virtual MIDI port ("Stellar Theory Studio") for
     Logic Pro / DAWs, plus all connected hardware MIDI destinations.
  2. Windows: Native WinMM (winmm.dll) MIDI output for all hardware MIDI
     interfaces and virtual loopback ports (e.g. loopMIDI) with zero pip installs.
  3. Linux / other: Optional `python-rtmidi` fallback.
"""

from __future__ import annotations

import atexit
import ctypes
import sys
import threading
from typing import Any

VIRTUAL_PORT_ID = "virtual"
VIRTUAL_PORT_NAME = "Stellar Theory Studio"

_kCFStringEncodingUTF8 = 0x08000100


class _CoreMidiBackend:
    """Native macOS CoreMIDI output using ctypes + official MIDIPacketList helpers."""

    def __init__(self, virtual_name: str = VIRTUAL_PORT_NAME) -> None:
        self._virtual_name = virtual_name
        self._cm = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI"
        )
        self._cf = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self._setup_prototypes()

        self._client = ctypes.c_uint32(0)
        self._out_port = ctypes.c_uint32(0)
        self._virtual_src = ctypes.c_uint32(0)
        self._virtual_ready = False
        self._init_error: str | None = None

        self._initialize_client()

    def _setup_prototypes(self) -> None:
        cf = self._cf
        cm = self._cm

        cf.CFStringCreateWithCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_uint32,
        ]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p

        cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        cf.CFStringGetCString.restype = ctypes.c_bool

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None

        cm.MIDIClientCreate.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        cm.MIDIClientCreate.restype = ctypes.c_int32

        cm.MIDIClientDispose.argtypes = [ctypes.c_uint32]
        cm.MIDIClientDispose.restype = ctypes.c_int32

        cm.MIDISourceCreate.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        cm.MIDISourceCreate.restype = ctypes.c_int32

        cm.MIDIEndpointDispose.argtypes = [ctypes.c_uint32]
        cm.MIDIEndpointDispose.restype = ctypes.c_int32

        cm.MIDIOutputPortCreate.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        cm.MIDIOutputPortCreate.restype = ctypes.c_int32

        cm.MIDIPortDispose.argtypes = [ctypes.c_uint32]
        cm.MIDIPortDispose.restype = ctypes.c_int32

        cm.MIDIGetNumberOfDestinations.argtypes = []
        cm.MIDIGetNumberOfDestinations.restype = ctypes.c_size_t

        cm.MIDIGetDestination.argtypes = [ctypes.c_size_t]
        cm.MIDIGetDestination.restype = ctypes.c_uint32

        cm.MIDIObjectGetStringProperty.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        cm.MIDIObjectGetStringProperty.restype = ctypes.c_int32

        cm.MIDIPacketListInit.argtypes = [ctypes.c_void_p]
        cm.MIDIPacketListInit.restype = ctypes.c_void_p

        cm.MIDIPacketListAdd.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_size_t,
            ctypes.c_char_p,
        ]
        cm.MIDIPacketListAdd.restype = ctypes.c_void_p

        cm.MIDIReceived.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cm.MIDIReceived.restype = ctypes.c_int32

        cm.MIDISend.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        cm.MIDISend.restype = ctypes.c_int32

    def _cfstr(self, text: str) -> ctypes.c_void_p:
        return self._cf.CFStringCreateWithCString(
            None, text.encode("utf-8"), _kCFStringEncodingUTF8
        )

    def _get_endpoint_name(self, endpoint: int) -> str:
        for prop_key in ("displayName", "name"):
            cf_key = self._cfstr(prop_key)
            out_ref = ctypes.c_void_p(0)
            try:
                status = self._cm.MIDIObjectGetStringProperty(
                    ctypes.c_uint32(endpoint), cf_key, ctypes.byref(out_ref)
                )
                if status == 0 and out_ref.value:
                    buf = ctypes.create_string_buffer(256)
                    ok = self._cf.CFStringGetCString(
                        out_ref, buf, 256, _kCFStringEncodingUTF8
                    )
                    self._cf.CFRelease(out_ref)
                    if ok:
                        decoded = buf.value.decode("utf-8", errors="replace").strip()
                        if decoded:
                            return decoded
            finally:
                if cf_key:
                    self._cf.CFRelease(cf_key)
        return f"MIDI Destination {endpoint}"

    def _initialize_client(self) -> None:
        cf_client = self._cfstr("StellarTheoryStudioClient")
        try:
            st = self._cm.MIDIClientCreate(cf_client, None, None, ctypes.byref(self._client))
            if st != 0:
                self._init_error = f"CoreMIDI MIDIClientCreate failed (OSStatus {st})"
                return
        finally:
            if cf_client:
                self._cf.CFRelease(cf_client)

        cf_port = self._cfstr("StellarTheoryStudioOut")
        try:
            st = self._cm.MIDIOutputPortCreate(self._client, cf_port, ctypes.byref(self._out_port))
            if st != 0:
                self._init_error = f"CoreMIDI MIDIOutputPortCreate failed (OSStatus {st})"
        finally:
            if cf_port:
                self._cf.CFRelease(cf_port)

        cf_src = self._cfstr(self._virtual_name)
        try:
            st = self._cm.MIDISourceCreate(self._client, cf_src, ctypes.byref(self._virtual_src))
            if st == 0 and self._virtual_src.value:
                self._virtual_ready = True
        finally:
            if cf_src:
                self._cf.CFRelease(cf_src)

    @property
    def available(self) -> bool:
        return bool(self._client.value)

    @property
    def virtual_ready(self) -> bool:
        return self._virtual_ready

    @property
    def init_error(self) -> str | None:
        return self._init_error

    def list_ports(self) -> list[dict[str, Any]]:
        ports: list[dict[str, Any]] = []
        if self._virtual_ready:
            ports.append(
                {
                    "id": VIRTUAL_PORT_ID,
                    "name": f"Virtual Port — {self._virtual_name} (Logic / DAWs)",
                    "kind": "virtual",
                }
            )
        count = int(self._cm.MIDIGetNumberOfDestinations())
        for idx in range(count):
            ep = int(self._cm.MIDIGetDestination(idx))
            if not ep:
                continue
            name = self._get_endpoint_name(ep)
            ports.append(
                {
                    "id": f"dest:{name}",
                    "name": name,
                    "kind": "hardware",
                    "index": idx,
                }
            )
        return ports

    def _resolve_destination(self, port_id: str) -> int | None:
        if not port_id.startswith("dest:"):
            return None
        target_name = port_id[len("dest:") :]
        count = int(self._cm.MIDIGetNumberOfDestinations())
        for idx in range(count):
            ep = int(self._cm.MIDIGetDestination(idx))
            if ep and self._get_endpoint_name(ep) == target_name:
                return ep
        return None

    def send_raw(self, port_id: str, msg_bytes: bytes) -> bool:
        if not self.available or not msg_bytes:
            return False

        pkt_buf = ctypes.create_string_buffer(256)
        pkt_ptr = self._cm.MIDIPacketListInit(pkt_buf)
        if not pkt_ptr:
            return False
        added = self._cm.MIDIPacketListAdd(
            pkt_buf,
            ctypes.sizeof(pkt_buf),
            pkt_ptr,
            ctypes.c_uint64(0),
            ctypes.c_size_t(len(msg_bytes)),
            msg_bytes,
        )
        if not added:
            return False

        if port_id == VIRTUAL_PORT_ID:
            if not self._virtual_ready:
                return False
            return int(self._cm.MIDIReceived(self._virtual_src, pkt_buf)) == 0

        dest_ep = self._resolve_destination(port_id)
        if not dest_ep or not self._out_port.value:
            return False
        return int(self._cm.MIDISend(self._out_port, ctypes.c_uint32(dest_ep), pkt_buf)) == 0

    def close(self) -> None:
        try:
            if self._virtual_src.value:
                self._cm.MIDIEndpointDispose(self._virtual_src)
                self._virtual_src = ctypes.c_uint32(0)
            if self._out_port.value:
                self._cm.MIDIPortDispose(self._out_port)
                self._out_port = ctypes.c_uint32(0)
            if self._client.value:
                self._cm.MIDIClientDispose(self._client)
                self._client = ctypes.c_uint32(0)
        except Exception:
            pass


class _MIDIOUTCAPSW(ctypes.Structure):
    """Windows WinMM MIDIOUTCAPSW (84 bytes on both 32-bit & 64-bit Windows)."""

    _layout_ = "ms"
    _pack_ = 1
    _fields_ = [
        ("wMid", ctypes.c_uint16),
        ("wPid", ctypes.c_uint16),
        ("vDriverVersion", ctypes.c_uint32),
        ("szPname", ctypes.c_uint16 * 32),  # 32 UTF-16LE WCHARs
        ("wTechnology", ctypes.c_uint16),
        ("wVoices", ctypes.c_uint16),
        ("wNotes", ctypes.c_uint16),
        ("wChannelMask", ctypes.c_uint16),
        ("dwSupport", ctypes.c_uint32),
    ]


def _pack_winmm_short_msg(msg_bytes: bytes) -> int:
    """Pack a 1–3 byte MIDI channel message into a WinMM little-endian DWORD."""
    b0 = msg_bytes[0] if len(msg_bytes) > 0 else 0
    b1 = msg_bytes[1] if len(msg_bytes) > 1 else 0
    b2 = msg_bytes[2] if len(msg_bytes) > 2 else 0
    return (b0 & 0xFF) | ((b1 & 0xFF) << 8) | ((b2 & 0xFF) << 16)


class _WinMmMidiBackend:
    """Native Windows WinMM (winmm.dll) MIDI output — zero pip dependencies."""

    def __init__(self, winmm_lib: Any | None = None) -> None:
        if winmm_lib is not None:
            self._winmm = winmm_lib
        else:
            self._winmm = ctypes.windll.winmm  # type: ignore[attr-defined]
            self._setup_prototypes()
        self._handles: dict[str, ctypes.c_void_p] = {}
        self._init_error: str | None = None

    def _setup_prototypes(self) -> None:
        w = self._winmm
        w.midiOutGetNumDevs.argtypes = []
        w.midiOutGetNumDevs.restype = ctypes.c_uint

        w.midiOutGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_uint]
        w.midiOutGetDevCapsW.restype = ctypes.c_uint

        w.midiOutOpen.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_uint,
        ]
        w.midiOutOpen.restype = ctypes.c_uint

        w.midiOutShortMsg.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        w.midiOutShortMsg.restype = ctypes.c_uint

        w.midiOutClose.argtypes = [ctypes.c_void_p]
        w.midiOutClose.restype = ctypes.c_uint

    @property
    def available(self) -> bool:
        return True

    @property
    def virtual_ready(self) -> bool:
        return False

    @property
    def init_error(self) -> str | None:
        return self._init_error

    def _get_device_name(self, dev_idx: int) -> str:
        caps = _MIDIOUTCAPSW()
        res = int(
            self._winmm.midiOutGetDevCapsW(
                dev_idx, ctypes.byref(caps), ctypes.sizeof(_MIDIOUTCAPSW)
            )
        )
        if res == 0:
            raw = bytes(caps.szPname).decode("utf-16-le", errors="replace")
            name = raw.split("\x00", 1)[0].strip()
            if name:
                return name
        return f"MIDI Output {dev_idx}"

    def list_ports(self) -> list[dict[str, Any]]:
        ports: list[dict[str, Any]] = []
        count = int(self._winmm.midiOutGetNumDevs())
        for idx in range(count):
            name = self._get_device_name(idx)
            ports.append(
                {
                    "id": f"dest:{name}",
                    "name": name,
                    "kind": "hardware",
                    "index": idx,
                }
            )
        return ports

    def _ensure_handle(self, port_id: str) -> ctypes.c_void_p | None:
        if port_id in self._handles:
            return self._handles[port_id]
        if not port_id.startswith("dest:"):
            return None
        target = port_id[len("dest:") :]
        count = int(self._winmm.midiOutGetNumDevs())
        for idx in range(count):
            if self._get_device_name(idx) == target:
                handle = ctypes.c_void_p(0)
                st = int(self._winmm.midiOutOpen(ctypes.byref(handle), idx, 0, 0, 0))
                if st == 0 and handle.value:
                    self._handles[port_id] = handle
                    return handle
                return None
        return None

    def send_raw(self, port_id: str, msg_bytes: bytes) -> bool:
        if not msg_bytes or len(msg_bytes) > 3:
            return False
        handle = self._ensure_handle(port_id)
        if handle is None:
            return False
        dw_msg = _pack_winmm_short_msg(msg_bytes)
        return int(self._winmm.midiOutShortMsg(handle, dw_msg)) == 0

    def close(self) -> None:
        for handle in list(self._handles.values()):
            try:
                if handle.value:
                    self._winmm.midiOutClose(handle)
            except Exception:
                pass
        self._handles.clear()


class _RtMidiBackend:
    """Cross-platform fallback when python-rtmidi is installed on non-macOS systems."""

    def __init__(self, virtual_name: str = VIRTUAL_PORT_NAME) -> None:
        import rtmidi  # type: ignore

        self._rtmidi = rtmidi
        self._virtual_name = virtual_name
        self._out = rtmidi.MidiOut()
        self._open_port_id: str | None = None
        self._virtual_out = None
        self._virtual_ready = False
        try:
            if sys.platform != "win32":
                self._virtual_out = rtmidi.MidiOut()
                self._virtual_out.open_virtual_port(virtual_name)
                self._virtual_ready = True
        except Exception:
            self._virtual_out = None

    @property
    def available(self) -> bool:
        return True

    @property
    def virtual_ready(self) -> bool:
        return self._virtual_ready

    @property
    def init_error(self) -> str | None:
        return None

    def list_ports(self) -> list[dict[str, Any]]:
        ports: list[dict[str, Any]] = []
        if self._virtual_ready:
            ports.append(
                {
                    "id": VIRTUAL_PORT_ID,
                    "name": f"Virtual Port — {self._virtual_name} (DAW)",
                    "kind": "virtual",
                }
            )
        for idx, name in enumerate(self._out.get_ports()):
            ports.append({"id": f"dest:{name}", "name": name, "kind": "hardware", "index": idx})
        return ports

    def send_raw(self, port_id: str, msg_bytes: bytes) -> bool:
        msg = list(msg_bytes)
        if port_id == VIRTUAL_PORT_ID and self._virtual_out is not None:
            self._virtual_out.send_message(msg)
            return True
        if port_id.startswith("dest:"):
            target = port_id[len("dest:") :]
            names = self._out.get_ports()
            if target in names:
                idx = names.index(target)
                if self._open_port_id != port_id:
                    self._out.close_port()
                    self._out.open_port(idx)
                    self._open_port_id = port_id
                self._out.send_message(msg)
                return True
        return False

    def close(self) -> None:
        try:
            self._out.close_port()
            if self._virtual_out is not None:
                self._virtual_out.close_port()
        except Exception:
            pass


class _UnavailableBackend:
    def __init__(self, reason: str) -> None:
        self._reason = reason

    @property
    def available(self) -> bool:
        return False

    @property
    def virtual_ready(self) -> bool:
        return False

    @property
    def init_error(self) -> str | None:
        return self._reason

    def list_ports(self) -> list[dict[str, Any]]:
        return []

    def send_raw(self, port_id: str, msg_bytes: bytes) -> bool:
        return False

    def close(self) -> None:
        pass


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


class MidiOutManager:
    """Thread-safe MIDI output coordinator with clean Note-Off scheduling and Panic."""

    def __init__(self, backend: Any | None = None) -> None:
        self._lock = threading.Lock()
        self._backend = backend if backend is not None else self._build_backend()
        # Pending Note-Off timers keyed by (port_id, channel_1_16, midi_note)
        self._note_off_timers: dict[tuple[str, int, int], threading.Timer] = {}
        # Pending delayed Note-On timers (for strummed chords & ascending scales)
        self._note_on_timers: list[threading.Timer] = []
        atexit.register(self.close)

    @staticmethod
    def _build_backend() -> Any:
        if sys.platform == "darwin":
            try:
                return _CoreMidiBackend()
            except Exception as exc:
                return _UnavailableBackend(f"CoreMIDI unavailable: {exc}")
        if sys.platform == "win32":
            try:
                return _WinMmMidiBackend()
            except Exception as exc:
                return _UnavailableBackend(f"Windows WinMM MIDI unavailable: {exc}")
        try:
            return _RtMidiBackend()
        except Exception:
            return _UnavailableBackend(
                "MIDI output requires macOS CoreMIDI, Windows WinMM, or `pip install python-rtmidi`."
            )

    def list_ports(self) -> dict[str, Any]:
        with self._lock:
            ports = self._backend.list_ports()
            hint = (
                "For DAW plugins on Windows, install free loopMIDI and select your loopback port."
                if sys.platform == "win32"
                else ""
            )
            return {
                "ok": True,
                "available": bool(self._backend.available),
                "virtual_ready": bool(self._backend.virtual_ready),
                "virtual_name": VIRTUAL_PORT_NAME,
                "ports": ports,
                "hint": hint,
                "error": self._backend.init_error,
            }

    def _send_note_on_now(
        self, port_id: str, channel: int, note: int, velocity: int, duration_ms: int
    ) -> bool:
        ch = _clamp(channel, 1, 16)
        n = _clamp(note, 0, 127)
        vel = _clamp(velocity, 1, 127)
        dur_s = max(0.05, min(10.0, duration_ms / 1000.0))
        key = (port_id, ch, n)

        with self._lock:
            # Release any already-sounding instance of the exact same note first
            old_timer = self._note_off_timers.pop(key, None)
            if old_timer is not None:
                old_timer.cancel()
                self._backend.send_raw(port_id, bytes([0x80 | (ch - 1), n, 0]))

            sent = self._backend.send_raw(port_id, bytes([0x90 | (ch - 1), n, vel]))
            if sent:
                timer = threading.Timer(dur_s, self._send_note_off_timer, args=(port_id, ch, n))
                timer.daemon = True
                self._note_off_timers[key] = timer
                timer.start()
            return sent

    def _send_note_off_timer(self, port_id: str, channel: int, note: int) -> None:
        key = (port_id, channel, note)
        with self._lock:
            self._note_off_timers.pop(key, None)
            self._backend.send_raw(port_id, bytes([0x80 | (channel - 1), note, 0]))

    def _prune_note_on_timers_locked(self) -> None:
        self._note_on_timers = [t for t in self._note_on_timers if t.is_alive()]

    def play_events(self, params: dict[str, Any]) -> dict[str, Any]:
        """
        Play one or more MIDI notes with optional per-note delay (strum / scale).

        params:
          port_id: str (default "virtual")
          channel: int (1..16, default 1)
          velocity: int (1..127, default 96)
          duration_ms: int (default 1100)
          notes: list[int]  OR  events: list[{note, delay_ms?, duration_ms?, velocity?}]
          stagger_ms: int (optional uniform stagger between notes in `notes`, default 0)
          release_previous: bool (optional; if True, cancels queued note-ons & releases held notes first)
        """
        if not self._backend.available:
            return {"ok": False, "error": self._backend.init_error or "MIDI output unavailable."}

        port_id = str(params.get("port_id") or VIRTUAL_PORT_ID)
        channel = _clamp(int(params.get("channel", 1)), 1, 16)
        default_vel = _clamp(int(params.get("velocity", 96)), 1, 127)
        default_dur = max(60, min(10000, int(params.get("duration_ms", 1100))))
        stagger_ms = max(0, min(2000, int(params.get("stagger_ms", 0))))
        release_prev = bool(params.get("release_previous", False))

        raw_events = params.get("events")
        events: list[dict[str, int]] = []
        if isinstance(raw_events, list) and raw_events:
            for item in raw_events:
                if not isinstance(item, dict) or "note" not in item:
                    continue
                events.append(
                    {
                        "note": _clamp(int(item["note"]), 0, 127),
                        "delay_ms": max(0, min(15000, int(item.get("delay_ms", 0)))),
                        "duration_ms": max(
                            60, min(10000, int(item.get("duration_ms", default_dur)))
                        ),
                        "velocity": _clamp(int(item.get("velocity", default_vel)), 1, 127),
                    }
                )
        else:
            raw_notes = params.get("notes") or []
            for idx, n in enumerate(raw_notes):
                events.append(
                    {
                        "note": _clamp(int(n), 0, 127),
                        "delay_ms": idx * stagger_ms,
                        "duration_ms": default_dur,
                        "velocity": default_vel,
                    }
                )

        if not events:
            return {"ok": False, "error": "No MIDI notes provided."}

        if release_prev:
            self._release_port_notes(port_id, channel)

        sent_count = 0
        for ev in events:
            delay_s = ev["delay_ms"] / 1000.0
            if delay_s <= 0.0:
                if self._send_note_on_now(
                    port_id, channel, ev["note"], ev["velocity"], ev["duration_ms"]
                ):
                    sent_count += 1
            else:
                timer = threading.Timer(
                    delay_s,
                    self._send_note_on_now,
                    args=(port_id, channel, ev["note"], ev["velocity"], ev["duration_ms"]),
                )
                timer.daemon = True
                with self._lock:
                    self._prune_note_on_timers_locked()
                    self._note_on_timers.append(timer)
                timer.start()
                sent_count += 1

        return {"ok": True, "sent": sent_count, "port_id": port_id, "channel": channel}

    def _release_port_notes(self, port_id: str, channel: int) -> None:
        with self._lock:
            for t in self._note_on_timers:
                t.cancel()
            self._note_on_timers.clear()
            to_release = [k for k in self._note_off_timers if k[0] == port_id and k[1] == channel]
            for k in to_release:
                timer = self._note_off_timers.pop(k, None)
                if timer is not None:
                    timer.cancel()
                self._backend.send_raw(k[0], bytes([0x80 | (k[1] - 1), k[2], 0]))

    def panic(self, port_id: str = "", channel: int = 0) -> dict[str, Any]:
        """Cancel all queued notes and transmit All Notes Off (CC 123) & All Sound Off (CC 120)."""
        with self._lock:
            for t in self._note_on_timers:
                t.cancel()
            self._note_on_timers.clear()

            for (p_id, ch, note), timer in list(self._note_off_timers.items()):
                timer.cancel()
                self._backend.send_raw(p_id, bytes([0x80 | (ch - 1), note, 0]))
            self._note_off_timers.clear()

            target_ports = [port_id] if port_id else [p["id"] for p in self._backend.list_ports()]
            channels = [_clamp(channel, 1, 16)] if channel else list(range(1, 17))
            for p_id in target_ports:
                for ch in channels:
                    status = 0xB0 | (ch - 1)
                    self._backend.send_raw(p_id, bytes([status, 123, 0]))  # All Notes Off
                    self._backend.send_raw(p_id, bytes([status, 120, 0]))  # All Sound Off

        return {"ok": True}

    def close(self) -> None:
        try:
            self.panic()
            self._backend.close()
        except Exception:
            pass


_GLOBAL_MANAGER: MidiOutManager | None = None
_GLOBAL_LOCK = threading.Lock()


def get_midi_out_manager() -> MidiOutManager:
    global _GLOBAL_MANAGER
    with _GLOBAL_LOCK:
        if _GLOBAL_MANAGER is None:
            _GLOBAL_MANAGER = MidiOutManager()
        return _GLOBAL_MANAGER


def midi_out_list_ports() -> dict[str, Any]:
    return get_midi_out_manager().list_ports()


def midi_out_play(params: dict[str, Any]) -> dict[str, Any]:
    return get_midi_out_manager().play_events(params or {})


def midi_out_panic(params: dict[str, Any] | None = None) -> dict[str, Any]:
    p = params or {}
    return get_midi_out_manager().panic(
        port_id=str(p.get("port_id") or ""),
        channel=int(p.get("channel") or 0),
    )
