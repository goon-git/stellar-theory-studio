# Rough Mix Calibrator & Logic Pro Template Generator

Local macOS Python CLI tool that reverse-engineers individual track faders, stereo panning, polarity, bus EQ (`TDR Nova` / Logic Channel EQ), bus compression, and stereo width from your raw multitracks + an engineer's returned Quick Mix stems.

## Setup
Uses the shared `stellar_studio/.venv` (with `pedalboard`, `pyloudnorm`, `scipy`, `numpy`, `soundfile`) or a local `.venv`:
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

### Run Directly on a Musiversal Song Folder (Zero Manual Copying)
```bash
# Full analog chain (TDR Nova + UAD API 2500 / LA-2A + Pultec + CCIR Oxide Tape)
# with native Logic Pro (.aupreset) and cross-DAW VST3 (.vstpreset) export + install:
stellar_studio/.venv/bin/python rough_mix/rough_mix.py \
  --musiversal-song "~/Music/musiversal_files/downloads/My Song" \
  --out ./rough_mix/live_lost_warmth_out \
  --comp-engine uad --warmth subtle --daw all --install-presets
```

### Options
- `--comp-engine {clean,nova,uad}`: `clean` (`pedalboard.Compressor`), `nova` (TDR Nova built-in W-Band — 1 plugin per bus!), or `uad` (`UADx API 2500` + `UADx LA-2A Silver`).
- `--warmth {off,subtle,warm}`: Adds `UADx Pultec EQP-1A` (Bass/Drums) + `UADx Oxide Tape 15 IPS CCIR` pre-EQ so TDR Nova prevents any low-mid tape mud.
- `--daw {logic,vst3,all}`: Exports `.aupreset` (Logic Pro / GarageBand / MainStage), `.vstpreset` (Cubase / Ableton / Studio One / Reaper / Bitwig / FL Studio), or `all` (both + TDR Nova `.xml` Paste State for Pro Tools AAX & any DAW).
- `--install-presets`: Installs generated presets into your OS standard AU/VST3 preset folders under `Stellar Theory/`.

### Standard Folder Mode (`raw_tracks/<bus>/` + `ref_stems/<bus>.wav`)
```bash
stellar_studio/.venv/bin/python rough_mix/rough_mix.py \
  --raw ./raw_tracks --ref ./ref_stems --out ./output --headroom -6.0 --max-eq-db 4.0
```

### Inspect Installed AU / VST3 Plugins
```bash
stellar_studio/.venv/bin/python rough_mix/rough_mix.py --list-plugins
stellar_studio/.venv/bin/python rough_mix/rough_mix.py --inspect-plugin "TDR Nova"
```
