"""
parallax_orbits.py — pixel-art moons from a three-body choreography.

Loads the choreography written by orbit_visualizer (per-frame moon positions in
cover-art pixels plus every on-beat collision) and draws the moons as dithered
pixel discs on the 320x180 canvas, with a pixel flash and sparks on each hit.
Use it as the engine's `after_sky` hook so moons pass behind the scenery.
"""

import math
from pathlib import Path

import numpy as np
from PIL import Image

BAYER = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) + 0.5) / 16

# (shadow, body, highlight) per moon, sampled from the cover
MOON_COLORS = [
    ((104, 48, 18), (153, 76, 29), (184, 104, 50)),     # big orange moon
    ((132, 94, 56), (176, 132, 82), (204, 166, 116)),   # cream moon
    ((124, 86, 50), (158, 112, 69), (190, 148, 102)),   # pale moon
]
FLASH = (248, 232, 196)
SPARK = [(248, 220, 170), (220, 150, 80), (255, 244, 220)]


def disc_sprite(r: int, colors, seed=0, light=(-0.6, -0.7)) -> np.ndarray:
    """Pixel-perfect disc of radius r, Bayer-shaded from `light`, with a few crater pixels."""
    d = 2 * r + 1
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    inside = xx * xx + yy * yy <= r * r + r * 0.8
    lx, ly = light
    nx, ny = xx / max(r, 1), yy / max(r, 1)
    lit = np.clip(0.5 - 0.6 * (nx * lx + ny * ly), 0, 1)          # 0 = lit, 1 = shadow
    bayer = np.tile(BAYER, (d // 4 + 1, d // 4 + 1))[:d, :d]
    shadow, body, hi = (np.array(c + (255,), np.uint8) for c in colors)
    out = np.zeros((d, d, 4), np.uint8)
    out[inside] = body
    out[inside & (lit > 0.78 + 0.18 * bayer)] = shadow
    out[inside & (lit < 0.14 + 0.12 * bayer)] = hi
    rng = np.random.default_rng(seed)
    for _ in range(max(1, r // 4)):
        cx, cy = rng.integers(-r // 2, r // 2 + 1, 2)
        if inside[cy + r, cx + r]:
            out[cy + r, cx + r] = shadow
            if r > 12 and inside[cy + r, cx + r + 1]:
                out[cy + r, cx + r + 1] = shadow
    return out


class OrbitOverlay:
    """Callable `after_sky(canvas, t)` hook drawing the moons for song time t."""

    def __init__(self, npz_path, scale=0.1, origin=(1500.0, 760.0), anchor=(160.0, 56.0)):
        with np.load(Path(npz_path)) as z:
            self.frame_t = z["frame_t"]
            self.pos = z["pos"]                                   # [frames, n, 2] art px
            self.radii = z["radii"]
            self.hits = z["hits"]                                 # t, i, j, x, y, strength
        if len(self.frame_t) == 0:
            raise ValueError(f"choreography has no frames: {npz_path}")
        self.hit_t = self.hits[:, 0] if len(self.hits) else np.zeros(0)
        self.scale = scale
        self.origin = np.asarray(origin, float)
        self.anchor = np.asarray(anchor, float)
        self.r_px = [max(1, int(round(r * scale))) for r in self.radii]
        self.discs = [disc_sprite(r, MOON_COLORS[k % 3], seed=k) for k, r in enumerate(self.r_px)]
        # brightened copies shown for the first frames after a hit
        self.flash_discs = [disc_sprite(r, tuple(tuple(int(0.5 * a + 0.5 * b) for a, b in zip(c, FLASH))
                                                 for c in MOON_COLORS[k % 3]), seed=k)
                            for k, r in enumerate(self.r_px)]

    def to_base(self, p):
        return (np.asarray(p, float) - self.origin) * self.scale + self.anchor

    def positions(self, t):
        if len(self.frame_t) == 0:
            return np.zeros((0, 2), dtype=float)
        if len(self.frame_t) == 1:
            return self.to_base(self.pos[0])
        f = np.clip(t, self.frame_t[0], self.frame_t[-1])
        i = int(np.searchsorted(self.frame_t, f, side="right")) - 1
        i = min(max(i, 0), len(self.frame_t) - 2)
        u = (f - self.frame_t[i]) / max(self.frame_t[i + 1] - self.frame_t[i], 1e-9)
        p = self.pos[i] * (1 - u) + self.pos[i + 1] * u
        return self.to_base(p)

    def recent_hits(self, t, window=0.6):
        lo, hi = np.searchsorted(self.hit_t, [t - window, t + 1e-9])
        return [(t - self.hits[k, 0], k) for k in range(lo, hi)]

    def __call__(self, canvas: Image.Image, t: float) -> None:
        arr = np.asarray(canvas).copy()
        P = self.positions(t)
        hits = self.recent_hits(t)
        flashing = {int(self.hits[k, c]) for dt, k in hits if dt < 0.08 for c in (1, 2)}
        for b in range(len(P)):
            disc = self.flash_discs[b] if b in flashing else self.discs[b]
            r = self.r_px[b]
            self._blit(arr, disc, int(round(P[b, 0])) - r, int(round(P[b, 1])) - r)
        for dt, k in hits:
            self._burst(arr, dt, k)
        canvas.paste(Image.fromarray(arr, "RGBA"))

    # ------------------------------------------------------------------
    @staticmethod
    def _blit(arr, spr, x, y):
        H, W = arr.shape[:2]
        h, w = spr.shape[:2]
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
        if x1 <= x0 or y1 <= y0:
            return
        s = spr[y0 - y:y1 - y, x0 - x:x1 - x]
        m = s[..., 3] > 0
        arr[y0:y1, x0:x1][m] = s[m]

    def _burst(self, arr, dt, k):
        H, W = arr.shape[:2]
        _, _, _, hx, hy, strength = self.hits[k]
        cx, cy = self.to_base((hx, hy))
        cx, cy = int(round(cx)), int(round(cy))
        col = np.array(FLASH + (255,), np.uint8)

        def put(x, y, c=col):
            if 0 <= x < W and 0 <= y < H:
                arr[y, x] = c

        if dt < 0.1:                                       # 3-frame star flash
            n = 3 + int(2 * min(strength, 1.0))
            for d in range(-n, n + 1):
                put(cx + d, cy)
                put(cx, cy + d)
            for d in (-1, 1):
                put(cx + d, cy + d)
                put(cx + d, cy - d)
        if dt < 0.35:                                      # expanding dithered ring
            R = 2 + dt / 0.35 * (6 + 6 * min(strength, 1.0))
            fade = dt / 0.35
            for a in np.linspace(0, 2 * math.pi, int(8 * R) + 8, endpoint=False):
                x, y = int(round(cx + R * math.cos(a))), int(round(cy + R * math.sin(a)))
                if BAYER[y % 4, x % 4] > fade:
                    put(x, y)
        # sparks: integer-position pixels flying out, dropping out as they age
        rng = np.random.default_rng(int(k) * 7919)
        n = 6 + int(8 * min(strength, 1.2))
        ang = rng.uniform(0, 2 * math.pi, n)
        sp = rng.uniform(14, 40, n)
        life = rng.uniform(0.3, 0.6, n)
        cols = rng.integers(0, len(SPARK), n)
        for a, s, l, c in zip(ang, sp, life, cols):
            if dt >= l:
                continue
            travel = s * (1 - math.exp(-3 * dt))
            x = int(round(cx + math.cos(a) * travel))
            y = int(round(cy + math.sin(a) * travel + 6 * dt * dt))
            if BAYER[y % 4, x % 4] > dt / l * 0.9:
                put(x, y, np.array(SPARK[c] + (255,), np.uint8))
