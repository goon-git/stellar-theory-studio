#!/usr/bin/env python3
"""
midi_transcribe_cli.py  —  Stellar Theory Lead Sheet Generator  (command-line interface)
========================================================================================
Usage:
    python midi_transcribe_cli.py <midi_file> [options]

Options:
    --title     "Song Title"          (default: MIDI filename)
    --composer  "Composer Name"       (default: blank)
    --instrument tenor_sax            (default: c / concert pitch)
    --out-dir   /path/to/output       (default: same folder as MIDI)
    --ly-only                         Generate .ly file only, skip LilyPond compile

Instrument keys:
    c / concert / piano / flute / violin / guitar / trombone
    trumpet / clarinet / tenor_sax / soprano_sax / flugelhorn / cornet
    alto_sax / bari_sax / eb_clarinet
    horn / french_horn / english_horn

Examples:
    python midi_transcribe_cli.py MySong.mid --title "My Song" --composer "Your Name" --instrument tenor_sax
    python midi_transcribe_cli.py MySong.mid --instrument alto_sax --out-dir ~/Desktop/sheets
    python midi_transcribe_cli.py MySong.mid --ly-only
"""

import argparse, os, sys

# Allow running from the project directory directly
sys.path.insert(0, os.path.dirname(__file__))
from midi_transcribe_engine import LeadSheetEngine


# ── Colour codes for terminal output ─────────────────────────────────────────
_RESET  = "\033[0m"
_BOLD   = "\033[1m"
_GREEN  = "\033[32m"
_YELLOW = "\033[33m"
_RED    = "\033[31m"
_DIM    = "\033[2m"

_LEVEL_COLOURS = {
    "info":    _RESET,
    "success": _GREEN + _BOLD,
    "warn":    _YELLOW,
    "error":   _RED + _BOLD,
    "debug":   _DIM,
}

def _print(msg: str, level: str = "info"):
    prefix = {"info": "  ", "success": "✓ ", "warn": "⚠ ", "error": "✗ ", "debug": "  "}.get(level, "  ")
    colour = _LEVEL_COLOURS.get(level, _RESET)
    print(f"{colour}{prefix}{msg}{_RESET}")


# ── Argument parser ───────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog        = "lead_sheet",
        description = "Stellar Theory Lead Sheet Generator — MIDI → LilyPond → PDF",
        epilog      = "LilyPond (free) required for PDF output: https://lilypond.org/download.html",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("midi", nargs="?", default="",           help="Path to MIDI file")
    p.add_argument("--title",        default="",  metavar="TITLE",    help="Song title")
    p.add_argument("--composer",     default="",  metavar="NAME",     help="Composer name")
    p.add_argument("--instrument",   default="c", metavar="KEY",      help="Instrument key (see --list-instruments)")
    p.add_argument("--out-dir",      default="",  metavar="DIR",      help="Output directory (default: MIDI folder)")
    p.add_argument("--ly-only",      action="store_true",             help="Write .ly file only, do not compile")
    p.add_argument("--list-instruments", action="store_true",         help="Print all supported instrument names and exit")
    return p


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    parser = build_parser()
    args   = parser.parse_args()

    # List instruments and exit
    if args.list_instruments:
        print("\nSupported instruments:\n")
        # Group by transposition
        from midi_transcribe_engine import _INST_TABLE
        groups = {}
        for key, inst in _INST_TABLE.items():
            groups.setdefault(inst.semitones_up, []).append(key)
        labels = {0: "C (concert pitch)", 2: "Bb (transpose +2 semitones)",
                  7: "F (transpose +7 semitones)", 9: "Eb (transpose +9 semitones)"}
        for semitones in sorted(groups):
            print(f"  {labels.get(semitones, f'+{semitones} semitones')}:")
            for key in sorted(groups[semitones]):
                print(f"    {key}")
            print()
        sys.exit(0)

    # Validate MIDI path
    if not args.midi:
        parser.print_help()
        sys.exit(1)
    if not os.path.isfile(args.midi):
        print(f"\n{_RED}✗ MIDI file not found: {args.midi}{_RESET}\n")
        sys.exit(1)

    out_dir = args.out_dir or os.path.dirname(os.path.abspath(args.midi))

    # ── Banner ────────────────────────────────────────────────────────────
    print(f"\n{_BOLD}  STELLAR THEORY  —  Lead Sheet Generator{_RESET}")
    print(f"  {_DIM}ST-TOOLS-002{_RESET}\n")

    # Warn if title/composer not supplied
    if not args.title:
        clean = os.path.splitext(os.path.basename(args.midi))[0].replace("_", " ")
        print(f"{_YELLOW}⚠  No --title given. Title will be: \"{clean}\"{_RESET}")
        print(f"   Use --title \"Song Name\" to set it explicitly.\n")
    if not args.composer:
        print(f"{_YELLOW}⚠  No --composer given. Composer field will be blank.{_RESET}")
        print(f"   Use --composer \"Your Name\" to set it.\n")

    engine = LeadSheetEngine()

    try:
        if args.ly_only:
            # Generate .ly only
            result = engine.run(
                midi_path   = args.midi,
                out_dir     = out_dir,
                title       = args.title,
                composer    = args.composer,
                instrument  = args.instrument,
                on_progress = _print,
            )
            _print(f"Done.  Output: {result.ly_path}", "success")
            _print("To compile:  lilypond \"" + result.ly_path + '"', "info")
        else:
            # Generate .ly and compile to PDF
            result, pdfs = engine.run_and_compile(
                midi_path   = args.midi,
                out_dir     = out_dir,
                title       = args.title,
                composer    = args.composer,
                instrument  = args.instrument,
                on_progress = _print,
            )
            print()
            _print("Output files:", "success")
            _print(f"  {result.ly_path}", "info")
            for pdf in pdfs:
                _print(f"  {pdf}", "info")

    except Exception as exc:
        _print(str(exc), "error")
        sys.exit(1)

    print()


if __name__ == "__main__":
    main()
