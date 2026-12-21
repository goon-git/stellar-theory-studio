#!/usr/bin/env python3
"""
Stellar Theory — Parallax Asset Generator
Procedural 16-bit pixel-art toolkit: Bayer-dithered gradients, seamlessly
wrapping harmonic terrain, an ASCII-to-RGBA sprite compiler, and four
starter biomes (each 4 layers at 640x180) plus two 6-frame sprite strips.
"""

import math
import wave
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from PIL import Image

RGBA = tuple[int, int, int, int]

LAYER_W = 640
LAYER_H = 180
GROUND_Y = 160          # top row of every biome's foreground ground strip
SPRITE_SIZE = 24

LAYER_NAMES = ("00_sky.png", "01_far.png", "02_mid.png", "03_near.png")
PREVIEW_NAME = "_preview_composite.png"

BAYER_4X4 = np.array(
    [[0, 8, 2, 10],
     [12, 4, 14, 6],
     [3, 11, 1, 9],
     [15, 7, 13, 5]],
    dtype=np.float32,
)
BAYER_NORM = (BAYER_4X4 + 0.5) / 16.0

TRANSPARENT_CHARS = {".", " "}


# ══════════════════════════════════════════════════════════════════════
# CORE PRIMITIVES
# ══════════════════════════════════════════════════════════════════════

def _bayer_tile(width: int, height: int) -> np.ndarray:
    reps_y = math.ceil(height / 4)
    reps_x = math.ceil(width / 4)
    return np.tile(BAYER_NORM, (reps_y, reps_x))[:height, :width]


def render_bayer_gradient(
    width: int,
    height: int,
    palette: Sequence[RGBA],
    y_start: int = 0,
    y_end: Optional[int] = None,
) -> Image.Image:
    """
    Generates an RGBA sky/backdrop image using a 4x4 normalized Bayer ordered dithering matrix
    to transition smoothly in authentic 16-bit style between discrete color stops in `palette`.
    Rows above `y_start` use the first stop; rows at or below `y_end` use the last stop.
    """
    if not palette:
        raise ValueError("palette must contain at least one color")
    y_end = height if y_end is None else y_end
    if y_end <= y_start:
        raise ValueError(f"y_end ({y_end}) must be greater than y_start ({y_start})")

    pal = np.array(palette, dtype=np.uint8)
    if len(pal) == 1:
        arr = np.broadcast_to(pal[0], (height, width, 4)).copy()
        return Image.fromarray(arr, "RGBA")

    ys = np.arange(height, dtype=np.float32)
    span = max(y_end - y_start - 1, 1)
    pos = np.clip((ys - y_start) / span, 0.0, 1.0) * (len(pal) - 1)
    idx = np.minimum(np.floor(pos).astype(np.int64), len(pal) - 2)
    frac = pos - idx

    choose_next = frac[:, None] > _bayer_tile(width, height)
    color_idx = idx[:, None] + choose_next
    return Image.fromarray(pal[color_idx], "RGBA")


def generate_periodic_horizon(
    width: int,
    base_elevation: int,
    harmonics: Sequence[tuple[int, float, float]],
    clamp_min: Optional[int] = None,
    clamp_max: Optional[int] = None,
) -> np.ndarray:
    """
    Computes a 1D integer array of length `width` representing terrain/mesa heights
    (pixels above the bottom edge). Each harmonic is (k, amplitude, phase) and uses
    integer multiples k of `2 * pi / width`, so the curve is exactly periodic over
    `width` and wraps seamlessly from x=width-1 back to x=0.
    """
    x = np.arange(width, dtype=np.float64)
    h = np.full(width, float(base_elevation))
    for k, amp, phase in harmonics:
        if int(k) != k or k < 1:
            raise ValueError(f"harmonic multiple must be a positive integer, got {k!r}")
        h += amp * np.sin(2.0 * math.pi * int(k) * x / width + phase)
    heights = np.rint(h).astype(np.int64)
    if clamp_min is not None or clamp_max is not None:
        heights = np.clip(heights, clamp_min, clamp_max)
    return heights


def compile_ascii_sprite_strip(
    frames_ascii: Sequence[Sequence[str]],
    palette_map: dict[str, RGBA],
    scale: int = 1,
) -> Image.Image:
    """
    Compiles a sequence of 2D ASCII character grids (e.g. 24x24 strings per frame) into a single
    horizontal RGBA sprite sheet strip, optionally scaled by an integer factor via NEAREST.
    '.' and ' ' are transparent; every other character must appear in `palette_map`.
    """
    if not frames_ascii:
        raise ValueError("frames_ascii must contain at least one frame")
    if scale < 1 or int(scale) != scale:
        raise ValueError(f"scale must be a positive integer, got {scale!r}")

    frame_h = len(frames_ascii[0])
    if frame_h == 0:
        raise ValueError("frame 0 has no rows")
    frame_w = len(frames_ascii[0][0])
    if frame_w == 0:
        raise ValueError("frame 0 has empty rows")

    strip = np.zeros((frame_h, frame_w * len(frames_ascii), 4), dtype=np.uint8)
    for fi, frame in enumerate(frames_ascii):
        if len(frame) != frame_h:
            raise ValueError(f"frame {fi}: expected {frame_h} rows, got {len(frame)}")
        for ri, row in enumerate(frame):
            if len(row) != frame_w:
                raise ValueError(
                    f"frame {fi} row {ri}: expected {frame_w} chars, got {len(row)}"
                )
            for ci, ch in enumerate(row):
                if ch in TRANSPARENT_CHARS:
                    continue
                if ch not in palette_map:
                    raise ValueError(
                        f"frame {fi} row {ri} col {ci}: character {ch!r} not in palette_map"
                    )
                strip[ri, fi * frame_w + ci] = palette_map[ch]

    img = Image.fromarray(strip, "RGBA")
    if scale != 1:
        img = img.resize((img.width * scale, img.height * scale), Image.Resampling.NEAREST)
    return img


def _sorted_layer_paths(scene_dir: Path) -> list[Path]:
    return sorted(p for p in scene_dir.glob("*.png") if not p.name.startswith("_"))


def render_scene_preview_composite(scene_dir: str, out_path: str, scale: int = 4) -> None:
    """
    Loads all sorted layer PNGs in `scene_dir`, alpha-composites them onto a single canvas,
    upscales by `scale` using NEAREST, and saves the result for visual verification.
    The composite is rolled by half its width so the x=639→0 wrap seam sits in the
    middle of the preview, where a broken seam is easy to spot.
    """
    layers = _sorted_layer_paths(Path(scene_dir))
    if not layers:
        raise ValueError(f"no layer PNGs found in {scene_dir}")
    first = Image.open(layers[0]).convert("RGBA")
    canvas = Image.new("RGBA", first.size, (0, 0, 0, 255))
    for path in layers:
        im = Image.open(path).convert("RGBA")
        if im.size != canvas.size:
            im = im.resize(canvas.size, Image.Resampling.NEAREST)
        canvas = Image.alpha_composite(canvas, im)
    arr = np.roll(np.asarray(canvas), canvas.width // 2, axis=1)
    out = Image.fromarray(arr, "RGBA").resize(
        (canvas.width * scale, canvas.height * scale), Image.Resampling.NEAREST
    )
    out.save(out_path)


# ══════════════════════════════════════════════════════════════════════
# WRAP-AWARE DRAWING HELPERS  (x coordinates wrap modulo layer width)
# ══════════════════════════════════════════════════════════════════════

def _blank(height: int = LAYER_H, width: int = LAYER_W) -> np.ndarray:
    return np.zeros((height, width, 4), dtype=np.uint8)


def _rect(arr: np.ndarray, x: int, y: int, w: int, h: int, color: RGBA) -> None:
    H, W = arr.shape[:2]
    y0, y1 = max(y, 0), min(y + h, H)
    if y0 >= y1 or w <= 0:
        return
    cols = np.arange(x, x + w) % W
    arr[y0:y1, cols] = color


def _px(arr: np.ndarray, x: int, y: int, color: RGBA) -> None:
    H, W = arr.shape[:2]
    if 0 <= y < H:
        arr[y, x % W] = color


def _triangle(arr: np.ndarray, cx: int, y_top: int, half_w: int, height: int, color: RGBA) -> None:
    """Isoceles triangle with apex at (cx, y_top) widening to `half_w` at the base."""
    for i in range(height):
        half = round(half_w * (i + 1) / height)
        _rect(arr, cx - half, y_top + i, 2 * half + 1, 1, color)


def _circle(arr: np.ndarray, cx: int, cy: int, r: int, color: RGBA) -> None:
    for dy in range(-r, r + 1):
        half = int(math.sqrt(max(r * r - dy * dy, 0)))
        _rect(arr, cx - half, cy + dy, 2 * half + 1, 1, color)


def _fill_terrain(
    arr: np.ndarray,
    heights: np.ndarray,
    color: RGBA,
    shade: Optional[RGBA] = None,
    shade_depth: int = 24,
    top: Optional[RGBA] = None,
    top_rows: int = 1,
) -> None:
    """Fill each column from its surface down; optional dithered shading with depth."""
    H = arr.shape[0]
    bayer = _bayer_tile(arr.shape[1], H)
    for x, h in enumerate(heights):
        surface = H - int(h)
        if surface >= H:
            continue
        surface = max(surface, 0)
        arr[surface:, x] = color
        if shade is not None:
            depth = np.arange(H - surface) / max(shade_depth, 1)
            mask = bayer[surface:, x] < np.clip(depth, 0.0, 1.0)
            arr[surface:, x][mask] = shade
        if top is not None:
            arr[surface:surface + top_rows, x] = top


def _stars(arr: np.ndarray, rng: np.random.Generator, count: int, y_max: int,
           colors: Sequence[RGBA]) -> None:
    for _ in range(count):
        x = int(rng.integers(0, arr.shape[1]))
        y = int(rng.integers(0, y_max))
        _px(arr, x, y, colors[int(rng.integers(0, len(colors)))])


def _can_partition(rem: int, lo: int, hi: int) -> bool:
    if rem == 0:
        return True
    if rem < lo:
        return False
    return (rem + hi - 1) // hi <= rem // lo


def _partition_widths(rng: np.random.Generator, total: int, lo: int, hi: int) -> list[int]:
    """Random widths in [lo, hi] that sum exactly to `total` (so placements wrap cleanly)."""
    if lo <= 0 or hi < lo:
        raise ValueError(f"invalid width bounds [{lo}, {hi}]")
    if total <= 0:
        return []
    if total < lo:
        return [total]
    if not _can_partition(total, lo, hi):
        raise ValueError(f"cannot partition {total} into widths in [{lo}, {hi}]")
    widths, rem = [], total
    while rem > hi:
        valid = [w for w in range(lo, min(hi, rem - lo) + 1) if _can_partition(rem - w, lo, hi)]
        w = valid[int(rng.integers(0, len(valid)))]
        widths.append(w)
        rem -= w
    widths.append(rem)
    return widths


# ══════════════════════════════════════════════════════════════════════
# BIOME BUILDERS  (each returns 4 RGBA arrays: sky, far, mid, near)
# ══════════════════════════════════════════════════════════════════════

# The sky layer (ratio 0.0) never scrolls, so only columns 0..base_w-1 (0..319) are
# ever on screen: keep suns, moons and planets inside that range.

def _build_synth_city(rng: np.random.Generator) -> list[np.ndarray]:
    sky = np.asarray(render_bayer_gradient(
        LAYER_W, LAYER_H,
        [(18, 10, 44, 255), (52, 18, 86, 255), (150, 38, 118, 255), (240, 118, 82, 255)],
        y_start=0, y_end=150,
    )).copy()
    _stars(sky, rng, 70, 70, [(230, 210, 255, 255), (150, 120, 200, 255)])
    # Striped retro sun: gradient body with transparent bands in the lower half.
    sun_cx, sun_cy, sun_r = 160, 112, 42
    for dy in range(-sun_r, sun_r + 1):
        y = sun_cy + dy
        if dy > 0 and (dy % 7) < 2 + dy // 14:
            continue
        t = (dy + sun_r) / (2 * sun_r)
        col = (255, int(220 - 120 * t), int(90 + 60 * t), 255)
        half = int(math.sqrt(max(sun_r * sun_r - dy * dy, 0)))
        _rect(sky, sun_cx - half, y, 2 * half + 1, 1, col)

    far = _blank()
    x = 0
    for w in _partition_widths(rng, LAYER_W, 10, 26):
        h = int(rng.integers(28, 72))
        _rect(far, x, LAYER_H - h, w - 1, h, (44, 20, 74, 255))
        for wy in range(LAYER_H - h + 4, LAYER_H - 4, 5):
            for wx in range(x + 2, x + w - 3, 4):
                if rng.random() < 0.18:
                    _px(far, wx, wy, (150, 70, 130, 255))
        x += w

    mid = _blank()
    x = 0
    for w in _partition_widths(rng, LAYER_W, 30, 56):
        bw = w - int(rng.integers(4, 14))
        h = int(rng.integers(52, 104))
        top = LAYER_H - h
        _rect(mid, x, top, bw, h, (26, 10, 40, 255))
        _rect(mid, x, top, bw, 1, (70, 30, 100, 255))
        for wy in range(top + 5, LAYER_H - 6, 6):
            for wx in range(x + 3, x + bw - 3, 5):
                if rng.random() < 0.3:
                    _rect(mid, wx, wy, 2, 2, (255, 196, 110, 255))
        if rng.random() < 0.6:
            neon = (40, 225, 235, 255) if rng.random() < 0.5 else (255, 60, 200, 255)
            sy = top + int(rng.integers(8, max(h // 2, 9)))
            _rect(mid, x + 2, sy, max(bw - 4, 2), 2, neon)
        x += w

    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, (18, 8, 30, 255))
    for gy in (GROUND_Y, GROUND_Y + 6, GROUND_Y + 13):
        _rect(near, 0, gy, LAYER_W, 1, (255, 60, 200, 255))
    for gx in range(0, LAYER_W, 32):
        _rect(near, gx, GROUND_Y, 1, LAYER_H - GROUND_Y, (150, 30, 130, 255))
    for px_ in range(0, LAYER_W, 40):
        _rect(near, px_, GROUND_Y - 12, 2, 12, (60, 30, 90, 255))
        _px(near, px_, GROUND_Y - 13, (40, 225, 235, 255))
        _px(near, px_ + 1, GROUND_Y - 13, (40, 225, 235, 255))
    _rect(near, 0, GROUND_Y - 9, LAYER_W, 1, (60, 30, 90, 255))
    return [sky, far, mid, near]


def _saguaro(arr: np.ndarray, x: int, base: int, h: int, color: RGBA, dark: RGBA) -> None:
    _rect(arr, x, base - h, 3, h, color)
    _rect(arr, x + 2, base - h, 1, h, dark)
    arm_y = base - h + h // 3
    _rect(arr, x - 3, arm_y, 3, 2, color)
    _rect(arr, x - 3, arm_y - 5, 2, 6, color)
    _rect(arr, x + 3, arm_y + 3, 3, 2, color)
    _rect(arr, x + 4, arm_y - 2, 2, 6, dark)


def _build_desert_highway(rng: np.random.Generator) -> list[np.ndarray]:
    sky = np.asarray(render_bayer_gradient(
        LAYER_W, LAYER_H,
        [(28, 36, 104, 255), (70, 88, 168, 255), (214, 126, 92, 255), (250, 192, 112, 255)],
        y_start=0, y_end=150,
    )).copy()
    _circle(sky, 236, 128, 26, (255, 214, 130, 255))
    _circle(sky, 236, 128, 20, (255, 236, 170, 255))

    far = _blank()
    mesas = generate_periodic_horizon(
        LAYER_W, 40, [(2, 18.0, 0.3), (5, 9.0, 1.1), (9, 4.0, 2.0)], clamp_min=18, clamp_max=54
    )
    _fill_terrain(far, mesas, (150, 70, 62, 255), shade=(118, 52, 54, 255),
                  shade_depth=40, top=(196, 104, 74, 255), top_rows=2)

    mid = _blank()
    dunes = generate_periodic_horizon(LAYER_W, 24, [(3, 6.0, 0.5), (7, 3.0, 1.7), (13, 1.5, 0.2)])
    _fill_terrain(mid, dunes, (206, 136, 72, 255), shade=(170, 102, 56, 255),
                  shade_depth=18, top=(236, 176, 100, 255))

    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, (52, 46, 58, 255))
    _rect(near, 0, GROUND_Y, LAYER_W, 1, (232, 202, 122, 255))
    _rect(near, 0, LAYER_H - 2, LAYER_W, 1, (232, 202, 122, 255))
    for dx in range(0, LAYER_W, 40):
        _rect(near, dx, GROUND_Y + 9, 16, 2, (242, 232, 200, 255))
    x = 0
    for w in _partition_widths(rng, LAYER_W, 70, 130):
        if rng.random() < 0.75:
            _saguaro(near, x + w // 2, GROUND_Y, int(rng.integers(16, 26)),
                     (62, 124, 62, 255), (40, 88, 44, 255))
        else:
            _rect(near, x + w // 2, GROUND_Y - 3, 6, 3, (120, 96, 84, 255))
            _rect(near, x + w // 2 + 1, GROUND_Y - 4, 4, 1, (150, 124, 108, 255))
        x += w
    return [sky, far, mid, near]


def _pine(arr: np.ndarray, cx: int, base: int, h: int, color: RGBA, trunk: RGBA) -> None:
    _rect(arr, cx - 1, base - h // 5, 3, h // 5, trunk)
    tiers = 3
    tier_h = (h - h // 5) // tiers + 3
    for i in range(tiers):
        top = base - h + i * (tier_h - 4)
        _triangle(arr, cx, top, 3 + i * 3 + h // 12, tier_h, color)


def _build_deep_forest(rng: np.random.Generator) -> list[np.ndarray]:
    sky = np.asarray(render_bayer_gradient(
        LAYER_W, LAYER_H,
        [(8, 18, 28, 255), (18, 48, 58, 255), (58, 108, 98, 255), (150, 180, 140, 255)],
        y_start=0, y_end=160,
    )).copy()
    _stars(sky, rng, 30, 50, [(200, 230, 220, 255)])
    _circle(sky, 78, 40, 12, (228, 240, 212, 255))
    _circle(sky, 83, 37, 10, (208, 226, 196, 255))

    far = _blank()
    hills = generate_periodic_horizon(LAYER_W, 34, [(2, 6.0, 0.0), (5, 3.0, 1.0)])
    _fill_terrain(far, hills, (30, 62, 62, 255))
    x = 0
    for w in _partition_widths(rng, LAYER_W, 8, 15):
        surface = LAYER_H - int(hills[(x + w // 2) % LAYER_W])
        _pine(far, x + w // 2, surface + 2, int(rng.integers(26, 46)),
              (30, 62, 62, 255), (30, 62, 62, 255))
        x += w

    mid = _blank()
    x = 0
    for w in _partition_widths(rng, LAYER_W, 22, 40):
        _pine(mid, x + w // 2, GROUND_Y + 4, int(rng.integers(56, 96)),
              (18, 40, 34, 255), (40, 30, 24, 255))
        x += w

    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, (12, 24, 16, 255))
    _rect(near, 0, GROUND_Y, LAYER_W, 1, (40, 84, 40, 255))
    for gx in range(0, LAYER_W, 3):
        h = int(rng.integers(1, 5))
        _rect(near, gx, GROUND_Y - h, 1, h, (34, 76, 34, 255))
    x = 0
    for w in _partition_widths(rng, LAYER_W, 50, 90):
        cx = x + w // 2
        _circle(near, cx, GROUND_Y - 4, 7, (22, 52, 28, 255))
        _circle(near, cx + 6, GROUND_Y - 2, 5, (28, 64, 32, 255))
        if rng.random() < 0.5:
            mx = cx + 14
            _rect(near, mx, GROUND_Y - 3, 1, 3, (220, 210, 190, 255))
            _rect(near, mx - 2, GROUND_Y - 5, 5, 2, (200, 40, 40, 255))
            _px(near, mx, GROUND_Y - 5, (250, 240, 230, 255))
        x += w
    return [sky, far, mid, near]


def _build_orbital_station(rng: np.random.Generator) -> list[np.ndarray]:
    sky = np.asarray(render_bayer_gradient(
        LAYER_W, LAYER_H,
        [(2, 2, 10, 255), (8, 10, 30, 255), (22, 20, 60, 255)],
        y_start=0, y_end=LAYER_H,
    )).copy()
    _stars(sky, rng, 220, LAYER_H, [(255, 255, 255, 255), (150, 160, 220, 255), (90, 90, 140, 255)])
    # Banded, dithered planet with a shadowed limb.
    pcx, pcy, pr = 224, 72, 50
    planet = render_bayer_gradient(
        2 * pr + 1, 2 * pr + 1,
        [(170, 100, 180, 255), (120, 70, 160, 255), (180, 120, 150, 255), (90, 50, 130, 255)],
    )
    parr = np.asarray(planet)
    bay = _bayer_tile(2 * pr + 1, 2 * pr + 1)
    for dy in range(-pr, pr + 1):
        for dx in range(-pr, pr + 1):
            d2 = dx * dx + dy * dy
            if d2 > pr * pr:
                continue
            shadow = (dx + 0.4 * dy) / pr
            col = parr[dy + pr, dx + pr]
            if shadow > 0.35 and bay[dy + pr, dx + pr] < (shadow - 0.35) * 2.0:
                col = (30, 18, 52, 255)
            sky[pcy + dy, (pcx + dx) % LAYER_W] = col

    far = _blank()
    x = 0
    for w in _partition_widths(rng, LAYER_W, 40, 80):
        bw = int(w * rng.uniform(0.4, 0.8))
        h = int(rng.integers(20, 50))
        top = 130 - h
        _rect(far, x, top, bw, h, (40, 46, 72, 255))
        _rect(far, x, top, bw, 1, (70, 78, 110, 255))
        ax = x + bw // 2
        _rect(far, ax, top - 10, 1, 10, (60, 66, 96, 255))
        _px(far, ax, top - 11, (255, 80, 80, 255))
        _rect(far, x + bw // 2 - 1, 130, 3, LAYER_H - 130, (34, 38, 60, 255))
        x += w
    _rect(far, 0, 128, LAYER_W, 3, (34, 38, 60, 255))

    mid = _blank()
    rail, rail2 = (72, 78, 104, 255), (112, 118, 144, 255)
    _rect(mid, 0, 96, LAYER_W, 3, rail)
    _rect(mid, 0, 96, LAYER_W, 1, rail2)
    _rect(mid, 0, 120, LAYER_W, 3, rail)
    for seg in range(0, LAYER_W, 40):
        for i in range(21):
            _rect(mid, seg + i, 99 + i, 2, 1, rail)
            _rect(mid, seg + 20 + i, 119 - i, 2, 1, rail)
    for px_ in range(0, LAYER_W, 80):
        _rect(mid, px_, 123, 6, LAYER_H - 123, (56, 60, 84, 255))
        _rect(mid, px_, 123, 1, LAYER_H - 123, rail2)

    near = _blank()
    _rect(near, 0, GROUND_Y, LAYER_W, LAYER_H - GROUND_Y, (60, 64, 86, 255))
    _rect(near, 0, GROUND_Y, LAYER_W, 1, (134, 142, 172, 255))
    for sx in range(0, LAYER_W, 32):
        _rect(near, sx, GROUND_Y + 1, 1, LAYER_H - GROUND_Y, (38, 40, 58, 255))
    for lx in range(16, LAYER_W, 64):
        _rect(near, lx, GROUND_Y + 2, 4, 2, (80, 222, 255, 255))
    for hx in range(0, LAYER_W, 160):
        for i in range(0, 48, 8):
            _rect(near, hx + i, LAYER_H - 5, 4, 3, (230, 190, 40, 255))
    return [sky, far, mid, near]


BIOMES = {
    "01_synth_city": (_build_synth_city, 101),
    "02_desert_highway": (_build_desert_highway, 202),
    "03_deep_forest": (_build_deep_forest, 303),
    "04_orbital_station": (_build_orbital_station, 404),
}


# ══════════════════════════════════════════════════════════════════════
# SPRITES  (ASCII grids built per frame, then compiled to strips)
# ══════════════════════════════════════════════════════════════════════

RUNNER_PALETTE: dict[str, RGBA] = {
    "K": (20, 16, 24, 255),     # outline
    "H": (250, 92, 142, 255),   # hair
    "S": (240, 190, 150, 255),  # skin
    "E": (20, 16, 24, 255),     # eye
    "J": (60, 182, 222, 255),   # jacket
    "j": (30, 110, 160, 255),   # jacket shadow / far arm
    "P": (60, 48, 96, 255),     # near leg
    "p": (38, 30, 62, 255),     # far leg
    "B": (240, 240, 240, 255),  # near boot
    "b": (160, 160, 176, 255),  # far boot
}

CRUISER_PALETTE: dict[str, RGBA] = {
    "K": (16, 14, 26, 255),
    "H": (200, 206, 222, 255),  # hull
    "D": (108, 114, 140, 255),  # hull underside
    "C": (60, 200, 232, 255),   # canopy
    "W": (232, 250, 255, 255),  # canopy glint
    "N": (255, 90, 122, 255),   # nose stripe
    "L": (255, 222, 90, 255),   # running light
    "G": (78, 78, 100, 255),    # thruster pod
    "F": (255, 204, 80, 255),   # flame core
    "f": (255, 110, 60, 255),   # flame tip
    "g": (120, 222, 255, 255),  # hover glow
}


class _Grid:
    def __init__(self, size: int = SPRITE_SIZE):
        self.size = size
        self.cells = [["."] * size for _ in range(size)]

    def put(self, x: int, y: int, ch: str) -> None:
        if 0 <= x < self.size and 0 <= y < self.size:
            self.cells[y][x] = ch

    def hline(self, x0: int, x1: int, y: int, ch: str) -> None:
        for x in range(x0, x1 + 1):
            self.put(x, y, ch)

    def line(self, x0: int, y0: int, x1: int, y1: int, ch: str, thick: int = 1) -> None:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            for t in range(thick):
                self.put(x0 + t, y0, ch)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def outline(self, ch: str = "K") -> None:
        filled = [[c != "." for c in row] for row in self.cells]
        for y in range(self.size):
            for x in range(self.size):
                if filled[y][x]:
                    continue
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < self.size and 0 <= ny < self.size and filled[ny][nx]:
                        self.cells[y][x] = ch
                        break

    def rows(self) -> list[str]:
        return ["".join(r) for r in self.cells]


def _limb(g: _Grid, ox: int, oy: int, a: float, b: float, l1: int, l2: int,
          ch: str, end_ch: str, thick: int) -> None:
    kx = ox + round(l1 * math.sin(a))
    ky = oy + round(l1 * math.cos(a))
    ex = kx + round(l2 * math.sin(b))
    ey = min(ky + round(l2 * math.cos(b)), g.size - 2)
    g.line(ox, oy, kx, ky, ch, thick)
    g.line(kx, ky, ex, ey, ch, thick)
    g.hline(ex, ex + thick, ey, end_ch)


def _build_runner_frames(n_frames: int = 6) -> list[list[str]]:
    frames = []
    for i in range(n_frames):
        phi = 2.0 * math.pi * i / n_frames
        bob = 1 if i % (n_frames // 2) == 0 else 0
        g = _Grid()
        hip_x, hip_y = 10, 15 + bob
        sh_x, sh_y = 11, 10 + bob

        def leg(p: float, ch: str, boot: str) -> None:
            a = 0.65 * math.sin(p)
            b = a - 1.1 * max(0.0, math.cos(p))
            _limb(g, hip_x, hip_y, a, b, 3, 4, ch, boot, thick=2)

        def arm(p: float, ch: str) -> None:
            a = -0.8 * math.sin(p)
            _limb(g, sh_x, sh_y, a, a + 1.4, 3, 2, ch, "S", thick=1)

        arm(phi + math.pi, "j")
        leg(phi + math.pi, "p", "b")
        # Torso
        for y in range(9 + bob, 15 + bob):
            g.hline(9, 13, y, "J")
            g.put(9, y, "j")
        g.hline(9, 13, 15 + bob, "P")
        # Head
        top = 2 + bob
        g.hline(9, 13, top, "H")
        g.hline(8, 14, top + 1, "H")
        g.hline(8, 9, top + 2, "H")
        g.hline(10, 14, top + 2, "S")
        g.put(8, top + 3, "H")
        g.hline(9, 14, top + 3, "S")
        g.put(13, top + 3, "E")
        g.put(8, top + 4, "H")
        g.hline(9, 14, top + 4, "S")
        g.hline(9, 13, top + 5, "S")
        g.put(11, top + 6, "S")
        g.put(7, top + 2, "H")   # windswept hair
        g.put(6, top + 3, "H")
        leg(phi, "P", "B")
        arm(phi, "J")
        g.outline("K")
        frames.append(g.rows())
    return frames


_CRUISER_HULL = [
    "..........CCCC",
    ".........CWWCCC",
    "....HHHHHHHHHHHHHHH",
    "..HHHHHHHHHHHHHHHHHHHN",
    ".DDDDDDDDDDDDDDDDDDDDD",
    "..DDDDDDDDDDDDDDDDDDD",
    "....DDDDDDDDDDDDDDD",
    "......GG......GG",
]


def _build_cruiser_frames(n_frames: int = 6) -> list[list[str]]:
    bobs = [0, 0, 1, 1, 1, 0]
    frames = []
    for i in range(n_frames):
        g = _Grid()
        top = 9 + bobs[i % len(bobs)]
        for r, row in enumerate(_CRUISER_HULL):
            for c, ch in enumerate(row):
                if ch != ".":
                    g.put(c + 1, top + r, ch)
        # Running lights chase along the underside.
        for k in range(4):
            g.put(5 + k * 4, top + 5, "L" if (k + i) % 4 == 0 else "D")
        # Rear thruster flame flicker.
        flame = 1 + (i % 2)
        for r in (3, 4):
            rear = len(_CRUISER_HULL[r]) - len(_CRUISER_HULL[r].lstrip(".")) + 1
            g.put(rear - 1, top + r, "F")
            for k in range(flame):
                g.put(rear - 2 - k, top + r, "f")
        # Hover glow under each pod.
        glow = 1 + ((i + 1) % 2)
        for gx in (7, 8, 15, 16):
            for k in range(glow):
                g.put(gx, top + 8 + k, "g")
        g.outline("K")
        frames.append(g.rows())
    return frames


# ══════════════════════════════════════════════════════════════════════
# TEST AUDIO
# ══════════════════════════════════════════════════════════════════════

def generate_synth_track(path: str, bpm: float = 120.0, duration: float = 4.0,
                         sr: int = 22050) -> None:
    """Writes a mono 16-bit WAV: kick on every beat, 55 Hz bass on off-beats, hats on 8ths."""
    if not math.isfinite(bpm) or bpm <= 0:
        raise ValueError(f"bpm must be positive, got {bpm!r}")
    n = int(sr * duration)
    out = np.zeros(n, dtype=np.float64)
    beat = 60.0 / bpm
    rng = np.random.default_rng(7)

    def add(start: float, sig: np.ndarray) -> None:
        i0 = int(start * sr)
        i1 = min(i0 + len(sig), n)
        if i0 < n:
            out[i0:i1] += sig[: i1 - i0]

    kick_t = np.arange(int(0.3 * sr)) / sr
    kick_f = 45 + 75 * np.exp(-kick_t * 30)
    kick = np.sin(2 * np.pi * np.cumsum(kick_f) / sr) * np.exp(-kick_t * 9)
    bass_t = np.arange(int(beat * 0.45 * sr)) / sr
    bass = 0.5 * np.sin(2 * np.pi * 55 * bass_t) * np.exp(-bass_t * 4)
    hat = 0.12 * rng.standard_normal(int(0.03 * sr)) * np.exp(-np.arange(int(0.03 * sr)) / (0.006 * sr))

    b = 0.0
    while b < duration:
        add(b, kick)
        add(b + beat / 2, bass)
        add(b + beat / 4, hat)
        add(b + 3 * beat / 4, hat)
        b += beat

    out = out / max(np.max(np.abs(out)), 1e-9) * 0.85
    pcm = (out * 32767).astype(np.int16)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


# ══════════════════════════════════════════════════════════════════════
# STARTER PACK
# ══════════════════════════════════════════════════════════════════════

def build_biome_layers(name: str) -> list[Image.Image]:
    """Builds the 4 RGBA layer images for one of the named starter biomes."""
    builder, seed = BIOMES[name]
    arrays = builder(np.random.default_rng(seed))
    return [Image.fromarray(a, "RGBA") for a in arrays]


def generate_all_starter_assets(scenes_root: str = "./scenes", sprites_root: str = "./sprites") -> None:
    """
    Generates 4 complete 4-layer `640x180` seamless biome folders (`01_synth_city`,
    `02_desert_highway`, `03_deep_forest`, `04_orbital_station`), saves `_preview_composite.png`
    in each, and compiles 2 6-frame ASCII sprite strips (`character_run.png`, `hover_cruiser.png`).
    """
    scenes = Path(scenes_root)
    sprites = Path(sprites_root)
    for name in BIOMES:
        scene_dir = scenes / name
        scene_dir.mkdir(parents=True, exist_ok=True)
        for img, fname in zip(build_biome_layers(name), LAYER_NAMES):
            img.save(scene_dir / fname)
        render_scene_preview_composite(str(scene_dir), str(scene_dir / PREVIEW_NAME), scale=2)

    sprites.mkdir(parents=True, exist_ok=True)
    compile_ascii_sprite_strip(_build_runner_frames(), RUNNER_PALETTE).save(sprites / "character_run.png")
    compile_ascii_sprite_strip(_build_cruiser_frames(), CRUISER_PALETTE).save(sprites / "hover_cruiser.png")


if __name__ == "__main__":
    here = Path(__file__).parent
    generate_all_starter_assets(str(here / "scenes"), str(here / "sprites"))
    print(f"Starter assets written to {here / 'scenes'} and {here / 'sprites'}")
