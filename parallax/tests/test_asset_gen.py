import numpy as np
import pytest
from PIL import Image

import parallax_asset_gen as ag


@pytest.mark.parametrize("name", list(ag.BIOMES))
def test_biome_layers_are_640x180_rgba(name):
    layers = ag.build_biome_layers(name)
    assert len(layers) == 4
    for img in layers:
        assert img.mode == "RGBA"
        assert img.size == (ag.LAYER_W, ag.LAYER_H)
    sky = np.asarray(layers[0])
    assert (sky[..., 3] == 255).all(), "sky layer must be fully opaque"
    for img in layers[1:]:
        alpha = np.asarray(img)[..., 3]
        assert set(np.unique(alpha)) <= {0, 255}, "pixel-art layers use binary alpha"
        assert (alpha == 0).any(), "parallax layers need transparent areas"


@pytest.mark.parametrize("name", list(ag.BIOMES))
def test_biome_layers_wrap_without_seam(name):
    """The seam (col 639 -> col 0) should differ no more than ordinary neighbour columns."""
    for img in ag.build_biome_layers(name)[1:]:
        arr = np.asarray(img).astype(int)
        col_diffs = np.abs(np.diff(arr, axis=1)).sum(axis=(0, 2))
        seam = np.abs(arr[:, 0] - arr[:, -1]).sum()
        assert seam <= col_diffs.max()


def test_periodic_horizon_is_exactly_periodic():
    harmonics = [(2, 18.0, 0.3), (5, 9.0, 1.1), (9, 4.0, 2.0)]
    h = ag.generate_periodic_horizon(640, 40, harmonics)
    assert h.shape == (640,) and h.dtype.kind == "i"
    # Evaluating over twice the width reproduces the same curve: periodic over `width`.
    h2 = ag.generate_periodic_horizon(1280, 40, [(2 * k, a, p) for k, a, p in harmonics])
    assert np.array_equal(h2[:640], h2[640:])
    # Seam step is no larger than the steepest interior step.
    assert abs(int(h[0]) - int(h[-1])) <= np.abs(np.diff(h)).max()


def test_periodic_horizon_clamps_and_rejects_fractional_harmonics():
    h = ag.generate_periodic_horizon(640, 40, [(1, 30.0, 0.0)], clamp_min=20, clamp_max=50)
    assert h.min() == 20 and h.max() == 50
    with pytest.raises(ValueError):
        ag.generate_periodic_horizon(640, 40, [(1.5, 3.0, 0.0)])


def test_bayer_gradient_uses_only_palette_colors_and_dithers():
    pal = [(0, 0, 0, 255), (255, 0, 0, 255), (0, 0, 255, 255)]
    img = ag.render_bayer_gradient(64, 48, pal)
    arr = np.asarray(img)
    assert img.size == (64, 48) and img.mode == "RGBA"
    colors = {tuple(c) for c in arr.reshape(-1, 4)}
    assert colors == set(pal)
    assert (arr[0] == pal[0]).all() and (arr[-1] == pal[-1]).all()
    mid_row = {tuple(c) for c in arr[12]}
    assert len(mid_row) == 2, "rows between stops should mix two colors"


def test_bayer_gradient_tiles_seamlessly_at_640():
    arr = np.asarray(ag.render_bayer_gradient(640, 20, [(0, 0, 0, 255), (255, 255, 255, 255)]))
    # A 4-periodic dither over a width divisible by 4 wraps cleanly.
    assert np.array_equal(np.roll(arr, 4, axis=1), arr)


def test_bayer_gradient_validation():
    with pytest.raises(ValueError):
        ag.render_bayer_gradient(8, 8, [])
    with pytest.raises(ValueError):
        ag.render_bayer_gradient(8, 8, [(0, 0, 0, 255)], y_start=5, y_end=5)


def test_compile_ascii_sprite_strip_dimensions_and_colors():
    pal = {"R": (255, 0, 0, 255), "G": (0, 255, 0, 255)}
    frames = [["R.", ".G"], ["GG", "R."]]
    img = ag.compile_ascii_sprite_strip(frames, pal)
    assert img.size == (4, 2) and img.mode == "RGBA"
    arr = np.asarray(img)
    assert tuple(arr[0, 0]) == pal["R"]
    assert arr[0, 1, 3] == 0
    assert tuple(arr[1, 1]) == pal["G"]
    assert tuple(arr[0, 2]) == pal["G"] and tuple(arr[1, 2]) == pal["R"]

    big = ag.compile_ascii_sprite_strip(frames, pal, scale=3)
    assert big.size == (12, 6)
    b = np.asarray(big)
    assert (b[0:3, 0:3] == pal["R"]).all()


@pytest.mark.parametrize("frames, match", [
    ([["RR", "R"]], "frame 0 row 1"),
    ([["RR", "RR"], ["RR"]], "frame 1"),
    ([["RX", "RR"]], "'X'"),
])
def test_compile_ascii_sprite_strip_rejects_malformed(frames, match):
    with pytest.raises(ValueError, match=match):
        ag.compile_ascii_sprite_strip(frames, {"R": (255, 0, 0, 255)})


def test_starter_sprites_are_six_square_frames():
    for frames, pal in ((ag._build_runner_frames(), ag.RUNNER_PALETTE),
                        (ag._build_cruiser_frames(), ag.CRUISER_PALETTE)):
        img = ag.compile_ascii_sprite_strip(frames, pal)
        assert img.size == (6 * ag.SPRITE_SIZE, ag.SPRITE_SIZE)
        assert np.asarray(img)[..., 3].any()


def test_generate_all_starter_assets(tmp_path):
    scenes, sprites = tmp_path / "scenes", tmp_path / "sprites"
    ag.generate_all_starter_assets(str(scenes), str(sprites))
    dirs = sorted(p.name for p in scenes.iterdir())
    assert dirs == list(ag.BIOMES)
    for d in scenes.iterdir():
        assert sorted(p.name for p in d.glob("*.png")) == sorted([*ag.LAYER_NAMES, ag.PREVIEW_NAME])
        with Image.open(d / ag.PREVIEW_NAME) as preview:
            assert preview.size == (ag.LAYER_W * 2, ag.LAYER_H * 2)
    assert {p.name for p in sprites.iterdir()} == {"character_run.png", "hover_cruiser.png"}


def test_generate_synth_track(tmp_path):
    import wave
    path = tmp_path / "t.wav"
    ag.generate_synth_track(str(path), bpm=120, duration=2.0, sr=22050)
    with wave.open(str(path)) as wf:
        assert wf.getnchannels() == 1 and wf.getframerate() == 22050
        assert wf.getnframes() == 44100


@pytest.mark.parametrize("total, lo, hi", [
    (640, 10, 26),
    (640, 30, 56),
    (640, 70, 130),
    (640, 120, 200),
    (640, 5, 16),
])
def test_partition_widths_invariant_across_seeds(total, lo, hi):
    for seed in range(100):
        ws = ag._partition_widths(np.random.default_rng(seed), total, lo, hi)
        assert sum(ws) == total
        assert all(lo <= w <= hi for w in ws), f"seed={seed}: {ws}"


def test_compile_ascii_sprite_strip_rejects_empty_rows():
    with pytest.raises(ValueError, match="empty rows"):
        ag.compile_ascii_sprite_strip([[""]], {})


def test_generate_synth_track_rejects_nonpositive_bpm(tmp_path):
    with pytest.raises(ValueError):
        ag.generate_synth_track(str(tmp_path / "x.wav"), bpm=0)
    with pytest.raises(ValueError):
        ag.generate_synth_track(str(tmp_path / "x.wav"), bpm=-10)
