"""Path, frozen-bundle asset, log directory, and filename utilities."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def repo_root() -> Path:
    """Return the root `stellar_theory_tools` directory (or PyInstaller bundle dir)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def asset_path(*parts: str) -> Path:
    """Resolve a path relative to the workspace root (or PyInstaller _MEIPASS)."""
    return repo_root().joinpath(*parts)


def user_log_dir(app_name: str = "StellarTheoryStudio") -> Path:
    """Return a writable per-user log directory across macOS, Windows, and Linux."""
    candidates: list[Path] = []
    if sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Logs" / app_name)
    elif sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / app_name / "Logs")
        candidates.append(Path.home() / "AppData" / "Local" / app_name / "Logs")
    else:
        xdg_state = os.environ.get("XDG_STATE_HOME")
        if xdg_state:
            candidates.append(Path(xdg_state) / app_name)
        candidates.append(Path.home() / ".local" / "state" / app_name)

    candidates.append(Path(tempfile.gettempdir()) / app_name)

    for directory in candidates:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / ".write_test"
            probe.write_text("", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return directory
        except OSError:
            continue

    return Path(tempfile.gettempdir())


def user_data_dir(app_name: str = "StellarTheoryStudio") -> Path:
    """
    Return a writable per-user folder for settings, templates and app-made files.

    A packaged app cannot write inside itself, so anything the app saves on its own
    (rather than where the user chose) belongs here: Application Support on macOS,
    %APPDATA% on Windows, $XDG_DATA_HOME (or ~/.local/share) elsewhere.
    """
    override = os.environ.get("STELLAR_STUDIO_DATA_DIR")
    if override:
        directory = Path(override).expanduser()
    elif sys.platform == "darwin":
        directory = Path.home() / "Library" / "Application Support" / app_name
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA")
        directory = (Path(base) if base else Path.home() / "AppData" / "Roaming") / app_name
    else:
        base = os.environ.get("XDG_DATA_HOME")
        directory = (Path(base) if base else Path.home() / ".local" / "share") / app_name
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def sanitize_filename(name: str, fallback: str = "output") -> str:
    """Sanitize a user-provided label or song title into a safe single filename stem."""
    cleaned = _UNSAFE_FILENAME_RE.sub("_", str(name or "").strip())
    cleaned = cleaned.replace("..", "_").strip(" ._")
    return cleaned or fallback
