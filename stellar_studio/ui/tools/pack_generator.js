/*
 * ST-10 — Pack Generator (Game Audio Packs + Sample / Playable Drum Kit Packs)
 * Phase 1: Exact BPM/Key catalog scanner + Seamless Game Audio Pack engine
 *          (Interactive Seam Audition & 1-Click Batch Export).
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function fmtSec(sec) {
    if (sec == null || !Number.isFinite(Number(sec))) return "0:00";
    const s = Math.max(0, Number(sec));
    const m = Math.floor(s / 60);
    const rem = (s - m * 60).toFixed(1).padStart(4, "0");
    return `${m}:${rem}`;
  }

  function mount(container, ctx) {
    let songs = []; // catalog entries enriched with { selected, analysis, activeCand, customStartBar, customBars }
    let inspectedIdx = -1;
    let activeJobId = null;
    let lastOutputFolder = "";
    let activeSubtab = "game";

    container.innerHTML = `
      <div class="gt-subtabs">
        <button type="button" class="gt-subtab active" data-subtab="game" data-tip="Generate seamless, reverb-tail-wrapped WAV + OGG game audio loops, Intro/Outro splits, and Calm (NoDrums) layers.">Game Audio Pack</button>
        <button type="button" class="gt-subtab" data-subtab="samples" data-tip="Phase 2: Stem loops, hybrid close-mic triggered velocity-layered drum kits (.sfz / .dspreset), and pitch-labeled one-notes.">Sample &amp; Drum Kit Pack</button>
      </div>

      <div id="pg-panel-game">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">1. Source Catalog or Single Song</h3>
            <span class="section-meta" id="pg-scan-meta">No source loaded</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="pg-source" data-tip="Point at a folder of songs (for example a Musiversal downloads folder), a single song folder, or any master WAV file. The last folder you scanned is remembered.">Catalog Folder or Master WAV</label>
              <div class="input-row">
                <input type="text" id="pg-source" placeholder="Song folder, catalog folder or master WAV" data-tip="Path to a master WAV, single song folder, or full catalog folder.">
                <button type="button" class="btn btn-primary" id="pg-scan" data-tip="Scan the path for masters, Quick Mix stems, drum close-mics, and MIDI/chart BPMs.">Scan</button>
              </div>
            </div>

            <div class="action-bar" style="margin-top: 8px;">
              <div class="action-left">
                <button type="button" class="btn" id="pg-pick-folder" data-tip="Pick a song folder or full catalog folder.">Pick Folder...</button>
                <button type="button" class="btn" id="pg-pick-file" data-tip="Pick a single mastered WAV file.">Pick WAV...</button>
                <button type="button" class="btn" id="pg-select-all" data-tip="Select all tracks with a master WAV.">Select All</button>
                <button type="button" class="btn" id="pg-select-none" data-tip="Clear all track selections.">Select None</button>
              </div>
            </div>

            <div id="pg-table-wrap" class="pg-table-wrap hidden" style="margin-top: 12px;">
              <table class="kv-table pg-table" id="pg-song-table"></table>
            </div>
            <div class="notice hidden" id="pg-scan-notice"></div>
          </div>
        </div>

        <div class="section hidden" id="pg-inspector">
          <div class="section-bar">
            <h3 class="section-heading" id="pg-insp-title">2. Loop Seam Inspector</h3>
            <span class="section-meta" id="pg-insp-meta">Ready</span>
          </div>
          <div class="section-body">
            <div class="field-hint" id="pg-sections-bar" style="margin-bottom: 10px;"></div>
            <div class="pg-cand-strip" id="pg-cand-strip"></div>

            <div class="form-grid" style="margin-top: 12px;">
              <div class="field">
                <label class="field-label" data-tip="Nudge loop start point forward or backward by 1 musical bar on the aligned beat grid.">Start Bar</label>
                <div class="input-row">
                  <button type="button" class="btn" id="pg-bar-prev" data-tip="Move loop start 1 bar earlier.">-1 Bar</button>
                  <input type="number" id="pg-start-bar" min="0" step="1" value="0" style="text-align:center;">
                  <button type="button" class="btn" id="pg-bar-next" data-tip="Move loop start 1 bar later.">+1 Bar</button>
                </div>
              </div>
              <div class="field">
                <label class="field-label" for="pg-insp-bars" data-tip="Number of bars in this track's seamless loop (auto-filled from detected 1-part or 2-part song form; adjust freely).">Loop Length (Bars)</label>
                <div class="input-row">
                  <button type="button" class="btn" id="pg-len-minus" data-tip="Shorten loop by 4 bars.">-4</button>
                  <input type="number" id="pg-insp-bars" min="2" max="64" step="1" value="16" style="text-align:center;">
                  <button type="button" class="btn" id="pg-len-plus" data-tip="Extend loop by 4 bars.">+4</button>
                </div>
              </div>
              <div class="field">
                <label class="field-label" for="pg-insp-tail" data-tip="Post-loop reverb/cymbal decay (in ms) folded onto the loop start so tails carry smoothly over the seam.">Tail-Wrap (ms)</label>
                <input type="number" id="pg-insp-tail" min="0" max="3000" step="100" value="1200">
              </div>
              <div class="field">
                <label class="field-label" for="pg-insp-mood" data-tip="Gameplay Setting placed FIRST in exported filenames per Unity/Fab convention (e.g. Exploration_Atacama_Loop.wav). Auto-recommended from acoustic intensity; change freely.">Gameplay Setting</label>
                <select id="pg-insp-mood">
                  <option value="exploration">Exploration</option>
                  <option value="battle">Battle</option>
                  <option value="menu">Menu</option>
                  <option value="town">Town</option>
                  <option value="boss">Boss</option>
                  <option value="other">Other</option>
                </select>
              </div>
            </div>

            <div class="pg-audition-bar" style="margin-top: 12px;">
              <button type="button" class="btn btn-primary" id="pg-play-seam" data-tip="Render and play a 6-second clip: [last 3s of loop] -> SEAM WRAP at 3.0s -> [first 3s of loop].">Play Seam Audition (6s)</button>
              <audio id="pg-audio" controls loop class="pg-audio"></audio>
              <span class="field-hint" id="pg-seam-info">Seam wrap hits at 0:03.0</span>
            </div>
            <div class="notice hidden" id="pg-insp-notice"></div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">3. Game Pack Export Settings</h3>
            <span class="section-meta" id="pg-state-meta">Idle</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="pg-outdir" data-tip="Destination folder for 01_Loops_WAV/, 02_Loops_OGG/, 03_Intro_Outro/, 04_Adaptive_Layers/, Tracklist.csv, and README.txt.">Output Folder</label>
              <div class="input-row">
                <input type="text" id="pg-outdir" placeholder="Auto: Stellar_Game_Pack/ next to first track">
                <button type="button" class="btn" id="pg-browse-out" data-tip="Choose output folder.">Browse...</button>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 10px;">
              <div class="field">
                <label class="field-label" for="pg-pack-name" data-tip="Pack title written into README.txt.">Pack Title</label>
                <input type="text" id="pg-pack-name" value="Game Music Pack">
              </div>
              <div class="field">
                <label class="field-label" for="pg-composer" data-tip="Your name or artist name, written into EULA_License.txt as the composer and licensing contact. Leave blank to leave it out.">Composer</label>
                <input type="text" id="pg-composer" value="" placeholder="Your name or artist name">
              </div>
              <div class="field">
                <label class="field-label" for="pg-prefix" data-tip="Leave blank for Setting-first filenames (e.g. Exploration_Atacama_Loop.wav — Unity/Fab best practice), or enter a short prefix if desired.">Optional Prefix</label>
                <input type="text" id="pg-prefix" value="" placeholder="None (Setting-first)">
              </div>
              <div class="field">
                <label class="field-label" for="pg-default-bars" data-tip="Auto targets the workshop 1–2 min A->B binary loop form per song using MIDI chart sections + audio structural boundaries. Or force a fixed bar length.">Default Loop Bars</label>
                <select id="pg-default-bars">
                  <option value="auto" selected>Auto (1–2 min By Sections)</option>
                  <option value="8">Fixed 8 Bars</option>
                  <option value="12">Fixed 12 Bars</option>
                  <option value="16">Fixed 16 Bars</option>
                  <option value="20">Fixed 20 Bars</option>
                  <option value="24">Fixed 24 Bars</option>
                  <option value="32">Fixed 32 Bars</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="pg-lufs" data-tip="Unity &amp; Fab workshop target: -14 to -12 LUFS integrated with strict <= -0.3 dB ceiling (-0.5 dB applied).">Target Loudness</label>
                <select id="pg-lufs">
                  <option value="-14" selected>-14 LUFS (Unity / Fab Standard)</option>
                  <option value="-13">-13 LUFS (Punchy / Balanced)</option>
                  <option value="-12">-12 LUFS (Action / High Energy)</option>
                  <option value="-16">-16 LUFS (Quiet / Ambient)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="pg-tail-ms" data-tip="Natural decay audio after the loop end folded back onto the loop start (ms). 1200ms is ideal for live acoustic drums &amp; reverb.">Tail-Wrap (ms)</label>
                <input type="number" id="pg-tail-ms" value="1200" min="0" max="3000" step="100">
              </div>
              <div class="field">
                <label class="field-label" for="pg-sr" data-tip="Output sample rate for exported WAV &amp; OGG files. 44.1 kHz is the standard game asset store default.">Sample Rate</label>
                <select id="pg-sr">
                  <option value="44100" selected>44.1 kHz (Standard)</option>
                  <option value="48000">48 kHz (Video / Unreal)</option>
                  <option value="0">Keep Original</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="pg-bitdepth" data-tip="PCM bit depth for exported WAV files. 16-bit (with subtle TPDF dither) is the standard game pack default; 24-bit keeps studio headroom.">WAV Bit Depth</label>
                <select id="pg-bitdepth">
                  <option value="16" selected>16-bit PCM (Standard)</option>
                  <option value="24">24-bit PCM (Hi-Res)</option>
                </select>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 12px;">
              <label class="check-row" data-tip="Export uncompressed WAV (44.1 kHz / 16-bit PCM) — mandatory for Unity Asset Store &amp; Fab."><input type="checkbox" id="pg-wav" checked><span>WAV (Unity / Fab Spec)</span></label>
              <label class="check-row" data-tip="Export full-length Non-Loop versions with clean natural endings in 02_Non_Loop/."><input type="checkbox" id="pg-nonloop" checked><span>Full Non-Loop Versions</span></label>
              <label class="check-row" data-tip="Export No_Drums alternate loop version in 03_Alternate_Versions/No_Drums/ (doubles scene versatility)."><input type="checkbox" id="pg-nodrums" checked><span>No Drums Version</span></label>
              <label class="check-row" data-tip="Export Drums_Only alternate loop version in 03_Alternate_Versions/Drums_Only/."><input type="checkbox" id="pg-drumsonly" checked><span>Drums Only Version</span></label>
              <label class="check-row" data-tip="Export No_Melody alternate loop version (when a lead track exists) in 03_Alternate_Versions/No_Melody/."><input type="checkbox" id="pg-nomelody" checked><span>No Melody Version</span></label>
              <label class="check-row" data-tip="Auto-generate Preview_Sampler_10s.wav (10 seconds per track, strongest tracks first) + timestamps for your store preview video, plus EULA_License.txt and Store_Listing_Copy.txt."><input type="checkbox" id="pg-sampler" checked><span>10s Sampler + EULA + Copy</span></label>
              <label class="check-row" data-tip="Also export OGG Vorbis copies in 05_OGG_Web/ for smaller itch.io / Godot / web game builds."><input type="checkbox" id="pg-ogg"><span>Also Export OGG Vorbis</span></label>
              <label class="check-row" data-tip="Also export separate Intro &amp; Outro cues in 04_Intro_Outro/."><input type="checkbox" id="pg-io"><span>Intro &amp; Outro Splits</span></label>
            </div>

            <div class="action-bar" style="margin-top: 14px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="pg-run" data-tip="Export selected tracks (auto-analyzing any unreviewed tracks for fast 1-click batching).">Generate Game Pack</button>
                <button type="button" class="btn btn-danger hidden" id="pg-cancel" data-tip="Cancel the batch export after the current track.">Cancel</button>
                <button type="button" class="btn hidden" id="pg-reveal" data-tip="Open the generated Game Pack folder in Finder.">Open Pack Folder</button>
              </div>
              <span class="field-hint" id="pg-sel-summary">0 tracks selected</span>
            </div>

            <div class="meter-wrap">
              <div class="meter-track"><div class="meter-fill" id="pg-meter"></div></div>
              <div class="meter-label">
                <span id="pg-status">Ready.</span>
                <span id="pg-pct">0%</span>
              </div>
            </div>

            <div class="notice hidden" id="pg-notice"></div>
          </div>
        </div>
      </div>

      <div id="pg-panel-samples" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">1. Playable Drum Kit &amp; Sample Settings</h3>
            <span class="section-meta" id="sp-catalog-meta">0 songs loaded</span>
          </div>
          <div class="section-body">
            <div class="notice warn" id="pg-samples-readiness" style="margin-top:0; margin-bottom:12px;">Scan your catalog on the Game Audio Pack tab (or click Scan Catalog below) to load stems and close-mic drum kits.</div>

            <div class="action-bar" style="padding-top:0; margin-bottom:12px;">
              <div class="action-left">
                <button type="button" class="btn" id="sp-quick-scan" data-tip="Scan the path entered on the Game Audio Pack tab (or the last folder you scanned) for stems &amp; drum close-mics.">Scan Catalog</button>
                <button type="button" class="btn" id="sp-browse-folder" data-tip="Pick a single song folder or full catalog folder.">Pick Folder...</button>
              </div>
            </div>

            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="sp-drum-src" data-tip="Hybrid uses comped close mics inside QuickMix_AudioFiles.zip as accurate onset/isolation triggers, then slices isolated hits out of the pro-mixed Drums Stem.wav.">Drum Audio Source</label>
                <select id="sp-drum-src">
                  <option value="hybrid_mixed" selected>Hybrid: Close-Mic Trigger -> Mixed Drums</option>
                  <option value="close_mic_polished">Polished Close-Mics (+ Overheads)</option>
                  <option value="close_mic_dry">Dry Close-Mics (Raw)</option>
                  <option value="stereo_stem">Stereo Drum Stem Only</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-kit-group" data-tip="Pool by Drummer combines all selected songs from the same drummer (e.g. your session drummer) into one deep multi-velocity kit — great for playing in Logic Pro or on an e-kit!">Drum Kit Grouping</label>
                <select id="sp-kit-group">
                  <option value="by_drummer" selected>Pool by Drummer (Signature Kits)</option>
                  <option value="per_song">One Kit Per Song</option>
                  <option value="combined">Combined Mega Kit</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-vel" data-tip="Maximum real velocity tiers per drum piece (Soft / Med / Hard). Never fakes layers when fewer clean hits exist.">Velocity Layers</label>
                <select id="sp-vel">
                  <option value="1">1 Layer (Single)</option>
                  <option value="2">2 Layers (Soft / Hard)</option>
                  <option value="3" selected>3 Layers (Soft / Med / Hard)</option>
                  <option value="4">4 Layers (Soft -> Hard)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-rr" data-tip="Alternating round-robin samples per velocity tier so rapid hits sound natural instead of machine-gunning.">Round Robins</label>
                <select id="sp-rr">
                  <option value="1">1 (No RR)</option>
                  <option value="2">2 Round Robins</option>
                  <option value="3" selected>3 Round Robins</option>
                  <option value="4">4 Round Robins</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-dyn" data-tip="Playable Kit preserves natural Soft vs Hard loudness for MIDI keyboards &amp; e-kits. Peak-Normalized makes every hit -1 dBFS for sample browsers.">Drum Kit Dynamics</label>
                <select id="sp-dyn">
                  <option value="playable" selected>Playable Kit (Natural Dynamics)</option>
                  <option value="normalized">One-Shot Browser (-1 dBFS Each)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-bars" data-tip="Bar length for extracted drum breaks, bass, guitar, keys, and melodic loops.">Stem Loop Length</label>
                <select id="sp-bars">
                  <option value="2">2 Bars</option>
                  <option value="4" selected>4 Bars</option>
                  <option value="8">8 Bars</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-sr" data-tip="Output sample rate for all exported WAV loops, one-notes, and drum kit samples.">Sample Rate</label>
                <select id="sp-sr">
                  <option value="44100" selected>44.1 kHz (Standard)</option>
                  <option value="48000">48 kHz</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="sp-bits" data-tip="PCM bit depth for exported WAV files.">WAV Bit Depth</label>
                <select id="sp-bits">
                  <option value="16" selected>16-bit PCM (Standard)</option>
                  <option value="24">24-bit PCM (Hi-Res)</option>
                </select>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 12px;">
              <label class="check-row" data-tip="Extract multi-velocity, round-robin GM drum kits with Hi-Hat choke groups."><input type="checkbox" id="sp-inc-kit" checked><span>Playable GM Drum Kits</span></label>
              <label class="check-row" data-tip="Auto-generate .sfz (Sforzando AU) &amp; .dspreset (Decent Sampler AU) instruments ready for Logic Pro."><input type="checkbox" id="sp-inc-inst" checked><span>Export .sfz + .dspreset</span></label>
              <label class="check-row" data-tip="Extract deduplicated beat-grid loops from Drums, Bass, Guitar, Keys, and Lead stems."><input type="checkbox" id="sp-inc-loops" checked><span>Stem Loops</span></label>
              <label class="check-row" data-tip="Extract pitch-labeled single notes (e.g. A4, D2) and chord stabs from melodic/harmonic stems."><input type="checkbox" id="sp-inc-notes" checked><span>One-Notes &amp; Chord Stabs</span></label>
            </div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">2. Interactive Sample Audition &amp; Cherry-Pick</h3>
            <span class="section-meta" id="sp-insp-meta">Optional — or skip straight to 1-Click Batch</span>
          </div>
          <div class="section-body">
            <div class="input-row">
              <select id="sp-insp-song" data-tip="Choose any scanned song to extract and preview its drum hits, stem loops, and one-notes before exporting."></select>
              <button type="button" class="btn" id="sp-inspect-btn" data-tip="Extract candidates for the selected song so you can audition and check/uncheck items.">Inspect &amp; Audition</button>
            </div>

            <div id="sp-review-wrap" class="hidden" style="margin-top: 12px;">
              <div class="pg-audition-bar" style="margin-bottom: 10px;">
                <div class="seg-group" id="sp-filter-group">
                  <button type="button" class="seg-btn active" data-sp-filter="all">All</button>
                  <button type="button" class="seg-btn" data-sp-filter="drums">Drum Kit</button>
                  <button type="button" class="seg-btn" data-sp-filter="loops">Loops</button>
                  <button type="button" class="seg-btn" data-sp-filter="notes">One-Notes</button>
                </div>
                <audio id="sp-audio" controls class="pg-audio"></audio>
                <span class="field-hint" id="sp-approved-count"></span>
              </div>

              <div class="pg-table-wrap">
                <table class="kv-table pg-table" id="sp-cand-table"></table>
              </div>
            </div>
            <div class="notice hidden" id="sp-insp-notice"></div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">3. Export Sample &amp; Drum Kit Pack</h3>
            <span class="section-meta" id="sp-state-meta">Idle</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="sp-outdir" data-tip="Destination folder for 01_Drum_Breaks/ .. 06_Playable_Drum_Kits/, Pack_Manifest.csv, and README.txt.">Output Folder</label>
              <div class="input-row">
                <input type="text" id="sp-outdir" placeholder="Auto: Stellar_Sample_Pack/ next to first song">
                <button type="button" class="btn" id="sp-browse-out" data-tip="Choose Sample Pack output folder.">Browse...</button>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 10px;">
              <div class="field">
                <label class="field-label" for="sp-pack-name" data-tip="Pack title written into README.txt.">Pack Title</label>
                <input type="text" id="sp-pack-name" value="Sample &amp; Drum Kit Pack">
              </div>
              <div class="field">
                <label class="field-label" for="sp-prefix" data-tip="Filename prefix on exported samples &amp; drum kits.">Filename Prefix</label>
                <input type="text" id="sp-prefix" value="ST">
              </div>
            </div>

            <div class="action-bar" style="margin-top: 14px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="sp-run-batch" data-tip="Export all selected songs from the catalog (1-Click Batch Mode).">Generate Sample &amp; Drum Kit Pack</button>
                <button type="button" class="btn hidden" id="sp-run-approved" data-tip="Export ONLY the checked items from the currently inspected song.">Export Approved Only</button>
                <button type="button" class="btn btn-danger hidden" id="sp-cancel" data-tip="Cancel export after the current song.">Cancel</button>
                <button type="button" class="btn hidden" id="sp-reveal" data-tip="Open the generated Sample Pack folder in Finder.">Open Pack Folder</button>
              </div>
              <span class="field-hint" id="sp-sel-summary">0 songs selected</span>
            </div>

            <div class="meter-wrap">
              <div class="meter-track"><div class="meter-fill" id="sp-meter"></div></div>
              <div class="meter-label">
                <span id="sp-status">Ready.</span>
                <span id="sp-pct">0%</span>
              </div>
            </div>
            <div class="notice hidden" id="sp-notice"></div>
          </div>
        </div>
      </div>
    `;

    const sourceInput = container.querySelector("#pg-source");
    const scanMeta = container.querySelector("#pg-scan-meta");
    const tableWrap = container.querySelector("#pg-table-wrap");
    const songTable = container.querySelector("#pg-song-table");
    const scanNotice = container.querySelector("#pg-scan-notice");
    const LAST_SOURCE_KEY = "stellar.packGenerator.lastSource";
    const selSummary = container.querySelector("#pg-sel-summary");
    const samplesReadiness = container.querySelector("#pg-samples-readiness");

    const inspector = container.querySelector("#pg-inspector");
    const inspTitle = container.querySelector("#pg-insp-title");
    const inspMeta = container.querySelector("#pg-insp-meta");
    const sectionsBar = container.querySelector("#pg-sections-bar");
    const candStrip = container.querySelector("#pg-cand-strip");
    const startBarInput = container.querySelector("#pg-start-bar");
    const inspBarsSel = container.querySelector("#pg-insp-bars");
    const inspTailInput = container.querySelector("#pg-insp-tail");
    const inspMoodSel = container.querySelector("#pg-insp-mood");
    const playSeamBtn = container.querySelector("#pg-play-seam");
    const audioEl = container.querySelector("#pg-audio");
    const seamInfo = container.querySelector("#pg-seam-info");
    const inspNotice = container.querySelector("#pg-insp-notice");

    const outDirInput = container.querySelector("#pg-outdir");
    const runBtn = container.querySelector("#pg-run");
    const cancelBtn = container.querySelector("#pg-cancel");
    const revealBtn = container.querySelector("#pg-reveal");
    const meterFill = container.querySelector("#pg-meter");
    const statusEl = container.querySelector("#pg-status");
    const pctEl = container.querySelector("#pg-pct");
    const stateMeta = container.querySelector("#pg-state-meta");
    const noticeEl = container.querySelector("#pg-notice");

    function showNotice(el, kind, text) {
      el.className = `notice ${kind}`;
      el.textContent = text;
    }

    function hideNotice(el) {
      el.className = "notice hidden";
      el.textContent = "";
    }

    function setRunning(running) {
      runBtn.disabled = running;
      cancelBtn.classList.toggle("hidden", !running);
      stateMeta.textContent = running ? "Running" : "Idle";
    }

    // Subtab switcher
    container.querySelectorAll("[data-subtab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSubtab = btn.dataset.subtab;
        container.querySelectorAll("[data-subtab]").forEach((b) => {
          b.classList.toggle("active", b.dataset.subtab === activeSubtab);
        });
        container.querySelector("#pg-panel-game").classList.toggle("hidden", activeSubtab !== "game");
        container.querySelector("#pg-panel-samples").classList.toggle("hidden", activeSubtab !== "samples");
      });
    });

    // Start from the last folder scanned (or STELLAR_CATALOG_DIR, if set).
    function restoreLastSource() {
      let last = "";
      try { last = localStorage.getItem(LAST_SOURCE_KEY) || ""; } catch (_) { /* storage unavailable */ }
      const env = ctx.getEnv && ctx.getEnv();
      if (!sourceInput.value.trim()) sourceInput.value = last || (env && env.default_catalog_path) || "";
    }
    restoreLastSource();
    setTimeout(checkDefaultCatalog, 600);

    function updateSelectionSummary() {
      const selectedCount = songs.filter((s) => s.selected && s.master_wav).length;
      selSummary.textContent = `${selectedCount} of ${songs.length} track(s) selected`;
      const spSel = container.querySelector("#sp-sel-summary");
      const spCatMeta = container.querySelector("#sp-catalog-meta");
      const spSongSel = container.querySelector("#sp-insp-song");
      const stemSongs = songs.filter((s) => s.has_stems).length;
      const micSongs = songs.filter((s) => s.has_drum_mics).length;
      const sampleEligible = songs.filter((s) => s.selected && (s.has_stems || s.has_drum_mics)).length;
      if (spSel) spSel.textContent = `${sampleEligible} selected song(s) w/ stems or drum mics`;
      if (spCatMeta) spCatMeta.textContent = `${songs.length} song(s) · ${stemSongs} w/ stems · ${micSongs} w/ close-mics`;
      if (songs.length > 0) {
        samplesReadiness.className = "notice ok";
        samplesReadiness.textContent =
          `Catalog loaded: ${songs.length} song(s) — ${stemSongs} with Quick Mix stems, ${micSongs} with comped close-mic drum kits ready for GM .sfz & .dspreset export.`;
      }
      if (spSongSel) {
        const prev = spSongSel.value;
        spSongSel.innerHTML = "";
        songs
          .filter((s) => s.has_stems || s.has_drum_mics)
          .forEach((s) => {
            const opt = document.createElement("option");
            opt.value = s.name;
            opt.textContent = `${s.name}${s.drummer ? ` (${s.drummer})` : ""} — ${s.stem_count} stems, ${s.close_mic_count} mics`;
            spSongSel.appendChild(opt);
          });
        if (prev && Array.from(spSongSel.options).some((o) => o.value === prev)) {
          spSongSel.value = prev;
        }
      }
    }

    function currentLoopBounds(song) {
      if (!song.analysis) return null;
      const barOffset = song.analysis.bar_offset_sec || 0;
      const barSec = song.analysis.bar_sec || 2.0;
      const startBar = Math.max(0, Number(song.customStartBar || 0));
      const bars = Math.max(2, Number(song.customBars || 16));
      const startSec = barOffset + startBar * barSec;
      const endSec = Math.min(song.analysis.duration_sec, startSec + bars * barSec);
      return { startBar, bars, startSec, endSec, durationSec: Math.max(0.1, endSec - startSec) };
    }

    function renderSongTable() {
      if (!songs.length) {
        tableWrap.classList.add("hidden");
        updateSelectionSummary();
        return;
      }
      tableWrap.classList.remove("hidden");
      songTable.innerHTML =
        "<tr><th>Use</th><th>Track</th><th>Category</th><th>BPM</th><th>Key</th><th>Assets</th><th>Loop</th><th>Action</th></tr>";

      songs.forEach((song, idx) => {
        const tr = document.createElement("tr");
        if (idx === inspectedIdx) tr.className = "pg-row-active";

        // Checkbox
        const tdUse = document.createElement("td");
        tdUse.style.textAlign = "center";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(song.selected && song.master_wav);
        chk.disabled = !song.master_wav;
        chk.style.accentColor = "var(--st-amber)";
        chk.addEventListener("change", () => {
          song.selected = chk.checked;
          updateSelectionSummary();
        });
        tdUse.appendChild(chk);

        // Name
        const tdName = document.createElement("td");
        tdName.style.fontWeight = "600";
        tdName.style.color = "var(--st-text-bright)";
        tdName.textContent = song.name;
        if (song.has_tempo_change) {
          const warn = document.createElement("span");
          warn.className = "pg-badge warn";
          warn.textContent = "Tempo Shift";
          warn.dataset.tip = "Mid-song tempo change detected — inspect loop seam to pick a steady section.";
          tdName.appendChild(document.createTextNode(" "));
          tdName.appendChild(warn);
        }

        // Category (Exploration / Battle / Other — Auto until analyzed or manually set)
        const tdMood = document.createElement("td");
        const moodSel = document.createElement("select");
        moodSel.className = "pg-inline-select";
        moodSel.innerHTML =
          '<option value="auto">Auto</option>' +
          '<option value="exploration">Exploration</option>' +
          '<option value="battle">Battle</option>' +
          '<option value="menu">Menu</option>' +
          '<option value="town">Town</option>' +
          '<option value="boss">Boss</option>' +
          '<option value="other">Other</option>';
        moodSel.value = song.mood || "auto";
        moodSel.dataset.tip = song.recommendedMood
          ? `Recommended: ${song.recommendedMood.toUpperCase()} — included in exported filenames.`
          : "Auto-classified as Exploration or Battle on analyze/export, or pick manually.";
        moodSel.addEventListener("change", () => {
          song.mood = moodSel.value;
          if (idx === inspectedIdx && song.mood !== "auto") {
            inspMoodSel.value = song.mood;
          }
        });
        tdMood.appendChild(moodSel);

        // BPM (editable)
        const tdBpm = document.createElement("td");
        const bpmIn = document.createElement("input");
        bpmIn.type = "number";
        bpmIn.step = "0.5";
        bpmIn.min = "40";
        bpmIn.max = "240";
        bpmIn.className = "pg-inline-input";
        bpmIn.placeholder = "Auto";
        bpmIn.value = song.bpm != null ? song.bpm : "";
        bpmIn.dataset.tip = `BPM source: ${(song.bpm_source || "audio").toUpperCase()}. Edit to override.`;
        bpmIn.addEventListener("change", () => {
          const v = parseFloat(bpmIn.value);
          song.bpm = Number.isFinite(v) && v > 0 ? v : null;
          song.bpm_source = song.bpm ? "manual" : "audio";
          song.analysis = null;
        });
        tdBpm.appendChild(bpmIn);
        if (song.bpm_source === "midi" || song.bpm_source === "chart") {
          const b = document.createElement("span");
          b.className = "pg-badge ok";
          b.textContent = song.bpm_source.toUpperCase();
          tdBpm.appendChild(document.createTextNode(" "));
          tdBpm.appendChild(b);
        }

        // Key (editable)
        const tdKey = document.createElement("td");
        const keyIn = document.createElement("input");
        keyIn.type = "text";
        keyIn.className = "pg-inline-input key";
        keyIn.placeholder = "Auto";
        keyIn.value = song.key || "";
        keyIn.addEventListener("change", () => {
          song.key = keyIn.value.trim() || null;
        });
        tdKey.appendChild(keyIn);

        // Assets summary
        const tdAssets = document.createElement("td");
        tdAssets.style.color = "var(--st-text-dim)";
        const tags = [];
        if (song.has_master) tags.push("MST");
        if (song.stem_count) tags.push(`${song.stem_count} stems`);
        if (song.close_mic_count) tags.push(`${song.close_mic_count} mics`);
        tdAssets.textContent = tags.join(" · ") || "No master";

        // Loop summary
        const tdLoop = document.createElement("td");
        const bounds = currentLoopBounds(song);
        if (bounds) {
          tdLoop.style.color = "var(--st-amber-lt)";
          tdLoop.textContent = `Bars ${bounds.startBar}–${bounds.startBar + bounds.bars} (${bounds.durationSec.toFixed(1)}s)`;
        } else {
          tdLoop.style.color = "var(--st-text-ghost)";
          tdLoop.textContent = "Auto on export";
        }

        // Action
        const tdAct = document.createElement("td");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "console-btn";
        btn.textContent = "Audition";
        btn.disabled = !song.master_wav;
        btn.dataset.tip = "Analyze BPM/key/seam candidates and audition the seamless loop wrap.";
        btn.addEventListener("click", () => openInspector(idx));
        tdAct.appendChild(btn);

        tr.append(tdUse, tdName, tdMood, tdBpm, tdKey, tdAssets, tdLoop, tdAct);
        songTable.appendChild(tr);
      });

      updateSelectionSummary();
    }

    function renderInspector() {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) {
        inspector.classList.add("hidden");
        return;
      }
      const song = songs[inspectedIdx];
      inspector.classList.remove("hidden");
      inspTitle.textContent = `2. Loop Seam Inspector — ${song.name}`;

      if (!song.analysis) {
        inspMeta.textContent = "Analyzing...";
        candStrip.innerHTML = "";
        return;
      }

      const a = song.analysis;
      const recMoodLabel = (a.recommended_mood || "exploration").replace(/^./, (c) => c.toUpperCase());
      const intPct = a.mood_intensity != null ? ` (${Math.round(a.mood_intensity * 100)}%)` : "";
      inspMeta.textContent = `${a.bpm} BPM | Key: ${a.key} | Rec: ${recMoodLabel}${intPct} · ${a.recommended_bars || song.customBars} bars`;
      startBarInput.value = String(song.customStartBar);
      startBarInput.max = String(Math.max(0, a.total_bars - 2));
      inspBarsSel.value = String(song.customBars);
      inspMoodSel.value = (song.mood && song.mood !== "auto") ? song.mood : (a.recommended_mood || "exploration");

      // Display detected sections (MIDI chart markers if present + audio structural form)
      const secParts = [];
      if (a.midi_sections && a.midi_sections.length) {
        const mTxt = a.midi_sections
          .map((s) => `${s.label}${s.bars ? ` (${s.bars}b)` : ""}`)
          .join(" -> ");
        secParts.push(`Chart/MIDI Form: ${mTxt}`);
      }
      if (a.sections && a.sections.length) {
        const aTxt = a.sections
          .map((s) => `${s.label} [${s.start_bar}–${s.end_bar}: ${s.bars}b]`)
          .join(" · ");
        secParts.push(`Audio Form: ${aTxt}`);
      }
      sectionsBar.textContent = secParts.join("   |   ");

      candStrip.innerHTML = "";
      (a.candidates || []).forEach((c) => {
        const btn = document.createElement("button");
        btn.type = "button";
        const isActive = Number(song.customStartBar) === c.start_bar && Number(song.customBars) === c.bars;
        btn.className = "seg-btn" + (isActive ? " active" : "");
        btn.style.border = "1px solid rgba(124,130,148,0.55)";
        const tag = c.section_label ? `${c.section_label} · ` : "";
        btn.textContent = `#${c.rank}: ${tag}Bars ${c.start_bar}–${c.end_bar} (${c.bars}b · ${c.duration_sec.toFixed(1)}s)`;
        btn.dataset.tip = `Start ${fmtSec(c.start_sec)} -> End ${fmtSec(c.end_sec)} | Seam similarity ${Math.round(c.seam_score * 100)}% | Energy ${Math.round(c.energy_score * 100)}%`;
        btn.addEventListener("click", () => {
          song.customStartBar = c.start_bar;
          song.customBars = c.bars;
          renderInspector();
          renderSongTable();
        });
        candStrip.appendChild(btn);
      });

      const bounds = currentLoopBounds(song);
      if (bounds) {
        seamInfo.textContent = `Loop: ${fmtSec(bounds.startSec)} -> ${fmtSec(bounds.endSec)} (${bounds.durationSec.toFixed(2)}s) | Seam wrap hits at 0:03.0`;
      }
    }

    async function openInspector(idx) {
      inspectedIdx = idx;
      const song = songs[idx];
      if (!song || !song.master_wav) return;
      hideNotice(inspNotice);
      inspector.classList.remove("hidden");
      renderSongTable();

      if (!song.analysis) {
        inspTitle.textContent = `2. Loop Seam Inspector — ${song.name}`;
        inspMeta.textContent = "Analyzing BPM, key & loop seams...";
        candStrip.innerHTML = "";
        const rawDefBars = container.querySelector("#pg-default-bars").value;
        const res = await ctx.callApi("pack_analyze_game_track", {
          master_wav: song.master_wav,
          bpm: song.bpm,
          key: song.key,
          beats_per_bar: song.beats_per_bar || 4,
          loop_bars: rawDefBars === "auto" ? null : parseInt(rawDefBars, 10),
          midi_sections: song.midi_sections || [],
        });
        if (!res || !res.ok) {
          inspMeta.textContent = "Analysis failed";
          showNotice(inspNotice, "error", (res && res.error) || "Track analysis failed.");
          return;
        }
        song.analysis = res;
        song.bpm = res.bpm;
        song.key = res.key;
        song.recommendedMood = res.recommended_mood || "exploration";
        if (!song.mood || song.mood === "auto") {
          song.mood = song.recommendedMood;
        }
        if (res.tempo_change_detected) song.has_tempo_change = true;
        const best = res.candidates && res.candidates[0];
        song.customStartBar = best ? best.start_bar : 0;
        song.customBars = best ? best.bars : 16;
      }

      renderInspector();
      renderSongTable();
    }

    async function runScan(pathOverride) {
      const target = (pathOverride || sourceInput.value || "").trim();
      if (!target) {
        showNotice(scanNotice, "warn", "Enter or browse to a master WAV, song folder, or catalog folder.");
        return;
      }
      sourceInput.value = target;
      hideNotice(scanNotice);
      scanMeta.textContent = "Scanning...";
      const res = await ctx.callApi("pack_scan_catalog", target);
      if (!res || !res.ok) {
        scanMeta.textContent = "Scan error";
        showNotice(scanNotice, "error", (res && res.error) || "Catalog scan failed.");
        return;
      }
      try { localStorage.setItem(LAST_SOURCE_KEY, target); } catch (_) { /* storage unavailable */ }
      const rawDefBars = container.querySelector("#pg-default-bars").value;
      songs = (res.songs || []).map((s) => ({
        ...s,
        selected: Boolean(s.master_wav),
        analysis: null,
        mood: "auto",
        recommendedMood: null,
        customStartBar: 0,
        customBars: rawDefBars === "auto" ? 16 : parseInt(rawDefBars, 10) || 16,
      }));
      inspectedIdx = -1;
      inspector.classList.add("hidden");
      const stemSongs = songs.filter((s) => s.has_stems).length;
      const micSongs = songs.filter((s) => s.has_drum_mics).length;
      scanMeta.textContent = `${songs.length} track(s) · ${stemSongs} w/ stems · ${micSongs} w/ drum mics`;
      renderSongTable();
      if (songs.length === 0) {
        showNotice(scanNotice, "warn", "No supported WAV audio files found at that path.");
      }
    }

    container.querySelector("#pg-scan").addEventListener("click", () => runScan());

    container.querySelector("#pg-pick-folder").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Song or Catalog Folder");
      if (res && res.ok && res.path) runScan(res.path);
      else if (res && res.error) showNotice(scanNotice, "warn", res.error);
    });

    container.querySelector("#pg-pick-file").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Master WAV", ["Audio (*.wav;*.aif;*.aiff;*.flac)", "All files (*.*)"]);
      if (res && res.ok && res.path) runScan(res.path);
      else if (res && res.error) showNotice(scanNotice, "warn", res.error);
    });

    container.querySelector("#pg-select-all").addEventListener("click", () => {
      songs.forEach((s) => { if (s.master_wav) s.selected = true; });
      renderSongTable();
    });

    container.querySelector("#pg-select-none").addEventListener("click", () => {
      songs.forEach((s) => { s.selected = false; });
      renderSongTable();
    });

    container.querySelector("#pg-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Game Pack Output Folder");
      if (res && res.ok && res.path) outDirInput.value = res.path;
      else if (res && res.error) showNotice(noticeEl, "warn", res.error);
    });

    // Inspector nudges
    container.querySelector("#pg-bar-prev").addEventListener("click", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].customStartBar = Math.max(0, Number(songs[inspectedIdx].customStartBar || 0) - 1);
      renderInspector();
      renderSongTable();
    });

    container.querySelector("#pg-bar-next").addEventListener("click", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      const maxBar = Math.max(0, (songs[inspectedIdx].analysis?.total_bars || 64) - 2);
      songs[inspectedIdx].customStartBar = Math.min(maxBar, Number(songs[inspectedIdx].customStartBar || 0) + 1);
      renderInspector();
      renderSongTable();
    });

    startBarInput.addEventListener("change", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].customStartBar = Math.max(0, parseInt(startBarInput.value, 10) || 0);
      renderInspector();
      renderSongTable();
    });

    inspBarsSel.addEventListener("change", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].customBars = Math.max(2, Math.min(64, parseInt(inspBarsSel.value, 10) || 16));
      renderInspector();
      renderSongTable();
    });

    inspMoodSel.addEventListener("change", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].mood = inspMoodSel.value;
      renderSongTable();
    });

    container.querySelector("#pg-len-minus").addEventListener("click", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].customBars = Math.max(2, Number(songs[inspectedIdx].customBars || 16) - 4);
      renderInspector();
      renderSongTable();
    });

    container.querySelector("#pg-len-plus").addEventListener("click", () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      songs[inspectedIdx].customBars = Math.min(64, Number(songs[inspectedIdx].customBars || 16) + 4);
      renderInspector();
      renderSongTable();
    });

    playSeamBtn.addEventListener("click", async () => {
      if (inspectedIdx < 0 || !songs[inspectedIdx]) return;
      const song = songs[inspectedIdx];
      const bounds = currentLoopBounds(song);
      if (!bounds) return;
      hideNotice(inspNotice);
      playSeamBtn.disabled = true;
      playSeamBtn.textContent = "Rendering Seam...";
      try {
        const res = await ctx.callApi("pack_audition_seam", {
          master_wav: song.master_wav,
          start_sec: bounds.startSec,
          end_sec: bounds.endSec,
          tail_wrap_ms: parseFloat(inspTailInput.value) || 1200,
          target_lufs: parseFloat(container.querySelector("#pg-lufs").value) || -14.0,
        });
        if (!res || !res.ok) {
          showNotice(inspNotice, "error", (res && res.error) || "Seam preview failed.");
          return;
        }
        audioEl.src = res.audio_data_url;
        audioEl.currentTime = 0;
        await audioEl.play().catch(() => {});
      } finally {
        playSeamBtn.disabled = false;
        playSeamBtn.textContent = "Play Seam Audition (6s)";
      }
    });

    cancelBtn.addEventListener("click", async () => {
      if (activeJobId) {
        await ctx.callApi("cancel_job", activeJobId);
        statusEl.textContent = "Cancelling after current track...";
      }
    });

    revealBtn.addEventListener("click", async () => {
      if (lastOutputFolder) await ctx.callApi("reveal_in_finder", lastOutputFolder);
    });

    runBtn.addEventListener("click", async () => {
      hideNotice(noticeEl);
      revealBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";

      const rawDefBars = container.querySelector("#pg-default-bars").value;
      const defaultBars = rawDefBars === "auto" ? null : parseInt(rawDefBars, 10) || 16;
      const selected = songs
        .filter((s) => s.selected && s.master_wav)
        .map((s) => {
          const bounds = currentLoopBounds(s);
          return {
            name: s.name,
            master_wav: s.master_wav,
            stems: s.stems || {},
            live_instruments: s.live_instruments || [],
            midi_sections: s.midi_sections || [],
            bpm: s.bpm,
            key: s.key,
            mood: s.mood && s.mood !== "auto" ? s.mood : null,
            beats_per_bar: s.beats_per_bar || 4,
            loop_bars: bounds ? bounds.bars : defaultBars,
            bars: bounds ? bounds.bars : defaultBars,
            start_sec: bounds ? bounds.startSec : null,
            end_sec: bounds ? bounds.endSec : null,
          };
        });

      if (selected.length === 0) {
        showNotice(noticeEl, "warn", "Scan a source and select at least one track first.");
        return;
      }

      try {
        setRunning(true);
        statusEl.textContent = `Starting Game Pack export (${selected.length} track(s))...`;
        const res = await ctx.callApi("run_game_pack", {
          tracks: selected,
          output_dir: outDirInput.value.trim(),
          pack_name: container.querySelector("#pg-pack-name").value.trim() || "Game Music Pack",
          composer: container.querySelector("#pg-composer").value.trim(),
          prefix: container.querySelector("#pg-prefix").value.trim(),
          target_lufs: parseFloat(container.querySelector("#pg-lufs").value) || -14.0,
          true_peak_db: -0.5,
          tail_wrap_ms: parseFloat(container.querySelector("#pg-tail-ms").value) || 1200.0,
          sample_rate: parseInt(container.querySelector("#pg-sr").value, 10) || 0,
          bit_depth: parseInt(container.querySelector("#pg-bitdepth").value, 10) || 16,
          export_wav: container.querySelector("#pg-wav").checked,
          export_ogg: container.querySelector("#pg-ogg").checked,
          include_non_loop: container.querySelector("#pg-nonloop").checked,
          include_intro_outro: container.querySelector("#pg-io").checked,
          include_no_drums: container.querySelector("#pg-nodrums").checked,
          include_drums_only: container.querySelector("#pg-drumsonly").checked,
          include_no_melody: container.querySelector("#pg-nomelody").checked,
          include_sampler_preview: container.querySelector("#pg-sampler").checked,
        });
        if (!res || !res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice(noticeEl, "error", (res && res.error) || "Could not start pack export.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputFolder = res.output_folder || "";
        if (!outDirInput.value.trim() && lastOutputFolder) outDirInput.value = lastOutputFolder;
      } catch (err) {
        setRunning(false);
        showNotice(noticeEl, "error", err.message || String(err));
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "pack_generator" || (activeJobId && ev.job_id !== activeJobId)) return;
      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        meterFill.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (ev.message) statusEl.textContent = ev.message;
      } else if (ev.kind === "done") {
        setRunning(false);
        meterFill.style.width = "100%";
        pctEl.textContent = "100%";
        const data = ev.payload || {};
        lastOutputFolder = data.output_folder || lastOutputFolder;
        statusEl.textContent = `Exported ${data.exported_count || 0} track(s).`;
        showNotice(
          noticeEl,
          data.error_count ? "warn" : "ok",
          `Game Pack ready: ${data.exported_count || 0} track(s) exported, ${data.error_count || 0} error(s) -> ${lastOutputFolder}`
        );
        if (lastOutputFolder) revealBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setRunning(false);
        statusEl.textContent = "Export stopped.";
        showNotice(noticeEl, "error", ev.message || "Game Pack export failed.");
      }
    });

    // ── Phase 2: Sample Pack & Playable GM Drum Kit Logic ───────────────────
    let spJobId = null;
    let spLastOut = "";
    let spInspectedSong = null;
    let spCandidates = [];
    let spFilter = "all";

    const spInspMeta = container.querySelector("#sp-insp-meta");
    const spReviewWrap = container.querySelector("#sp-review-wrap");
    const spCandTable = container.querySelector("#sp-cand-table");
    const spAudio = container.querySelector("#sp-audio");
    const spApprovedCount = container.querySelector("#sp-approved-count");
    const spInspNotice = container.querySelector("#sp-insp-notice");
    const spOutInput = container.querySelector("#sp-outdir");
    const spRunBatchBtn = container.querySelector("#sp-run-batch");
    const spRunApprovedBtn = container.querySelector("#sp-run-approved");
    const spCancelBtn = container.querySelector("#sp-cancel");
    const spRevealBtn = container.querySelector("#sp-reveal");
    const spMeter = container.querySelector("#sp-meter");
    const spStatus = container.querySelector("#sp-status");
    const spPct = container.querySelector("#sp-pct");
    const spStateMeta = container.querySelector("#sp-state-meta");
    const spNotice = container.querySelector("#sp-notice");

    function setSpRunning(running) {
      spRunBatchBtn.disabled = running;
      spRunApprovedBtn.disabled = running;
      spCancelBtn.classList.toggle("hidden", !running);
      spStateMeta.textContent = running ? "Running" : "Idle";
    }

    function collectSampleSettings() {
      const incInst = container.querySelector("#sp-inc-inst").checked;
      return {
        drum_source_mode: container.querySelector("#sp-drum-src").value,
        kit_grouping: container.querySelector("#sp-kit-group").value,
        velocity_layers: parseInt(container.querySelector("#sp-vel").value, 10) || 3,
        round_robins: parseInt(container.querySelector("#sp-rr").value, 10) || 3,
        playable_dynamics: container.querySelector("#sp-dyn").value === "playable",
        export_sfz: incInst,
        export_dspreset: incInst,
        loop_bars: parseInt(container.querySelector("#sp-bars").value, 10) || 4,
        sample_rate: parseInt(container.querySelector("#sp-sr").value, 10) || 44100,
        bit_depth: parseInt(container.querySelector("#sp-bits").value, 10) || 16,
        include_drum_kit: container.querySelector("#sp-inc-kit").checked,
        include_loops: container.querySelector("#sp-inc-loops").checked,
        include_one_notes: container.querySelector("#sp-inc-notes").checked,
      };
    }

    function renderSpCandidates() {
      const approvedTotal = spCandidates.filter((c) => c.approved).length;
      spApprovedCount.textContent = `${approvedTotal}/${spCandidates.length} approved`;
      const visible = spCandidates.filter((c) => spFilter === "all" || c.group === spFilter);

      spCandTable.innerHTML = "<tr><th>Keep</th><th>Type</th><th>Sample / Drum Piece</th><th>Details</th><th>Len</th><th>Preview</th></tr>";
      visible.forEach((c) => {
        const tr = document.createElement("tr");
        const tdKeep = document.createElement("td");
        tdKeep.style.textAlign = "center";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = c.approved;
        chk.style.accentColor = "var(--st-amber)";
        chk.addEventListener("change", () => {
          c.approved = chk.checked;
          spApprovedCount.textContent = `${spCandidates.filter((x) => x.approved).length}/${spCandidates.length} approved`;
        });
        tdKeep.appendChild(chk);

        const tdType = document.createElement("td");
        tdType.innerHTML = `<span class="pg-badge ${c.group === "drums" ? "ok" : ""}">${c.badge}</span>`;

        const tdLbl = document.createElement("td");
        tdLbl.style.color = "var(--st-text-bright)";
        tdLbl.style.fontWeight = "600";
        tdLbl.textContent = c.label;

        const tdDet = document.createElement("td");
        tdDet.style.color = "var(--st-text-dim)";
        tdDet.textContent = c.details;

        const tdLen = document.createElement("td");
        tdLen.textContent = `${Number(c.duration_sec || 0).toFixed(2)}s`;

        const tdPlay = document.createElement("td");
        const pbtn = document.createElement("button");
        pbtn.type = "button";
        pbtn.className = "console-btn";
        pbtn.textContent = "Play";
        pbtn.addEventListener("click", async () => {
          pbtn.disabled = true;
          try {
            const res = await ctx.callApi("pack_audition_sample", c.id);
            if (!res || !res.ok) {
              showNotice(spInspNotice, "error", (res && res.error) || "Preview failed.");
              return;
            }
            spAudio.src = res.audio_data_url;
            spAudio.currentTime = 0;
            await spAudio.play().catch(() => {});
          } finally {
            pbtn.disabled = false;
          }
        });
        tdPlay.appendChild(pbtn);

        tr.append(tdKeep, tdType, tdLbl, tdDet, tdLen, tdPlay);
        spCandTable.appendChild(tr);
      });
    }

    container.querySelectorAll("[data-sp-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        spFilter = btn.dataset.spFilter;
        container.querySelectorAll("[data-sp-filter]").forEach((b) => {
          b.classList.toggle("active", b.dataset.spFilter === spFilter);
        });
        renderSpCandidates();
      });
    });

    container.querySelector("#sp-quick-scan").addEventListener("click", () => {
      const env = ctx.getEnv && ctx.getEnv();
      const target = sourceInput.value.trim() || (env && env.default_catalog_path) || "";
      runScan(target);
    });

    container.querySelector("#sp-browse-folder").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Song or Catalog Folder");
      if (res && res.ok && res.path) runScan(res.path);
    });

    container.querySelector("#sp-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Sample Pack Output Folder");
      if (res && res.ok && res.path) spOutInput.value = res.path;
    });

    container.querySelector("#sp-inspect-btn").addEventListener("click", async () => {
      hideNotice(spInspNotice);
      const chosenName = container.querySelector("#sp-insp-song").value;
      const song = songs.find((s) => s.name === chosenName);
      if (!song) {
        showNotice(spInspNotice, "warn", "Scan a catalog with stems or close-mic drums first.");
        return;
      }
      const btn = container.querySelector("#sp-inspect-btn");
      btn.disabled = true;
      btn.textContent = "Scanning Stems...";
      spInspMeta.textContent = `Extracting ${song.name}...`;
      try {
        const res = await ctx.callApi("pack_scan_samples", {
          song,
          ...collectSampleSettings(),
        });
        if (!res || !res.ok) {
          spInspMeta.textContent = "Scan failed";
          showNotice(spInspNotice, "error", (res && res.error) || "Sample scan failed.");
          return;
        }
        spInspectedSong = song;
        spCandidates = [];
        (res.drum_hits || []).forEach((h) => {
          spCandidates.push({
            id: h.id,
            group: "drums",
            badge: `GM ${h.gm_note_name}`,
            label: `${h.piece_label} · V${h.vel_tier} ${h.vel_tier_name} · RR${h.rr_index}`,
            details: `Iso ${Math.round(h.isolation_score * 100)}% · ${h.peak_db} dB · ${h.source_mode}`,
            duration_sec: h.duration_sec,
            approved: true,
          });
        });
        (res.samples || []).forEach((it) => {
          const isLoop = Boolean(it.bars);
          spCandidates.push({
            id: it.id,
            group: isLoop ? "loops" : "notes",
            badge: isLoop ? `${it.bars}B Loop` : (it.pitch_note || "Stab"),
            label: it.label,
            details: isLoop ? `${it.bpm} BPM · ${it.key}` : `Pitch conf ${Math.round((it.pitch_confidence || 0) * 100)}%`,
            duration_sec: it.duration_sec,
            approved: true,
          });
        });
        spInspMeta.textContent = `${res.song_name} (${res.bpm} BPM, ${res.key}) — ${res.drum_hits.length} drum hits, ${res.samples.length} loops/notes`;
        spReviewWrap.classList.remove("hidden");
        spRunApprovedBtn.classList.remove("hidden");
        renderSpCandidates();
      } finally {
        btn.disabled = false;
        btn.textContent = "Inspect & Audition";
      }
    });

    async function launchSampleExport(onlyApproved) {
      hideNotice(spNotice);
      spRevealBtn.classList.add("hidden");
      spMeter.style.width = "0%";
      spPct.textContent = "0%";

      let targetSongs;
      let approvedIds = null;
      if (onlyApproved) {
        if (!spInspectedSong) {
          showNotice(spNotice, "warn", "Inspect a song first to export approved items.");
          return;
        }
        targetSongs = [spInspectedSong];
        approvedIds = spCandidates.filter((c) => c.approved).map((c) => c.id);
        if (approvedIds.length === 0) {
          showNotice(spNotice, "warn", "Check at least one sample to export.");
          return;
        }
      } else {
        targetSongs = songs.filter((s) => s.selected && (s.has_stems || s.has_drum_mics));
        if (targetSongs.length === 0) {
          showNotice(spNotice, "warn", "Scan your catalog and select at least one song with stems or drum close-mics.");
          return;
        }
      }

      try {
        setSpRunning(true);
        spStatus.textContent = `Exporting Sample & Drum Kit Pack (${targetSongs.length} song(s))...`;
        const res = await ctx.callApi("run_sample_pack", {
          songs: targetSongs,
          output_dir: spOutInput.value.trim(),
          pack_name: container.querySelector("#sp-pack-name").value.trim() || "Sample & Drum Kit Pack",
          prefix: container.querySelector("#sp-prefix").value.trim() || "ST",
          ...collectSampleSettings(),
          use_cached: Boolean(onlyApproved),
          approved_ids: approvedIds,
        });
        if (!res || !res.ok) {
          setSpRunning(false);
          spStatus.textContent = "Validation error.";
          showNotice(spNotice, "error", (res && res.error) || "Could not start Sample Pack export.");
          return;
        }
        spJobId = res.job_id;
        spLastOut = res.output_folder || "";
        if (!spOutInput.value.trim() && spLastOut) spOutInput.value = spLastOut;
      } catch (err) {
        setSpRunning(false);
        showNotice(spNotice, "error", err.message || String(err));
      }
    }

    spRunBatchBtn.addEventListener("click", () => launchSampleExport(false));
    spRunApprovedBtn.addEventListener("click", () => launchSampleExport(true));
    spCancelBtn.addEventListener("click", async () => {
      if (spJobId) {
        await ctx.callApi("cancel_job", spJobId);
        spStatus.textContent = "Cancelling after current song...";
      }
    });
    spRevealBtn.addEventListener("click", async () => {
      if (spLastOut) await ctx.callApi("reveal_in_finder", spLastOut);
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "sample_pack_generator" || (spJobId && ev.job_id !== spJobId)) return;
      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        spMeter.style.width = `${pct}%`;
        spPct.textContent = `${pct}%`;
        if (ev.message) spStatus.textContent = ev.message;
      } else if (ev.kind === "done") {
        setSpRunning(false);
        spMeter.style.width = "100%";
        spPct.textContent = "100%";
        const d = ev.payload || {};
        spLastOut = d.output_folder || spLastOut;
        spStatus.textContent = `Done: ${d.exported_loops || 0} loops, ${d.exported_notes || 0} notes, ${d.exported_kits || 0} kit(s).`;
        showNotice(
          spNotice,
          d.error_count ? "warn" : "ok",
          `Sample Pack ready: ${d.exported_loops || 0} loops, ${d.exported_notes || 0} one-notes/stabs, ${d.exported_kits || 0} playable GM drum kit(s) (${d.total_drum_hits || 0} hits) -> ${spLastOut}`
        );
        if (spLastOut) spRevealBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setSpRunning(false);
        spStatus.textContent = "Export stopped.";
        showNotice(spNotice, "error", ev.message || "Sample Pack export failed.");
      }
    });
  }

  window.StellarTools.PackGenerator = { mount };
})();
