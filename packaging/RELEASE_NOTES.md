## Stellar Theory Studio [version]

Standalone desktop app, no Python installation required.

| Platform | Download |
|----------|----------|
| macOS (Apple Silicon) | `StellarTheoryStudio-[version]-mac.zip` |
| Windows 10/11 | `StellarTheoryStudio-[version]-windows.zip` |

---

### macOS Installation
1. Unzip the file
2. Move `Stellar Theory Studio.app` to your Applications folder
3. Right-click the app → **Open**
4. If macOS blocks it, open Terminal and run:
   ```
   xattr -cr "/Applications/Stellar Theory Studio.app"
   ```
5. The app will open normally after that. This is a one-time step.

---

### Windows Installation
1. Unzip the file and keep the `Stellar Theory Studio` folder together
2. Run `Stellar Theory Studio.exe`
3. If Windows SmartScreen appears, click **More info → Run anyway**

---

### Requirements
- **ffmpeg** must be installed for the video tools and MP3 export
  - macOS: `brew install ffmpeg`
  - Windows: `winget install ffmpeg`, or [ffmpeg.org/download](https://ffmpeg.org/download.html)
- Optional: **LilyPond** for MIDI Transcriber PDFs, **Demucs** for AI stem splitting

---

Built by Stellar Theory. Free, local, no account required. Licensed under GPLv3.
[github.com/goon-git](https://github.com/goon-git)
