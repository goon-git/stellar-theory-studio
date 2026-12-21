"""Cross-platform discovery and subprocess helpers for FFmpeg, ffprobe, and LilyPond."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Any


def subprocess_kwargs(text: bool = False) -> dict[str, Any]:
    """Safe subprocess kwargs: UTF-8 decoding with replacement, no console flash on Windows."""
    kwargs: dict[str, Any] = {}
    if text:
        kwargs["text"] = True
        kwargs["encoding"] = "utf-8"
        kwargs["errors"] = "replace"
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def find_tool(name: str, extra_mac_paths: tuple[str, ...] = ()) -> str:
    """
    Locate an external CLI binary (ffmpeg, ffprobe, lilypond, etc.):
    1. PyInstaller bundle (_MEIPASS, macOS Contents/Frameworks, executable dir / _internal)
    2. System PATH via shutil.which
    3. macOS Homebrew / standard install directories (for Finder-launched .app bundles)
    Falls back to bare binary name if not found.
    """
    bin_name = (
        f"{name}.exe"
        if sys.platform == "win32" and not name.lower().endswith(".exe")
        else name
    )

    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.extend([
                os.path.join(meipass, bin_name),
                os.path.normpath(os.path.join(meipass, "..", "Frameworks", bin_name)),
            ])
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend([
            os.path.join(exe_dir, bin_name),
            os.path.join(exe_dir, "_internal", bin_name),
        ])

    for path in candidates:
        if os.path.isfile(path):
            return path

    found = shutil.which(bin_name) or shutil.which(name)
    if found:
        return found

    if sys.platform == "darwin":
        mac_dirs = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")
        for directory in mac_dirs:
            path = os.path.join(directory, bin_name)
            if os.path.isfile(path):
                return path
        for path in extra_mac_paths:
            if os.path.isfile(path):
                return path

    return bin_name


def find_ffmpeg() -> str:
    return find_tool("ffmpeg")


def find_ffprobe() -> str:
    return find_tool("ffprobe")


def find_lilypond() -> str:
    return find_tool(
        "lilypond",
        extra_mac_paths=(
            "/Applications/LilyPond.app/Contents/Resources/bin/lilypond",
            os.path.expanduser("~/Applications/LilyPond.app/Contents/Resources/bin/lilypond"),
        ),
    )


def check_tool_runnable(
    tool_path: str, version_flag: str = "-version", timeout: float = 5.0
) -> tuple[bool, str]:
    """
    Verify that an external CLI binary exists AND executes cleanly (catching broken dylibs
    like missing libass on macOS Homebrew as well as FileNotFoundError).
    Returns (ok, detail_line).
    """
    try:
        proc = subprocess.run(
            [tool_path, version_flag],
            capture_output=True,
            timeout=timeout,
            **subprocess_kwargs(text=True),
        )
    except FileNotFoundError:
        return False, f"Not found ({tool_path})"
    except OSError as exc:
        return False, f"Cannot execute ({exc})"
    except subprocess.TimeoutExpired:
        return False, "Timed out checking version"

    first_out = (proc.stdout or "").strip().splitlines()
    first_err = (proc.stderr or "").strip().splitlines()
    if proc.returncode == 0:
        return True, first_out[0] if first_out else "Available"
    detail = first_err[0] if first_err else f"Exited with code {proc.returncode}"
    return False, detail
