#!/usr/bin/env python3
"""
sync_audio_video.py
-------------------
Command-line interface for the audio-video sync tool.

All processing logic lives in syncer.py.
Logging (console + file) is configured by logger.py.

Usage:
    python sync_audio_video.py --video rec.mp4 --audio master.wav --output out.mp4
    python sync_audio_video.py --video rec.mp4 --audio master.wav --output out.mp4 \
                               --pre-roll 2 --bpm 120 --time-sig 4
"""

import argparse
import sys

from logger import setup_logging, DEFAULT_LOG_FILE
from syncer import AudioVideoSyncer, SyncError


def main():
    parser = argparse.ArgumentParser(
        description="Sync a mastered audio track to a recorded video.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Basic sync — video trimmed exactly to song boundaries
  python sync_audio_video.py --video rec.mp4 --audio master.wav --output out.mp4

  # 2-bar pre-roll at 120 BPM (4/4) — silence before beat 1
  python sync_audio_video.py --video rec.mp4 --audio master.wav --output out.mp4 \\
      --pre-roll 2 --bpm 120

  # Long session recording: sync the take that starts around 14:50
  python sync_audio_video.py --video session.mp4 --audio master.wav --output out.mp4 \\
      --take-start 14:50

  # Melody take at 3:10 and the solo take at 9:45 of the same recording -> one clip
  python sync_audio_video.py --video session.mp4 --audio master.wav --output out.mp4 \\
      --take-start 3:10 --take-start 9:45

  # 1.5-bar pre-roll in 3/4 time at 90 BPM
  python sync_audio_video.py --video rec.mp4 --audio master.wav --output out.mp4 \\
      --pre-roll 1.5 --bpm 90 --time-sig 3
""",
    )
    parser.add_argument("--video",    required=True,
                        help="Path to the recorded video file")
    parser.add_argument("--audio",    required=True,
                        help="Path to the mastered audio file (WAV/MP3/FLAC/etc.)")
    parser.add_argument("--output",   required=True,
                        help="Path for the output video file")
    parser.add_argument("--pre-roll", type=float, default=0.0, metavar="BARS",
                        help="Bars of video to include before beat 1 "
                             "(audio is silent for the lead-in). Requires --bpm.")
    parser.add_argument("--bpm",      type=float, default=None,
                        help="Song tempo in BPM (required when --pre-roll is set)")
    parser.add_argument("--time-sig", type=int,   default=4, metavar="BEATS_PER_BAR",
                        help="Beats per bar / time-signature numerator (default: 4)")
    parser.add_argument("--take-start", metavar="MM:SS", action="append",
                        help="Rough time in the video where a take begins (a few seconds before "
                             "the playing starts). The take can be any part of the song, e.g. just "
                             "the solo: it is placed where it belongs. Repeat for a part split "
                             "across takes (e.g. --take-start 3:10 --take-start 9:45); the output "
                             "is one clip of the whole song, cutting to each take where it starts "
                             "and black where there's no footage.")
    parser.add_argument("--copy-video", action="store_true",
                        help="Copy the video stream losslessly instead of re-encoding. "
                             "Faster, but the cut snaps to a keyframe and some players "
                             "and upload sites will show the picture out of sync.")
    args = parser.parse_args()
    take_starts = []
    for item in args.take_start or []:
        try:
            take_starts.append(AudioVideoSyncer.parse_time(item))
        except ValueError as e:
            parser.error(f"--take-start: {e}")
    if take_starts and args.pre_roll:
        parser.error("--pre-roll can't be combined with --take-start "
                     "(takes are placed on the song's own timeline)")
    if args.pre_roll < 0:
        parser.error("--pre-roll must be >= 0")
    if args.time_sig <= 0:
        parser.error("--time-sig must be > 0")
    if args.bpm is not None and args.bpm <= 0:
        parser.error("--bpm must be > 0")
    if args.pre_roll > 0 and (args.bpm is None or args.bpm <= 0):
        parser.error("--bpm (> 0) is required when --pre-roll > 0")

    # ── Configure logging (console INFO + file DEBUG, overwrite each run) ──
    log = setup_logging()
    log.info("Log file: %s", DEFAULT_LOG_FILE)

    # ── Check ffmpeg is available before doing any work ────────────────────
    deps = AudioVideoSyncer.check_dependencies()
    missing = [k for k, v in deps.items() if not v]
    if missing:
        log.error(
            "Required tools not found on PATH: %s  "
            "— install ffmpeg from https://ffmpeg.org/download.html",
            ", ".join(missing),
        )
        sys.exit(1)

    # ── Log run parameters ─────────────────────────────────────────────────
    log.info("=" * 60)
    log.info("  Audio-Video Sync Tool")
    log.info("=" * 60)
    log.info("  Video    : %s", args.video)
    log.info("  Audio    : %s", args.audio)
    log.info("  Output   : %s", args.output)
    if take_starts:
        log.info("  Takes near: %s", ", ".join(args.take_start))
        if args.copy_video:
            log.warning(
                "--copy-video is ignored when --take-start is used "
                "(multi-take stitching always re-encodes for frame accuracy)."
            )
    if args.pre_roll and args.pre_roll > 0:
        log.info(
            "  Pre-roll : %.4g bar(s) @ %.4g BPM, %d/4 time",
            args.pre_roll, args.bpm, args.time_sig,
        )

    # ── Run ────────────────────────────────────────────────────────────────
    syncer = AudioVideoSyncer()
    if take_starts:
        try:
            syncer.sync_takes([(args.video, t) for t in take_starts], args.audio, args.output)
        except SyncError as e:
            log.error("Sync failed: %s", e)
            sys.exit(1)
        return
    try:
        syncer.sync(
            video_path=args.video,
            audio_path=args.audio,
            output_path=args.output,
            pre_roll_bars=args.pre_roll,
            bpm=args.bpm,
            beats_per_bar=args.time_sig,
            frame_accurate=not args.copy_video,
        )
    except SyncError as e:
        log.error("Sync failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
