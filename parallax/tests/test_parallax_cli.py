import json
import shutil
import subprocess
from unittest import mock

import pytest

import parallax_cli as cli
import parallax_engine as pe


def test_gen_assets(tmp_path):
    scenes, sprites = tmp_path / "scenes", tmp_path / "sprites"
    assert cli.main(["--gen-assets", "--scenes", str(scenes), "--sprites-dir", str(sprites)]) == 0
    assert len([p for p in scenes.iterdir() if p.is_dir()]) == 4
    for d in scenes.iterdir():
        assert len(list(d.glob("*.png"))) == 5
    assert {p.name for p in sprites.iterdir()} == {"character_run.png", "hover_cruiser.png"}


def test_gen_test_audio(tmp_path):
    out = tmp_path / "fx" / "synth.wav"
    assert cli.main(["--gen-test-audio", str(out)]) == 0
    assert out.stat().st_size > 100_000


def test_config_from_args_maps_flags():
    args = cli.build_parser().parse_args([
        "--audio", "my_song.wav", "--stride", "32", "--beats-per-scene", "8",
        "--no-crt", "--no-chroma", "--no-bump", "--no-hud", "--fps", "30",
    ])
    cfg = cli.config_from_args(args)
    assert cfg.stride_pixels == 32 and cfg.beats_per_scene == 8 and cfg.fps == 30
    assert not (cfg.enable_crt or cfg.enable_chroma or cfg.enable_screen_bump or cfg.show_hud)
    assert cfg.track_title == "my song"


def test_missing_audio_is_a_usage_error():
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 2


def test_bad_slice_returns_error(tmp_path, asset_dirs, synth_wav, capsys):
    rc = cli.main(["--audio", str(synth_wav), "--scenes", str(asset_dirs[0]),
                   "--slice", "0:03-0:01", "--out", str(tmp_path / "x.mp4")])
    assert rc == 1
    assert "slice start" in capsys.readouterr().err


def test_export_popen_arguments(tmp_path, scenes, sprites, fake_audio):
    """ffmpeg is mocked: verify the command line and that frames reach stdin."""
    cfg = pe.VisualizerConfig(fps=4)
    proc = mock.MagicMock()
    proc.stderr.readline.return_value = b""
    proc.wait.return_value = 0
    proc.returncode = 0
    with mock.patch.object(pe.shutil, "which", return_value="/usr/bin/ffmpeg"), \
         mock.patch.object(pe.subprocess, "Popen", return_value=proc) as popen:
        pe.run_export("song.wav", scenes, sprites, fake_audio, cfg, str(tmp_path / "o.mp4"),
                      start_sec=1.0, end_sec=2.5)
    cmd = popen.call_args.args[0]
    assert cmd[0] == "/usr/bin/ffmpeg"
    i = cmd.index("-f")
    assert cmd[i:i + 4] == ["-f", "rawvideo", "-pix_fmt", "rgb24"]
    assert cmd[cmd.index("-s") + 1] == "1920x1080"
    assert cmd[cmd.index("-framerate") + 1] == "4"
    assert cmd[cmd.index("-ss") + 1] == "1.000" and cmd[cmd.index("-t") + 1] == "1.500"
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert "yuv420p" in cmd and cmd[-1].endswith("o.mp4")
    assert popen.call_args.kwargs["stdin"] == subprocess.PIPE
    assert proc.stdin.write.call_count == 6          # 1.5 s * 4 fps
    assert len(proc.stdin.write.call_args.args[0]) == 1920 * 1080 * 3


def test_export_broken_pipe_raises_runtime_error(tmp_path, scenes, fake_audio):
    proc = mock.MagicMock()
    proc.stdin.write.side_effect = BrokenPipeError
    proc.stderr.readline.side_effect = [b"Unknown encoder 'libx264'\n", b""]
    proc.returncode = 1
    with mock.patch.object(pe.shutil, "which", return_value="ffmpeg"), \
         mock.patch.object(pe.subprocess, "Popen", return_value=proc):
        with pytest.raises(RuntimeError, match="Unknown encoder"):
            pe.run_export("song.wav", scenes, [], fake_audio, pe.VisualizerConfig(),
                          str(tmp_path / "o.mp4"), end_sec=1.0)


def test_export_missing_ffmpeg(tmp_path, scenes, fake_audio):
    with mock.patch.object(pe.shutil, "which", return_value=None):
        with pytest.raises(RuntimeError, match="ffmpeg not found"):
            pe.run_export("song.wav", scenes, [], fake_audio, pe.VisualizerConfig(),
                          str(tmp_path / "o.mp4"))


def test_export_cancel_removes_output(tmp_path, scenes, fake_audio):
    out = tmp_path / "o.mp4"
    out.write_bytes(b"partial")
    proc = mock.MagicMock()
    proc.stderr.readline.return_value = b""
    calls = iter([False, False, True])
    with mock.patch.object(pe.shutil, "which", return_value="ffmpeg"), \
         mock.patch.object(pe.subprocess, "Popen", return_value=proc):
        pe.run_export("song.wav", scenes, [], fake_audio, pe.VisualizerConfig(), str(out),
                      end_sec=5.0, should_cancel=lambda: next(calls))
    assert proc.stdin.write.call_count == 2
    proc.kill.assert_called()
    assert not out.exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_end_to_end_one_second_render(tmp_path, asset_dirs, synth_wav):
    scenes, sprites = asset_dirs
    out = tmp_path / "e2e.mp4"
    rc = cli.main(["--audio", str(synth_wav), "--scenes", str(scenes),
                   "--sprite", str(sprites / "character_run.png"),
                   "--slice", "0:01-0:02", "--out", str(out)])
    assert rc == 0 and out.stat().st_size > 5_000
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)],
        capture_output=True, text=True, check=True,
    )
    streams = {s["codec_type"]: s for s in json.loads(probe.stdout)["streams"]}
    v = streams["video"]
    assert (v["width"], v["height"], v["codec_name"], v["pix_fmt"]) == (1920, 1080, "h264", "yuv420p")
    assert v["r_frame_rate"] == "24/1"
    assert int(v["nb_frames"]) == 24
    assert streams["audio"]["codec_name"] == "aac"


@pytest.mark.parametrize("extra_args", [
    ["--fps", "0"],
    ["--fps", "-5"],
    ["--scale", "0"],
    ["--beats-per-cycle", "0"],
    ["--sprite-frames", "0"],
    ["--scene-schedule", "badformat"],
    ["--scene-schedule", "abc:0"],
])
def test_cli_rejects_invalid_numeric_or_schedule_args(synth_wav, extra_args):
    with pytest.raises(SystemExit) as e:
        cli.main(["--audio", str(synth_wav), *extra_args])
    assert e.value.code == 2


def test_export_broken_pipe_with_zero_exit_succeeds(tmp_path, scenes, fake_audio):
    """Normal -shortest early exit closes stdin with rc=0 and must not raise."""
    proc = mock.MagicMock()
    proc.stdin.write.side_effect = BrokenPipeError
    proc.stderr.readline.return_value = b""
    proc.wait.return_value = 0
    proc.returncode = 0
    with mock.patch.object(pe.shutil, "which", return_value="ffmpeg"), \
         mock.patch.object(pe.subprocess, "Popen", return_value=proc):
        pe.run_export("song.wav", scenes, [], fake_audio, pe.VisualizerConfig(),
                      str(tmp_path / "o.mp4"), end_sec=1.0)
