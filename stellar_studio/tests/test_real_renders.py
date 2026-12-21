"""Regression tests that run each tool's main action for real, not just its input validation."""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
STUDIO_DIR = ROOT / "stellar_studio"
for _p in (str(ROOT), str(STUDIO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api.bridge import StudioBridge  # noqa: E402
from main import _make_browser_handler, UI_DIR  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")


def _ffmpeg(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return {
        "size": (video["width"], video["height"]),
        "audio": any(s["codec_type"] == "audio" for s in data["streams"]),
        "duration": float(data["format"]["duration"]),
    }


def _pixel(path: Path, x: int, y: int) -> tuple[int, ...]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(path), "-frames:v", "1",
         "-vf", f"crop=2:2:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout
    return tuple(raw[:3])


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> Path:
    """Two matching clips (left third red, middle green, right blue), a silent clip, and a logo."""
    d = tmp_path_factory.mktemp("media")
    stripes = "color=red:s=640x360:r=30:d=2,drawbox=x=213:w=214:color=lime:t=fill,drawbox=x=427:w=213:color=blue:t=fill"
    _ffmpeg("-f", "lavfi", "-i", stripes, "-f", "lavfi", "-i", "sine=d=2:r=48000",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", d / "a.mp4")
    shutil.copy(d / "a.mp4", d / "b.mp4")
    _ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x240:r=30:d=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", d / "silent.mp4")
    _ffmpeg("-f", "lavfi", "-i", "color=white:s=100x50", "-frames:v", "1", d / "logo.png")
    return d


def _finish(bridge: StudioBridge, res: dict):
    assert res["ok"] is True, res
    state = bridge.runner.wait(res["job_id"], timeout=120)
    assert state is not None and state.ok is True, state
    return state.result


def _clip_params(media: Path, out: Path, **extra) -> dict:
    """Mirrors the payload built in ui/tools/clip_generator.js."""
    return {
        "video_path": str(media / "a.mp4"),
        "output_dir": str(out),
        "vertical_mode": "crop",
        "crop_x": "center",
        "clips": [{"label": "hook", "start": "0:00", "end": "0:01", "hook": "", "caption": ""}],
        "effects": {},
        "style": {"logo_path": "", "logo_position": "bottom_right", "logo_opacity": 0.9,
                  "hook_font_size": 54, "caption_font_size": 38},
        **extra,
    }


@needs_ffmpeg
@pytest.mark.parametrize("mode,size", [
    ("crop", (1080, 1920)), ("fit", (1080, 1920)), ("blur_fill", (1080, 1920)), ("none", (640, 360)),
])
def test_clip_generator_renders_each_mode(media, tmp_path, mode, size):
    bridge = StudioBridge()
    params = _clip_params(media, tmp_path, vertical_mode=mode, effects={"vintage": 0.4, "vignette": 0.3, "grain": 10})
    params["clips"][0].update(hook="Wait: it's 100%", caption="Live take")
    params["style"]["logo_path"] = str(media / "logo.png")
    result = _finish(bridge, bridge.run_clip_generator(params))
    assert result["errors"] == 0
    info = _probe(Path(result["outputs"][0]))
    assert info["size"] == size
    assert info["audio"] is True
    assert abs(info["duration"] - 1.0) < 0.1


@needs_ffmpeg
def test_clip_generator_crop_focus_and_logo_reach_the_picture(media, tmp_path):
    dominant = {}
    for focus in ("left", "center", "right"):
        bridge = StudioBridge()
        result = _finish(bridge, bridge.run_clip_generator(_clip_params(media, tmp_path / focus, crop_x=focus)))
        px = _pixel(Path(result["outputs"][0]), 540, 960)
        dominant[focus] = px.index(max(px))
    assert dominant == {"left": 0, "center": 1, "right": 2}

    params = _clip_params(media, tmp_path / "logo")
    params["style"].update(logo_path=str(media / "logo.png"), logo_position="top_left", logo_opacity=1.0)
    bridge = StudioBridge()
    result = _finish(bridge, bridge.run_clip_generator(params))
    assert min(_pixel(Path(result["outputs"][0]), 140, 90)) > 200


def test_clip_generator_effect_strength_is_passed_through():
    from api.clip_gen_api import _engine_effects, _load_clip_gen_module

    cg = _load_clip_gen_module()
    for name, weak, strong in (("grain", 5, 50), ("vignette", 0.2, 0.9), ("vintage", 0.1, 0.9)):
        assert cg.build_effects_filters(_engine_effects({name: weak})) != cg.build_effects_filters(
            _engine_effects({name: strong})
        )


@needs_ffmpeg
def test_concatenator_lossless_reencode_and_forced(media, tmp_path):
    bridge = StudioBridge()
    same = [str(media / "a.mp4"), str(media / "b.mp4")]
    mixed = [str(media / "a.mp4"), str(media / "silent.mp4")]

    probe = bridge.concat_probe_clips(same)
    assert probe["ok"] and probe["uniform"] and probe["reasons"] == []
    assert probe["clips"][0]["width"] == 640
    probe = bridge.concat_probe_clips(mixed)
    assert probe["ok"] and not probe["uniform"]
    assert "resolution" in probe["reasons"] and "audio present" in probe["reasons"]
    assert bridge.concat_probe_clips(same[:1])["uniform"] is True

    for name, paths, force, mode in (
        ("same", same, False, "lossless"), ("mixed", mixed, False, "reencode"), ("forced", same, True, "reencode"),
    ):
        out = tmp_path / f"{name}.mp4"
        result = _finish(bridge, bridge.run_concat({"clips": paths, "output_path": str(out), "force_reencode": force}))
        assert result["mode"] == mode
        info = _probe(out)
        assert info["size"] == (640, 360) and info["audio"] and abs(info["duration"] - 4.0) < 0.2


def test_parallax_generate_button_creates_usable_scenes(tmp_path):
    bridge = StudioBridge()
    result = _finish(bridge, bridge.parallax_generate_assets({"base_dir": str(tmp_path)}))
    assert Path(result["sprite_path"]).is_file()
    preview = bridge.parallax_preview_frame({"scenes_dir": result["scenes_dir"], "sprite_path": result["sprite_path"]})
    assert preview["ok"] is True and preview["scene_count"] == 4


def test_requirements_cover_rough_mix():
    text = (STUDIO_DIR / "requirements.txt").read_text(encoding="utf-8")
    names = {re.split(r"[<>=]", line)[0].strip().lower() for line in text.splitlines()}
    assert {"pedalboard", "pyloudnorm"} <= names


_CATALOG_HARNESS = """
const fs = require("fs");
const [file, csv, edit] = process.argv.slice(1);
const marker = "window.StellarTools.CatalogTracker = { mount };";
const src = fs.readFileSync(file, "utf8").replace(marker, "window.api = { parseCatalogFromCSV, serializeCatalogToCSV };");
const window = {};
new Function("window", src)(window);
const p = window.api.parseCatalogFromCSV(csv);
new Function("p", edit)(p);
process.stdout.write(JSON.stringify({ stages: p.stages, csv: window.api.serializeCatalogToCSV(p.stages, p.songs, p.doc) }));
"""


def _catalog(csv: str, edit: str = "") -> dict:
    out = subprocess.run(
        ["node", "-e", _CATALOG_HARNESS, "--", str(UI_DIR / "tools" / "catalog_tracker.js"), csv, edit],
        check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout
    return json.loads(out)


_CATALOG = (
    "Song Name,Genre,Mix,Release Date,ISRC,Notes,Date Completed,Master\n"
    'Mowzy,lofi,Done,2027-02-01,US-ABC-27-00001,"call Dana, re: ""mix""",2026-11-02,wip\n'
    ",Lofi,Done,,,untitled idea row,,\n"
    "Clutch,Rock,N/A,,, padded ,,Completed,spare cell\n"
)


@needs_node
def test_catalog_save_without_edits_is_lossless():
    result = _catalog(_CATALOG)
    assert result["stages"] == ["Mix", "Master"]
    assert result["csv"].splitlines()[1:3] == _CATALOG.splitlines()[1:3]
    assert result["csv"] == _CATALOG
    example = (ROOT / "production_dashboard" / "Production Status - Example.csv").read_text(encoding="utf-8-sig")
    assert _catalog(example)["csv"].splitlines() == example.splitlines()


@needs_node
def test_catalog_edits_change_only_what_was_edited():
    rows = _catalog(_CATALOG, "p.songs[0].stages[1] = 'Completed';")["csv"].splitlines()
    assert rows[1] == _CATALOG.splitlines()[1].replace("wip", "Completed")
    assert rows[2:] == _CATALOG.splitlines()[2:]

    rows = _catalog(_CATALOG, "p.songs.splice(0, 1);")["csv"].splitlines()
    assert rows == [_CATALOG.splitlines()[0], *_CATALOG.splitlines()[2:]]

    edit = (
        "p.stages.push('Canvas'); p.songs.forEach((s) => s.stages.push('Not Started'));"
        "p.songs.push({ group: 2, name: 'New', genre: 'Jazz', inst: 'Sax', stages: ['Not Started', 'Not Started', 'Completed'] });"
    )
    rows = _catalog(_CATALOG, edit)["csv"].splitlines()
    assert rows[0] == _CATALOG.splitlines()[0] + ",Group,Lead Inst,Canvas"
    assert rows[1].startswith(_CATALOG.splitlines()[1]) and rows[1].endswith(",,,Not Started")
    assert rows[-1] == "New,Jazz,Not Started,,,,,Not Started,2,Sax,Completed"


def test_catalog_failed_save_keeps_the_original(tmp_path, monkeypatch):
    target = tmp_path / "catalog.csv"
    target.write_text("original", encoding="utf-8")

    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("api.catalog_api.os.replace", fail)
    assert StudioBridge().catalog_save_csv(str(target), "new")["ok"] is False
    assert target.read_text(encoding="utf-8") == "original"
    assert list(tmp_path.iterdir()) == [target]


def test_browser_mode_rejects_other_websites(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_browser_handler(StudioBridge(), UI_DIR))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    good = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"}

    def post(headers: dict, name: str) -> tuple[int, bool]:
        target = tmp_path / name
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/catalog_save_csv",
            data=json.dumps({"args": [str(target), "x"]}).encode(), headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, target.exists()
        except urllib.error.HTTPError as err:
            return err.code, target.exists()

    try:
        assert post(good, "ok.csv") == (200, True)
        assert post({**good, "Origin": "https://evil.example"}, "origin.csv") == (403, False)
        assert post({**good, "Origin": "null"}, "null.csv") == (403, False)
        assert post({**good, "Content-Type": "text/plain"}, "type.csv") == (403, False)
        assert post({**good, "Host": f"evil.example:{port}"}, "host.csv") == (403, False)
    finally:
        server.shutdown()
        server.server_close()


def test_recording_saver_writes_only_complete_files(tmp_path):
    bridge = StudioBridge()
    data = bytes(range(256)) * 50
    target = tmp_path / "rec.mp4"

    def send(expected: int) -> dict:
        save_id = bridge.recording_begin(str(target))["save_id"]
        for pos in range(0, len(data), 3000):
            assert bridge.recording_chunk(save_id, base64.b64encode(data[pos:pos + 3000]).decode())["ok"]
        return bridge.recording_finish(save_id, expected)

    assert send(len(data) + 1)["ok"] is False
    assert list(tmp_path.iterdir()) == []
    assert send(len(data))["ok"] is True
    assert target.read_bytes() == data

    save_id = bridge.recording_begin(str(tmp_path / "other.mp4"))["save_id"]
    bridge.recording_abort(save_id)
    assert bridge.recording_chunk(save_id, "AAAA")["ok"] is False
    assert list(tmp_path.iterdir()) == [target]
    assert bridge.recording_begin("")["ok"] is False


@pytest.mark.parametrize("script", sorted((UI_DIR / "tools").glob("*.js")), ids=lambda p: p.stem)
def test_tools_that_use_ctx_receive_it(script):
    src = script.read_text(encoding="utf-8")
    if re.search(r"\bctx\.(callApi|getEnv|subscribeEvents|appendConsole|setConsoleStatus)\b", src):
        assert re.search(r"function mount\(\s*\w+\s*,\s*ctx\s*\)", src), f"{script.name}: mount() must accept ctx"


# ── Phone video, cancelling and result messages ─────────────────────────────


def _near(pixel, colour) -> bool:
    return all(abs(a - b) <= 40 for a, b in zip(pixel, colour))


RED, BLUE = (255, 0, 0), (0, 0, 255)


def _phone_clip(path: Path, rotation: int) -> Path:
    """A portrait clip (red top, blue bottom) stored sideways plus a rotation tag, as phones do."""
    turn = {90: "transpose=clock", 270: "transpose=cclock"}[rotation]
    sideways = path.with_name(f"sideways_{path.name}")
    _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=360x320:r=30:d=1", "-f", "lavfi", "-i", "color=blue:s=360x320:r=30:d=1",
        "-f", "lavfi", "-i", "sine=440:r=48000:d=1", "-filter_complex", f"[0][1]vstack,{turn},format=yuv420p[v]",
        "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", sideways,
    )
    _ffmpeg("-display_rotation", rotation, "-i", sideways, "-c", "copy", path)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("rotation", [90, 270])
def test_clip_generator_keeps_phone_video_upright_and_uncropped(tmp_path, rotation):
    clip = _phone_clip(tmp_path / "phone.mov", rotation)
    bridge = StudioBridge()
    params = _clip_params(tmp_path, tmp_path / "out", video_path=str(clip))
    params["clips"] = [{"label": "a", "start": "0", "end": "0.8"}]
    out = Path(_finish(bridge, bridge.run_clip_generator(params))["outputs"][0])
    # A 9:16 source fills the 1080x1920 frame exactly, so the colours must still meet half way
    assert _near(_pixel(out, 540, 20), RED) and _near(_pixel(out, 540, 900), RED)
    assert _near(_pixel(out, 540, 1020), BLUE) and _near(_pixel(out, 540, 1900), BLUE)


@needs_ffmpeg
def test_concatenator_handles_mixed_phone_orientations(tmp_path):
    portrait = _phone_clip(tmp_path / "portrait.mov", 90)
    flipped = _phone_clip(tmp_path / "flipped.mov", 270)
    landscape = tmp_path / "sideways_portrait.mov"  # same stored pixels, no rotation tag
    bridge = StudioBridge()

    for other in (landscape, flipped):
        probe = bridge.concat_probe_clips([str(portrait), str(other)])
        assert probe["uniform"] is False and "phone orientation" in probe["reasons"]

    def join(name, *clips):
        res = bridge.run_concat({"clips": [str(c) for c in clips], "output_path": str(tmp_path / name)})
        result = _finish(bridge, res)
        return Path(result["output_path"]), result["mode"]

    out, mode = join("mixed.mp4", portrait, flipped)
    assert mode == "reencode"
    for t in (0.3, 1.6):  # both clips upright
        frame = tmp_path / f"frame{t}.png"
        _ffmpeg("-ss", t, "-i", out, "-frames:v", "1", frame)
        assert _near(_pixel(frame, 180, 20), RED) and _near(_pixel(frame, 180, 620), BLUE)

    out, mode = join("same.mov", portrait, portrait)
    assert mode == "lossless"
    assert _near(_pixel(out, 180, 20), RED) and _near(_pixel(out, 180, 620), BLUE)


def _cancel_when(bridge: StudioBridge, res: dict, ready) -> tuple[object, float]:
    """Cancel a running job as soon as `ready()` is true; return its state and the stop time."""
    assert res["ok"], res
    deadline = time.monotonic() + 60
    while not ready():
        assert bridge.runner.get_state(res["job_id"])["running"], bridge.runner.get_state(res["job_id"])
        assert time.monotonic() < deadline
        time.sleep(0.02)
    began = time.monotonic()
    assert bridge.cancel_job(res["job_id"])["ok"]
    state = bridge.runner.wait(res["job_id"], timeout=60)
    return state, time.monotonic() - began


@pytest.fixture(scope="module")
def long_take(tmp_path_factory):
    """A detailed 1080p minute: long enough that a render can be interrupted."""
    folder = tmp_path_factory.mktemp("long")
    video, audio = folder / "take.mp4", folder / "master.wav"
    _ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=60:c=pink:r=44100:a=0.3:seed=7", audio)
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=60", "-i", audio,
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", video,
    )
    return video, audio


@needs_ffmpeg
@pytest.mark.parametrize("tool", ["sync", "concat"])
def test_cancelling_a_render_keeps_the_previous_video(long_take, tmp_path, tool):
    video, audio = long_take
    out = tmp_path / "out.mp4"
    out.write_bytes(b"the previous export")
    partial = tmp_path / "out.partial.mp4"
    bridge = StudioBridge()
    if tool == "sync":
        res = bridge.run_sync({"video_path": str(video), "audio_path": str(audio), "output_path": str(out)})
    else:
        res = bridge.run_concat({"clips": [str(video)] * 2, "output_path": str(out), "force_reencode": True})

    state, seconds = _cancel_when(bridge, res, partial.exists)
    assert state.cancelled and not state.running
    assert seconds < 5
    assert out.read_bytes() == b"the previous export"
    assert not partial.exists()


@needs_ffmpeg
def test_cancelling_audio_to_midi_stops_before_writing_midi(long_take, tmp_path):
    _video, audio = long_take
    bridge = StudioBridge()
    res = bridge.run_a2m_chords({"input_path": str(audio), "output_path": str(tmp_path / "x.mid")})
    started = lambda: any(e["kind"] == "progress" for e in bridge.runner.get_events())  # noqa: E731
    state, _seconds = _cancel_when(bridge, res, started)
    assert state.cancelled
    assert not (tmp_path / "x.mid").exists()


@needs_ffmpeg
def test_cancelling_rough_mix_stops_before_writing_a_mix(tmp_path):
    song = tmp_path / "song"
    for bus in ("Bass", "Drums", "Guitar", "Keys"):
        (song / bus).mkdir(parents=True)
        _ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=20:r=48000:a=0.2", song / bus / f"{bus}.wav")
    bridge = StudioBridge()
    out = tmp_path / "mix"
    res = bridge.run_rough_mix_blind({"source_path": str(song), "output_dir": str(out)})
    mixing = lambda: any("[BLIND BASS]" in e["message"] for e in bridge.runner.get_events())  # noqa: E731
    state, _seconds = _cancel_when(bridge, res, mixing)
    assert state.cancelled
    assert not (out / "blind_rough_mix.wav").exists()


@pytest.mark.parametrize("script", sorted((UI_DIR / "tools").glob("*.js")), ids=lambda p: p.stem)
def test_tools_read_job_results_from_payload(script):
    """Job events carry results in `payload`; any other name silently shows zeros or '?'."""
    for block in re.findall(r"subscribeEvents\(\(ev\) => \{(.*?)\n    \}\);", script.read_text(encoding="utf-8"), re.S):
        assert not re.search(r"\bev\.(data|result)\b", block)


def test_rough_mix_plugins_always_run_on_one_thread():
    from api.rough_mix_api import _plugin_thread

    used = []
    callers = [
        threading.Thread(target=lambda: used.append(_plugin_thread.run(threading.get_ident))) for _ in range(3)
    ]
    for c in callers:
        c.start()
    for c in callers:
        c.join()
    assert len(used) == 3 and len(set(used)) == 1 and used[0] != threading.get_ident()
    with pytest.raises(InterruptedError):
        _plugin_thread.run(lambda: (_ for _ in ()).throw(InterruptedError("stop")))
