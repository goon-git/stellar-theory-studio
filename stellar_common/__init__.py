"""
stellar_common
==============
Zero-UI shared foundation for all Stellar Theory desktop apps and CLI tools.
"""

from .audio_analysis import (
    align_beat_grid,
    detect_exact_bpm,
    detect_key,
    find_zero_crossing,
    load_audio_mono,
    read_audio_file,
    measure_lufs,
    normalize_lufs,
    read_midi_tempo_and_key,
)
from .brand import (
    THEME,
    load_logo_svg,
    theme_css_vars,
    vinyl_sleeve_light_texture_path,
    vinyl_sleeve_texture_path,
)
from .jobs import JobContext, JobEvent, JobLogHandler, JobRunner, JobState
from .media import MediaInfo, format_time, parse_time, probe_media
from .paths import asset_path, repo_root, sanitize_filename, user_data_dir, user_log_dir
from .tools import (
    check_tool_runnable,
    find_ffmpeg,
    find_ffprobe,
    find_lilypond,
    find_tool,
    subprocess_kwargs,
)

__all__ = [
    "align_beat_grid",
    "detect_exact_bpm",
    "detect_key",
    "find_zero_crossing",
    "load_audio_mono",
    "read_audio_file",
    "measure_lufs",
    "normalize_lufs",
    "read_midi_tempo_and_key",
    "THEME",
    "load_logo_svg",
    "theme_css_vars",
    "vinyl_sleeve_texture_path",
    "vinyl_sleeve_light_texture_path",
    "JobContext",
    "JobEvent",
    "JobLogHandler",
    "JobRunner",
    "JobState",
    "MediaInfo",
    "format_time",
    "parse_time",
    "probe_media",
    "asset_path",
    "repo_root",
    "sanitize_filename",
    "user_data_dir",
    "user_log_dir",
    "check_tool_runnable",
    "find_ffmpeg",
    "find_ffprobe",
    "find_lilypond",
    "find_tool",
    "subprocess_kwargs",
]
