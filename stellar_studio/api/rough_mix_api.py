"""
ST-11 Rough Mix Calibrator & Template Studio API for Stellar Theory Studio.

Exposes:
  - rough_mix_get_defaults(): saved universal template, recent A/B pairs & plugin status
  - rough_mix_scan_quick_mixes(catalog_path): scan Musiversal downloads for Quick Mix songs
  - rough_mix_load_ab_pair(params): auto-aligned, base64-encoded WAV snippets for gapless A/B playback
  - start_rough_mix_blind_job(runner, params): 1-click blind apply of a Universal Template
  - start_rough_mix_calibrate_job(runner, params): single-song or multi-song template calibration
"""

from __future__ import annotations

import base64
import io
import os
import queue
import sys
import threading
import zipfile
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

import numpy as np
import soundfile as sf
from scipy import signal

from stellar_common import JobContext, JobRunner, repo_root, user_data_dir

_ROOT_DIR = repo_root()
_ROUGH_MIX_DIR = _ROOT_DIR / "rough_mix"


def _workspace_dir() -> Path:
    """
    Where Rough Mix keeps prefs, saved templates and default outputs.

    Run from source, that is the rough_mix folder itself (as it always was). A packaged
    app cannot write inside itself, so there it is the user's data folder.
    """
    if getattr(sys, "frozen", False):
        return user_data_dir() / "Rough Mix"
    return _ROUGH_MIX_DIR


_WORKSPACE_DIR = _workspace_dir()


class _PluginThread:
    """
    Runs all work that loads AU/VST3 plugins on one long-lived thread.

    The first thread that loads a plugin becomes the plugin host's "main" thread, and
    loading the same plugin from any other thread then fails ("must be reloaded on the
    main thread"). The app serves each click and job on its own thread, so without this
    a template could not be saved after a mix had been rendered.
    """

    def __init__(self) -> None:
        self._work: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def run(self, func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        """Call `func` on the plugin thread and return its result (or raise its error)."""
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="stellar-plugins", daemon=True)
                self._thread.start()
        done: Future = Future()
        self._work.put((done, func, args, kwargs))
        return done.result()

    def _loop(self) -> None:
        while True:
            done, func, args, kwargs = self._work.get()
            try:
                done.set_result(func(*args, **kwargs))
            except BaseException as exc:  # handed to the caller, which re-raises it
                done.set_exception(exc)


_plugin_thread = _PluginThread()


def _load_rough_mix_modules():
    # Only put repo root on sys.path (NEVER _ROUGH_MIX_DIR, which contains rough_mix.py
    # and would shadow the `rough_mix` package itself!).
    root_str = str(_ROOT_DIR)
    rm_str = str(_ROUGH_MIX_DIR)
    while rm_str in sys.path:
        sys.path.remove(rm_str)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    # Clear any shadowed non-package module entry if previously imported
    existing = sys.modules.get("rough_mix")
    if existing is not None and not hasattr(existing, "__path__"):
        del sys.modules["rough_mix"]
    from rough_mix import dsp_engine, plugins, reports, template_builder

    return dsp_engine, plugins, reports, template_builder


_USER_PREFS_PATH = _WORKSPACE_DIR / "defaults" / "user_plugin_prefs.json"


def _load_user_plugin_prefs(recommended: dict[str, Any]) -> dict[str, Any]:
    import json

    base = {
        "eq_engine": recommended.get("eq_engine", "stock_daw"),
        "comp_engine": recommended.get("comp_engine", "clean"),
        "warmth": recommended.get("warmth", "off"),
        "stock_daw": recommended.get("stock_daw", "logic"),
        "blueprint_plugin_notes": {},
    }
    if _USER_PREFS_PATH.is_file():
        try:
            saved = json.loads(_USER_PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                base.update({k: v for k, v in saved.items() if v is not None})
        except Exception:
            pass
    return base


def rough_mix_scan_plugins() -> dict[str, Any]:
    """Scan local AU/VST3 plugins, categorize by mixing role, and merge saved/recommended preferences."""
    _, plugins, _, _ = _load_rough_mix_modules()
    scanned = plugins.scan_categorized_plugins()
    scanned["prefs"] = _load_user_plugin_prefs(scanned["recommended"])
    return scanned


def rough_mix_save_plugin_prefs(prefs: dict[str, Any]) -> dict[str, Any]:
    """Persist user's chosen plugin engines, stock DAW target, and optional blueprint plugin overrides."""
    import json

    _, plugins, _, _ = _load_rough_mix_modules()
    scanned = plugins.scan_categorized_plugins()
    merged = _load_user_plugin_prefs(scanned["recommended"])
    for key in ("eq_engine", "comp_engine", "warmth", "stock_daw", "blueprint_plugin_notes"):
        if key in prefs:
            merged[key] = prefs[key]
    _USER_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _USER_PREFS_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return {"ok": True, "prefs": merged, "prefs_path": str(_USER_PREFS_PATH)}


def rough_mix_get_defaults() -> dict[str, Any]:
    """Return bundled portable factory template, any local A/B pairs, and installed plugin readiness."""
    _, plugins, _, template_builder = _load_rough_mix_modules()
    scanned = plugins.scan_categorized_plugins()
    prefs = _load_user_plugin_prefs(scanned["recommended"])

    factory_tpl = template_builder.get_factory_template_path()
    factory_bp = template_builder.get_factory_blueprint_path()
    custom_tpl = _WORKSPACE_DIR / "universal_template_out" / "universal_template.json"
    custom_bp = _WORKSPACE_DIR / "universal_template_out" / "universal_template_blueprint.md"
    rec_guide = _WORKSPACE_DIR / "universal_template_out" / "recording_and_mix_template_guide.md"

    active_tpl = custom_tpl if custom_tpl.is_file() else factory_tpl
    active_bp = custom_bp if custom_bp.is_file() else factory_bp

    # Dynamically discover any local A/B renders under rough_mix/*/ab_test/ (zero hardcoded song names!)
    recent_ab: list[dict[str, str]] = []
    if _WORKSPACE_DIR.is_dir():
        for sub in sorted(_WORKSPACE_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            ab_dir = sub / "ab_test"
            if not ab_dir.is_dir():
                continue
            ref_wav = ab_dir / "ref_sum_lufs_matched.wav"
            rough_wav = ab_dir / "blind_rough_mix_lufs_matched.wav"
            if not rough_wav.is_file():
                rough_wav = ab_dir / "rough_mix_lufs_matched.wav"
            if rough_wav.is_file() and ref_wav.is_file():
                label = sub.name.replace("_", " ").title()
                recent_ab.append({"label": label, "path_a": str(rough_wav), "path_b": str(ref_wav)})

    plugin_checks = {
        "tdr_nova": plugins.find_plugin_path("TDR Nova", prefer_format="VST3") is not None,
        "uad_api_2500": plugins.find_plugin_path("uaudio_api_2500", prefer_format="VST3") is not None,
        "uad_la2a_silver": plugins.find_plugin_path("uaudio_teletronix_la-2a_silver", prefer_format="VST3") is not None,
        "uad_pultec": plugins.find_plugin_path("uaudio_pultec_eqp-1a", prefer_format="VST3") is not None,
        "uad_oxide_tape": plugins.find_plugin_path("uaudio_oxide_tape", prefer_format="VST3") is not None,
    }

    return {
        "ok": True,
        "factory_template": str(factory_tpl) if factory_tpl.is_file() else "",
        "factory_blueprint": str(factory_bp) if factory_bp.is_file() else "",
        "default_template": str(active_tpl) if active_tpl.is_file() else "",
        "default_blueprint": str(active_bp) if active_bp.is_file() else "",
        "recording_guide": str(rec_guide) if rec_guide.is_file() else "",
        "default_output_root": str(_WORKSPACE_DIR),
        "recent_ab_pairs": recent_ab,
        "plugins": plugin_checks,
        "plugin_prefs": prefs,
    }


def rough_mix_load_template(template_path: str = "") -> dict[str, Any]:
    """Load a template JSON (defaulting to the bundled portable factory template) into UI sliders."""
    import json

    _, _, _, template_builder = _load_rough_mix_modules()
    p = Path(template_path.strip()).expanduser() if template_path and template_path.strip() else template_builder.get_factory_template_path()
    if not p.is_file():
        p = template_builder.get_factory_template_path()
    if not p.is_file():
        return {"ok": False, "error": f"Template JSON not found: {p}"}
    tpl = json.loads(p.read_text(encoding="utf-8"))
    return {
        "ok": True,
        "template_path": str(p),
        "is_factory": p.resolve() == template_builder.get_factory_template_path().resolve(),
        "sliders": template_builder.extract_template_sliders(tpl),
    }


def rough_mix_save_template(params: dict[str, Any]) -> dict[str, Any]:
    """Save slider modifications to a template JSON, refresh its blueprint, and optionally export/install DAW presets."""
    _, _, _, template_builder = _load_rough_mix_modules()
    base_str = str(params.get("base_template_path") or "").strip()
    base_p = Path(base_str).expanduser() if base_str else template_builder.get_factory_template_path()
    if not base_p.is_file():
        base_p = template_builder.get_factory_template_path()

    save_str = str(params.get("save_path") or "").strip()
    if save_str:
        save_p = Path(save_str).expanduser()
    else:
        safe_name = str(params.get("template_name") or "custom_template").strip().lower().replace(" ", "_")
        save_p = _WORKSPACE_DIR / "custom_templates" / f"{safe_name}.json"

    return _plugin_thread.run(
        template_builder.save_tuned_template,
        base_template_path=base_p,
        slider_updates=params,
        save_json_path=save_p,
        export_presets=bool(params.get("export_presets", False)),
        daw=str(params.get("daw") or "all"),
        install_presets=bool(params.get("install_presets", False)),
    )


def rough_mix_scan_quick_mixes(catalog_path: str = "") -> dict[str, Any]:
    """Scan a song/catalog folder for multi-stem sessions (raw zip + reference stems)."""
    dsp_engine, _, _, _ = _load_rough_mix_modules()
    raw_path = (catalog_path or "").strip()
    if not raw_path:
        return {"ok": False, "error": "Select a catalog or song folder to scan.", "songs": []}
    root = Path(raw_path).expanduser()
    if not root.is_dir():
        return {"ok": False, "error": f"Folder not found: {root}", "songs": []}

    # Support either a single song folder OR a catalog folder containing song subfolders
    has_qm_direct = any(d.is_dir() and "quick mix" in d.name.lower() for d in root.iterdir())
    song_dirs = [root] if has_qm_direct else sorted(
        d for d in root.iterdir() if d.is_dir() and not d.name.startswith(("_", "."))
    )

    songs: list[dict[str, Any]] = []
    for sdir in song_dirs:
        qms = sorted(
            [d for d in sdir.iterdir() if d.is_dir() and "quick mix" in d.name.lower()],
            key=lambda d: d.name,
            reverse=True,
        )
        for qd in qms:
            deliv = qd / "Deliverables"
            uploads = qd / "My_Audio_Uploads"
            zips = sorted(uploads.glob("*.zip")) if uploads.is_dir() else []
            wavs = [f for f in (deliv.glob("*.wav") if deliv.is_dir() else []) if not f.name.startswith(".")]
            if not zips or len(wavs) < 2:
                continue

            stems: list[str] = []
            song_low = sdir.name.lower()
            for f in sorted(wavs):
                sl = f.stem.lower()
                if sl == song_low or ("mix" in sl and "__" not in sl) or "__mix" in sl or sl.endswith("full") or "__full" in sl:
                    continue
                stems.append(dsp_engine.canonical_bus_name(f.name))
            stems = sorted(set(stems))
            if len(stems) < 2:
                continue

            # Parse engineer name from session folder (e.g. '2026-09-29_Quick Mix_Engineer Name_s257202')
            parts = qd.name.split("_")
            engineer = parts[2] if len(parts) >= 3 else "Unknown"

            drum_mics = 0
            try:
                with zipfile.ZipFile(zips[0], "r") as zf:
                    for m in zf.namelist():
                        if "__MACOSX" in m or not m.lower().endswith(".wav"):
                            continue
                        if dsp_engine.canonical_bus_name(Path(m).name) == "drums":
                            drum_mics += 1
            except Exception:
                pass

            songs.append(
                {
                    "name": sdir.name,
                    "path": str(sdir),
                    "session": qd.name,
                    "engineer": engineer,
                    "busses": stems,
                    "drum_mics": drum_mics,
                }
            )
            break

    return {"ok": True, "root": str(root), "songs": songs}


def _wav_bytes_b64(audio: np.ndarray, sr: int) -> str:
    buf = io.BytesIO()
    sf.write(buf, np.clip(audio, -1.0, 1.0).astype(np.float32), sr, subtype="PCM_16", format="WAV")
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def rough_mix_load_ab_pair(params: dict[str, Any]) -> dict[str, Any]:
    """
    Load two WAV files (A = Rough Mix, B = Engineer Reference), auto-align any DAW count-in
    offset via 10ms RMS envelope cross-correlation, extract a clean synchronized stereo window
    (default 45s @ 44.1 kHz 16-bit), and return base64 WAV data URLs for gapless Web Audio A/B playback.
    """
    dsp_engine, _, _, _ = _load_rough_mix_modules()
    path_a = str(params.get("path_a") or "").strip()
    path_b = str(params.get("path_b") or "").strip()
    start_sec = max(0.0, float(params.get("start_sec", 0.0)))
    duration_sec = float(np.clip(float(params.get("duration_sec", 45.0)), 5.0, 90.0))
    auto_align = bool(params.get("auto_align", True))

    if not path_a or not Path(path_a).is_file():
        return {"ok": False, "error": f"Track A WAV not found: {path_a}"}

    a_arr, sr_a = sf.read(path_a, dtype="float32", always_2d=True)
    if a_arr.shape[1] == 1:
        a_arr = np.repeat(a_arr, 2, axis=1)
    elif a_arr.shape[1] > 2:
        a_arr = a_arr[:, :2]

    b_arr = None
    offset_sec = 0.0
    align_corr = 0.0
    has_b = bool(path_b and Path(path_b).is_file())
    if has_b:
        b_arr, sr_b = sf.read(path_b, dtype="float32", always_2d=True)
        if b_arr.shape[1] == 1:
            b_arr = np.repeat(b_arr, 2, axis=1)
        elif b_arr.shape[1] > 2:
            b_arr = b_arr[:, :2]
        if sr_b != sr_a:
            g = np.gcd(sr_b, sr_a)
            b_arr = signal.resample_poly(b_arr, sr_a // g, sr_b // g, axis=0).astype(np.float32)

        if auto_align:
            lag_smp, corr = dsp_engine._estimate_macro_offset_samples(
                b_arr.mean(axis=1), [a_arr.mean(axis=1)], sr_a, max_shift_sec=12.0
            )
            align_corr = round(float(corr), 3)
            if corr >= 0.40 and abs(lag_smp) >= int(sr_a * 0.015):
                # Shift A onto B's timeline so both hit beat 1 at the exact same sample!
                target_len = max(len(a_arr), len(b_arr))
                a_arr = dsp_engine._shift_audio(a_arr, lag_smp, target_len)
                b_arr = dsp_engine._pad_or_trim(b_arr, target_len)
                offset_sec = round(lag_smp / float(sr_a), 3)

    total_sec = len(a_arr) / float(sr_a)
    if b_arr is not None:
        total_sec = min(total_sec, len(b_arr) / float(sr_a))

    start_sec = min(start_sec, max(0.0, total_sec - 5.0))
    s0 = int(round(start_sec * sr_a))
    s1 = min(len(a_arr), int(round((start_sec + duration_sec) * sr_a)))
    if b_arr is not None:
        s1 = min(s1, len(b_arr))

    a_seg = a_arr[s0:s1]
    b_seg = b_arr[s0:s1] if b_arr is not None else None

    # Downsample smoothly to 32 kHz or 44.1 kHz for crisp, instant base64 transfer in pywebview
    out_sr = 44100 if sr_a >= 44100 else sr_a
    if sr_a != out_sr:
        g = np.gcd(sr_a, out_sr)
        a_seg = signal.resample_poly(a_seg, out_sr // g, sr_a // g, axis=0).astype(np.float32)
        if b_seg is not None:
            b_seg = signal.resample_poly(b_seg, out_sr // g, sr_a // g, axis=0).astype(np.float32)

    return {
        "ok": True,
        "total_duration_sec": round(total_sec, 2),
        "window_start_sec": round(start_sec, 2),
        "window_duration_sec": round(len(a_seg) / float(out_sr), 2),
        "aligned_offset_sec": offset_sec,
        "align_corr": align_corr,
        "has_b": b_seg is not None,
        "name_a": Path(path_a).name,
        "name_b": Path(path_b).name if has_b else "",
        "audio_a_url": _wav_bytes_b64(a_seg, out_sr),
        "audio_b_url": _wav_bytes_b64(b_seg, out_sr) if b_seg is not None else None,
    }


def start_rough_mix_blind_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Run Blind Apply of a saved Universal Template onto a new song (Musiversal or raw folder)."""
    dsp_engine, _, _, template_builder = _load_rough_mix_modules()

    tpl_raw = str(params.get("template_path") or "").strip()
    template_path = Path(tpl_raw).expanduser() if tpl_raw else template_builder.get_factory_template_path()
    if not template_path.is_file():
        raise ValueError(f"Template JSON not found: {template_path}")

    source_mode = str(params.get("source_mode") or "raw").strip().lower()
    src_raw = str(params.get("source_path") or "").strip()
    if not src_raw:
        raise ValueError("Select a multitracks or song folder first.")
    source_path = Path(src_raw).expanduser()
    if not source_path.is_dir():
        raise ValueError(f"Source song/tracks folder not found: {source_path}")

    headroom_db = float(params.get("headroom_db", -6.0))
    ab_lufs = float(params.get("ab_lufs", -14.0))
    compare_ref = bool(params.get("compare_ref", True))
    out_raw = str(params.get("output_dir") or "").strip()
    if not out_raw:
        safe = source_path.name.replace(" ", "_").lower()
        out_dir = _WORKSPACE_DIR / f"{safe}_blind_out"
    else:
        out_dir = Path(out_raw).expanduser()

    def _run(ctx: JobContext) -> dict[str, Any]:
        ctx.status(f"Loading raw multitracks from {source_path.name}...")
        ctx.progress(0.08, "Loading multitracks")

        if source_mode == "musiversal":
            busses, sr, sess_name = dsp_engine.load_pairs_from_musiversal_song(source_path)
            song_name = source_path.name
            ctx.log(f"Loaded Musiversal song '{song_name}' ({sess_name}) — {len(busses)} bus(ses) @ {sr} Hz")
        else:
            busses = {}
            first_sr = None
            for sub in sorted(source_path.iterdir()):
                if not sub.is_dir() or sub.name.startswith("."):
                    continue
                files = sorted(
                    f
                    for f in sub.iterdir()
                    if f.is_file() and f.suffix.lower() in dsp_engine.AUDIO_EXTS and not f.name.startswith(".")
                )
                if not files:
                    continue
                tracks = []
                for rf in files:
                    ctx.check_cancelled()
                    arr, rsr = dsp_engine._load_audio(rf)
                    if first_sr is None:
                        first_sr = rsr
                    elif rsr != first_sr:
                        arr = dsp_engine._resample(arr, rsr, first_sr)
                    tracks.append({"name": rf.name, "audio": arr, "channels": arr.shape[1]})
                bkey = dsp_engine.canonical_bus_name(sub.name)
                busses[bkey] = {"bus_name": bkey, "ref_path": None, "ref_audio": None, "raw_tracks": tracks}
            if not busses:
                raise ValueError(f"No bus subfolders with audio files found in {source_path}")
            sr = first_sr or 48000
            song_name = source_path.name
            ctx.log(f"Loaded {len(busses)} raw bus folder(s) from '{song_name}' @ {sr} Hz")

        ctx.progress(0.25, "Applying Universal Template...")
        res = _plugin_thread.run(
            template_builder.apply_universal_template,
            template_path=template_path,
            busses=busses,
            sr=sr,
            output_dir=out_dir,
            song_name=song_name,
            headroom_db=headroom_db,
            ab_target_lufs=ab_lufs,
            compare_against_ref=compare_ref,
            log_cb=lambda msg: ctx.log(msg),
            check_cancelled=ctx.check_cancelled,
        )
        ctx.progress(1.0, "Blind rough mix complete")
        return {"output_folder": str(out_dir), **res}

    job_id = runner.start("rough_mix_blind", _run)
    return {"job_id": job_id, "output_folder": str(out_dir)}


def start_rough_mix_calibrate_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Run Single-Song Calibration OR Multi-Song Universal Template Calibration via JobRunner."""
    dsp_engine, _, reports, template_builder = _load_rough_mix_modules()

    song_paths = [Path(str(p).strip()).expanduser() for p in (params.get("song_paths") or []) if str(p).strip()]
    if not song_paths:
        raise ValueError("Select at least one Quick Mix song folder to calibrate.")
    for sp in song_paths:
        if not sp.is_dir():
            raise ValueError(f"Song folder not found: {sp}")

    mode = str(params.get("mode") or ("multi" if len(song_paths) > 1 else "single")).strip().lower()
    template_name = str(params.get("template_name") or "Stellar Theory").strip() or "Stellar Theory"
    use_tdr_nova = str(params.get("eq_engine") or "tdr_nova").strip().lower() != "stock_daw"
    comp_engine = str(params.get("comp_engine") or "uad").strip().lower()
    warmth = str(params.get("warmth") or "subtle").strip().lower()
    daw = str(params.get("daw") or "all").strip().lower()
    install_presets = bool(params.get("install_presets", True))
    headroom_db = float(params.get("headroom_db", -6.0))
    max_eq_db = float(params.get("max_eq_db", 4.0))
    anchor_str = str(params.get("bus_anchor") or "").strip()
    anchor_list = [s.strip() for s in anchor_str.split(",") if s.strip()] if anchor_str else []

    out_raw = str(params.get("output_dir") or "").strip()
    if out_raw:
        out_dir = Path(out_raw).expanduser()
    elif mode == "multi":
        out_dir = _WORKSPACE_DIR / "universal_template_out"
    else:
        safe = song_paths[0].name.replace(" ", "_").lower()
        out_dir = _WORKSPACE_DIR / f"{safe}_cal_out"

    def _run(ctx: JobContext) -> dict[str, Any]:
        if mode == "multi" or len(song_paths) > 1:
            ctx.status(f"Calibrating Universal Template across {len(song_paths)} songs...")
            ctx.progress(0.05, f"Starting {len(song_paths)}-song template calibration")
            anchors = template_builder.parse_bus_anchors(anchor_list)
            tpl = _plugin_thread.run(
                template_builder.calibrate_universal_template,
                song_dirs=song_paths,
                output_dir=out_dir,
                template_name=template_name,
                bus_anchors=anchors,
                headroom_db=headroom_db,
                max_eq_db=max_eq_db,
                use_tdr_nova=use_tdr_nova,
                comp_engine=comp_engine,
                warmth=warmth,
                daw=daw,
                install_presets=install_presets,
                log_cb=lambda msg: ctx.log(msg),
                check_cancelled=ctx.check_cancelled,
            )
            ctx.progress(1.0, "Universal template built & presets exported")
            return {
                "mode": "multi",
                "output_folder": str(out_dir),
                "template_json_path": tpl["template_json_path"],
                "blueprint_md": tpl["template_blueprint_md"],
                "installed_count": len(tpl.get("installed_presets") or []),
            }

        sdir = song_paths[0]
        ctx.status(f"Calibrating '{sdir.name}'...")
        ctx.progress(0.1, f"Loading {sdir.name}")
        busses, sr, sess_name = dsp_engine.load_pairs_from_musiversal_song(sdir)
        ctx.log(f"Loaded '{sdir.name}' ({sess_name}) — {len(busses)} bus(ses) @ {sr} Hz")
        ctx.progress(0.25, "Running DSP calibration")
        res = _plugin_thread.run(
            dsp_engine.run_calibration,
            busses=busses,
            sr=sr,
            output_dir=out_dir,
            song_name=sdir.name,
            headroom_db=headroom_db,
            max_eq_db=max_eq_db,
            use_tdr_nova=use_tdr_nova,
            comp_engine=comp_engine,
            warmth=warmth,
            daw=daw,
            install_presets=install_presets,
            log_cb=lambda msg: ctx.log(msg),
            check_cancelled=ctx.check_cancelled,
        )
        rep = reports.write_all_reports(res, out_dir)
        ctx.progress(1.0, "Calibration complete")
        return {
            "mode": "single",
            "output_folder": str(out_dir),
            "blueprint_md": rep["logic_template_blueprint_md"],
            "calibration_md": rep["calibration_report_md"],
            "outputs": res["outputs"],
        }

    job_id = runner.start("rough_mix_calibrate", _run)
    return {"job_id": job_id, "output_folder": str(out_dir)}
