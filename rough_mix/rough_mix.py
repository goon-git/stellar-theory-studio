#!/usr/bin/env python3
"""
Rough Mix — Multitrack-to-Bus Calibration & Logic Pro Template Generator CLI.

Examples:
  # Standard folder mode:
  python3 rough_mix/rough_mix.py --raw ./raw_tracks --ref ./ref_stems --out ./output

  # Direct Musiversal song calibration (reads QuickMix zip + Deliverables stems directly):
  python3 rough_mix/rough_mix.py --musiversal-song "~/Music/musiversal_files/downloads/My Song" --out ./rough_mix/my_song_out

  # Inspect installed AU / VST3 plugins:
  python3 rough_mix/rough_mix.py --list-plugins
  python3 rough_mix/rough_mix.py --inspect-plugin "TDR Nova"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(PKG_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dsp_engine import (  # noqa: E402
    load_pairs_from_folders,
    load_pairs_from_musiversal_song,
    run_calibration,
)
from plugins import inspect_plugin_parameters, list_installed_plugins  # noqa: E402
from reports import write_all_reports  # noqa: E402
from template_builder import (  # noqa: E402
    apply_universal_template,
    calibrate_universal_template,
    parse_bus_anchors,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multitrack-to-Bus Rough Mix Calibrator & Logic Pro Template Generator")
    parser.add_argument("--raw", type=Path, help="Folder of raw multitrack bus subfolders (raw_tracks/<bus>/*.wav)")
    parser.add_argument("--ref", type=Path, help="Folder of engineer reference group stems (ref_stems/<bus>.wav)")
    parser.add_argument("--musiversal-song", type=Path, help="Direct path to a Musiversal song folder (reads QuickMix zip + Deliverables)")
    parser.add_argument(
        "--template-songs",
        type=Path,
        nargs="+",
        help="Phase 2: Calibrate a Universal Template averaged across multiple Musiversal song folders",
    )
    parser.add_argument(
        "--template-name",
        default="Stellar Theory",
        help="Name for Universal Template & DAW preset folder (default: 'Stellar Theory')",
    )
    parser.add_argument(
        "--bus-anchor",
        action="append",
        default=[],
        help="Optional per-bus anchor weight, e.g. --bus-anchor bass=Finally:3.0 (repeatable)",
    )
    parser.add_argument(
        "--apply-template",
        type=Path,
        default=None,
        help="Phase 2 Blind Apply: Apply a saved universal_template.json to --musiversal-song (or --raw) without peeking at reference stems",
    )
    parser.add_argument("--session-hint", default=None, help="Optional Quick Mix session substring (e.g. the engineer's name)")
    parser.add_argument("--out", type=Path, default=Path("./output"), help="Output directory (default: ./output)")
    parser.add_argument("--headroom", type=float, default=-6.0, help="Final rough mix True Peak headroom in dBFS (default: -6.0)")
    parser.add_argument("--max-eq-db", type=float, default=4.0, help="Safety cap on bus EQ bell/shelf gains in dB (default: 4.0)")
    parser.add_argument("--ab-lufs", type=float, default=-14.0, help="Target LUFS for fair A/B renders (default: -14.0)")
    parser.add_argument("--no-tdr-nova", action="store_true", help="Use pedalboard built-in biquad filters instead of TDR Nova VST3")
    parser.add_argument(
        "--comp-engine",
        choices=["clean", "nova", "uad"],
        default="clean",
        help="Bus compression engine: 'clean' (pedalboard), 'nova' (TDR Nova W-Band), or 'uad' (API 2500 + LA-2A Silver)",
    )
    parser.add_argument(
        "--warmth",
        choices=["off", "subtle", "warm"],
        default="off",
        help="Optional UAD analog warmth: Pultec EQP-1A (Bass/Drums) + Oxide Tape 15 IPS (all busses)",
    )
    parser.add_argument(
        "--daw",
        choices=["logic", "vst3", "all"],
        default="logic",
        help="Target DAW preset format: 'logic' (.aupreset), 'vst3' (.vstpreset for Cubase/Ableton/Reaper/Studio One/Bitwig/FL), or 'all'",
    )
    parser.add_argument(
        "--install-presets",
        action="store_true",
        help="Install generated presets into your OS standard AU/VST3 preset directories (Stellar Theory subfolder)",
    )
    parser.add_argument("--list-plugins", action="store_true", help="List installed macOS AU and VST3 plugins and exit")
    parser.add_argument("--inspect-plugin", default=None, help="Inspect controllable parameters of an installed plugin (e.g. 'TDR Nova')")

    args = parser.parse_args(argv)

    if args.list_plugins:
        plugs = list_installed_plugins()
        print(f"Installed AU plugins ({len(plugs['au'])}):")
        for p in plugs["au"]:
            print(f"  [AU]   {p['name']}")
        print(f"\nInstalled VST3 plugins ({len(plugs['vst3'])}):")
        for p in plugs["vst3"]:
            print(f"  [VST3] {p['name']}")
        return 0

    if args.inspect_plugin:
        info = inspect_plugin_parameters(args.inspect_plugin)
        print(json.dumps(info, indent=2))
        return 0 if info.get("ok") else 1

    if args.template_songs:
        anchors = parse_bus_anchors(args.bus_anchor)
        tpl = calibrate_universal_template(
            song_dirs=args.template_songs,
            output_dir=args.out,
            template_name=args.template_name,
            bus_anchors=anchors,
            headroom_db=args.headroom,
            max_eq_db=args.max_eq_db,
            use_tdr_nova=not args.no_tdr_nova,
            comp_engine=args.comp_engine,
            warmth=args.warmth,
            daw=args.daw,
            install_presets=args.install_presets,
            log_cb=print,
        )
        print(f"\nUniversal Template saved:\n  - {tpl['template_json_path']}\n  - {tpl['template_blueprint_md']}")
        if tpl.get("installed_presets"):
            print(f"  - Installed {len(tpl['installed_presets'])} preset(s) into DAW preset folders.")
        return 0

    if args.apply_template:
        if args.musiversal_song:
            busses, sr, sess_name = load_pairs_from_musiversal_song(args.musiversal_song, session_hint=args.session_hint)
            song_name = args.musiversal_song.name
            print(f"Blind-applying template '{args.apply_template.name}' to '{song_name}' (session: {sess_name})...")
        elif args.raw:
            # Load raw folders only (no ref stems needed!)
            from dsp_engine import AUDIO_EXTS, _load_audio, _resample, canonical_bus_name

            busses = {}
            sr = 48000
            first_sr = None
            for sub in sorted(args.raw.iterdir()):
                if not sub.is_dir() or sub.name.startswith("."):
                    continue
                files = sorted(f for f in sub.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS and not f.name.startswith("."))
                if not files:
                    continue
                tracks = []
                for rf in files:
                    arr, rsr = _load_audio(rf)
                    if first_sr is None:
                        first_sr = rsr
                    elif rsr != first_sr:
                        arr = _resample(arr, rsr, first_sr)
                    tracks.append({"name": rf.name, "audio": arr, "channels": arr.shape[1]})
                bkey = canonical_bus_name(sub.name)
                busses[bkey] = {"bus_name": bkey, "ref_path": None, "ref_audio": None, "raw_tracks": tracks}
            sr = first_sr or 48000
            song_name = args.raw.parent.name or "NewSong"
        else:
            parser.error("--apply-template requires --musiversal-song or --raw.")
        out = apply_universal_template(
            template_path=args.apply_template,
            busses=busses,
            sr=sr,
            output_dir=args.out,
            song_name=song_name,
            headroom_db=args.headroom,
            ab_target_lufs=args.ab_lufs,
            log_cb=print,
        )
        print(f"\nBlind Apply complete:\n  - {out['outputs']['blind_rough_mix_wav']}\n  - {out['outputs']['ab_blind_wav']}")
        if out["outputs"].get("ab_ref_wav"):
            print(f"  - {out['outputs']['ab_ref_wav']}")
        return 0

    if args.musiversal_song:
        busses, sr, sess_name = load_pairs_from_musiversal_song(args.musiversal_song, session_hint=args.session_hint)
        song_name = args.musiversal_song.name
        print(f"Loaded Musiversal song '{song_name}' (session: {sess_name}) — {len(busses)} bus(ses) @ {sr} Hz")
    elif args.raw and args.ref:
        busses, sr = load_pairs_from_folders(args.raw, args.ref)
        song_name = args.raw.parent.name or "Song"
        print(f"Loaded {len(busses)} bus(ses) from {args.raw} & {args.ref} @ {sr} Hz")
    else:
        parser.error("Provide either (--raw and --ref) OR --musiversal-song (or --list-plugins / --inspect-plugin).")

    res = run_calibration(
        busses=busses,
        sr=sr,
        output_dir=args.out,
        song_name=song_name,
        headroom_db=args.headroom,
        max_eq_db=args.max_eq_db,
        use_tdr_nova=not args.no_tdr_nova,
        comp_engine=args.comp_engine,
        warmth=args.warmth,
        daw=args.daw,
        install_presets=args.install_presets,
        ab_target_lufs=args.ab_lufs,
        log_cb=print,
    )
    reports = write_all_reports(res, args.out)
    print("\nReports & Blueprints written:")
    for k, v in reports.items():
        print(f"  - {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
