# IMPLEMENTATION_PLAN.md — Retro 2D Parallax Audio Visualizer & Asset Suite

## Project Context
- **Objective / Feature:** Build a modular Python application suite (Core Rendering Engine, Procedural Pixel-Art Asset Generator, CLI, and Desktop GUI) that generates and renders retro 16-bit 2D pixel-art parallax visualizer videos synchronized to an audio track's BPM and sub-bass transients.
- **Language / Runtime:** Python 3.11+
- **Key Libraries / Frameworks:** `Pillow` (PIL), `numpy`, `librosa`, `pygame`, `tkinter` (`ttk`), `pytest`, and system `ffmpeg` via `subprocess`.
- **Execution Environment:** macOS local shell / virtualenv.
- **Constraints & Invariants:**
  - Strictly enforce Nearest Neighbor (`Image.Resampling.NEAREST`) integer scaling (`320x180` base canvas upscaled `6x` to `1920x1080`) with zero bilinear interpolation.
  - All horizontal layer scrolling must use integer pixel offsets (`numpy.roll`) and all procedurally generated layers (`640x180`) must wrap seamlessly at `x=0` and `x=639` to prevent sub-pixel shimmering or visible loop seams.
  - Video export must pipe raw `rgb24` frames directly from memory into `ffmpeg` `stdin` without writing intermediate frame files to disk.
  - **GUI Design Constraint:** `parallax_gui.py` MUST strictly adhere to the **Stellar Theory Tools** design guidelines for color palette, typography, spacing, custom widget styling, and layout structure.
  - The GUI must cache `librosa` audio analysis results per file path and run `ffmpeg` exports on a background daemon thread so the main UI thread never freezes.

---

## 1. Architecture & Design Decisions

### High-Level Design Pattern & State Management
- **Pattern:** Separation of Concerns across four modules:
  1. `parallax_engine.py`: All DSP, image manipulation, compositor math, and subprocess orchestration.
  2. `parallax_asset_gen.py`: Procedural pixel-art toolkit (4x4 Bayer matrix ordered dithering, periodic harmonic wave terrain, ASCII-to-RGBA sprite sheet compiler, and starter biome builders).
  3. `parallax_cli.py`: Command-line interface for rendering videos, launching live previews, or generating starter asset packs.
  4. `parallax_gui.py`: Desktop GUI control panel implementing the **Stellar Theory Tools** design guidelines.
- **State Management:**
  - Stateless frame rendering: `render_frame()` must be a pure function of timestamp `t` (float seconds), `VisualizerConfig`, pre-loaded asset arrays, and `AudioAnalysisData`. Computing positions deterministically from `t` guarantees zero cumulative drift between audio and video across arbitrary time slices or long renders.
  - GUI state caching: `ParallaxVisualizerGUI` maintains a cached reference to `AudioAnalysisData` keyed by the resolved audio file path so adjusting visual sliders does not re-trigger expensive `librosa` beat/spectrogram computations.

### Directory & File Structure
~~~text
retro_parallax_visualizer/
├── parallax_engine.py          # Dataclasses, asset loaders, librosa DSP, compositor, Pygame & FFmpeg runners
├── parallax_asset_gen.py       # Procedural 16-bit scene & ASCII sprite sheet generator (Bayer dithering, harmonic terrain)
├── parallax_cli.py             # Argparse CLI entry point (supports rendering, previewing, and --gen-assets)
├── parallax_gui.py             # Desktop GUI entry point following Stellar Theory Tools design guidelines
├── requirements.txt            # Pinned dependencies
└── tests/
    ├── __init__.py
    ├── conftest.py             # Fixtures leveraging parallax_asset_gen for deterministic test assets
    ├── test_parallax_engine.py # Unit tests for stride math, integer scaling, and deterministic frame output
    ├── test_asset_gen.py       # Tests for seamless horizontal edge wrapping, Bayer dithering, and ASCII sprite compilation
    └── test_parallax_cli.py    # Subprocess/FFmpeg mock verification and time-slice parsing tests
~~~

### Core Abstractions & Interfaces

#### A. `parallax_engine.py`
~~~python
from dataclasses import dataclass
from typing import Callable, Optional, TypedDict
import numpy as np
from PIL import Image, ImageFont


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

    @property
    def out_w(self) -> int:
        """Target output width in pixels (base_w * scale)."""
        ...

    @property
    def out_h(self) -> int:
        """Target output height in pixels (base_h * scale)."""
        ...


def load_scenes(scenes_dir: str, base_w: int, base_h: int) -> list[list[LayerData]]:
    """
    Scans subdirectories in `scenes_dir`. For each subdirectory, loads sorted `.png` files,
    converts to RGBA, resizes height to `base_h` via NEAREST neighbor while preserving aspect
    ratio (tiling horizontally if width < `base_w`), and assigns exponential parallax speed ratios.
    """
    ...


def load_sprite_strip(path: Optional[str], num_frames: Optional[int] = None, scale: int = 1) -> list[Image.Image]:
    """
    Loads a horizontal PNG sprite strip and slices it into `num_frames` individual RGBA PIL Images.
    If `num_frames` is None, infers frame count assuming square frames (width // height).
    """
    ...


def load_font(font_path: Optional[str], size: int = 8) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Loads a TrueType bitmap-style font if available; falls back gracefully to PIL default font."""
    ...


def analyze_audio(
    audio_path: str,
    cutoff_hz: float = 160.0,
    progress_cb: Optional[Callable[[str], None]] = None
) -> AudioAnalysisData:
    """
    Loads audio at 22050 Hz via librosa, extracts global tempo (BPM) and beat timestamps,
    and computes a normalized low-frequency Mel-spectrogram envelope below `cutoff_hz`.
    """
    ...


def get_bass_intensity(current_time: float, audio_data: AudioAnalysisData, sensitivity: float) -> float:
    """Returns thresholded and scaled bass intensity >= 0.0 at `current_time`."""
    ...


def create_crt_mask(w: int, h: int, darkness: float, vignette_strength: float) -> np.ndarray:
    """
    Pre-computes a (h, w, 1) float32 multiplier array combining horizontal scanlines
    (every 3rd row darkened) and a radial distance vignette.
    """
    ...


def render_frame(
    layers: list[LayerData],
    sprite_frames: list[Image.Image],
    audio_data: AudioAnalysisData,
    t: float,
    cfg: VisualizerConfig,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    crt_mask: Optional[np.ndarray] = None,
    is_export: bool = False
) -> Image.Image | bytes:
    """
    Pure compositor function for timestamp `t`.
    - When `is_export=False`: returns the native (base_w, base_h) RGBA `PIL.Image` for fast preview.
    - When `is_export=True`: upscales via NEAREST to (out_w, out_h), applies RGB chromatic aberration
      and `crt_mask`, and returns raw `rgb24` bytes ready for FFmpeg stdin.
    """
    ...


def parse_slice_string(slice_str: Optional[str], max_duration: float) -> tuple[float, float]:
    """
    Parses a time range string ('MM:SS-MM:SS' or 'SS-SS') into validated (start_sec, end_sec) floats.
    Raises ValueError on malformed syntax or if start_sec >= end_sec.
    """
    ...


def run_preview(
    audio_path: str,
    scenes: list[list[LayerData]],
    sprites: list[Image.Image],
    audio_data: AudioAnalysisData,
    cfg: VisualizerConfig
) -> None:
    """Launches a real-time Pygame window synced to `pygame.mixer.music` playback."""
    ...


def run_export(
    audio_path: str,
    scenes: list[list[LayerData]],
    sprites: list[Image.Image],
    audio_data: AudioAnalysisData,
    cfg: VisualizerConfig,
    output_file: str,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None
) -> None:
    """Streams raw RGB24 frames into an FFmpeg subprocess while muxing the corresponding audio slice."""
    ...
~~~

#### B. `parallax_asset_gen.py`
~~~python
from typing import Sequence
import numpy as np
from PIL import Image

RGBA = tuple[int, int, int, int]


def render_bayer_gradient(
    width: int,
    height: int,
    palette: Sequence[RGBA],
    y_start: int = 0,
    y_end: Optional[int] = None
) -> Image.Image:
    """
    Generates an RGBA sky/backdrop image using a 4x4 normalized Bayer ordered dithering matrix
    to transition smoothly in authentic 16-bit style between discrete color stops in `palette`.
    """
    ...


def generate_periodic_horizon(
    width: int,
    base_elevation: int,
    harmonics: Sequence[tuple[int, float, float]],
    clamp_min: Optional[int] = None,
    clamp_max: Optional[int] = None
) -> np.ndarray:
    """
    Computes a 1D integer array of length `width` representing terrain/mesa heights.
    Uses integer harmonic multiples of `2 * pi / width` so `heights[0] == heights[-1]`
    and slopes match for guaranteed seamless horizontal wrapping.
    """
    ...


def compile_ascii_sprite_strip(
    frames_ascii: Sequence[Sequence[str]],
    palette_map: dict[str, RGBA],
    scale: int = 1
) -> Image.Image:
    """
    Compiles a sequence of 2D ASCII character grids (e.g. 24x24 strings per frame) into a single
    horizontal RGBA sprite sheet strip, optionally scaled by an integer factor via NEAREST.
    """
    ...


def render_scene_preview_composite(scene_dir: str, out_path: str, scale: int = 4) -> None:
    """
    Loads all sorted layer PNGs in `scene_dir`, alpha-composites them onto a single canvas,
    upscales by `scale` using NEAREST, and saves `_preview_composite.png` for visual verification.
    """
    ...


def generate_all_starter_assets(scenes_root: str = "./scenes", sprites_root: str = "./sprites") -> None:
    """
    Generates 4 complete 4-layer `640x180` seamless biome folders (`01_synth_city`,
    `02_desert_highway`, `03_deep_forest`, `04_orbital_station`), saves `_preview_composite.png`
    in each, and compiles 2 6-frame ASCII sprite strips (`character_run.png`, `hover_cruiser.png`).
    """
    ...
~~~

---

## 2. Phased Implementation Checklist

### Phase 1: Procedural Asset Engine (`parallax_asset_gen.py` & `tests/test_asset_gen.py`)
- [ ] Create `requirements.txt` with `Pillow`, `numpy`, `librosa`, `pygame`, and `pytest`.
- [ ] Implement `render_bayer_gradient()` using a standard $4 \times 4$ Bayer threshold matrix in `parallax_asset_gen.py`.
- [ ] Implement `generate_periodic_horizon()`, `compile_ascii_sprite_strip()`, `render_scene_preview_composite()`, and `generate_all_starter_assets()` in `parallax_asset_gen.py`.
- [ ] Create `tests/test_asset_gen.py` verifying that generated `640x180` layers have valid RGBA alpha channels, seamless periodic boundaries, and that `compile_ascii_sprite_strip()` outputs exact expected pixel dimensions and colors.

### Phase 2: Core Compositor & Audio DSP Engine (`parallax_engine.py` & `tests/test_parallax_engine.py`)
- [ ] Implement `VisualizerConfig`, `parse_slice_string()`, `load_scenes()`, `load_sprite_strip()`, and `load_font()` in `parallax_engine.py`.
- [ ] Implement `create_crt_mask()` and `render_frame()` in `parallax_engine.py` using pure deterministic time-based offset math (`offset = int(t * speed) % layer_width`).
- [ ] Implement `analyze_audio()`, `run_export()`, and `run_preview()` (with lazy `pygame` import) in `parallax_engine.py`.
- [ ] Create `tests/conftest.py` using `parallax_asset_gen` functions to generate temporary test scenes, sprite strips, and a synthetic 120 BPM audio `.wav` fixture.
- [ ] Create `tests/test_parallax_engine.py` verifying Nearest Neighbor sharp `6x6` pixel blocks, integer wrap-around via `np.roll`, CRT mask dimensions, and time-slice string parsing.

### Phase 3: Command-Line Interface (`parallax_cli.py` & `tests/test_parallax_cli.py`)
- [ ] Create `parallax_cli.py` exposing all `VisualizerConfig` parameters, `--preview`, `--slice`, and a `--gen-assets` flag (which invokes `generate_all_starter_assets()`) via `argparse`.
- [ ] Create `tests/test_parallax_cli.py` testing `--gen-assets`, mocked `subprocess.Popen` arguments, and an end-to-end 1-second slice render to a temporary `.mp4`.

### Phase 4: Desktop GUI Control Panel (`parallax_gui.py`)
- [ ] Implement `ParallaxVisualizerGUI` in `parallax_gui.py` strictly following the **Stellar Theory Tools** design guidelines (color theme, typography, widget borders, padding, and status bar layout).
- [ ] Add file/directory pickers for Audio, Scenes Folder, and Sprite Strip, plus a `"Generate Starter Assets"` utility button that calls `generate_all_starter_assets()`.
- [ ] Add interactive sliders for Stride, Beats/Cycle, Beats/Scene, and Bass Sensitivity with live numeric value readouts.
- [ ] Add toggles for Bass Camera Bump, RGB Aberration, CRT Scanlines, and HUD Overlay.
- [ ] Implement audio analysis caching (`self._ensure_audio_data`) so repeat previews/exports of the same audio file bypass `librosa` re-computation.
- [ ] Wire the `Render MP4` button to a `threading.Thread(daemon=True)` worker that updates progress safely via `self.after(0, ...)` and disables action buttons during active renders.

---

## 3. Verification & Test Plan

### Automated Test Commands
Claude Code must execute the following commands sequentially and ensure zero errors before marking any phase complete:

~~~bash
# 1. Verify syntax and static imports across all 4 modules
python3 -m py_compile parallax_engine.py parallax_asset_gen.py parallax_cli.py parallax_gui.py

# 2. Run unit and integration test suite
pytest -v tests/

# 3. Generate starter assets via CLI and verify output directories
python3 parallax_cli.py --gen-assets

# 4. Execute a real 2-second headless CLI test export using generated assets and synthetic audio
python3 parallax_cli.py --audio tests/fixtures/synth_track.wav \
                        --scenes ./scenes \
                        --sprite ./sprites/character_run.png \
                        --slice 0:00-0:02 \
                        --out tests/fixtures/smoke_test.mp4
~~~

### Expected Exit Criteria & Pass Conditions
1. `pytest` exits with code `0` and all unit tests in `test_asset_gen.py`, `test_parallax_engine.py`, and `test_parallax_cli.py` pass.
2. Running `python3 parallax_cli.py --gen-assets` populates `./scenes/` with 4 biome folders (each containing 4 layer PNGs and `_preview_composite.png`) and `./sprites/` with 2 sprite strips.
3. `smoke_test.mp4` is created, is non-empty (`> 10 KB`), and `ffprobe` confirms stream resolution is `1920x1080`, codec is `h264`, pixel format is `yuv420p`, and frame rate is `24 fps`.
4. Upscaled pixels in `render_frame(..., is_export=True)` with `enable_crt=False` and `enable_chroma=False` contain strictly uniform `6x6` solid color blocks with zero intermediate interpolated RGB values.
5. `parallax_gui.py` launches cleanly without warnings and adheres to the **Stellar Theory Tools** visual specification.

### Mocking Boundaries
- **Mocked in Unit Tests:** `pygame.display`, `pygame.mixer`, and the GUI event loop (`mainloop`) must be mocked or bypassed in automated `pytest` runs to support headless execution.
- **Unmocked in Integration Tests:** `parallax_asset_gen` image creation, `librosa` DSP extraction, `PIL`/`numpy` frame compositing, and the 2-second `ffmpeg` smoke test must run against real files.

---

## 4. Edge Cases, Hazards & Guardrails

1. **Silent or Beatless Audio Tracks (`BPM == 0.0`):**
   - *Hazard:* Ambient intros or short sound effects may cause `librosa.beat.beat_track` to return `0.0` BPM or an empty `beat_times` array, causing division-by-zero or `IndexError` during scene switching.
   - *Guardrail:* If detected `bpm <= 0`, fallback to `120.0` BPM. If `len(beat_times) == 0`, synthesize a fallback beat grid using `np.arange(0, duration, 60.0 / bpm)`.
2. **Mismatched Layer Aspect Ratios & Narrow Images:**
   - *Hazard:* A downloaded background layer might be narrower than `base_w` (320px) after resizing height to `base_h` (180px), causing `rolled[:, :base_w, :]` to return an image narrower than the canvas and raising a `ValueError` in `Image.alpha_composite`.
   - *Guardrail:* In `load_scenes()`, if the resized width is `< base_w`, horizontally tile (`np.tile`) the layer array until its width is `>= base_w`.
3. **Uneven ASCII Grid Row Lengths in Sprite Definitions:**
   - *Hazard:* If an ASCII sprite frame string has inconsistent row lengths (e.g., 23 chars on row 1 and 24 chars on row 2), `compile_ascii_sprite_strip()` will raise an `IndexError` or misalign frames.
   - *Guardrail:* Pad or validate every row in `compile_ascii_sprite_strip()` against the declared frame width/height and raise a clear `ValueError` identifying the frame index and row if malformed.
4. **FFmpeg Broken Pipe / Missing Binary:**
   - *Hazard:* If `ffmpeg` is not installed on `$PATH` or fails early due to an invalid audio codec, `proc.stdin.write()` will raise `BrokenPipeError`.
   - *Guardrail:* Check `shutil.which("ffmpeg")` prior to starting export. Wrap the frame-writing loop in a `try/except BrokenPipeError` block that captures `proc.stderr.read()` and raises a descriptive `RuntimeError`.
5. **Tkinter Thread-Safety on macOS:**
   - *Hazard:* Calling `messagebox.showinfo()` or directly mutating GUI widgets from a background `threading.Thread` on macOS Cocoa Tk can crash the Python interpreter.
   - *Guardrail:* Use `self.after(0, callback)` in `parallax_gui.py` to marshal all progress updates, button state restorations, and completion dialogs back onto the main GUI thread.
6. **Pygame Window Re-initialization in GUI Sessions:**
   - *Hazard:* Calling `pygame.quit()` at the end of `run_preview()` and then clicking "Live Preview" a second time in the GUI can fail if SDL display/mixer modules aren't cleanly re-initialized or if the GUI window loses focus.
   - *Guardrail:* Ensure `pygame.init()` and `pygame.mixer.init()` are paired with `pygame.display.quit()` and `pygame.mixer.quit()` inside a `try...finally` block inside `run_preview()`.