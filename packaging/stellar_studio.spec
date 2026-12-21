# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller build for Stellar Theory Studio (macOS .app and Windows folder).

Run from the repo root with packaging/build_mac.sh or packaging/build_windows.bat.
Bundled files keep the repo's folder layout, because the tools find them through
stellar_common.repo_root(), which points inside the bundle when the app is packaged.
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
VERSION = os.environ.get("STUDIO_VERSION", "0.0.0-dev").lstrip("v")
APP_NAME = "Stellar Theory Studio"
ICON_DIR = ROOT / "packaging" / "build"

# Folders whose single-file engines the adapters import by plain module name.
TOOL_DIRS = [
    "clip_generator",
    "clip_concatenator",
    "midi_transcriber",
    "parallax",
    "silent_buffer",
    "sync_audio_video",
]

hiddenimports = (
    collect_submodules("api")
    + collect_submodules("stellar_common")
    + collect_submodules("audio_to_midi")
    + collect_submodules("rough_mix")
    + collect_submodules("pack_generator")
    + [
        "clip_generator",
        "concat_clips",
        "midi_transcribe_engine",
        "parallax_engine",
        "parallax_asset_gen",
        "silent_buffer",
        "syncer",
    ]
)
hiddenimports = [m for m in hiddenimports if ".tests" not in m and not m.endswith(".cli")]


def tree(rel: str):
    """Bundle a repo folder (or file) at the same relative path inside the app."""
    src = ROOT / rel
    return (str(src), str(Path(rel) if src.is_dir() else Path(rel).parent))


# The app shows this version; release builds get it from the git tag.
ICON_DIR.mkdir(parents=True, exist_ok=True)
(ICON_DIR / "VERSION").write_text(VERSION + "\n", encoding="utf-8")

datas = [
    (str(ICON_DIR / "VERSION"), "stellar_studio"),
    tree("stellar_studio/ui"),
    tree("logo/exports"),
    tree("rough_mix/defaults"),
    tree("parallax/scenes"),
    tree("parallax/sprites"),
    tree("parallax/packs/delainey"),
    tree("production_dashboard/Production Status - Example.csv"),
    (str(ROOT / "LICENSE"), "."),
]
datas += collect_data_files("librosa")
datas += collect_data_files("pedalboard")

a = Analysis(
    [str(ROOT / "stellar_studio" / "main.py")],
    pathex=[str(ROOT), str(ROOT / "stellar_studio")] + [str(ROOT / d) for d in TOOL_DIRS],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # Optional or developer-only packages that would add hundreds of MB.
        "torch",
        "torchaudio",
        "demucs",
        "pygame",
        "matplotlib",
        "IPython",
        "jupyter",
        "pytest",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(ICON_DIR / ("StellarTheoryStudio.ico" if sys.platform == "win32" else "StellarTheoryStudio.icns")),
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP_NAME)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ICON_DIR / "StellarTheoryStudio.icns"),
        bundle_identifier="com.stellartheory.studio",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "NSHumanReadableCopyright": "Stellar Theory. Licensed under the GNU GPL v3.",
        },
    )
