#!/usr/bin/env python3
"""
Stellar Theory — Parallax CLI
Render an audio-synced retro parallax MP4, open a live preview window,
or generate the starter asset pack / a synthetic test track.

Examples:
  parallax_cli.py --gen-assets
  parallax_cli.py --audio song.wav --sprite sprites/character_run.png --out song.mp4
  parallax_cli.py --audio song.wav --slice 0:30-1:00 --preview
"""

import argparse
import sys
import time
from pathlib import Path

import parallax_asset_gen as ag
import parallax_engine as pe


def build_parser() -> argparse.ArgumentParser:
    d = pe.VisualizerConfig()
    p = argparse.ArgumentParser(
        prog="parallax_cli.py",
        description="Retro 2D parallax audio visualizer (Stellar Theory).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    io = p.add_argument_group("input / output")
    io.add_argument("--audio", help="audio file to visualize (wav, mp3, flac, ogg…)")
    io.add_argument("--scenes", default="./scenes", help="folder of scene subfolders, each holding layer PNGs")
    io.add_argument("--sprite", help="horizontal sprite strip PNG (optional)")
    io.add_argument("--sprite-frames", type=int, help="frames in the sprite strip (default: assume square frames)")
    io.add_argument("--out", default="parallax_output.mp4", help="output MP4 path")
    io.add_argument("--slice", help="time range to render, e.g. 0:30-1:15 or 10-20")
    io.add_argument("--analysis", help=argparse.SUPPRESS)   # pre-computed .npz from the GUI cache

    modes = p.add_argument_group("modes")
    modes.add_argument("--preview", action="store_true", help="open a live Pygame preview instead of exporting")
    modes.add_argument("--gen-assets", action="store_true",
                       help="generate the starter scenes/sprites into --scenes and --sprites-dir, then exit")
    modes.add_argument("--sprites-dir", default="./sprites", help="where --gen-assets writes sprite strips")
    modes.add_argument("--gen-test-audio", metavar="PATH",
                       help="write a 4 s, 120 BPM synthetic test track to PATH, then exit")

    vis = p.add_argument_group("visuals")
    vis.add_argument("--fps", type=int, default=d.fps)
    vis.add_argument("--scale", type=int, default=d.scale, help="integer upscale from the 320x180 base canvas")
    vis.add_argument("--stride", type=int, default=d.stride_pixels,
                     help="foreground pixels scrolled per animation cycle")
    vis.add_argument("--beats-per-cycle", type=float, default=d.beats_per_cycle,
                     help="beats per sprite animation cycle")
    vis.add_argument("--beats-per-scene", type=int, default=d.beats_per_scene, help="beats before switching scene")
    vis.add_argument("--scene-schedule", metavar="T:I,...",
                     help="explicit scene changes as seconds:scene_index pairs, e.g. 0:0,5.9:1,23.5:2 "
                          "(overrides --beats-per-scene)")
    vis.add_argument("--transition-beats", type=float, default=d.transition_beats,
                     help="beats of dithered dissolve into each new scene (0 = hard cut)")
    vis.add_argument("--orbit", metavar="NPZ",
                     help="three-body choreography (from orbit_visualizer) drawn as pixel moons in the sky")
    vis.add_argument("--bass-cutoff", type=float, default=d.bass_freq_cutoff, help="sub-bass band ceiling (Hz)")
    vis.add_argument("--bass-sensitivity", type=float, default=d.bass_sensitivity)
    vis.add_argument("--scanline-darkness", type=float, default=d.scanline_darkness)
    vis.add_argument("--vignette", type=float, default=d.vignette_strength)
    vis.add_argument("--no-bump", action="store_true", help="disable bass camera bump")
    vis.add_argument("--no-chroma", action="store_true", help="disable RGB chromatic aberration")
    vis.add_argument("--no-crt", action="store_true", help="disable CRT scanlines + vignette")
    vis.add_argument("--no-hud", action="store_true", help="hide title/BPM/time overlay")
    vis.add_argument("--title", help="HUD track title (default: audio file name)")
    vis.add_argument("--font", default=d.font_path, help="TTF font for the HUD (falls back to a bitmap font)")
    return p


def parse_scene_schedule(spec):
    """'0:0,5.9:1' -> [(0.0, 0), (5.9, 1)], sorted by time."""
    if not spec:
        return None
    out = []
    for item in spec.split(","):
        t, sep, i = item.strip().partition(":")
        if not sep:
            raise ValueError(f"bad --scene-schedule entry {item!r} (want seconds:index)")
        try:
            out.append((float(t), int(i)))
        except ValueError:
            raise ValueError(f"bad --scene-schedule entry {item!r} (want seconds:index)") from None
    return sorted(out)


def config_from_args(args: argparse.Namespace) -> pe.VisualizerConfig:
    title = args.title or (Path(args.audio).stem.replace("_", " ") if args.audio else "RETRO VISUALIZER")
    return pe.VisualizerConfig(
        scale=args.scale,
        fps=args.fps,
        beats_per_cycle=args.beats_per_cycle,
        beats_per_scene=args.beats_per_scene,
        stride_pixels=args.stride,
        bass_freq_cutoff=args.bass_cutoff,
        bass_sensitivity=args.bass_sensitivity,
        enable_screen_bump=not args.no_bump,
        enable_chroma=not args.no_chroma,
        enable_crt=not args.no_crt,
        scanline_darkness=args.scanline_darkness,
        vignette_strength=args.vignette,
        show_hud=not args.no_hud,
        track_title=title,
        font_path=args.font,
        scene_schedule=parse_scene_schedule(args.scene_schedule),
        transition_beats=args.transition_beats,
    )


def _progress_printer():
    started = time.monotonic()

    def cb(frac: float, msg: str) -> None:
        width = 30
        filled = int(frac * width)
        elapsed = time.monotonic() - started
        eta = (elapsed / frac - elapsed) if frac > 0 else 0.0
        bar = "█" * filled + "░" * (width - filled)
        sys.stderr.write(f"\r  [{bar}] {frac * 100:5.1f}%  {msg}  ETA {eta:4.0f}s ")
        sys.stderr.flush()
        if frac >= 1.0:
            sys.stderr.write("\n")

    return cb


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.gen_test_audio:
        ag.generate_synth_track(args.gen_test_audio)
        print(f"Wrote synthetic 120 BPM test track: {args.gen_test_audio}")
        return 0

    if args.gen_assets:
        ag.generate_all_starter_assets(args.scenes, args.sprites_dir)
        print(f"Starter assets written to {args.scenes} and {args.sprites_dir}")
        return 0

    if not args.audio:
        parser.error("--audio is required (unless using --gen-assets or --gen-test-audio)")
    if not Path(args.audio).is_file():
        parser.error(f"audio file not found: {args.audio}")
    if args.fps <= 0:
        parser.error(f"--fps must be positive, got {args.fps}")
    if args.scale <= 0:
        parser.error(f"--scale must be positive, got {args.scale}")
    if args.beats_per_cycle <= 0:
        parser.error(f"--beats-per-cycle must be positive, got {args.beats_per_cycle}")
    if args.sprite_frames is not None and args.sprite_frames <= 0:
        parser.error(f"--sprite-frames must be positive, got {args.sprite_frames}")

    try:
        cfg = config_from_args(args)
    except (ValueError, argparse.ArgumentTypeError) as e:
        parser.error(str(e))
    try:
        scenes = pe.load_scenes(args.scenes, cfg.base_w, cfg.base_h)
        sprites = pe.load_sprite_strip(args.sprite, args.sprite_frames)
        metas = pe.load_scene_meta(args.scenes)
        after_sky = None
        if args.orbit:
            from parallax_orbits import OrbitOverlay
            after_sky = OrbitOverlay(args.orbit)
        if args.analysis:
            audio = pe.load_analysis(args.analysis)
        else:
            audio = pe.analyze_audio(args.audio, cfg.bass_freq_cutoff, progress_cb=lambda m: print(f"  {m}"))
        start, end = pe.parse_slice_string(args.slice, audio["duration"])

        if args.preview:
            print("Preview: Space = pause, Esc/Q = quit")
            pe.run_preview(args.audio, scenes, sprites, audio, cfg, start_sec=start, end_sec=end,
                           metas=metas, after_sky=after_sky)
            return 0

        print(f"Rendering {end - start:.1f}s at {cfg.out_w}x{cfg.out_h} @ {cfg.fps} fps → {args.out}")
        pe.run_export(args.audio, scenes, sprites, audio, cfg, args.out,
                      start_sec=start, end_sec=end, progress_cb=_progress_printer(),
                      metas=metas, after_sky=after_sky)
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    print(f"Done: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
