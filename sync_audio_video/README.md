# Audio Video Sync Tool

**by Stellar Theory**

Automatically synchronize a mastered audio track with a recorded video. Replace the raw DAW audio in your recording with the final master — perfectly aligned, trimmed to the song's exact start and end, and ready to publish.

---

## How It Works

The tool extracts audio from both files and uses **cross-correlation** to detect the timing offset between the raw DAW recording and the mastered track — down to the sample level. A fast coarse pass searches the whole recording, then a fine pass pins the match to the sample, so long session recordings work without cutting them first. It then:

1. Calculates the exact trim points so the video starts and ends with the song
2. Optionally extends the video start by a user-defined number of bars (pre-roll), with silence before beat 1
3. Replaces the video's audio with the mastered track
4. Exports the result — by default the video is re-encoded at high quality (H.264, CRF 18) so it starts on the exact frame and stays in sync in every player

---

## Features

- **Sample-accurate sync** via cross-correlation — no manual alignment needed
- **Long session recordings and split takes** — no need to cut a 30-minute session down first. Give a rough *take start* (a few seconds before the playing starts) and the tool finds where that take belongs in the song. The take can be any part of the song — a solo-only take is placed at the solo. Give several take starts (e.g. the melody take at 3:10 and the solo take at 9:45) and you get **one clip of the whole song** that cuts to each take where it starts, with black where there's no footage, so it still lines up with the song at 00:00. If a take start lands in silence or chatter, the search steps forward until it finds the music. Without a take start the whole recording is synced as one take, and you're warned if similar takes make the match ambiguous
- **Automatic BPM detection** — tempo is detected from your audio file when you browse for it
- **Pre-roll support** — start the video N bars before beat 1, with silence as the lead-in. Specify bars, BPM, and time signature
- **Frame-accurate video** — the video is re-encoded at high quality (H.264, CRF 18, `yuv420p`) so the cut lands on the exact frame and plays in sync everywhere. Audio is AAC 320k
- **Optional lossless copy** — `--copy-video` (or untick *Frame-accurate video* in the GUI) copies the video stream byte-for-byte instead. It's faster, but a copied stream can only start on a keyframe: the file relies on an MP4 edit list to hide the extra footage, and editors or upload sites that ignore it show the picture out of sync (by up to the keyframe interval, often several seconds)
- **Dual interface** — use the desktop GUI or the command line
- **Logging** — all progress is written to both the console and a log file (`sync_audio_video.log`) for diagnostics

---

## Requirements

### Python
Python 3.8 or later. Download from [python.org](https://python.org/downloads).

> **Windows:** During installation, check **"Add Python to PATH"** before clicking Install.

### Python packages
```bash
pip install librosa scipy soundfile numpy pillow
```

> `pillow` is only required for the GUI (logo rendering). The CLI works without it.

### ffmpeg
ffmpeg must be installed and available on your system PATH.

| Platform | Install command |
|---|---|
| macOS | `brew install ffmpeg` |
| Ubuntu / Debian | `sudo apt install ffmpeg` |
| Windows | Download from [ffmpeg.org](https://ffmpeg.org/download.html) and add the `bin` folder to your PATH |

Verify the installation:
```bash
ffmpeg -version
```

---

## Installation

1. Download and unzip the release archive
2. Place all four `.py` files in the same folder:
   ```
   syncer.py
   logger.py
   sync_audio_video.py
   sync_gui.py
   ```
3. Install the Python dependencies listed above
4. Run either the GUI or the CLI

---

## GUI Usage

Launch the desktop app:
```bash
python sync_gui.py
```

### Steps

1. **VIDEO FILE** — browse for your recorded video (MP4, MOV, MKV, AVI, etc.)
2. **MASTERED AUDIO** — browse for your final mastered track (WAV, MP3, FLAC, AIFF, etc.). BPM is detected automatically when you select the file.
3. **OUTPUT FILE** — choose where to save the synced result. This is auto-suggested as `<videoname>_synced.mp4` when you pick a video.
4. **TAKE STARTS NEAR** *(optional)* — for long session recordings, roughly where the take begins (mm:ss, a few seconds before the playing starts). For a part split across takes, list them: `3:10, 9:45`. Leave empty to sync the whole video as one take.
5. **PRE-ROLL** *(optional)* — enter the number of bars to include before beat 1. Requires BPM. The audio will be silent during this lead-in.
6. **Frame-accurate video (re-encode)** — leave ticked (recommended) so the output starts on the exact frame. Untick for a faster lossless copy that may play out of sync in some apps.
7. Click **▶ SYNC NOW**

Progress is shown in the log panel at the bottom of the window in real time, and written to `sync_audio_video.log` in the same folder.

---

## CLI Usage

```bash
python sync_audio_video.py \
  --video  <path/to/video> \
  --audio  <path/to/mastered_audio> \
  --output <path/to/output>
```

### All options

| Argument | Required | Description |
|---|---|---|
| `--video` | Yes | Recorded video file |
| `--audio` | Yes | Mastered audio file (WAV, MP3, FLAC, etc.) |
| `--output` | Yes | Output video file path |
| `--pre-roll` | No | Bars of lead-in before beat 1 (e.g. `2`) |
| `--bpm` | If pre-roll set | Song tempo in BPM (e.g. `120`) |
| `--time-sig` | No | Beats per bar — default `4` (e.g. `3` for waltz) |
| `--take-start` | No | Rough time in the video where a take begins, e.g. `14:50`. Repeat for a part split across takes (`--take-start 3:10 --take-start 9:45`): the output is one clip of the whole song. Can't be combined with pre-roll |
| `--copy-video` | No | Copy the video losslessly instead of the default frame-accurate re-encode (faster, but may play out of sync in some apps — see Features) |

### Examples

**Basic sync — video trimmed to song boundaries:**
```bash
python sync_audio_video.py \
  --video  session.mp4 \
  --audio  MySong_Mastered.wav \
  --output MySong_Final.mp4
```

**2-bar pre-roll at 120 BPM, 4/4 time:**
```bash
python sync_audio_video.py \
  --video  session.mp4 \
  --audio  MySong_Mastered.wav \
  --output MySong_Final.mp4 \
  --pre-roll 2 --bpm 120
```

**Long session recording — sync the take that starts around 14:50:**
```bash
python sync_audio_video.py \
  --video  session_full.mp4 \
  --audio  MySong_Mastered.wav \
  --output MySong_Final.mp4 \
  --take-start 14:50
```

**Melody take at 3:10 and solo take at 9:45 of one recording — one clip of the whole song:**
```bash
python sync_audio_video.py \
  --video  session_full.mp4 \
  --audio  MySong_Mastered.wav \
  --output MySong_sax.mp4 \
  --take-start 3:10 --take-start 9:45
```

Each take is placed where it belongs in the song and is shown from its take start; when a later take's footage ends, the earlier take carries on. A take that only covers part of the song (e.g. just the solo) gives black before and after it.

**1-bar pre-roll in 3/4 waltz time at 90 BPM:**
```bash
python sync_audio_video.py \
  --video  session.mp4 \
  --audio  MySong_Mastered.wav \
  --output MySong_Final.mp4 \
  --pre-roll 1 --bpm 90 --time-sig 3
```

---

## Pre-Roll: How the Seconds Are Calculated

```
seconds = bars × beats_per_bar × (60 ÷ BPM)
```

| Bars | Time Sig | BPM | Pre-roll |
|---|---|---|---|
| 2 | 4/4 | 120 | 4.000s |
| 2 | 4/4 | 90 | 5.333s |
| 1 | 3/4 | 90 | 2.000s |
| 4 | 4/4 | 140 | 6.857s |

The video is trimmed back by this amount before beat 1. The mastered audio is delayed by the same amount using ffmpeg's `adelay` filter, so beat 1 of the master lands exactly on beat 1 in the video. The lead-in plays as silence.

> **Note:** If the raw recording doesn't have enough footage before beat 1 to fill the requested pre-roll, the tool will warn you and use however much is available.

---

## Supported Formats

| Type | Formats |
|---|---|
| Video input | MP4, MOV, MKV, AVI, WMV, and anything ffmpeg supports |
| Audio input | WAV, MP3, FLAC, AIFF, M4A, AAC, OGG, and anything ffmpeg supports |
| Video output | Determined by the output file extension — `.mp4` recommended for widest compatibility |

> **Tip:** For the highest sync precision, use a lossless format (WAV or FLAC) for the mastered audio. Lossy formats like MP3 and AAC can very slightly alter the waveform, which may reduce cross-correlation accuracy by a few milliseconds. For most music this is inaudible, but WAV is preferred for critical work.

---

## Log File

Every run writes a log to `sync_audio_video.log` in the same folder as the scripts. The file is **overwritten on each run** (not appended). It contains:

- Full timestamps and log levels
- Detected audio durations
- Detected offset (in seconds and samples)
- Sync plan (video trim points, master clip range, pre-roll applied)
- ffmpeg command details

The GUI log panel shows `INFO`-level messages in real time. The log file captures everything including `DEBUG` detail.

---

## Project Structure

```
sync_audio_video.py   — CLI entry point
sync_gui.py           — GUI entry point
syncer.py             — Core sync engine (AudioVideoSyncer class)
logger.py             — Logging configuration (console + file)
```

### Architecture

All sync logic lives in `syncer.py` as the `AudioVideoSyncer` class. Both the CLI and GUI are thin wrappers around it — the CLI parses arguments and calls `syncer.sync()`, the GUI collects the same inputs from form fields and calls the same method on a background thread.

This separation means the engine can be imported and driven programmatically by any other tool:

```python
from syncer import AudioVideoSyncer

syncer = AudioVideoSyncer()
result = syncer.sync(
    video_path="recording.mp4",
    audio_path="master.wav",
    output_path="output.mp4",
    pre_roll_bars=2,
    bpm=120,
    beats_per_bar=4,
)
print(f"Done. Offset was {result.offset_sec:.3f}s (confidence {result.confidence:.1f})")
```

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `ModuleNotFoundError: No module named 'librosa'` | Run `pip install librosa scipy soundfile numpy` |
| `ffmpeg: command not found` | Install ffmpeg and ensure it's on your PATH — see Requirements above |
| GUI shows `✦` instead of logo | Install Pillow: `pip install pillow` |
| "No overlapping region found" | The two files don't contain the same song, or one is too short. Check you've selected the right files |
| Output audio is slightly out of sync | Use a lossless WAV for the mastered audio. Ensure the raw video wasn't recorded at a different speed |
| Pre-roll warning — less than requested | The recording started too close to beat 1. Reduce `--pre-roll`, or start recording earlier next time |
| "Weak match … several similar takes" warning | The recording has more than one take of the song. Set **Take starts near** / `--take-start` to the take you want |
| "far from the hint" warning | The match was found well away from your take start. Check the output is the take you meant, or adjust the time |
| Detected BPM is wrong | librosa sometimes detects double the true tempo. You can type the correct BPM directly into the field |

---

## About

Built by **Stellar Theory** — instrumental jazz, hip hop, and indie rock.

---

## License

MIT License. See `LICENSE` for details.
