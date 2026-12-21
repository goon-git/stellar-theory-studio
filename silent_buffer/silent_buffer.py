import argparse
import math
import os
import shutil

try:
    import numpy as np
    import soundfile as sf
    _HAS_SOUNDFILE = True
except ImportError:
    _HAS_SOUNDFILE = False

try:
    from pydub import AudioSegment
    _HAS_PYDUB = True
except ImportError:
    _HAS_PYDUB = False

_MP3_COMPRESSION_MAP = {
    "320k": 0.0,
    "256k": 0.2,
    "192k": 0.4,
    "128k": 0.6,
}


def _dbfs_numpy(samples):
    """Compute RMS dBFS for float64 samples in [-1.0, 1.0]."""
    if samples.size == 0:
        return float("-inf")
    rms = float(np.sqrt(np.mean(samples * samples)))
    if rms <= 0.0:
        return float("-inf")
    return 20.0 * math.log10(rms)


def _export_mp3_soundfile(data, sr, mp3_output_path, mp3_bitrate="320k"):
    cl = _MP3_COMPRESSION_MAP.get(str(mp3_bitrate).lower(), 0.0)
    sf.write(
        mp3_output_path,
        data,
        sr,
        format="MP3",
        subtype="MPEG_LAYER_III",
        bitrate_mode="CONSTANT",
        compression_level=cl,
    )


def _safe_copy(src, dst):
    """Copy src to dst unless they refer to the same file."""
    if os.path.exists(dst) and os.path.samefile(src, dst):
        return False
    shutil.copy2(src, dst)
    return True


def _process_with_soundfile(
    file_path,
    output_folder,
    target_buffer_ms,
    fade_ms,
    silence_threshold_db,
    generate_mp3,
    mp3_bitrate,
    log=print,
):
    filename = os.path.basename(file_path)
    info = sf.info(file_path)
    data, sr = sf.read(file_path, dtype="float64", always_2d=True)

    buffer_samples = int(round(sr * target_buffer_ms / 1000.0))
    intro_volume = _dbfs_numpy(data[:buffer_samples])

    base_name = os.path.splitext(filename)[0]
    wav_output_path = os.path.join(output_folder, filename)
    mp3_output_path = os.path.join(output_folder, f"{base_name}.mp3")

    # --- CASE 1: File already has enough silence ---
    if data.shape[0] >= buffer_samples and intro_volume <= silence_threshold_db:
        log(f"[-] VERIFIED: '{filename}' already has >= {target_buffer_ms/1000:.2f}s of silence (Intro Vol: {intro_volume:.1f} dBFS).")
        if _safe_copy(file_path, wav_output_path):
            log(f"    -> Copied original WAV over:  {wav_output_path}")
        else:
            log(f"    -> Original WAV already at:   {wav_output_path}")

        if generate_mp3:
            _export_mp3_soundfile(data, sr, mp3_output_path, mp3_bitrate)
            log(f"    -> Converted original to MP3: {mp3_output_path}")

    # --- CASE 2: File needs processing ---
    else:
        if data.shape[0] < buffer_samples:
            log(f"[+] PROCESSING: '{filename}' (Audio is shorter than {target_buffer_ms/1000:.2f}s buffer. Adding buffer...)")
        else:
            log(f"[+] PROCESSING: '{filename}' (Intro Vol: {intro_volume:.1f} dBFS is too loud. Adding buffer...)")

        # Apply linear micro fade-in to smooth out zero-crossing clicks
        smoothed = data.copy()
        fade_samples = min(int(round(sr * fade_ms / 1000.0)), smoothed.shape[0])
        if fade_samples > 0:
            ramp = np.linspace(0.0, 1.0, fade_samples, endpoint=True)[:, np.newaxis]
            smoothed[:fade_samples] *= ramp

        silence = np.zeros((buffer_samples, data.shape[1]), dtype=np.float64)
        final_output = np.vstack((silence, smoothed))

        # Preserve original WAV bit depth (e.g. PCM_16, PCM_24, PCM_32, FLOAT)
        sf.write(wav_output_path, final_output, sr, format=info.format, subtype=info.subtype)
        log(f"    -> Exported buffered WAV ({info.subtype} @ {sr}Hz): {wav_output_path}")

        if generate_mp3:
            _export_mp3_soundfile(final_output, sr, mp3_output_path, mp3_bitrate)
            log(f"    -> Exported buffered MP3: {mp3_output_path}")


def process_single_wav(file_path, output_folder, target_buffer_ms=500, fade_ms=10, silence_threshold_db=-60.0, generate_mp3=True, mp3_bitrate="320k", on_log=None):
    """
    Processes a single WAV file: checks silence, appends buffer if needed,
    and handles WAV copying/exporting and optional MP3 generation.
    """
    log = on_log if on_log is not None else print

    if target_buffer_ms <= 0:
        raise ValueError(f"target_buffer_ms must be > 0 (got {target_buffer_ms})")
    if fade_ms < 0:
        raise ValueError(f"fade_ms must be >= 0 (got {fade_ms})")

    if not filename_is_wav(file_path):
        log(f"[!] ERROR: '{os.path.basename(file_path)}' is not a WAV file. Skipping.")
        return

    if _HAS_SOUNDFILE:
        _process_with_soundfile(
            file_path,
            output_folder,
            target_buffer_ms,
            fade_ms,
            silence_threshold_db,
            generate_mp3,
            mp3_bitrate,
            log=log,
        )
        return

    if not _HAS_PYDUB:
        raise RuntimeError("Neither soundfile nor pydub is installed.")

    filename = os.path.basename(file_path)
    original_audio = AudioSegment.from_wav(file_path)

    # Analyze the leading target_buffer_ms window of the WAV file
    beginning_segment = original_audio[:target_buffer_ms]
    intro_volume = beginning_segment.dBFS

    # Prepare output paths
    base_name = os.path.splitext(filename)[0]
    wav_output_path = os.path.join(output_folder, filename)
    mp3_output_path = os.path.join(output_folder, f"{base_name}.mp3")

    # --- CASE 1: File already has enough silence ---
    if len(original_audio) >= target_buffer_ms and intro_volume <= silence_threshold_db:
        log(f"[-] VERIFIED: '{filename}' already has >= {target_buffer_ms/1000:.2f}s of silence (Intro Vol: {intro_volume:.1f} dBFS).")

        # Always copy the original verified WAV file over
        if _safe_copy(file_path, wav_output_path):
            log(f"    -> Copied original WAV over:  {wav_output_path}")
        else:
            log(f"    -> Original WAV already at:   {wav_output_path}")

        # Optional MP3 Generation
        if generate_mp3:
            original_audio.export(mp3_output_path, format="mp3", bitrate=mp3_bitrate)
            log(f"    -> Converted original to MP3: {mp3_output_path}")

    # --- CASE 2: File needs processing ---
    else:
        if len(original_audio) < target_buffer_ms:
            log(f"[+] PROCESSING: '{filename}' (Audio is shorter than {target_buffer_ms/1000:.2f}s buffer. Adding buffer...)")
        else:
            log(f"[+] PROCESSING: '{filename}' (Intro Vol: {intro_volume:.1f} dBFS is too loud. Adding buffer...)")

        # Generate matching digital silence with matching channels and sample width
        file_silence = (
            AudioSegment.silent(duration=target_buffer_ms, frame_rate=original_audio.frame_rate)
            .set_channels(original_audio.channels)
            .set_sample_width(original_audio.sample_width)
        )

        # Apply micro fade-in to smooth out zero-crossing clicks
        smoothed_audio = original_audio.fade_in(fade_ms) if fade_ms > 0 else original_audio

        # Glue them together
        final_output = file_silence + smoothed_audio

        # Always export the newly buffered audio as a pristine WAV
        final_output.export(wav_output_path, format="wav")
        log(f"    -> Exported buffered WAV: {wav_output_path}")

        # Optional MP3 Generation
        if generate_mp3:
            final_output.export(mp3_output_path, format="mp3", bitrate=mp3_bitrate)
            log(f"    -> Exported buffered MP3: {mp3_output_path}")


def filename_is_wav(path):
    return path.lower().endswith('.wav')


def run_audio_pipeline(target_path, mode="folder", target_buffer_ms=500, fade_ms=10, silence_threshold_db=-60.0, generate_mp3=True, mp3_bitrate="320k", on_log=None):
    """
    Main orchestration function supporting both "folder" and "file" execution modes.
    """
    log = on_log if on_log is not None else print

    if target_buffer_ms <= 0:
        raise ValueError(f"target_buffer_ms must be > 0 (got {target_buffer_ms})")
    if fade_ms < 0:
        raise ValueError(f"fade_ms must be >= 0 (got {fade_ms})")

    if mode == "file":
        if not os.path.isfile(target_path):
            log(f"[!] ERROR: File not found at '{target_path}'")
            return

        # For a single file, put the output in a 'processed_uploads' folder next to the file
        parent_dir = os.path.dirname(target_path)
        output_folder = os.path.join(parent_dir, "processed_uploads")
        os.makedirs(output_folder, exist_ok=True)

        process_single_wav(target_path, output_folder, target_buffer_ms, fade_ms, silence_threshold_db, generate_mp3, mp3_bitrate, on_log=log)

    elif mode == "folder":
        if not os.path.isdir(target_path):
            log(f"[!] ERROR: Folder not found at '{target_path}'")
            return

        output_folder = os.path.join(target_path, "processed_uploads")
        os.makedirs(output_folder, exist_ok=True)

        for filename in sorted(os.listdir(target_path)):
            if filename_is_wav(filename):
                file_path = os.path.join(target_path, filename)
                if not os.path.isfile(file_path):
                    continue
                try:
                    process_single_wav(file_path, output_folder, target_buffer_ms, fade_ms, silence_threshold_db, generate_mp3, mp3_bitrate, on_log=log)
                except Exception as exc:
                    log(f"[!] ERROR processing '{filename}': {exc}")
    else:
        log("[!] ERROR: Invalid RUN_MODE selected. Choose 'folder' or 'file'.")


if __name__ == "__main__":
    import sys

    # --- CONFIGURATION CONTROLS ---
    # Choose execution mode: "folder" or "file"
    RUN_MODE = "file"

    # Provide the path to the folder OR the single file depending on RUN_MODE
    TARGET_PATH = "./my_songs/heavy_funk_groove_master.wav"

    # Toggle this to True or False to enable/disable MP3 creation
    GENERATE_MP3 = True

    # Audio Specs
    TARGET_BUFFER_MS = 500
    FADE_MS = 10
    SILENCE_THRESHOLD = -60.0         # dBFS level to qualify as silence
    BITRATE = "320k"                  # Quality for MP3 generation
    # ------------------------------

    if len(sys.argv) > 1:
        parser = argparse.ArgumentParser(description="Silent Buffer — prepend clean silence buffer to WAV masters.")
        parser.add_argument("target_path", help="Path to a WAV file or folder of WAV files")
        parser.add_argument("--mode", choices=["file", "folder"], default=None, help="Override auto-detected mode")
        parser.add_argument("--buffer-ms", type=int, default=TARGET_BUFFER_MS, help="Silence buffer in ms (default: 500)")
        parser.add_argument("--fade-ms", type=int, default=FADE_MS, help="Micro fade-in in ms (default: 10)")
        parser.add_argument("--threshold", type=float, default=SILENCE_THRESHOLD, help="Silence threshold in dBFS (default: -60.0)")
        parser.add_argument("--no-mp3", action="store_true", help="Skip MP3 generation")
        parser.add_argument("--bitrate", choices=["128k", "192k", "256k", "320k"], default=BITRATE, help="MP3 bitrate (default: 320k)")
        args = parser.parse_args()

        TARGET_PATH = args.target_path
        RUN_MODE = args.mode or ("folder" if os.path.isdir(TARGET_PATH) else "file")
        GENERATE_MP3 = not args.no_mp3
        TARGET_BUFFER_MS = args.buffer_ms
        FADE_MS = args.fade_ms
        SILENCE_THRESHOLD = args.threshold
        BITRATE = args.bitrate

    if os.path.exists(TARGET_PATH):
        mode_string = "WAV & MP3" if GENERATE_MP3 else "WAV-Only"
        print(f"Starting Smart Audio Export ({RUN_MODE.upper()} mode - {mode_string} Pipeline)...\n" + "=" * 60)

        run_audio_pipeline(
            TARGET_PATH,
            mode=RUN_MODE,
            target_buffer_ms=TARGET_BUFFER_MS,
            fade_ms=FADE_MS,
            silence_threshold_db=SILENCE_THRESHOLD,
            generate_mp3=GENERATE_MP3,
            mp3_bitrate=BITRATE,
        )

        print("=" * 60 + "\nProcess complete. Check the 'processed_uploads' folder.")
    else:
        print(f"[!] ERROR: The path '{TARGET_PATH}' does not exist. Please check your configuration controls.")
        sys.exit(1)
