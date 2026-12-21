"""Unified JS <-> Python bridge exposed to pywebview (and --browser fallback)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from stellar_common import (
    JobEvent,
    asset_path,
    JobRunner,
    THEME,
    check_tool_runnable,
    find_ffmpeg,
    find_ffprobe,
    find_lilypond,
    load_logo_svg,
    subprocess_kwargs,
)

from .audio_to_midi_api import (
    a2m_get_capabilities,
    start_a2m_bass_job,
    start_a2m_chords_job,
    start_a2m_combined_job,
    start_a2m_drums_job,
    start_a2m_melody_job,
    start_a2m_split_job,
)
from .catalog_api import load_catalog_csv, save_catalog_csv
from .clip_concat_api import probe_clip_list, start_concat_job
from .clip_gen_api import (
    load_yaml_captions,
    load_yaml_clips,
    save_yaml_file,
    start_clip_generator_job,
)
from .midi_api import list_midi_instruments, start_midi_job
from .midi_out_api import midi_out_list_ports, midi_out_panic, midi_out_play
from .pack_gen_api import (
    analyze_pack_game_track,
    audition_pack_seam,
    audition_sample_candidate,
    get_default_catalog_path,
    scan_pack_catalog,
    scan_song_samples,
    start_game_pack_job,
    start_sample_pack_job,
)
from .parallax_api import (
    get_parallax_presets,
    render_parallax_preview_frame,
    start_parallax_export_job,
    start_parallax_generate_assets,
)
from .recording_api import RecordingSaver
from .rough_mix_api import (
    rough_mix_get_defaults,
    rough_mix_load_ab_pair,
    rough_mix_load_template,
    rough_mix_save_plugin_prefs,
    rough_mix_save_template,
    rough_mix_scan_plugins,
    rough_mix_scan_quick_mixes,
    start_rough_mix_blind_job,
    start_rough_mix_calibrate_job,
)
from .silent_buffer_api import start_silent_buffer_job
from .sync_api import detect_audio_bpm, start_sync_job, suggest_output_path

def _read_app_version() -> str:
    """The release build writes its version (from the git tag) into the bundle; source runs say so."""
    try:
        return asset_path("stellar_studio", "VERSION").read_text(encoding="utf-8").strip() or "source"
    except OSError:
        return "source"


APP_VERSION = _read_app_version()


def _has_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


class StudioBridge:
    """Methods exposed directly on `window.pywebview.api` in the UI."""

    def __init__(self) -> None:
        self._window: Any = None
        self.runner = JobRunner(on_event=self._push_event)
        self._recordings = RecordingSaver()

    def attach_window(self, window: Any) -> None:
        self._window = window

    def _push_event(self, event: JobEvent) -> None:
        # On macOS (Cocoa WKWebView), calling evaluate_js() from worker threads blocks
        # on a main-thread semaphore and can deadlock/crash under rapid job logs.
        # The UI already polls get_job_events() every 250ms cleanly.
        if sys.platform == "darwin":
            return
        window = self._window
        if window is None:
            return
        try:
            payload_json = json.dumps(event.to_dict())
            window.evaluate_js(f"window.__onStudioEvent && window.__onStudioEvent({payload_json})")
        except Exception:
            # UI also supports polling via get_job_events()
            pass

    # ── Environment & branding ───────────────────────────────────────────────

    def get_environment(self) -> dict[str, Any]:
        ffmpeg_path = find_ffmpeg()
        ffprobe_path = find_ffprobe()
        lily_path = find_lilypond()

        ffmpeg_ok, ffmpeg_detail = check_tool_runnable(ffmpeg_path)
        ffprobe_ok, ffprobe_detail = check_tool_runnable(ffprobe_path)
        lily_ok, lily_detail = check_tool_runnable(lily_path, version_flag="--version")

        return {
            "app_version": APP_VERSION,
            "platform": sys.platform,
            "native_dialogs": self._window is not None,
            "logo_svg": load_logo_svg("currentColor"),
            "theme": THEME,
            "default_catalog_path": get_default_catalog_path(),
            "checks": {
                "ffmpeg": {"ok": ffmpeg_ok, "path": ffmpeg_path, "detail": ffmpeg_detail},
                "ffprobe": {"ok": ffprobe_ok, "path": ffprobe_path, "detail": ffprobe_detail},
                "lilypond": {"ok": lily_ok, "path": lily_path, "detail": lily_detail},
                "soundfile": {"ok": _has_module("soundfile"), "detail": "24/32-bit WAV + MP3"},
                "librosa": {"ok": _has_module("librosa"), "detail": "BPM & beat analysis"},
                "scipy": {"ok": _has_module("scipy"), "detail": "FFT cross-correlation"},
                "pedalboard": {"ok": _has_module("pedalboard"), "detail": "VST3/AU Rough Mix DSP"},
            },
        }

    # ── Native OS dialogs & filesystem helpers ───────────────────────────────

    def pick_file(self, title: str = "Select File", file_types: Optional[list[str]] = None) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "path": None, "error": "Native file picker requires pywebview desktop mode."}
        try:
            import webview

            dialog_type = getattr(webview, "FileDialog", None)
            mode = dialog_type.OPEN if dialog_type is not None else webview.OPEN_DIALOG
            types = tuple(file_types) if file_types else ("All files (*.*)",)
            result = self._window.create_file_dialog(mode, allow_multiple=False, file_types=types)
            if not result:
                return {"ok": True, "path": None}
            chosen = result[0] if isinstance(result, (list, tuple)) else str(result)
            return {"ok": True, "path": str(chosen)}
        except Exception as exc:
            return {"ok": False, "path": None, "error": str(exc)}

    def pick_files(self, title: str = "Select Files", file_types: Optional[list[str]] = None) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "paths": [], "error": "Native file picker requires pywebview desktop mode."}
        try:
            import webview

            dialog_type = getattr(webview, "FileDialog", None)
            mode = dialog_type.OPEN if dialog_type is not None else webview.OPEN_DIALOG
            types = tuple(file_types) if file_types else ("All files (*.*)",)
            result = self._window.create_file_dialog(mode, allow_multiple=True, file_types=types)
            if not result:
                return {"ok": True, "paths": []}
            paths = [str(p) for p in result] if isinstance(result, (list, tuple)) else [str(result)]
            return {"ok": True, "paths": paths}
        except Exception as exc:
            return {"ok": False, "paths": [], "error": str(exc)}

    def pick_folder(self, title: str = "Select Folder") -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "path": None, "error": "Native folder picker requires pywebview desktop mode."}
        try:
            import webview

            dialog_type = getattr(webview, "FileDialog", None)
            mode = dialog_type.FOLDER if dialog_type is not None else webview.FOLDER_DIALOG
            result = self._window.create_file_dialog(mode)
            if not result:
                return {"ok": True, "path": None}
            chosen = result[0] if isinstance(result, (list, tuple)) else str(result)
            return {"ok": True, "path": str(chosen)}
        except Exception as exc:
            return {"ok": False, "path": None, "error": str(exc)}

    def save_file(
        self,
        title: str = "Save File",
        default_name: str = "output.mp4",
        file_types: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "path": None, "error": "Native save dialog requires pywebview desktop mode."}
        try:
            import webview

            dialog_type = getattr(webview, "FileDialog", None)
            mode = dialog_type.SAVE if dialog_type is not None else webview.SAVE_DIALOG
            types = tuple(file_types) if file_types else ("All files (*.*)",)
            result = self._window.create_file_dialog(mode, save_filename=default_name, file_types=types)
            if not result:
                return {"ok": True, "path": None}
            chosen = result[0] if isinstance(result, (list, tuple)) else str(result)
            return {"ok": True, "path": str(chosen)}
        except Exception as exc:
            return {"ok": False, "path": None, "error": str(exc)}

    def reveal_in_finder(self, path: str) -> dict[str, Any]:
        if not path:
            return {"ok": False, "error": "No path provided."}
        target = Path(path).expanduser()
        if not target.exists():
            return {"ok": False, "error": f"Path does not exist: {target}"}
        try:
            if sys.platform == "darwin":
                cmd = ["open", "-R", str(target)] if target.is_file() else ["open", str(target)]
                subprocess.Popen(cmd)
            elif sys.platform == "win32":
                if target.is_file():
                    subprocess.Popen(["explorer", "/select,", str(target)], **subprocess_kwargs())
                else:
                    os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                folder = str(target.parent if target.is_file() else target)
                subprocess.Popen(["xdg-open", folder])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── Job polling & cancellation ───────────────────────────────────────────

    def get_job_events(self, since_seq: int = 0) -> list[dict[str, Any]]:
        return self.runner.get_events(int(since_seq or 0))

    def get_job_state(self, job_id: str) -> Optional[dict[str, Any]]:
        return self.runner.get_state(job_id)

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return {"ok": self.runner.cancel(job_id)}

    # ── Tool endpoints (Phase 1) ─────────────────────────────────────────────

    def run_silent_buffer(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_silent_buffer_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def sync_suggest_output(self, video_path: str) -> dict[str, Any]:
        return {"ok": True, "output_path": suggest_output_path(video_path)}

    def sync_detect_bpm(self, audio_path: str) -> dict[str, Any]:
        return detect_audio_bpm(audio_path)

    def run_sync(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_sync_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── Tool endpoints (Phase 2) ─────────────────────────────────────────────

    def clip_gen_load_clips(self, path: str) -> dict[str, Any]:
        return load_yaml_clips(path)

    def clip_gen_load_captions(self, path: str) -> dict[str, Any]:
        return load_yaml_captions(path)

    def clip_gen_save_yaml(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        return save_yaml_file(path, data or {})

    def run_clip_generator(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_clip_generator_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def concat_probe_clips(self, paths: list[str]) -> dict[str, Any]:
        try:
            return probe_clip_list(paths or [])
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_concat(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_concat_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def midi_list_instruments(self) -> dict[str, Any]:
        return list_midi_instruments()

    def run_midi_transcriber(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_midi_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def parallax_get_presets(self) -> dict[str, Any]:
        return get_parallax_presets()

    def parallax_preview_frame(self, params: dict[str, Any]) -> dict[str, Any]:
        return render_parallax_preview_frame(params or {})

    def parallax_generate_assets(self, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        try:
            res = start_parallax_generate_assets(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_parallax_export(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_parallax_export_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def catalog_load_csv(self, path: Optional[str] = None) -> dict[str, Any]:
        return load_catalog_csv(path)

    def catalog_save_csv(self, path: str, text: str) -> dict[str, Any]:
        return save_catalog_csv(path, text)

    # ── Tool endpoints (ST-08 Album Visualizer recording export) ─────────────

    def recording_begin(self, path: str) -> dict[str, Any]:
        try:
            return self._recordings.begin(path)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def recording_chunk(self, save_id: str, data_b64: str) -> dict[str, Any]:
        try:
            return self._recordings.chunk(save_id, data_b64)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def recording_finish(self, save_id: str, expected_bytes: int) -> dict[str, Any]:
        try:
            return self._recordings.finish(save_id, expected_bytes)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def recording_abort(self, save_id: str) -> dict[str, Any]:
        return self._recordings.abort(save_id)

    # ── Tool endpoints (ST-10 Pack Generator) ────────────────────────────────

    def pack_scan_catalog(self, source_path: str) -> dict[str, Any]:
        return scan_pack_catalog(source_path)

    def pack_analyze_game_track(self, params: dict[str, Any]) -> dict[str, Any]:
        return analyze_pack_game_track(params or {})

    def pack_audition_seam(self, params: dict[str, Any]) -> dict[str, Any]:
        return audition_pack_seam(params or {})

    def run_game_pack(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_game_pack_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def pack_scan_samples(self, params: dict[str, Any]) -> dict[str, Any]:
        return scan_song_samples(params or {})

    def pack_audition_sample(self, candidate_id: str) -> dict[str, Any]:
        return audition_sample_candidate(candidate_id)

    def run_sample_pack(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_sample_pack_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── Tool endpoints (ST-11 Rough Mix Studio) ──────────────────────────────

    def rough_mix_defaults(self) -> dict[str, Any]:
        try:
            return rough_mix_get_defaults()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_scan_plugins(self) -> dict[str, Any]:
        try:
            return rough_mix_scan_plugins()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_save_plugin_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        try:
            return rough_mix_save_plugin_prefs(prefs or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_load_template(self, template_path: str = "") -> dict[str, Any]:
        try:
            return rough_mix_load_template(template_path or "")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_save_template(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return rough_mix_save_template(params or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_scan_songs(self, catalog_path: str = "") -> dict[str, Any]:
        try:
            return rough_mix_scan_quick_mixes(catalog_path or "")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rough_mix_load_ab(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return rough_mix_load_ab_pair(params or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_rough_mix_blind(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_rough_mix_blind_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_rough_mix_calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_rough_mix_calibrate_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── Tool endpoints (ST-03 Live MIDI Output) ──────────────────────────────

    def midi_out_list_ports(self) -> dict[str, Any]:
        try:
            return midi_out_list_ports()
        except Exception as exc:
            return {"ok": False, "available": False, "ports": [], "error": str(exc)}

    def midi_out_play(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return midi_out_play(params or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def midi_out_panic(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return midi_out_panic(params or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── Tool endpoints (ST-12 Audio to MIDI & Stem Splitter) ────────────────

    def a2m_capabilities(self) -> dict[str, Any]:
        try:
            return a2m_get_capabilities()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_split(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_split_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_chords(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_chords_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_melody(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_melody_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_bass(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_bass_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_drums(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_drums_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_a2m_combined(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            res = start_a2m_combined_job(self.runner, params or {})
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
