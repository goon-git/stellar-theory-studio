# Stellar Theory Studio

Unified native desktop application (`pywebview`) bringing all Stellar Theory audio/video engines, visualizers, music-theory utilities, and production tracking into a single **Mowzy Split-Tone Weathered Vinyl Sleeve** interface backed by `stellar_common`.

Existing standalone tool directories and CLI scripts remain completely intact; `stellar_studio` wraps their engines via lazy-loaded adapters in `api/`.

## Included Tools (`ST-01` – `ST-12`)

### Audio & Video
- **ST-01 Silent Buffer** — wraps `silent_buffer/silent_buffer.py` (clean silence prepend, micro fade-in, bit-depth preservation + optional MP3)
- **ST-02 Audio / Video Sync** — wraps `sync_audio_video/syncer.py` (FFT cross-correlation alignment, multi-take stitching, beat-aware pre-roll)
- **ST-04 Clip Generator** — wraps `clip_generator/clip_generator.py` (9:16 crop/blur-fill/fit social clips, hooks, captions, YAML presets & film effects)
- **ST-05 Clip Concatenator** — wraps `clip_concatenator/concat_clips.py` (ordered queue, `ffprobe` compatibility check, lossless stream copy or normalized re-encode)
- **ST-10 Pack Generator** — wraps `pack_generator/` (Game Audio Packs with section-aware seamless loops, WAV+OGG, Exploration/Battle/Other tagging, Intro/Outro & Calm layers + Sample & Playable GM Drum Kit Packs with hybrid close-mic→mixed-stem velocity layers, round robins, `.sfz` & Decent Sampler `.dspreset` kits, stem loops, and pitch-labeled one-notes)
- **ST-11 Rough Mix Studio** — wraps `rough_mix/` (1-click Universal Template rough mix, gapless A/B player, per-instrument tone sliders, local plugin/DAW scanner & Logic `.aupreset` / VST3 `.vstpreset` exporter)
- **ST-12 Audio to MIDI** — wraps `audio_to_midi/` (built-in DSP + optional Demucs AI Stem Splitter, beat-synced Chords → MIDI, pYIN Melody → MIDI, low-end Bass → MIDI, multi-band GM Ch 10 Drums → MIDI & 1-click combined 4-track Logic/ST-06 MIDI)

### Visualizers
- **ST-07 Parallax Visualizer** — wraps `parallax/parallax_engine.py` & `parallax_asset_gen.py` (16-bit beat-reactive pixel-art parallax renderer with still-frame preview & MP4 export)
- **ST-08 Album Visualizer** — audio-reactive cover art canvas engine (7 composable layers + drag-to-reorder stack + WebM/MP4 recorder)

### Theory & Catalog
- **ST-03 ST Theory** — Diatonic theory calculator (4×8 chord pad grid & reverse scale lookup), Guitar & Bass fretboard (with playable chord grips), 3-octave piano/keyboard chord & scale visualizer, and native MIDI output (macOS CoreMIDI virtual/hardware ports & Windows WinMM)
- **ST-06 MIDI Transcriber** — wraps `midi_transcriber/midi_transcribe_engine.py` (Logic Pro MIDI to Concert Chord Chart + Transposed Lead Sheet via LilyPond)
- **ST-09 Catalog Tracker** — analog production ledger reading and writing local CSV files directly on disk

## Quick Start

### Recommended Launcher (uses self-contained `.venv`)
```bash
stellar_studio/run.sh
```

### Manual Setup (if recreating `.venv`)
```bash
cd stellar_studio
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -e ../stellar_common
.venv/bin/python main.py
```

### Browser Preview Mode (no `pywebview` window)
```bash
stellar_studio/.venv/bin/python stellar_studio/main.py --browser
```

## Running Tests
```bash
stellar_studio/.venv/bin/pytest -v stellar_common/tests stellar_studio/tests
```
