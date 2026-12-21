#!/usr/bin/env python3
"""
Standalone CLI for Stellar Theory Pack Generator (Game Audio Pack — Phase 1).

Examples:
    python3 pack_generator/cli.py game "~/Music/musiversal_files/downloads/Atacama" -o ./Atacama_GamePack
    python3 pack_generator/cli.py game "~/Music/musiversal_files/downloads" -o ./Stellar_GamePack --bars 16 --lufs -14
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pack_generator.catalog import scan_catalog  # noqa: E402
from pack_generator.game_pack import export_game_pack  # noqa: E402
from pack_generator.sample_pack import export_sample_pack  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stellar Theory Automated Pack Generator")
    sub = parser.add_subparsers(dest="command", required=True)

    gp = sub.add_parser("game", help="Generate a seamless Game Audio Pack from 1 song or a full catalog")
    gp.add_argument("source", help="Master WAV, single song folder, or catalog downloads folder")
    gp.add_argument("-o", "--output", required=True, help="Output folder for the generated pack")
    gp.add_argument("--pack-name", default="Game Music Pack", help="Pack title in README.txt")
    gp.add_argument("--prefix", default="", help="Optional filename prefix (default: none — Setting-first naming per Unity/Fab guide)")
    gp.add_argument("--include-bpm-key", action="store_true", help="Include BPM & key inside exported filenames")
    gp.add_argument("--bars", default="auto", help="Target loop length in bars or 'auto' by song sections (default: auto)")
    gp.add_argument("--lufs", type=float, default=-14.0, help="Target integrated LUFS (-14 to -12 recommended; default: -14.0)")
    gp.add_argument("--ceiling", type=float, default=-0.5, help="Peak ceiling in dB (<= -0.3 dB required by Unity/Fab; default: -0.5)")
    gp.add_argument("--tail-wrap", type=float, default=1200.0, help="Reverb tail-wrap length in ms (default: 1200)")
    gp.add_argument("--bit-depth", type=int, choices=(16, 24), default=16, help="WAV bit depth (default: 16)")
    gp.add_argument("--sample-rate", type=int, choices=(0, 44100, 48000), default=44100, help="Output sample rate in Hz, 0=keep original (default: 44100)")
    gp.add_argument("--mood", choices=("auto", "menu", "exploration", "battle", "town", "boss", "other"), default="auto", help="Gameplay setting tag (default: auto)")
    gp.add_argument("--ogg", action="store_true", help="Also export OGG Vorbis copies in 05_OGG_Web/")
    gp.add_argument("--no-wav", action="store_true", help="Skip WAV export")
    gp.add_argument("--no-non-loop", action="store_true", help="Skip full Non-Loop ending version")
    gp.add_argument("--intro-outro", action="store_true", help="Also export Intro/Outro cue splits")
    gp.add_argument("--no-variations", action="store_true", help="Skip No_Drums, Drums_Only, and No_Melody alternate versions")
    gp.add_argument("--no-sampler", action="store_true", help="Skip 10-second-per-track Preview_Sampler_10s.wav")

    sp = sub.add_parser("samples", help="Generate a Sample Pack & Playable GM Drum Kit (.sfz + .dspreset)")
    sp.add_argument("source", help="Song folder or catalog downloads folder")
    sp.add_argument("-o", "--output", required=True, help="Output folder for the generated sample pack")
    sp.add_argument("--pack-name", default="Sample & Drum Kit Pack", help="Pack title")
    sp.add_argument("--prefix", default="ST", help="Filename prefix (default: ST)")
    sp.add_argument(
        "--drum-source",
        choices=("hybrid_mixed", "close_mic_polished", "close_mic_dry", "stereo_stem"),
        default="hybrid_mixed",
        help="Drum one-shot audio source (default: hybrid_mixed)",
    )
    sp.add_argument(
        "--kit-grouping",
        choices=("by_drummer", "per_song", "combined"),
        default="by_drummer",
        help="How to pool drum hits into playable kits (default: by_drummer)",
    )
    sp.add_argument("--vel-layers", type=int, default=3, help="Velocity layers per drum piece (default: 3)")
    sp.add_argument("--round-robins", type=int, default=3, help="Round robins per velocity tier (default: 3)")
    sp.add_argument("--normalize-each", action="store_true", help="Normalize every drum hit to -1 dBFS instead of natural kit dynamics")
    sp.add_argument("--loop-bars", type=int, choices=(2, 4, 8), default=4, help="Stem loop bar length (default: 4)")
    sp.add_argument("--sample-rate", type=int, choices=(44100, 48000), default=44100, help="Output sample rate (default: 44100)")
    sp.add_argument("--bit-depth", type=int, choices=(16, 24), default=16, help="WAV bit depth (default: 16)")
    sp.add_argument("--no-drum-kit", action="store_true", help="Skip drum kit extraction")
    sp.add_argument("--no-loops", action="store_true", help="Skip stem loop extraction")
    sp.add_argument("--no-notes", action="store_true", help="Skip one-note / chord stab extraction")

    args = parser.parse_args(argv)

    if args.command == "game":
        songs = scan_catalog(args.source)
        playable = [s for s in songs if s.master_wav]
        if not playable:
            print(f"No master WAVs found under: {args.source}", file=sys.stderr)
            return 1

        print(f"Found {len(playable)} track(s). Generating Game Audio Pack -> {args.output}")
        track_dicts = []
        parsed_bars = None if str(args.bars).lower() == "auto" else int(args.bars)
        for s in playable:
            d = s.to_dict()
            d["loop_bars"] = parsed_bars
            if args.mood != "auto":
                d["mood"] = args.mood
            track_dicts.append(d)

        res = export_game_pack(
            tracks=track_dicts,
            output_dir=args.output,
            pack_name=args.pack_name,
            prefix=args.prefix,
            include_bpm_key_in_name=args.include_bpm_key,
            target_lufs=args.lufs,
            true_peak_db=args.ceiling,
            tail_wrap_ms=args.tail_wrap,
            export_wav=not args.no_wav,
            export_ogg=args.ogg,
            bit_depth=args.bit_depth,
            sample_rate=args.sample_rate or None,
            include_non_loop=not args.no_non_loop,
            include_intro_outro=args.intro_outro,
            include_no_drums=not args.no_variations,
            include_drums_only=not args.no_variations,
            include_no_melody=not args.no_variations,
            include_sampler_preview=not args.no_sampler,
            log_cb=print,
        )
        print(
            f"Done: {res['exported_count']} exported, {res['error_count']} error(s). "
            f"Tracklist: {res['tracklist_csv']}"
        )
        return 0 if res["error_count"] == 0 else 2

    if args.command == "samples":
        songs = scan_catalog(args.source)
        if not songs:
            print(f"No songs found under: {args.source}", file=sys.stderr)
            return 1
        print(f"Found {len(songs)} song(s). Generating Sample & Drum Kit Pack -> {args.output}")
        res = export_sample_pack(
            songs=[s.to_dict() for s in songs],
            output_dir=args.output,
            pack_name=args.pack_name,
            prefix=args.prefix,
            drum_source_mode=args.drum_source,
            kit_grouping=args.kit_grouping,
            velocity_layers=args.vel_layers,
            round_robins=args.round_robins,
            playable_dynamics=not args.normalize_each,
            loop_bars=args.loop_bars,
            include_drum_kit=not args.no_drum_kit,
            include_loops=not args.no_loops,
            include_one_notes=not args.no_notes,
            sample_rate=args.sample_rate,
            bit_depth=args.bit_depth,
            log_cb=print,
        )
        print(
            f"Done: {res['exported_loops']} loop(s), {res['exported_notes']} one-note/stab(s), "
            f"{res['exported_kits']} drum kit(s) ({res['total_drum_hits']} hits), {res['error_count']} error(s)."
        )
        return 0 if res["error_count"] == 0 else 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
