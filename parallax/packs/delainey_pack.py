#!/usr/bin/env python3
"""
Delainey scene pack — pixel-art parallax scenes and sprites drawn from the
"Delainey" cover: night-teal skies, rust canyon walls with painted strata,
the teal river and its cream path, and the paper grain of the print.

Writes:
    packs/delainey/scenes/<NN_name>/00_sky.png .. 03_near.png   (640x180 RGBA)
    packs/delainey/scenes/<NN_name>/_sprite.png + scene.json
    packs/delainey/scenes/<NN_name>/_preview_composite.png
    packs/delainey/sprites/wanderer.png, canoe.png               (6-frame strips)

The moons are not painted into any sky: they are drawn live by
parallax_orbits.OrbitOverlay so they can orbit and collide on the beat.

Usage:
    python packs/delainey_pack.py [--cover ../artwork/007_Delainey.jpg] [--out packs/delainey]
"""

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import parallax_asset_gen as ag  # noqa: E402
from parallax_asset_gen import (  # noqa: E402
    GROUND_Y, LAYER_H, LAYER_W, _Grid, _blank, _circle, _fill_terrain, _limb, _partition_widths, _px,
    _rect, _stars, compile_ascii_sprite_strip, generate_periodic_horizon, render_bayer_gradient,
    render_scene_preview_composite,
)

HERE = Path(__file__).resolve().parent
DEFAULT_COVER = HERE.parents[1] / "artwork" / "007_Delainey.jpg"

# ── Palette sampled from the cover ────────────────────────────────────
SKY = [(14, 22, 20, 255), (18, 29, 26, 255), (24, 40, 35, 255), (34, 56, 49, 255)]
STAR = [(206, 150, 92, 255), (150, 110, 72, 255), (236, 200, 150, 255)]
RUST_D = (58, 28, 12, 255)
RUST = (80, 38, 16, 255)
RUST_M = (107, 52, 24, 255)
RUST_L = (138, 72, 36, 255)
RUST_HI = (164, 92, 48, 255)
HAZE = (46, 34, 30, 255)          # distant rust, pushed toward the sky
HAZE_L = (66, 46, 36, 255)
RIVER_D = (20, 38, 34, 255)
RIVER = (29, 56, 51, 255)
RIVER_L = (44, 78, 70, 255)
RIPPLE = (98, 118, 100, 255)
PATH = (175, 124, 79, 255)
PATH_D = (140, 96, 60, 255)
PATH_L = (196, 150, 104, 255)
SCRUB = (36, 52, 40, 255)
SCRUB_L = (60, 80, 56, 255)


# ── Pack-specific helpers ─────────────────────────────────────────────
def grain(arr, rng, p=0.03, k=0.72):
    """The cover's print grain: sparse darker specks on opaque pixels."""
    m = (rng.random(arr.shape[:2]) < p) & (arr[..., 3] > 0)
    arr[m, :3] = (arr[m, :3] * k).astype(np.uint8)
    return arr


def slope_limit(h, rise=3):
    """Turn vertical steps into steep slopes (max `rise` px per column), wrapping at the seam."""
    h = h.astype(int).copy()
    n = len(h)
    for _ in range(3):
        for x in range(2 * n):
            i, j = x % n, (x - 1) % n
            h[i] = min(h[i], h[j] + rise)
        for x in range(2 * n, 0, -1):
            i, j = x % n, (x + 1) % n
            h[i] = min(h[i], h[j] + rise)
    return h


def terraces(rng, base, amp, step, harmonics=4, rise=3):
    """Periodic ridge quantised into flat-topped steps (mesas / canyon terraces) with steep slopes."""
    hs = [(k, amp * rng.uniform(0.3, 1.0) / k ** 0.6, rng.uniform(0, 2 * math.pi))
          for k in rng.choice(np.arange(1, 9), harmonics, replace=False)]
    h = generate_periodic_horizon(LAYER_W, base, hs).astype(float)
    return slope_limit((np.round(h / step) * step).astype(int), rise)


def buttes(rng, n_range=(40, 90), h_range=(40, 78), floor=22):
    """Isolated flat-topped buttes with talus slopes, as a periodic height profile."""
    h = np.full(LAYER_W, floor)
    x = 0
    for w in _partition_widths(rng, LAYER_W, *n_range):
        if rng.random() < 0.7:
            bw = int(w * rng.uniform(0.25, 0.55))
            bx = x + int(rng.integers(0, max(w - bw, 1)))
            top = int(rng.integers(*h_range))
            h[np.arange(bx, bx + bw) % LAYER_W] = np.maximum(h[np.arange(bx, bx + bw) % LAYER_W], top)
        x += w
    # cliffs on the upper body, a gentler talus skirt below
    steep = slope_limit(h, rise=6)
    skirt = slope_limit(np.minimum(h, floor + 14), rise=1)
    return np.maximum(np.minimum(steep, h), skirt)


def cliff_wall(arr, heights, rng, tones=(RUST, RUST_M, RUST_L), ledge=RUST_D, top=RUST_HI,
               panel=(5, 16), shade=RUST_D, shade_depth=90):
    """Columns from the surface down, painted in vertical strata panels with ledges."""
    H = arr.shape[0]
    bayer = ag._bayer_tile(arr.shape[1], H)
    x = 0
    for w in _partition_widths(rng, LAYER_W, *panel):
        tone = tones[int(rng.integers(0, len(tones)))]
        n_ledges = int(rng.integers(0, 3))
        ledge_at = sorted(int(v) for v in rng.integers(6, 60, n_ledges))
        for c in range(x, x + w):
            surf = H - int(heights[c % LAYER_W])
            if surf >= H:
                continue
            surf = max(surf, 0)
            arr[surf:, c % LAYER_W] = tone
            depth = np.arange(H - surf) / shade_depth
            m = bayer[surf:, c % LAYER_W] < np.clip(depth - 0.15, 0, 0.85)
            arr[surf:, c % LAYER_W][m] = shade
            for d in ledge_at:
                if surf + d < H:
                    arr[surf + d, c % LAYER_W] = ledge
            arr[surf, c % LAYER_W] = top
        # shadowed right edge of each panel
        c = (x + w - 1) % LAYER_W
        surf = max(H - int(heights[c]), 0)
        arr[surf + 1:, c] = ledge
        x += w


def water(arr, y0, y1, rng, base=RIVER, light=RIVER_L, hi=RIPPLE, dense=0.012, top=RIPPLE):
    _rect(arr, 0, y0, LAYER_W, y1 - y0, base)
    _rect(arr, 0, y0, LAYER_W, 1, top)
    for y in range(y0 + 2, y1):
        for _ in range(int(LAYER_W * dense * (1 + (y - y0) / 12))):
            x = int(rng.integers(0, LAYER_W))
            ln = int(rng.integers(2, 7))
            _rect(arr, x, y, ln, 1, hi if rng.random() < 0.25 else light)


def sand(arr, y0, rng, base=PATH, dark=PATH_D, light=PATH_L):
    _rect(arr, 0, y0, LAYER_W, LAYER_H - y0, base)
    _rect(arr, 0, y0, LAYER_W, 1, light)
    for _ in range(260):
        _px(arr, int(rng.integers(0, LAYER_W)), int(rng.integers(y0 + 2, LAYER_H)), dark)
    for _ in range(40):
        x, y = int(rng.integers(0, LAYER_W)), int(rng.integers(y0 + 3, LAYER_H - 1))
        _rect(arr, x, y, 2, 1, RUST_M)


def boulder(arr, x, base, w, h, body=RUST, hi=RUST_L, dark=RUST_D):
    for dy in range(h):
        t = dy / max(h - 1, 1)
        half = int(round(w / 2 * math.sqrt(max(1 - (1 - t) ** 2, 0)) + 0.5))
        _rect(arr, x - half, base - h + dy, 2 * half + 1, 1, body)
        _px(arr, x + half, base - h + dy, dark)
    _rect(arr, x - w // 4, base - h, max(w // 2, 1), 1, hi)


def reeds(arr, x, base, rng, n=4):
    for k in range(n):
        h = int(rng.integers(3, 8))
        xx = x + k * 2 + int(rng.integers(0, 2))
        _rect(arr, xx, base - h, 1, h, SCRUB)
        _px(arr, xx, base - h, SCRUB_L)


def bush(arr, x, base, r):
    _circle(arr, x, base - r, r, SCRUB)
    _px(arr, x - r // 2, base - r - r // 2, SCRUB_L)
    _px(arr, x + r // 3, base - r - r // 3, SCRUB_L)


def hoodoo(arr, x, base, h, w, rng):
    for dy in range(h):
        t = dy / h
        ww = max(2, int(w * (0.55 + 0.45 * abs(math.sin(t * 7 + x)))))
        col = RUST_L if dy % 9 < 6 else RUST_M
        _rect(arr, x - ww // 2, base - h + dy, ww, 1, col)
        _px(arr, x + ww - ww // 2 - 1, base - h + dy, RUST_D)
    _rect(arr, x - w // 2 - 2, base - h - 3, w + 4, 3, RUST_D)        # caprock
    _rect(arr, x - w // 2 - 1, base - h - 4, w + 2, 1, RUST)


def arch(arr, x, base, w, h, rng):
    """Natural rock arch: a block with an elliptical opening underneath."""
    for dy in range(h):
        y = base - h + dy
        top_curve = int(3 * (1 - (dy / 6) ** 2)) if dy < 6 else 0
        _rect(arr, x + top_curve, y, w - 2 * top_curve, 1, RUST_M if (dy // 7) % 2 else RUST_L)
    ow, oh = int(w * 0.62), int(h * 0.66)
    cx = x + w // 2
    for dy in range(oh):
        t = 1 - dy / oh
        half = int(ow / 2 * math.sqrt(max(1 - t * t, 0)))
        y = base - dy - 1
        if 0 <= y < arr.shape[0]:
            arr[y, [(c % LAYER_W) for c in range(cx - half, cx + half + 1)]] = (0, 0, 0, 0)
    _rect(arr, x, base - h, w, 1, RUST_HI)


def star_field(arr, rng, n, y_max):
    # The sky layer never scrolls: only columns 0..319 are seen.
    for _ in range(n):
        x, y = int(rng.integers(0, 320)), int(rng.integers(0, y_max))
        c = STAR[int(rng.integers(0, len(STAR)))]
        _px(arr, x, y, c)
        if rng.random() < 0.12:
            _px(arr, x + 1, y, STAR[1])
    _stars(arr, rng, n, y_max, [STAR[1]])                # fill the hidden half too


def sky(stops, rng, y_end=150, stars=40, star_y=110):
    a = np.asarray(render_bayer_gradient(LAYER_W, LAYER_H, stops, 0, y_end)).copy()
    star_field(a, rng, stars, star_y)
    return grain(a, rng, p=0.02, k=0.8)


# ── Scenes ────────────────────────────────────────────────────────────
def scene_canyon_night(rng):
    s = sky(SKY, rng)
    far = _blank()
    _fill_terrain(far, terraces(rng, 74, 12, 6), HAZE, top=HAZE_L)
    mid = _blank()
    cliff_wall(mid, terraces(rng, 52, 20, 8), rng)
    near = _blank()
    water(near, 144, 160, rng)
    sand(near, GROUND_Y, rng)
    for x in range(0, LAYER_W, 37):
        if rng.random() < 0.6:
            boulder(near, x + int(rng.integers(0, 20)), GROUND_Y + 2, int(rng.integers(5, 12)),
                    int(rng.integers(3, 7)))
        if rng.random() < 0.5:
            reeds(near, x + 18, 146, rng)
    return [s, grain(far, rng), grain(mid, rng), grain(near, rng)]


def scene_river_run(rng):
    s = sky(SKY, rng, stars=30)
    far = _blank()
    _fill_terrain(far, terraces(rng, 74, 10, 5), HAZE, top=HAZE_L)
    mid = _blank()
    h = terraces(rng, 70, 34, 10)
    h = np.where(np.sin(np.arange(LAYER_W) * 2 * math.pi * 3 / LAYER_W) > 0.6, h - 26, h)
    cliff_wall(mid, h, rng, tones=(RUST, RUST_M))
    near = _blank()
    water(near, 138, LAYER_H, rng, dense=0.016)
    for x in range(0, LAYER_W, 53):
        if rng.random() < 0.7:
            reeds(near, x + int(rng.integers(0, 30)), 141, rng, n=int(rng.integers(3, 6)))
        if rng.random() < 0.35:
            boulder(near, x + 40, 176, int(rng.integers(6, 11)), 4, body=RUST_D, hi=RUST)
    return [s, grain(far, rng), grain(mid, rng), grain(near, rng)]


def scene_mesa_dusk(rng):
    stops = [SKY[0], (30, 40, 36, 255), (70, 60, 48, 255), (130, 80, 52, 255), (176, 108, 64, 255)]
    s = sky(stops, rng, y_end=158, stars=18, star_y=60)
    far = _blank()
    _fill_terrain(far, buttes(rng), (60, 36, 28, 255), top=(96, 58, 40, 255))
    mid = _blank()
    _fill_terrain(mid, terraces(rng, 34, 8, 4), RUST_M, top=RUST_L)
    for x in range(10, LAYER_W, 46):
        hoodoo(mid, x + int(rng.integers(0, 20)), LAYER_H - 30, int(rng.integers(26, 62)),
               int(rng.integers(5, 10)), rng)
    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, (122, 78, 46, 255))
    _rect(near, 0, GROUND_Y, LAYER_W, 1, PATH)
    for _ in range(300):
        _px(near, int(rng.integers(0, LAYER_W)), int(rng.integers(GROUND_Y + 2, LAYER_H)), RUST_M)
    for x in range(0, LAYER_W, 29):
        if rng.random() < 0.55:
            bush(near, x + int(rng.integers(0, 14)), GROUND_Y + 1, int(rng.integers(2, 5)))
        elif rng.random() < 0.5:
            boulder(near, x + 10, GROUND_Y + 1, int(rng.integers(4, 9)), int(rng.integers(3, 6)))
    return [s, grain(far, rng), grain(mid, rng), grain(near, rng)]


def scene_moonlit_rim(rng):
    s = sky([SKY[0], SKY[0], SKY[1], SKY[2]], rng, y_end=170, stars=90, star_y=140)
    # faint diagonal star band
    for _ in range(140):
        u = rng.random()
        x = int(30 + u * 260 + rng.normal(0, 10))
        y = int(20 + u * 90 + rng.normal(0, 8))
        if 0 <= x < 320 and 0 <= y < 150:
            _px(s, x, y, (60, 70, 60, 255))
    far = _blank()
    _fill_terrain(far, terraces(rng, 30, 6, 3), HAZE, top=HAZE_L)
    mid = _blank()
    _fill_terrain(mid, terraces(rng, 26, 6, 3), RUST, top=RUST_M)
    x = 0
    for w in _partition_widths(rng, LAYER_W, 120, 200):
        aw = int(rng.integers(46, 78))
        arch(mid, x + int(rng.integers(0, w - aw)), LAYER_H - 22, aw, int(rng.integers(46, 72)), rng)
        x += w
    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, RUST_D)
    _rect(near, 0, GROUND_Y, LAYER_W, 1, RUST_M)
    for x in range(0, LAYER_W, 23):
        if rng.random() < 0.6:
            boulder(near, x + int(rng.integers(0, 12)), GROUND_Y + 1, int(rng.integers(6, 16)),
                    int(rng.integers(4, 12)), body=RUST, hi=RUST_L)
    for _ in range(200):
        _px(near, int(rng.integers(0, LAYER_W)), int(rng.integers(GROUND_Y + 2, LAYER_H)), RUST)
    return [s, grain(far, rng), grain(mid, rng), grain(near, rng)]


def scene_river_dawn(rng):
    stops = [(22, 36, 34, 255), (36, 60, 54, 255), (70, 92, 80, 255), (150, 120, 88, 255), (196, 150, 100, 255)]
    s = sky(stops, rng, y_end=150, stars=10, star_y=40)
    far = _blank()
    _fill_terrain(far, terraces(rng, 64, 14, 6), (96, 66, 50, 255), top=(124, 86, 62, 255))
    mid = _blank()
    cliff_wall(mid, terraces(rng, 84, 28, 9), rng, tones=(RUST_M, RUST_L, RUST_HI), top=(190, 116, 64, 255),
               shade=RUST)
    near = _blank()
    water(near, 140, LAYER_H, rng, base=(36, 66, 60, 255), light=(58, 94, 84, 255), hi=(170, 150, 112, 255),
          dense=0.016, top=(150, 140, 110, 255))
    x = 0
    for w in _partition_widths(rng, LAYER_W, 70, 130):
        bw = int(w * rng.uniform(0.3, 0.6))
        bx = x + int(rng.integers(0, w - bw))
        for dy in range(4):                                  # sandbar: a flat lens shape
            inset = (3 - dy) * 3 if dy < 3 else 0
            _rect(near, bx + inset, 170 + dy, bw - 2 * inset, 1, PATH_L if dy == 0 else PATH)
        x += w
    for x in range(0, LAYER_W, 41):
        if rng.random() < 0.6:
            reeds(near, x + int(rng.integers(0, 25)), 143, rng)
    return [s, grain(far, rng), grain(mid, rng), grain(near, rng)]


def scene_cover(cover_path):
    """Title card: the real cover, reduced and quantised into pixel art."""
    card = Image.new("RGBA", (320, 180), (12, 14, 16, 255))
    art = Image.open(cover_path).convert("RGB")
    size = 164
    small = art.resize((size, size), Image.Resampling.BOX)
    q = small.quantize(colors=28, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGBA")
    x0, y0 = (320 - size) // 2, (180 - size) // 2
    shadow = Image.new("RGBA", (size, size), (4, 5, 6, 255))
    card.alpha_composite(shadow, (x0 + 3, y0 + 3))
    card.alpha_composite(q, (x0, y0))
    return [np.asarray(card).copy(), np.zeros((180, 320, 4), np.uint8)]


# ── Sprites ───────────────────────────────────────────────────────────
WANDERER_PAL = {
    "K": (12, 10, 10, 255), "H": (86, 54, 32, 255), "h": (120, 78, 46, 255),
    "S": (196, 140, 98, 255), "E": (30, 20, 16, 255),
    "J": (40, 74, 66, 255), "j": (26, 48, 44, 255),
    "P": (70, 46, 30, 255), "p": (52, 34, 22, 255),
    "B": (40, 28, 20, 255), "b": (30, 22, 16, 255),
    "A": (153, 76, 29, 255), "a": (110, 52, 20, 255),
    "W": (150, 110, 70, 255),
}


def wanderer_frames(n=6):
    frames = []
    for i in range(n):
        phi = 2 * math.pi * i / n
        bob = 1 if i % (n // 2) == 0 else 0
        g = _Grid()
        hip_x, hip_y = 11, 16 + bob
        sh_x, sh_y = 12, 10 + bob

        def leg(p, ch, boot):
            a = 0.5 * math.sin(p)
            b = a - 0.7 * max(0.0, math.cos(p))
            _limb(g, hip_x, hip_y, a, b, 3, 4, ch, boot, thick=2)

        leg(phi + math.pi, "p", "b")
        # back arm holds the walking staff
        sx = 15 + round(1.5 * math.sin(phi))
        g.line(sx, 9 + bob, sx + 1, 22, "W")
        _limb(g, sh_x, sh_y, -0.2 * math.sin(phi), 0.9, 3, 2, "j", "S", thick=1)
        # pack on the back
        for y in range(9 + bob, 15 + bob):
            g.hline(7, 9, y, "A")
        g.hline(7, 9, 14 + bob, "a")
        # coat
        for y in range(9 + bob, 16 + bob):
            g.hline(10, 14, y, "J")
            g.put(10, y, "j")
        g.hline(10, 14, 16 + bob, "P")
        # head + wide-brimmed hat
        top = 2 + bob
        g.hline(10, 14, top, "H")
        g.hline(10, 14, top + 1, "h")
        g.hline(8, 16, top + 2, "H")
        g.hline(10, 14, top + 3, "S")
        g.hline(10, 14, top + 4, "S")
        g.put(13, top + 4, "E")
        g.hline(10, 14, top + 5, "S")
        g.hline(11, 13, top + 6, "S")
        leg(phi, "P", "B")
        _limb(g, sh_x, sh_y, 0.5 * math.sin(phi) + 0.3, 1.2, 3, 2, "J", "S", thick=1)
        g.outline("K")
        frames.append(g.rows())
    return frames


CANOE_PAL = {
    "K": (12, 10, 10, 255), "C": (153, 76, 29, 255), "c": (110, 52, 20, 255),
    "G": (196, 150, 104, 255), "S": (196, 140, 98, 255), "E": (30, 20, 16, 255),
    "J": (40, 74, 66, 255), "j": (26, 48, 44, 255), "H": (86, 54, 32, 255),
    "W": (150, 110, 70, 255), "w": (120, 86, 54, 255), "R": (98, 118, 100, 255),
}


def canoe_frames(n=6):
    """Paddler in a canoe, 40x24, facing right; one full stroke per cycle."""
    W, Hh = 40, 24
    bobs = [0, 0, 1, 1, 1, 0]
    frames = []
    for i in range(n):
        g = _Grid(W)                                    # square grid, cropped to 24 rows below
        off = W - Hh                                    # rows we keep: off .. W-1
        b = bobs[i % len(bobs)]
        base = off + 17 + b                             # gunwale row
        # hull: gunwale line with upswept ends, tapering belly
        for x in range(4, 36):
            g.put(x, base, "G")
        for r, (x0, x1) in enumerate([(3, 36), (4, 35), (6, 33), (9, 30)]):
            g.hline(x0, x1, base + 1 + r, "C" if r < 2 else "c")
        g.put(3, base - 1, "C"); g.put(2, base - 2, "C"); g.put(36, base - 1, "C"); g.put(37, base - 2, "C")
        # paddler (seated, mid-canoe)
        bx = 18
        for y in range(base - 7, base):
            g.hline(bx, bx + 4, y, "J")
            g.put(bx, y, "j")
        top = base - 13
        g.hline(bx, bx + 4, top, "H")
        g.hline(bx - 2, bx + 6, top + 1, "H")
        for y in range(top + 2, top + 6):
            g.hline(bx, bx + 4, y, "S")
        g.put(bx + 3, top + 3, "E")
        # paddle stroke: blade sweeps forward -> back, then lifts on recovery
        phase = i / n
        if phase < 0.5:                                  # power stroke (blade in water)
            u = phase / 0.5
            bxl = bx + 12 - int(18 * u)
            by = base + 2
        else:                                            # recovery (blade in the air)
            u = (phase - 0.5) / 0.5
            bxl = bx - 6 + int(18 * u)
            by = base - 3
        hand_x, hand_y = bx + 3, base - 9
        g.line(hand_x, hand_y, bxl, by, "w")
        g.hline(bxl - 1, bxl + 1, by, "W")
        g.hline(bxl - 1, bxl + 1, by + 1, "W")
        g.line(bx + 2, base - 5, (hand_x + bxl) // 2, (hand_y + by) // 2, "J")   # lower arm
        # wake behind the stern
        for k in range(3):
            if (i + k) % 3:
                g.put(1 - k + 2 * (i % 2), base + 4, "R")
        g.outline("K")
        rows = g.rows()[off:]
        frames.append(rows)
    return frames


# ── Build ─────────────────────────────────────────────────────────────
SCENES = [
    ("00_cover", None, {"orbit": False, "hud": False, "sprite": None}),
    ("01_canyon_night", "wanderer", {}),
    ("02_river_run", "canoe", {}),
    ("03_mesa_dusk", "wanderer", {}),
    ("04_moonlit_rim", "wanderer", {}),
    ("05_river_dawn", "canoe", {}),
]
BUILDERS = {
    "01_canyon_night": (scene_canyon_night, 101),
    "02_river_run": (scene_river_run, 202),
    "03_mesa_dusk": (scene_mesa_dusk, 303),
    "04_moonlit_rim": (scene_moonlit_rim, 404),
    "05_river_dawn": (scene_river_dawn, 505),
}


def build_pack(out: Path, cover: Path = DEFAULT_COVER) -> Path:
    scenes_root, sprites_root = out / "scenes", out / "sprites"
    if scenes_root.exists():
        shutil.rmtree(scenes_root)
    sprites_root.mkdir(parents=True, exist_ok=True)
    sprites = {
        "wanderer": compile_ascii_sprite_strip(wanderer_frames(), WANDERER_PAL),
        "canoe": compile_ascii_sprite_strip(canoe_frames(), CANOE_PAL),
    }
    for name, im in sprites.items():
        im.save(sprites_root / f"{name}.png")
    for name, sprite, meta in SCENES:
        d = scenes_root / name
        d.mkdir(parents=True)
        if name == "00_cover":
            layers = scene_cover(cover)
            names = ["00_card.png", "01_still.png"]
        else:
            fn, seed = BUILDERS[name]
            layers = fn(np.random.default_rng(seed))
            names = list(ag.LAYER_NAMES)
        for arr, fname in zip(layers, names):
            Image.fromarray(arr, "RGBA").save(d / fname)
        info = {"orbit": meta.get("orbit", True), "hud": meta.get("hud", True)}
        if sprite:
            shutil.copy(sprites_root / f"{sprite}.png", d / "_sprite.png")
            info["sprite"] = "_sprite.png"
            info["sprite_frames"] = 6
        elif "sprite" in meta:
            info["sprite"] = meta["sprite"]
        (d / "scene.json").write_text(json.dumps(info, indent=2))
        render_scene_preview_composite(str(d), str(d / ag.PREVIEW_NAME))
    return scenes_root


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Delainey parallax scene pack")
    ap.add_argument("--cover", default=str(DEFAULT_COVER))
    ap.add_argument("--out", default=str(HERE / "delainey"))
    a = ap.parse_args(argv)
    root = build_pack(Path(a.out), Path(a.cover))
    print(f"Scenes written to {root}")


if __name__ == "__main__":
    main()
