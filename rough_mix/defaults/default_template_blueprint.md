# Stellar Theory Default — Universal Multi-Song Logic Pro & Multi-DAW Mix Template

- **Calibrated From (1 songs):** `Factory Live-Band Calibration (5-Song Average)`
- **Plugin Chain Style:** `TDR Nova` + `UAD` compression + `subtle` analog warmth (`Pultec EQP-1A` + `CCIR Oxide Tape` on rhythm section)
- **Target Master Headroom:** `-6.0 dBFS` True Peak (zero master limiter on rough mix)

## Quick Setup Checklist (5 Minutes, Zero Manual Knob Dialing)
1. Create a blank Logic Pro project and create one **Summing Track Stack** (`Track > Create Track Stack > Summing Stack`) for each instrument bus below (`Bass`, `Drums`, `Guitar`, `Keys`, `Sax`, plus optional `Strings` / `Percussion`).
2. Add the sub-tracks listed under each stack with their starting pan & fader trims (only 3 sub-tracks need simple stock utility plugins: `Gain` Phase Invert on `Bass Amp` / `Snare Bottom`, and `Noise Gate` on `Rack Tom` / `Floor Tom`).
3. On each **Summing Track Stack header track**, insert the plugins in the **exact top-to-bottom slot order** shown below and pick **`Stellar Theory Default → Stellar Theory Default - <Bus>`** from Logic's top plugin preset bar.
4. Create **1 Stereo Aux** (`Bus 10: Room / Plate`) and **Stereo Out** metering (Section at bottom).
5. Choose `File > Save as Template...` and name it **`Stellar Theory Rough Mix`**!

## At-a-Glance Bus Overview & Relative House Balance
| Summing Track Stack | Relative Bus Level | Bus Insert Order (Top → Bottom) | Preset to Load on Every Bus Plugin |
|---|---|---|---|
| **Bass** | `-0.0 dB` | 1. `UADx Pultec EQP-1A` → 2. `UADx Oxide Tape` → 3. `TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Bass` |
| **Drums** | `-2.0 dB` | 1. `UADx Pultec EQP-1A` → 2. `UADx Oxide Tape` → 3. `TDR Nova` → 4. `UADx API 2500 Bus Compressor` | `Stellar Theory Default → Stellar Theory Default - Drums` |
| **Guitar** | `-4.1 dB` | 1. `TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Guitar` |
| **Keys** | `-6.7 dB` | 1. `TDR Nova` → 2. `UADx LA-2A Silver Compressor` | `Stellar Theory Default → Stellar Theory Default - Keys` |
| **Percussion** | `-8.2 dB` | 1. `TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Percussion` |
| **Sax** | `-2.4 dB` | 1. `TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Sax` |
| **Strings** | `-2.6 dB` | 1. `TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Strings` |

---
## Bass Summing Track Stack
- **Tone Anchor:** `Factory live-band voicing`
- **Target Bus Balance:** `-0.0 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Bass` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Bass DI** | Mono | `C (0), 0.0 dB` | None (keep clean; optionally `Utility > Gain` at `0.0 dB` for trim) |
| **Bass Amp** | Mono | `C (0), -1.5 dB` | `Slot 1: Utility > Gain` (toggle **Phase Invert** while soloing Bass DI + Amp and keep whichever sounds fuller/deeper!) |

### B. `Bass` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Universal Audio (UADx) > UADx Pultec EQP-1A EQ` | `Stellar Theory Default → Stellar Theory Default - Bass` | Low `60 CPS` Boost `1.50` / Atten `2.20`, High `3 KCS` Boost `1.50` (BW `5.50`) |
| **Slot 2** | `Audio Units > Universal Audio (UADx) > UADx Oxide Tape Recorder` | `Stellar Theory Default → Stellar Theory Default - Bass` | `15 IPS` / `CCIR` / `Repro`, Input `1.2 dB`, Output `-1.2 dB` |
| **Slot 3** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Bass` | B1 `147.6 Hz` (`-1.2 dB`), B2 `286.4 Hz` (`+4.0 dB`), B3 `2658.2 Hz` (`-4.0 dB`), B4 `4200.0 Hz` (`-2.4 dB`), LPF `13500.0 Hz` |
- **Aux Send:** No reverb send (keep dry & tight)

#### Reference: `Stellar Theory Default - Bass` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| Band 1 | Low S | 147.6 Hz | -1.19 dB | 0.71 |
| Band 2 | Bell | 286.4 Hz | +4.00 dB | 1.33 |
| Band 3 | Bell | 2658.2 Hz | -4.00 dB | 0.90 |
| Band 4 | High S | 4200.0 Hz | -2.36 dB | 0.71 |
| LPF | Low-Pass (12 dB/oct) | 13500.0 Hz | — | — |

---
## Drums Summing Track Stack
- **Target Bus Balance:** `-2.0 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Drums` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Kick In** | Mono | `C (0), +3.0 dB` | None (kit-linked baseline) |
| **Kick Out** | Mono | `C (0), +1.5 dB` | `Slot 1: Utility > Gain` (check Phase Invert against Kick In; keep fuller low end) |
| **Snare Top** | Mono | `C (0), -2.5 dB` | None (nudge ±1–2 dB to taste per song) |
| **Snare Bottom** | Mono | `C (0), -10.0 dB` | `Slot 1: Utility > Gain` (**Phase Invert: ON** — flips 180° relative to Snare Top) |
| **Hi-Hat** | Mono | `L20, -6.5 dB` | None (optional `Channel EQ` 200 Hz High-Pass if snare bleed is heavy) |
| **Rack Tom** | Mono | `L16, -2.0 dB` | `Slot 1: Dynamics > Noise Gate` (Threshold ~`-28 dB`, Reduction `-14 dB`, Release `150 ms` — stops snare bleed between fills) |
| **Floor Tom** | Mono | `R26, -2.0 dB` | `Slot 1: Dynamics > Noise Gate` (Threshold ~`-28 dB`, Reduction `-14 dB`, Release `180 ms` — stops snare bleed between fills) |
| **OH Left** | Mono | `L46, -1.5 dB` | None |
| **OH Right** | Mono | `R45, -1.5 dB` | None |

### B. `Drums` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Universal Audio (UADx) > UADx Pultec EQP-1A EQ` | `Stellar Theory Default → Stellar Theory Default - Drums` | Low `60 CPS` Boost `0.80` / Atten `1.00`, High `10 KCS` Boost `1.00` (BW `7.00`) |
| **Slot 2** | `Audio Units > Universal Audio (UADx) > UADx Oxide Tape Recorder` | `Stellar Theory Default → Stellar Theory Default - Drums` | `15 IPS` / `CCIR` / `Repro`, Input `1.2 dB`, Output `-1.2 dB` |
| **Slot 3** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Drums` | B1 `45.0 Hz` (`-2.5 dB`), B2 `451.8 Hz` (`-4.0 dB`), B3 `1344.5 Hz` (`+1.0 dB`), B4 `6416.0 Hz` (`-4.0 dB`), LPF `15500.0 Hz` |
| **Slot 4** | `Audio Units > Universal Audio (UADx) > UADx API 2500 Bus Compressor` | `Stellar Theory Default → Stellar Theory Default - Drums` | Thr `-7.9 dB`, Ratio `2:1`, Atk `10 ms`, Rel `0.1 s`, Thrust `Med`, `Old (FB)`, Gain `1.4 dB` (~`1.79 dB` GR) |
- **Aux Send:** `Bus 10 (Plate/Room)` Send at `-20 dB` (raise to `-14 dB` for a bigger room; mute for tight old-school)

#### Reference: `Stellar Theory Default - Drums` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| Band 1 | Low S | 45.0 Hz | -2.46 dB | 0.71 |
| Band 2 | Bell | 451.8 Hz | -4.00 dB | 2.48 |
| Band 3 | Bell | 1344.5 Hz | +1.00 dB | 0.50 |
| Band 4 | High S | 6416.0 Hz | -4.00 dB | 0.71 |
| LPF | Low-Pass (12 dB/oct) | 15500.0 Hz | — | — |

---
## Guitar Summing Track Stack
- **Target Bus Balance:** `-4.1 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Guitar` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Guitar Amp L (or Main)** | Mono/Stereo | `L32 (or C if 1 track), 0.0 dB` | None |
| **Guitar Amp R (or Layer 2)** | Mono/Stereo | `R32, 0.0 dB` | None |
| **Guitar Dry DI *(if present)*** | Mono | `Muted` | Keep **Muted** if mic'd amp tracks are already present (reserve for re-amping) |

### B. `Guitar` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Guitar` | HPF `100.0 Hz`, B1 `145.0 Hz` (`+2.5 dB`), B2 `165.0 Hz` (`-4.0 dB`), B3 `1385.0 Hz` (`+4.0 dB`), B4 `4200.0 Hz` (`-4.0 dB`) |
- **Aux Send:** `Bus 10 (Plate/Room)` Send at `-22 dB`

#### Reference: `Stellar Theory Default - Guitar` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| HPF | High-Pass (12 dB/oct) | 100.0 Hz | — | — |
| Band 1 | Low S | 145.0 Hz | +2.50 dB | 0.71 |
| Band 2 | Bell | 165.0 Hz | -4.00 dB | 0.50 |
| Band 3 | Bell | 1385.0 Hz | +4.00 dB | 0.74 |
| Band 4 | High S | 4200.0 Hz | -4.00 dB | 0.71 |

---
## Keys Summing Track Stack
- **Target Bus Balance:** `-6.7 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Keys` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Keys 1 (Rhodes / Piano)** | Stereo | `C (or L18 if 2 tracks), 0.0 dB` | None |
| **Keys 2 (Lead / Pad / Organ)** | Stereo | `R18, 0.0 dB` | None |

### B. `Keys` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Keys` | HPF `100.0 Hz`, B1 `145.0 Hz` (`+4.0 dB`), B2 `176.0 Hz` (`-3.1 dB`), B3 `1289.8 Hz` (`+2.0 dB`), B4 `4736.1 Hz` (`+4.0 dB`) |
| **Slot 2** | `Audio Units > Universal Audio (UADx) > UADx LA-2A Silver Compressor` | `Stellar Theory Default → Stellar Theory Default - Keys` | Mode `Comp`, Peak Reduct `24`, Gain `23` (~`1.51 dB` GR) |
- **Aux Send:** Optional light `Bus 10` Send at `-26 dB` (if keys sound dry)

#### Reference: `Stellar Theory Default - Keys` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| HPF | High-Pass (12 dB/oct) | 100.0 Hz | — | — |
| Band 1 | Low S | 145.0 Hz | +4.00 dB | 0.71 |
| Band 2 | Bell | 176.0 Hz | -3.07 dB | 0.50 |
| Band 3 | Bell | 1289.8 Hz | +2.05 dB | 1.89 |
| Band 4 | High S | 4736.1 Hz | +4.00 dB | 0.71 |

---
## Percussion Summing Track Stack
- **Target Bus Balance:** `-8.2 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Percussion` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Percussion (Shaker / Tamb / Conga)** | Mono/Stereo | `L25–R25, 0.0 dB` | None |

### B. `Percussion` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Percussion` | HPF `100.0 Hz`, B1 `165.0 Hz` (`-4.0 dB`), B2 `180.0 Hz` (`-2.4 dB`), B3 `1443.3 Hz` (`+4.0 dB`), B4 `5020.1 Hz` (`-4.0 dB`), LPF `15500.0 Hz` |
- **Aux Send:** Optional light `Bus 10` Send to taste

#### Reference: `Stellar Theory Default - Percussion` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| HPF | High-Pass (12 dB/oct) | 100.0 Hz | — | — |
| Band 1 | Bell | 165.0 Hz | -4.00 dB | 0.53 |
| Band 2 | Low S | 180.0 Hz | -2.43 dB | 0.71 |
| Band 3 | Bell | 1443.3 Hz | +4.00 dB | 0.57 |
| Band 4 | High S | 5020.1 Hz | -4.00 dB | 0.71 |
| LPF | Low-Pass (12 dB/oct) | 15500.0 Hz | — | — |

---
## Sax Summing Track Stack
- **Target Bus Balance:** `-2.4 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Sax` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Alto / Tenor Sax** | Mono/Stereo | `C (0), 0.0 dB` | None |

### B. `Sax` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Sax` | HPF `100.0 Hz`, B1 `145.0 Hz` (`+3.8 dB`), B2 `699.0 Hz` (`+1.9 dB`), B3 `1336.0 Hz` (`+3.0 dB`), B4 `4200.0 Hz` (`-4.0 dB`), LPF `15500.0 Hz` |
- **Aux Send:** `Bus 10 (Plate/Room)` Send at `-18 dB`

#### Reference: `Stellar Theory Default - Sax` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| HPF | High-Pass (12 dB/oct) | 100.0 Hz | — | — |
| Band 1 | Low S | 145.0 Hz | +3.81 dB | 0.71 |
| Band 2 | Bell | 699.0 Hz | +1.89 dB | 2.50 |
| Band 3 | Bell | 1336.0 Hz | +3.00 dB | 1.91 |
| Band 4 | High S | 4200.0 Hz | -4.00 dB | 0.71 |
| LPF | Low-Pass (12 dB/oct) | 15500.0 Hz | — | — |

---
## Strings Summing Track Stack
- **Target Bus Balance:** `-2.6 dB` relative to loudest bus (Bass = `0.0 dB`)

### A. Individual Sub-Tracks Inside `Strings` Stack
| Track | Format | Starting Pan & Fader | Track-Level Plugins (Top → Bottom) |
|---|---|---|---|
| **Strings (Violin / Viola / Cello)** | Mono/Stereo | `Spread L25–R25, 0.0 dB` | None |

### B. `Strings` Stack Bus Inserts (Exact Top → Bottom Order)
| Slot | Plugin to Insert (AU Menu) | Preset to Load (Logic Top Bar) | Key Settings (Visual Sanity Check) |
|---|---|---|---|
| **Slot 1** | `Audio Units > Tokyo Dawn Labs > TDR Nova` | `Stellar Theory Default → Stellar Theory Default - Strings` | HPF `100.0 Hz`, B1 `145.0 Hz` (`+2.0 dB`), B2 `165.0 Hz` (`-4.0 dB`), B3 `4118.5 Hz` (`+4.0 dB`), B4 `4846.1 Hz` (`-2.0 dB`) |
- **Aux Send:** `Bus 10 (Plate/Room)` Send at `-16 dB`

#### Reference: `Stellar Theory Default - Strings` TDR Nova Bands (Auto-Loaded by Preset)
| Slot | Type | Freq (Hz) | Gain (dB) | Q |
|---|---|---|---|---|
| HPF | High-Pass (12 dB/oct) | 100.0 Hz | — | — |
| Band 1 | Low S | 145.0 Hz | +1.97 dB | 0.71 |
| Band 2 | Bell | 165.0 Hz | -4.00 dB | 0.50 |
| Band 3 | Bell | 4118.5 Hz | +4.00 dB | 1.23 |
| Band 4 | High S | 4846.1 Hz | -2.02 dB | 0.71 |

---
## Aux Reverb Return (`Bus 10: Stereo Plate / Room`)
Use ONE shared stereo reverb return so a single fader shifts your rough mix from **tight old-school** to **full & big**:
| Slot | Plugin to Insert | Recommended Starting Settings |
|---|---|---|
| **Slot 1** | `Audio Units > Universal Audio (UADx) > UADx Pure Plate Reverb` *(or `Arturia Rev PLATE-140` / Logic `ChromaVerb`)* | **100% Wet**, Decay `1.4–1.8 s`, Pre-Delay `20–30 ms`, Bass `-2 dB` |
| **Slot 2** | `EQ > Channel EQ` (Logic Stock) | **Low Cut (HPF) @ `250 Hz`** (12 dB/oct) + **High Cut (LPF) @ `8 kHz`** so reverb never muddies bass or fizzles cymbals |

---
## Stereo Out (Master Bus — Rough Mix Headroom)
Keep the Stereo Out **clean with NO limiter** so mastering has full transient headroom:
| Slot | Plugin to Insert | Purpose |
|---|---|---|
| **Slot 1** | `Utility > Gain` *(optional)* | Leave at `0.0 dB` (use only to trim overall mix peaks so loudest section hits **`-6.0 dBFS` True Peak**) |
| **Slot 2** | `Audio Units > Goodhertz > Ghz Loudness 3` *(or Logic `Metering > Loudness Meter`)* | Metering only — check True Peak sits near **`-6.0 dBTP`** and Integrated LUFS sits around `-22` to `-18 LUFS` |
