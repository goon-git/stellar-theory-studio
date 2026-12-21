import numpy as np
import pytest
from PIL import Image

import parallax_engine as pe


def plain_cfg(**kw):
    base = dict(enable_crt=False, enable_chroma=False, enable_screen_bump=False, show_hud=False)
    base.update(kw)
    return pe.VisualizerConfig(**base)


def test_config_output_size():
    cfg = pe.VisualizerConfig()
    assert (cfg.out_w, cfg.out_h) == (1920, 1080)


def test_parallax_ratios():
    assert pe.parallax_ratios(4) == [0.0, 0.25, 0.5, 1.0]
    assert pe.parallax_ratios(1) == [1.0]


def test_load_scenes_skips_preview_and_assigns_ratios(scenes):
    assert len(scenes) == 4
    for scene in scenes:
        assert [l["ratio"] for l in scene] == [0.0, 0.25, 0.5, 1.0]
        for layer in scene:
            assert layer["data"].shape == (180, 640, 4)
            assert layer["data"].dtype == np.uint8


def test_load_scenes_resizes_and_tiles_narrow_layers(tmp_path):
    scene = tmp_path / "s1"
    scene.mkdir()
    Image.new("RGBA", (50, 90), (255, 0, 0, 255)).save(scene / "a.png")   # -> 100x180 -> tiled
    Image.new("RGBA", (10, 10), (0, 0, 0, 255)).save(scene / "_preview_composite.png")
    (layers,) = pe.load_scenes(str(tmp_path), 320, 180)
    assert len(layers) == 1
    assert layers[0]["data"].shape[0] == 180
    assert layers[0]["data"].shape[1] >= 320


def test_load_scenes_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        pe.load_scenes(str(tmp_path / "missing"), 320, 180)
    with pytest.raises(ValueError):
        pe.load_scenes(str(tmp_path), 320, 180)


def test_load_sprite_strip(sprites, asset_dirs):
    assert len(sprites) == 6
    assert all(f.size == (24, 24) for f in sprites)
    scaled = pe.load_sprite_strip(str(asset_dirs[1] / "hover_cruiser.png"), num_frames=3, scale=2)
    assert len(scaled) == 3 and scaled[0].size == (96, 48)
    assert pe.load_sprite_strip(None) == []


def test_load_font_falls_back():
    font = pe.load_font("does-not-exist.ttf")
    assert font.getbbox("A")[2] > 0


def test_render_frame_returns_base_rgba(scenes, sprites, fake_audio):
    img = pe.render_frame(scenes[0], sprites, fake_audio, 1.0, pe.VisualizerConfig(), pe.load_font(None))
    assert img.mode == "RGBA" and img.size == (320, 180)


def test_render_frame_is_deterministic(scenes, sprites, fake_audio):
    cfg = pe.VisualizerConfig()
    font = pe.load_font(None)
    a = pe.render_frame(scenes[1], sprites, fake_audio, 3.37, cfg, font)
    b = pe.render_frame(scenes[1], sprites, fake_audio, 3.37, cfg, font)
    assert a.tobytes() == b.tobytes()


def test_layer_offset_wraps_by_integer_roll(scenes, fake_audio):
    """Advancing time by exactly one foreground loop returns the identical frame."""
    cfg = plain_cfg()
    font = pe.load_font(None)
    near_only = [scenes[0][3]]
    speed = pe.scroll_px_per_sec(fake_audio, cfg)     # 16 px/s at 120 BPM
    loop_t = 640 / speed
    a = pe.render_frame(near_only, [], fake_audio, 0.0, cfg, font)
    b = pe.render_frame(near_only, [], fake_audio, loop_t, cfg, font)
    assert a.tobytes() == b.tobytes()
    # One second later the layer has moved by exactly `speed` whole pixels.
    c = np.asarray(pe.render_frame(near_only, [], fake_audio, 1.0, cfg, font))
    expected = np.roll(scenes[0][3]["data"], -int(speed), axis=1)[:, :320]
    expected_img = Image.alpha_composite(Image.new("RGBA", (320, 180), (0, 0, 0, 255)),
                                         Image.fromarray(np.ascontiguousarray(expected)))
    assert np.array_equal(c, np.asarray(expected_img))


def test_sky_layer_never_scrolls(scenes, fake_audio):
    cfg = plain_cfg()
    font = pe.load_font(None)
    sky = [scenes[0][0]]
    a = pe.render_frame(sky, [], fake_audio, 0.0, cfg, font)
    b = pe.render_frame(sky, [], fake_audio, 7.3, cfg, font)
    assert a.tobytes() == b.tobytes()


def test_export_frame_has_uniform_6x6_blocks(scenes, sprites, fake_audio):
    cfg = plain_cfg(show_hud=True, enable_screen_bump=True)
    base = pe.render_frame(scenes[0], sprites, fake_audio, 2.0, cfg, pe.load_font(None))
    raw = pe.finalize_export_frame(base, cfg, None)
    arr = np.frombuffer(raw, dtype=np.uint8).reshape(cfg.out_h, cfg.out_w, 3)
    blocks = arr.reshape(cfg.base_h, 6, cfg.base_w, 6, 3)
    assert (blocks == blocks[:, :1, :, :1, :]).all(), "every 6x6 block must be a single color"
    base_rgb = np.asarray(base.convert("RGB"))
    assert np.array_equal(blocks[:, 0, :, 0, :], base_rgb), "no interpolated colors"


def test_chroma_shift_preserves_pixel_grid(scenes, fake_audio):
    cfg = plain_cfg(enable_chroma=True)
    base = pe.render_frame(scenes[0], [], fake_audio, 0.0, cfg, pe.load_font(None))
    arr = np.frombuffer(pe.finalize_export_frame(base, cfg, None, bass=1.0), np.uint8)
    blocks = arr.reshape(cfg.base_h, 6, cfg.base_w, 6, 3)
    assert (blocks == blocks[:, :1, :, :1, :]).all()
    plain = np.frombuffer(pe.finalize_export_frame(base, plain_cfg(), None), np.uint8)
    assert not np.array_equal(arr, plain), "strong bass hit splits the channels"
    quiet = np.frombuffer(pe.finalize_export_frame(base, cfg, None, bass=0.0), np.uint8)
    assert np.array_equal(quiet, plain), "no aberration between hits"


def test_crt_mask_shape_and_values():
    mask = pe.create_crt_mask(1920, 1080, 0.28, 0.15)
    assert mask.shape == (1080, 1920, 1) and mask.dtype == np.float32
    assert mask.max() <= 1.0 and mask.min() > 0.0
    assert mask[2, 960, 0] < mask[1, 960, 0], "every 3rd row is a darkened scanline"
    assert mask[541, 0, 0] < mask[541, 960, 0], "vignette darkens the edges"


def test_crt_applied_on_export(scenes, fake_audio):
    cfg = plain_cfg(enable_crt=True)
    base = pe.render_frame(scenes[0], [], fake_audio, 0.0, cfg, pe.load_font(None))
    mask = pe.create_crt_mask(cfg.out_w, cfg.out_h, 0.5, 0.0)
    arr = np.frombuffer(pe.finalize_export_frame(base, cfg, mask), np.uint8).reshape(1080, 1920, 3)
    assert arr[2].astype(int).sum() < arr[1].astype(int).sum()


@pytest.mark.parametrize("s, dur, expected", [
    (None, 90.0, (0.0, 90.0)),
    ("", 90.0, (0.0, 90.0)),
    ("0:00-0:02", 90.0, (0.0, 2.0)),
    ("10-20", 90.0, (10.0, 20.0)),
    ("1:05-1:30.5", 120.0, (65.0, 90.5)),
    ("0:30-9:00", 90.0, (30.0, 90.0)),
    ("1:00:00-1:00:10", 4000.0, (3600.0, 3610.0)),
])
def test_parse_slice_string(s, dur, expected):
    assert pe.parse_slice_string(s, dur) == pytest.approx(expected)


@pytest.mark.parametrize("s", ["abc", "10", "20-10", "5-5", "1:xx-2:00", "100-200", "1-2-3"])
def test_parse_slice_string_rejects(s):
    with pytest.raises(ValueError):
        pe.parse_slice_string(s, 90.0)


def test_beat_position_and_scene_index(fake_audio):
    cfg = pe.VisualizerConfig(beats_per_scene=4)
    assert pe.beat_position(0.0, fake_audio) == 0.0
    assert pe.beat_position(1.25, fake_audio) == pytest.approx(2.5)
    assert pe.scene_index_at(1.9, fake_audio, cfg, 4) == 0
    assert pe.scene_index_at(2.0, fake_audio, cfg, 4) == 1
    assert pe.scene_index_at(8.0, fake_audio, cfg, 4) == 0     # 16 beats -> wraps
    assert pe.scene_index_at(5.0, fake_audio, cfg, 1) == 0


def test_bass_intensity(fake_audio):
    assert pe.get_bass_intensity(0.51, fake_audio, 1.0) > 0.5
    assert pe.get_bass_intensity(0.3, fake_audio, 1.0) == 0.0
    empty = dict(fake_audio, bass_times=np.array([]), bass_norm=np.array([]))
    assert pe.get_bass_intensity(1.0, empty, 1.0) == 0.0


def test_analyze_audio_on_synth_track(synth_analysis):
    a = synth_analysis
    assert a["duration"] == pytest.approx(4.0, abs=0.01)
    assert 110 <= a["bpm"] <= 130
    assert len(a["beat_times"]) >= 4
    assert a["bass_norm"].min() >= 0.0 and a["bass_norm"].max() <= 1.0
    assert len(a["bass_norm"]) == len(a["bass_times"])
    assert a["bass_norm"].max() > 0.9


def test_analyze_audio_silent_track_falls_back(tmp_path):
    import wave
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x00\x00" * 22050 * 2)
    a = pe.analyze_audio(str(path))
    assert a["bpm"] == pe.FALLBACK_BPM
    assert len(a["beat_times"]) > 0
    assert np.all(a["bass_norm"] == 0.0)


def test_run_preview_with_mocked_pygame(monkeypatch, scenes, sprites, fake_audio):
    """Drives one loop iteration of the preview with pygame display/mixer mocked."""
    import types
    from unittest import mock

    pg = mock.MagicMock()
    pg.QUIT, pg.KEYDOWN, pg.K_ESCAPE, pg.K_q, pg.K_SPACE = 1, 2, 3, 4, 5
    pg.event.get.side_effect = [[], [types.SimpleNamespace(type=1)]]
    pg.mixer.music.get_busy.return_value = True
    pg.mixer.music.get_pos.return_value = 1500
    monkeypatch.setitem(__import__("sys").modules, "pygame", pg)

    pe.run_preview("song.wav", scenes, sprites, fake_audio, pe.VisualizerConfig())

    pg.mixer.music.play.assert_called_once_with(start=0.0)
    assert pg.display.flip.call_count >= 1
    pg.mixer.quit.assert_called_once()
    pg.display.quit.assert_called_once()


def test_analysis_round_trip(tmp_path, fake_audio):
    path = tmp_path / "a.npz"
    pe.save_analysis(fake_audio, str(path))
    loaded = pe.load_analysis(str(path))
    assert loaded["bpm"] == 120.0 and loaded["duration"] == 10.0
    for k in ("beat_times", "bass_norm", "bass_times"):
        assert np.array_equal(loaded[k], fake_audio[k])


def test_run_preview_stops_at_slice_end(monkeypatch, scenes, fake_audio):
    from unittest import mock

    pg = mock.MagicMock()
    pg.QUIT, pg.KEYDOWN = 1, 2
    pg.event.get.return_value = []
    pg.mixer.music.get_busy.return_value = True
    pg.mixer.music.get_pos.side_effect = [500, 1000, 1600, 2500]
    monkeypatch.setitem(__import__("sys").modules, "pygame", pg)

    pe.run_preview("song.wav", scenes, [], fake_audio, pe.VisualizerConfig(), start_sec=1.0, end_sec=2.5)

    pg.mixer.music.play.assert_called_once_with(start=1.0)
    assert pg.display.flip.call_count == 2      # t = 1.5, 2.0 rendered; t = 2.6 stops


def test_crt_mask_clamps_extreme_parameters():
    mask = pe.create_crt_mask(64, 48, darkness=1.5, vignette_strength=2.0)
    assert mask.min() >= 0.0 and mask.max() <= 1.0
    mask2 = pe.create_crt_mask(64, 48, darkness=-0.5, vignette_strength=-0.5)
    assert mask2.min() >= 0.0 and mask2.max() <= 1.0


def test_render_frame_oversized_sprite_does_not_crash(scenes, fake_audio):
    big_sprite = [Image.new("RGBA", (400, 240), (255, 0, 0, 255))]
    cfg = plain_cfg()
    img = pe.render_frame(scenes[0], big_sprite, fake_audio, 0.0, cfg, pe.load_font(None))
    assert img.size == (cfg.base_w, cfg.base_h)
    assert np.asarray(img)[0, 0, 0] == 255


def test_scene_meta_null_sprite_vs_omitted_sprite(tmp_path, fake_audio):
    import json
    s0 = tmp_path / "00_null"
    s1 = tmp_path / "01_inherit"
    for d in (s0, s1):
        d.mkdir()
        Image.new("RGBA", (320, 180), (10, 20, 30, 255)).save(d / "00_sky.png")
    (s0 / "scene.json").write_text(json.dumps({"sprite": None}))
    (s1 / "scene.json").write_text(json.dumps({"orbit": True}))
    metas = pe.load_scene_meta(str(tmp_path))
    assert metas[0].sprite_frames == []          # explicit null suppresses global sprite
    assert metas[1].sprite_frames is None        # omitted inherits global sprite

    scenes = pe.load_scenes(str(tmp_path), 320, 180)
    global_spr = [Image.new("RGBA", (24, 24), (255, 255, 0, 255))]
    cfg0 = plain_cfg(scene_schedule=[(0.0, 0)])
    cfg1 = plain_cfg(scene_schedule=[(0.0, 1)])
    f0 = np.asarray(pe.render_scene_at(scenes, global_spr, fake_audio, 0.0, cfg0, pe.load_font(None), metas))
    f1 = np.asarray(pe.render_scene_at(scenes, global_spr, fake_audio, 0.0, cfg1, pe.load_font(None), metas))
    assert not ((f0[..., 0] == 255) & (f0[..., 1] == 255)).any()
    assert ((f1[..., 0] == 255) & (f1[..., 1] == 255)).any()


def test_load_sprite_strip_validates_num_frames(tmp_path):
    p = tmp_path / "s.png"
    Image.new("RGBA", (48, 24), (255, 0, 0, 255)).save(p)
    with pytest.raises(ValueError):
        pe.load_sprite_strip(str(p), num_frames=0)
    with pytest.raises(ValueError):
        pe.load_sprite_strip(str(p), num_frames=-2)
    with pytest.raises(ValueError):
        pe.load_sprite_strip(str(p), num_frames=49)


def test_analyze_audio_empty_raises(tmp_path):
    import wave
    p = tmp_path / "empty.wav"
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"")
    with pytest.raises(ValueError, match="empty"):
        pe.analyze_audio(str(p))
