"""
Phase 2: Multi-Song Universal Template Builder & Blind-Apply Engine.

  1. calibrate_universal_template():
     Runs calibration across N songs (e.g. Option A: Live Lost, Finally, Snitchers,
     Peanut Butter and Cupcakes, Mixed Up), averages each bus's 1/3-octave spectral delta
     in the frequency domain (with optional per-bus anchor weighting such as
     `bass=Finally:3.0` so Eric's favorite bass tone anchors the Bass preset!), averages
     relative bus LUFS offsets and dynamics targets, and exports clean song-agnostic
     `Stellar Theory - <Bus>` presets (.aupreset, .vstpreset, .xml) + blueprint.

  2. apply_universal_template():
     Blindly applies a saved `universal_template.json` to ANY raw multitrack song
     (zero peeking at reference stems!), automatically gain-staging tracks, applying
     smart stereo panning (drum overheads, hihat, toms, dual guitars/keys), running the
     universal analog + EQ + comp chain, leveling busses to learned relative LUFS offsets,
     and enforcing -6.0 dBTP headroom (+ optional -14 LUFS A/B comparison if reference
     stems are supplied strictly after rendering!).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pedalboard as pb
import soundfile as sf

try:
    from .dsp_engine import (
        BUS_COMP_DEFAULTS,
        THIRD_OCTAVE_FREQS,
        _level_match_to_lufs,
        _measure_true_peak_dbtp,
        _pad_or_trim,
        analyze_bus,
        fit_logic_channel_eq,
        fit_tdr_nova_eq,
        load_pairs_from_musiversal_song,
        process_bus_audio,
        run_calibration,
    )
    from .plugins import (
        PLUGIN_AU_META,
        STOCK_DAW_PLUGINS,
        build_tdr_nova_plugin,
        build_uad_compressor_plugin,
        build_uad_oxide_tape_plugin,
        build_uad_pultec_plugin,
        install_aupreset_to_logic,
        install_vstpreset_to_daw,
        write_aupreset_from_juce_state,
        write_tdr_nova_xml_preset,
        write_vstpreset_file,
    )
    from .reports import write_all_reports
except ImportError:
    from dsp_engine import (
        BUS_COMP_DEFAULTS,
        THIRD_OCTAVE_FREQS,
        _level_match_to_lufs,
        _measure_true_peak_dbtp,
        _pad_or_trim,
        analyze_bus,
        fit_logic_channel_eq,
        fit_tdr_nova_eq,
        load_pairs_from_musiversal_song,
        process_bus_audio,
        run_calibration,
    )
    from plugins import (
        PLUGIN_AU_META,
        STOCK_DAW_PLUGINS,
        build_tdr_nova_plugin,
        build_uad_compressor_plugin,
        build_uad_oxide_tape_plugin,
        build_uad_pultec_plugin,
        install_aupreset_to_logic,
        install_vstpreset_to_daw,
        write_aupreset_from_juce_state,
        write_tdr_nova_xml_preset,
        write_vstpreset_file,
    )
    from reports import write_all_reports


def parse_bus_anchors(anchor_specs: Optional[list[str]]) -> dict[str, tuple[str, float]]:
    """Parse CLI specs like ['bass=Finally:3.0'] -> {'bass': ('finally', 3.0)}."""
    anchors: dict[str, tuple[str, float]] = {}
    for spec in anchor_specs or []:
        if "=" not in spec:
            continue
        bus_k, rhs = spec.split("=", 1)
        bus_k = bus_k.strip().lower()
        if ":" in rhs:
            song_sub, w_str = rhs.rsplit(":", 1)
            weight = max(0.5, float(w_str.strip()))
        else:
            song_sub, weight = rhs, 3.0
        anchors[bus_k] = (song_sub.strip().lower(), weight)
    return anchors


def _default_track_pan_and_trim(
    bus_name: str, filename: str, idx: int, total: int, all_filenames: Optional[list[str]] = None
) -> tuple[float, float]:
    """
    Smart, musical starting pan (-1.0..+1.0) and relative gain trim (dB) when blindly
    summing raw multitracks without engineer reference stems.
    """
    import re

    fn = filename.lower()
    tokens = set(re.findall(r"[a-z0-9]+", fn))
    all_low = [f.lower() for f in (all_filenames or [])]

    if bus_name == "drums":
        # Relative fader offsets applied on top of ONE shared kit-linked preamp gain
        # (preserves the drummer/engineer's natural mic balance — never blows up quiet tom mics!)
        if any(k in fn for k in ("ohl", "oh left", "oh_l", "oh l", "overhead l", "overhead_l", "oh-l")):
            return -0.72, -1.5
        if any(k in fn for k in ("ohr", "oh right", "oh_r", "oh r", "overhead r", "overhead_r", "oh-r")):
            return +0.72, -1.5
        if any(k in fn for k in ("snare bottom", "snare_bot", "snare bot")):
            return 0.0, -10.0
        if "snare" in fn:
            return 0.0, -2.5
        if any(k in fn for k in ("hi-hat", "hihat", "hh_", "hh ")) or "hh" in tokens or "hat" in tokens:
            return -0.32, -6.5
        if any(k in fn for k in ("floor", "ftom", "low tom")):
            return +0.42, -2.0
        if "tom" in tokens or "rack" in tokens:
            return -0.25, -2.0
        if any(k in fn for k in ("kick out", "bd out", "bd_out")):
            return 0.0, +1.5
        if any(k in fn for k in ("kick", "bdrum")) or "bd" in tokens:
            return 0.0, +3.0
        return 0.0, -3.0

    if bus_name == "bass":
        if "amp" in fn:
            return 0.0, -1.5
        return 0.0, 0.0

    if bus_name == "guitar":
        has_amp = any("amp" in f for f in all_low)
        if has_amp and ("di" in tokens or "_di" in fn or " di" in fn) and "wet" not in fn:
            # Don't blast an un-amped dry reamp DI track on top of mic'd guitar amp tracks!
            return 0.0, -24.0
        if any(k in fn for k in ("ampl", "amp_l", "amp l", "left", "_l_")):
            return -0.50, 0.0
        if any(k in fn for k in ("ampr", "amp_r", "amp r", "right", "_r_")):
            return +0.50, 0.0
        if total == 2:
            return (-0.38 if idx == 0 else +0.38), 0.0
        if total >= 3:
            if "wet" in fn:
                return +0.35, -2.0
            return (-0.25 if idx % 2 == 0 else +0.25), 0.0
        return 0.0, 0.0

    if bus_name == "keys":
        if total >= 2:
            return (-0.28 if idx % 2 == 0 else +0.28), 0.0
        return 0.0, 0.0

    return 0.0, 0.0


def _blind_sum_bus(raw_tracks: list[dict[str, Any]], bus_name: str, sr: int) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Gain-stage raw tracks to -18 dBFS active RMS with musical panning & auto phase-alignment for Bass Amp/DI."""
    max_len = max(t["audio"].shape[0] for t in raw_tracks)
    summed = np.zeros((max_len, 2), dtype=np.float64)
    n_t = len(raw_tracks)
    layout: list[dict[str, Any]] = []

    # Prepare normalized tracks first so we can auto-check polarity between Bass Amp & Bass DI (or Snare Top & Bottom)
    staged: list[tuple[dict[str, Any], np.ndarray, float, float, float]] = []
    all_names = [t["name"] for t in raw_tracks]
    # For live drums, use ONE shared kit-linked reference gain (never normalize individual mics separately,
    # which otherwise boosts quiet tom/overhead mics +12 dB and floods the kit with boxy snare bleed!).
    kit_base_g = 1.0
    if bus_name == "drums":
        anchor_peaks = []
        for t in raw_tracks:
            fn_l = t["name"].lower()
            if any(k in fn_l for k in ("kick", "bdrum", "bd", "snare", "oh")):
                m = t["audio"].mean(axis=1)
                anchor_peaks.append(float(np.percentile(np.abs(m), 99.8)))
        kit_ref_pk = float(np.median(anchor_peaks)) if anchor_peaks else 0.1
        kit_base_g = float(np.clip((10.0 ** (-12.0 / 20.0)) / max(kit_ref_pk, 1e-5), 0.25, 6.0))

    for idx, t in enumerate(raw_tracks):
        arr = _pad_or_trim(t["audio"], max_len).astype(np.float64)
        mono = arr.mean(axis=1)
        fn_l = t["name"].lower()
        if bus_name == "drums":
            base_g = kit_base_g
            # Gentle downward bleed gate on tom mics (suppresses constant snare/cymbal room bleed between fills!)
            if ("tom" in fn_l or "floor" in fn_l) and "bot" not in fn_l:
                pk_t = float(np.max(np.abs(mono))) + 1e-9
                # Smooth 25ms RMS envelope gate: open fully on real tom hits (> -18 dB of tom peak), attenuate bleed -14 dB
                win = max(64, int(round(sr * 0.025)))
                env = np.sqrt(np.convolve(mono * mono, np.ones(win) / win, mode="same") + 1e-12)
                thr = pk_t * (10.0 ** (-20.0 / 20.0))
                gate = np.where(env >= thr, 1.0, np.maximum(0.20, (env / max(thr, 1e-9)) ** 2))
                arr = arr * gate[:, None]
        else:
            active = mono[np.abs(mono) > 10.0 ** (-48.0 / 20.0)]
            rms = float(np.sqrt(np.mean(active * active) + 1e-12)) if len(active) else 0.05
            target_rms = 10.0 ** (-18.0 / 20.0)
            base_g = float(np.clip(target_rms / max(rms, 1e-6), 0.05, 8.0))
        pan_norm, rel_db = _default_track_pan_and_trim(bus_name, t["name"], idx, n_t, all_names)
        g = base_g * float(10.0 ** (rel_db / 20.0))
        staged.append((t, arr, g, pan_norm, rel_db))

    # Automatic phase polarity guard on Bass (DI vs Amp) and Drums (Snare Top vs Snare Bottom, Kick In vs Kick Out)
    anchor_mono: Optional[np.ndarray] = None
    if bus_name == "bass" and n_t >= 2:
        di_candidates = [arr.mean(axis=1) for t, arr, *_ in staged if "di" in t["name"].lower()]
        anchor_mono = di_candidates[0] if di_candidates else staged[0][1].mean(axis=1)
    elif bus_name == "drums":
        sn_top = [arr.mean(axis=1) for t, arr, *_ in staged if "snare" in t["name"].lower() and "bot" not in t["name"].lower()]
        anchor_mono = sn_top[0] if sn_top else None

    for t, arr, g, pan_norm, rel_db in staged:
        pol_inv = False
        fn_l = t["name"].lower()
        if anchor_mono is not None:
            check_pair = (bus_name == "bass" and "amp" in fn_l) or (bus_name == "drums" and "snare" in fn_l and "bot" in fn_l)
            if check_pair:
                m = arr.mean(axis=1)
                n_chk = min(len(m), len(anchor_mono), sr * 30)
                corr = float(np.dot(anchor_mono[:n_chk], m[:n_chk]))
                if corr < 0.0:
                    pol_inv = True

        sign = -1.0 if pol_inv else 1.0
        ch = int(t["channels"])
        if ch == 2:
            # Preserve stereo image, lightly tilt if pan_norm != 0
            l_w = math.cos((pan_norm + 1.0) * math.pi / 4.0) * math.sqrt(2.0)
            r_w = math.sin((pan_norm + 1.0) * math.pi / 4.0) * math.sqrt(2.0)
            summed[:, 0] += arr[:, 0] * g * l_w * sign
            summed[:, 1] += arr[:, 1] * g * r_w * sign
        else:
            l_w = math.cos((pan_norm + 1.0) * math.pi / 4.0)
            r_w = math.sin((pan_norm + 1.0) * math.pi / 4.0)
            summed[:, 0] += arr[:, 0] * g * l_w * sign
            summed[:, 1] += arr[:, 0] * g * r_w * sign

        logic_pan = int(round(pan_norm * 63)) if pan_norm >= 0 else int(round(pan_norm * 64))
        layout.append(
            {
                "filename": t["name"],
                "channels": ch,
                "gain_db": round(20.0 * math.log10(max(g, 1e-6)), 2),
                "rel_trim_db": rel_db,
                "logic_pan": max(-64, min(63, logic_pan)),
                "polarity_inverted": pol_inv,
            }
        )

    return summed.astype(np.float32), layout


def calibrate_universal_template(
    *,
    song_dirs: list[Path],
    output_dir: Path,
    template_name: str = "Stellar Theory",
    bus_anchors: Optional[dict[str, tuple[str, float]]] = None,
    headroom_db: float = -6.0,
    max_eq_db: float = 4.0,
    use_tdr_nova: bool = True,
    comp_engine: str = "uad",
    warmth: str = "subtle",
    daw: str = "all",
    install_presets: bool = False,
    log_cb: Optional[Callable[[str], None]] = None,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """
    Calibrate a reusable multi-song Universal Template across `song_dirs`.
    Averages per-bus 1/3-octave spectral deltas in the frequency domain (with optional
    per-bus anchor weighting like `bass=Finally:3.0`), averages relative bus LUFS offsets
    and compression targets, and exports clean `Stellar Theory - <Bus>` DAW presets.
    """
    out_root = Path(output_dir)
    songs_out = out_root / "songs"
    nova_dir = out_root / "tdr_nova_presets"
    aupreset_dir = out_root / "logic_aupresets"
    vstpreset_dir = out_root / "vst3_presets"
    out_root.mkdir(parents=True, exist_ok=True)

    bus_anchors = bus_anchors or {}
    daw = (daw or "all").strip().lower()
    export_au = daw in ("logic", "all")
    export_vst3 = daw in ("vst3", "all")

    song_results: list[dict[str, Any]] = []
    # Collect per-bus observations across songs
    bus_obs: dict[str, list[dict[str, Any]]] = {}
    native_sr = 48000

    for idx, sdir in enumerate(song_dirs, start=1):
        sdir = Path(sdir)
        if check_cancelled:
            check_cancelled()
        if log_cb:
            log_cb(f"\n=== [{idx}/{len(song_dirs)}] Calibrating '{sdir.name}' ===")
        busses, sr, sess_name = load_pairs_from_musiversal_song(sdir)
        native_sr = sr
        per_song_out = songs_out / sdir.name
        res = run_calibration(
            busses=busses,
            sr=sr,
            output_dir=per_song_out,
            song_name=sdir.name,
            headroom_db=headroom_db,
            max_eq_db=max_eq_db,
            use_tdr_nova=use_tdr_nova,
            comp_engine=comp_engine,
            warmth=warmth,
            daw="logic",
            install_presets=False,  # Keep DAW preset folders clean; only install final Universal presets!
            log_cb=log_cb,
            check_cancelled=check_cancelled,
        )
        write_all_reports(res, per_song_out)
        song_results.append({"song_name": sdir.name, "session": sess_name, "result": res})

        for bname, binfo in res["busses"].items():
            # Compute anchor weight for this song on this bus
            w = 1.0
            if bname in bus_anchors:
                anchor_sub, anchor_w = bus_anchors[bname]
                if anchor_sub in sdir.name.lower():
                    w = float(anchor_w)
            bus_obs.setdefault(bname, []).append(
                {
                    "song_name": sdir.name,
                    "weight": w,
                    "spectral_delta_db": np.asarray(binfo["spectral_delta_db"], dtype=np.float64),
                    "relative_ref_lufs_db": float(binfo.get("relative_ref_lufs_db", 0.0)),
                    "comp": binfo["comp"],
                    "comp_engine_used": binfo.get("comp_engine_used", "bypassed"),
                    "uad_comp_settings": binfo.get("uad_comp_settings", {}),
                    "pultec_settings": binfo.get("pultec_settings", {}),
                    "tape_settings": binfo.get("tape_settings", {}),
                    "width": binfo["width"],
                    "processed_wav": binfo["processed_wav"],
                }
            )

    # Synthesize Universal per-bus parameters & presets (last chance to cancel: presets install below)
    if check_cancelled:
        check_cancelled()
    if log_cb:
        log_cb(f"\n=== Synthesizing Universal '{template_name}' Template across {len(song_results)} songs ===")

    universal_busses: dict[str, Any] = {}
    installed_files: list[str] = []

    def _export_universal_preset(
        plugin_key: str, preset_label: str, juce_state: Optional[bytes], vst_bytes: Optional[bytes]
    ) -> dict[str, Optional[str]]:
        meta = PLUGIN_AU_META[plugin_key]
        res_paths: dict[str, Optional[str]] = {"aupreset": None, "vstpreset": None}
        if export_au and juce_state:
            au_p = aupreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{preset_label}.aupreset"
            write_aupreset_from_juce_state(au_p, preset_label, plugin_key, juce_state)
            res_paths["aupreset"] = str(au_p)
            if install_presets:
                inst = install_aupreset_to_logic(au_p, plugin_key, subfolder=template_name)
                if inst:
                    installed_files.append(str(inst))
        if export_vst3 and vst_bytes:
            vp_p = vstpreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{preset_label}.vstpreset"
            write_vstpreset_file(vp_p, vst_bytes)
            res_paths["vstpreset"] = str(vp_p)
            if install_presets:
                inst = install_vstpreset_to_daw(vp_p, plugin_key, subfolder=template_name)
                if inst:
                    installed_files.append(str(inst))
        return res_paths

    for bname, obs_list in sorted(bus_obs.items()):
        weights = np.array([o["weight"] for o in obs_list], dtype=np.float64)
        w_norm = weights / float(np.sum(weights))

        # 1. Frequency-domain weighted average of 1/3-octave spectral deltas!
        delta_stack = np.vstack([o["spectral_delta_db"] for o in obs_list])
        avg_delta = np.sum(delta_stack * w_norm[:, None], axis=0)
        std_delta = np.std(delta_stack, axis=0) if len(obs_list) > 1 else np.zeros_like(avg_delta)

        # Fit ONE optimal 8-band Logic EQ & ONE optimal 4-band TDR Nova EQ directly to avg_delta!
        zero_spec = np.zeros_like(avg_delta)
        logic_eq_bands, err_before, err_after = fit_logic_channel_eq(
            zero_spec, avg_delta, sr=native_sr, bus_name=bname, max_eq_db=max_eq_db
        )
        tdr_eq_bands, _tdr_eb, _tdr_ea = fit_tdr_nova_eq(
            zero_spec, avg_delta, sr=native_sr, bus_name=bname, max_eq_db=max_eq_db
        )

        # 2. Weighted average relative bus LUFS offset (engineer's inter-bus balance!)
        avg_rel_lufs = float(np.sum(np.array([o["relative_ref_lufs_db"] for o in obs_list]) * w_norm))

        # 3. Aggregate bus compression behavior across songs
        enabled_weight = float(np.sum([o["weight"] for o in obs_list if o["comp"].get("enabled")])) / float(np.sum(weights))
        defaults = BUS_COMP_DEFAULTS.get(
            bname,
            {"attack_ms": 15.0, "release_ms": 100.0, "ratio": 2.5, "logic_model": "Studio VCA", "alt_plugin": "UAD API 2500"},
        )
        en_obs = [o for o in obs_list if o["comp"].get("enabled")]
        if en_obs and enabled_weight >= 0.35:
            ew = np.array([o["weight"] for o in en_obs], dtype=np.float64)
            ew /= float(np.sum(ew))
            avg_comp = {
                "enabled": True,
                "reason": f"Engaged on {len(en_obs)}/{len(obs_list)} calibration songs (weighted share {enabled_weight:.0%}).",
                "logic_model": defaults["logic_model"],
                "alt_plugin": defaults["alt_plugin"],
                "threshold_db": round(float(np.sum([o["comp"]["threshold_db"] * w for o, w in zip(en_obs, ew)])), 1),
                "ratio": float(defaults["ratio"]),
                "attack_ms": float(defaults["attack_ms"]),
                "release_ms": float(defaults["release_ms"]),
                "target_gr_db": round(float(np.sum([o["comp"]["target_gr_db"] * w for o, w in zip(en_obs, ew)])), 2),
                "makeup_db": round(float(np.sum([o["comp"]["makeup_db"] * w for o, w in zip(en_obs, ew)])), 1),
            }
        else:
            avg_comp = {
                "enabled": False,
                "reason": f"Bypassed on most songs ({len(en_obs)}/{len(obs_list)} needed bus comp).",
                "logic_model": defaults["logic_model"],
                "alt_plugin": defaults["alt_plugin"],
                "threshold_db": 0.0,
                "ratio": float(defaults["ratio"]),
                "attack_ms": float(defaults["attack_ms"]),
                "release_ms": float(defaults["release_ms"]),
                "target_gr_db": 0.0,
                "makeup_db": 0.0,
            }

        # 4. Aggregate stereo width & sub-120 Hz mono recommendation
        avg_side_db = float(np.sum([o["width"]["side_gain_db"] * w for o, w in zip(obs_list, w_norm)]))
        mono_sub = any(o["width"].get("mono_sub_120hz") for o in obs_list) or (bname == "bass")
        avg_width = {
            "enabled": abs(avg_side_db) >= 1.2,
            "side_gain_db": round(avg_side_db, 2),
            "side_multiplier": round(float(10.0 ** (avg_side_db / 20.0)), 3),
            "spread_pct": int(round(float(np.clip((10.0 ** (avg_side_db / 20.0)) * 100.0, 25.0, 160.0)))),
            "mono_sub_120hz": bool(mono_sub),
            "reverb_side_note": next((o["width"]["reverb_side_note"] for o in obs_list if o["width"].get("reverb_side_note")), ""),
        }

        preset_label = f"{template_name} - {bname.title()}"
        presets_exported: dict[str, Any] = {}

        # Export Universal TDR Nova preset (.xml + .aupreset + .vstpreset)
        nova_comp_arg = avg_comp if (comp_engine == "nova" and avg_comp["enabled"]) else None
        nova_plug, tdr_applied = build_tdr_nova_plugin(tdr_eq_bands, comp_cfg=nova_comp_arg, prefer_format="VST3")
        if nova_plug is not None:
            xml_path = nova_dir / f"{template_name.replace(' ', '_')}_{bname}_TDR_Nova.xml"
            write_tdr_nova_xml_preset(xml_path, tdr_applied)
            p_paths = _export_universal_preset("tdr_nova", preset_label, tdr_applied.get("juce_state"), tdr_applied.get("vstpreset_bytes"))
            presets_exported["tdr_nova"] = {"xml": str(xml_path), **p_paths}
            clean_tdr = {k: v for k, v in tdr_applied.items() if k not in ("live_xml", "juce_state", "vstpreset_bytes")}
        else:
            clean_tdr = {}

        # Export Universal Pultec EQP-1A & Oxide Tape (CCIR) presets when warmth is enabled
        pultec_clean: dict[str, Any] = {}
        tape_clean: dict[str, Any] = {}
        if warmth in ("subtle", "warm"):
            p_plug, p_meta, p_state = build_uad_pultec_plugin(bname, warmth=warmth)
            if p_plug is not None:
                p_paths = _export_universal_preset("uad_pultec_eqp1a", preset_label, p_state, p_meta.get("vstpreset_bytes"))
                presets_exported["pultec"] = p_paths
                pultec_clean = {k: v for k, v in p_meta.items() if k != "vstpreset_bytes"}

            t_plug, t_meta, t_state = build_uad_oxide_tape_plugin(bname, warmth=warmth)
            if t_plug is not None:
                t_paths = _export_universal_preset("uad_oxide_tape", preset_label, t_state, t_meta.get("vstpreset_bytes"))
                presets_exported["oxide_tape"] = t_paths
                tape_clean = {k: v for k, v in t_meta.items() if k != "vstpreset_bytes"}

        # Export Universal UAD Compressor preset if active for this bus (calibrated on the highest-weight song's audio!)
        uad_comp_clean: dict[str, Any] = {}
        if comp_engine == "uad" and avg_comp["enabled"]:
            rep_obs = max(en_obs, key=lambda o: o["weight"])
            rep_audio, rep_sr = sf.read(rep_obs["processed_wav"], dtype="float32", always_2d=True)
            # Normalize representative audio to nominal -20 LUFS for template-accurate threshold placement
            rep_m = analyze_bus(rep_audio, rep_sr)
            if rep_m.lufs > -65.0:
                rep_audio = (rep_audio * float(10.0 ** ((-20.0 - rep_m.lufs) / 20.0))).astype(np.float32)
            u_plug, u_meta, u_state = build_uad_compressor_plugin(bname, avg_comp, rep_audio, rep_sr)
            if u_plug is not None and u_meta.get("plugin_key"):
                u_paths = _export_universal_preset(u_meta["plugin_key"], preset_label, u_state, u_meta.get("vstpreset_bytes"))
                presets_exported["uad_comp"] = u_paths
                uad_comp_clean = {k: v for k, v in u_meta.items() if k != "vstpreset_bytes"}

        anchor_note = ""
        if bname in bus_anchors:
            a_sub, a_w = bus_anchors[bname]
            matched_names = [o["song_name"] for o in obs_list if a_sub in o["song_name"].lower()]
            if matched_names:
                anchor_note = f"Anchored {a_w:.1f}x on {', '.join(matched_names)}"

        universal_busses[bname] = {
            "bus_name": bname,
            "song_count": len(obs_list),
            "songs_included": [o["song_name"] for o in obs_list],
            "anchor_note": anchor_note,
            "relative_ref_lufs_db": round(avg_rel_lufs, 2),
            "avg_spectral_delta_db": [round(float(v), 2) for v in avg_delta],
            "std_spectral_delta_db": [round(float(v), 2) for v in std_delta],
            "spectral_fit_err_before_db": err_before,
            "spectral_fit_err_after_db": err_after,
            "tdr_eq_bands": tdr_eq_bands,
            "logic_eq_bands": logic_eq_bands,
            "tdr_nova_settings": clean_tdr,
            "pultec_settings": pultec_clean,
            "tape_settings": tape_clean,
            "comp": avg_comp,
            "uad_comp_settings": uad_comp_clean,
            "width": avg_width,
            "presets": presets_exported,
        }
        if log_cb:
            anchor_tag = f" [{anchor_note}]" if anchor_note else ""
            log_cb(
                f"  [UNIVERSAL {bname.upper()}] {len(obs_list)} song(s){anchor_tag} | "
                f"Rel LUFS {avg_rel_lufs:+.1f} dB | Fit Err {err_before} -> {err_after} dB | "
                f"Comp: {'ON (' + uad_comp_clean.get('plugin_name', comp_engine) + ')' if avg_comp['enabled'] else 'Bypassed'}"
            )

    template_obj = {
        "template_name": template_name,
        "sample_rate": native_sr,
        "headroom_target_db": headroom_db,
        "max_eq_db": max_eq_db,
        "comp_engine": comp_engine,
        "warmth": warmth,
        "daw": daw,
        "songs": [s["song_name"] for s in song_results],
        "bus_anchors": {k: {"song": v[0], "weight": v[1]} for k, v in bus_anchors.items()},
        "installed_presets": installed_files,
        "busses": universal_busses,
    }

    tpl_json = out_root / "universal_template.json"
    tpl_md = out_root / "universal_template_blueprint.md"
    tpl_json.write_text(
        json.dumps(template_obj, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o)),
        encoding="utf-8",
    )
    tpl_md.write_text(_build_universal_blueprint_md(template_obj), encoding="utf-8")
    template_obj["template_json_path"] = str(tpl_json)
    template_obj["template_blueprint_md"] = str(tpl_md)
    return template_obj


_DEFAULT_STACK_SUBTRACKS: dict[str, list[tuple[str, str, str, str]]] = {
    "bass": [
        ("Bass DI", "Mono", "C (0), 0.0 dB", "None (keep clean; optionally `Utility > Gain` at `0.0 dB` for trim)"),
        ("Bass Amp", "Mono", "C (0), -1.5 dB", "`Slot 1: Utility > Gain` (toggle **Phase Invert** while soloing Bass DI + Amp and keep whichever sounds fuller/deeper!)"),
    ],
    "drums": [
        ("Kick In", "Mono", "C (0), +3.0 dB", "None (kit-linked baseline)"),
        ("Kick Out", "Mono", "C (0), +1.5 dB", "`Slot 1: Utility > Gain` (check Phase Invert against Kick In; keep fuller low end)"),
        ("Snare Top", "Mono", "C (0), -2.5 dB", "None (nudge ±1–2 dB to taste per song)"),
        ("Snare Bottom", "Mono", "C (0), -10.0 dB", "`Slot 1: Utility > Gain` (**Phase Invert: ON** — flips 180° relative to Snare Top)"),
        ("Hi-Hat", "Mono", "L20, -6.5 dB", "None (optional `Channel EQ` 200 Hz High-Pass if snare bleed is heavy)"),
        ("Rack Tom", "Mono", "L16, -2.0 dB", "`Slot 1: Dynamics > Noise Gate` (Threshold ~`-28 dB`, Reduction `-14 dB`, Release `150 ms` — stops snare bleed between fills)"),
        ("Floor Tom", "Mono", "R26, -2.0 dB", "`Slot 1: Dynamics > Noise Gate` (Threshold ~`-28 dB`, Reduction `-14 dB`, Release `180 ms` — stops snare bleed between fills)"),
        ("OH Left", "Mono", "L46, -1.5 dB", "None"),
        ("OH Right", "Mono", "R45, -1.5 dB", "None"),
    ],
    "guitar": [
        ("Guitar Amp L (or Main)", "Mono/Stereo", "L32 (or C if 1 track), 0.0 dB", "None"),
        ("Guitar Amp R (or Layer 2)", "Mono/Stereo", "R32, 0.0 dB", "None"),
        ("Guitar Dry DI *(if present)*", "Mono", "Muted", "Keep **Muted** if mic'd amp tracks are already present (reserve for re-amping)"),
    ],
    "keys": [
        ("Keys 1 (Rhodes / Piano)", "Stereo", "C (or L18 if 2 tracks), 0.0 dB", "None"),
        ("Keys 2 (Lead / Pad / Organ)", "Stereo", "R18, 0.0 dB", "None"),
    ],
    "sax": [
        ("Alto / Tenor Sax", "Mono/Stereo", "C (0), 0.0 dB", "None"),
    ],
    "strings": [
        ("Strings (Violin / Viola / Cello)", "Mono/Stereo", "Spread L25–R25, 0.0 dB", "None"),
    ],
    "percussion": [
        ("Percussion (Shaker / Tamb / Conga)", "Mono/Stereo", "L25–R25, 0.0 dB", "None"),
    ],
}


def _build_universal_blueprint_md(tpl: dict[str, Any]) -> str:
    name = tpl["template_name"]
    songs_str = ", ".join(f"`{s}`" for s in tpl["songs"])
    stock_daw_key = str(tpl.get("stock_daw") or "logic").strip().lower()
    stock_map = STOCK_DAW_PLUGINS.get(stock_daw_key, STOCK_DAW_PLUGINS["logic"])
    daw_display = stock_map["name"]
    eq_engine = str(tpl.get("eq_engine") or "tdr_nova").strip().lower()
    use_stock_eq = eq_engine == "stock_daw"
    comp_eng = str(tpl.get("comp_engine") or "uad").strip().lower()
    custom_notes = tpl.get("blueprint_plugin_notes") or {}
    eq_display = custom_notes.get("eq") or (stock_map["eq"] if use_stock_eq else "TDR Nova")
    reverb_display = custom_notes.get("reverb") or stock_map["reverb"]

    lines = [
        f"# {name} — Universal Multi-Song {daw_display} & Multi-DAW Mix Template",
        "",
        f"- **Calibrated From ({len(tpl['songs'])} songs):** {songs_str}",
        f"- **Target DAW / Stock Fallback:** `{daw_display}`",
        f"- **Plugin Chain Style:** `{eq_display}` + `{comp_eng.upper()}` compression + `{tpl['warmth']}` analog warmth",
        f"- **Target Master Headroom:** `{tpl['headroom_target_db']} dBFS` True Peak (zero master limiter on rough mix)",
        "",
        f"## Quick Setup Checklist ({daw_display})",
        f"1. Create a blank {daw_display} project with one **Bus / Summing Track Stack** per instrument (`Bass`, `Drums`, `Guitar`, `Keys`, `Sax`, plus optional `Strings` / `Percussion`).",
        "2. Add the sub-tracks listed under each stack with their starting pan & fader trims (check phase invert on `Bass Amp` / `Snare Bottom`, and add a gentle Noise Gate on `Rack Tom` / `Floor Tom`).",
        f"3. On each bus track, insert the plugins in the **exact top-to-bottom slot order** shown below"
        + (f" and load **`{name} → {name} - <Bus>`** from the preset menu (or dial the stock settings listed below)." if not use_stock_eq else " using the stock DAW EQ & compressor values listed below (zero 3rd-party plugins required!)."),
        f"4. Create **1 Stereo Aux** (`Bus 10: Room / Plate` using `{reverb_display}`) and **Master Bus** metering (`{stock_map['meter']}`).",
        f"5. Save as your reusable **`{name}`** template!",
        "",
        "## At-a-Glance Bus Overview & Relative House Balance",
        "| Bus / Track Stack | Relative Bus Level | Bus Insert Order (Top → Bottom) | Preset / Target |",
        "|---|---|---|---|",
    ]
    for bname, b in tpl["busses"].items():
        chain = []
        if b.get("pultec_settings"):
            chain.append(f"1. `{custom_notes.get('color_eq') or 'UADx Pultec EQP-1A'}`")
        if b.get("tape_settings"):
            chain.append(f"{len(chain)+1}. `{custom_notes.get('saturation') or 'UADx Oxide Tape'}`")
        chain.append(f"{len(chain)+1}. `{eq_display}`")
        if b["comp"].get("enabled"):
            uc = b.get("uad_comp_settings") or {}
            if comp_eng == "clean":
                cname = custom_notes.get("comp") or (stock_map["comp_drums"] if bname == "drums" else stock_map["comp_melodic"])
            elif comp_eng == "nova":
                cname = "TDR Nova (W-Band)"
            else:
                cname = uc.get("plugin_name") or custom_notes.get("comp") or (stock_map["comp_drums"] if bname == "drums" else stock_map["comp_melodic"])
            chain.append(f"{len(chain)+1}. `{cname}`")
        preset_col = f"`{name} → {name} - {bname.title()}`" if not use_stock_eq else f"Stock `{daw_display}` (dial table below)"
        lines.append(
            f"| **{bname.title()}** | `{b['relative_ref_lufs_db']:+.1f} dB` | {' → '.join(chain)} | {preset_col} |"
        )

    for bname, b in tpl["busses"].items():
        preset_label = f"{name} - {bname.title()}"
        lines += ["", "---", f"## {bname.title()} Summing Track Stack"]
        if b.get("anchor_note"):
            lines.append(f"- **Tone Anchor:** `{b['anchor_note']}`")
        lines.append(f"- **Target Bus Balance:** `{b['relative_ref_lufs_db']:+.1f} dB` relative to loudest bus (Bass = `0.0 dB`)")

        # Part A: Sub-tracks inside this Summing Track Stack
        subtracks = _DEFAULT_STACK_SUBTRACKS.get(bname, [(f"{bname.title()} Track", "Mono/Stereo", "C (0) | 0.0 dB", "None")])
        lines += [
            "",
            f"### A. Individual Sub-Tracks Inside `{bname.title()}` Stack",
            "| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |",
            "|---|---|---|---|",
        ]
        for tr_name, tr_fmt, tr_pan, tr_plugs in subtracks:
            lines.append(f"| **{tr_name}** | {tr_fmt} | `{tr_pan}` | {tr_plugs} |")

        # Part B: Summing Track Stack Bus Inserts (exact top-to-bottom slot order)
        lines += [
            "",
            f"### B. `{bname.title()}` Stack Bus Inserts (Exact Top → Bottom Order)",
            "| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |",
            "|---|---|---|---|",
        ]
        slot_num = 1
        if b.get("pultec_settings"):
            p = b["pultec_settings"]
            lines.append(
                f"| **Slot {slot_num}** | `Audio Units > Universal Audio (UADx) > UADx Pultec EQP-1A EQ` | `{name} → {preset_label}` | "
                f"Low `{p['low_freq']}` Boost `{p['lf_boost']}` / Atten `{p['lf_atten']}`, High `{p['high_freq']}` Boost `{p['hf_boost']}` (BW `{p['hf_q']}`) |"
            )
            slot_num += 1
        if b.get("tape_settings"):
            t = b["tape_settings"]
            lines.append(
                f"| **Slot {slot_num}** | `Audio Units > Universal Audio (UADx) > UADx Oxide Tape Recorder` | `{name} → {preset_label}` | "
                f"`{t['ips']}` / `{t['emphasis_eq']}` / `Repro`, Input `{t['input_level']}`, Output `{t['output_level']}` |"
            )
            slot_num += 1

        tdr = b.get("tdr_nova_settings") or {}
        tdr_parts = []
        if tdr.get("hp"):
            tdr_parts.append(f"HPF `{tdr['hp']['freq_hz']} Hz`")
        for tb in tdr.get("bands", []):
            tdr_parts.append(f"B{tb['slot']} `{tb['freq_hz']} Hz` (`{tb['gain_db']:+.1f} dB`)")
        if tdr.get("lp"):
            tdr_parts.append(f"LPF `{tdr['lp']['freq_hz']} Hz`")
        tdr_summary = ", ".join(tdr_parts) if tdr_parts else "Flat"
        if use_stock_eq:
            lines.append(
                f"| **Slot {slot_num}** | `{eq_display}` *(Stock {daw_display})* | Dial 4-band table below | {tdr_summary} |"
            )
        else:
            lines.append(
                f"| **Slot {slot_num}** | `Audio Units / VST3 > Tokyo Dawn Labs > TDR Nova` | `{name} → {preset_label}` | {tdr_summary} |"
            )
        slot_num += 1

        if b["comp"].get("enabled"):
            uc = b.get("uad_comp_settings") or {}
            if comp_eng == "clean":
                cname = custom_notes.get("comp") or (stock_map["comp_drums"] if bname == "drums" else stock_map["comp_melodic"])
                c_chk = f"Thr `{b['comp']['threshold_db']} dB`, Ratio `{b['comp']['ratio']}:1`, Atk `{b['comp']['attack_ms']} ms`, Rel `{b['comp']['release_ms']} ms`, Makeup `{b['comp']['makeup_db']:+.1f} dB`"
                lines.append(f"| **Slot {slot_num}** | `{cname}` *(Stock {daw_display})* | Dial settings at right | {c_chk} |")
            elif comp_eng == "nova":
                c_chk = f"W-Band ON: Thr `{b['comp']['threshold_db']} dB`, Ratio `{b['comp']['ratio']}:1`, Atk `{b['comp']['attack_ms']} ms`, Rel `{b['comp']['release_ms']} ms`"
                lines.append(f"| **Slot {slot_num}** | *(Built into TDR Nova W-Band above)* | `{name} → {preset_label}` | {c_chk} |")
            else:
                cname = uc.get("plugin_name", stock_map["comp_drums"] if bname == "drums" else stock_map["comp_melodic"])
                if uc.get("plugin_key") == "uad_api_2500":
                    c_chk = (
                        f"Thr `{uc['threshold']}`, Ratio `{uc['ratio']}`, Atk `{uc['attack']}`, Rel `{uc['release']}`, "
                        f"Thrust `{uc['thrust']}`, `{uc['type']}`, Gain `{uc['gain']}` (~`{uc.get('measured_gr_db', b['comp']['target_gr_db'])} dB` GR)"
                    )
                elif uc.get("plugin_key") == "uad_la2a_silver":
                    c_chk = f"Mode `{uc.get('mode', 'Comp')}`, Peak Reduct `{uc.get('peak_reduct')}`, Gain `{uc.get('gain')}` (~`{uc.get('measured_gr_db', b['comp']['target_gr_db'])} dB` GR)"
                else:
                    c_chk = f"Thr `{b['comp']['threshold_db']} dB`, Ratio `{b['comp']['ratio']}:1`, Atk `{b['comp']['attack_ms']} ms`, Rel `{b['comp']['release_ms']} ms`"
                lines.append(
                    f"| **Slot {slot_num}** | `Universal Audio (UADx) > {cname}` | `{name} → {preset_label}` | {c_chk} |"
                )
            slot_num += 1

        # Optional Bus 10 Reverb Send guidance
        send_hint = {
            "drums": "`Bus 10 (Plate/Room)` Send at `-20 dB` (raise to `-14 dB` for a bigger room; mute for tight old-school)",
            "guitar": "`Bus 10 (Plate/Room)` Send at `-22 dB`",
            "sax": "`Bus 10 (Plate/Room)` Send at `-18 dB`",
            "strings": "`Bus 10 (Plate/Room)` Send at `-16 dB`",
            "bass": "No reverb send (keep dry & tight)",
            "keys": "Optional light `Bus 10` Send at `-26 dB` (if keys sound dry)",
        }.get(bname, "Optional light `Bus 10` Send to taste")
        lines.append(f"- **Aux Send:** {send_hint}")

        if tdr.get("bands") or tdr.get("hp") or tdr.get("lp"):
            lines += ["", f"#### Reference: `{preset_label}` TDR Nova Bands (Auto-Loaded by Preset)", "| Slot | Type | Freq (Hz) | Gain (dB) | Q |", "|---|---|---|---|---|"]
            if tdr.get("hp"):
                lines.append(f"| HPF | High-Pass ({tdr['hp']['slope']} dB/oct) | {tdr['hp']['freq_hz']} Hz | — | — |")
            for tb in tdr.get("bands", []):
                lines.append(f"| Band {tb['slot']} | {tb['tdr_shape']} | {tb['freq_hz']} Hz | {tb['gain_db']:+.2f} dB | {tb['q']:.2f} |")
            if tdr.get("lp"):
                lines.append(f"| LPF | Low-Pass (12 dB/oct) | {tdr['lp']['freq_hz']} Hz | — | — |")

    lines += [
        "",
        "---",
        "## Aux Reverb Return (`Bus 10: Stereo Plate / Room`)",
        "Use ONE shared stereo reverb return so a single fader shifts your rough mix from **tight old-school** to **full & big**:",
        "| Slot | Plugin to Insert | Recommended Starting Settings |",
        "|---|---|---|",
        "| **Slot 1** | `Audio Units > Universal Audio (UADx) > UADx Pure Plate Reverb` *(or `Arturia Rev PLATE-140` / Logic `ChromaVerb`)* | **100% Wet**, Decay `1.4–1.8 s`, Pre-Delay `20–30 ms`, Bass `-2 dB` |",
        "| **Slot 2** | `EQ > Channel EQ` (Logic Stock) | **Low Cut (HPF) @ `250 Hz`** (12 dB/oct) + **High Cut (LPF) @ `8 kHz`** so reverb never muddies bass or fizzles cymbals |",
        "",
        "---",
        "## Stereo Out (Master Bus — Rough Mix Headroom)",
        "Keep the Stereo Out **clean with NO limiter** so mastering has full transient headroom:",
        "| Slot | Plugin to Insert | Purpose |",
        "|---|---|---|",
        "| **Slot 1** | `Utility > Gain` *(optional)* | Leave at `0.0 dB` (use only to trim overall mix peaks so loudest section hits **`-6.0 dBFS` True Peak**) |",
        "| **Slot 2** | `Audio Units > Goodhertz > Ghz Loudness 3` *(or Logic `Metering > Loudness Meter`)* | Metering only — check True Peak sits near **`-6.0 dBTP`** and Integrated LUFS sits around `-22` to `-18 LUFS` |",
    ]
    return "\n".join(lines) + "\n"


def apply_universal_template(
    *,
    template_path: Path,
    busses: dict[str, dict[str, Any]],
    sr: int,
    output_dir: Path,
    song_name: str = "NewSong",
    headroom_db: float = -6.0,
    ab_target_lufs: float = -14.0,
    compare_against_ref: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """
    BLIND APPLY: Apply a saved `universal_template.json` to raw multitracks WITHOUT peeking
    at any engineer reference stems during mixing!
    If `busses` also contains `ref_audio` and `compare_against_ref=True`, exports
    loudness-matched A/B WAVs *strictly after* blind rendering so you can evaluate real-world generalization.
    """
    tpl = json.loads(Path(template_path).read_text(encoding="utf-8"))
    out_root = Path(output_dir)
    busses_dir = out_root / "blind_busses"
    ab_dir = out_root / "ab_test"
    busses_dir.mkdir(parents=True, exist_ok=True)
    ab_dir.mkdir(parents=True, exist_ok=True)

    warmth = tpl.get("warmth", "subtle")
    comp_engine = tpl.get("comp_engine", "uad")
    use_tdr_nova = str(tpl.get("eq_engine") or "tdr_nova").strip().lower() != "stock_daw"
    tpl_busses = tpl.get("busses", {})

    nominal_anchor_lufs = -20.0
    processed_map: dict[str, np.ndarray] = {}
    bus_summaries: dict[str, Any] = {}
    max_len = 0

    for bname, binfo in sorted(busses.items()):
        if check_cancelled:
            check_cancelled()
        # Match template bus (fall back gracefully to 'guitar' or 'sax' for unfamiliar melodic busses)
        tb = tpl_busses.get(bname)
        if tb is None:
            if bname in ("horns", "lead", "flutes") and "sax" in tpl_busses:
                tb = tpl_busses["sax"]
            elif "keys" in tpl_busses:
                tb = tpl_busses["keys"]
            else:
                tb = next(iter(tpl_busses.values()))

        # 1. Blindly gain-stage & sum raw tracks (zero peeking at reference!)
        raw_bus, track_layout = _blind_sum_bus(binfo["raw_tracks"], bname, sr)
        raw_m = analyze_bus(raw_bus, sr)
        desired_lufs = nominal_anchor_lufs + float(tb.get("relative_ref_lufs_db", -2.0))
        trim_db = float(np.clip(desired_lufs - raw_m.lufs, -24.0, 24.0)) if raw_m.lufs > -65.0 else 0.0

        # 2. Apply template pre-EQ warmth (Pultec + CCIR Oxide Tape) if active for this bus
        bus_audio = raw_bus
        if warmth in ("subtle", "warm") and tb.get("pultec_settings"):
            p_plug, _, _ = build_uad_pultec_plugin(bname, warmth=warmth)
            if p_plug is not None:
                bus_audio = pb.Pedalboard([p_plug])(np.ascontiguousarray(bus_audio, dtype=np.float32), sr)
        if warmth in ("subtle", "warm") and tb.get("tape_settings"):
            t_plug, _, _ = build_uad_oxide_tape_plugin(bname, warmth=warmth)
            if t_plug is not None:
                trimmed = bus_audio * float(10.0 ** (trim_db / 20.0))
                taped = pb.Pedalboard([t_plug])(np.ascontiguousarray(trimmed, dtype=np.float32), sr)
                bus_audio = (taped * float(10.0 ** (-trim_db / 20.0))).astype(np.float32)

        # 3. Apply universal TDR Nova EQ + universal Bus Compression + Stereo Width
        processed, dsp_info = process_bus_audio(
            bus_audio,
            sr=sr,
            trim_db=trim_db,
            eq_bands=tb.get("tdr_eq_bands") or tb.get("logic_eq_bands", []),
            comp_cfg=tb.get("comp", {"enabled": False}),
            width_cfg=tb.get("width", {"enabled": False, "mono_sub_120hz": False}),
            use_tdr_nova=use_tdr_nova,
            comp_engine=comp_engine,
            bus_name=bname,
        )

        # 4. Align processed bus to the template's learned relative LUFS balance
        pm = analyze_bus(processed, sr)
        if pm.lufs > -65.0:
            fine_trim = float(np.clip(desired_lufs - pm.lufs, -12.0, 12.0))
            processed = (processed * float(10.0 ** (fine_trim / 20.0))).astype(np.float32)

        max_len = max(max_len, processed.shape[0])
        processed_map[bname] = processed
        bus_summaries[bname] = {
            "template_bus_used": tb["bus_name"],
            "track_layout": track_layout,
            "target_rel_lufs_db": tb.get("relative_ref_lufs_db", 0.0),
            "comp_engine_used": dsp_info.get("comp_engine_used", "bypassed"),
        }
        if log_cb:
            log_cb(
                f"  [BLIND {bname.upper()}] {len(track_layout)} tracks -> target {desired_lufs:.1f} LUFS "
                f"(template={tb['bus_name']}, comp={dsp_info.get('comp_engine_used', 'bypassed')})"
            )

    if check_cancelled:
        check_cancelled()
    # 5. Sum all blind busses and scale uniformly to exact -6.0 dBTP headroom
    blind_sum = np.zeros((max_len, 2), dtype=np.float64)
    for bname, arr in processed_map.items():
        blind_sum += _pad_or_trim(arr, max_len).astype(np.float64)
    tp = _measure_true_peak_dbtp(blind_sum.astype(np.float32))
    m_trim_db = float(headroom_db - tp) if tp > -60.0 else 0.0
    m_trim_lin = float(10.0 ** (m_trim_db / 20.0))
    blind_mix = (blind_sum * m_trim_lin).astype(np.float32)

    for bname, arr in processed_map.items():
        sf.write(str(busses_dir / f"{bname}.wav"), (_pad_or_trim(arr, max_len) * m_trim_lin).astype(np.float32), sr, subtype="PCM_24")

    blind_wav = out_root / "blind_rough_mix.wav"
    sf.write(str(blind_wav), blind_mix, sr, subtype="PCM_24")
    blind_ab_wav = ab_dir / "blind_rough_mix_lufs_matched.wav"
    sf.write(str(blind_ab_wav), _level_match_to_lufs(blind_mix, sr, target_lufs=ab_target_lufs), sr, subtype="PCM_24")

    # Optional post-hoc A/B reference render (only AFTER blind mix is completely finished!)
    ref_ab_wav_str: Optional[str] = None
    ref_sum_metrics: Optional[dict[str, Any]] = None
    if compare_against_ref and all(b.get("ref_audio") is not None for b in busses.values()):
        ref_len = max(max_len, *(b["ref_audio"].shape[0] for b in busses.values()))
        ref_sum = np.zeros((ref_len, 2), dtype=np.float64)
        for b in busses.values():
            ref_sum += _pad_or_trim(b["ref_audio"], ref_len).astype(np.float64)
        ref_ab_wav = ab_dir / "ref_sum_lufs_matched.wav"
        sf.write(str(ref_ab_wav), _level_match_to_lufs(ref_sum.astype(np.float32), sr, target_lufs=ab_target_lufs), sr, subtype="PCM_24")
        ref_ab_wav_str = str(ref_ab_wav)
        ref_m = analyze_bus(ref_sum.astype(np.float32), sr)
        ref_sum_metrics = {"lufs": ref_m.lufs, "true_peak_dbtp": ref_m.true_peak_dbtp, "crest_factor_db": ref_m.crest_factor_db}

    bm = analyze_bus(blind_mix, sr)
    if log_cb:
        log_cb(
            f"[BLIND SUM] {song_name}: {bm.lufs} LUFS | True Peak {bm.true_peak_dbtp} dBTP | Crest {bm.crest_factor_db} dB"
        )

    out_report = {
        "song_name": song_name,
        "template_used": str(template_path),
        "sample_rate": sr,
        "blind_mix_metrics": {"lufs": bm.lufs, "true_peak_dbtp": bm.true_peak_dbtp, "crest_factor_db": bm.crest_factor_db},
        "ref_sum_metrics": ref_sum_metrics,
        "outputs": {
            "blind_rough_mix_wav": str(blind_wav),
            "ab_blind_wav": str(blind_ab_wav),
            "ab_ref_wav": ref_ab_wav_str,
        },
        "busses": bus_summaries,
    }
    (out_root / "blind_apply_report.json").write_text(json.dumps(out_report, indent=2), encoding="utf-8")
    return out_report


# ── Interactive Template Tuning (Sliders -> JSON + Live DAW Presets) ─────────


def get_factory_template_path() -> Path:
    """Return path to the bundled portable factory default live-band template."""
    return Path(__file__).resolve().parent / "defaults" / "default_live_band_template.json"


def get_factory_blueprint_path() -> Path:
    """Return path to the bundled portable factory default Logic/DAW blueprint."""
    return Path(__file__).resolve().parent / "defaults" / "default_template_blueprint.md"


def extract_template_sliders(tpl: dict[str, Any]) -> dict[str, Any]:
    """
    Convert a saved template JSON into clean, intuitive per-bus slider controls:
      - relative_ref_lufs_db (-12 .. +3 dB)
      - low_db / mid_db / presence_db / high_db (-6 .. +6 dB) with each band's Hz label
      - comp_gr_db (0.0 = off .. 4.0 dB target gain reduction)
      - use_pultec / use_tape toggles
    """
    bus_order = ["bass", "drums", "guitar", "keys", "sax", "strings", "percussion"]
    busses_dict = tpl.get("busses") or {}
    ordered_keys = [k for k in bus_order if k in busses_dict] + [k for k in sorted(busses_dict) if k not in bus_order]

    sliders: list[dict[str, Any]] = []
    for bname in ordered_keys:
        b = busses_dict[bname]
        tdr_bands = b.get("tdr_eq_bands") or []
        tonal = [eb for eb in tdr_bands if eb.get("type") in ("low_shelf", "bell", "high_shelf")]
        # Pad defensively if fewer than 4 tonal bands exist
        defaults_f = [120.0, 400.0, 1800.0, 5500.0]
        band_vals = []
        for i in range(4):
            if i < len(tonal):
                band_vals.append((float(tonal[i].get("freq_hz", defaults_f[i])), float(tonal[i].get("gain_db", 0.0))))
            else:
                band_vals.append((defaults_f[i], 0.0))

        comp = b.get("comp") or {}
        comp_gr = float(comp.get("target_gr_db", 0.0)) if comp.get("enabled") else 0.0
        sliders.append(
            {
                "bus_name": bname,
                "label": bname.title(),
                "relative_ref_lufs_db": round(float(b.get("relative_ref_lufs_db", 0.0)), 1),
                "low_hz": round(band_vals[0][0], 0),
                "low_db": round(band_vals[0][1], 1),
                "mid_hz": round(band_vals[1][0], 0),
                "mid_db": round(band_vals[1][1], 1),
                "presence_hz": round(band_vals[2][0], 0),
                "presence_db": round(band_vals[2][1], 1),
                "high_hz": round(band_vals[3][0], 0),
                "high_db": round(band_vals[3][1], 1),
                "comp_gr_db": round(comp_gr, 1),
                "use_pultec": bool(b.get("pultec_settings")),
                "can_pultec": bname in ("bass", "drums"),
                "use_tape": bool(b.get("tape_settings")),
            }
        )

    return {
        "template_name": tpl.get("template_name", "Stellar Theory Custom"),
        "comp_engine": tpl.get("comp_engine", "uad"),
        "warmth": tpl.get("warmth", "subtle"),
        "headroom_target_db": float(tpl.get("headroom_target_db", -6.0)),
        "busses": sliders,
    }


def _make_calibration_noise(sr: int = 48000, dur: float = 3.0) -> np.ndarray:
    """Deterministic -20 LUFS rhythmic pink-like test signal for fast offline UAD comp GR calibration."""
    rng = np.random.default_rng(7)
    n = int(sr * dur)
    w = rng.standard_normal(n).astype(np.float64)
    # 1/f spectral tilt + rhythmic amplitude pulses mimicking live band dynamics
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    spec = np.fft.rfft(w) / np.maximum(np.sqrt(freqs + 20.0), 1.0)
    pink = np.fft.irfft(spec, n=n)
    t = np.arange(n, dtype=np.float64) / sr
    env = 0.35 + 0.65 * (np.abs(np.sin(2.0 * np.pi * 1.8 * t)) ** 2.5)
    sig = pink * env
    rms = float(np.sqrt(np.mean(sig ** 2) + 1e-12))
    sig = sig * (10.0 ** (-20.0 / 20.0) / rms)
    return np.column_stack([sig, sig]).astype(np.float32)


def save_tuned_template(
    *,
    base_template_path: Path,
    slider_updates: dict[str, Any],
    save_json_path: Path,
    export_presets: bool = False,
    daw: str = "all",
    install_presets: bool = False,
) -> dict[str, Any]:
    """
    Apply interactive UI slider modifications to a template JSON, save the updated template
    and refreshed Markdown blueprint, and optionally regenerate & install Logic/VST3 presets!
    """
    tpl = json.loads(Path(base_template_path).read_text(encoding="utf-8"))
    template_name = str(slider_updates.get("template_name") or tpl.get("template_name") or "Stellar Theory Custom").strip()
    tpl["template_name"] = template_name
    tpl["eq_engine"] = str(slider_updates.get("eq_engine") or tpl.get("eq_engine") or "tdr_nova").strip().lower()
    tpl["comp_engine"] = str(slider_updates.get("comp_engine") or tpl.get("comp_engine") or "uad").strip().lower()
    tpl["warmth"] = str(slider_updates.get("warmth") or tpl.get("warmth") or "subtle").strip().lower()
    tpl["stock_daw"] = str(slider_updates.get("stock_daw") or tpl.get("stock_daw") or "logic").strip().lower()
    if isinstance(slider_updates.get("blueprint_plugin_notes"), dict):
        tpl["blueprint_plugin_notes"] = slider_updates["blueprint_plugin_notes"]
    tpl["headroom_target_db"] = float(slider_updates.get("headroom_target_db", tpl.get("headroom_target_db", -6.0)))
    tpl["daw"] = (daw or "all").strip().lower()

    sr = int(tpl.get("sample_rate", 48000))
    save_json = Path(save_json_path).expanduser()
    out_dir = save_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    nova_dir = out_dir / "tdr_nova_presets"
    aupreset_dir = out_dir / "logic_aupresets"
    vstpreset_dir = out_dir / "vst3_presets"
    export_au = tpl["daw"] in ("logic", "all")
    export_vst3 = tpl["daw"] in ("vst3", "all")

    updates_by_bus = {str(item["bus_name"]).lower(): item for item in (slider_updates.get("busses") or [])}
    installed_files: list[str] = []
    exported_count = 0
    cal_noise = _make_calibration_noise(sr=sr) if (export_presets and tpl["comp_engine"] == "uad") else None

    def _write_and_install(plugin_key: str, label: str, juce_state: Optional[bytes], vst_bytes: Optional[bytes]) -> dict[str, Optional[str]]:
        nonlocal exported_count
        meta = PLUGIN_AU_META[plugin_key]
        paths: dict[str, Optional[str]] = {"aupreset": None, "vstpreset": None}
        if export_au and juce_state:
            au_p = aupreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{label}.aupreset"
            write_aupreset_from_juce_state(au_p, label, plugin_key, juce_state)
            paths["aupreset"] = str(au_p)
            exported_count += 1
            if install_presets:
                inst = install_aupreset_to_logic(au_p, plugin_key, subfolder=template_name)
                if inst:
                    installed_files.append(str(inst))
        if export_vst3 and vst_bytes:
            vp_p = vstpreset_dir / meta["vendor_dir"] / meta["plugin_dir"] / f"{label}.vstpreset"
            write_vstpreset_file(vp_p, vst_bytes)
            paths["vstpreset"] = str(vp_p)
            exported_count += 1
            if install_presets:
                inst = install_vstpreset_to_daw(vp_p, plugin_key, subfolder=template_name)
                if inst:
                    installed_files.append(str(inst))
        return paths

    for bname, b in (tpl.get("busses") or {}).items():
        upd = updates_by_bus.get(bname)
        if not upd:
            continue

        b["relative_ref_lufs_db"] = round(float(np.clip(float(upd.get("relative_ref_lufs_db", b.get("relative_ref_lufs_db", 0.0))), -18.0, 6.0)), 2)

        # Update the 4 tonal bands in tdr_eq_bands cleanly
        new_gains = [
            float(np.clip(float(upd.get("low_db", 0.0)), -6.0, 6.0)),
            float(np.clip(float(upd.get("mid_db", 0.0)), -6.0, 6.0)),
            float(np.clip(float(upd.get("presence_db", 0.0)), -6.0, 6.0)),
            float(np.clip(float(upd.get("high_db", 0.0)), -6.0, 6.0)),
        ]
        tdr_bands = b.get("tdr_eq_bands") or []
        tonal_idx = 0
        for eb in tdr_bands:
            if eb.get("type") in ("low_shelf", "bell", "high_shelf") and tonal_idx < 4:
                g = round(new_gains[tonal_idx], 2)
                eb["gain_db"] = g
                eb["active"] = bool(abs(g) >= 0.25)
                tonal_idx += 1

        # Update Bus Compression target GR
        comp_gr = float(np.clip(float(upd.get("comp_gr_db", 0.0)), 0.0, 4.5))
        comp = b.get("comp") or {}
        defaults = BUS_COMP_DEFAULTS.get(
            bname,
            {"attack_ms": 15.0, "release_ms": 100.0, "ratio": 2.5, "logic_model": "Studio VCA", "alt_plugin": "UAD API 2500"},
        )
        if comp_gr >= 0.4:
            comp["enabled"] = True
            comp["target_gr_db"] = round(comp_gr, 2)
            comp["makeup_db"] = round(comp_gr * 0.75, 1)
            comp["ratio"] = float(comp.get("ratio") or defaults["ratio"])
            comp["attack_ms"] = float(comp.get("attack_ms") or defaults["attack_ms"])
            comp["release_ms"] = float(comp.get("release_ms") or defaults["release_ms"])
            comp["threshold_db"] = float(comp.get("threshold_db") or -18.0)
            comp["logic_model"] = comp.get("logic_model") or defaults["logic_model"]
            comp["alt_plugin"] = comp.get("alt_plugin") or defaults["alt_plugin"]
        else:
            comp["enabled"] = False
            comp["target_gr_db"] = 0.0
            comp["makeup_db"] = 0.0
        b["comp"] = comp

        # Update Pultec & Oxide Tape toggles
        want_pultec = bool(upd.get("use_pultec", False)) and bname in ("bass", "drums")
        want_tape = bool(upd.get("use_tape", False))
        warmth_mode = tpl["warmth"] if tpl["warmth"] in ("subtle", "warm") else "subtle"

        if not want_pultec:
            b["pultec_settings"] = {}
        elif not b.get("pultec_settings"):
            b["pultec_settings"] = (
                {"plugin_key": "uad_pultec_eqp1a", "plugin_name": "UADx Pultec EQP-1A EQ", "low_freq": "60 CPS", "lf_boost": "1.50", "lf_atten": "2.20", "high_freq": "3 KCS", "hf_boost": "1.50", "hf_q": "5.50"}
                if bname == "bass"
                else {"plugin_key": "uad_pultec_eqp1a", "plugin_name": "UADx Pultec EQP-1A EQ", "low_freq": "60 CPS", "lf_boost": "0.80", "lf_atten": "1.00", "high_freq": "10 KCS", "hf_boost": "1.00", "hf_q": "7.00"}
            )

        if not want_tape:
            b["tape_settings"] = {}
        elif not b.get("tape_settings"):
            b["tape_settings"] = {
                "plugin_key": "uad_oxide_tape",
                "plugin_name": "UADx Oxide Tape Recorder",
                "ips": "15 IPS",
                "emphasis_eq": "CCIR",
                "input_level": "1.2 dB",
                "output_level": "-1.2 dB",
            }

        # Sync tdr_nova_settings summary & optionally regenerate live DAW presets!
        label = f"{template_name} - {bname.title()}"
        nova_comp_arg = comp if (tpl["comp_engine"] == "nova" and comp.get("enabled")) else None
        nova_plug, tdr_applied = build_tdr_nova_plugin(tdr_bands, comp_cfg=nova_comp_arg, prefer_format="VST3")
        if nova_plug is not None:
            b["tdr_nova_settings"] = {
                k: v for k, v in tdr_applied.items() if k not in ("live_xml", "juce_state", "vstpreset_bytes", "plugin_path")
            }
            if export_presets:
                xml_p = nova_dir / f"{template_name.replace(' ', '_')}_{bname}_TDR_Nova.xml"
                write_tdr_nova_xml_preset(xml_p, tdr_applied)
                p_paths = _write_and_install("tdr_nova", label, tdr_applied.get("juce_state"), tdr_applied.get("vstpreset_bytes"))
                b.setdefault("presets", {})["tdr_nova"] = {"xml": str(xml_p), **p_paths}

        if export_presets:
            if want_pultec:
                p_plug, p_meta, p_state = build_uad_pultec_plugin(bname, warmth=warmth_mode)
                if p_plug is not None:
                    b["pultec_settings"] = {k: v for k, v in p_meta.items() if k != "vstpreset_bytes"}
                    b.setdefault("presets", {})["pultec"] = _write_and_install(
                        "uad_pultec_eqp1a", label, p_state, p_meta.get("vstpreset_bytes")
                    )
            if want_tape:
                t_plug, t_meta, t_state = build_uad_oxide_tape_plugin(bname, warmth=warmth_mode)
                if t_plug is not None:
                    b["tape_settings"] = {k: v for k, v in t_meta.items() if k != "vstpreset_bytes"}
                    b.setdefault("presets", {})["oxide_tape"] = _write_and_install(
                        "uad_oxide_tape", label, t_state, t_meta.get("vstpreset_bytes")
                    )
            if tpl["comp_engine"] == "uad" and comp.get("enabled") and cal_noise is not None:
                u_plug, u_meta, u_state = build_uad_compressor_plugin(bname, comp, cal_noise, sr)
                if u_plug is not None and u_meta.get("plugin_key"):
                    b["uad_comp_settings"] = {k: v for k, v in u_meta.items() if k not in ("vstpreset_bytes", "plugin_path")}
                    b.setdefault("presets", {})["uad_comp"] = _write_and_install(
                        u_meta["plugin_key"], label, u_state, u_meta.get("vstpreset_bytes")
                    )

    save_json.write_text(json.dumps(tpl, indent=2), encoding="utf-8")
    bp_path = out_dir / f"{save_json.stem}_blueprint.md"
    bp_path.write_text(_build_universal_blueprint_md(tpl), encoding="utf-8")

    return {
        "ok": True,
        "template_json_path": str(save_json),
        "blueprint_md_path": str(bp_path),
        "exported_count": exported_count,
        "installed_count": len(installed_files),
        "installed_presets": installed_files,
        "sliders": extract_template_sliders(tpl),
    }

