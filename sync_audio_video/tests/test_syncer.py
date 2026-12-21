import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from syncer import AudioVideoSyncer  # noqa: E402

SR = 22050


def song(seconds=8.0, seed=1):
    """A synthetic 'master': random tone bursts, so it correlates sharply."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    y = np.zeros_like(t)
    for start in np.arange(0, seconds, 0.25):
        f = rng.uniform(120, 900)
        n = int(0.2 * SR)
        i = int(start * SR)
        seg = np.sin(2 * np.pi * f * t[:n]) * np.exp(-np.arange(n) / (0.05 * SR))
        y[i:i + n] += seg[: len(y) - i]
    return (0.4 * y / np.abs(y).max()).astype(np.float32)


def make_recording(tmp: Path, length, takes, master, name="rec.mp4"):
    """Video with noise audio and copies of `master` starting at each time in `takes`."""
    rng = np.random.default_rng(5)
    a = rng.normal(0, 0.02, int(length * SR)).astype(np.float32)
    for at in takes:
        i = int(at * SR)
        a[i:i + len(master)] += master
    wav = tmp / f"{name}.wav"
    sf.write(wav, a, SR)
    out = tmp / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=64x36:r=10:d={length}",
                    "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "pcm_s16le", "-shortest", str(out.with_suffix(".mov"))], check=True)
    return out.with_suffix(".mov")


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sync")
    master = song()
    master_wav = tmp / "master.wav"
    sf.write(master_wav, master, SR)
    long_rec = make_recording(tmp, 200, [131.3], master, "long")           # take deep into the file
    two = make_recording(tmp, 120, [20.0, 75.5], master, "two_takes")      # two identical takes
    short = make_recording(tmp, 14, [3.2], master, "short")
    return tmp, master_wav, long_rec, two, short


def run(tmp, video, master_wav, name, **kw):
    return AudioVideoSyncer().sync(str(video), str(master_wav), str(tmp / f"{name}.mp4"), **kw)


def test_parse_time():
    p = AudioVideoSyncer.parse_time
    assert p("14:50") == 890 and p("1:02:03") == 3723 and p("90.5") == 90.5
    for bad in ("", "1::2", "abc", "-5"):
        with pytest.raises(ValueError):
            p(bad)


def test_finds_take_deep_in_long_recording_without_hint(media):
    tmp, master_wav, long_rec, _, _ = media
    r = run(tmp, long_rec, master_wav, "long_nohint")
    assert -r.offset_sec == pytest.approx(131.3, abs=1e-3)       # past the old 300 s-cap logic
    assert r.confidence > 3 and not r.warnings
    assert r.final_duration == pytest.approx(8.0, abs=0.15)


def test_take_start_hint_finds_same_offset(media):
    tmp, master_wav, long_rec, _, _ = media
    r = run(tmp, long_rec, master_wav, "long_hint", take_start=122.0)
    assert -r.offset_sec == pytest.approx(131.3, abs=1e-3)
    assert not r.warnings


def test_hint_picks_the_requested_take(media):
    tmp, master_wav, _, two, _ = media
    assert -run(tmp, two, master_wav, "first", take_start=11.0).offset_sec == pytest.approx(20.0, abs=1e-3)
    assert -run(tmp, two, master_wav, "second", take_start=66.0).offset_sec == pytest.approx(75.5, abs=1e-3)


def test_identical_takes_without_hint_warn(media):
    tmp, master_wav, _, two, _ = media
    r = run(tmp, two, master_wav, "ambiguous")
    assert r.confidence < AudioVideoSyncer.LOW_CONFIDENCE
    assert any("take start" in w for w in r.warnings)


def test_hint_far_from_match_warns(media):
    tmp, master_wav, long_rec, _, _ = media
    r = run(tmp, long_rec, master_wav, "far", take_start=75.0)    # window 45-143 s still holds the take
    assert -r.offset_sec == pytest.approx(131.3, abs=1e-3)
    assert any("far from the hint" in w for w in r.warnings)


def test_short_clip_unchanged(media):
    tmp, master_wav, _, _, short = media
    r = run(tmp, short, master_wav, "short")
    assert -r.offset_sec == pytest.approx(3.2, abs=1e-3)
    out = tmp / "short.mp4"
    info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=pix_fmt,codec_type",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
    assert "yuv420p" in info and "audio" in info


# ── Takes: partial / split recordings ─────────────────────────────────
FPS_T = 10


def take_recording(tmp: Path, name, length, pieces, master):
    """Recording whose picture brightness encodes its own time (10 + whole seconds), with
    audio = noise plus master[song_a:song_b] placed at each recording time `at`."""
    rng = np.random.default_rng(11)
    a = rng.normal(0, 0.02, int(length * SR)).astype(np.float32)
    for at, sa, sb in pieces:
        seg = master[int(sa * SR):int(sb * SR)]
        i = int(at * SR)
        a[i:i + len(seg)] += seg
    wav = tmp / f"{name}.wav"
    sf.write(wav, a, SR)
    n = int(length * FPS_T)
    frames = np.zeros((n, 36, 64, 3), np.uint8)
    for k in range(n):
        frames[k] = 10 + (k // FPS_T) % 200
    out = tmp / f"{name}.mp4"
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "64x36",
                          "-r", str(FPS_T), "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast",
                          "-crf", "0", "-pix_fmt", "yuv444p", "-c:a", "aac", "-shortest", str(out)],
                         stdin=subprocess.PIPE)
    p.stdin.write(frames.tobytes())
    p.stdin.close()
    assert p.wait() == 0
    return out


def brightness(path, t):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    return float(np.frombuffer(raw, np.uint8).mean())


@pytest.fixture(scope="module")
def takes_media(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("takes")
    master = song(seconds=30.0, seed=4)
    master_wav = tmp / "master.wav"
    sf.write(master_wav, master, SR)
    split = take_recording(tmp, "split", 160, [(10, 0, 12), (100, 12, 30)], master)        # melody, then solo
    twice = take_recording(tmp, "twice", 180, [(40, 12, 30), (120, 12, 30)], master)       # two solo attempts
    return tmp, master_wav, split, twice


def test_match_take_places_each_part(takes_media):
    tmp, master_wav, split, _ = takes_media
    s = AudioVideoSyncer()
    a = s.match_take(str(split), str(master_wav), take_start=8.0)
    b = s.match_take(str(split), str(master_wav), take_start=98.0)
    assert a.offset == pytest.approx(-10.0, abs=0.01) and b.offset == pytest.approx(-88.0, abs=0.01)
    assert a.song_start == pytest.approx(0, abs=1) and a.song_end == pytest.approx(12, abs=1.5)
    assert b.song_start == pytest.approx(12, abs=1.5) and b.song_end == pytest.approx(30, abs=0.1)
    assert b.cut_in >= b.song_start - 1e-6                    # hint 2 s early -> cut at the footage


def test_hint_picks_the_right_attempt(takes_media):
    tmp, master_wav, _, twice = takes_media
    s = AudioVideoSyncer()
    assert s.match_take(str(twice), str(master_wav), take_start=118.0).offset == pytest.approx(12 - 120, abs=0.01)
    assert s.match_take(str(twice), str(master_wav), take_start=38.0).offset == pytest.approx(12 - 40, abs=0.01)


def test_hint_in_silence_steps_forward(takes_media):
    tmp, master_wav, split, _ = takes_media
    m = AudioVideoSyncer().match_take(str(split), str(master_wav), take_start=55.0)   # 45 s early, noise only
    assert m.offset == pytest.approx(-88.0, abs=0.01)


def test_stitched_clip_uses_each_take_and_black_gaps(takes_media):
    tmp, master_wav, split, _ = takes_media
    s = AudioVideoSyncer()
    out = tmp / "stitched.mp4"
    r = s.sync_takes([(str(split), 8.0), (str(split), 98.0)], str(master_wav), str(out))
    assert r.duration == pytest.approx(30.0, abs=0.05)
    assert [i for _, _, i in r.segments] == [0, 1]
    # song 5.5 s -> take 1, recording 15.5 s; song 20.5 s -> take 2, recording 108.5 s
    assert brightness(out, 5.5) == pytest.approx(10 + 15, abs=2)
    assert brightness(out, 20.5) == pytest.approx(10 + 108, abs=2)

    solo = tmp / "solo_only.mp4"
    r = s.sync_takes([(str(split), 98.0)], str(master_wav), str(solo))
    assert [i for _, _, i in r.segments] == [None, 0]       # black, then the solo
    assert brightness(solo, 5.0) < 3
    assert brightness(solo, 20.5) == pytest.approx(10 + 108, abs=2)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(solo)], capture_output=True, text=True).stdout)
    assert dur == pytest.approx(30.0, abs=0.15)


def test_plan_segments_latest_take_wins():
    from syncer import TakeMatch
    full = TakeMatch("a", 0, -10, 0, 100, 0, 9)
    solo = TakeMatch("b", 0, -300, 40, 60, 42, 9)
    segs = AudioVideoSyncer.plan_segments([full, solo], 100)
    assert segs == [(0.0, 42, 0), (42, 60, 1), (60, 100, 0)]


# ── Regression unit tests (no ffmpeg required) ────────────────────────────────

def test_format_time_rounding_rollover():
    ft = AudioVideoSyncer.format_time
    assert ft(59.9996) == "00:01:00.000"
    assert ft(3599.9996) == "01:00:00.000"
    assert ft(-3.5) == "00:00:00.000"
    assert ft(0.0) == "00:00:00.000"
    assert ft(61.25) == "00:01:01.250"


def test_parse_time_edge_cases():
    p = AudioVideoSyncer.parse_time
    for bad in ("1:-30", "0:-0.5", "nan", "inf", "-inf", "1:nan", "1:inf"):
        with pytest.raises(ValueError):
            p(bad)


def test_bars_to_seconds_validation():
    b2s = AudioVideoSyncer.bars_to_seconds
    assert b2s(2, 120, 4) == pytest.approx(4.0)
    assert b2s(0, 120, 4) == 0.0
    for args in ((-1, 120, 4), (2, 0, 4), (2, -100, 4), (2, 120, 0), (2, 120, -4),
                 (float("nan"), 120, 4), (2, float("inf"), 4)):
        with pytest.raises(ValueError):
            b2s(*args)


def test_validate_inputs_checks(tmp_path):
    from syncer import SyncError
    v = tmp_path / "v.mp4"
    a = tmp_path / "a.wav"
    v.write_bytes(b"")
    a.write_bytes(b"")
    s = AudioVideoSyncer()
    # Valid cases
    s._validate_inputs(str(v), str(a), 0.0, None, 4)
    s._validate_inputs(str(v), str(a), 2.0, 120.0, 4)
    # Invalid cases
    with pytest.raises(SyncError):
        s._validate_inputs(str(v), str(a), -1.0, 120.0, 4)
    with pytest.raises(SyncError):
        s._validate_inputs(str(v), str(a), 0.0, None, 0)
    with pytest.raises(SyncError):
        s._validate_inputs(str(v), str(a), 2.0, None, 4)
    with pytest.raises(SyncError):
        s._validate_inputs(str(v), str(a), 2.0, 0.0, 4)
    with pytest.raises(SyncError):
        s._validate_inputs(str(v), str(a), 0.0, -90.0, 4)


def test_sync_positive_offset_clamps_actual_pre_roll(tmp_path, monkeypatch):
    v = tmp_path / "v.mp4"
    a = tmp_path / "a.wav"
    v.write_bytes(b"")
    a.write_bytes(b"")

    s = AudioVideoSyncer()
    monkeypatch.setattr(s, "_convert_to_wav", lambda *args, **kw: None)
    monkeypatch.setattr(s, "_extract_audio", lambda *args, **kw: None)
    # 10s master, 8s video
    monkeypatch.setattr(s, "_load_wav", lambda p: (
        np.ones(10 * SR, np.float32) if "master" in p else np.ones(8 * SR, np.float32), SR
    ))
    monkeypatch.setattr(s, "_probe_duration", lambda p: 8.0)
    # Video starts 3s AFTER master begins (offset_sec = +3.0)
    monkeypatch.setattr(s, "_find_offset", lambda m, v_a, sr: (3.0, 10.0))
    rendered = {}
    monkeypatch.setattr(s, "_render", lambda *args, **kw: rendered.update(args=args))

    res = s.sync(str(v), str(a), str(tmp_path / "out.mp4"), pre_roll_bars=2, bpm=120)
    assert res.actual_pre_roll == 0.0
    assert res.master_start == pytest.approx(3.0)
    assert res.master_end == pytest.approx(10.0)
    assert res.final_duration == pytest.approx(7.0)
    assert res.warnings  # warns about pre-roll shortfall


def test_video_props_rotation_and_rate_fallback(monkeypatch):
    import json
    from syncer import SyncError

    payload = {
        "streams": [{
            "width": 1920,
            "height": 1080,
            "avg_frame_rate": "0/0",
            "r_frame_rate": "24000/1001",
            "side_data_list": [{"rotation": -90}],
        }]
    }

    class FakeProc:
        stdout = json.dumps(payload)
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: FakeProc())
    w, h, fps, txt = AudioVideoSyncer()._video_props("fake.mov")
    assert (w, h) == (1080, 1920)
    assert fps == pytest.approx(24000 / 1001)
    assert txt == "24000/1001"

    def boom(*a, **kw):
        raise subprocess.CalledProcessError(1, "ffprobe")

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(SyncError):
        AudioVideoSyncer()._video_props("fake.mov")


def test_logger_setup_handles_no_stdout_and_fallback(tmp_path, monkeypatch):
    import logging
    import logger as log_mod

    # Reset logger handlers cleanly for isolated test
    lgr = logging.getLogger(log_mod.LOGGER_NAME)
    orig_handlers = list(lgr.handlers)
    try:
        lgr.handlers.clear()
        monkeypatch.setattr(sys, "stdout", None)
        # Pass a path inside a file (unwritable directory) to force tempdir fallback
        blocker = tmp_path / "not_a_dir"
        blocker.write_text("x")
        bad_log = str(blocker / "sub" / "test.log")
        configured = log_mod.setup_logging(log_path=bad_log)
        stream_handlers = [
            h for h in configured.handlers
            if type(h) is logging.StreamHandler
        ]
        file_handlers = [
            h for h in configured.handlers
            if isinstance(h, logging.FileHandler)
        ]
        assert not stream_handlers
        assert len(file_handlers) == 1
        assert "sync_audio_video.log" in file_handlers[0].baseFilename
    finally:
        for h in list(lgr.handlers):
            if h not in orig_handlers:
                h.close()
                lgr.removeHandler(h)
        for h in orig_handlers:
            if h not in lgr.handlers:
                lgr.addHandler(h)
