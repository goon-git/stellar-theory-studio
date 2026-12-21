"""
Plugin Inspector & TDR Nova / AU Preset Bridge for Rough Mix Calibrator.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import struct
import sys
from pathlib import Path
from typing import Any, Optional

import numpy as np

# Verified AudioComponent 4CC codes & Logic Pro preset folder paths (from installed .component Info.plists)
PLUGIN_AU_META: dict[str, dict[str, Any]] = {
    "tdr_nova": {
        "manufacturer": "Tdrl",
        "subtype": "Td5a",
        "type": "aufx",
        "version": 0,
        "vendor_dir": "Tokyo Dawn Labs",
        "plugin_dir": "TDR Nova",
        "display_name": "TDR Nova (AU)",
    },
    "uad_api_2500": {
        "manufacturer": "UADx",
        "subtype": "U3BU",
        "type": "aufx",
        "version": 0,
        "vendor_dir": "Universal Audio (UADx)",
        "plugin_dir": "UADx API 2500 Bus Compressor",
        "display_name": "UADx API 2500 Bus Compressor",
    },
    "uad_la2a_silver": {
        "manufacturer": "UADx",
        "subtype": "U3A9",
        "type": "aufx",
        "version": 0,
        "vendor_dir": "Universal Audio (UADx)",
        "plugin_dir": "UADx LA-2A Silver Compressor",
        "display_name": "UADx LA-2A Silver Compressor",
    },
    "uad_pultec_eqp1a": {
        "manufacturer": "UADx",
        "subtype": "U3AN",
        "type": "aufx",
        "version": 0,
        "vendor_dir": "Universal Audio (UADx)",
        "plugin_dir": "UADx Pultec EQP-1A EQ",
        "display_name": "UADx Pultec EQP-1A EQ",
    },
    "uad_oxide_tape": {
        "manufacturer": "UADx",
        "subtype": "U3BD",
        "type": "aufx",
        "version": 0,
        "vendor_dir": "Universal Audio (UADx)",
        "plugin_dir": "UADx Oxide Tape Recorder",
        "display_name": "UADx Oxide Tape Recorder",
    },
}

_JUCE_B64_ALPHA = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"
_JUCE_B64_TBL = {c: i for i, c in enumerate(_JUCE_B64_ALPHA)}


def fourcc_to_int(code: str) -> int:
    b = code.encode("ascii")
    if len(b) != 4:
        raise ValueError(f"Expected 4-char FourCC, got {code!r}")
    return int(struct.unpack(">I", b)[0])


def decode_juce_base64(encoded: str) -> bytes:
    """Decode JUCE MemoryBlock::toBase64Encoding ('<size>.<chars>')."""
    dot = encoded.index(".")
    size = int(encoded[:dot])
    data_str = encoded[dot + 1 :]
    out = bytearray()
    i = 0
    while len(out) < size and i < len(data_str):
        chunk = data_str[i : i + 4]
        i += 4
        v = 0
        for idx, ch in enumerate(chunk):
            v |= _JUCE_B64_TBL[ch] << (idx * 6)
        for b_idx in range(3):
            if len(out) < size:
                out.append((v >> (b_idx * 8)) & 0xFF)
    return bytes(out)


def extract_vst3_icomponent_bytes(plug: Any) -> Optional[bytes]:
    """Extract the decoded `<IComponent>` binary payload from a JUCE-based VST3 plugin's `raw_state`."""
    try:
        raw = plug.raw_state
        if not raw:
            return None
        txt = raw.decode("latin1")
        m = re.search(r"<IComponent>(.*?)</IComponent>", txt, flags=re.DOTALL)
        if not m:
            return None
        return decode_juce_base64(m.group(1).strip())
    except Exception:
        return None


def extract_tdr_nova_xml_and_juce_state(plug: Any) -> tuple[Optional[str], Optional[bytes]]:
    """
    Extract BOTH:
      1. Exact native `<TDRNova .../>` XML string (for TDR Nova Preset Menu -> Paste State)
      2. Exact JUCE `VC2!...` binary state block (for Logic Pro native `.aupreset` `jucePluginState`)
    directly from a configured live `TDR Nova.vst3` instance.
    """
    dec = extract_vst3_icomponent_bytes(plug)
    if not dec:
        return None, None
    vc_idx = dec.find(b"VC2!")
    xml_idx = dec.find(b"<TDRNova")
    if vc_idx < 0 or xml_idx < 0:
        return None, None
    if vc_idx + 8 > len(dec):
        return None, None
    payload_len = int(struct.unpack("<I", dec[vc_idx + 4 : vc_idx + 8])[0])
    juce_state = dec[vc_idx : vc_idx + 8 + payload_len]
    end_tag = dec.find(b"</TDRNova>", xml_idx)
    if end_tag > xml_idx:
        xml_bytes = dec[xml_idx : end_tag + len(b"</TDRNova>")]
    else:
        xml_bytes = dec[xml_idx : vc_idx + 8 + payload_len].rstrip(b"\x00")
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_bytes.decode("utf-8", errors="replace").strip() + "\n"
    return xml_text, juce_state


def write_aupreset_from_juce_state(
    out_path: Path,
    preset_name: str,
    plugin_key: str,
    juce_state_bytes: bytes,
) -> Path:
    """Write a native macOS Logic Pro `.aupreset` XML plist using verified AudioComponent IDs & JUCE state."""
    meta = PLUGIN_AU_META[plugin_key]
    plist_obj = {
        "jucePluginState": bytes(juce_state_bytes),
        "manufacturer": fourcc_to_int(meta["manufacturer"]),
        "name": preset_name,
        "subtype": fourcc_to_int(meta["subtype"]),
        "type": fourcc_to_int(meta["type"]),
        "version": int(meta["version"]),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as fh:
        plistlib.dump(plist_obj, fh, fmt=plistlib.FMT_XML)
    return out_path


def install_aupreset_to_logic(aupreset_path: Path, plugin_key: str, subfolder: str = "Stellar Theory") -> Optional[Path]:
    """Copy a generated `.aupreset` into `~/Library/Audio/Presets/<vendor>/<plugin>/<subfolder>/` for Logic Pro."""
    meta = PLUGIN_AU_META.get(plugin_key)
    if not meta or not aupreset_path.exists():
        return None
    dest_dir = Path.home() / "Library" / "Audio" / "Presets" / meta["vendor_dir"] / meta["plugin_dir"] / subfolder
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / aupreset_path.name
        shutil.copy2(aupreset_path, dest_path)
        return dest_path
    except Exception:
        return None


def extract_vstpreset_bytes(plug: Any) -> Optional[bytes]:
    """Extract official Steinberg `.vstpreset` binary bytes directly from a configured VST3 plugin."""
    try:
        data = plug.preset_data
        if data and bytes(data).startswith(b"VST3"):
            return bytes(data)
    except Exception:
        pass
    return None


def write_vstpreset_file(out_path: Path, vstpreset_bytes: bytes) -> Path:
    """Write a standard Steinberg `.vstpreset` file (Ableton, Cubase, Studio One, Reaper, Bitwig, FL Studio)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(vstpreset_bytes))
    return out_path


def get_vst3_preset_root() -> Path:
    """Return the OS-standard Steinberg VST3 user presets root directory."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Audio" / "Presets"
    if sys.platform == "win32":
        return Path.home() / "Documents" / "VST3 Presets"
    return Path.home() / ".vst3" / "presets"


def install_vstpreset_to_daw(vstpreset_path: Path, plugin_key: str, subfolder: str = "Stellar Theory") -> Optional[Path]:
    """Copy a generated `.vstpreset` into the standard OS VST3 presets folder for Cubase/Ableton/Reaper/Studio One/Bitwig/FL."""
    meta = PLUGIN_AU_META.get(plugin_key)
    if not meta or not vstpreset_path.exists():
        return None
    dest_dir = get_vst3_preset_root() / meta["vendor_dir"] / meta["plugin_dir"] / subfolder
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / vstpreset_path.name
        shutil.copy2(vstpreset_path, dest_path)
        return dest_path
    except Exception:
        return None

AU_DIRS = [
    Path("/Library/Audio/Plug-Ins/Components"),
    Path.home() / "Library/Audio/Plug-Ins/Components",
]
VST3_DIRS = (
    [Path("/Library/Audio/Plug-Ins/VST3"), Path.home() / "Library/Audio/Plug-Ins/VST3"]
    if sys.platform == "darwin"
    else (
        [Path("C:/Program Files/Common Files/VST3"), Path.home() / "AppData/Local/Programs/Common/VST3"]
        if sys.platform == "win32"
        else [Path("/usr/lib/vst3"), Path("/usr/local/lib/vst3"), Path.home() / ".vst3"]
    )
)

# Stock DAW native plugin mapping when no 3rd-party plugins are installed (or user chooses Stock DAW!)
STOCK_DAW_PLUGINS: dict[str, dict[str, str]] = {
    "logic": {
        "name": "Logic Pro",
        "eq": "Logic Channel EQ (8-Band)",
        "comp_drums": "Logic Compressor (Studio VCA)",
        "comp_melodic": "Logic Compressor (Vintage Opto)",
        "warmth": "Logic ChromaGlow / Tape Delay (0ms, 15% wet) / Phat FX",
        "reverb": "Logic ChromaVerb (Plate / Room)",
        "meter": "Logic Loudness Meter",
    },
    "ableton": {
        "name": "Ableton Live",
        "eq": "EQ Eight",
        "comp_drums": "Glue Compressor",
        "comp_melodic": "Compressor (Opto / RMS)",
        "warmth": "Saturator (Analog Clip, 10–15% Dry/Wet) or Roar",
        "reverb": "Hybrid Reverb (Plate)",
        "meter": "Master Peak / Utility",
    },
    "reaper": {
        "name": "REAPER",
        "eq": "ReaEQ",
        "comp_drums": "ReaComp (Fast VCA)",
        "comp_melodic": "ReaComp (Smooth RMS)",
        "warmth": "JS: Saturation / JS: Tape Saturation",
        "reverb": "ReaVerbate / ReaVerb",
        "meter": "JS: Loudness Meter Peak/RMS/LUFS",
    },
    "cubase": {
        "name": "Cubase / Nuendo",
        "eq": "Frequency 2 / StudioEQ",
        "comp_drums": "VintageCompressor / VCA",
        "comp_melodic": "Tube Compressor",
        "warmth": "Magneto II (Tape Saturation)",
        "reverb": "REVerence / RoomWorks",
        "meter": "SuperVision (Loudness)",
    },
    "studio_one": {
        "name": "Studio One",
        "eq": "Pro EQ3",
        "comp_drums": "Fat Channel (Standard / VCA)",
        "comp_melodic": "Fat Channel (Tube / Opto)",
        "warmth": "RedlightDist / Console Shaper",
        "reverb": "Open AIR / Room Reverb",
        "meter": "Level Meter (EBU R128)",
    },
    "fl_studio": {
        "name": "FL Studio",
        "eq": "Fruity Parametric EQ 2",
        "comp_drums": "Fruity Limiter (COMP tab)",
        "comp_melodic": "Maximus / Fruity Compressor",
        "warmth": "Fruity WaveShaper / Distructor (subtle)",
        "reverb": "Fruity Convolver / Fruity Reeverb 2",
        "meter": "Youlean / Wave Candy",
    },
    "pro_tools": {
        "name": "Pro Tools",
        "eq": "EQ3 7-Band",
        "comp_drums": "Dyn3 Compressor / BF-76",
        "comp_melodic": "Dyn3 Compressor (Smooth)",
        "warmth": "Lo-Fi / Reel Tape Saturation",
        "reverb": "D-Verb (Plate)",
        "meter": "Master Meter (True Peak)",
    },
}


def scan_categorized_plugins() -> dict[str, Any]:
    """
    Scan the local machine for installed VST3/AU plugins, categorize them by mixing role
    (eq, comp, color_eq, saturation, reverb), and build ready-to-use dropdown choices with
    automatic Stock DAW / Built-in DSP fallbacks when 3rd-party plugins are not installed.
    """
    raw = list_installed_plugins()
    # Deduplicate by lowercase stem, preferring VST3 (cross-DAW controllable in pedalboard)
    by_key: dict[str, dict[str, Any]] = {}
    for fmt in ("vst3", "au"):
        for item in raw[fmt]:
            k = item["name"].lower()
            if k not in by_key:
                by_key[k] = {
                    "name": item["name"],
                    "path": item["path"],
                    "formats": [item["format"]],
                }
            elif item["format"] not in by_key[k]["formats"]:
                by_key[k]["formats"].append(item["format"])

    all_plugs = sorted(by_key.values(), key=lambda x: x["name"].lower())

    cats: dict[str, list[dict[str, Any]]] = {
        "eq": [],
        "comp": [],
        "color_eq": [],
        "saturation": [],
        "reverb": [],
    }
    for p in all_plugs:
        nl = p["name"].lower()
        if any(w in nl for w in ("nova", "pro-q", "eq", "tone control", "sie-q", "bax", "curve")):
            cats["eq"].append(p)
        if any(w in nl for w in ("pultec", "eqp", "meq", "tone control", "channel_strip", "century")):
            cats["color_eq"].append(p)
        if any(w in nl for w in ("comp", "2500", "la-2a", "la-2", "1176", "vulf", "kotelnikov", "molot", "bus force", "diode", "fet-", "tube-sta", "vca-", "cl 1b", "distressor")):
            cats["comp"].append(p)
        if any(w in nl for w in ("tape", "studer", "oxide", "ampex", "tupe", "decapitator", "radiator", "satur", "saturn", "preamp", "exciter", "bus force", "devil-loc")):
            cats["saturation"].append(p)
        if any(w in nl for w in ("plate", "verb", "blackhole", "room", "hall", "space", "echo", "delay")):
            cats["reverb"].append(p)

    has_tdr_nova = find_plugin_path("TDR Nova", prefer_format="VST3") is not None
    has_api = find_plugin_path("uaudio_api_2500", prefer_format="VST3") is not None
    has_la2a = find_plugin_path("uaudio_teletronix_la-2a_silver", prefer_format="VST3") is not None
    has_pultec = find_plugin_path("uaudio_pultec_eqp-1a", prefer_format="VST3") is not None
    has_oxide = find_plugin_path("uaudio_oxide_tape", prefer_format="VST3") is not None
    has_studer = find_plugin_path("uaudio_studer_a800", prefer_format="VST3") is not None

    # Actionable engine choices (always includes Stock DAW / Built-in DSP fallback!)
    eq_engines = []
    if has_tdr_nova:
        eq_engines.append({
            "id": "tdr_nova",
            "label": "TDR Nova (VST3/AU) — Auto-Controlled + 1-Click Presets",
            "auto_presets": True,
            "installed": True,
        })
    eq_engines.append({
        "id": "stock_daw",
        "label": "Built-In Transparent EQ + Stock DAW Blueprint (No 3rd-Party Needed)",
        "auto_presets": False,
        "installed": True,
    })

    comp_engines = []
    if has_api or has_la2a:
        comp_engines.append({
            "id": "uad",
            "label": "UADx Analog (API 2500 + LA-2A Silver) — Auto-Controlled + Presets",
            "auto_presets": True,
            "installed": True,
        })
    if has_tdr_nova:
        comp_engines.append({
            "id": "nova",
            "label": "TDR Nova W-Band (1-Plugin EQ + Comp) — Auto-Controlled + Presets",
            "auto_presets": True,
            "installed": True,
        })
    comp_engines.append({
        "id": "clean",
        "label": "Built-In Transparent Compressor + Stock DAW Blueprint (No 3rd-Party Needed)",
        "auto_presets": False,
        "installed": True,
    })

    warmth_engines = []
    if has_pultec or has_oxide:
        warmth_engines.append({
            "id": "subtle",
            "label": "Subtle Analog (UADx Pultec EQP-1A + CCIR Oxide Tape on Rhythm Section)",
            "auto_presets": True,
            "installed": True,
        })
        warmth_engines.append({
            "id": "warm",
            "label": "Warm Analog (UADx Pultec + Oxide Tape Across All Busses)",
            "auto_presets": True,
            "installed": True,
        })
    warmth_engines.append({
        "id": "off",
        "label": "None / Stock DAW Only (Clean EQ + Compression)",
        "auto_presets": False,
        "installed": True,
    })

    # Smart auto-recommended chain based strictly on what is actually installed on this computer
    recommended = {
        "eq_engine": "tdr_nova" if has_tdr_nova else "stock_daw",
        "comp_engine": "uad" if (has_api and has_la2a) else ("nova" if has_tdr_nova else "clean"),
        "warmth": "subtle" if (has_pultec and has_oxide) else "off",
        "stock_daw": "logic" if sys.platform == "darwin" else "reaper",
    }

    return {
        "ok": True,
        "total_scanned": len(all_plugs),
        "au_count": len(raw["au"]),
        "vst3_count": len(raw["vst3"]),
        "recommended": recommended,
        "engines": {
            "eq": eq_engines,
            "comp": comp_engines,
            "warmth": warmth_engines,
        },
        "detected_by_role": cats,
        "stock_daws": STOCK_DAW_PLUGINS,
        "flags": {
            "tdr_nova": has_tdr_nova,
            "uad_api_2500": has_api,
            "uad_la2a_silver": has_la2a,
            "uad_pultec": has_pultec,
            "uad_oxide_tape": has_oxide,
            "uad_studer_a800": has_studer,
        },
    }


def list_installed_plugins() -> dict[str, list[dict[str, str]]]:
    """Scan standard macOS AU and VST3 plugin directories."""
    au: list[dict[str, str]] = []
    vst3: list[dict[str, str]] = []
    for d in AU_DIRS:
        if d.is_dir():
            for p in sorted(d.glob("*.component")):
                au.append({"name": p.stem, "path": str(p), "format": "AU"})
    for d in VST3_DIRS:
        if d.is_dir():
            for p in sorted(d.glob("*.vst3")):
                vst3.append({"name": p.stem, "path": str(p), "format": "VST3"})
    return {"au": au, "vst3": vst3}


def find_plugin_path(query: str, prefer_format: str = "VST3") -> Optional[Path]:
    """Find an installed AU or VST3 plugin matching `query` (case-insensitive substring)."""
    q = query.strip().lower()
    if not q:
        return None
    if os.path.exists(query):
        return Path(query)
    plugins = list_installed_plugins()
    order = ("vst3", "au") if prefer_format.upper() == "VST3" else ("au", "vst3")
    for fmt in order:
        for item in plugins[fmt]:
            if q in item["name"].lower():
                return Path(item["path"])
    return None


def inspect_plugin_parameters(query: str, prefer_format: str = "VST3") -> dict[str, Any]:
    """Load an AU/VST3 plugin via pedalboard and enumerate its controllable parameters."""
    import pedalboard as pb

    path = find_plugin_path(query, prefer_format=prefer_format)
    if path is None:
        return {"ok": False, "error": f"No installed AU/VST3 plugin matching '{query}'."}
    plug = pb.load_plugin(str(path))
    params = []
    for name, p in plug.parameters.items():
        rng = getattr(p, "range", None)
        params.append(
            {
                "name": name,
                "raw_value": float(p.raw_value) if p.raw_value is not None else None,
                "string_value": str(getattr(p, "string_value", "")),
                "range": list(rng) if rng is not None else None,
            }
        )
    return {
        "ok": True,
        "plugin_name": path.stem,
        "plugin_path": str(path),
        "parameter_count": len(params),
        "parameters": params,
    }


def _set_param_safe(plug: Any, name: str, value: Any) -> bool:
    if name not in plug.parameters:
        return False
    try:
        setattr(plug, name, value)
        return True
    except Exception:
        return False


def build_tdr_nova_plugin(
    eq_bands: list[dict[str, Any]],
    comp_cfg: Optional[dict[str, Any]] = None,
    prefer_format: str = "VST3",
) -> tuple[Optional[Any], dict[str, Any]]:
    """
    Instantiate TDR Nova via pedalboard and apply fitted EQ bands (HPF, 4 parametric/shelf bands, LPF)
    plus optional wideband bus compression.
    Returns (plugin_instance_or_None, applied_settings_dict).
    """
    import pedalboard as pb

    path = find_plugin_path("TDR Nova", prefer_format=prefer_format)
    if path is None:
        return None, {}

    plug = pb.load_plugin(str(path))
    # Reset neutral baseline
    _set_param_safe(plug, "master_bypass", False)
    _set_param_safe(plug, "eq_auto_gain", False)
    _set_param_safe(plug, "output_gain_db", 0.0)
    _set_param_safe(plug, "dry_mix", 0.0)
    _set_param_safe(plug, "hp_active", False)
    _set_param_safe(plug, "lp_active", False)
    for idx in range(1, 5):
        _set_param_safe(plug, f"band_{idx}_active", False)
        _set_param_safe(plug, f"band_{idx}_gain_db", 0.0)
        _set_param_safe(plug, f"band_{idx}_dyn", "Off")

    applied: dict[str, Any] = {"plugin_path": str(path), "bands": [], "hp": None, "lp": None, "comp": None}

    # Map HPF & LPF
    hp_band = next((b for b in eq_bands if b["type"] == "highpass" and b.get("active", True)), None)
    if hp_band:
        freq = float(np.clip(hp_band["freq_hz"], 15.0, 250.0))
        _set_param_safe(plug, "hp_active", True)
        _set_param_safe(plug, "hp_frequency_hz", freq)
        _set_param_safe(plug, "hp_type", "12dB/oct" if hp_band.get("slope", 12) <= 12 else "24dB/oct")
        applied["hp"] = {"freq_hz": round(freq, 1), "slope": hp_band.get("slope", 12)}

    lp_band = next((b for b in eq_bands if b["type"] == "lowpass" and b.get("active", True)), None)
    if lp_band:
        freq = float(np.clip(lp_band["freq_hz"], 6000.0, 22000.0))
        _set_param_safe(plug, "lp_active", True)
        _set_param_safe(plug, "lp_frequency_hz", freq)
        _set_param_safe(plug, "lp_type", "12dB/oct")
        applied["lp"] = {"freq_hz": round(freq, 1), "slope": 12}

    # TDR Nova Free has 4 parametric/shelf bands:
    # Choose the 4 highest-impact bands from our fitted Low Shelf + 4 Bells + High Shelf
    tonal_bands = [
        b for b in eq_bands if b["type"] in ("low_shelf", "bell", "high_shelf") and abs(float(b.get("gain_db", 0.0))) >= 0.25
    ]
    # Keep Low Shelf (if active), High Shelf (if active), and the 2 biggest Bells (or top 4 overall), sorted by frequency
    tonal_bands.sort(key=lambda b: abs(float(b.get("gain_db", 0.0))), reverse=True)
    chosen_4 = sorted(tonal_bands[:4], key=lambda b: float(b["freq_hz"]))

    shape_map = {"low_shelf": "Low S", "bell": "Bell", "high_shelf": "High S"}
    for idx, b in enumerate(chosen_4, start=1):
        freq = float(np.clip(b["freq_hz"], 20.0, 20000.0))
        gain = float(np.clip(b["gain_db"], -12.0, 12.0))
        q_val = float(np.clip(b.get("q", 0.71), 0.2, 4.0))
        b_type = shape_map.get(b["type"], "Bell")
        _set_param_safe(plug, f"band_{idx}_active", True)
        _set_param_safe(plug, f"band_{idx}_type", b_type)
        _set_param_safe(plug, f"band_{idx}_frequency_hz", freq)
        _set_param_safe(plug, f"band_{idx}_gain_db", gain)
        _set_param_safe(plug, f"band_{idx}_q", q_val)
        applied["bands"].append(
            {"slot": idx, "type": b["type"], "tdr_shape": b_type, "freq_hz": round(freq, 1), "gain_db": round(gain, 2), "q": round(q_val, 2)}
        )

    # Optional wideband bus compression right inside TDR Nova
    if comp_cfg and comp_cfg.get("enabled"):
        _set_param_safe(plug, "wide_band_dyn", True)
        _set_param_safe(plug, "wide_band_threshold_db", float(np.clip(comp_cfg["threshold_db"], -45.0, -1.0)))
        _set_param_safe(plug, "wide_band_ratio", float(np.clip(comp_cfg["ratio"], 1.1, 8.0)))
        _set_param_safe(plug, "wide_band_attack_ms", float(np.clip(comp_cfg["attack_ms"], 1.0, 120.0)))
        _set_param_safe(plug, "wide_band_release_ms", float(np.clip(comp_cfg["release_ms"], 30.0, 600.0)))
        _set_param_safe(plug, "wide_band_gain_db", float(np.clip(comp_cfg.get("makeup_db", 0.0), -6.0, 12.0)))
        applied["comp"] = dict(comp_cfg)

    live_xml, juce_state = extract_tdr_nova_xml_and_juce_state(plug)
    applied["live_xml"] = live_xml
    applied["juce_state"] = juce_state
    applied["vstpreset_bytes"] = extract_vstpreset_bytes(plug)
    return plug, applied


def _pick_active_snippet(audio: np.ndarray, sr: int, seconds: float = 4.0) -> np.ndarray:
    """Grab the loudest continuous `seconds`-long stereo window for fast compressor GR calibration."""
    n = audio.shape[0]
    win = min(n, max(sr // 2, int(round(sr * seconds))))
    if n <= win:
        return np.ascontiguousarray(audio, dtype=np.float32)
    step = max(sr // 2, win // 4)
    best_s = 0
    best_e = -1.0
    mono = audio.mean(axis=1)
    for s0 in range(0, n - win + 1, step):
        e = float(np.mean(mono[s0 : s0 + win] ** 2))
        if e > best_e:
            best_e = e
            best_s = s0
    return np.ascontiguousarray(audio[best_s : best_s + win], dtype=np.float32)


def _rms_db(x: np.ndarray) -> float:
    val = float(np.sqrt(np.mean(x.astype(np.float64) ** 2) + 1e-12))
    return 20.0 * float(np.log10(max(val, 1e-9)))


def _closest_choice(target: float, options: list[tuple[float, Any]]) -> Any:
    return min(options, key=lambda pair: abs(pair[0] - target))[1]


def build_uad_compressor_plugin(
    bus_name: str,
    comp_cfg: dict[str, Any],
    sample_audio: np.ndarray,
    sr: int,
) -> tuple[Optional[Any], dict[str, Any], Optional[bytes]]:
    """
    Load and auto-calibrate a UAD Native VST3 compressor:
      - Drums / Guitar -> UADx API 2500 Bus Compressor (`uaudio_api_2500.vst3`)
      - Bass / Keys / Sax / Horns -> UADx Teletronix LA-2A Silver (`uaudio_teletronix_la-2a_silver.vst3`)
    Iteratively dials threshold / peak reduction on a 4s active snippet to hit `target_gr_db` (~1.5-3.0 dB)
    with matched unity makeup gain, and extracts the JUCE `raw_state` for native Logic `.aupreset` export.
    Gracefully returns `(None, {"fallback_reason": ...}, None)` if iLok/Pace authorization is unavailable.
    """
    import pedalboard as pb

    use_api = bus_name in ("drums", "guitar", "master")
    plugin_key = "uad_api_2500" if use_api else "uad_la2a_silver"
    query = "uaudio_api_2500" if use_api else "uaudio_teletronix_la-2a_silver"
    path = find_plugin_path(query, prefer_format="VST3")
    if path is None:
        return None, {"fallback_reason": f"{query}.vst3 not installed"}, None

    try:
        plug = pb.load_plugin(str(path))
    except Exception as exc:
        return None, {"fallback_reason": f"Failed to load {path.name}: {exc}"}, None

    snippet = _pick_active_snippet(sample_audio, sr, seconds=3.5)
    in_rms = _rms_db(snippet)
    target_gr = float(np.clip(comp_cfg.get("target_gr_db", 2.0), 1.0, 4.0))

    # Quick authorization sanity check (if iLok daemon is blocked, UAD locks parameters & passes dry audio)
    if use_api:
        plug.parameters["threshold"].raw_value = 0.85
        if plug.parameters["threshold"].string_value.strip() == "10.0 dB":
            return None, {"fallback_reason": "UAD iLok authorization unavailable in this environment"}, None
        plug.parameters["threshold"].raw_value = 0.0
    else:
        plug.parameters["peak_reduct"].raw_value = 0.85
        if plug.parameters["peak_reduct"].string_value.strip() == "25":
            return None, {"fallback_reason": "UAD iLok authorization unavailable in this environment"}, None
        plug.parameters["peak_reduct"].raw_value = 0.0

    if use_api:
        # Configure musical API 2500 bus-glue topology
        _set_param_safe(plug, "master_bypass", False)
        _set_param_safe(plug, "power", True)
        _set_param_safe(plug, "bypass", "Off")
        _set_param_safe(plug, "comp_in", "In")
        _set_param_safe(plug, "gain_enable", True)
        plug.parameters["gain"].raw_value = 0.0  # manual makeup calibrated below
        _set_param_safe(plug, "knee", "Medium")
        _set_param_safe(plug, "thrust", "Med" if bus_name == "drums" else "Norm")
        _set_param_safe(plug, "type", "Old (FB)" if bus_name == "drums" else "New (FF)")
        _set_param_safe(plug, "l_r_link", "80%" if bus_name == "drums" else "100%")
        _set_param_safe(plug, "link_shape", "HP" if bus_name == "drums" else "Byp")
        _set_param_safe(plug, "headroom", 16.0)
        plug.parameters["mix"].raw_value = 1.0

        atk_val = _closest_choice(
            float(comp_cfg.get("attack_ms", 10.0)),
            [(0.03, 0.03), (0.1, 0.1), (0.3, 0.3), (1.0, 1.0), (3.0, 3.0), (10.0, 10.0), (30.0, 30.0)],
        )
        rat_val = _closest_choice(
            float(comp_cfg.get("ratio", 3.0)),
            [(1.5, "1.5:1"), (2.0, "2:1"), (3.0, "3:1"), (4.0, "4:1"), (6.0, "6:1")],
        )
        rel_val = _closest_choice(
            float(comp_cfg.get("release_ms", 100.0)) / 1000.0,
            [(0.05, ".05 s"), (0.1, "0.1 s"), (0.2, "0.2 s"), (0.5, "0.5 s"), (1.0, "1 s")],
        )
        _set_param_safe(plug, "attack", atk_val)
        _set_param_safe(plug, "ratio", rat_val)
        _set_param_safe(plug, "release", rel_val)

        # Measure dry pass (threshold at +10 dB = raw_value 0.0) to account for transformer calibration
        plug.parameters["threshold"].raw_value = 0.0
        base_rms = _rms_db(plug(snippet, sr))

        # Binary search threshold raw_value in [0.05, 0.98] for target_gr dB of RMS reduction
        lo, hi = 0.05, 0.98
        best_rv = 0.5
        best_gr = 0.0
        for _ in range(7):
            mid = 0.5 * (lo + hi)
            plug.parameters["threshold"].raw_value = mid
            gr = base_rms - _rms_db(plug(snippet, sr))
            best_rv, best_gr = mid, gr
            if gr < target_gr:
                lo = mid
            else:
                hi = mid
        plug.parameters["threshold"].raw_value = best_rv

        # Match output makeup gain smoothly (API 2500 gain raw_value sweeps 0..24 dB)
        makeup_needed = float(np.clip(in_rms - _rms_db(plug(snippet, sr)), 0.0, 6.0))
        # Binary search gain raw_value in [0.0, 0.35] so output matches input RMS within 0.15 dB
        glo, ghi = 0.0, 0.35
        for _ in range(6):
            gmid = 0.5 * (glo + ghi)
            plug.parameters["gain"].raw_value = gmid
            cur_out = _rms_db(plug(snippet, sr))
            if cur_out < in_rms:
                glo = gmid
            else:
                ghi = gmid

        juce_state = extract_vst3_icomponent_bytes(plug)
        applied = {
            "engine": "uad",
            "plugin_key": plugin_key,
            "plugin_name": PLUGIN_AU_META[plugin_key]["display_name"],
            "plugin_path": str(path),
            "threshold": plug.parameters["threshold"].string_value,
            "ratio": plug.parameters["ratio"].string_value,
            "attack": plug.parameters["attack"].string_value,
            "release": plug.parameters["release"].string_value,
            "knee": plug.parameters["knee"].string_value,
            "thrust": plug.parameters["thrust"].string_value,
            "type": plug.parameters["type"].string_value,
            "gain": plug.parameters["gain"].string_value,
            "measured_gr_db": round(float(best_gr), 2),
            "vstpreset_bytes": extract_vstpreset_bytes(plug),
        }
        return plug, applied, juce_state

    # UADx Teletronix LA-2A Silver (Bass / Keys / Sax)
    _set_param_safe(plug, "master_bypass", False)
    _set_param_safe(plug, "power", True)
    _set_param_safe(plug, "comp_limit", "Comp")
    plug.parameters["mix"].raw_value = 1.0
    plug.parameters["peak_reduct"].raw_value = 0.0
    plug.parameters["gain"].raw_value = 0.32  # near unity baseline

    # First calibrate unity gain with peak_reduct = 0
    glo, ghi = 0.05, 0.65
    for _ in range(6):
        gmid = 0.5 * (glo + ghi)
        plug.parameters["gain"].raw_value = gmid
        if _rms_db(plug(snippet, sr)) < in_rms:
            glo = gmid
        else:
            ghi = gmid
    unity_gain_rv = 0.5 * (glo + ghi)
    base_rms = _rms_db(plug(snippet, sr))

    # Binary search peak_reduct in [0.05, 0.90] to achieve target_gr dB
    lo, hi = 0.05, 0.90
    best_rv = 0.35
    best_gr = 0.0
    for _ in range(7):
        mid = 0.5 * (lo + hi)
        plug.parameters["peak_reduct"].raw_value = mid
        gr = base_rms - _rms_db(plug(snippet, sr))
        best_rv, best_gr = mid, gr
        if gr < target_gr:
            lo = mid
        else:
            hi = mid
    plug.parameters["peak_reduct"].raw_value = best_rv

    # Re-trim output gain to match input RMS cleanly
    glo, ghi = unity_gain_rv, min(0.85, unity_gain_rv + 0.30)
    for _ in range(6):
        gmid = 0.5 * (glo + ghi)
        plug.parameters["gain"].raw_value = gmid
        if _rms_db(plug(snippet, sr)) < in_rms:
            glo = gmid
        else:
            ghi = gmid

    juce_state = extract_vst3_icomponent_bytes(plug)
    applied = {
        "engine": "uad",
        "plugin_key": plugin_key,
        "plugin_name": PLUGIN_AU_META[plugin_key]["display_name"],
        "plugin_path": str(path),
        "mode": plug.parameters["comp_limit"].string_value,
        "peak_reduct": plug.parameters["peak_reduct"].string_value,
        "gain": plug.parameters["gain"].string_value,
        "measured_gr_db": round(float(best_gr), 2),
        "vstpreset_bytes": extract_vstpreset_bytes(plug),
    }
    return plug, applied, juce_state


def build_uad_pultec_plugin(
    bus_name: str,
    warmth: str = "subtle",
) -> tuple[Optional[Any], dict[str, Any], Optional[bytes]]:
    """
    Load & configure UADx Pultec EQP-1A for classic analog low-end sculpting + tube warmth:
      - Bass:  The classic 60 CPS Pultec trick (simultaneous Boost + Atten clears 140-200 Hz mud
               while tightening 60 Hz sub weight) + gentle 3 kHz finger articulation.
      - Drums: Subtle 60 CPS punch/tightness + broad 10 kHz silky air.
    Returns (plugin_or_None, applied_meta, juce_state_bytes).
    """
    import pedalboard as pb

    if bus_name not in ("bass", "drums") or warmth not in ("subtle", "warm"):
        return None, {}, None

    path = find_plugin_path("uaudio_pultec_eqp-1a", prefer_format="VST3")
    if path is None:
        return None, {"fallback_reason": "uaudio_pultec_eqp-1a.vst3 not installed"}, None

    try:
        plug = pb.load_plugin(str(path))
    except Exception as exc:
        return None, {"fallback_reason": f"Failed to load Pultec EQP-1A: {exc}"}, None

    # Authorization sanity check
    _set_param_safe(plug, "lf_boost", 2.0)
    if plug.parameters["lf_boost"].string_value.strip() == "0.00":
        return None, {"fallback_reason": "UAD iLok authorization unavailable in this environment"}, None

    scale = 1.0 if warmth == "subtle" else 1.35
    _set_param_safe(plug, "master_bypass", False)
    _set_param_safe(plug, "power", True)
    _set_param_safe(plug, "enable", "In")
    _set_param_safe(plug, "hf_atten", 0.0)

    if bus_name == "bass":
        # Tighter Pultec trick: slightly more Atten than Boost carves 140-200 Hz mud cleanly + 3 kHz clarity
        lf_b = round(1.5 * scale, 2)
        lf_a = round(2.2 * scale, 2)
        hf_b = round(1.5 * scale, 2)
        _set_param_safe(plug, "low_freq", "60 CPS")
        _set_param_safe(plug, "lf_boost", lf_b)
        _set_param_safe(plug, "lf_atten", lf_a)
        _set_param_safe(plug, "high_freq", "3 KCS")
        _set_param_safe(plug, "hf_boost", hf_b)
        _set_param_safe(plug, "hf_q", 5.5)
    else:  # drums
        lf_b = round(0.8 * scale, 2)
        lf_a = round(1.0 * scale, 2)
        hf_b = round(1.0 * scale, 2)
        _set_param_safe(plug, "low_freq", "60 CPS")
        _set_param_safe(plug, "lf_boost", lf_b)
        _set_param_safe(plug, "lf_atten", lf_a)
        _set_param_safe(plug, "high_freq", "10 KCS")
        _set_param_safe(plug, "hf_boost", hf_b)
        _set_param_safe(plug, "hf_q", 7.0)

    juce_state = extract_vst3_icomponent_bytes(plug)
    applied = {
        "plugin_key": "uad_pultec_eqp1a",
        "plugin_name": PLUGIN_AU_META["uad_pultec_eqp1a"]["display_name"],
        "low_freq": plug.parameters["low_freq"].string_value,
        "lf_boost": plug.parameters["lf_boost"].string_value.strip(),
        "lf_atten": plug.parameters["lf_atten"].string_value.strip(),
        "high_freq": plug.parameters["high_freq"].string_value,
        "hf_boost": plug.parameters["hf_boost"].string_value.strip(),
        "hf_q": plug.parameters["hf_q"].string_value.strip(),
        "vstpreset_bytes": extract_vstpreset_bytes(plug),
    }
    return plug, applied, juce_state


def build_uad_oxide_tape_plugin(
    bus_name: str,
    warmth: str = "subtle",
) -> tuple[Optional[Any], dict[str, Any], Optional[bytes]]:
    """
    Load & configure UADx Oxide Tape Recorder (15 IPS, CCIR, Repro) with whisper-subtle,
    gain-compensated drive on rhythm-section busses (Drums & Bass in 'subtle', all busses in 'warm').
    CCIR curve avoids NAB's low-mid head bump and keeps top-end clarity intact.
    """
    import pedalboard as pb

    if warmth not in ("subtle", "warm"):
        return None, {}, None
    # In 'subtle' mode, keep Guitar/Keys/Sax crisp and tape-free so low-mid tape head bumps don't stack!
    if warmth == "subtle" and bus_name not in ("drums", "bass"):
        return None, {}, None

    path = find_plugin_path("uaudio_oxide_tape", prefer_format="VST3")
    if path is None:
        return None, {"fallback_reason": "uaudio_oxide_tape.vst3 not installed"}, None

    try:
        plug = pb.load_plugin(str(path))
    except Exception as exc:
        return None, {"fallback_reason": f"Failed to load Oxide Tape: {exc}"}, None

    # Authorization sanity check
    _set_param_safe(plug, "input_level", 2.0)
    if plug.parameters["input_level"].string_value.strip() == "0.0 dB":
        return None, {"fallback_reason": "UAD iLok authorization unavailable in this environment"}, None

    # Whisper-light gain-compensated drive (CCIR keeps lows tight and highs open!)
    if bus_name in ("drums", "bass"):
        drive_db = 1.2 if warmth == "subtle" else 3.0
    else:
        drive_db = 1.0 if warmth == "subtle" else 2.0

    _set_param_safe(plug, "master_bypass", False)
    _set_param_safe(plug, "power", True)
    _set_param_safe(plug, "path_select", "Repro")
    _set_param_safe(plug, "ips", "15 IPS")
    _set_param_safe(plug, "emphasis_eq", "CCIR")
    _set_param_safe(plug, "noise_reduct", True)
    _set_param_safe(plug, "input_level", drive_db)
    _set_param_safe(plug, "output_level", -drive_db)

    juce_state = extract_vst3_icomponent_bytes(plug)
    applied = {
        "plugin_key": "uad_oxide_tape",
        "plugin_name": PLUGIN_AU_META["uad_oxide_tape"]["display_name"],
        "ips": plug.parameters["ips"].string_value,
        "emphasis_eq": plug.parameters["emphasis_eq"].string_value,
        "input_level": plug.parameters["input_level"].string_value,
        "output_level": plug.parameters["output_level"].string_value,
        "vstpreset_bytes": extract_vstpreset_bytes(plug),
    }
    return plug, applied, juce_state


def write_tdr_nova_xml_preset(path: Path, applied: dict[str, Any]) -> Path:
    """
    Write a standard TDR Nova v2.2.3 XML preset string that can be loaded directly into TDR Nova AU
    inside Logic Pro via Preset Menu -> 'Paste State'.
    When `applied` carries `live_xml` extracted directly from the live TDR Nova VST3 instance,
    that exact native XML is written verbatim (100% schema-accurate!).
    """
    live_xml = applied.get("live_xml")
    if isinstance(live_xml, str) and "<TDRNova" in live_xml:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(live_xml, encoding="utf-8")
        return path

    hp = applied.get("hp")
    lp = applied.get("lp")
    comp = applied.get("comp")
    bands = {b["slot"]: b for b in applied.get("bands", [])}

    shape_xml = {"low_shelf": "Low S", "bell": "Bell", "high_shelf": "High S"}
    attrs = [
        'bandSelected_1="On"',
        f'hpSelected_master="{"On" if hp else "Off"}"',
        f'hpActive_master="{"On" if hp else "Off"}"',
        f'hpFreq_master="{hp["freq_hz"] if hp else 15.0}"',
        f'hpType_master="{"12dB/oct" if (hp and hp.get("slope", 12) <= 12) else "24dB/oct"}"',
        f'lpSelected_master="{"On" if lp else "Off"}"',
        f'lpActive_master="{"On" if lp else "Off"}"',
        f'lpFreq_master="{lp["freq_hz"] if lp else 30000.0}"',
        'lpType_master="12dB/oct"',
        'eqAutoGainParam="Off"',
        'bypass_master="Off"',
        'dryMix_master="0.0"',
        'gain_master="0.0"',
    ]
    for slot in range(1, 5):
        b = bands.get(slot)
        if b:
            attrs.extend(
                [
                    f'bandActive_{slot}="On"',
                    f'bandGain_{slot}="{b["gain_db"]}"',
                    f'bandQ_{slot}="{b["q"]}"',
                    f'bandFreq_{slot}="{b["freq_hz"]}"',
                    f'bandType_{slot}="{shape_xml.get(b["type"], "Bell")}"',
                    f'bandDynActive_{slot}="Off"',
                ]
            )
        else:
            attrs.extend(
                [
                    f'bandActive_{slot}="Off"',
                    f'bandGain_{slot}="0.0"',
                    f'bandDynActive_{slot}="Off"',
                ]
            )

    if comp and comp.get("enabled"):
        attrs.extend(
            [
                'bandDynActive_wide="On"',
                f'bandDynThreshold_wide="{comp["threshold_db"]}"',
                f'bandDynRatio_wide="{comp["ratio"]}"',
                f'bandDynAttack_wide="{comp["attack_ms"]}"',
                f'bandDynRelease_wide="{comp["release_ms"]}"',
                f'bandGain_wide="{comp.get("makeup_db", 0.0)}"',
            ]
        )
    else:
        attrs.append('bandDynActive_wide="Off"')

    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n<TDRNova ' + " ".join(attrs) + "/>\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml_text, encoding="utf-8")
    return path


def try_export_aupreset(plugin_au_path: Path, applied_setter, preset_name: str, out_path: Path) -> Optional[Path]:
    """
    Attempt to load an AU plugin and write a native macOS `.aupreset` plist file directly.
    Gracefully returns None if AU hosting is restricted (e.g. inside a headless sandbox).
    """
    try:
        import pedalboard as pb

        if not plugin_au_path.exists():
            return None
        plug = pb.load_plugin(str(plugin_au_path))
        applied_setter(plug)
        raw = plug.raw_state
        if not raw:
            return None
        # Wrap raw AU state if it's already a plist, otherwise store raw bytes safely
        try:
            parsed = plistlib.loads(raw)
            if isinstance(parsed, dict):
                parsed["name"] = preset_name
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with open(out_path, "wb") as fh:
                    plistlib.dump(parsed, fh, fmt=plistlib.FMT_XML)
                return out_path
        except Exception:
            pass
    except Exception:
        return None
    return None
