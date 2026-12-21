import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import parallax_asset_gen as ag  # noqa: E402
import parallax_engine as pe  # noqa: E402


@pytest.fixture(scope="session")
def asset_dirs(tmp_path_factory):
    """Starter scenes + sprites generated once per test session."""
    root = tmp_path_factory.mktemp("assets")
    scenes, sprites = root / "scenes", root / "sprites"
    ag.generate_all_starter_assets(str(scenes), str(sprites))
    return scenes, sprites


@pytest.fixture(scope="session")
def synth_wav(tmp_path_factory):
    """A 4-second, 120 BPM synthetic kick/bass track."""
    path = tmp_path_factory.mktemp("audio") / "synth_track.wav"
    ag.generate_synth_track(str(path), bpm=120.0, duration=4.0)
    return path


@pytest.fixture(scope="session")
def synth_analysis(synth_wav):
    return pe.analyze_audio(str(synth_wav))


@pytest.fixture
def fake_audio():
    """Hand-built analysis: exact 120 BPM grid and a bass hit on every beat."""
    duration = 10.0
    bass_times = np.arange(0.0, duration, 0.01)
    bass_norm = (np.mod(bass_times, 0.5) < 0.05).astype(np.float32)
    return {
        "duration": duration,
        "bpm": 120.0,
        "beat_times": np.arange(0.0, duration, 0.5),
        "bass_norm": bass_norm,
        "bass_times": bass_times,
    }


@pytest.fixture
def scenes(asset_dirs):
    cfg = pe.VisualizerConfig()
    return pe.load_scenes(str(asset_dirs[0]), cfg.base_w, cfg.base_h)


@pytest.fixture
def sprites(asset_dirs):
    return pe.load_sprite_strip(str(asset_dirs[1] / "character_run.png"))
