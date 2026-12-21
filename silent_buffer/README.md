# Silent Buffer

Ensures every WAV file has adequate silence at the start before export. Designed for music production workflows where DAWs or streaming platforms require a clean silence buffer to avoid clipping, false-start artifacts, or loudness measurement errors.

---

## How it works

The script analyzes the first 500ms of each WAV file and makes a decision:

- **Already silent** — the file is copied as-is (no re-encoding, no quality loss)
- **Too loud** — a block of matching digital silence is prepended, and a short fade-in is applied at the join point to prevent zero-crossing clicks

Both paths can optionally produce an MP3 alongside the WAV.

---

## Usage

### GUI

```bash
python3 silent_buffer_gui.py
```

Browse for a file or folder, adjust settings, and click **Run Pipeline**. Output lands in a `processed_uploads/` folder next to your source.

### CLI

Edit the configuration block at the bottom of `silent_buffer.py` and run:

```bash
python3 silent_buffer.py
```

```python
# --- CONFIGURATION CONTROLS ---
RUN_MODE   = "file"     # "file" or "folder"
TARGET_PATH = "./my_songs/track.wav"
GENERATE_MP3 = True
SILENCE_THRESHOLD = -60.0   # dBFS
BITRATE = "320k"
```

---

## Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `target_buffer_ms` | `500` | Silence to prepend in milliseconds |
| `fade_ms` | `10` | Fade-in duration applied at the join point to prevent clicks |
| `silence_threshold_db` | `-60.0` | If the first 500ms is below this level (dBFS), the file is considered already silent |
| `generate_mp3` | `True` | Also export an MP3 alongside the WAV |
| `mp3_bitrate` | `"320k"` | MP3 encoding quality (`128k`, `192k`, `256k`, `320k`) |

---

## Output

All processed files are written to a `processed_uploads/` folder:

```
my_songs/
├── track.wav                        ← original, untouched
└── processed_uploads/
    ├── track.wav                    ← buffered (or verified copy)
    └── track.mp3                    ← optional MP3
```

The original source file is never modified.

---

## Log output

| Prefix | Meaning |
|--------|---------|
| `[-] VERIFIED` | File already had sufficient silence — copied as-is |
| `[+] PROCESSING` | Silence buffer was prepended |
| `[!] ERROR` | File not found, wrong format, or other issue |

---

## Requirements

```bash
pip3 install pydub
```

`pydub` requires either **ffmpeg** or **libav** on your PATH for MP3 export:

```bash
brew install ffmpeg
```

---

## API

The script can be imported and used directly:

```python
from silent_buffer import run_audio_pipeline, process_single_wav

# Batch process a folder
run_audio_pipeline("./my_songs", mode="folder", generate_mp3=True)

# Single file
run_audio_pipeline("./my_songs/track.wav", mode="file", target_buffer_ms=1000)
```
