"""
Markdown & JSON Report Generators for Rough Mix Calibrator:
  - output/calibration_report.md
  - output/logic_template_blueprint.md
  - output/mix_analysis_report.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _fmt_pan(logic_pan: int) -> str:
    if logic_pan == 0:
        return "C (0)"
    return f"L{abs(logic_pan)} ({logic_pan})" if logic_pan < 0 else f"R{logic_pan} (+{logic_pan})"


def write_all_reports(result: dict[str, Any], output_dir: Path) -> dict[str, str]:
    out = Path(output_dir)
    json_path = out / "mix_analysis_report.json"
    cal_path = out / "calibration_report.md"
    bp_path = out / "logic_template_blueprint.md"

    json_path.write_text(json.dumps(result, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    cal_path.write_text(_build_calibration_md(result), encoding="utf-8")
    bp_path.write_text(_build_logic_blueprint_md(result), encoding="utf-8")

    return {
        "mix_analysis_report_json": str(json_path),
        "calibration_report_md": str(cal_path),
        "logic_template_blueprint_md": str(bp_path),
    }


def _build_calibration_md(res: dict[str, Any]) -> str:
    song = res["song_name"]
    sr = res["sample_rate"]
    rm = res["sum_metrics"]["rough_mix"]
    rf = res["sum_metrics"]["ref_sum"]

    lines = [
        f"# Rough Mix Calibration Report — {song}",
        "",
        "## 1. Summed Mix Summary & Fair A/B Listening",
        f"- **Sample Rate:** `{sr} Hz` (24-bit PCM WAV)",
        f"- **Rough Mix Headroom:** `{rm['true_peak_dbtp']} dBTP` True Peak (target: `{res['headroom_target_db']} dBFS`) | `{rm['lufs']} LUFS` | Crest Factor: `{rm['crest_factor_db']} dB`",
        f"- **Engineer Reference Sum:** `{rf['true_peak_dbtp']} dBTP` True Peak | `{rf['lufs']} LUFS` | Crest Factor: `{rf['crest_factor_db']} dB`",
        f"- **Fair A/B Files (both matched to `{res['ab_target_lufs']} LUFS`):**",
        f"  - Rough Mix: `{res['outputs']['ab_rough_wav']}`",
        f"  - Engineer Ref Sum: `{res['outputs']['ab_ref_wav']}`",
        "",
        "## 2. Per-Bus Match Accuracy (Raw Bus vs. Processed Bus vs. Engineer Ref)",
        "",
        "| Bus | Raw LUFS | Proc LUFS | Ref LUFS | Raw Crest | Proc Crest | Ref Crest | Spectral Err (Before -> After) | EQ & Comp Chain |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for bname, b in res["busses"].items():
        raw_m = b["raw_metrics"]
        pro_m = b["processed_metrics"]
        ref_m = b["ref_metrics"]
        eq_eng = "TDR Nova" if b.get("used_tdr_nova") else "Pedalboard EQ"
        parts = []
        if b.get("pultec_settings"):
            parts.append("Pultec EQP-1A")
        if b.get("tape_settings"):
            parts.append("Oxide Tape (CCIR)")
        parts.append(eq_eng)
        comp_eng = b.get("comp_engine_used", "bypassed")
        if comp_eng != "bypassed":
            parts.append(comp_eng)
        eng = " -> ".join(parts)
        lines.append(
            f"| **{bname.title()}** | {raw_m['lufs']} | {pro_m['lufs']} | {ref_m['lufs']} | "
            f"{raw_m['crest_factor_db']} dB | {pro_m['crest_factor_db']} dB | {ref_m['crest_factor_db']} dB | "
            f"{b['spectral_error_before_db']} dB -> **{b['spectral_error_after_db']} dB** | {eng} |"
        )

    lines += ["", "## 3. Recovered Individual Track Faders, Pan & Polarity", ""]
    for bname, b in res["busses"].items():
        lines.append(
            f"### {bname.title()} Bus (`{b['recovery_method']}`, latency alignment `{b['latency_samples']}` samples)"
        )
        lines += [
            "| Track | Ch | Recovered Gain (dB) | Logic Pan | Polarity | Fit R^2 |",
            "|---|---|---|---|---|---|",
        ]
        for tr in b["track_recoveries"]:
            pol = "**INVERTED (180 deg)**" if tr["polarity_inverted"] else "Normal"
            lines.append(
                f"| `{tr['filename']}` | {tr['channels']} | {tr['gain_db']:+.1f} dB | {_fmt_pan(tr['logic_pan'])} | {pol} | {tr['fit_r2']:.2f} |"
            )
        lines.append("")

    lines += ["## 4. Engineer Residual Notes (What Bus EQ/Comp Alone Doesn't Replicate)", ""]
    notes_added = False
    for bname, b in res["busses"].items():
        w = b["width"]
        if w.get("reverb_side_note"):
            lines.append(f"- **{bname.title()}:** {w['reverb_side_note']}")
            notes_added = True
        if w.get("mono_sub_120hz"):
            lines.append(
                f"- **{bname.title()} Low-End Phase:** Sub-120 Hz correlation is `{b['raw_metrics']['sub120_correlation']}` — mono-summing below 120 Hz recommended."
            )
            notes_added = True
    if not notes_added:
        lines.append("- Stereo imaging and low-end phase correlation matched cleanly across all busses.")
    lines.append(
        "- Remaining fine differences between `rough_mix_lufs_matched.wav` and `ref_sum_lufs_matched.wav` "
        "typically come from per-mic surgical EQ (e.g. kick/snare carving), reverb/delay aux sends, analog tape/tube saturation, "
        "and the engineer's master-bus glue."
    )
    return "\n".join(lines) + "\n"


def _build_logic_blueprint_md(res: dict[str, Any]) -> str:
    song = res["song_name"]
    lines = [
        f"# Logic Pro Summing Track Stack Blueprint — Calibrated from {song}",
        "",
        "Use this blueprint to build a reusable **Stellar Theory Rough Mix Template** (`File > Save as Template...`) "
        "using **Summing Track Stacks** (one stack per instrument bus).",
        "",
        "## Quick Workflow: Zero Manual Knob Dialing in Your DAW",
        "1. **Logic Pro / GarageBand / MainStage (`.aupreset`):** Run with `--daw logic --install-presets` (or `--daw all --install-presets`) to install native `.aupreset` files into `~/Library/Audio/Presets/.../Stellar Theory/`. Simply insert the plugin and pick the preset from Logic's top preset dropdown!",
        "2. **Cubase / Ableton Live / Studio One / Reaper / Bitwig / FL Studio (`.vstpreset`):** Run with `--daw vst3 --install-presets` (or `--daw all --install-presets`) to export & install Steinberg `.vstpreset` files into your OS standard VST3 presets folder (`~/Library/Audio/Presets/` on macOS, `Documents/VST3 Presets/` on Windows).",
        "3. **Any DAW including Pro Tools AAX (TDR Nova `.xml` Paste State):** Open the bus's `.xml` file in `tdr_nova_presets/`, copy all (`Cmd+A`, `Cmd+C`), and click **Preset Menu -> Paste State** inside TDR Nova.",
        "",
        "## Song-Specific Settings vs. Reusable Template Defaults",
        "- **Song-Specific (Reset on blank template):** Individual track fader trims and Bus Gain plugin calibration trims (`0.0 dB` on blank template; aim for `-18 dBFS` RMS per raw track).",
        "- **Reusable Template Defaults (Save in template):** Typical mic pan layout, Bus EQ (`TDR Nova` or `Logic Channel EQ`), Bus Compressor (`Logic Compressor` or your `UAD API 2500` / `LA-2A` / `Arturia Comp VCA-65`), Stereo Width (`Ghz Midside 3` or `Logic Direction Mixer`), and optional vintage color (`Ghz Tupe 3` / `UAD Studer A800`).",
        "",
    ]

    for bname, b in res["busses"].items():
        comp = b["comp"]
        w = b["width"]
        lines += [
            f"---",
            f"## {bname.title()} Summing Track Stack",
            "",
            f"- **Calibration Bus Gain Trim (Song-Specific):** `{b['bus_trim_db']:+.1f} dB` *(leave at `0.0 dB` in blank template)*",
        ]
        if b.get("pultec_aupreset"):
            lines.append(f"- **Logic Native Pultec EQP-1A `.aupreset` (Insert #1):** `{b['pultec_aupreset']}`")
        if b.get("pultec_vstpreset"):
            lines.append(f"- **VST3 Pultec EQP-1A `.vstpreset`:** `{b['pultec_vstpreset']}`")
        if b.get("tape_aupreset"):
            lines.append(f"- **Logic Native Oxide Tape `.aupreset` (Pre-EQ):** `{b['tape_aupreset']}`")
        if b.get("tape_vstpreset"):
            lines.append(f"- **VST3 Oxide Tape `.vstpreset`:** `{b['tape_vstpreset']}`")
        if b.get("tdr_nova_aupreset"):
            lines.append(f"- **Logic Native TDR Nova `.aupreset`:** `{b['tdr_nova_aupreset']}`")
        if b.get("tdr_nova_vstpreset"):
            lines.append(f"- **VST3 TDR Nova `.vstpreset`:** `{b['tdr_nova_vstpreset']}`")
        if b.get("tdr_nova_preset"):
            lines.append(f"- **TDR Nova Paste-State `.xml`:** `{b['tdr_nova_preset']}`")
        if b.get("comp_aupreset"):
            lines.append(f"- **Logic Native Compressor `.aupreset`:** `{b['comp_aupreset']}`")
        if b.get("comp_vstpreset"):
            lines.append(f"- **VST3 Compressor `.vstpreset`:** `{b['comp_vstpreset']}`")

        # Track pan & polarity layout
        lines += [
            "",
            "### 1. Track-Level Pan & Polarity Starting Layout",
            "| Track | Pan (Logic) | Polarity | Song-Specific Fader Ref |",
            "|---|---|---|---|",
        ]
        for tr in b["track_recoveries"]:
            pol = "Invert (Gain plugin Phase Invert)" if tr["polarity_inverted"] else "Normal"
            lines.append(f"| `{tr['filename']}` | {_fmt_pan(tr['logic_pan'])} | {pol} | {tr['gain_db']:+.1f} dB |")

        # TDR Nova table if present
        tdr = b.get("tdr_nova_settings") or {}
        if tdr.get("bands") or tdr.get("hp") or tdr.get("lp"):
            lines += [
                "",
                "### 2A. TDR Nova Bus EQ (Auto-Applied in Calibration & `.xml` Preset)",
                "| Slot | Type | Freq (Hz) | Gain (dB) | Q |",
                "|---|---|---|---|---|",
            ]
            if tdr.get("hp"):
                lines.append(f"| HPF | High-Pass ({tdr['hp']['slope']} dB/oct) | {tdr['hp']['freq_hz']} Hz | — | — |")
            for tb in tdr.get("bands", []):
                lines.append(f"| Band {tb['slot']} | {tb['tdr_shape']} | {tb['freq_hz']} Hz | {tb['gain_db']:+.2f} dB | {tb['q']:.2f} |")
            if tdr.get("lp"):
                lines.append(f"| LPF | Low-Pass (12 dB/oct) | {tdr['lp']['freq_hz']} Hz | — | — |")

        # Logic Channel EQ 8-band table
        lines += [
            "",
            "### 2B. Logic Pro Native Channel EQ (8-Band Reference Table)",
            "| Band | Type | Active | Freq (Hz) | Gain (dB) | Q |",
            "|---|---|---|---|---|---|",
        ]
        for eb in b["eq_bands"]:
            st = "On" if eb["active"] else "Off"
            lines.append(
                f"| {eb['band']} | {eb['type']} | {st} | {eb['freq_hz']} Hz | {eb['gain_db']:+.2f} dB | {eb['q']:.2f} |"
            )

        # Bus Compressor
        lines += ["", "### 3. Bus Compressor (Post-Master Buffered for Glue + Headroom)"]
        uad_c = b.get("uad_comp_settings") or {}
        if comp.get("enabled"):
            if uad_c.get("engine") == "uad":
                lines.append(f"- **Active Analog Plugin (`.aupreset` exported):** `{uad_c['plugin_name']}` (Measured GR: `~{uad_c.get('measured_gr_db', comp['target_gr_db'])} dB`)")
                if uad_c.get("plugin_key") == "uad_api_2500":
                    lines.append(
                        f"- **API 2500 Settings:** Threshold `{uad_c['threshold']}` | Ratio `{uad_c['ratio']}` | "
                        f"Attack `{uad_c['attack']}` | Release `{uad_c['release']}` | Knee `{uad_c['knee']}` | "
                        f"Thrust `{uad_c['thrust']}` | Type `{uad_c['type']}` | Gain `{uad_c['gain']}`"
                    )
                else:
                    lines.append(
                        f"- **LA-2A Silver Settings:** Mode `{uad_c.get('mode', 'Comp')}` | "
                        f"Peak Reduction `{uad_c.get('peak_reduct')}` | Gain `{uad_c.get('gain')}`"
                    )
            elif b.get("comp_engine_used") == "nova_wideband":
                lines.append(
                    f"- **Built into TDR Nova W-Band (1-plugin preset):** Threshold `{comp['threshold_db']} dB` | "
                    f"Ratio `{comp['ratio']}:1` | Attack `{comp['attack_ms']} ms` | Release `{comp['release_ms']} ms` | Makeup `{comp['makeup_db']:+.1f} dB`"
                )
            lines += [
                f"- **Logic Stock Equivalent:** `{comp['logic_model']}` | Threshold `{comp['threshold_db']} dB` | "
                f"Ratio `{comp['ratio']}:1` | Attack `{comp['attack_ms']} ms` | Release `{comp['release_ms']} ms` | Makeup `{comp['makeup_db']:+.1f} dB`",
            ]
        else:
            lines.append(f"- **Bypassed / Minimal:** {comp.get('reason', 'Dynamics already match reference.')}")

        # Stereo Width & Analog Warmth
        lines += ["", "### 4. Analog Warmth & Stereo Width"]
        pultec = b.get("pultec_settings") or {}
        if pultec:
            lines.append(
                f"- **Active Pultec EQP-1A (Pre-EQ `.aupreset` exported):** "
                f"Low `{pultec['low_freq']}` Boost `{pultec['lf_boost']}` / Atten `{pultec['lf_atten']}` | "
                f"High `{pultec['high_freq']}` Boost `{pultec['hf_boost']}` (BW `{pultec['hf_q']}`)"
            )
        tape = b.get("tape_settings") or {}
        if tape:
            lines.append(
                f"- **Active Oxide Tape (Post-Comp `.aupreset` exported):** "
                f"`{tape['ips']}` / `{tape['emphasis_eq']}` | Input `{tape['input_level']}` | Output `{tape['output_level']}`"
            )
        lines.append(
            f"- **Logic Direction Mixer / Ghz Midside 3:** Spread `{w['spread_pct']}%` "
            f"(Side trim `{w['side_gain_db']:+.1f} dB`)"
            + (" | **Enable Sub-120 Hz Mono Sum**" if w["mono_sub_120hz"] else "")
        )
        if w.get("reverb_side_note"):
            lines.append(f"- **Ambience Hint:** {w['reverb_side_note']} Consider a subtle `Rev PLATE-140` / `uaudio_pure_plate` / `ChromaVerb` send.")
        if not tape:
            if bname == "drums":
                lines.append("- **Optional Tape/Tube Glue:** `uaudio_studer_a800` or `Ghz Tupe 3` (subtle drive, 15–20% mix).")
            elif bname == "bass":
                lines.append("- **Optional Saturation:** `Decapitator` (Punish off, Drive 1.5–2.5, Mix 20%) or `Ghz Tupe 3`.")
            elif bname in ("guitar", "keys", "sax", "horns"):
                lines.append("- **Optional Warmth:** `Ghz Tupe 3` or `uaudio_oxide_tape` (subtle input drive).")
        lines.append("")

    return "\n".join(lines) + "\n"
