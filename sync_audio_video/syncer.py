"""
syncer.py
---------
Core engine for audio-video synchronization.

Provides the AudioVideoSyncer class, which can be driven by a CLI,
a GUI, or any other caller.  All progress and diagnostic messages are
emitted through Python's standard logging module (logger name: "syncer").

Call logger.setup_logging() once in your entry point before creating an
AudioVideoSyncer instance.  If you skip that call, a NullHandler is used
and nothing is printed (library-safe default).

Usage (programmatic):
    from logger import setup_logging
    from syncer import AudioVideoSyncer

    setup_logging()   # console + file, called once at startup

    syncer = AudioVideoSyncer()
    result = syncer.sync(
        video_path="recording.mp4",
        audio_path="master.wav",
        output_path="output.mp4",
        pre_roll_bars=2,
        bpm=120,
        beats_per_bar=4,
    )
    # result is a SyncResult dataclass

Dependencies:
    pip install librosa scipy soundfile numpy
    ffmpeg must be installed and on your PATH
"""

import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

# ── ffmpeg path resolution ────────────────────────────────────────────────────
# When running inside a PyInstaller bundle, sys._MEIPASS points to the
# temporary folder where bundled files are extracted.  We look there first
# so the bundled ffmpeg is used instead of (or when there is no) system one.
def _find_ffmpeg() -> str:
    """Return the path to ffmpeg, preferring a bundled copy if available."""
    return _find_ff_tool("ffmpeg")


def _find_ff_tool(name: str) -> str:
    """
    Locate ffmpeg or ffprobe, checking the PyInstaller bundle first.
    On macOS .app bundles, binaries land in Contents/Frameworks or Contents/MacOS.
    On flat bundles (Linux/Windows), they land in sys._MEIPASS or next to sys.executable.
    """
    bin_name = (
        f"{name}.exe"
        if sys.platform == "win32" and not name.lower().endswith(".exe")
        else name
    )
    candidates = []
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
        for directory in ("/opt/homebrew/bin", "/usr/local/bin"):
            path = os.path.join(directory, bin_name)
            if os.path.isfile(path):
                return path
    return bin_name   # fall back to system PATH


def _subprocess_kwargs(text: bool = False) -> dict:
    """Common subprocess.run kwargs (hide console window on Windows, safe UTF-8)."""
    kwargs = {}
    if text:
        kwargs["text"] = True
        kwargs["encoding"] = "utf-8"
        kwargs["errors"] = "replace"
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs

FFMPEG_BIN = _find_ffmpeg()
FFPROBE_BIN = _find_ff_tool("ffprobe")

# Obtain the shared logger.  A NullHandler is added so this module is
# safe to import without calling setup_logging() first.
log = logging.getLogger("syncer")
log.addHandler(logging.NullHandler())


# ── Result dataclass ──────────────────────────────────────────────────────────

@dataclass
class SyncResult:
    """Returned by AudioVideoSyncer.sync() on success."""
    output_path: str
    offset_sec: float           # detected timing offset
    video_trim_start: float     # seconds trimmed from video start
    video_trim_end: float       # seconds at which video was cut
    master_start: float         # seconds into master where audio begins
    master_end: float           # seconds into master where audio ends
    actual_pre_roll: float      # pre-roll actually applied (may be < requested)
    final_duration: float       # output video duration in seconds
    warnings: list = field(default_factory=list)
    confidence: float = 0.0     # how far the match stands out from the next-best (>= 1.5 is solid)


@dataclass
class TakeMatch:
    """Where one take of a recording sits in the song (see AudioVideoSyncer.match_take)."""
    video_path: str
    take_start: Optional[float]   # the rough recording time given for the take
    offset: float                 # master_time = offset + video_time
    song_start: float             # the part of the song this take's footage covers
    song_end: float
    cut_in: float                 # song time where this take takes over (hint position)
    confidence: float
    warnings: list = field(default_factory=list)

    def video_time(self, song_time: float) -> float:
        return song_time - self.offset


@dataclass
class MultiTakeResult:
    output_path: str
    takes: list                   # [TakeMatch]
    segments: list                # [(song_start, song_end, take_index or None)]; None = black
    duration: float
    warnings: list = field(default_factory=list)


# ── Custom exception ──────────────────────────────────────────────────────────

class SyncError(Exception):
    """Raised when synchronization fails for a known reason."""


# ── Main class ────────────────────────────────────────────────────────────────

class AudioVideoSyncer:
    """
    Synchronizes a mastered audio track with a recorded video.

    All status output is emitted via the "syncer" logger:
      INFO  — step headings and key results (shown on console by default)
      DEBUG — fine-grained detail and ffmpeg commands (file only by default)
    """

    ANALYSIS_SR   = 22050   # Hz — sufficient for cross-correlation accuracy
    COARSE_SR     = 2000    # Hz — whole-recording search before the fine pass
    FINE_SPAN_SEC = 1.0     # fine pass searches +/- this around the coarse match
    TAKE_LEAD_SEC = 30.0    # with take_start: search window starts this much earlier...
    TAKE_TAIL_SEC = 60.0    # ...and runs this much past the end of the song
    TAKE_WARN_SEC = 45.0    # warn if the match is this far from where the hint expects it
    LOW_CONFIDENCE = 1.5

    def __init__(self, should_cancel: Optional[Callable[[], bool]] = None):
        """`should_cancel` is polled while working; returning True raises InterruptedError."""
        self._should_cancel = should_cancel

    def _check_cancelled(self):
        if self._should_cancel is not None and self._should_cancel():
            raise InterruptedError("Cancelled by user")

    def _run_command(self, cmd: list, text: bool) -> subprocess.CompletedProcess:
        """subprocess.run() with captured output that can be stopped part-way."""
        self._check_cancelled()
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, **_subprocess_kwargs(text=text)) as proc:
            while True:
                try:
                    out, err = proc.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    try:
                        self._check_cancelled()
                    except InterruptedError:
                        proc.kill()
                        raise
                except BaseException:
                    proc.kill()
                    raise
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)

    # ── Public API ────────────────────────────────────────────────────────────

    def sync(
        self,
        video_path: str,
        audio_path: str,
        output_path: str,
        pre_roll_bars: float = 0.0,
        bpm: Optional[float] = None,
        beats_per_bar: int = 4,
        frame_accurate: bool = True,
        take_start: Optional[float] = None,
    ) -> SyncResult:
        """
        Run the full sync pipeline.

        Parameters
        ----------
        video_path      : path to recorded video file
        audio_path      : path to mastered audio file
        output_path     : destination for the synced output video
        pre_roll_bars   : bars of lead-in before beat 1 (0 = disabled)
        bpm             : song tempo — required when pre_roll_bars > 0
        beats_per_bar   : time-signature numerator (default 4)
        frame_accurate  : re-encode the video so it starts on the exact frame
                          (default).  False copies the video stream losslessly,
                          but then the cut can only start on a keyframe and the
                          file relies on an MP4 edit list to hide the extra
                          footage — many editors and upload sites ignore it,
                          which leaves the picture out of sync with the audio.
        take_start      : rough time (seconds) in the video where the wanted take
                          begins — about 10 s before the song starts is ideal.
                          Only a window around it is searched, so long session
                          recordings need no pre-cut and the right take is used
                          when a recording holds several.  None searches the
                          whole recording.

        Returns
        -------
        SyncResult

        Raises
        ------
        SyncError   on any known failure (bad files, no overlap, ffmpeg error)
        """
        warnings = []

        # ── Validate inputs ───────────────────────────────────────────────
        self._validate_inputs(video_path, audio_path, pre_roll_bars, bpm, beats_per_bar)

        # ── Pre-roll in seconds ───────────────────────────────────────────
        if pre_roll_bars and pre_roll_bars > 0:
            pre_roll_sec = self.bars_to_seconds(pre_roll_bars, bpm, beats_per_bar)
            log.debug(
                "Pre-roll: %.4g bar(s) x %d/4 @ %.4g BPM = %.3fs lead-in before beat 1",
                pre_roll_bars, beats_per_bar, bpm, pre_roll_sec,
            )
        else:
            pre_roll_sec = 0.0

        SR = self.ANALYSIS_SR

        with tempfile.TemporaryDirectory() as tmpdir:

            # ── Step 1: extract audio ─────────────────────────────────────
            log.info("[1/5] Extracting audio tracks for analysis...")
            video_wav  = os.path.join(tmpdir, "video_audio.wav")
            master_wav = os.path.join(tmpdir, "master_audio.wav")

            self._convert_to_wav(audio_path, master_wav, SR)
            master_data, master_sr = self._load_wav(master_wav)
            if master_sr != SR:
                master_data = self._resample(master_data, master_sr, SR)
            master_duration = len(master_data) / SR
            video_duration = self._probe_duration(video_path)

            window_start = 0.0
            if take_start is not None:
                window_start = max(0.0, take_start - self.TAKE_LEAD_SEC)
                window_len = master_duration + self.TAKE_LEAD_SEC + self.TAKE_TAIL_SEC
                log.info("  Searching near %s (window %s, %.0fs)",
                         self.format_time(take_start), self.format_time(window_start), window_len)
                self._extract_audio(video_path, video_wav, SR, start=window_start, duration=window_len)
            else:
                self._extract_audio(video_path, video_wav, SR)

            # ── Step 2: load & resample ───────────────────────────────────
            log.info("[2/5] Loading audio data...")
            video_data, video_sr = self._load_wav(video_wav)
            if video_sr != SR:
                video_data = self._resample(video_data, video_sr, SR)
            if video_duration is None:
                video_duration = window_start + len(video_data) / SR

            log.info("  Master duration : %.2fs", master_duration)
            log.info("  Video duration  : %.2fs", video_duration)

            if len(master_data) == 0:
                raise SyncError(f"Master audio file contains no audio samples: {audio_path}")
            if len(video_data) == 0:
                raise SyncError(f"No audio track or empty audio extracted from video: {video_path}")

            # ── Step 3: cross-correlate ───────────────────────────────────
            log.info("[3/5] Finding sync offset via cross-correlation...")
            offset_in_window, confidence = self._find_offset(master_data, video_data, SR)
            # master_time = offset + video_time; the extracted audio is laid on the file's
            # own timeline (see _extract_audio), so only the search window shifts it
            offset_sec = offset_in_window - window_start
            log.info("  Match confidence: %.1f", confidence)
            if confidence < self.LOW_CONFIDENCE:
                msg = (f"Weak match (confidence {confidence:.1f}): the recording may hold "
                       f"several similar takes" + ("" if take_start is not None else
                       " — give a rough take start time to pick the right one") + ".")
                warnings.append(msg)
                log.warning(msg)
            if take_start is not None:
                song_start = -offset_sec
                expected = take_start + 10.0
                if abs(song_start - expected) > self.TAKE_WARN_SEC:
                    msg = (f"The song starts at {self.format_time(song_start)} in the video, "
                           f"far from the hint ({self.format_time(take_start)}). "
                           "Check that this is the take you wanted.")
                    warnings.append(msg)
                    log.warning(msg)

            direction = (
                "video starts after master begins"
                if offset_sec > 0
                else "video starts before master begins"
            )
            log.info("  Detected offset: %+.3fs  (%s)", offset_sec, direction)

            # ── Step 4: compute trim points ───────────────────────────────
            log.info("[4/5] Computing sync plan...")

            # video_frame_t  <->  master_time = offset_sec + t
            beat1_in_video   = -offset_sec
            video_trim_start = max(0.0, beat1_in_video - pre_roll_sec)
            video_trim_end   = min(video_duration, master_duration - offset_sec)

            actual_pre_roll = max(0.0, beat1_in_video - video_trim_start)

            if pre_roll_sec > 0 and actual_pre_roll < pre_roll_sec - 0.001:
                shortfall = pre_roll_sec - actual_pre_roll
                msg = (
                    f"Only {actual_pre_roll:.3f}s of pre-roll available "
                    f"(requested {pre_roll_sec:.3f}s; "
                    f"video starts {shortfall:.3f}s too late)."
                )
                warnings.append(msg)
                log.warning(msg)

            master_start = max(0.0, offset_sec)
            master_end   = min(
                master_duration,
                master_start + (video_trim_end - video_trim_start) - actual_pre_roll,
            )
            final_duration = video_trim_end - video_trim_start

            if final_duration <= 0:
                raise SyncError(
                    "No overlapping region found between video and master audio. "
                    "Check that both files contain the same song."
                )

            log.info(
                "  Video trim   : %.3fs -> %.3fs  (%.3fs)",
                video_trim_start, video_trim_end, final_duration,
            )
            if pre_roll_sec > 0:
                log.info(
                    "  Pre-roll kept: %.3fs  (audio silent before beat 1)",
                    actual_pre_roll,
                )
            log.info("  Master clip  : %.3fs -> %.3fs", master_start, master_end)

            # ── Step 5: render ────────────────────────────────────────────
            log.info("[5/5] Rendering output: %s", output_path)
            self._render(
                video_path, audio_path, output_path,
                video_trim_start, video_trim_end,
                master_start, master_end,
                actual_pre_roll,
                frame_accurate,
            )

        log.info("Done!  Output saved to: %s", output_path)
        log.info("  Final duration: ~%.2fs", final_duration)

        return SyncResult(
            output_path=output_path,
            offset_sec=offset_sec,
            video_trim_start=video_trim_start,
            video_trim_end=video_trim_end,
            master_start=master_start,
            master_end=master_end,
            actual_pre_roll=actual_pre_roll,
            final_duration=final_duration,
            warnings=warnings,
            confidence=confidence,
        )

    # ── Takes: partial / split recordings ─────────────────────────────────────

    PROBE_SEC     = 30.0    # audio after the hint used to place a take in the song
    PROBE_STEP    = 15.0    # hint in silence/chatter: step forward this much...
    PROBE_TRIES   = 9       # ...up to this many times (2 min)
    PROBE_OK      = 1.25    # probe confidence needed to accept a placement
    COVER_WIN     = 4.0     # coverage windows (s)
    COVER_R       = 0.35    # onset correlation that counts as "this take is playing here"
    COVER_GAP     = 3       # non-matching windows allowed in a row (rests, quiet bars)

    def _read_audio(self, path, sr, start=None, duration=None):
        """Mono float32 audio, laid on the file's timeline (see _extract_audio)."""
        cmd = [FFMPEG_BIN, "-v", "error"]
        if start is not None:
            cmd += ["-ss", self.format_time(start)]
        if duration is not None:
            cmd += ["-t", f"{duration:.3f}"]
        cmd += ["-i", path, "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(sr),
                "-vn", "-f", "f32le", "-"]
        res = self._run_command(cmd, text=False)
        if res.returncode != 0:
            stderr = res.stderr.decode("utf-8", errors="replace")[-800:]
            raise SyncError(f"Could not read audio from {path}:\n{stderr}")
        return np.frombuffer(res.stdout, np.float32).copy()

    def match_take(self, video_path: str, audio_path: str, take_start: Optional[float] = None,
                   master: Optional[np.ndarray] = None) -> TakeMatch:
        """
        Find where a take in `video_path` belongs in the song and which part of the
        song its footage covers.  `take_start` is the rough recording time where the
        take starts (a few seconds before the playing is ideal); the take can start
        anywhere in the song — a solo-only take is placed at the solo.
        """
        SR = self.ANALYSIS_SR
        warnings = []
        if master is None:
            master = self._read_audio(audio_path, SR)
        if len(master) == 0:
            raise SyncError(f"Master audio file contains no audio samples: {audio_path}")
        song_len = len(master) / SR
        video_len = self._probe_duration(video_path) or 0.0

        if take_start is None:
            log.info("  Searching the whole recording...")
            whole = self._read_audio(video_path, SR)
            if len(whole) == 0:
                raise SyncError(f"No audio extracted from video: {video_path}")
            offset, conf = self._find_offset(master, whole, SR)
            probe_at = None
            video_len = video_len or len(whole) / SR
        else:
            best = None
            for k in range(self.PROBE_TRIES):
                at = take_start + k * self.PROBE_STEP
                if video_len and at >= video_len - 2:
                    break
                probe = self._read_audio(video_path, SR, start=at, duration=self.PROBE_SEC)
                if len(probe) < SR * 3 or float(np.sqrt(np.mean(probe ** 2))) < 1e-4:
                    continue                                     # silence
                off, conf = self._find_offset(master, probe, SR, guard_sec=3.0)
                off -= at                                         # probe time -> recording time
                if best is None or conf > best[1]:
                    best = (off, conf, at)
                if conf >= self.PROBE_OK:
                    break
            if best is None:
                raise SyncError(f"No audio found near {self.format_time(take_start)} in {os.path.basename(video_path)}.")
            offset, conf, probe_at = best
            if conf < self.PROBE_OK:
                msg = (f"Weak match near {self.format_time(take_start)} (confidence {conf:.1f}). "
                       "Check that this take is in the song, or give a time closer to where the playing starts.")
                warnings.append(msg)
                log.warning(msg)

        # Coverage: where does this recording keep matching the song at this offset?
        a, b = self._coverage(master, video_path, offset, video_len, SR,
                              anchor=(offset + probe_at + self.PROBE_SEC / 2) if probe_at is not None else None)
        # Fine refinement on the covered part only
        if b - a > 6:
            seg_m = master[int(a * SR):int(b * SR)]
            vid = self._read_audio(video_path, SR, start=max(a - offset - 2, 0), duration=(b - a) + 4)
            v0 = max(a - offset - 2, 0)
            off_local, _ = self._find_offset(seg_m, vid, SR, guard_sec=3.0)
            refined = off_local + a - v0
            if abs(refined - offset) < 0.5:
                offset = refined
                a = max(a, offset)
                if video_len:
                    b = min(b, offset + video_len)
                if b < a:
                    b = a
        cut_in = a if take_start is None else min(max(offset + take_start, a), b)
        log.info("  Take covers %s - %s of the song (recording %s - %s), confidence %.1f",
                 self.format_time(a), self.format_time(b),
                 self.format_time(a - offset), self.format_time(b - offset), conf)
        return TakeMatch(video_path, take_start, offset, a, b, cut_in, conf, warnings)

    def _coverage(self, master, video_path, offset, video_len, sr, anchor=None):
        """Song range (s) around `anchor` where the recording's note attacks match the master."""
        import librosa
        song_len = len(master) / sr
        lo = max(0.0, offset)                                     # song time of recording start
        hi = min(song_len, offset + video_len) if video_len else song_len
        if hi - lo < 1:
            raise SyncError("The take doesn't overlap the song.")
        vid = self._read_audio(video_path, sr, start=lo - offset, duration=hi - lo)
        hop = 256
        em = librosa.onset.onset_strength(y=master, sr=sr, hop_length=hop)
        ev = librosa.onset.onset_strength(y=vid, sr=sr, hop_length=hop)
        fps = sr / hop
        win = int(self.COVER_WIN * fps)
        lag = int(0.04 * fps) + 1
        # loudness per window, to treat near-silent parts of the master as neutral
        times = np.arange(0, song_len, self.COVER_WIN)
        rms = np.array([
            np.sqrt(np.mean(seg ** 2) + 1e-12) if len(seg) > 0 else 0.0
            for t in times
            for seg in (master[int(t * sr):int((t + self.COVER_WIN) * sr)],)
        ])
        # attack activity per window: decaying tails and sustained pads have few onsets
        act = np.array([
            seg.mean() if len(seg) > 0 else 0.0
            for t in times
            for seg in (em[int(t * fps):int(t * fps) + win],)
        ])
        quiet = (rms < 0.15 * np.median(rms)) | (act < 0.35 * np.median(act))

        def corr_at(t, d, length=None):
            m = em[int(t * fps):int(t * fps) + (int(length * fps) if length else win)]
            j = int((t - lo) * fps) + d
            v = ev[max(j, 0):max(j, 0) + len(m)]
            if j < 0 or len(v) != len(m) or m.std() < 1e-6 or v.std() < 1e-6:
                return -1.0
            return float(np.corrcoef(m, v)[0, 1])

        def usable(i, t):
            return lo <= t and t + self.COVER_WIN <= hi + 0.01 and not quiet[i]

        # The take's own small lag (mic distance), measured once around the anchor so that
        # same-tempo music elsewhere in the recording can't pass by lining up a beat apart.
        ref = anchor if anchor is not None else (lo + hi) / 2
        near = [(i, t) for i, t in enumerate(times) if abs(t - ref) <= 14 and usable(i, t)]
        best_lag = 0
        if near:
            best_lag = max(range(-lag, lag + 1), key=lambda d: sum(corr_at(t, d) for _, t in near))

        states = []                                               # 1 match, 0 neutral, -1 miss
        for i, t in enumerate(times):
            if t < lo or t + self.COVER_WIN > hi + 0.01:
                states.append(-2)                                 # no footage here
                continue
            if quiet[i]:
                states.append(0)
                continue
            r = max(corr_at(t, best_lag + d) for d in (-1, 0, 1))
            states.append(1 if r > self.COVER_R else -1)
        n = len(states)
        if anchor is None:
            matches = [i for i, st in enumerate(states) if st == 1]
            if not matches:
                raise SyncError("The recording doesn't match the song anywhere.")
            i0 = matches[len(matches) // 2]
        else:
            i0 = min(max(int(anchor / self.COVER_WIN), 0), n - 1)
            if states[i0] != 1:                                   # nearest match to the anchor
                cands = [i for i, st in enumerate(states) if st == 1]
                if not cands:
                    raise SyncError("The take doesn't match the song near the given time.")
                i0 = min(cands, key=lambda i: abs(i - i0))

        def extend(step):
            i, last, misses = i0, i0, 0
            while 0 <= i + step < n:
                i += step
                st = states[i]
                if st == -2:
                    break
                if st == 1:
                    last, misses = i, 0
                elif st == 0:
                    last = i if misses == 0 else last
                else:
                    misses += 1
                    if misses > self.COVER_GAP:
                        break
            return last

        first, last = extend(-1), extend(+1)
        a = max(first * self.COVER_WIN, lo)
        b = min((last + 1) * self.COVER_WIN, hi, song_len)
        a_limit = first == 0 or states[first - 1] == -2
        b_limit = last == n - 1 or (last + 1 < n and states[last + 1] == -2)
        if a_limit:
            a = lo                                                # footage starts here
        else:
            a = self._refine_edge(corr_at, best_lag, a, +1, lo, hi)
        if b_limit:
            b = hi
        else:
            b = self._refine_edge(corr_at, best_lag, b, -1, lo, hi)
        return a, b

    def _refine_edge(self, corr_at_fn, lag, edge, direction, lo, hi, step=0.5, length=2.0):
        """
        Move a take edge (found on 4 s windows) to within ~0.5 s using short windows:
        the first 2 s window that matches (start edge, direction +1) or the last one
        (end edge, direction -1), searched within one coarse window of the edge.
        """
        cands = np.arange(edge - self.COVER_WIN, edge + self.COVER_WIN + 1e-9, step)
        if direction < 0:
            cands = cands[::-1]
        for c in cands:
            t = c if direction > 0 else c - length
            if t < lo or t + length > hi:
                continue
            if max(corr_at_fn(t, lag + d, length) for d in (-1, 0, 1)) > self.COVER_R:
                return float(min(max(c, lo), hi))
        return float(min(max(edge, lo), hi))

    @staticmethod
    def plan_segments(takes: list, song_len: float):
        """
        Song timeline as [(start, end, take_index or None)]. At every moment the take
        that most recently took over (latest cut_in) among those with footage there is
        shown; where no take has footage the clip is black.
        """
        pts = sorted({0.0, song_len, *[t.cut_in for t in takes], *[t.song_end for t in takes],
                      *[t.song_start for t in takes]})
        pts = [p for p in pts if 0.0 <= p <= song_len]
        segs = []
        for a, b in zip(pts, pts[1:]):
            if b - a < 1e-6:
                continue
            mid = (a + b) / 2
            live = [i for i, t in enumerate(takes) if t.cut_in <= mid < t.song_end]
            if not live:                         # before any cut-in: allow earlier footage of the first take
                live = [i for i, t in enumerate(takes) if t.song_start <= mid < t.song_end
                        and t.cut_in == min(x.cut_in for x in takes)]
            idx = max(live, key=lambda i: takes[i].cut_in) if live else None
            if segs and segs[-1][2] == idx:
                segs[-1] = (segs[-1][0], b, idx)
            else:
                segs.append((a, b, idx))
        return segs

    def _video_props(self, path):
        import json
        try:
            proc = subprocess.run(
                [FFPROBE_BIN, "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=width,height,r_frame_rate,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation",
                 "-of", "json", path],
                capture_output=True, check=True, **_subprocess_kwargs(text=True),
            )
            data = json.loads(proc.stdout)
            streams = data.get("streams") or []
            if not streams:
                raise SyncError(f"No video stream found in {path}")
            st = streams[0]
            w, h = int(st["width"]), int(st["height"])
        except SyncError:
            raise
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, KeyError, IndexError, ValueError, TypeError) as e:
            raise SyncError(f"Failed to probe video properties for {path}: {e}") from e

        rot = 0
        for sd in st.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rot = int(round(float(sd["rotation"])))
                    break
                except (ValueError, TypeError):
                    pass
        if rot == 0:
            tag_rot = (st.get("tags") or {}).get("rotate")
            if tag_rot is not None:
                try:
                    rot = int(round(float(tag_rot)))
                except (ValueError, TypeError):
                    pass
        if abs(rot) % 180 == 90:
            w, h = h, w

        def _parse_rate(rate_str):
            if not rate_str:
                return None
            try:
                if "/" in str(rate_str):
                    num_s, den_s = str(rate_str).split("/", 1)
                    num, den = float(num_s), float(den_s)
                    if den == 0 or num <= 0:
                        return None
                    return num / den
                val = float(rate_str)
                return val if val > 0 else None
            except (ValueError, TypeError):
                return None

        fps = _parse_rate(st.get("avg_frame_rate")) or _parse_rate(st.get("r_frame_rate")) or 30.0
        # snap to a standard rate (phones record slightly variable rates)
        for std, txt in (
            (24000 / 1001, "24000/1001"), (24.0, "24"), (25.0, "25"),
            (30000 / 1001, "30000/1001"), (30.0, "30"), (50.0, "50"),
            (60000 / 1001, "60000/1001"), (60.0, "60"),
        ):
            if abs(fps - std) < 0.15:
                return w, h, std, txt
        return w, h, fps, f"{fps:.3f}"

    def render_takes(self, takes: list, audio_path: str, output_path: str, song_len: float):
        """One frame-accurate clip of the whole song built from `takes` (black where none)."""
        segs = self.plan_segments(takes, song_len)
        W, H, fps, fps_txt = self._video_props(takes[0].video_path)
        W, H = W + W % 2, H + H % 2
        inputs, chains, labels = [], [], []
        frame = lambda t: int(round(t * fps))                      # noqa: E731
        for k, (a, b, idx) in enumerate(segs):
            n = frame(b) - frame(a)
            if n <= 0:
                continue
            if idx is None:
                inputs += ["-f", "lavfi", "-t", f"{(n + 2) / fps:.4f}", "-i", f"color=c=black:s={W}x{H}:r={fps_txt}"]
                src = f"[{self._count_inputs(inputs) - 1}:v]"
            else:
                t = takes[idx]
                vs = t.video_time(a)
                inputs += ["-ss", self.format_time(vs), "-t", f"{(n + 2) / fps:.4f}", "-i", t.video_path]
                src = f"[{self._count_inputs(inputs) - 1}:v]"
            lab = f"s{k}"
            chains.append(f"{src}setpts=PTS-STARTPTS,fps={fps_txt},"
                          f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
                          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
                          f"trim=end_frame={n},setpts=PTS-STARTPTS[{lab}]")
            labels.append(f"[{lab}]")
        a_idx = self._count_inputs(inputs)
        inputs += ["-i", audio_path]
        graph = ";".join(chains) + f";{''.join(labels)}concat=n={len(labels)}:v=1:a=0[v]"
        cmd = [FFMPEG_BIN, "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", f"{a_idx}:a:0",
               "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", fps_txt,
               "-c:a", "aac", "-b:a", "320k", "-t", f"{song_len:.3f}", "-movflags", "+faststart", output_path]
        self._render_file(cmd, desc="Rendering takes onto the song timeline")
        return segs

    @staticmethod
    def _count_inputs(args):
        return sum(1 for x in args if x == "-i")

    def sync_takes(self, takes: list, audio_path: str, output_path: str) -> MultiTakeResult:
        """
        Sync one or more takes and render a single clip of the whole song.
        `takes` is a list of (video_path, take_start or None).
        """
        SR = self.ANALYSIS_SR
        for path, _ in takes:
            self._validate_inputs(path, audio_path, 0, None)
        log.info("[1/3] Reading the master...")
        master = self._read_audio(audio_path, SR)
        song_len = len(master) / SR
        log.info("[2/3] Placing %d take(s) in the song...", len(takes))
        matches = []
        for path, start in takes:
            log.info("  %s%s", os.path.basename(path),
                     f" near {self.format_time(start)}" if start is not None else "")
            matches.append(self.match_take(path, audio_path, start, master=master))
        log.info("[3/3] Rendering: %s", output_path)
        segs = self.render_takes(matches, audio_path, output_path, song_len)
        for a, b, idx in segs:
            what = "black" if idx is None else f"take {idx + 1}"
            log.info("  %s - %s  %s", self.format_time(a), self.format_time(b), what)
        warnings = [w for m in matches for w in m.warnings]
        log.info("Done!  Output saved to: %s", output_path)
        return MultiTakeResult(output_path, matches, segs, song_len, warnings)

    # ── Static helpers (usable without an instance) ───────────────────────────

    @staticmethod
    def bars_to_seconds(bars: float, bpm: float, beats_per_bar: int = 4) -> float:
        """Convert bars to seconds given tempo and time signature."""
        if bars is None or not math.isfinite(bars) or bars < 0:
            raise ValueError("bars must be a non-negative finite number")
        if bpm is None or not math.isfinite(bpm) or bpm <= 0:
            raise ValueError("bpm must be a positive finite number")
        if beats_per_bar is None or not math.isfinite(beats_per_bar) or beats_per_bar <= 0:
            raise ValueError("beats_per_bar must be a positive number")
        return bars * beats_per_bar * (60.0 / bpm)

    @staticmethod
    def parse_time(text: str) -> float:
        """'14:50', '1:02:03', '890' or '890.5' -> seconds.  Raises ValueError."""
        parts = text.strip().split(":")
        if not 1 <= len(parts) <= 3 or any(p.strip() == "" for p in parts):
            raise ValueError(f"not a time: {text!r} (use mm:ss)")
        total = 0.0
        for p in parts:
            val = float(p)
            if not math.isfinite(val) or val < 0:
                raise ValueError(f"time components must be non-negative finite numbers: {text!r}")
            total = total * 60 + val
        if not math.isfinite(total) or total < 0:
            raise ValueError(f"time must be positive: {text!r}")
        return total

    @staticmethod
    def format_time(seconds: float) -> str:
        """Format seconds as HH:MM:SS.mmm for ffmpeg -ss / -to arguments."""
        ms = int(round(max(0.0, seconds) * 1000))
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, millis = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d}.{millis:03d}"

    @staticmethod
    def check_dependencies() -> dict:
        """
        Check whether required external tools are available.

        Returns a dict: {"ffmpeg": bool, "ffprobe": bool}
        """
        results = {}
        for tool in ("ffmpeg", "ffprobe"):
            binary = _find_ff_tool(tool)
            try:
                subprocess.run(
                    [binary, "-version"],
                    capture_output=True, check=True, **_subprocess_kwargs(text=False),
                )
                results[tool] = True
            except (OSError, subprocess.CalledProcessError):
                results[tool] = False
        return results

    # ── Private helpers ───────────────────────────────────────────────────────

    def _validate_inputs(self, video_path, audio_path, pre_roll_bars, bpm, beats_per_bar=4):
        for path, label in [(video_path, "video"), (audio_path, "audio")]:
            if not os.path.exists(path):
                raise SyncError(f"{label} file not found: {path}")
        if pre_roll_bars is not None and (not math.isfinite(pre_roll_bars) or pre_roll_bars < 0):
            raise SyncError("pre_roll_bars must be >= 0")
        if beats_per_bar is None or not math.isfinite(beats_per_bar) or beats_per_bar <= 0:
            raise SyncError("beats_per_bar must be > 0")
        if pre_roll_bars and pre_roll_bars > 0:
            if bpm is None or not math.isfinite(bpm) or bpm <= 0:
                raise SyncError("bpm (> 0) is required when pre_roll_bars > 0")
        elif bpm is not None and (not math.isfinite(bpm) or bpm <= 0):
            raise SyncError("bpm must be > 0")

    def _run_ffmpeg(self, cmd: list, desc: str = ""):
        """Run an ffmpeg command, log it at DEBUG level, raise SyncError on failure."""
        log.debug("ffmpeg: %s", desc or " ".join(cmd))
        log.debug("  cmd: %s", " ".join(cmd))
        result = self._run_command(cmd, text=True)
        if result.returncode != 0:
            log.error("ffmpeg command failed (exit %d)", result.returncode)
            log.debug("ffmpeg stderr:\n%s", result.stderr[-2000:])
            raise SyncError(
                f"ffmpeg command failed:\n{result.stderr[-2000:]}"
            )
        return result

    def _render_file(self, cmd: list, desc: str = ""):
        """
        Run a render whose last argument is the output video.  It is written to a
        temporary file beside the output and moved into place only on success, so a
        failed or cancelled run leaves an existing video alone.
        """
        output_path = cmd[-1]
        stem, ext = os.path.splitext(output_path)
        partial = f"{stem}.partial{ext}"
        try:
            self._run_ffmpeg([*cmd[:-1], partial], desc=desc)
            os.replace(partial, output_path)
        finally:
            if os.path.exists(partial):
                os.unlink(partial)

    def _extract_audio(self, video_path, out_wav, sample_rate, start=None, duration=None):
        window = []
        if start is not None:
            window += ["-ss", self.format_time(start)]
        if duration is not None:
            window += ["-t", f"{duration:.3f}"]
        # aresample async/first_pts places the audio on the file's timeline, padding with
        # silence where the audio track starts after the picture (common in iPhone .mov
        # files and screen recordings, where encoder start-up padding shifts it further).
        # Without this the picture would be cut ~0.2 s away from the matching audio.
        self._run_ffmpeg(
            [FFMPEG_BIN, "-y", *window, "-i", video_path,
             "-af", "aresample=async=1:first_pts=0",
             "-ac", "1", "-ar", str(sample_rate), "-vn", out_wav],
            desc="Extracting audio from video",
        )

    def _probe_duration(self, path) -> Optional[float]:
        try:
            out = subprocess.run(
                [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, check=True, **_subprocess_kwargs(text=True),
            ).stdout.strip()
            return float(out)
        except (OSError, subprocess.CalledProcessError, ValueError):
            return None

    def _convert_to_wav(self, audio_path, out_wav, sample_rate):
        self._run_ffmpeg(
            [FFMPEG_BIN, "-y", "-i", audio_path,
             "-ac", "1", "-ar", str(sample_rate), out_wav],
            desc="Converting mastered audio to WAV for analysis",
        )

    def _load_wav(self, path):
        import soundfile as sf
        data, sr = sf.read(path, always_2d=False)
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data.astype(np.float32), sr

    def _resample(self, data, orig_sr, target_sr):
        import librosa
        return librosa.resample(data, orig_sr=orig_sr, target_sr=target_sr)

    @staticmethod
    def _norm(x):
        x = x - x.mean()
        std = x.std()
        return x / std if std > 0 else x

    def _find_offset(self, master_audio, video_audio, sr, guard_sec=None):
        """
        Offset (s) such that master_time = offset + video_time, plus a confidence
        score.  A coarse FFT correlation over the whole recording at COARSE_SR
        finds the take; a fine pass at full rate within +/- FINE_SPAN_SEC pins it
        to the sample.
        """
        from scipy.signal import correlate, resample_poly
        from math import gcd

        self._check_cancelled()
        if len(master_audio) == 0 or len(video_audio) == 0:
            raise SyncError("Cannot correlate empty audio track.")

        g = gcd(self.COARSE_SR, sr)
        up, down = self.COARSE_SR // g, sr // g
        m_c = self._norm(resample_poly(master_audio, up, down))
        v_c = self._norm(resample_poly(video_audio, up, down))
        corr = np.abs(correlate(m_c, v_c, mode="full", method="fft"))
        peak = int(np.argmax(corr))
        coarse_lag = (peak - (len(v_c) - 1)) / self.COARSE_SR

        # Confidence: main peak vs the best peak that could be a *different take*.
        # Takes can't overlap, so only look at least ~a song length away; closer
        # peaks are just the song's own repeated sections.
        guard_sec = guard_sec if guard_sec is not None else max(5.0, 0.8 * len(master_audio) / sr)
        guard = int(guard_sec * self.COARSE_SR)
        rest = np.concatenate([corr[:max(peak - guard, 0)], corr[peak + guard:]])
        confidence = float(corr[peak] / rest.max()) if rest.size and rest.max() > 0 else 99.0
        confidence = min(confidence, 99.0)
        log.debug("  Coarse lag: %.3fs (confidence %.2f)", coarse_lag, confidence)

        self._check_cancelled()
        # Fine pass: master[i] <-> video[i - L]; search L within +/- span of the coarse lag
        m = self._norm(master_audio)
        v = self._norm(video_audio)
        Lc = int(round(coarse_lag * sr))
        span = int(self.FINE_SPAN_SEC * sr)
        seg_start = -Lc - span
        seg = np.zeros(len(m) + 2 * span, dtype=np.float32)
        a, b = max(seg_start, 0), min(seg_start + len(seg), len(v))
        if b > a:
            seg[a - seg_start:b - seg_start] = v[a:b]
        fine = np.abs(correlate(seg, m, mode="valid", method="fft"))
        lag = Lc + span - int(np.argmax(fine))
        offset = lag / sr
        log.info("  Raw lag: %d samples  (%.4fs at %dHz)", lag, offset, sr)
        return offset, confidence

    def _render(
        self,
        video_path, audio_path, output_path,
        video_trim_start, video_trim_end,
        master_start, master_end,
        actual_pre_roll,
        frame_accurate=True,
    ):
        ft = self.format_time
        adelay_ms = round(actual_pre_roll * 1000)

        base_cmd = [
            FFMPEG_BIN, "-y",
            "-ss", ft(video_trim_start), "-to", ft(video_trim_end), "-i", video_path,
            "-ss", ft(master_start),     "-to", ft(master_end),      "-i", audio_path,
            "-map", "0:v:0",
            "-map", "1:a:0",
        ]

        if actual_pre_roll > 0.001:
            log.debug("  Applying adelay: %dms", adelay_ms)
            base_cmd += ["-af", f"adelay=delays={adelay_ms}:all=1,apad"]

        if frame_accurate:
            log.info("  Video: frame-accurate re-encode (H.264, CRF 18)")
            base_cmd += [
                "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-pix_fmt", "yuv420p",          # plays everywhere
                "-fps_mode", "passthrough",     # keep original frame timing (VFR-safe)
            ]
        else:
            log.info("  Video: lossless stream copy (cut snaps to the nearest keyframe)")
            base_cmd += ["-c:v", "copy"]

        base_cmd += [
            "-c:a", "aac",
            "-b:a", "320k",
            "-shortest",
            "-movflags", "+faststart",
            output_path,
        ]

        self._render_file(base_cmd, desc="Muxing video + mastered audio")
