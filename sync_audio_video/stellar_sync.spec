# stellar_sync.spec
# -----------------
# PyInstaller spec file for the Stellar Theory Audio Video Sync Tool.
#
# Usage (from the project folder):
#   pyinstaller stellar_sync.spec
#
# Output:
#   dist/Stellar Theory Sync.app   (macOS app bundle)
#
# Requirements before building:
#   pip install pyinstaller librosa scipy soundfile numpy pillow
#   brew install ffmpeg
#
# Notes:
#   - ffmpeg is bundled inside the app so end users need no extra installs.
#   - The spec detects ffmpeg at the Homebrew paths for both Apple Silicon
#     and Intel Macs. If your ffmpeg is elsewhere, update FFMPEG_PATH below.

import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# ── Locate ffmpeg ─────────────────────────────────────────────────────────────
# Try Apple Silicon path first, then Intel, then fall back to whatever is on PATH
FFMPEG_CANDIDATES = [
    "/opt/homebrew/bin/ffmpeg",   # Apple Silicon Homebrew
    "/usr/local/bin/ffmpeg",      # Intel Homebrew
]

FFMPEG_PATH = None

# First try known Homebrew locations, resolving symlinks
for candidate in FFMPEG_CANDIDATES:
    if os.path.exists(candidate):
        try:
            import subprocess as _sp
            FFMPEG_PATH = _sp.check_output(
                ["realpath", candidate], text=True
            ).strip()
        except Exception:
            FFMPEG_PATH = os.path.realpath(candidate)
        break

# Fall back to whatever is on PATH
if not FFMPEG_PATH:
    import shutil
    found = shutil.which("ffmpeg")
    if found:
        FFMPEG_PATH = os.path.realpath(found)

if FFMPEG_PATH is None:
    raise RuntimeError(
        "ffmpeg not found. Install with: brew install ffmpeg\n"
        "If ffmpeg is in a non-standard location, set FFMPEG_PATH manually in this spec file."
    )

print(f"[stellar_sync.spec] Bundling ffmpeg from: {FFMPEG_PATH}")

# ffprobe lives in the same directory as ffmpeg
FFPROBE_PATH = os.path.join(os.path.dirname(FFMPEG_PATH), "ffprobe")
if not os.path.isfile(FFPROBE_PATH):
    raise RuntimeError(
        f"ffprobe not found at {FFPROBE_PATH}. "
        "It should be installed alongside ffmpeg."
    )
print(f"[stellar_sync.spec] Bundling ffprobe from: {FFPROBE_PATH}")

# ── Hidden imports ────────────────────────────────────────────────────────────
# librosa and soundfile have dynamic imports that PyInstaller misses.
hidden_imports = (
    collect_submodules("librosa")
    + collect_submodules("soundfile")
    + collect_submodules("scipy")
    + collect_submodules("scipy.signal")
    + collect_submodules("sklearn")       # librosa pulls in scikit-learn
    + collect_submodules("numba")         # librosa optional but often pulled in
    + [
        "soundfile",
        "scipy.signal",
        "scipy._lib.array_api_compat.numpy.fft",
        "sklearn.utils._cython_blas",
        "sklearn.neighbors.typedefs",
        "sklearn.neighbors._typedefs",
        "sklearn.utils._weight_vector",
        "tkinter",
        "tkinter.filedialog",
        "PIL._tkinter_finder",
    ]
)

# ── Data files ────────────────────────────────────────────────────────────────
datas = (
    collect_data_files("librosa")
    + collect_data_files("soundfile")
)

# ── Analysis ──────────────────────────────────────────────────────────────────
a = Analysis(
    ["sync_gui.py"],                    # entry point
    pathex=["."],
    binaries=[
        (FFMPEG_PATH,  "."),            # bundle ffmpeg next to the executable
        (FFPROBE_PATH, "."),            # bundle ffprobe next to the executable
    ],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "IPython",
        "jupyter",
        "notebook",
        "sphinx",
        "pytest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Stellar Theory Sync",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,                      # no terminal window
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Stellar Theory Sync",
)

app = BUNDLE(
    coll,
    name="Stellar Theory Sync.app",
    icon=None,                          # set to "icon.icns" if you create one
    bundle_identifier="com.stellartheory.audiovideosync",
    info_plist={
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,  # allow dark mode
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1",
        "NSHumanReadableCopyright": "Stellar Theory. Uses ffmpeg (ffmpeg.org).",
    },
)
