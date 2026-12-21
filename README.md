# Stellar Theory Studio

Free desktop tools for musicians who make their own music, videos and promo. Everything runs on your computer. There's no account, no ads and no uploads.

## What's inside

**Audio and video**
- **Silent Buffer**: adds clean silence and a tiny fade-in to the start of your masters, so streaming services don't clip the first note.
- **Audio / Video Sync**: lines up a phone or camera video with your studio audio automatically, and can join several takes.
- **Clip Generator**: cuts vertical 9:16 clips for Reels, Shorts and TikTok from a wide video, with hook text, captions and your logo.
- **Clip Concatenator**: joins clips into one video. It works without re-encoding when it can, and handles mixed phone orientations.
- **Pack Generator**: turns finished songs into game music packs (seamless loops, alternate versions, a license file) and sample or drum kit packs.
- **Rough Mix Studio**: makes a quick balanced rough mix from your stems, with an A/B player, and exports EQ settings as Logic and VST3 presets.
- **Audio to MIDI**: pulls chords, melody, bass and drums out of a song as MIDI that lines up with your DAW's grid.

**Visualizers**
- **Parallax Visualizer**: a pixel-art scene that moves to your music, exported as MP4.
- **Album Visualizer**: animates your cover art to your song and records it as a video.

**Theory and catalog**
- **ST Theory**: chord and scale calculator, guitar and bass fretboard and piano views, and it can play chords straight into your DAW over MIDI.
- **MIDI Transcriber**: turns a MIDI file into a chord chart and a lead sheet, including for Bb, Eb and F instruments.
- **Catalog Tracker**: tracks each song's progress through production, saved as a CSV file you own.

## Download

Get the latest version from the [Releases page](../../releases/latest):

- **Mac** (Apple Silicon, macOS 11 or newer): `StellarTheoryStudio-vX.Y.Z-mac.zip`
- **Windows** (10 or 11, 64-bit): `StellarTheoryStudio-vX.Y.Z-windows.zip`

### Mac

1. Unzip the file.
2. Move **Stellar Theory Studio.app** to your Applications folder.
3. Right-click the app and choose **Open**.
4. If macOS says the app is damaged or can't be opened, open Terminal, paste this, and press Return:
   ```
   xattr -cr "/Applications/Stellar Theory Studio.app"
   ```
   It only needs doing once. It happens because the app isn't signed with a paid Apple developer account.

### Windows

1. Unzip the file and keep the **Stellar Theory Studio** folder together. The app needs everything in it.
2. Run **Stellar Theory Studio.exe**.
3. If SmartScreen appears, click **More info**, then **Run anyway**.

The window uses Microsoft Edge WebView2, which is already on Windows 10 and 11. If the window stays blank, install it from [Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/).

## Also install

- **FFmpeg** (needed by the video tools, Silent Buffer's MP3 option and some audio formats):
  - Mac: install [Homebrew](https://brew.sh), then run `brew install ffmpeg`.
  - Windows: run `winget install ffmpeg` in a terminal, or download it from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to your PATH.
- **LilyPond** (optional, only for MIDI Transcriber PDFs): [lilypond.org](https://lilypond.org/download.html).
- **Demucs** (optional, AI stem splitting in Audio to MIDI): `pipx install demucs`. The built-in splitter works without it.

The sidebar's **System Checks** panel shows which of these the app can find.

## Where your files go

Each tool saves next to the file you gave it, or to the folder you choose. Settings and Rough Mix templates are kept in:

- Mac: `~/Library/Application Support/StellarTheoryStudio`
- Windows: `%APPDATA%\StellarTheoryStudio`

## Run from source

Requires Python 3.12 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -r packaging/requirements.txt
.venv/bin/python stellar_studio/main.py            # desktop window
.venv/bin/python stellar_studio/main.py --browser  # or in your web browser
```

To build the app yourself, run `packaging/build_mac.sh` or `packaging\build_windows.bat`. Pushing a tag like `v1.0.0` builds both versions on GitHub and attaches them to a release.

## License

Stellar Theory Studio is free software under the [GNU General Public License v3](LICENSE). You can use it for anything, including commercial music, and share or change it. If you share a changed version, share its source code under the same license.

Made by [Stellar Theory](https://github.com/goon-git).
