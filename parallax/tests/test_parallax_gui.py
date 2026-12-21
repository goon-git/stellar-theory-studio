"""GUI logic tests: the window is built but mainloop() is never entered."""
from unittest import mock

import pytest

tk = pytest.importorskip("tkinter")

import parallax_engine as pe  # noqa: E402


@pytest.fixture
def app():
    import parallax_gui
    try:
        gui = parallax_gui.ParallaxVisualizerGUI()
    except tk.TclError as e:          # no display available
        pytest.skip(f"Tk unavailable: {e}")
    gui.withdraw()
    yield gui
    gui._on_close()


def drain(app):
    """Run whatever worker threads queued for the main thread."""
    while not app._ui_queue.empty():
        fn, args = app._ui_queue.get_nowait()
        fn(*args)


def test_audio_analysis_is_cached_per_file(app, synth_wav, fake_audio):
    with mock.patch.object(pe, "analyze_audio", return_value=fake_audio) as analyze:
        a = app._ensure_audio_data(str(synth_wav), 160.0)
        b = app._ensure_audio_data(str(synth_wav), 160.0)
        assert a is b
        assert analyze.call_count == 1
        app._ensure_audio_data(str(synth_wav), 120.0)      # different cutoff → re-analyze
        assert analyze.call_count == 2
    drain(app)
    assert "cached" in app._log_text.get("1.0", "end")


def test_config_reflects_controls(app):
    app._stride.set(48)
    app._beats_cycle.set(1.5)
    app._beats_scene.set(8)
    app._bass_sens.set(2.0)
    app._crt.set(False)
    app._hud.set(False)
    app._title_var.set("NIGHT DRIVE")
    cfg = app._config()
    assert (cfg.stride_pixels, cfg.beats_per_cycle, cfg.beats_per_scene) == (48, 1.5, 8)
    assert cfg.bass_sensitivity == 2.0 and not cfg.enable_crt and not cfg.show_hud
    assert cfg.track_title == "NIGHT DRIVE"
    args = app._cfg_args(cfg)
    assert args[args.index("--stride") + 1] == "48" and "--no-hud" in args


def test_render_requires_audio(app):
    app._audio_var.set("")
    app._start_render()
    assert not app._busy
    assert "Select an existing audio file" in app._log_text.get("1.0", "end")


def test_busy_state_disables_actions(app):
    app._set_busy(True, rendering=True)
    assert str(app._render_btn.cget("state")) == "disabled"
    assert str(app._cancel_btn.cget("state")) == "normal"
    app._set_busy(False)
    assert str(app._render_btn.cget("state")) == "normal"
    assert str(app._cancel_btn.cget("state")) == "disabled"


def test_start_render_passes_scene_metas(app, tmp_path, asset_dirs, synth_wav, fake_audio):
    scenes_dir, sprites_dir = asset_dirs
    app._audio_var.set(str(synth_wav))
    app._scenes_var.set(str(scenes_dir))
    app._sprite_var.set(str(sprites_dir / "character_run.png"))
    app._out_var.set(str(tmp_path / "out.mp4"))
    with mock.patch.object(pe, "analyze_audio", return_value=fake_audio), \
         mock.patch.object(pe, "run_export") as export:
        app._start_render()
        worker = app._worker
        assert worker is not None
        worker.join(timeout=10)
    drain(app)
    export.assert_called_once()
    metas = export.call_args.kwargs.get("metas")
    assert metas is not None and len(metas) == 4
