#!/usr/bin/env python3
"""
Stellar Theory — Parallax Engine
Audio analysis (librosa), deterministic pixel-art compositor, CRT/chroma
finishing, and the Pygame live preview + FFmpeg export runners.
"""

import collections
import math
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, TypedDict

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FALLBACK_BPM = 120.0
BASS_THRESHOLD = 0.55
CHROMA_BASS_THRESHOLD = 0.5
FONT_SEARCH_DIRS = (
    Path(__file__).parent,
    Path(__file__).parent / "fonts",
    Path.home() / "Library" / "Fonts",
    Path("/Library/Fonts"),
)


class LayerData(TypedDict):
    data: np.ndarray        # Shape: (base_h, scaled_w, 4), dtype: uint8
    ratio: float            # Relative scroll speed multiplier (0.0 for sky, increasing to 1.0+ for foreground)


class AudioAnalysisData(TypedDict):
    duration: float
    bpm: float
    beat_times: np.ndarray  # 1D array of beat timestamps in seconds
    bass_norm: np.ndarray   # 1D normalized [0.0, 1.0] sub-bass energy envelope
    bass_times: np.ndarray  # 1D array of frame timestamps corresponding to bass_norm


@dataclass
class VisualizerConfig:
    """Configuration parameters governing canvas geometry, musical sync, and shaders."""
    base_w: int = 320
    base_h: int = 180
    scale: int = 6
    fps: int = 24
    beats_per_cycle: float = 2.0
    beats_per_scene: int = 16
    stride_pixels: int = 16
    bass_freq_cutoff: float = 160.0
    bass_sensitivity: float = 1.3
    enable_screen_bump: bool = True
    enable_chroma: bool = True
    enable_crt: bool = True
    scanline_darkness: float = 0.28
    vignette_strength: float = 0.15
    show_hud: bool = True
    track_title: str = "RETRO VISUALIZER"
    font_path: str = "PressStart2P-Regular.ttf"
    ground_y: int = 160
    # [(start_seconds, scene_index), ...]; overrides beats_per_scene cycling when set
    scene_schedule: Optional[list[tuple[float, int]]] = None
    transition_beats: float = 0.0      # dithered dissolve into each new scene (0 = hard cut)

    @property
    def out_w(self) -> int:
        """Target output width in pixels (base_w * scale)."""
        return self.base_w * self.scale

    @property
    def out_h(self) -> int:
        """Target output height in pixels (base_h * scale)."""
        return self.base_h * self.scale


# ══════════════════════════════════════════════════════════════════════
# ASSET LOADING
# ══════════════════════════════════════════════════════════════════════

def parallax_ratios(n_layers: int) -> list[float]:
    """Exponential speed ratios: back layer static, each nearer layer twice as fast, front = 1.0."""
    if n_layers <= 1:
        return [1.0] * n_layers
    return [0.0] + [2.0 ** (i - (n_layers - 1)) for i in range(1, n_layers)]


def _load_layer(path: Path, base_w: int, base_h: int) -> np.ndarray:
    img = Image.open(path).convert("RGBA")
    if img.height != base_h:
        new_w = max(1, round(img.width * base_h / img.height))
        img = img.resize((new_w, base_h), Image.Resampling.NEAREST)
    arr = np.asarray(img)
    if arr.shape[1] < base_w:
        arr = np.tile(arr, (1, math.ceil(base_w / arr.shape[1]), 1))
    return np.ascontiguousarray(arr)


def load_scenes(scenes_dir: str, base_w: int, base_h: int) -> list[list[LayerData]]:
    """
    Scans subdirectories in `scenes_dir`. For each subdirectory, loads sorted `.png` files,
    converts to RGBA, resizes height to `base_h` via NEAREST neighbor while preserving aspect
    ratio (tiling horizontally if width < `base_w`), and assigns exponential parallax speed ratios.
    Files starting with '_' (e.g. `_preview_composite.png`) are skipped.
    """
    root = Path(scenes_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"scenes folder not found: {scenes_dir}")
    scenes: list[list[LayerData]] = []
    for scene_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        paths = sorted(p for p in scene_dir.glob("*.png") if not p.name.startswith("_"))
        if not paths:
            continue
        ratios = parallax_ratios(len(paths))
        scenes.append([
            {"data": _load_layer(p, base_w, base_h), "ratio": r}
            for p, r in zip(paths, ratios)
        ])
    if not scenes:
        raise ValueError(f"no scene subfolders with .png layers found in {scenes_dir}")
    return scenes


@dataclass
class SceneMeta:
    """Optional per-scene settings from `<scene>/scene.json` (plus `_sprite.png`)."""
    sprite_frames: Optional[list[Image.Image]] = None   # overrides the global sprite
    orbit: bool = True                                   # draw the after_sky overlay
    hud: bool = True


def load_scene_meta(scenes_dir: str) -> list[SceneMeta]:
    """One SceneMeta per scene, in the same order as `load_scenes`."""
    import json
    metas = []
    for scene_dir in sorted(p for p in Path(scenes_dir).iterdir() if p.is_dir()):
        if not any(not p.name.startswith("_") for p in scene_dir.glob("*.png")):
            continue
        info = {}
        if (scene_dir / "scene.json").is_file():
            info = json.loads((scene_dir / "scene.json").read_text())
        if "sprite" in info:
            sprite = info["sprite"]
            if not sprite:
                frames = []                      # explicit null / "" / false -> no sprite
            else:
                frames = load_sprite_strip(str(scene_dir / sprite), info.get("sprite_frames"))
        elif (scene_dir / "_sprite.png").is_file():
            frames = load_sprite_strip(str(scene_dir / "_sprite.png"), info.get("sprite_frames"))
        else:
            frames = None                        # omitted -> inherit global sprite
        metas.append(SceneMeta(sprite_frames=frames, orbit=bool(info.get("orbit", True)),
                               hud=bool(info.get("hud", True))))
    return metas


def load_sprite_strip(path: Optional[str], num_frames: Optional[int] = None, scale: int = 1) -> list[Image.Image]:
    """
    Loads a horizontal PNG sprite strip and slices it into `num_frames` individual RGBA PIL Images.
    If `num_frames` is None, infers frame count assuming square frames (width // height).
    """
    if not path:
        return []
    if num_frames is not None and num_frames <= 0:
        raise ValueError(f"sprite_frames must be positive, got {num_frames}")
    strip = Image.open(path).convert("RGBA")
    if num_frames is not None:
        if num_frames > strip.width:
            raise ValueError(f"sprite_frames ({num_frames}) exceeds strip width ({strip.width})")
        n = num_frames
    else:
        n = max(1, strip.width // strip.height)
    fw = strip.width // n
    frames = []
    for i in range(n):
        f = strip.crop((i * fw, 0, (i + 1) * fw, strip.height))
        if scale != 1:
            f = f.resize((f.width * scale, f.height * scale), Image.Resampling.NEAREST)
        frames.append(f)
    return frames


def load_font(font_path: Optional[str], size: int = 8) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Loads a TrueType bitmap-style font if available; falls back gracefully to PIL's bitmap font."""
    if font_path:
        candidates = [Path(font_path)] + [d / Path(font_path).name for d in FONT_SEARCH_DIRS]
        for c in candidates:
            if c.is_file():
                try:
                    return ImageFont.truetype(str(c), size)
                except OSError:
                    pass
    return ImageFont.load_default_imagefont()


# ══════════════════════════════════════════════════════════════════════
# AUDIO ANALYSIS
# ══════════════════════════════════════════════════════════════════════

def analyze_audio(
    audio_path: str,
    cutoff_hz: float = 160.0,
    progress_cb: Optional[Callable[[str], None]] = None
) -> AudioAnalysisData:
    """
    Loads audio at 22050 Hz via librosa, extracts global tempo (BPM) and beat timestamps,
    and computes a normalized low-frequency Mel-spectrogram envelope below `cutoff_hz`.
    """
    import librosa

    def report(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    sr, hop = 22050, 512
    report(f"Loading audio: {Path(audio_path).name}")
    y, sr = librosa.load(audio_path, sr=sr, mono=True)
    if len(y) == 0:
        raise ValueError(f"audio file is empty: {audio_path}")
    duration = float(len(y) / sr)

    report("Detecting tempo and beats…")
    tempo, beat_times = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop, units="time")
    bpm = float(np.atleast_1d(tempo)[0]) if np.size(tempo) else 0.0
    if not np.isfinite(bpm) or bpm <= 0:
        bpm = FALLBACK_BPM
    beat_times = np.asarray(beat_times, dtype=np.float64)
    if beat_times.size == 0:
        beat_times = np.arange(0.0, max(duration, 60.0 / bpm), 60.0 / bpm)

    report(f"Extracting sub-bass envelope (< {cutoff_hz:.0f} Hz)…")
    n_mels, fmax = 128, 8000.0
    mel = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=n_mels, fmax=fmax, hop_length=hop)
    freqs = librosa.mel_frequencies(n_mels=n_mels, fmax=fmax)
    band = mel[freqs <= cutoff_hz]
    if band.shape[0] == 0:
        band = mel[:2]
    energy = np.log1p(band.mean(axis=0) * 100.0)
    ref = float(np.percentile(energy, 98)) if energy.size else 0.0
    if ref > 1e-9:
        bass_norm = np.clip(energy / ref, 0.0, 1.0)
    else:
        bass_norm = np.zeros_like(energy)
    bass_times = librosa.frames_to_time(np.arange(len(bass_norm)), sr=sr, hop_length=hop)

    report(f"Analysis done: {bpm:.1f} BPM, {len(beat_times)} beats, {duration:.1f}s")
    return {
        "duration": duration,
        "bpm": bpm,
        "beat_times": beat_times,
        "bass_norm": bass_norm.astype(np.float32),
        "bass_times": np.asarray(bass_times, dtype=np.float64),
    }


def save_analysis(audio_data: AudioAnalysisData, path: str) -> None:
    """Persists analysis results (.npz) so another process can skip librosa."""
    np.savez(path, **{k: np.asarray(v) for k, v in audio_data.items()})


def load_analysis(path: str) -> AudioAnalysisData:
    with np.load(path) as z:
        return {
            "duration": float(z["duration"]),
            "bpm": float(z["bpm"]),
            "beat_times": z["beat_times"].astype(np.float64),
            "bass_norm": z["bass_norm"].astype(np.float32),
            "bass_times": z["bass_times"].astype(np.float64),
        }


def get_bass_intensity(current_time: float, audio_data: AudioAnalysisData, sensitivity: float) -> float:
    """Returns thresholded and scaled bass intensity >= 0.0 at `current_time` (0 = quiet, ~1 = hit)."""
    times, norm = audio_data["bass_times"], audio_data["bass_norm"]
    if len(times) == 0:
        return 0.0
    v = float(np.interp(current_time, times, norm)) * sensitivity
    return max(0.0, (v - BASS_THRESHOLD) / (1.0 - BASS_THRESHOLD))


def beat_position(t: float, audio_data: AudioAnalysisData) -> float:
    """Fractional beat index at time `t` (first detected beat = 0.0), extrapolated at both ends."""
    beats = audio_data["beat_times"]
    period = 60.0 / (audio_data["bpm"] or FALLBACK_BPM)
    if len(beats) == 0:
        return t / period
    if t < beats[0]:
        return (t - beats[0]) / period
    i = int(np.searchsorted(beats, t, side="right")) - 1
    if i >= len(beats) - 1:
        return (len(beats) - 1) + (t - beats[-1]) / period
    return i + (t - beats[i]) / max(beats[i + 1] - beats[i], 1e-9)


def time_of_beat(b: float, audio_data: AudioAnalysisData) -> float:
    """Inverse of `beat_position`: song time of fractional beat index `b`."""
    beats = audio_data["beat_times"]
    period = 60.0 / (audio_data["bpm"] or FALLBACK_BPM)
    if len(beats) == 0:
        return b * period
    if b <= 0:
        return beats[0] + b * period
    if b >= len(beats) - 1:
        return beats[-1] + (b - (len(beats) - 1)) * period
    i = int(math.floor(b))
    return beats[i] + (b - i) * (beats[i + 1] - beats[i])


def scene_index_at(t: float, audio_data: AudioAnalysisData, cfg: VisualizerConfig, n_scenes: int) -> int:
    """Scene to show at `t`: follows `cfg.scene_schedule` if set, otherwise advances every
    `beats_per_scene` beats, cycling through all scenes."""
    if n_scenes <= 1:
        return 0
    if cfg.scene_schedule:
        idx = cfg.scene_schedule[0][1]
        for start, i in cfg.scene_schedule:
            if t >= start:
                idx = i
        return idx % n_scenes
    beats = max(beat_position(t, audio_data), 0.0)
    return int(beats // max(cfg.beats_per_scene, 1)) % n_scenes


def next_scene_change(t: float, audio_data: AudioAnalysisData, cfg: VisualizerConfig,
                      n_scenes: int) -> Optional[tuple[float, int]]:
    """(time, scene_index) of the first scene change after `t`, or None."""
    if n_scenes <= 1:
        return None
    if cfg.scene_schedule:
        cur = scene_index_at(t, audio_data, cfg, n_scenes)
        for start, i in cfg.scene_schedule:
            if start > t and i % n_scenes != cur:
                return start, i % n_scenes
        return None
    bps = max(cfg.beats_per_scene, 1)
    b = max(beat_position(t, audio_data), 0.0)
    nb = (math.floor(b / bps) + 1) * bps
    return time_of_beat(nb, audio_data), int(nb // bps) % n_scenes


def dither_mix(a: Image.Image, b: Image.Image, progress: float) -> Image.Image:
    """Bayer 4x4 threshold dissolve: pixels switch from `a` to `b` as progress goes 0 -> 1."""
    if progress <= 0:
        return a
    if progress >= 1:
        return b
    A, B = np.asarray(a), np.asarray(b)
    h, w = A.shape[:2]
    bayer = np.tile((np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
                              np.float32) + 0.5) / 16, (h // 4 + 1, w // 4 + 1))[:h, :w]
    out = np.where((bayer < progress)[..., None], B, A)
    return Image.fromarray(np.ascontiguousarray(out), a.mode)


# ══════════════════════════════════════════════════════════════════════
# COMPOSITOR
# ══════════════════════════════════════════════════════════════════════

def create_crt_mask(w: int, h: int, darkness: float, vignette_strength: float) -> np.ndarray:
    """
    Pre-computes a (h, w, 1) float32 multiplier array combining horizontal scanlines
    (every 3rd row darkened) and a radial distance vignette.
    """
    mask = np.ones((h, w), dtype=np.float32)
    mask[2::3, :] *= 1.0 - darkness
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = (xx - (w - 1) / 2) / ((w - 1) / 2 or 1)
    dy = (yy - (h - 1) / 2) / ((h - 1) / 2 or 1)
    r2 = (dx * dx + dy * dy) / 2.0          # 0 at centre, 1 at the corners
    mask *= 1.0 - vignette_strength * r2
    mask = np.clip(mask, 0.0, 1.0)
    return mask[..., None]


def scroll_px_per_sec(audio_data: AudioAnalysisData, cfg: VisualizerConfig) -> float:
    """Foreground (ratio 1.0) scroll speed: `stride_pixels` per animation cycle of `beats_per_cycle` beats."""
    bpm = audio_data["bpm"] or FALLBACK_BPM
    return cfg.stride_pixels * (bpm / 60.0) / max(cfg.beats_per_cycle, 1e-6)


def _draw_hud(img: Image.Image, t: float, audio_data: AudioAnalysisData, cfg: VisualizerConfig,
              font: ImageFont.ImageFont | ImageFont.FreeTypeFont, bass: float) -> None:
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"                      # no antialiasing: text stays on the pixel grid
    shadow, ink, accent = (16, 10, 24, 255), (248, 236, 200, 255), (255, 170, 60, 255)

    def text(x: int, y: int, s: str, fill) -> None:
        draw.text((x + 1, y + 1), s, font=font, fill=shadow)
        draw.text((x, y), s, font=font, fill=fill)

    text(6, 5, cfg.track_title.upper(), ink)
    bpm_s = f"{audio_data['bpm']:.0f} BPM"
    bpm_w = int(draw.textlength(bpm_s, font=font))
    text(cfg.base_w - bpm_w - 6, 5, bpm_s, accent)
    mm, ss = divmod(int(max(t, 0.0)), 60)
    text(6, 16, f"{mm:02d}:{ss:02d}", ink)
    # Bass meter: 10 cells, lit by current intensity.
    lit = min(10, int(round(min(bass, 1.0) * 10)))
    for i in range(10):
        x = cfg.base_w - 6 - (10 - i) * 4
        col = accent if i < lit else (60, 44, 70, 255)
        draw.rectangle((x, 18, x + 2, 21), fill=col)


def render_frame(
    layers: list[LayerData],
    sprite_frames: list[Image.Image],
    audio_data: AudioAnalysisData,
    t: float,
    cfg: VisualizerConfig,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    after_sky: Optional[Callable[[Image.Image, float], None]] = None,
    show_hud: Optional[bool] = None,
) -> Image.Image:
    """
    Pure compositor for timestamp `t`: returns the native (base_w, base_h) RGBA image.
    Layer offsets are integer pixels computed directly from `t`, so output never drifts.
    `after_sky(canvas, t)` (optional) draws between the first (sky) layer and the rest,
    so its objects sit behind the scenery. `show_hud` overrides `cfg.show_hud`.
    """
    w, h = cfg.base_w, cfg.base_h
    speed = scroll_px_per_sec(audio_data, cfg)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    for li, layer in enumerate(layers):
        if li == 1 and after_sky is not None:
            after_sky(canvas, t)
        data = layer["data"]
        lw = data.shape[1]
        offset = int(round(t * speed * layer["ratio"])) % lw
        rolled = np.roll(data, -offset, axis=1)[:h, :w]
        canvas.alpha_composite(Image.fromarray(np.ascontiguousarray(rolled), "RGBA"))
    if len(layers) == 1 and after_sky is not None:
        after_sky(canvas, t)

    beat = beat_position(t, audio_data)
    if sprite_frames:
        n = len(sprite_frames)
        idx = int(math.floor(beat / max(cfg.beats_per_cycle, 1e-6) * n)) % n
        sprite = sprite_frames[idx]
        sx = w // 5 - sprite.width // 2
        sy = cfg.ground_y - sprite.height
        if sx + sprite.width > 0 and sy + sprite.height > 0 and sx < w and sy < h:
            canvas.alpha_composite(
                sprite,
                dest=(max(sx, 0), max(sy, 0)),
                source=(max(-sx, 0), max(-sy, 0)),
            )

    bass = get_bass_intensity(t, audio_data, cfg.bass_sensitivity)
    if cfg.enable_screen_bump:
        bump = min(int(round(bass * 3)), 4)
        if bump > 0:
            # Kick the scene up; the vacated bottom rows repeat the (solid) ground row.
            arr = np.asarray(canvas)
            arr = np.concatenate([arr[bump:], np.repeat(arr[-1:], bump, axis=0)], axis=0)
            canvas = Image.fromarray(arr, "RGBA")

    if cfg.show_hud if show_hud is None else show_hud:
        _draw_hud(canvas, t, audio_data, cfg, font, bass)
    return canvas


def render_scene_at(
    scenes: list[list[LayerData]],
    sprites: list[Image.Image],
    audio_data: AudioAnalysisData,
    t: float,
    cfg: VisualizerConfig,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    metas: Optional[list[SceneMeta]] = None,
    after_sky: Optional[Callable[[Image.Image, float], None]] = None,
) -> Image.Image:
    """Picks the scene for `t` (with per-scene sprite / overlay / HUD settings) and, within
    `transition_beats` before a scene change, dithers into the incoming scene."""
    n = len(scenes)

    def one(idx: int) -> Image.Image:
        meta = metas[idx] if metas and idx < len(metas) else SceneMeta()
        spr = meta.sprite_frames if meta.sprite_frames is not None else sprites
        hook = after_sky if meta.orbit else None
        hud = cfg.show_hud and meta.hud
        return render_frame(scenes[idx], spr, audio_data, t, cfg, font, after_sky=hook, show_hud=hud)

    cur = scene_index_at(t, audio_data, cfg, n)
    img = one(cur)
    if cfg.transition_beats > 0:
        nxt = next_scene_change(t, audio_data, cfg, n)
        if nxt is not None:
            change_t, idx = nxt
            dur = cfg.transition_beats * 60.0 / (audio_data["bpm"] or FALLBACK_BPM)
            if change_t - t < dur and idx != cur:
                img = dither_mix(img, one(idx), 1.0 - (change_t - t) / dur)
    return img


def finalize_export_frame(
    img: Image.Image,
    cfg: VisualizerConfig,
    crt_mask: Optional[np.ndarray] = None,
    bass: float = 0.0,
) -> bytes:
    """
    Upscales a base frame via NEAREST to (out_w, out_h), applies RGB chromatic aberration
    on strong bass hits (red/blue split by one whole base pixel so the grid is preserved)
    and `crt_mask`, and returns raw `rgb24` bytes ready for FFmpeg stdin.
    """
    big = img.convert("RGB").resize((cfg.out_w, cfg.out_h), Image.Resampling.NEAREST)
    arr = np.asarray(big)
    if cfg.enable_chroma and bass > CHROMA_BASS_THRESHOLD:
        s = cfg.scale
        out = arr.copy()
        out[:, :-s, 0] = arr[:, s:, 0]
        out[:, s:, 2] = arr[:, :-s, 2]
        arr = out
    if cfg.enable_crt and crt_mask is not None:
        arr = (arr * crt_mask).astype(np.uint8)
    return np.ascontiguousarray(arr).tobytes()


# ══════════════════════════════════════════════════════════════════════
# TIME SLICES
# ══════════════════════════════════════════════════════════════════════

_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)\s*$")


def _parse_time(s: str) -> float:
    m = _TIME_RE.match(s)
    if not m:
        raise ValueError(f"malformed time {s!r}; use SS, MM:SS or H:MM:SS")
    a, b, sec = m.groups()
    parts = [int(x) for x in (a, b) if x is not None]
    total = float(sec)
    if len(parts) == 1:
        total += parts[0] * 60
    elif len(parts) == 2:
        total += parts[0] * 3600 + parts[1] * 60
    return total


def parse_slice_string(slice_str: Optional[str], max_duration: float) -> tuple[float, float]:
    """
    Parses a time range string ('MM:SS-MM:SS' or 'SS-SS') into validated (start_sec, end_sec) floats.
    None/empty means the whole track. The end is clamped to `max_duration`.
    Raises ValueError on malformed syntax or if start_sec >= end_sec.
    """
    if slice_str is None or not slice_str.strip():
        return 0.0, float(max_duration)
    parts = slice_str.split("-")
    if len(parts) != 2:
        raise ValueError(f"malformed slice {slice_str!r}; expected START-END, e.g. 0:30-1:15")
    start, end = _parse_time(parts[0]), _parse_time(parts[1])
    end = min(end, float(max_duration))
    if start >= end:
        raise ValueError(
            f"slice start ({start:.2f}s) must be before end ({end:.2f}s, track is {max_duration:.2f}s)"
        )
    return start, end


# ══════════════════════════════════════════════════════════════════════
# RUNNERS
# ══════════════════════════════════════════════════════════════════════

def run_preview(
    audio_path: str,
    scenes: list[list[LayerData]],
    sprites: list[Image.Image],
    audio_data: AudioAnalysisData,
    cfg: VisualizerConfig,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    window_scale: int = 3,
    metas: Optional[list[SceneMeta]] = None,
    after_sky: Optional[Callable[[Image.Image, float], None]] = None,
) -> None:
    """
    Launches a real-time Pygame window synced to `pygame.mixer.music` playback, from `start_sec`
    until `end_sec` (or the end of the track). Esc/Q quits, Space pauses.
    """
    import os
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    import pygame

    font = load_font(cfg.font_path)
    pygame.init()
    pygame.mixer.init()
    try:
        win_size = (cfg.base_w * window_scale, cfg.base_h * window_scale)
        screen = pygame.display.set_mode(win_size)
        pygame.display.set_caption(f"Parallax Preview — {cfg.track_title}")
        pygame.mixer.music.load(audio_path)
        pygame.mixer.music.play(start=start_sec)
        clock = pygame.time.Clock()
        paused, running = False, True
        while running:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif ev.type == pygame.KEYDOWN:
                    if ev.key in (pygame.K_ESCAPE, pygame.K_q):
                        running = False
                    elif ev.key == pygame.K_SPACE:
                        paused = not paused
                        (pygame.mixer.music.pause if paused else pygame.mixer.music.unpause)()
            if not paused and not pygame.mixer.music.get_busy():
                break
            t = start_sec + max(pygame.mixer.music.get_pos(), 0) / 1000.0
            if end_sec is not None and t >= end_sec:
                break
            frame = render_scene_at(scenes, sprites, audio_data, t, cfg, font, metas, after_sky)
            surf = pygame.image.frombuffer(frame.tobytes(), frame.size, "RGBA")
            screen.blit(pygame.transform.scale(surf, win_size), (0, 0))
            pygame.display.flip()
            clock.tick(cfg.fps * 2)
    finally:
        pygame.mixer.music.stop()
        pygame.mixer.quit()
        pygame.display.quit()
        pygame.quit()


def build_ffmpeg_cmd(audio_path: str, cfg: VisualizerConfig, output_file: str,
                     start_sec: float, duration: float, ffmpeg: str = "ffmpeg") -> list[str]:
    return [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{cfg.out_w}x{cfg.out_h}", "-framerate", str(cfg.fps), "-i", "-",
        "-ss", f"{start_sec:.3f}", "-t", f"{duration:.3f}", "-i", audio_path,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-r", str(cfg.fps),
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart",
        output_file,
    ]


def run_export(
    audio_path: str,
    scenes: list[list[LayerData]],
    sprites: list[Image.Image],
    audio_data: AudioAnalysisData,
    cfg: VisualizerConfig,
    output_file: str,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    metas: Optional[list[SceneMeta]] = None,
    after_sky: Optional[Callable[[Image.Image, float], None]] = None,
) -> None:
    """
    Streams raw RGB24 frames into an FFmpeg subprocess while muxing the corresponding audio slice.
    `should_cancel` is polled once per frame; returning True stops the render and removes the file.
    """
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg not found on PATH — install it (e.g. `brew install ffmpeg`)")
    end_sec = audio_data["duration"] if end_sec is None else end_sec
    duration = end_sec - start_sec
    if duration <= 0:
        raise ValueError(f"export range is empty ({start_sec:.2f}s → {end_sec:.2f}s)")
    n_frames = max(1, int(round(duration * cfg.fps)))

    font = load_font(cfg.font_path)
    crt_mask = create_crt_mask(cfg.out_w, cfg.out_h, cfg.scanline_darkness, cfg.vignette_strength) \
        if cfg.enable_crt else None
    Path(output_file).parent.mkdir(parents=True, exist_ok=True)

    cmd = build_ffmpeg_cmd(audio_path, cfg, output_file, start_sec, duration, ffmpeg)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE)
    # Drain stderr continuously so a chatty ffmpeg can never fill the pipe and deadlock us.
    err_tail: collections.deque[str] = collections.deque(maxlen=50)

    def drain() -> None:
        for line in iter(proc.stderr.readline, b""):
            err_tail.append(line.decode(errors="replace").rstrip())

    drainer = threading.Thread(target=drain, daemon=True)
    drainer.start()

    def ffmpeg_error(prefix: str) -> RuntimeError:
        proc.wait()
        drainer.join(timeout=2)
        detail = "\n".join(err_tail) or f"exit code {proc.returncode}"
        return RuntimeError(f"{prefix}:\n{detail}")

    try:
        cancelled = False
        try:
            for i in range(n_frames):
                if should_cancel and should_cancel():
                    cancelled = True
                    break
                t = start_sec + i / cfg.fps
                base = render_scene_at(scenes, sprites, audio_data, t, cfg, font, metas, after_sky)
                bass = get_bass_intensity(t, audio_data, cfg.bass_sensitivity)
                proc.stdin.write(finalize_export_frame(base, cfg, crt_mask, bass))
                if progress_cb and (i % cfg.fps == 0 or i == n_frames - 1):
                    progress_cb((i + 1) / n_frames, f"Frame {i + 1}/{n_frames}")
            if not cancelled:
                proc.stdin.close()
        except BrokenPipeError:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.wait()
            if proc.returncode != 0:
                raise ffmpeg_error("ffmpeg exited early") from None
        except BaseException:
            proc.kill()
            proc.wait()
            raise

        if cancelled:
            proc.kill()
            proc.wait()
            Path(output_file).unlink(missing_ok=True)
            if progress_cb:
                progress_cb(0.0, "Render cancelled")
            return

        proc.wait()
        if proc.returncode != 0:
            raise ffmpeg_error(f"ffmpeg failed (exit code {proc.returncode})")
        if progress_cb:
            progress_cb(1.0, f"Saved {output_file}")
    finally:
        drainer.join(timeout=2)
        for pipe in (proc.stdin, proc.stderr):
            try:
                pipe.close()
            except (OSError, BrokenPipeError):
                pass
