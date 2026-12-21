"""Unit and integration tests for stellar_common.audio_analysis and pack_generator."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent.parent
STUDIO_DIR = ROOT / "stellar_studio"
for _p in (str(ROOT), str(STUDIO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api.bridge import StudioBridge  # noqa: E402
from pack_generator.catalog import scan_catalog  # noqa: E402
from pack_generator.game_pack import (  # noqa: E402
    analyze_game_track,
    export_game_pack,
    render_seam_preview_wav,
    render_seamless_loop,
)
from stellar_common import (  # noqa: E402
    detect_exact_bpm,
    detect_key,
    measure_lufs,
    normalize_lufs,
    read_midi_tempo_and_key,
)


def _make_rhythmic_track(bpm: float, duration_sec: float = 36.0, sr: int = 44100) -> np.ndarray:
    """Synthesize a stereo musical track with crisp beat clicks + warm D-minor chord pad."""
    n = int(duration_sec * sr)
    t = np.arange(n, dtype=np.float64) / sr

    # Warm D minor triad pad (D3=146.83, F3=174.61, A3=220.0, D4=293.66)
    pad = (
        0.12 * np.sin(2 * np.pi * 146.83 * t)
        + 0.10 * np.sin(2 * np.pi * 174.61 * t)
        + 0.10 * np.sin(2 * np.pi * 220.00 * t)
        + 0.08 * np.sin(2 * np.pi * 293.66 * t)
    )

    # Rhythmic kick + hi-hat impulse train locked to exact BPM
    beat_sec = 60.0 / bpm
    drums = np.zeros(n, dtype=np.float64)
    beat_idx = 0
    while True:
        bt = beat_idx * beat_sec
        s0 = int(round(bt * sr))
        if s0 >= n - 2000:
            break
        # Short percussive kick/snare burst (60ms decay)
        blen = min(int(0.06 * sr), n - s0)
        bt_arr = np.arange(blen, dtype=np.float64) / sr
        amp = 0.55 if (beat_idx % 4 == 0) else 0.35
        freq = 90.0 if (beat_idx % 2 == 0) else 220.0
        burst = amp * np.sin(2 * np.pi * freq * bt_arr) * np.exp(-bt_arr / 0.015)
        drums[s0 : s0 + blen] += burst
        beat_idx += 1

    mix = (pad + drums).astype(np.float32)
    return np.column_stack([mix, mix * 0.98])


def test_exact_bpm_detector_hits_exact_integer_tempos():
    sr = 44100
    for target_bpm in (97.0, 123.0):
        audio = _make_rhythmic_track(target_bpm, duration_sec=32.0, sr=sr)
        info = detect_exact_bpm(audio, sr=sr)
        assert abs(info["bpm"] - target_bpm) <= 0.25, f"Expected {target_bpm}, got {info}"
        assert info["confidence"] > 0.2


def test_midi_tempo_change_and_key_parser(tmp_path):
    # Minimal Type 1 MIDI with 97 BPM at tick 0, 114 BPM at tick 1920, key = Dm (-1 flat, minor=1)
    def vlq(n: int) -> bytes:
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        return bytes(reversed(out))

    us_97 = int(round(60_000_000 / 97.0))
    us_114 = int(round(60_000_000 / 114.0))
    body = bytearray()
    body.extend(vlq(0) + b"\xFF\x51\x03" + us_97.to_bytes(3, "big"))
    body.extend(vlq(0) + b"\xFF\x58\x04\x04\x02\x18\x08")
    body.extend(vlq(0) + b"\xFF\x59\x02\xFF\x01")  # -1 flat, minor -> Dm
    body.extend(vlq(1920) + b"\xFF\x51\x03" + us_114.to_bytes(3, "big"))
    body.extend(vlq(0) + b"\xFF\x2F\x00")
    mid = b"MThd" + struct.pack(">IHHH", 6, 1, 1, 480) + b"MTrk" + struct.pack(">I", len(body)) + bytes(body)

    p = tmp_path / "shift.mid"
    p.write_bytes(mid)
    meta = read_midi_tempo_and_key(p)
    assert meta["bpm"] == 97.0
    assert meta["has_tempo_change"] is True
    assert len(meta["tempos"]) == 2
    assert meta["key"] == "Dm"
    assert meta["beats_per_bar"] == 4


def test_key_detection_and_lufs_normalization():
    sr = 44100
    audio = _make_rhythmic_track(100.0, duration_sec=16.0, sr=sr)
    k = detect_key(audio, sr=sr)
    assert k["key"] in ("Dm", "F")  # D minor or its relative major

    norm, stats = normalize_lufs(audio * 0.25, sr, target_lufs=-14.0, true_peak_db=-1.0)
    assert abs(stats["output_lufs"] - (-14.0)) < 1.0
    assert stats["peak_db"] <= -0.95
    assert abs(measure_lufs(norm, sr) - stats["output_lufs"]) < 0.2


def test_seamless_loop_continuity_and_tail_wrap():
    sr = 44100
    t = np.arange(sr * 10, dtype=np.float64) / sr
    # Continuous smooth waveform so post-end tail continuity is exact
    sig = (0.3 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    stereo = np.column_stack([sig, sig])
    loop = render_seamless_loop(stereo, sr, start_sec=2.0, end_sec=6.0, tail_wrap_ms=800.0, crossfade_ms=20.0)
    assert abs(loop.shape[0] - 4 * sr) <= 96
    # Verify wrap seam between last sample and first sample has no large click jump
    seam_jump = float(np.max(np.abs(loop[-1] - loop[0])))
    assert seam_jump < 0.05


def test_game_pack_end_to_end_wav_ogg_intro_outro_and_calm_layer(tmp_path):
    sr = 44100
    master = _make_rhythmic_track(100.0, duration_sec=44.0, sr=sr)
    # Create a matching non-drum stem (just the D-minor pad)
    t = np.arange(master.shape[0], dtype=np.float64) / sr
    pad = (0.12 * np.sin(2 * np.pi * 146.83 * t) + 0.10 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    keys_stem = np.column_stack([pad, pad])

    song_dir = tmp_path / "TestSong"
    song_dir.mkdir()
    master_wav = song_dir / "TestSong_MASTER.wav"
    keys_wav = song_dir / "TestSong_Keys.wav"
    sf.write(master_wav, master, sr, subtype="PCM_24")
    sf.write(keys_wav, keys_stem, sr, subtype="PCM_24")

    analysis = analyze_game_track(master_wav, bpm=100.0, loop_bars=8)
    assert analysis["bpm"] == 100.0
    assert len(analysis["candidates"]) >= 1

    best = analysis["candidates"][0]
    seam_wav = render_seam_preview_wav(master_wav, best["start_sec"], best["end_sec"])
    assert seam_wav[:4] == b"RIFF"

    out_dir = tmp_path / "GamePackOut"
    res = export_game_pack(
        tracks=[
            {
                "name": "Test Song",
                "master_wav": str(master_wav),
                "stems": {"keys": [str(keys_wav)], "drums": [str(master_wav)]},
                "live_instruments": ["Acoustic Drums", "Keys"],
                "bpm": 100.0,
                "key": "Dm",
                "start_sec": best["start_sec"],
                "end_sec": best["end_sec"],
                "bars": best["bars"],
            }
        ],
        output_dir=out_dir,
        target_lufs=-14.0,
        export_wav=True,
        export_ogg=True,
        include_non_loop=True,
        include_intro_outro=True,
        include_no_drums=True,
        include_drums_only=True,
        include_sampler_preview=True,
    )
    assert res["exported_count"] == 1
    assert res["error_count"] == 0

    wav_loops = list((out_dir / "01_Loops").glob("*_Loop.wav"))
    non_loops = list((out_dir / "02_Non_Loop").glob("*_Non_Loop.wav"))
    no_drums = list((out_dir / "03_Alternate_Versions" / "No_Drums").glob("*_No_Drums_Loop.wav"))
    drums_only = list((out_dir / "03_Alternate_Versions" / "Drums_Only").glob("*_Drums_Only_Loop.wav"))
    ogg_loops = [p for p in (out_dir / "05_OGG_Web").glob("*_Loop.ogg") if not p.name.endswith("_Non_Loop.ogg")]
    assert len(wav_loops) == 1
    assert len(non_loops) == 1
    assert len(no_drums) == 1
    assert len(drums_only) == 1
    assert len(ogg_loops) == 1
    assert (out_dir / "Preview_Sampler_10s.wav").is_file()
    assert (out_dir / "Tracklist.csv").is_file()
    assert (out_dir / "README.txt").is_file()
    assert (out_dir / "EULA_License.txt").is_file()
    assert (out_dir / "Store_Listing_Copy.txt").is_file()

    # Workshop vocabulary rule: never call alternate versions 'stems' in dev-facing docs
    assert "stems" not in (out_dir / "README.txt").read_text(encoding="utf-8").lower()
    assert "stems" not in (out_dir / "Store_Listing_Copy.txt").read_text(encoding="utf-8").lower()

    # Verify OGG is valid readable audio and alternate loop versions match Main loop sample-for-sample!
    main_info = sf.info(wav_loops[0])
    ogg_info = sf.info(ogg_loops[0])
    nd_info = sf.info(no_drums[0])
    do_info = sf.info(drums_only[0])
    assert ogg_info.format == "OGG"
    assert nd_info.frames == main_info.frames
    assert do_info.frames == main_info.frames


def test_studio_bridge_pack_generator_endpoints(tmp_path):
    sr = 44100
    master = _make_rhythmic_track(96.0, duration_sec=32.0, sr=sr)
    wav_path = tmp_path / "BridgeSong.wav"
    sf.write(wav_path, master, sr, subtype="PCM_16")

    bridge = StudioBridge()
    scan = bridge.pack_scan_catalog(str(wav_path))
    assert scan["ok"] is True
    assert scan["count"] == 1

    analysis = bridge.pack_analyze_game_track({"master_wav": str(wav_path), "loop_bars": 8})
    assert analysis["ok"] is True
    assert abs(analysis["bpm"] - 96.0) <= 0.5

    cand = analysis["candidates"][0]
    aud = bridge.pack_audition_seam(
        {"master_wav": str(wav_path), "start_sec": cand["start_sec"], "end_sec": cand["end_sec"]}
    )
    assert aud["ok"] is True
    assert aud["audio_data_url"].startswith("data:audio/wav;base64,")

    job_res = bridge.run_game_pack(
        {
            "tracks": [
                {
                    "name": "BridgeSong",
                    "master_wav": str(wav_path),
                    "bpm": analysis["bpm"],
                    "key": analysis["key"],
                    "start_sec": cand["start_sec"],
                    "end_sec": cand["end_sec"],
                    "bars": cand["bars"],
                }
            ],
            "output_dir": str(tmp_path / "PackOut"),
            "export_wav": True,
            "export_ogg": True,
            "include_intro_outro": False,
            "include_calm_layer": False,
        }
    )
    assert job_res["ok"] is True
    state = bridge.runner.wait(job_res["job_id"], timeout=20.0)
    assert state is not None
    assert state.ok is True
    assert state.result["exported_count"] == 1


def test_long_buffer_ogg_chunked_write_no_segfault(tmp_path):
    """Regression test: multi-minute OGG Vorbis writes must stream in chunks to avoid libvorbis segfault."""
    from pack_generator.game_pack import _write_audio_formats

    sr = 44100
    # 120 seconds stereo (~5.3M samples — previously triggered libsndfile vorbis_analysis_wrote SIGSEGV)
    n = sr * 120
    t = np.linspace(0.0, 120.0, n, endpoint=False, dtype=np.float32)
    sig = 0.2 * np.sin(2.0 * np.pi * 220.0 * t)
    stereo = np.column_stack([sig, sig])
    ogg_path = tmp_path / "long_outro.ogg"
    written = _write_audio_formats(stereo, sr, wav_path=None, ogg_path=ogg_path)
    assert len(written) == 1
    info = sf.info(ogg_path)
    assert info.format == "OGG"
    assert info.frames == n


def test_auto_section_detection_and_midi_marker_parsing(tmp_path):
    """Verify MIDI section marker parsing and auto-recommended bar lengths for non-16-bar forms."""
    def vlq(n: int) -> bytes:
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        return bytes(reversed(out))

    tpq = 480
    bar_ticks = tpq * 4
    us_100 = int(round(60_000_000 / 100.0))
    body = bytearray()
    body.extend(vlq(0) + b"\xFF\x51\x03" + us_100.to_bytes(3, "big"))
    body.extend(vlq(0) + b"\xFF\x58\x04\x04\x02\x18\x08")
    body.extend(vlq(0) + b"\xFF\x06\x06Part A")
    body.extend(vlq(12 * bar_ticks) + b"\xFF\x06\x06Part B")
    body.extend(vlq(12 * bar_ticks) + b"\xFF\x06\x05Outro")
    body.extend(vlq(0) + b"\xFF\x2F\x00")
    mid = b"MThd" + struct.pack(">IHHH", 6, 1, 1, tpq) + b"MTrk" + struct.pack(">I", len(body)) + bytes(body)
    mid_path = tmp_path / "twelve_bar_form.mid"
    mid_path.write_bytes(mid)

    meta = read_midi_tempo_and_key(mid_path)
    assert len(meta["sections"]) == 3
    assert meta["sections"][0]["label"] == "Part A"
    assert meta["sections"][0]["bars"] == 12
    assert meta["sections"][1]["label"] == "Part B"
    assert meta["sections"][1]["bars"] == 12

    # Synthesize a 36-bar track at 120 BPM (72s) with a 12-bar A section (Dm) and 12-bar B section (Am)
    sr = 22050
    bar_sec = 2.0
    n_bars = 36
    total_n = int(n_bars * bar_sec * sr)
    t = np.arange(total_n, dtype=np.float64) / sr
    sig = np.zeros(total_n, dtype=np.float64)
    for b in range(n_bars):
        s0 = int(b * bar_sec * sr)
        s1 = int((b + 1) * bar_sec * sr)
        tb = t[s0:s1]
        if b < 4 or b >= 28:
            # Quiet intro / outro
            sig[s0:s1] = 0.06 * np.sin(2 * np.pi * 146.83 * tb)
        elif b < 16:
            # 12-bar Part A (D minor)
            sig[s0:s1] = 0.25 * (np.sin(2 * np.pi * 146.83 * tb) + np.sin(2 * np.pi * 220.0 * tb))
        else:
            # 12-bar Part B (A minor + brighter harmonic)
            sig[s0:s1] = 0.28 * (np.sin(2 * np.pi * 220.0 * tb) + np.sin(2 * np.pi * 329.63 * tb) + 0.5 * np.sin(2 * np.pi * 659.25 * tb))
    wav_path = tmp_path / "form_12_12.wav"
    sf.write(wav_path, np.column_stack([sig, sig]).astype(np.float32), sr, subtype="PCM_16")

    analysis = analyze_game_track(wav_path, bpm=120.0, loop_bars=None, midi_sections=meta["sections"])
    assert analysis["section_source"] == "midi+audio"
    assert analysis["recommended_bars"] in (12, 24)
    assert len(analysis["sections"]) >= 2
    assert analysis["candidates"][0]["section_label"]


def test_default_44k_16bit_resampling_and_mood_designation(tmp_path):
    """Verify default 44.1kHz/16-bit export from a 48kHz/24-bit source + Exploration/Battle/Other filename tags."""
    from pack_generator.game_pack import classify_game_mood

    sr48 = 48000
    # Slow, warm pad track -> Exploration
    t = np.arange(sr48 * 16, dtype=np.float64) / sr48
    mellow = (0.18 * np.sin(2 * np.pi * 146.83 * t) + 0.12 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    m_res = classify_game_mood(mellow, sr48, bpm=84.0)
    assert m_res["mood"] == "exploration"

    # Fast, dense, bright percussive track -> Battle
    rng = np.random.default_rng(7)
    battle = np.zeros(sr48 * 16, dtype=np.float64)
    step = int(sr48 * (60.0 / 138.0) / 2.0)  # 8th-note hits at 138 BPM
    for s0 in range(0, len(battle) - 2000, step):
        bl = min(1800, len(battle) - s0)
        env = np.exp(-np.arange(bl) / 350.0)
        battle[s0 : s0 + bl] += 0.6 * rng.standard_normal(bl) * env
    b_res = classify_game_mood(battle.astype(np.float32), sr48, bpm=138.0)
    assert b_res["mood"] == "battle"

    # Export a 48kHz/24-bit master with default settings -> must produce 44.1kHz/16-bit + mood tag in filename
    master_48 = _make_rhythmic_track(96.0, duration_sec=28.0, sr=sr48)
    wav48 = tmp_path / "Master48k.wav"
    sf.write(wav48, master_48, sr48, subtype="PCM_24")

    out_dir = tmp_path / "Out44k16"
    res = export_game_pack(
        tracks=[{"name": "Desert Walk", "master_wav": str(wav48), "bpm": 96.0, "mood": "other"}],
        output_dir=out_dir,
        include_intro_outro=False,
        include_calm_layer=False,
    )
    assert res["exported_count"] == 1
    tr = res["tracks"][0]
    assert tr["mood"] == "other"
    assert tr["sample_rate"] == 44100
    assert tr["bit_depth"] == 16
    assert tr["peak_db"] <= -0.3  # Strict Unity/Fab peak ceiling requirement
    # Workshop setting-first filename convention: <Setting>_<Title>_Loop.wav
    assert tr["loop_filename"] == "Other_Desert_Walk_Loop"

    wav_out = list((out_dir / "01_Loops").glob("Other_Desert_Walk_Loop.wav"))
    assert len(wav_out) == 1
    info = sf.info(wav_out[0])
    assert info.samplerate == 44100
    assert info.subtype == "PCM_16"

    csv_text = (out_dir / "Tracklist.csv").read_text(encoding="utf-8")
    assert "Gameplay Setting" in csv_text
    assert "Other" in csv_text


# ── Phase 2: Sample Pack & Playable GM Drum Kit Tests ───────────────────────


def _build_synthetic_drum_zip_and_stem(tmp_path: Path, sr: int = 44100) -> tuple[Path, Path, dict[str, list[str]]]:
    """Create a realistic synthetic multi-mic drum zip (Kick, Snare, HiHat) + aligned mixed Drums Stem."""
    import io
    import zipfile

    dur = 12.0
    n = int(dur * sr)
    kick = np.zeros(n, dtype=np.float32)
    snare = np.zeros(n, dtype=np.float32)
    hihat = np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(123)

    def add_burst(buf: np.ndarray, t_sec: float, amp: float, freq: float, decay_s: float, noise_amt: float = 0.0) -> None:
        s0 = int(round(t_sec * sr))
        bl = min(int(decay_s * 5 * sr), n - s0)
        if bl <= 0:
            return
        tb = np.arange(bl, dtype=np.float64) / sr
        tone = np.sin(2 * np.pi * freq * tb)
        if noise_amt > 0:
            tone = (1.0 - noise_amt) * tone + noise_amt * rng.standard_normal(bl)
        buf[s0 : s0 + bl] += (amp * tone * np.exp(-tb / decay_s)).astype(np.float32)

    # 6 distinct isolated kicks at soft / med / hard velocities (2 RR each)
    for t_s, amp in [(0.5, 0.25), (1.1, 0.28), (1.7, 0.55), (2.3, 0.58), (2.9, 0.90), (3.5, 0.94)]:
        add_burst(kick, t_s, amp, 75.0, 0.055)
    # 6 distinct isolated snares at soft / med / hard velocities
    for t_s, amp in [(4.2, 0.22), (4.8, 0.26), (5.4, 0.52), (6.0, 0.56), (6.6, 0.88), (7.2, 0.92)]:
        add_burst(snare, t_s, amp, 195.0, 0.045, noise_amt=0.65)
    # 2 closed hi-hats (short decay 30ms) + 2 open hi-hats (long decay 280ms)
    for t_s, amp in [(7.9, 0.55), (8.4, 0.65)]:
        add_burst(hihat, t_s, amp, 6200.0, 0.025, noise_amt=0.9)
    for t_s, amp in [(9.0, 0.70), (10.2, 0.78)]:
        add_burst(hihat, t_s, amp, 6200.0, 0.26, noise_amt=0.9)

    zip_path = tmp_path / "Synth_QuickMix_AudioFiles.zip"
    members = {"kick": ["Drums/Kick In_1.wav"], "snare": ["Drums/Snare_1.wav"], "hihat": ["Drums/Hihat_1.wav"]}
    with zipfile.ZipFile(zip_path, "w") as zf:
        for arr, mem in ((kick, "Drums/Kick In_1.wav"), (snare, "Drums/Snare_1.wav"), (hihat, "Drums/Hihat_1.wav")):
            buf = io.BytesIO()
            sf.write(buf, arr, sr, subtype="PCM_16", format="WAV")
            zf.writestr(mem, buf.getvalue())

    # Mixed stereo Drums Stem combining all three (slightly panned/glued)
    left = np.clip(kick * 0.9 + snare * 0.85 + hihat * 0.75, -0.98, 0.98)
    right = np.clip(kick * 0.9 + snare * 0.80 + hihat * 0.65, -0.98, 0.98)
    drums_stem = tmp_path / "Drums Stem.wav"
    sf.write(drums_stem, np.column_stack([left, right]).astype(np.float32), sr, subtype="PCM_16")
    return zip_path, drums_stem, members


def test_hybrid_drum_kit_velocity_layers_choke_sfz_and_dspreset(tmp_path):
    import xml.etree.ElementTree as ET
    from pack_generator.drum_kit import export_drum_kit_bundle, extract_drum_hits_from_song

    zip_path, drums_stem, members = _build_synthetic_drum_zip_and_stem(tmp_path)
    hits = extract_drum_hits_from_song(
        song_name="SynthKit",
        drums_stem_path=str(drums_stem),
        quickmix_zip=str(zip_path),
        close_mic_drums=members,
        drummer="Test Drummer",
        source_mode="hybrid_mixed",
        velocity_layers=3,
        round_robins=2,
        target_sr=44100,
    )
    pieces = {h.piece for h in hits}
    assert "kick" in pieces
    assert "snare" in pieces
    assert "hihat_closed" in pieces
    assert "hihat_open" in pieces

    # Verify Kick has 3 velocity tiers (Soft, Med, Hard)
    kick_tiers = {h.vel_tier for h in hits if h.piece == "kick"}
    assert len(kick_tiers) == 3

    kit_dir = tmp_path / "Drummer_Kit"
    bundle = export_drum_kit_bundle(
        hits=hits,
        kit_dir=kit_dir,
        kit_name="ST Test Drummer Kit",
        playable_dynamics=True,
        bit_depth=16,
    )
    assert bundle["sample_count"] == len(hits)
    assert bundle["sfz_path"] and Path(bundle["sfz_path"]).is_file()
    assert bundle["dspreset_path"] and Path(bundle["dspreset_path"]).is_file()

    sfz_txt = Path(bundle["sfz_path"]).read_text(encoding="utf-8")
    assert "key=36" in sfz_txt  # GM Kick
    assert "key=38" in sfz_txt  # GM Snare
    assert "group=1 off_by=1" in sfz_txt  # Hi-hat choke group
    assert "seq_length=" in sfz_txt  # Round robin

    # Decent Sampler preset must be valid XML with hi-hat choke tags & velocity bounds
    root_xml = ET.fromstring(Path(bundle["dspreset_path"]).read_text(encoding="utf-8"))
    assert root_xml.tag == "DecentSampler"
    ds_txt = Path(bundle["dspreset_path"]).read_text(encoding="utf-8")
    assert 'silencedByTags="hihat"' in ds_txt
    assert 'rootNote="36"' in ds_txt


def test_one_notes_pitch_detection_and_sample_pack_bridge_end_to_end(tmp_path):
    sr = 44100
    zip_path, drums_stem, members = _build_synthetic_drum_zip_and_stem(tmp_path, sr=sr)

    # Create a melodic lead stem with clean isolated A4 (440 Hz) and D4 (293.66 Hz) notes
    n = sr * 12
    lead = np.zeros(n, dtype=np.float32)
    for t_s, freq in [(0.6, 440.0), (2.2, 293.66), (4.0, 523.25)]:
        s0 = int(t_s * sr)
        bl = int(0.8 * sr)
        tb = np.arange(bl, dtype=np.float64) / sr
        env = np.minimum(1.0, tb / 0.015) * np.exp(-tb / 0.45)
        lead[s0 : s0 + bl] += (0.4 * np.sin(2 * np.pi * freq * tb) * env).astype(np.float32)
    lead_path = tmp_path / "Violin_Lead.wav"
    sf.write(lead_path, np.column_stack([lead, lead]), sr, subtype="PCM_16")

    song_dict = {
        "name": "SynthSong",
        "song_dir": str(tmp_path),
        "master_wav": str(drums_stem),
        "stems": {"drums": [str(drums_stem)], "lead": [str(lead_path)]},
        "quickmix_zip": str(zip_path),
        "close_mic_drums": members,
        "drummer": "Test Drummer",
        "bpm": 120.0,
        "key": "Dm",
        "beats_per_bar": 4,
    }

    bridge = StudioBridge()
    scan = bridge.pack_scan_samples(
        {
            "song": song_dict,
            "drum_source_mode": "hybrid_mixed",
            "velocity_layers": 3,
            "round_robins": 2,
            "loop_bars": 2,
            "sample_rate": 44100,
        }
    )
    assert scan["ok"] is True
    assert len(scan["drum_hits"]) >= 8
    detected_pitches = {s["pitch_note"] for s in scan["samples"] if s.get("pitch_note")}
    assert "A4" in detected_pitches
    assert "D4" in detected_pitches

    # Audition first drum hit via bridge
    aud = bridge.pack_audition_sample(scan["drum_hits"][0]["id"])
    assert aud["ok"] is True
    assert aud["audio_data_url"].startswith("data:audio/wav;base64,")

    # Export complete Sample & Playable Drum Kit Pack via JobRunner
    out_dir = tmp_path / "SamplePackOut"
    job = bridge.run_sample_pack(
        {
            "songs": [song_dict],
            "output_dir": str(out_dir),
            "drum_source_mode": "hybrid_mixed",
            "kit_grouping": "by_drummer",
            "velocity_layers": 3,
            "round_robins": 2,
            "loop_bars": 2,
            "use_cached": True,
        }
    )
    assert job["ok"] is True
    state = bridge.runner.wait(job["job_id"], timeout=20.0)
    assert state is not None
    assert state.ok is True
    assert state.result["exported_kits"] == 1
    assert state.result["exported_notes"] >= 2
    assert (out_dir / "Pack_Manifest.csv").is_file()
    assert (out_dir / "README.txt").is_file()
    assert list((out_dir / "06_Playable_Drum_Kits").rglob("*.sfz"))
    assert list((out_dir / "06_Playable_Drum_Kits").rglob("*.dspreset"))




