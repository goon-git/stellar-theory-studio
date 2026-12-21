"""Unit and integration tests for Stellar Theory Studio (bridge, Phase 1 & 2 adapters, browser RPC)."""

from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent.parent
STUDIO_DIR = ROOT / "stellar_studio"
for _p in (str(ROOT), str(STUDIO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api.bridge import StudioBridge  # noqa: E402
from main import _make_browser_handler, UI_DIR  # noqa: E402


def test_environment_payload():
    bridge = StudioBridge()
    env = bridge.get_environment()
    assert env["app_version"]
    assert "<svg" in env["logo_svg"]
    assert env["theme"]["sky"] == "#7B98CE"
    assert env["theme"]["terracotta"] == "#D49488"
    for key in ("ffmpeg", "ffprobe", "lilypond", "soundfile", "librosa", "scipy"):
        assert key in env["checks"]
        assert isinstance(env["checks"][key]["ok"], bool)


def test_silent_buffer_adapter_end_to_end(tmp_path):
    sr = 44100
    t = np.linspace(0, 1.0, sr, endpoint=False)
    tone = (0.25 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    stereo = np.column_stack([tone, tone])
    wav_path = tmp_path / "loud_start.wav"
    sf.write(wav_path, stereo, sr, subtype="PCM_24")

    bridge = StudioBridge()
    res = bridge.run_silent_buffer(
        {
            "target_path": str(tmp_path),
            "mode": "folder",
            "buffer_ms": 500,
            "fade_ms": 10,
            "threshold_db": -60.0,
            "generate_mp3": True,
            "bitrate": "320k",
        }
    )
    assert res["ok"] is True
    state = bridge.runner.wait(res["job_id"], timeout=15.0)
    assert state is not None
    assert state.ok is True
    assert state.result["processed"] == 1
    assert state.result["errors"] == 0

    out_dir = Path(res["output_folder"])
    out_wav = out_dir / "loud_start.wav"
    out_mp3 = out_dir / "loud_start.mp3"
    assert out_wav.is_file()
    assert out_mp3.is_file()

    # Buffered WAV should be ~1.5s long (0.5s prepended silence + 1.0s audio) and stay PCM_24
    info = sf.info(out_wav)
    assert info.subtype == "PCM_24"
    assert abs(info.duration - 1.5) < 0.02

    events = bridge.get_job_events(0)
    assert any(e["kind"] == "done" for e in events)
    assert any("PROCESSING" in e["message"] for e in events if e["kind"] == "log")


def test_silent_buffer_validation():
    bridge = StudioBridge()
    res = bridge.run_silent_buffer({"target_path": "", "mode": "file"})
    assert res["ok"] is False
    assert "Select" in res["error"]

    res2 = bridge.run_silent_buffer({"target_path": "/nonexistent.wav", "mode": "file"})
    assert res2["ok"] is False


def test_sync_adapter_validation_and_helpers(tmp_path):
    bridge = StudioBridge()
    suggested = bridge.sync_suggest_output(str(tmp_path / "take1.mov"))
    assert suggested["ok"] is True
    assert suggested["output_path"].endswith("take1_synced.mp4")

    # Missing BPM when pre-roll > 0
    vid = tmp_path / "clip.mp4"
    aud = tmp_path / "master.wav"
    vid.write_bytes(b"fake")
    aud.write_bytes(b"fake")
    bad = bridge.run_sync(
        {
            "video_path": str(vid),
            "audio_path": str(aud),
            "pre_roll_bars": 2,
            "bpm": None,
        }
    )
    assert bad["ok"] is False
    assert "BPM is required" in bad["error"]

    # Overwriting input rejected
    bad2 = bridge.run_sync(
        {
            "video_path": str(vid),
            "audio_path": str(aud),
            "output_path": str(vid),
        }
    )
    assert bad2["ok"] is False
    assert "overwrite" in bad2["error"].lower()


def test_browser_rpc_handler_dispatches_api_and_static():
    bridge = StudioBridge()
    handler_cls = _make_browser_handler(bridge, UI_DIR)
    assert (UI_DIR / "index.html").is_file()
    assert "Stellar Theory Studio" in (UI_DIR / "index.html").read_text(encoding="utf-8")

    # Exercise do_POST directly without binding a TCP socket
    body = json.dumps({"args": []}).encode("utf-8")
    handler = handler_cls.__new__(handler_cls)
    handler.path = "/api/get_environment"
    handler.server = SimpleNamespace(server_address=("127.0.0.1", 8123))
    handler.headers = {
        "Content-Length": str(len(body)),
        "Content-Type": "application/json",
        "Host": "127.0.0.1:8123",
        "Origin": "http://127.0.0.1:8123",
    }
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    status_codes = []
    handler.send_response = lambda code, msg=None: status_codes.append(code)
    handler.send_header = lambda k, v: None
    handler.end_headers = lambda: None
    handler.send_error = lambda code, msg=None: status_codes.append(code)

    handler.do_POST()
    assert status_codes == [200]
    resp = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert resp["ok"] is True
    assert resp["result"]["theme"]["bg_dark"] == "#1E2025"

    # Unknown / private method returns 404
    handler2 = handler_cls.__new__(handler_cls)
    handler2.path = "/api/_push_event"
    handler2.server = handler.server
    handler2.headers = {**handler.headers, "Content-Length": "0"}
    handler2.rfile = io.BytesIO(b"")
    handler2.wfile = io.BytesIO()
    errors = []
    handler2.send_error = lambda code, msg=None: errors.append(code)
    handler2.do_POST()
    assert errors == [404]


# ── Phase 2 Adapter Tests ────────────────────────────────────────────────────


def _vlq(n: int) -> bytes:
    """Encode a non-negative integer as a MIDI variable-length quantity."""
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def _midi_track(events: list[tuple[int, bytes]]) -> bytes:
    body = bytearray()
    for delta, payload in events:
        body.extend(_vlq(delta))
        body.extend(payload)
    body.extend(_vlq(0) + b"\xFF\x2F\x00")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _write_minimal_midi(path: Path) -> None:
    """Write a valid Type 1 MIDI file with tempo, chord track, and melody track."""
    tpq = 480
    # Track 0: tempo 120 BPM (500000 us/quarter) + 4/4 time signature
    t0 = _midi_track(
        [
            (0, b"\xFF\x51\x03\x07\xA1\x20"),
            (0, b"\xFF\x58\x04\x04\x02\x18\x08"),
        ]
    )
    # Track 1: C major triad (C4, E4, G4) for 4 beats
    t1 = _midi_track(
        [
            (0, b"\xFF\x03\x06Chords"),
            (0, b"\x90\x3C\x50"),
            (0, b"\x90\x40\x50"),
            (0, b"\x90\x43\x50"),
            (tpq * 4, b"\x80\x3C\x00"),
            (0, b"\x80\x40\x00"),
            (0, b"\x80\x43\x00"),
        ]
    )
    # Track 2: Simple melody (E5, G5)
    t2 = _midi_track(
        [
            (0, b"\xFF\x03\x06Melody"),
            (0, b"\x91\x4C\x60"),
            (tpq * 2, b"\x81\x4C\x00"),
            (0, b"\x91\x4F\x60"),
            (tpq * 2, b"\x81\x4F\x00"),
        ]
    )
    header = b"MThd" + struct.pack(">IHHH", 6, 1, 3, tpq)
    path.write_bytes(header + t0 + t1 + t2)


def test_clip_generator_yaml_roundtrip_and_validation(tmp_path):
    bridge = StudioBridge()
    yaml_path = tmp_path / "clips.yaml"
    payload = {
        "default_effects": {"vintage": 0.4, "grain": 12},
        "clips": [
            {"label": "intro_hook", "start": "0:05", "end": "0:20", "hook": "Wait for the sax", "caption": "Live take"},
        ],
    }
    saved = bridge.clip_gen_save_yaml(str(yaml_path), payload)
    assert saved["ok"] is True
    assert yaml_path.is_file()

    loaded = bridge.clip_gen_load_clips(str(yaml_path))
    assert loaded["ok"] is True
    assert len(loaded["clips"]) == 1
    assert loaded["clips"][0]["label"] == "intro_hook"
    assert loaded["default_effects"]["vintage"] == 0.4

    # Captions YAML load
    cap_path = tmp_path / "captions.yaml"
    bridge.clip_gen_save_yaml(
        str(cap_path),
        {"style": {"hook_font_size": 52}, "captions": [{"hook": "New Hook", "caption": "New Cap"}]},
    )
    loaded_caps = bridge.clip_gen_load_captions(str(cap_path))
    assert loaded_caps["ok"] is True
    assert loaded_caps["captions"][0]["hook"] == "New Hook"
    assert loaded_caps["style"]["hook_font_size"] == 52

    # Validation rejects missing video / empty clips
    bad = bridge.run_clip_generator({"video_path": "", "clips": []})
    assert bad["ok"] is False


def test_clip_concatenator_validation(tmp_path):
    bridge = StudioBridge()
    c1 = tmp_path / "a.mp4"
    c2 = tmp_path / "b.mp4"
    c1.write_bytes(b"fake1")
    c2.write_bytes(b"fake2")

    # Fewer than 2 clips rejected
    bad1 = bridge.run_concat({"clips": [str(c1)], "output_path": str(tmp_path / "out.mp4")})
    assert bad1["ok"] is False
    assert "2" in bad1["error"]

    # Overwriting an input clip rejected
    bad2 = bridge.run_concat({"clips": [str(c1), str(c2)], "output_path": str(c1)})
    assert bad2["ok"] is False
    assert "overwrite" in bad2["error"].lower()


def test_midi_transcriber_adapter_generates_ly_file(tmp_path):
    bridge = StudioBridge()
    inst = bridge.midi_list_instruments()
    assert inst["ok"] is True
    keys = [item["key"] for item in inst["instruments"]]
    assert "c" in keys
    assert "tenor_sax" in keys

    midi_path = tmp_path / "mowzy_sketch.mid"
    _write_minimal_midi(midi_path)
    out_dir = tmp_path / "charts"

    res = bridge.run_midi_transcriber(
        {
            "midi_path": str(midi_path),
            "output_dir": str(out_dir),
            "title": "Mowzy Sketch",
            "composer": "Test Composer",
            "instrument": "tenor_sax",
            "compile_pdf": False,
            "keep_ly": True,
        }
    )
    assert res["ok"] is True
    state = bridge.runner.wait(res["job_id"], timeout=15.0)
    assert state is not None
    assert state.ok is True
    assert state.result["ly_path"]
    ly_file = Path(state.result["ly_path"])
    assert ly_file.is_file()
    ly_text = ly_file.read_text(encoding="utf-8")
    assert "Mowzy Sketch" in ly_text


def test_parallax_presets_and_preview_frame():
    bridge = StudioBridge()
    presets_res = bridge.parallax_get_presets()
    assert presets_res["ok"] is True
    assert len(presets_res["presets"]) >= 1

    # Render a real still preview frame from built-in parallax/scenes (no pygame/ffmpeg required)
    first_preset = presets_res["presets"][0]
    preview = bridge.parallax_preview_frame(
        {
            "scenes_dir": first_preset["scenes_dir"],
            "sprite_path": first_preset.get("sprite_path", ""),
            "track_title": "STELLAR THEORY",
            "preview_sec": 2.0,
            "enable_crt": True,
            "show_hud": True,
        }
    )
    assert preview["ok"] is True
    assert preview["data_url"].startswith("data:image/png;base64,")
    assert preview["scene_count"] >= 1

    # Export validation rejects missing audio
    bad = bridge.run_parallax_export({"audio_path": "", "scenes_dir": first_preset["scenes_dir"]})
    assert bad["ok"] is False


def test_catalog_csv_load_default_and_save_roundtrip(tmp_path):
    bridge = StudioBridge()
    loaded = bridge.catalog_load_csv(None)
    assert loaded["ok"] is True
    assert "Song Name" in loaded["text"] or "Song" in loaded["text"]

    target = tmp_path / "catalog_copy.csv"
    saved = bridge.catalog_save_csv(str(target), loaded["text"])
    assert saved["ok"] is True
    assert target.is_file()

    reloaded = bridge.catalog_load_csv(str(target))
    assert reloaded["ok"] is True
    assert reloaded["text"] == loaded["text"]


def test_st11_rough_mix_defaults_and_ab_auto_alignment(tmp_path):
    bridge = StudioBridge()
    defs = bridge.rough_mix_defaults()
    assert defs["ok"] is True
    assert isinstance(defs["plugins"], dict)

    # Create two rhythmic WAVs where Track A has a 0.50s count-in relative to Track B
    sr = 48000
    n = sr * 6
    t = np.arange(n, dtype=np.float64) / sr
    pulse = np.zeros(n, dtype=np.float32)
    for beat in range(1, 10):
        s0 = int(beat * 0.5 * sr)
        bl = min(int(0.08 * sr), n - s0)
        tb = np.arange(bl, dtype=np.float64) / sr
        pulse[s0 : s0 + bl] = (0.5 * np.sin(2 * np.pi * 180 * tb) * np.exp(-tb / 0.025)).astype(np.float32)

    pad = int(0.50 * sr)
    sig_a = np.concatenate([np.zeros(pad, dtype=np.float32), pulse[:-pad]])
    wav_a = tmp_path / "rough_a.wav"
    wav_b = tmp_path / "ref_b.wav"
    sf.write(wav_a, np.column_stack([sig_a, sig_a]), sr, subtype="PCM_16")
    sf.write(wav_b, np.column_stack([pulse, pulse]), sr, subtype="PCM_16")

    ab = bridge.rough_mix_load_ab(
        {"path_a": str(wav_a), "path_b": str(wav_b), "start_sec": 0.0, "duration_sec": 5.0, "auto_align": True}
    )
    assert ab["ok"] is True
    assert ab["has_b"] is True
    assert abs(ab["aligned_offset_sec"] - (-0.50)) < 0.05
    assert ab["audio_a_url"].startswith("data:audio/wav;base64,")
    assert ab["audio_b_url"].startswith("data:audio/wav;base64,")

    bad_blind = bridge.run_rough_mix_blind({"template_path": "", "source_path": ""})
    assert bad_blind["ok"] is False
    bad_cal = bridge.run_rough_mix_calibrate({"song_paths": []})
    assert bad_cal["ok"] is False


def test_st11_factory_template_sliders_and_custom_save(tmp_path):
    bridge = StudioBridge()
    loaded = bridge.rough_mix_load_template("")
    assert loaded["ok"] is True
    assert loaded["is_factory"] is True
    sliders = loaded["sliders"]
    bus_names = [b["bus_name"] for b in sliders["busses"]]
    assert "bass" in bus_names and "drums" in bus_names

    # Verify bundled factory template has zero personal machine paths
    raw_txt = Path(loaded["template_path"]).read_text(encoding="utf-8")
    assert "/Volumes/" not in raw_txt
    assert "/Users/" not in raw_txt

    # Tweak Bass mid boost & Drums level, save custom template + export presets into tmp_path
    mod_busses = []
    for b in sliders["busses"]:
        nb = dict(b)
        if nb["bus_name"] == "drums":
            nb["relative_ref_lufs_db"] = -2.5
            nb["presence_db"] = 0.5
        mod_busses.append(nb)

    save_json = tmp_path / "custom_live.json"
    saved = bridge.rough_mix_save_template(
        {
            "base_template_path": loaded["template_path"],
            "template_name": "Test Custom",
            "comp_engine": "clean",
            "warmth": "off",
            "daw": "all",
            "export_presets": True,
            "install_presets": False,
            "save_path": str(save_json),
            "busses": mod_busses,
        }
    )
    assert saved["ok"] is True
    assert save_json.is_file()
    assert Path(saved["blueprint_md_path"]).is_file()

    # Reload saved custom template and confirm edits persisted
    reloaded = bridge.rough_mix_load_template(str(save_json))
    assert reloaded["ok"] is True
    assert reloaded["is_factory"] is False
    drums_re = next(b for b in reloaded["sliders"]["busses"] if b["bus_name"] == "drums")
    assert drums_re["relative_ref_lufs_db"] == -2.5
    assert drums_re["presence_db"] == 0.5


def test_st11_plugin_scanner_and_stock_daw_fallback(tmp_path):
    bridge = StudioBridge()
    scan = bridge.rough_mix_scan_plugins()
    assert scan["ok"] is True
    # Every engine list always includes the zero-plugin Stock DAW fallback
    assert any(e["id"] == "stock_daw" for e in scan["engines"]["eq"])
    assert any(e["id"] == "clean" for e in scan["engines"]["comp"])
    assert any(e["id"] == "off" for e in scan["engines"]["warmth"])
    assert {"logic", "ableton", "reaper", "cubase", "studio_one", "fl_studio", "pro_tools"}.issubset(
        set(scan["stock_daws"].keys())
    )

    # Verify Stock DAW Blueprint translation (e.g. Ableton Live with zero 3rd-party plugins)
    loaded = bridge.rough_mix_load_template("")
    save_json = tmp_path / "ableton_stock.json"
    saved = bridge.rough_mix_save_template(
        {
            "base_template_path": loaded["template_path"],
            "template_name": "Ableton Stock Test",
            "eq_engine": "stock_daw",
            "comp_engine": "clean",
            "warmth": "off",
            "stock_daw": "ableton",
            "export_presets": False,
            "save_path": str(save_json),
            "busses": loaded["sliders"]["busses"],
        }
    )
    assert saved["ok"] is True
    bp_text = Path(saved["blueprint_md_path"]).read_text(encoding="utf-8")
    assert "Ableton Live" in bp_text
    assert "EQ Eight" in bp_text
    assert "Glue Compressor" in bp_text


def test_st03_midi_out_manager_and_bridge():
    import time
    from api.midi_out_api import MidiOutManager, VIRTUAL_PORT_ID

    class FakeMidiBackend:
        available = True
        virtual_ready = True
        init_error = None

        def __init__(self):
            self.sent = []

        def list_ports(self):
            return [
                {"id": VIRTUAL_PORT_ID, "name": "Virtual Port — Stellar Theory Studio", "kind": "virtual"},
                {"id": "dest:Outboard Synth", "name": "Outboard Synth", "kind": "hardware"},
            ]

        def send_raw(self, port_id, msg_bytes):
            self.sent.append((port_id, msg_bytes))
            return True

        def close(self):
            pass

    backend = FakeMidiBackend()
    mgr = MidiOutManager(backend=backend)

    ports = mgr.list_ports()
    assert ports["ok"] is True
    assert ports["available"] is True
    assert len(ports["ports"]) == 2

    # Play C major triad on channel 3 with short duration
    res = mgr.play_events(
        {
            "port_id": VIRTUAL_PORT_ID,
            "channel": 3,
            "velocity": 100,
            "notes": [60, 64, 67],
            "duration_ms": 80,
        }
    )
    assert res["ok"] is True
    assert res["sent"] == 3
    note_ons = [(p, m) for p, m in backend.sent if (m[0] & 0xF0) == 0x90]
    assert note_ons == [
        (VIRTUAL_PORT_ID, bytes([0x92, 60, 100])),
        (VIRTUAL_PORT_ID, bytes([0x92, 64, 100])),
        (VIRTUAL_PORT_ID, bytes([0x92, 67, 100])),
    ]

    # Wait briefly for Note-Off timers to fire cleanly
    time.sleep(0.16)
    note_offs = {(p, m[0], m[1]) for p, m in backend.sent if (m[0] & 0xF0) == 0x80}
    assert (VIRTUAL_PORT_ID, 0x82, 60) in note_offs
    assert (VIRTUAL_PORT_ID, 0x82, 64) in note_offs
    assert (VIRTUAL_PORT_ID, 0x82, 67) in note_offs

    # Verify Panic transmits CC 123 (All Notes Off) & CC 120 (All Sound Off)
    backend.sent.clear()
    mgr.panic(port_id="dest:Outboard Synth", channel=5)
    assert ("dest:Outboard Synth", bytes([0xB4, 123, 0])) in backend.sent
    assert ("dest:Outboard Synth", bytes([0xB4, 120, 0])) in backend.sent

    # Smoke-test live StudioBridge methods
    bridge = StudioBridge()
    live_ports = bridge.midi_out_list_ports()
    assert live_ports["ok"] is True
    assert isinstance(live_ports["ports"], list)
    assert bridge.midi_out_panic()["ok"] is True


def test_st03_winmm_midi_backend_abi_and_messages():
    import ctypes
    from api.midi_out_api import _MIDIOUTCAPSW, _WinMmMidiBackend, _pack_winmm_short_msg

    # Verify exact Microsoft WinMM MIDIOUTCAPSW size (84 bytes on 32-bit and 64-bit Windows)
    assert ctypes.sizeof(_MIDIOUTCAPSW) == 84
    assert _pack_winmm_short_msg(bytes([0x90, 60, 100])) == (0x90 | (60 << 8) | (100 << 16))

    class FakeWinMm:
        def __init__(self):
            self.devices = ["Microsoft GS Wavetable Synth", "loopMIDI Port"]
            self.sent = []
            self.closed = []

        def midiOutGetNumDevs(self):
            return len(self.devices)

        def midiOutGetDevCapsW(self, idx, caps_ptr, size):
            assert size == 84
            caps = caps_ptr._obj
            enc = self.devices[idx].encode("utf-16-le")
            for i in range(0, len(enc), 2):
                caps.szPname[i // 2] = int.from_bytes(enc[i : i + 2], "little")
            return 0

        def midiOutOpen(self, handle_ptr, idx, cb, inst, flags):
            handle_ptr._obj.value = 1000 + idx
            return 0

        def midiOutShortMsg(self, handle, dw_msg):
            self.sent.append((handle.value, dw_msg))
            return 0

        def midiOutClose(self, handle):
            self.closed.append(handle.value)
            return 0

    fake = FakeWinMm()
    win_backend = _WinMmMidiBackend(winmm_lib=fake)
    ports = win_backend.list_ports()
    assert [p["name"] for p in ports] == ["Microsoft GS Wavetable Synth", "loopMIDI Port"]

    assert win_backend.send_raw("dest:loopMIDI Port", bytes([0x92, 64, 96])) is True
    assert fake.sent == [(1001, 0x92 | (64 << 8) | (96 << 16))]

    win_backend.close()
    assert fake.closed == [1001]


def test_st12_audio_to_midi_bridge_combined_pipeline(tmp_path):
    import numpy as np
    import soundfile as sf

    bridge = StudioBridge()
    caps = bridge.a2m_capabilities()
    assert caps["ok"] is True
    assert any(b["id"] == "dsp" and b["available"] for b in caps["backends"])

    # Synthesize a quick 2-bar C -> G clip with steady kick pulses
    sr = 22050
    t = np.arange(int(4.0 * sr), dtype=np.float64) / sr
    y = np.zeros_like(t)
    # Bar 1 (0..2s): C major chord; Bar 2 (2..4s): G major chord
    for m in (48, 60, 64, 67):
        f = 440.0 * (2.0 ** ((m - 69) / 12.0))
        y[: int(2.0 * sr)] += 0.16 * np.sin(2 * np.pi * f * t[: int(2.0 * sr)])
    for m in (55, 59, 62, 67):
        f = 440.0 * (2.0 ** ((m - 69) / 12.0))
        y[int(2.0 * sr) :] += 0.16 * np.sin(2 * np.pi * f * t[int(2.0 * sr) :])
    wav = tmp_path / "mini_song.wav"
    sf.write(str(wav), np.column_stack([y, y]).astype(np.float32), sr, subtype="PCM_16")

    job = bridge.run_a2m_combined(
        {
            "input_path": str(wav),
            "output_dir": str(tmp_path / "out"),
            "engine": "dsp",
            "bpm": 120.0,
            "bass_preset": "bass4",
        }
    )
    assert job["ok"] is True
    state = bridge.runner.wait(job["job_id"], timeout=25.0)
    assert state is not None
    assert state.ok is True, state.error
    payload = state.result
    comb_path = Path(payload["combined_midi_path"])
    assert comb_path.is_file()
    raw = comb_path.read_bytes()
    assert raw[:4] == b"MThd"
    # Track 0 (tempo/markers) + Chords + Melody + Bass + Drums = 5 tracks
    _, fmt, ntracks, _ = struct.unpack(">IHHH", raw[4:14])
    assert fmt == 1 and ntracks == 5
    assert payload["chords"]["chord_count"] >= 2
    assert Path(payload["chords"]["midi_path"]).is_file()
    assert Path(payload["melody"]["midi_path"]).is_file()
    assert Path(payload["bass"]["midi_path"]).is_file()
    assert Path(payload["drums"]["midi_path"]).is_file()

    # Also test dedicated run_a2m_bass endpoint
    bass_job = bridge.run_a2m_bass({"input_path": str(wav), "range_preset": "bass4", "bpm": 120.0})
    assert bass_job["ok"] is True
    bstate = bridge.runner.wait(bass_job["job_id"], timeout=15.0)
    assert bstate is not None and bstate.ok is True
    assert Path(bstate.result["midi_path"]).is_file()
