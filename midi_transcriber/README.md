# Stellar Theory — Lead Sheet Generator  (ST-TOOLS-002)

Converts a Logic Pro X MIDI export into professional Chord Chart and Lead Sheet PDFs via LilyPond.

---

## Project structure

```
stellar_theory_sheets/
├── midi_transcribe_engine.py          # All logic: MIDI parsing, chord ID, transposition, LilyPond generation
├── midi_transcribe_cli.py             # Command-line interface
├── midi_transcribe_gui.py             # Tkinter GUI (Stellar Theory design system)
├── assets/
│   └── logo_b64.txt   # Stellar Theory logo (base64 PNG) — optional
└── requirements.txt
```

`midi_transcribe_engine.py` has zero UI dependencies. Both `midi_transcribe_cli.py` and `midi_transcribe_gui.py` are thin wrappers that call it.

---

## Requirements

- Python 3.8+
- LilyPond (free) — https://lilypond.org/download.html
- Pillow (optional) — only for logo display in the GUI: `pip install Pillow`

---

## Usage

### GUI
```bash
python midi_transcribe_gui.py
```

### Command line
```bash
# Basic
python midi_transcribe_cli.py MySong.mid --title "My Song" --composer "Your Name" --instrument tenor_sax

# Alto sax, custom output folder
python midi_transcribe_cli.py MySong.mid --instrument alto_sax --out-dir ~/Desktop/sheets

# Generate .ly file only (no LilyPond required)
python midi_transcribe_cli.py MySong.mid --ly-only

# List all supported instruments
python midi_transcribe_cli.py --list-instruments
```

### Compile manually (after --ly-only)
```bash
lilypond MySong.ly
# Produces: MySong-ChordChart.pdf  and  MySong-LeadSheet.pdf
```

---

## Supported instruments

| Key | Instrument | Transposition |
|---|---|---|
| `c` / `piano` / `flute` / `violin` / `guitar` / `trombone` | C instruments | none |
| `trumpet` / `clarinet` / `tenor_sax` / `soprano_sax` / `flugelhorn` | Bb instruments | +2 semitones |
| `alto_sax` / `bari_sax` / `eb_clarinet` | Eb instruments | +9 semitones |
| `horn` / `french_horn` / `english_horn` | F instruments | +7 semitones |

---

## MIDI format expected

> **Tested DAW:** This tool was developed and tested with **Logic Pro X**. Standard MIDI from other DAWs (Pro Tools, Cubase, Studio One, Reaper, FL Studio) should work for core transcription, but marker detection is Logic-specific — see the *Markers* note below. Ableton Live is the most likely exception, as it often omits track names and does not export locators as MIDI marker events.

### File type
Both **Type 0** (single-track) and **Type 1** (multi-track) MIDI files are accepted.

- **Type 1** is the recommended format. Export each track separately from Logic Pro X so the tool receives distinct chord and melody tracks.
- **Type 0** (Logic's *Export Selection as MIDI*) is also supported. The tool splits it automatically by MIDI channel, track-name regions, or note density — whichever applies.

### Required tracks (Type 1)
| Track | Contents |
|---|---|
| Track 0 | Tempo, time signature, and **marker events** (Intro, Part A, Chorus…) |
| Any track | Chord voicings — 3–4 simultaneous notes per chord |
| Any track | Lead/melody — single-note line |

Track order does not matter. The tool identifies chords vs. melody automatically (see *Track detection* below).

### Track detection
The tool uses the following priority to identify which track is chords and which is melody:

1. **Track name keywords** — the track name (set in Logic's track header) is split on spaces, underscores, and hyphens, and each word is checked against two lists:
   - Chord words: `chord`, `chords`, `harm`, `comp`, `comping`, `voicing`
   - Melody words: `lead`, `melody`, `sax`, `trumpet`, `vocal`, `flute`, `solo`, `tenor`, `alto`, `bari`, `soprano`, `horn`, `clarinet`, `oboe`, `violin`, `sing`, `vox`
   - Compound names like `guitar_chords` or `guitar_lead` are matched correctly.
   - Instrument names alone (`piano`, `guitar`, `keys`, etc.) are intentionally **not** in either list because they are ambiguous — the same instrument could be playing chords or a lead line.

2. **Note count** — if names are not recognised, the track with more total note-on events is assumed to be chords (chord voicings fire 3–4 notes per chord vs. one at a time for melody).

3. **Polyphony density** — the track with more simultaneous note-on events at the same tick is assumed to be chords.

4. **Sanity check** — if the above produced an implausible result (melody track has more notes than chord track), the two assignments are swapped.

### Markers
Marker events on Track 0 are automatically detected and rendered as bold section labels (e.g. **Intro**, **Part A**) in both PDFs. Add them in Logic Pro X via *Edit → Insert Marker*.

---

## Using midi_transcribe_engine.py directly

```python
from midi_transcribe_engine import LeadSheetEngine

engine = LeadSheetEngine()

# Generate .ly only
result = engine.run(
    midi_path   = "MySong.mid",
    out_dir     = "/path/to/output",
    title       = "My Song",
    composer    = "Your Name",
    instrument  = "tenor_sax",
    on_progress = lambda msg, level: print(msg),
)
print(result.ly_path)
print(result.markers)   # {1: 'Intro', 9: 'Part A', ...}

# Generate .ly and compile to PDF in one call
result, pdfs = engine.run_and_compile(
    midi_path  = "MySong.mid",
    out_dir    = "/path/to/output",
    title      = "My Song",
    composer   = "Your Name",
    instrument = "alto_sax",
)
print(pdfs)  # ['/path/to/MySong-ChordChart.pdf', '/path/to/MySong-LeadSheet.pdf']
```
