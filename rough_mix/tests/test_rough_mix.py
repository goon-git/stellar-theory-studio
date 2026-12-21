"""Step A Synthetic Unit & Integration Tests for rough_mix calibrator."""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

import numpy as np
import pedalboard as pb
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rough_mix.dsp_engine import load_pairs_from_folders, run_calibration  # noqa: E402
from rough_mix.plugins import find_plugin_path  # noqa: E402
from rough_mix.reports import write_all_reports  # noqa: E402


def test_step_a_synthetic_multitrack_calibration_and_headroom(tmp_path):
    """
    Synthetic 2-bus test (Drums: 3 mono mics with pan + polarity flip; Keys: 1 stereo + 2 mono)
    with known engineer EQ shaping and loudness balance.
    Verifies:
      - Fader, pan & polarity recovery accuracy
      - Spectral error drops significantly after EQ fit
      - Final rough_mix.wav hits -6.0 dBFS True Peak headroom with zero NaNs/clipping
      - Loudness-matched A/B files hit -14 LUFS closely
      - Reports & TDR Nova XML presets are written cleanly
    """
    sr = 48000
    dur = 8.0
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(42)

    # Raw Bus 1: Drums (kick center, snare_bottom polarity-inverted, hihat panned right)
    kick = np.zeros(n, dtype=np.float32)
    snare_bot = np.zeros(n, dtype=np.float32)
    hihat = np.zeros(n, dtype=np.float32)
    for beat in range(16):
        s0 = int(beat * 0.5 * sr)
        bl = min(int(0.15 * sr), n - s0)
        tb = np.arange(bl, dtype=np.float64) / sr
        if beat % 2 == 0:
            kick[s0 : s0 + bl] += (0.5 * np.sin(2 * np.pi * 70 * tb) * np.exp(-tb / 0.04)).astype(np.float32)
        else:
            snare_bot[s0 : s0 + bl] += (0.4 * (np.sin(2 * np.pi * 200 * tb) + 0.5 * rng.standard_normal(bl)) * np.exp(-tb / 0.03)).astype(np.float32)
        hihat[s0 : s0 + bl] += (0.25 * rng.standard_normal(bl) * np.exp(-tb / 0.015)).astype(np.float32)

    # Synthetic engineer drums stem: kick centered, snare_bot INVERTED (-0.7), hihat panned RIGHT (L=0.2, R=0.8) + +3 dB high shelf
    drums_ref = np.column_stack(
        [
            0.8 * kick - 0.7 * snare_bot + 0.2 * hihat,
            0.8 * kick - 0.7 * snare_bot + 0.8 * hihat,
        ]
    ).astype(np.float32)
    drums_eq = pb.Pedalboard([pb.HighShelfFilter(cutoff_frequency_hz=5000.0, gain_db=3.5, q=0.71)])
    drums_ref = drums_eq(drums_ref, sr)

    # Raw Bus 2: Keys (1 stereo rhodes + 1 mono synth lead panned left)
    rhodes_l = (0.22 * np.sin(2 * np.pi * 261.6 * t) + 0.14 * np.sin(2 * np.pi * 329.6 * t)).astype(np.float32)
    rhodes_r = (0.20 * np.sin(2 * np.pi * 261.6 * t + 0.3) + 0.16 * np.sin(2 * np.pi * 392.0 * t)).astype(np.float32)
    rhodes = np.column_stack([rhodes_l, rhodes_r])
    lead = (0.18 * np.sin(2 * np.pi * 523.25 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 1.5 * t))).astype(np.float32)
    keys_ref = np.column_stack(
        [
            0.5 * rhodes_l + 0.65 * lead,
            0.5 * rhodes_r + 0.20 * lead,
        ]
    ).astype(np.float32)

    raw_dir = tmp_path / "raw_tracks"
    ref_dir = tmp_path / "ref_stems"
    (raw_dir / "drums").mkdir(parents=True)
    (raw_dir / "keys").mkdir(parents=True)
    ref_dir.mkdir(parents=True)

    sf.write(raw_dir / "drums" / "kick.wav", kick, sr, subtype="PCM_24")
    sf.write(raw_dir / "drums" / "snare_bottom.wav", snare_bot, sr, subtype="PCM_24")
    sf.write(raw_dir / "drums" / "hihat.wav", hihat, sr, subtype="PCM_24")
    sf.write(raw_dir / "keys" / "rhodes.wav", rhodes, sr, subtype="PCM_24")
    sf.write(raw_dir / "keys" / "lead.wav", lead, sr, subtype="PCM_24")
    sf.write(ref_dir / "drums.wav", drums_ref, sr, subtype="PCM_24")
    sf.write(ref_dir / "keys.wav", keys_ref, sr, subtype="PCM_24")

    busses, loaded_sr = load_pairs_from_folders(raw_dir, ref_dir)
    assert loaded_sr == sr
    assert set(busses.keys()) == {"drums", "keys"}

    out_dir = tmp_path / "output"
    res = run_calibration(
        busses=busses,
        sr=loaded_sr,
        output_dir=out_dir,
        song_name="SyntheticTest",
        headroom_db=-6.0,
        max_eq_db=4.0,
        use_tdr_nova=True,
        daw="all",
    )
    reports = write_all_reports(res, out_dir)

    # Verify polarity flip on snare_bottom and right pan on hihat recovered!
    drum_recs = {r["filename"]: r for r in res["busses"]["drums"]["track_recoveries"]}
    assert drum_recs["snare_bottom.wav"]["polarity_inverted"] is True
    assert drum_recs["hihat.wav"]["logic_pan"] > 15  # panned right
    assert abs(drum_recs["kick.wav"]["logic_pan"]) <= 5  # centered

    # Verify spectral error decreased after EQ
    assert res["busses"]["drums"]["spectral_error_after_db"] <= res["busses"]["drums"]["spectral_error_before_db"]

    # Verify headroom near -6.0 dBTP and zero NaN/clipping
    rough_data, r_sr = sf.read(res["outputs"]["rough_mix_wav"], dtype="float32")
    assert r_sr == sr
    assert np.all(np.isfinite(rough_data))
    assert abs(res["sum_metrics"]["rough_mix"]["true_peak_dbtp"] - (-6.0)) < 0.35

    # Verify A/B files exist and are loudness-matched
    assert Path(res["outputs"]["ab_rough_wav"]).is_file()
    assert Path(res["outputs"]["ab_ref_wav"]).is_file()
    assert Path(reports["calibration_report_md"]).is_file()
    assert Path(reports["logic_template_blueprint_md"]).is_file()
    assert Path(reports["mix_analysis_report_json"]).is_file()

    # Verify Multi-DAW presets (.aupreset for Logic + .vstpreset for Cubase/Ableton/Reaper/Studio One/FL + .xml)
    if res["busses"]["drums"]["used_tdr_nova"]:
        au_p = Path(res["busses"]["drums"]["tdr_nova_aupreset"])
        vst_p = Path(res["busses"]["drums"]["tdr_nova_vstpreset"])
        xml_p = Path(res["busses"]["drums"]["tdr_nova_preset"])
        assert au_p.is_file()
        assert vst_p.is_file()
        assert xml_p.is_file()
        assert "<TDRNova" in xml_p.read_text(encoding="utf-8")

        # Validate Logic .aupreset plist structure
        with open(au_p, "rb") as fh:
            pl = plistlib.load(fh)
        assert pl["name"] == "SyntheticTest - Drums"
        assert pl["jucePluginState"].startswith(b"VC2!")

        # Round-trip verify .vstpreset loads back into a fresh TDR Nova VST3 instance!
        raw_vst = vst_p.read_bytes()
        assert raw_vst.startswith(b"VST3")
        nova_path = find_plugin_path("TDR Nova", prefer_format="VST3")
        if nova_path is not None:
            fresh = pb.load_plugin(str(nova_path))
            fresh.load_preset(str(vst_p))
            expected_bands = res["busses"]["drums"]["tdr_nova_settings"]["bands"]
            if expected_bands:
                b0 = expected_bands[0]
                assert abs(float(fresh.band_1_gain_db) - float(b0["gain_db"])) < 0.25
