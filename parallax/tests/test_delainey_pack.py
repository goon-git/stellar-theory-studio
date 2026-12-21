"""Delainey scene pack, scene schedule / transitions / per-scene meta, and the orbit overlay."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import parallax_cli as cli
import parallax_engine as pe

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packs"))
import delainey_pack as dp  # noqa: E402
from parallax_orbits import OrbitOverlay, disc_sprite  # noqa: E402


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    root = tmp_path_factory.mktemp("delainey")
    cover = root / "cover.jpg"
    Image.new("RGB", (300, 300), (60, 70, 80)).save(cover)
    return dp.build_pack(root, cover)


# ── Pack ──────────────────────────────────────────────────────────────
def test_pack_layers_are_640x180_and_wrap(pack):
    for name, _, _ in dp.SCENES[1:]:
        for f in ("00_sky.png", "01_far.png", "02_mid.png", "03_near.png"):
            im = Image.open(pack / name / f)
            assert im.size == (640, 180) and im.mode == "RGBA"
        # ground/near layer is opaque across the seam at the sprite's feet
        near = np.asarray(Image.open(pack / name / "03_near.png"))
        assert near[170, 0, 3] == 255 and near[170, 639, 3] == 255


def test_terraces_wrap_seamlessly():
    h = dp.terraces(np.random.default_rng(1), 60, 20, 6)
    assert abs(int(h[0]) - int(h[-1])) <= 3                     # slope limit holds across the seam
    assert np.all(np.abs(np.diff(h)) <= 3)


def test_pack_sprites_and_meta(pack):
    sprites = pack.parent / "sprites"
    assert Image.open(sprites / "wanderer.png").size == (144, 24)
    assert Image.open(sprites / "canoe.png").size == (240, 24)
    meta = json.loads((pack / "02_river_run" / "scene.json").read_text())
    assert meta["sprite"] == "_sprite.png" and meta["orbit"] is True
    cover = json.loads((pack / "00_cover" / "scene.json").read_text())
    assert cover == {"orbit": False, "hud": False, "sprite": None}


def test_cover_card_is_static(pack):
    cfg = pe.VisualizerConfig()
    scenes = pe.load_scenes(str(pack), cfg.base_w, cfg.base_h)
    assert [l["ratio"] for l in scenes[0]] == [0.0, 1.0]
    assert np.asarray(Image.open(pack / "00_cover" / "01_still.png"))[..., 3].max() == 0


# ── Engine: meta, schedule, transitions, hook ─────────────────────────
def test_load_scene_meta_matches_scene_order(pack):
    metas = pe.load_scene_meta(str(pack))
    assert len(metas) == len(dp.SCENES)
    assert metas[0].sprite_frames == [] and not metas[0].orbit and not metas[0].hud
    assert len(metas[2].sprite_frames) == 6 and metas[2].sprite_frames[0].size == (40, 24)


def test_scene_schedule_and_fallback(fake_audio):
    cfg = pe.VisualizerConfig(scene_schedule=[(0.0, 0), (2.0, 3), (5.0, 1)])
    assert [pe.scene_index_at(t, fake_audio, cfg, 4) for t in (0, 1.9, 2.0, 4.9, 6)] == [0, 0, 3, 3, 1]
    assert pe.next_scene_change(1.0, fake_audio, cfg, 4) == (2.0, 3)
    assert pe.next_scene_change(6.0, fake_audio, cfg, 4) is None
    plain = pe.VisualizerConfig(beats_per_scene=4)                 # 120 BPM: 2 s per scene
    assert pe.scene_index_at(2.1, fake_audio, plain, 3) == 1
    assert pe.next_scene_change(2.1, fake_audio, plain, 3) == pytest.approx((4.0, 2))


def test_time_of_beat_inverts_beat_position(fake_audio):
    for b in (-1.5, 0.0, 3.25, 19.0, 25.0):
        assert pe.beat_position(pe.time_of_beat(b, fake_audio), fake_audio) == pytest.approx(b)


def test_dither_mix_endpoints_and_fraction():
    a = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    b = Image.new("RGBA", (16, 16), (0, 0, 255, 255))
    assert pe.dither_mix(a, b, 0.0) is a and pe.dither_mix(a, b, 1.0) is b
    mid = np.asarray(pe.dither_mix(a, b, 0.5))
    assert (mid[..., 2] == 255).mean() == pytest.approx(0.5)


def test_transition_blends_into_next_scene(scenes, fake_audio):
    cfg = pe.VisualizerConfig(scene_schedule=[(0.0, 0), (4.0, 1)], transition_beats=2, show_hud=False,
                              enable_screen_bump=False)
    font = pe.load_font(None)
    before = np.asarray(pe.render_scene_at(scenes, [], fake_audio, 2.5, cfg, font))
    during = np.asarray(pe.render_scene_at(scenes, [], fake_audio, 3.5, cfg, font))
    a = np.asarray(pe.render_frame(scenes[0], [], fake_audio, 3.5, cfg, font))
    b = np.asarray(pe.render_frame(scenes[1], [], fake_audio, 3.5, cfg, font))
    assert np.array_equal(before, np.asarray(pe.render_frame(scenes[0], [], fake_audio, 2.5, cfg, font)))
    same_a = (during == a).all(-1)
    same_b = (during == b).all(-1)
    assert (same_a | same_b).all() and same_b.mean() > 0.4          # ~50% dissolved, pixel-exact


def test_per_scene_sprite_overrides_global(pack, fake_audio):
    cfg = pe.VisualizerConfig(scene_schedule=[(0.0, 2)], show_hud=False, enable_screen_bump=False)
    scenes = pe.load_scenes(str(pack), cfg.base_w, cfg.base_h)
    metas = pe.load_scene_meta(str(pack))
    font = pe.load_font(None)
    with_meta = np.asarray(pe.render_scene_at(scenes, [], fake_audio, 1.0, cfg, font, metas))
    without = np.asarray(pe.render_scene_at(scenes, [], fake_audio, 1.0, cfg, font))
    assert not np.array_equal(with_meta, without)                  # the canoe was drawn


def test_after_sky_hook_runs_between_sky_and_far(scenes, fake_audio):
    cfg = pe.VisualizerConfig(show_hud=False, enable_screen_bump=False)
    font = pe.load_font(None)
    seen = []

    def hook(canvas, t):
        seen.append(t)
        canvas.paste((255, 0, 255, 255), (0, 0, 320, 180))       # paint everything magenta

    img = np.asarray(pe.render_frame(scenes[0], [], fake_audio, 1.0, cfg, font, after_sky=hook))
    assert seen == [1.0]
    magenta = (img[..., 0] == 255) & (img[..., 1] == 0) & (img[..., 2] == 255)
    assert magenta[5].all()                                         # top rows: only sky -> covered
    assert not magenta[175].all()                                   # ground drawn over the hook


def test_cli_parses_schedule():
    assert cli.parse_scene_schedule("5.9:1, 0:0") == [(0.0, 0), (5.9, 1)]
    assert cli.parse_scene_schedule(None) is None


# ── Orbit overlay ─────────────────────────────────────────────────────
def make_choreo(path):
    n = 31
    ft = np.arange(n) / 30
    pos = np.zeros((n, 3, 2))
    pos[:, 0] = (1300, 760)
    pos[:, 1] = np.stack([1300 + 226 + 89 + 200 * (1 - ft), np.full(n, 760)], 1)   # touches at t=1
    pos[:, 2] = (1700, 400)
    hits = np.array([[1.0, 0, 1, 1300 + 226, 760, 1.0]])
    np.savez(path, fps=30, frame_t=ft, pos=pos, hits=hits, tau=ft, radii=np.array([226.0, 89.0, 94.0]), seed=0)


def test_orbit_overlay_maps_uniformly_and_touches_on_hit(tmp_path):
    p = tmp_path / "c.npz"
    make_choreo(p)
    ov = OrbitOverlay(p)
    P = ov.positions(1.0)
    gap = np.linalg.norm(P[0] - P[1]) - (226 + 89) * ov.scale
    assert abs(gap) < 1e-6                                          # uniform map keeps contact
    assert ov.r_px == [23, 9, 9]
    canvas = Image.new("RGBA", (320, 180), (0, 0, 0, 255))
    ov(canvas, 1.0)
    arr = np.asarray(canvas)
    cx, cy = (int(round(v)) for v in ov.to_base((1300 + 226, 760)))
    assert arr[cy, cx, :3].sum() > 600                              # bright flash at the contact


def test_disc_sprite_is_round_and_shaded():
    d = disc_sprite(10, ((10, 10, 10), (100, 100, 100), (200, 200, 200)))
    a = d[..., 3] > 0
    assert d.shape == (21, 21, 4)
    assert np.array_equal(a, a[::-1, ::-1]) and np.array_equal(a, a.T)   # symmetric outline
    assert len(np.unique(d[a][:, 0])) >= 3                                # shadow / body / highlight


def test_canoe_frames_bottom_bounds_not_clipped():
    frames = dp.canoe_frames(6)
    assert len(frames) == 6
    for fi, rows in enumerate(frames):
        assert len(rows) == 24 and all(len(r) == 40 for r in rows)
        # Every frame must contain the bottom dark hull row ('c') AND bottom outline ('K') below it
        c_rows = [r_idx for r_idx, row in enumerate(rows) if "c" in row]
        assert len(c_rows) >= 2, f"frame {fi} missing lower hull rows"
        bottom_c = max(c_rows)
        assert bottom_c < 23, f"frame {fi} hull bottom row touches/exceeds bottom edge"
        assert "K" in rows[bottom_c + 1], f"frame {fi} missing bottom outline below hull"


def test_render_delainey_schedule_short_bars():
    import render_delainey as rd
    s = rd.schedule([0.0, 2.0])
    assert s.startswith("0.000:0,2.000:1,")
    with pytest.raises(ValueError):
        rd.schedule([])
