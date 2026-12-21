"""
Stellar Theory Pack Generator
=============================
Automated Game Audio Pack (seamless loops, Intro/Loop/Outro, adaptive layers, WAV+OGG)
and Sample / Playable Drum Kit Pack generator.
"""

from .catalog import CatalogSong, scan_catalog
from .drum_kit import (
    GM_DRUM_MAP,
    DrumHitCandidate,
    export_drum_kit_bundle,
    extract_drum_hits_from_song,
    write_decent_sampler_kit,
    write_sfz_kit,
)
from .game_pack import (
    GameLoopCandidate,
    analyze_game_track,
    classify_game_mood,
    export_game_pack,
    export_game_track,
    render_seam_preview_wav,
    render_seamless_loop,
)
from .sample_pack import (
    SampleCandidate,
    export_sample_pack,
    extract_one_notes_and_stabs,
    extract_stem_loops,
    render_audio_preview_wav_bytes,
    scan_song_sample_candidates,
)

__all__ = [
    "CatalogSong",
    "scan_catalog",
    "GM_DRUM_MAP",
    "DrumHitCandidate",
    "extract_drum_hits_from_song",
    "export_drum_kit_bundle",
    "write_sfz_kit",
    "write_decent_sampler_kit",
    "GameLoopCandidate",
    "analyze_game_track",
    "classify_game_mood",
    "render_seamless_loop",
    "render_seam_preview_wav",
    "export_game_track",
    "export_game_pack",
    "SampleCandidate",
    "extract_stem_loops",
    "extract_one_notes_and_stabs",
    "scan_song_sample_candidates",
    "render_audio_preview_wav_bytes",
    "export_sample_pack",
]
