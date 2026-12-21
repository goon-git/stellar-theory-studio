/*
 * ST-11 — Rough Mix Studio
 *   1. Rough Mix Song: 1-click blind apply using the bundled Factory Default or any custom template
 *   2. Tune Template: Interactive per-instrument musical sliders + instant DAW preset export
 *   3. Gapless A/B Player: Web Audio sample-locked A <-> B toggle (Tab to flip, Space to play)
 *   4. Calibrate from Stems: Reverse-engineer a new single- or multi-song template from your own mixes
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function fmtTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60).toString().padStart(2, "0");
    return `${m}:${s}`;
  }

  function fmtHz(hz) {
    const n = Number(hz || 0);
    if (n >= 1000) return `${(n / 1000).toFixed(1)} kHz`;
    return `${Math.round(n)} Hz`;
  }

  function fmtDb(val) {
    const n = Number(val || 0);
    return `${n >= 0 ? "+" : ""}${n.toFixed(1)} dB`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mount(container, ctx) {
    let activeSubtab = "blind";
    let defaults = null;
    let scannedSongs = [];
    let activeJobId = null;
    let activeJobKind = "";
    let lastBlindFolder = "";
    let lastCalFolder = "";
    let lastTunedBlueprint = "";

    // Interactive Tune Template state
    let tuneState = null; // { template_name, comp_engine, warmth, headroom_target_db, busses: [...] }
    let tuneBasePath = "";
    let selectedTuneBus = "bass";

    // Local Plugin Scanner & Preferences state
    let pluginScan = null;
    let activePluginPrefs = {
      eq_engine: "tdr_nova",
      comp_engine: "uad",
      warmth: "subtle",
      stock_daw: "logic",
      blueprint_plugin_notes: {},
    };

    // Web Audio Gapless A/B Engine State
    let audioCtx = null;
    let bufA = null;
    let bufB = null;
    let srcA = null;
    let srcB = null;
    let gainA = null;
    let gainB = null;
    let isPlaying = false;
    let activeDeck = "A";
    let blindMode = false;
    let blindSwapped = false;
    let startedAtCtxTime = 0;
    let pausedOffset = 0;
    let windowDuration = 0;
    let windowStartSec = 0;
    let totalDuration = 0;
    let rafId = null;

    container.innerHTML = `
      <div class="gt-subtabs">
        <button type="button" class="gt-subtab active" data-subtab="blind" data-tip="Apply the bundled factory live-band template (or your custom template) to any raw multitracks folder in 1 click.">1. Rough Mix Song</button>
        <button type="button" class="gt-subtab" data-subtab="plugins" data-tip="Scan this computer for installed VST3/AU plugins, pick your preferred chain, or fall back to Stock DAW plugins.">2. Plugins &amp; DAW</button>
        <button type="button" class="gt-subtab" data-subtab="tune" data-tip="Tweak per-instrument Level, EQ, Compression, and Warmth sliders starting from the bundled default template, then export Logic/VST3 presets.">3. Tune Template</button>
        <button type="button" class="gt-subtab" data-subtab="ab" data-tip="Sample-locked, gapless A/B audio switcher (press Tab to flip A <-> B, Space to play/pause).">4. Gapless A/B Player</button>
        <button type="button" class="gt-subtab" data-subtab="calibrate" data-tip="Calibrate a brand-new template from your own raw multitracks + engineer reference stems.">5. Calibrate</button>
      </div>

      <!-- ═══ SUBTAB 1: ROUGH MIX NEW SONG ═══ -->
      <div id="rm-panel-blind">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Active Mix Template</h3>
            <span class="section-meta" id="rm-plugin-badges">Checking plugins...</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="rm-tpl-path" data-tip="Leave as the bundled Factory Default live-band template, or browse to any custom template JSON you saved in Tune Template or Calibrate.">Template JSON (Factory Default Bundled)</label>
              <div class="input-row">
                <input type="text" id="rm-tpl-path" placeholder="Bundled Factory Default Live-Band Template">
                <button type="button" class="btn" id="rm-pick-tpl" data-tip="Browse for a custom template .json file.">Browse...</button>
                <button type="button" class="btn" id="rm-use-factory" data-tip="Switch back to the built-in Stellar Theory live-band factory default template.">Use Default</button>
              </div>
            </div>
            <div class="action-bar" style="margin-top: 8px;">
              <div class="action-left">
                <button type="button" class="btn" id="rm-open-blueprint" data-tip="Reveal the active template's DAW Summing Track Stack blueprint in Finder.">Open Mix Blueprint</button>
                <button type="button" class="btn hidden" id="rm-open-rec-guide" data-tip="Reveal the unified Write + Record + Rough Mix DAW template guide in Finder.">Open Recording Guide</button>
                <button type="button" class="btn" id="rm-goto-tune" data-tip="Customize this template's per-instrument sliders in Tune Template.">Customize Sliders →</button>
              </div>
            </div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Render Rough Mix from Multitracks</h3>
            <span class="section-meta" id="rm-blind-meta">Ready</span>
          </div>
          <div class="section-body">
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="rm-blind-mode" data-tip="Standard Folder Mode expects subfolders named by bus (e.g. drums/, bass/, guitar/, keys/, sax/). Session Mode reads zipped multitrack sessions.">Input Folder Structure</label>
                <select id="rm-blind-mode">
                  <option value="raw" selected>Raw Multitracks Folder (drums/, bass/, guitar/, keys/...)</option>
                  <option value="musiversal">Zipped Session Folder (QuickMix zip + stems)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-blind-headroom" data-tip="Master True Peak headroom ceiling in dBFS (default -6.0 dBTP leaves clean headroom for mastering).">Headroom Target (dBTP)</label>
                <input type="number" id="rm-blind-headroom" value="-6.0" min="-12" max="-0.5" step="0.5">
              </div>
            </div>

            <div class="field" style="margin-top: 10px;">
              <label class="field-label" for="rm-blind-source" data-tip="Folder containing your bus subfolders (drums/, bass/, guitar/, keys/...) or a zipped mix session folder.">Multitracks / Song Folder</label>
              <div class="input-row">
                <input type="text" id="rm-blind-source" placeholder="Select a folder containing raw bus subfolders (drums/, bass/, guitar/, keys/...)">
                <button type="button" class="btn" id="rm-pick-blind-src" data-tip="Browse for your raw multitracks or song folder.">Pick Folder...</button>
              </div>
            </div>

            <div class="field" style="margin-top: 10px;">
              <label class="field-label" for="rm-blind-out" data-tip="Optional output folder (leave blank to auto-create next to rough_mix outputs).">Output Folder (optional)</label>
              <div class="input-row">
                <input type="text" id="rm-blind-out" placeholder="Auto-generated output folder">
                <button type="button" class="btn" id="rm-pick-blind-out" data-tip="Choose custom output folder.">Pick Folder...</button>
              </div>
            </div>

            <div class="checkbox-row" style="margin-top: 10px;">
              <label class="checkbox-label" data-tip="If reference stems also exist in the session folder, render a -14 LUFS loudness-matched Reference WAV strictly AFTER mixing so you can A/B compare.">
                <input type="checkbox" id="rm-blind-ab" checked>
                Export -14 LUFS A/B audio (and Reference sum if present) for the A/B Player
              </label>
            </div>

            <div class="action-bar" style="margin-top: 14px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-run-blind" data-tip="Automatically gain-stage, pan, EQ, glue, and sum your multitracks using the active template.">Render Rough Mix</button>
                <button type="button" class="btn btn-danger hidden" id="rm-blind-cancel" data-tip="Stop before the next bus or song. Files already written stay in the output folder.">Cancel</button>
                <button type="button" class="btn hidden" id="rm-blind-reveal" data-tip="Open the output folder in Finder.">Reveal Output</button>
                <button type="button" class="btn hidden" id="rm-blind-goto-ab" data-tip="Jump straight to the Gapless A/B Player with this render loaded.">Open in A/B Player</button>
              </div>
            </div>

            <div class="progress-wrap hidden" id="rm-blind-prog-wrap" style="margin-top: 12px;">
              <div class="progress-track"><div class="progress-fill" id="rm-blind-prog-fill"></div></div>
              <div class="progress-label" id="rm-blind-prog-label">Starting...</div>
            </div>
            <div class="notice hidden" id="rm-blind-notice"></div>
          </div>
        </div>
      </div>

      <!-- ═══ SUBTAB 2: TUNE TEMPLATE (INTERACTIVE SLIDERS) ═══ -->
      <div id="rm-panel-tune" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Template Settings &amp; Starting Point</h3>
            <span class="section-meta" id="rm-tune-meta">Loading factory template...</span>
          </div>
          <div class="section-body">
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="rm-tune-name" data-tip="Name used for your saved custom template and DAW preset folder.">Custom Template Name</label>
                <input type="text" id="rm-tune-name" value="Stellar Theory Custom">
              </div>
              <div class="field">
                <label class="field-label" for="rm-tune-comp" data-tip="Compressor plugin engine exported when Bus Glue > 0 dB.">Compression Engine</label>
                <select id="rm-tune-comp">
                  <option value="uad">UAD Analog (API 2500 + LA-2A Silver)</option>
                  <option value="nova">TDR Nova W-Band (1-Plugin Per Bus)</option>
                  <option value="clean">Clean Digital (pedalboard)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-tune-warmth" data-tip="Analog warmth intensity for buses with Pultec / Tape enabled.">Analog Warmth Style</label>
                <select id="rm-tune-warmth">
                  <option value="subtle">Subtle (Tight CCIR Tape &amp; Gentle Pultec)</option>
                  <option value="warm">Warm (Richer Tape Drive &amp; Pultec)</option>
                  <option value="off">Off (Clean EQ + Comp Only)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-tune-daw" data-tip="Preset format(s) exported when you click Save &amp; Export DAW Presets.">Export DAW Format</label>
                <select id="rm-tune-daw">
                  <option value="all" selected>All DAWs (Logic .aupreset + VST3 .vstpreset)</option>
                  <option value="logic">Logic Pro / GarageBand (.aupreset)</option>
                  <option value="vst3">VST3 DAWs (.vstpreset — Ableton/Cubase/Reaper/FL)</option>
                </select>
              </div>
            </div>

            <div class="action-bar" style="margin-top: 10px;">
              <div class="action-left">
                <button type="button" class="btn" id="rm-tune-load-active" data-tip="Reload sliders from whichever template is currently selected on Tab 1.">Reload Active Template</button>
                <button type="button" class="btn" id="rm-tune-reset-factory" data-tip="Reset every instrument slider back to the bundled Stellar Theory Factory Default.">Reset to Factory Default</button>
              </div>
            </div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Per-Instrument Tone &amp; Balance Sliders</h3>
            <span class="section-meta" id="rm-tune-bus-meta">Select an instrument below</span>
          </div>
          <div class="section-body">
            <div class="rm-bus-pills" id="rm-tune-pills"></div>
            <div id="rm-tune-sliders-host" class="rm-tune-card"></div>

            <div class="checkbox-row" style="margin-top: 12px;">
              <label class="checkbox-label" data-tip="Also copy the newly exported .aupreset / .vstpreset files straight into your OS DAW preset folder.">
                <input type="checkbox" id="rm-tune-install" checked>
                Install updated presets directly into my DAW preset folders
              </label>
            </div>

            <div class="action-bar" style="margin-top: 12px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-tune-save-presets" data-tip="Save your custom template JSON, refresh its Markdown blueprint, and regenerate &amp; install all DAW presets in ~2 seconds.">Save &amp; Export DAW Presets</button>
                <button type="button" class="btn" id="rm-tune-save-json" data-tip="Save only the custom template JSON &amp; blueprint without touching installed DAW presets.">Save Template JSON Only</button>
                <button type="button" class="btn hidden" id="rm-tune-open-bp" data-tip="Reveal your refreshed custom Markdown blueprint in Finder.">Open Blueprint</button>
              </div>
            </div>
            <div class="notice hidden" id="rm-tune-notice"></div>
          </div>
        </div>
      </div>

      <!-- ═══ SUBTAB 3: GAPLESS A/B PLAYER ═══ -->
      <div id="rm-panel-ab" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Load Loudness-Matched A/B Pair</h3>
            <span class="section-meta" id="rm-ab-align-meta">No audio loaded</span>
          </div>
          <div class="section-body">
            <div class="field" id="rm-ab-recent-wrap">
              <label class="field-label" for="rm-ab-recent" data-tip="Quick-load any local A/B renders found in rough_mix/.">Recent Local A/B Renders</label>
              <div class="input-row">
                <select id="rm-ab-recent"></select>
                <button type="button" class="btn btn-primary" id="rm-ab-load-recent" data-tip="Load &amp; auto-align the selected A/B pair into the gapless deck.">Load Pair</button>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 10px;">
              <div class="field">
                <label class="field-label" for="rm-ab-a" data-tip="Track A WAV (typically your Rough Mix at -14 LUFS).">Track A WAV (Rough Mix)</label>
                <div class="input-row">
                  <input type="text" id="rm-ab-a" placeholder="Select Track A WAV">
                  <button type="button" class="btn" id="rm-pick-a">Browse...</button>
                </div>
              </div>
              <div class="field">
                <label class="field-label" for="rm-ab-b" data-tip="Track B WAV (typically a Reference Mix at -14 LUFS).">Track B WAV (Reference)</label>
                <div class="input-row">
                  <input type="text" id="rm-ab-b" placeholder="Select Track B WAV (optional)">
                  <button type="button" class="btn" id="rm-pick-b">Browse...</button>
                </div>
              </div>
            </div>

            <div class="form-grid" style="margin-top: 10px;">
              <div class="field">
                <label class="field-label" for="rm-ab-start" data-tip="Start timestamp (seconds) for the loaded high-quality A/B audition window.">Section Start (sec)</label>
                <input type="number" id="rm-ab-start" value="15" min="0" step="5">
              </div>
              <div class="field">
                <label class="field-label" for="rm-ab-dur" data-tip="Duration (seconds) of the synchronized audition window.">Window Length (sec)</label>
                <select id="rm-ab-dur">
                  <option value="30">30 seconds</option>
                  <option value="45" selected>45 seconds</option>
                  <option value="60">60 seconds</option>
                  <option value="90">90 seconds</option>
                </select>
              </div>
            </div>

            <div class="action-bar" style="margin-top: 10px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-ab-load-custom" data-tip="Decode &amp; auto-align Track A and Track B at the selected timestamp.">Load &amp; Auto-Align Window</button>
                <label class="checkbox-label" data-tip="Automatically align count-in differences so A and B hit beat 1 identically.">
                  <input type="checkbox" id="rm-ab-autoalign" checked> Auto-Align Beats
                </label>
                <label class="checkbox-label" data-tip="Randomly hides which button is Track A vs Track B until you click Reveal — great ear training!">
                  <input type="checkbox" id="rm-ab-blind-toggle"> Blind Test Mode
                </label>
              </div>
            </div>
            <div class="notice hidden" id="rm-ab-notice"></div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Gapless A/B Deck</h3>
            <span class="section-meta">Shortcuts: <strong>Space</strong> Play/Pause · <strong>Tab</strong> Flip A ↔ B</span>
          </div>
          <div class="section-body">
            <div class="rm-ab-deck">
              <div class="rm-ab-switch-row">
                <button type="button" class="rm-deck-btn active" id="rm-btn-a" data-tip="Switch instantaneously to Track A (or press Tab).">
                  <span class="rm-deck-letter">A</span>
                  <span class="rm-deck-name" id="rm-label-a">Rough Mix</span>
                </button>
                <button type="button" class="rm-deck-btn" id="rm-btn-b" data-tip="Switch instantaneously to Track B (or press Tab).">
                  <span class="rm-deck-letter">B</span>
                  <span class="rm-deck-name" id="rm-label-b">Reference</span>
                </button>
              </div>

              <div class="rm-transport-row">
                <button type="button" class="btn btn-primary" id="rm-play-btn" disabled>Play</button>
                <button type="button" class="btn" id="rm-stop-btn" disabled>Restart</button>
                <input type="range" id="rm-scrubber" min="0" max="1000" value="0" class="rm-scrubber" disabled>
                <span class="rm-timecode" id="rm-timecode">0:00 / 0:00</span>
                <button type="button" class="btn hidden" id="rm-reveal-blind">Reveal A/B</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- ═══ SUBTAB 4: CALIBRATE FROM REFERENCE STEMS ═══ -->
      <div id="rm-panel-calibrate" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">1. Pick Song Sessions to Calibrate</h3>
            <span class="section-meta" id="rm-cal-scan-meta">No folder selected</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="rm-cal-catalog" data-tip="Point at a song folder (or a parent catalog folder containing multiple song folders with raw multitracks + engineer stems).">Song or Catalog Folder</label>
              <div class="input-row">
                <input type="text" id="rm-cal-catalog" placeholder="Select a folder containing song sessions (raw multitracks + reference stems)">
                <button type="button" class="btn btn-primary" id="rm-cal-scan">Scan</button>
              </div>
            </div>

            <div class="action-bar" style="margin-top: 8px;">
              <div class="action-left">
                <button type="button" class="btn" id="rm-cal-pick-dir">Pick Folder...</button>
                <button type="button" class="btn" id="rm-cal-all">Select All</button>
                <button type="button" class="btn" id="rm-cal-none">Select None</button>
              </div>
            </div>

            <div id="rm-cal-table-wrap" class="pg-table-wrap hidden" style="margin-top: 10px;">
              <table class="kv-table pg-table" id="rm-cal-table"></table>
            </div>
            <div class="notice hidden" id="rm-cal-scan-notice"></div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">2. Calibration, Analog Chain &amp; Multi-DAW Presets</h3>
            <span class="section-meta" id="rm-cal-meta">Idle</span>
          </div>
          <div class="section-body">
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="rm-cal-tplname" data-tip="Name for your new template &amp; DAW preset folder.">Template / Preset Name</label>
                <input type="text" id="rm-cal-tplname" value="My Mix Template">
              </div>
              <div class="field">
                <label class="field-label" for="rm-cal-anchor" data-tip="Optional: give one favorite song extra weight on a specific bus (format: bus=SongName:3.0).">Bus Tone Anchor (optional)</label>
                <input type="text" id="rm-cal-anchor" value="" placeholder="e.g. bass=SongName:3.0">
              </div>
              <div class="field">
                <label class="field-label" for="rm-cal-comp" data-tip="Bus compressor plugin engine used during calibration &amp; preset export.">Compression Engine</label>
                <select id="rm-cal-comp">
                  <option value="uad" selected>UAD Analog (API 2500 + LA-2A Silver)</option>
                  <option value="nova">TDR Nova W-Band (1-Plugin Per Bus)</option>
                  <option value="clean">Clean Digital (pedalboard)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-cal-warmth" data-tip="Pre-EQ UAD analog warmth (Pultec EQP-1A + CCIR Oxide Tape on rhythm section before TDR Nova).">Analog Warmth</label>
                <select id="rm-cal-warmth">
                  <option value="subtle" selected>Subtle (Pultec + CCIR Oxide Tape on Drums &amp; Bass)</option>
                  <option value="off">Off (Clean EQ + Comp Only)</option>
                  <option value="warm">Warm (Pultec + Oxide Tape on All Busses)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-cal-daw" data-tip="Which DAW preset format(s) to generate and install.">Target DAW Presets</label>
                <select id="rm-cal-daw">
                  <option value="all" selected>All DAWs (Logic .aupreset + VST3 .vstpreset)</option>
                  <option value="logic">Logic Pro / GarageBand Only (.aupreset)</option>
                  <option value="vst3">VST3 DAWs Only (.vstpreset — Ableton/Cubase/Reaper/FL)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-cal-headroom" data-tip="Target True Peak headroom ceiling for rendered rough mixes.">Headroom (dBTP)</label>
                <input type="number" id="rm-cal-headroom" value="-6.0" min="-12" max="-0.5" step="0.5">
              </div>
            </div>

            <div class="checkbox-row" style="margin-top: 10px;">
              <label class="checkbox-label" data-tip="Automatically copy exported presets into your OS standard AU/VST3 preset folder.">
                <input type="checkbox" id="rm-cal-install" checked>
                Install generated presets directly into DAW preset folders
              </label>
            </div>

            <div class="action-bar" style="margin-top: 14px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-run-cal" data-tip="Calibrate 1 song (single-song mode) or average 2+ songs into a Universal Template.">Calibrate &amp; Export Presets</button>
                <button type="button" class="btn btn-danger hidden" id="rm-cal-cancel" data-tip="Stop before the next bus or song. Files already written stay in the output folder.">Cancel</button>
                <button type="button" class="btn hidden" id="rm-cal-reveal">Reveal Output</button>
              </div>
            </div>

            <div class="progress-wrap hidden" id="rm-cal-prog-wrap" style="margin-top: 12px;">
              <div class="progress-track"><div class="progress-fill" id="rm-cal-prog-fill"></div></div>
              <div class="progress-label" id="rm-cal-prog-label">Starting...</div>
            </div>
            <div class="notice hidden" id="rm-cal-notice"></div>
          </div>
        </div>
      </div>

      <!-- ═══ SUBTAB 5: PLUGINS & STOCK DAW SETUP ═══ -->
      <div id="rm-panel-plugins" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">1. Local Plugin Scanner &amp; Active DSP Chain</h3>
            <span class="section-meta" id="rm-plug-scan-meta">Not scanned yet</span>
          </div>
          <div class="section-body">
            <div class="action-bar" style="margin-bottom: 12px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-plug-rescan" data-tip="Scan macOS/Windows/Linux AU &amp; VST3 folders for installed mixing plugins.">Scan Local Plugins</button>
                <button type="button" class="btn" id="rm-plug-auto" data-tip="Automatically pick the highest-tier plugins installed on this computer (or Stock DAW if none found).">Auto-Detect Best</button>
                <button type="button" class="btn" id="rm-plug-stock-only" data-tip="Use zero 3rd-party plugins: transparent built-in DSP for offline renders + Stock DAW plugin instructions in every blueprint.">Use Stock DAW Only</button>
              </div>
            </div>

            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="rm-plug-daw" data-tip="Your DAW for Stock fallback instructions when 3rd-party plugins are unavailable or disabled.">Target DAW (Stock Fallback)</label>
                <select id="rm-plug-daw">
                  <option value="logic">Logic Pro</option>
                  <option value="ableton">Ableton Live</option>
                  <option value="reaper">REAPER</option>
                  <option value="cubase">Cubase / Nuendo</option>
                  <option value="studio_one">Studio One</option>
                  <option value="fl_studio">FL Studio</option>
                  <option value="pro_tools">Pro Tools</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-plug-eq" data-tip="Active Bus EQ engine. Automatically falls back to Built-In EQ + Stock DAW if TDR Nova is not installed.">Bus EQ Engine</label>
                <select id="rm-plug-eq"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-plug-comp" data-tip="Active Bus Compression engine. Automatically falls back to Built-In Compressor + Stock DAW if UAD / TDR Nova are not installed.">Bus Compressor Engine</label>
                <select id="rm-plug-comp"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-plug-warmth" data-tip="Optional pre-EQ analog warmth (Pultec + Oxide Tape). Falls back to None / Stock DAW if not installed.">Analog Warmth Chain</label>
                <select id="rm-plug-warmth"></select>
              </div>
            </div>

            <div id="rm-stock-preview" class="field-hint" style="margin-top: 10px;"></div>
          </div>
        </div>

        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">2. Detected Local Plugins (Optional Blueprint Overrides)</h3>
            <span class="section-meta" id="rm-plug-counts-meta">0 detected</span>
          </div>
          <div class="section-body">
            <p class="field-hint" style="margin: 0 0 10px;">
              Prefer a different plugin you already own (e.g. FabFilter, Goodhertz, Arturia, Soundtoys, Waves) inside your generated DAW blueprints? Pick from plugins detected on this computer below, or leave on <strong>Engine Default / Stock DAW</strong>.
            </p>
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="rm-ov-eq">Blueprint EQ Override</label>
                <select id="rm-ov-eq"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-ov-comp">Blueprint Compressor Override</label>
                <select id="rm-ov-comp"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-ov-color">Blueprint Pre-EQ / Color Override</label>
                <select id="rm-ov-color"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-ov-sat">Blueprint Tape / Saturation Override</label>
                <select id="rm-ov-sat"></select>
              </div>
              <div class="field">
                <label class="field-label" for="rm-ov-verb">Blueprint Aux Reverb Override</label>
                <select id="rm-ov-verb"></select>
              </div>
            </div>

            <div class="action-bar" style="margin-top: 14px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="rm-plug-save" data-tip="Save these plugin choices as your default across Rough Mix Song, Tune Template, and Calibrate.">Save Plugin Setup &amp; Apply</button>
              </div>
            </div>
            <div class="notice hidden" id="rm-plug-notice"></div>
          </div>
        </div>
      </div>
    `;

    const $ = (sel) => container.querySelector(sel);

    function showNotice(el, msg, kind = "info") {
      if (!el) return;
      if (!msg) {
        el.classList.add("hidden");
        el.textContent = "";
        return;
      }
      el.className = `notice ${kind}`;
      el.textContent = msg;
      el.classList.remove("hidden");
    }

    function switchSubtab(tab) {
      activeSubtab = tab;
      container.querySelectorAll(".gt-subtab").forEach((b) => {
        b.classList.toggle("active", b.dataset.subtab === tab);
      });
      $("#rm-panel-blind").classList.toggle("hidden", tab !== "blind");
      $("#rm-panel-tune").classList.toggle("hidden", tab !== "tune");
      $("#rm-panel-ab").classList.toggle("hidden", tab !== "ab");
      $("#rm-panel-calibrate").classList.toggle("hidden", tab !== "calibrate");
      $("#rm-panel-plugins").classList.toggle("hidden", tab !== "plugins");
      if (tab === "tune" && !tuneState) {
        loadTuneSliders($("#rm-tpl-path").value.trim());
      } else if (tab === "plugins" && !pluginScan) {
        scanLocalPlugins();
      }
    }

    container.querySelectorAll(".gt-subtab").forEach((btn) => {
      btn.addEventListener("click", () => switchSubtab(btn.dataset.subtab));
    });

    // ── Interactive Tune Template Sliders ────────────────────────────────────

    function renderTunePills() {
      const host = $("#rm-tune-pills");
      if (!tuneState || !tuneState.busses || !tuneState.busses.length) {
        host.innerHTML = "";
        return;
      }
      if (!tuneState.busses.some((b) => b.bus_name === selectedTuneBus)) {
        selectedTuneBus = tuneState.busses[0].bus_name;
      }
      host.innerHTML = tuneState.busses
        .map(
          (b) => `
          <button type="button" class="rm-bus-pill ${b.bus_name === selectedTuneBus ? "active" : ""}" data-bus="${escapeHtml(b.bus_name)}">
            <span>${escapeHtml(b.label)}</span>
            <span class="rm-pill-lvl">${fmtDb(b.relative_ref_lufs_db)}</span>
          </button>`
        )
        .join("");
      host.querySelectorAll(".rm-bus-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
          selectedTuneBus = pill.dataset.bus;
          renderTunePills();
          renderTuneBusCard();
        });
      });
    }

    function renderTuneBusCard() {
      const host = $("#rm-tune-sliders-host");
      if (!tuneState || !tuneState.busses) {
        host.innerHTML = '<p class="field-hint">No template loaded.</p>';
        return;
      }
      const b = tuneState.busses.find((x) => x.bus_name === selectedTuneBus);
      if (!b) return;

      $("#rm-tune-bus-meta").textContent = `Editing ${b.label} Bus`;

      const sliderDefs = [
        { key: "relative_ref_lufs_db", title: "Bus Volume Balance", sub: "Relative mix level vs loudest bus", min: -12, max: 3, step: 0.5, fmt: fmtDb },
        { key: "low_db", title: `Low End (${fmtHz(b.low_hz)})`, sub: "Sub weight & low shelf warmth", min: -6, max: 6, step: 0.5, fmt: fmtDb },
        { key: "mid_db", title: `Midrange / Body (${fmtHz(b.mid_hz)})`, sub: "Cut mud or boost woody body/growl", min: -6, max: 6, step: 0.5, fmt: fmtDb },
        { key: "presence_db", title: `Presence / Bite (${fmtHz(b.presence_hz)})`, sub: "Snare snap, guitar cut, vocal/horn forwardness", min: -6, max: 6, step: 0.5, fmt: fmtDb },
        { key: "high_db", title: `Highs / Air (${fmtHz(b.high_hz)})`, sub: "Vintage dark roll-off vs open top shimmer", min: -6, max: 6, step: 0.5, fmt: fmtDb },
        { key: "comp_gr_db", title: "Bus Glue / Compression", sub: "0.0 dB = Bypassed · 1.5–3.0 dB = Smooth analog glue", min: 0, max: 4, step: 0.2, fmt: (v) => (Number(v) < 0.4 ? "Bypassed" : `~${Number(v).toFixed(1)} dB GR`) },
      ];

      host.innerHTML = `
        <div class="rm-slider-grid">
          ${sliderDefs
            .map(
              (sd) => `
            <div class="rm-slider-row">
              <div class="rm-slider-head">
                <div>
                  <span class="rm-slider-title">${escapeHtml(sd.title)}</span>
                  <span class="rm-slider-sub">${escapeHtml(sd.sub)}</span>
                </div>
                <span class="rm-slider-val" id="rm-val-${sd.key}">${sd.fmt(b[sd.key])}</span>
              </div>
              <input type="range" class="rm-slider-input" data-key="${sd.key}" min="${sd.min}" max="${sd.max}" step="${sd.step}" value="${b[sd.key]}">
            </div>`
            )
            .join("")}
        </div>
        <div class="rm-tune-toggles">
          ${
            b.can_pultec
              ? `<label class="checkbox-label" data-tip="Pre-EQ UADx Pultec EQP-1A tube warmth &amp; 60 Hz low-end sculpting on Bass / Drums."><input type="checkbox" id="rm-chk-pultec" ${b.use_pultec ? "checked" : ""}> Enable UADx Pultec EQP-1A (Pre-EQ)</label>`
              : ""
          }
          <label class="checkbox-label" data-tip="Pre-EQ UADx Oxide Tape Recorder (15 IPS CCIR) for subtle analog harmonic warmth without NAB mud.">
            <input type="checkbox" id="rm-chk-tape" ${b.use_tape ? "checked" : ""}> Enable UADx Oxide Tape (CCIR Warmth)
          </label>
        </div>
      `;

      host.querySelectorAll(".rm-slider-input").forEach((inp) => {
        const key = inp.dataset.key;
        const def = sliderDefs.find((d) => d.key === key);
        inp.addEventListener("input", () => {
          b[key] = Number(inp.value);
          const valEl = host.querySelector(`#rm-val-${key}`);
          if (valEl && def) valEl.textContent = def.fmt(b[key]);
          if (key === "relative_ref_lufs_db") renderTunePills();
        });
      });

      const chkPultec = host.querySelector("#rm-chk-pultec");
      if (chkPultec) chkPultec.addEventListener("change", () => { b.use_pultec = chkPultec.checked; });
      const chkTape = host.querySelector("#rm-chk-tape");
      if (chkTape) chkTape.addEventListener("change", () => { b.use_tape = chkTape.checked; });
    }

    async function loadTuneSliders(pathStr) {
      showNotice($("#rm-tune-notice"), "");
      $("#rm-tune-meta").textContent = "Loading template...";
      try {
        const res = await ctx.callApi("rough_mix_load_template", pathStr || "");
        if (!res || !res.ok) {
          showNotice($("#rm-tune-notice"), (res && res.error) || "Could not load template.", "error");
          return;
        }
        tuneBasePath = res.template_path || "";
        tuneState = res.sliders;
        $("#rm-tune-name").value = tuneState.template_name || "Stellar Theory Custom";
        $("#rm-tune-comp").value = tuneState.comp_engine || "uad";
        $("#rm-tune-warmth").value = tuneState.warmth || "subtle";
        $("#rm-tune-meta").textContent = res.is_factory ? "Factory Default Loaded" : `Loaded: ${tuneBasePath.split(/[\\/]/).pop()}`;
        renderTunePills();
        renderTuneBusCard();
      } catch (err) {
        showNotice($("#rm-tune-notice"), String(err.message || err), "error");
      }
    }

    async function saveTunedTemplate(exportPresets) {
      if (!tuneState) return;
      showNotice($("#rm-tune-notice"), exportPresets ? "Saving template & generating DAW presets..." : "Saving template JSON...", "info");
      $("#rm-tune-save-presets").disabled = true;
      $("#rm-tune-save-json").disabled = true;
      try {
        const payload = {
          base_template_path: tuneBasePath,
          template_name: $("#rm-tune-name").value.trim() || "Stellar Theory Custom",
          eq_engine: activePluginPrefs.eq_engine || "tdr_nova",
          comp_engine: $("#rm-tune-comp").value,
          warmth: $("#rm-tune-warmth").value,
          stock_daw: activePluginPrefs.stock_daw || "logic",
          blueprint_plugin_notes: activePluginPrefs.blueprint_plugin_notes || {},
          headroom_target_db: tuneState.headroom_target_db || -6.0,
          daw: $("#rm-tune-daw").value,
          export_presets: exportPresets,
          install_presets: exportPresets && $("#rm-tune-install").checked,
          busses: tuneState.busses,
        };
        const res = await ctx.callApi("rough_mix_save_template", payload);
        if (!res || !res.ok) {
          showNotice($("#rm-tune-notice"), (res && res.error) || "Failed to save template.", "error");
          return;
        }
        tuneBasePath = res.template_json_path;
        lastTunedBlueprint = res.blueprint_md_path || "";
        $("#rm-tpl-path").value = res.template_json_path;
        if (lastTunedBlueprint) $("#rm-tune-open-bp").classList.remove("hidden");
        const extra = exportPresets
          ? ` Exported ${res.exported_count || 0} preset file(s)${res.installed_count ? ` & installed ${res.installed_count} into your DAW preset folders!` : "."}`
          : " Ready to use in Tab 1 (Rough Mix Song).";
        showNotice($("#rm-tune-notice"), `Saved '${payload.template_name}' (${res.template_json_path.split(/[\\/]/).pop()}).${extra}`, "ok");
        $("#rm-tune-meta").textContent = `Saved: ${res.template_json_path.split(/[\\/]/).pop()}`;
      } catch (err) {
        showNotice($("#rm-tune-notice"), String(err.message || err), "error");
      } finally {
        $("#rm-tune-save-presets").disabled = false;
        $("#rm-tune-save-json").disabled = false;
      }
    }

    $("#rm-tune-load-active").addEventListener("click", () => loadTuneSliders($("#rm-tpl-path").value.trim()));
    $("#rm-tune-reset-factory").addEventListener("click", () => loadTuneSliders(defaults && defaults.factory_template ? defaults.factory_template : ""));
    $("#rm-tune-save-presets").addEventListener("click", () => saveTunedTemplate(true));
    $("#rm-tune-save-json").addEventListener("click", () => saveTunedTemplate(false));
    $("#rm-tune-open-bp").addEventListener("click", () => {
      if (lastTunedBlueprint) ctx.callApi("reveal_in_finder", lastTunedBlueprint);
    });

    // ── Gapless Web Audio A/B Player Engine ──────────────────────────────────

    function ensureAudioCtx() {
      if (!audioCtx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        audioCtx = new AC();
      }
      if (audioCtx.state === "suspended") audioCtx.resume();
      return audioCtx;
    }

    async function decodeDataUrl(dataUrl) {
      const ac = ensureAudioCtx();
      const resp = await fetch(dataUrl);
      const ab = await resp.arrayBuffer();
      return await ac.decodeAudioData(ab);
    }

    function stopSources() {
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      try { if (srcA) srcA.stop(); } catch (_) {}
      try { if (srcB) srcB.stop(); } catch (_) {}
      srcA = null;
      srcB = null;
      gainA = null;
      gainB = null;
      isPlaying = false;
      $("#rm-play-btn").textContent = "Play";
    }

    function updateDeckVisuals() {
      $("#rm-btn-a").classList.toggle("active", activeDeck === "A");
      $("#rm-btn-b").classList.toggle("active", activeDeck === "B");
    }

    function applyDeckGains(immediate = false) {
      if (!audioCtx || !gainA) return;
      const now = audioCtx.currentTime;
      const wantA = activeDeck === "A" || !bufB;
      const playBufA = blindMode && blindSwapped ? !wantA : wantA;
      const tau = immediate ? 0.001 : 0.012;
      gainA.gain.cancelScheduledValues(now);
      gainA.gain.setTargetAtTime(playBufA ? 1.0 : 0.0, now, tau);
      if (gainB) {
        gainB.gain.cancelScheduledValues(now);
        gainB.gain.setTargetAtTime(playBufA ? 0.0 : 1.0, now, tau);
      }
    }

    function startPlayback(offsetSec) {
      if (!bufA) return;
      stopSources();
      const ac = ensureAudioCtx();
      const clamped = Math.max(0, Math.min(offsetSec, Math.max(0, windowDuration - 0.05)));

      srcA = ac.createBufferSource();
      srcA.buffer = bufA;
      srcA.loop = true;
      gainA = ac.createGain();
      srcA.connect(gainA).connect(ac.destination);

      if (bufB) {
        srcB = ac.createBufferSource();
        srcB.buffer = bufB;
        srcB.loop = true;
        gainB = ac.createGain();
        srcB.connect(gainB).connect(ac.destination);
      }

      const startAt = ac.currentTime + 0.02;
      srcA.start(startAt, clamped);
      if (srcB) srcB.start(startAt, clamped);

      startedAtCtxTime = startAt - clamped;
      pausedOffset = clamped;
      isPlaying = true;
      $("#rm-play-btn").textContent = "Pause";
      applyDeckGains(true);
      tickScrubber();
    }

    function tickScrubber() {
      if (!isPlaying || !audioCtx || windowDuration <= 0) return;
      const elapsed = ((audioCtx.currentTime - startedAtCtxTime) % windowDuration + windowDuration) % windowDuration;
      pausedOffset = elapsed;
      $("#rm-scrubber").value = String(Math.round((elapsed / windowDuration) * 1000));
      $("#rm-timecode").textContent = `${fmtTime(windowStartSec + elapsed)} / ${fmtTime(windowStartSec + windowDuration)}`;
      rafId = requestAnimationFrame(tickScrubber);
    }

    function togglePlay() {
      if (!bufA) return;
      if (isPlaying) {
        if (audioCtx && windowDuration > 0) {
          pausedOffset = ((audioCtx.currentTime - startedAtCtxTime) % windowDuration + windowDuration) % windowDuration;
        }
        stopSources();
      } else {
        startPlayback(pausedOffset);
      }
    }

    function setDeck(deck) {
      if (deck === "B" && !bufB) return;
      activeDeck = deck;
      updateDeckVisuals();
      applyDeckGains(false);
    }

    function updateBlindLabels() {
      if (blindMode) {
        $("#rm-label-a").textContent = "Mystery Mix X";
        $("#rm-label-b").textContent = bufB ? "Mystery Mix Y" : "(No B Track)";
        $("#rm-reveal-blind").classList.remove("hidden");
      } else {
        $("#rm-label-a").textContent = ($("#rm-ab-a").value.split(/[\\/]/).pop()) || "Rough Mix";
        $("#rm-label-b").textContent = bufB ? (($("#rm-ab-b").value.split(/[\\/]/).pop()) || "Reference") : "(No B Track)";
        $("#rm-reveal-blind").classList.add("hidden");
      }
    }

    async function loadAbAudioPair(pathA, pathB) {
      stopSources();
      showNotice($("#rm-ab-notice"), "Decoding & auto-aligning A/B window...", "info");
      $("#rm-ab-align-meta").textContent = "Loading...";
      try {
        const res = await ctx.callApi("rough_mix_load_ab", {
          path_a: pathA,
          path_b: pathB || "",
          start_sec: Number($("#rm-ab-start").value || 0),
          duration_sec: Number($("#rm-ab-dur").value || 45),
          auto_align: $("#rm-ab-autoalign").checked,
        });
        if (!res || !res.ok) {
          showNotice($("#rm-ab-notice"), (res && res.error) || "Failed to load A/B audio.", "error");
          $("#rm-ab-align-meta").textContent = "Error";
          return;
        }
        bufA = await decodeDataUrl(res.audio_a_url);
        bufB = res.audio_b_url ? await decodeDataUrl(res.audio_b_url) : null;
        windowDuration = res.window_duration_sec || bufA.duration;
        windowStartSec = res.window_start_sec || 0;
        totalDuration = res.total_duration_sec || windowDuration;
        pausedOffset = 0;
        blindMode = $("#rm-ab-blind-toggle").checked;
        blindSwapped = blindMode ? Math.random() < 0.5 : false;
        activeDeck = "A";

        $("#rm-play-btn").disabled = false;
        $("#rm-stop-btn").disabled = false;
        $("#rm-scrubber").disabled = false;
        $("#rm-scrubber").value = "0";
        $("#rm-btn-b").disabled = !bufB;
        $("#rm-timecode").textContent = `${fmtTime(windowStartSec)} / ${fmtTime(windowStartSec + windowDuration)}`;
        const alignTxt = res.aligned_offset_sec
          ? `Aligned ${res.aligned_offset_sec > 0 ? "+" : ""}${res.aligned_offset_sec}s (corr ${res.align_corr})`
          : (bufB ? "Time-locked" : "Single track");
        $("#rm-ab-align-meta").textContent = `${alignTxt} · Song ${fmtTime(totalDuration)}`;
        updateBlindLabels();
        updateDeckVisuals();
        showNotice($("#rm-ab-notice"), "Ready — press Space to play and Tab to flip A ↔ B instantaneously!", "ok");
      } catch (err) {
        showNotice($("#rm-ab-notice"), String(err.message || err), "error");
        $("#rm-ab-align-meta").textContent = "Error";
      }
    }

    $("#rm-btn-a").addEventListener("click", () => setDeck("A"));
    $("#rm-btn-b").addEventListener("click", () => setDeck("B"));
    $("#rm-play-btn").addEventListener("click", togglePlay);
    $("#rm-stop-btn").addEventListener("click", () => {
      pausedOffset = 0;
      if (isPlaying) startPlayback(0);
      else {
        $("#rm-scrubber").value = "0";
        $("#rm-timecode").textContent = `${fmtTime(windowStartSec)} / ${fmtTime(windowStartSec + windowDuration)}`;
      }
    });
    $("#rm-scrubber").addEventListener("input", () => {
      if (!bufA || windowDuration <= 0) return;
      const frac = Number($("#rm-scrubber").value) / 1000;
      const target = frac * windowDuration;
      pausedOffset = target;
      $("#rm-timecode").textContent = `${fmtTime(windowStartSec + target)} / ${fmtTime(windowStartSec + windowDuration)}`;
      if (isPlaying) startPlayback(target);
    });
    $("#rm-ab-blind-toggle").addEventListener("change", () => {
      blindMode = $("#rm-ab-blind-toggle").checked;
      blindSwapped = blindMode ? Math.random() < 0.5 : false;
      updateBlindLabels();
      applyDeckGains(false);
    });
    $("#rm-reveal-blind").addEventListener("click", () => {
      const aReal = blindSwapped ? "Reference (B)" : "Rough Mix (A)";
      const bReal = blindSwapped ? "Rough Mix (A)" : "Reference (B)";
      showNotice($("#rm-ab-notice"), `Reveal: Button A = ${aReal} | Button B = ${bReal}`, "ok");
    });

    document.addEventListener("keydown", (ev) => {
      if (activeSubtab !== "ab" || container.offsetParent === null) return;
      const tag = ((ev.target && ev.target.tagName) || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (ev.code === "Tab" && bufA && bufB) {
        ev.preventDefault();
        setDeck(activeDeck === "A" ? "B" : "A");
      } else if (ev.code === "Space" && bufA) {
        ev.preventDefault();
        togglePlay();
      }
    });

    // ── Local Plugin Scanner & Stock DAW Fallback Tab ────────────────────────

    function fillSelect(sel, options, selectedVal) {
      sel.innerHTML = "";
      options.forEach((opt) => {
        const el = document.createElement("option");
        el.value = opt.value;
        el.textContent = opt.label;
        sel.appendChild(el);
      });
      if (selectedVal && options.some((o) => o.value === selectedVal)) {
        sel.value = selectedVal;
      }
    }

    function updateStockDawPreview() {
      if (!pluginScan || !pluginScan.stock_daws) return;
      const dawKey = $("#rm-plug-daw").value || "logic";
      const info = pluginScan.stock_daws[dawKey];
      if (!info) return;
      $("#rm-stock-preview").innerHTML =
        `<strong>${escapeHtml(info.name)} Stock Fallback:</strong> ` +
        `EQ: <code>${escapeHtml(info.eq)}</code> · Drums Comp: <code>${escapeHtml(info.comp_drums)}</code> · ` +
        `Melodic Comp: <code>${escapeHtml(info.comp_melodic)}</code> · Reverb: <code>${escapeHtml(info.reverb)}</code>`;
    }

    function syncPrefsToOtherTabs(prefs) {
      activePluginPrefs = { ...activePluginPrefs, ...prefs };
      if ($("#rm-tune-comp") && prefs.comp_engine) $("#rm-tune-comp").value = prefs.comp_engine;
      if ($("#rm-tune-warmth") && prefs.warmth) $("#rm-tune-warmth").value = prefs.warmth;
      if ($("#rm-cal-comp") && prefs.comp_engine) $("#rm-cal-comp").value = prefs.comp_engine;
      if ($("#rm-cal-warmth") && prefs.warmth) $("#rm-cal-warmth").value = prefs.warmth;
    }

    async function scanLocalPlugins() {
      showNotice($("#rm-plug-notice"), "");
      $("#rm-plug-scan-meta").textContent = "Scanning computer...";
      try {
        const res = await ctx.callApi("rough_mix_scan_plugins");
        if (!res || !res.ok) {
          showNotice($("#rm-plug-notice"), (res && res.error) || "Plugin scan failed.", "error");
          $("#rm-plug-scan-meta").textContent = "Scan error";
          return;
        }
        pluginScan = res;
        const prefs = res.prefs || res.recommended || {};
        syncPrefsToOtherTabs(prefs);

        $("#rm-plug-scan-meta").textContent = `${res.total_scanned} plugins (${res.au_count} AU · ${res.vst3_count} VST3)`;
        const cats = res.detected_by_role || {};
        $("#rm-plug-counts-meta").textContent =
          `EQ: ${(cats.eq || []).length} · Comp: ${(cats.comp || []).length} · Tape/Sat: ${(cats.saturation || []).length} · Reverb: ${(cats.reverb || []).length}`;

        $("#rm-plug-daw").value = prefs.stock_daw || "logic";
        fillSelect($("#rm-plug-eq"), (res.engines.eq || []).map((e) => ({ value: e.id, label: e.label })), prefs.eq_engine);
        fillSelect($("#rm-plug-comp"), (res.engines.comp || []).map((e) => ({ value: e.id, label: e.label })), prefs.comp_engine);
        fillSelect($("#rm-plug-warmth"), (res.engines.warmth || []).map((e) => ({ value: e.id, label: e.label })), prefs.warmth);

        const notes = prefs.blueprint_plugin_notes || {};
        const roleOpts = (list) => [
          { value: "", label: "Engine Default / Stock DAW" },
          ...(list || []).map((p) => ({ value: p.name, label: `${p.name} [${(p.formats || []).join("/")}]` })),
        ];
        fillSelect($("#rm-ov-eq"), roleOpts(cats.eq), notes.eq || "");
        fillSelect($("#rm-ov-comp"), roleOpts(cats.comp), notes.comp || "");
        fillSelect($("#rm-ov-color"), roleOpts(cats.color_eq), notes.color_eq || "");
        fillSelect($("#rm-ov-sat"), roleOpts(cats.saturation), notes.saturation || "");
        fillSelect($("#rm-ov-verb"), roleOpts(cats.reverb), notes.reverb || "");
        updateStockDawPreview();
      } catch (err) {
        showNotice($("#rm-plug-notice"), String(err.message || err), "error");
      }
    }

    $("#rm-plug-rescan").addEventListener("click", scanLocalPlugins);
    $("#rm-plug-daw").addEventListener("change", updateStockDawPreview);
    $("#rm-plug-auto").addEventListener("click", () => {
      if (!pluginScan || !pluginScan.recommended) return;
      const r = pluginScan.recommended;
      $("#rm-plug-eq").value = r.eq_engine;
      $("#rm-plug-comp").value = r.comp_engine;
      $("#rm-plug-warmth").value = r.warmth;
      $("#rm-plug-daw").value = r.stock_daw;
      ["#rm-ov-eq", "#rm-ov-comp", "#rm-ov-color", "#rm-ov-sat", "#rm-ov-verb"].forEach((s) => { $(s).value = ""; });
      updateStockDawPreview();
      showNotice($("#rm-plug-notice"), "Auto-selected the best available plugins detected on this computer. Click Save to apply.", "info");
    });
    $("#rm-plug-stock-only").addEventListener("click", () => {
      $("#rm-plug-eq").value = "stock_daw";
      $("#rm-plug-comp").value = "clean";
      $("#rm-plug-warmth").value = "off";
      ["#rm-ov-eq", "#rm-ov-comp", "#rm-ov-color", "#rm-ov-sat", "#rm-ov-verb"].forEach((s) => { $(s).value = ""; });
      updateStockDawPreview();
      showNotice($("#rm-plug-notice"), "Switched to Stock DAW Only (zero 3rd-party plugins required). Click Save to apply.", "info");
    });
    $("#rm-plug-save").addEventListener("click", async () => {
      const notes = {};
      if ($("#rm-ov-eq").value) notes.eq = $("#rm-ov-eq").value;
      if ($("#rm-ov-comp").value) notes.comp = $("#rm-ov-comp").value;
      if ($("#rm-ov-color").value) notes.color_eq = $("#rm-ov-color").value;
      if ($("#rm-ov-sat").value) notes.saturation = $("#rm-ov-sat").value;
      if ($("#rm-ov-verb").value) notes.reverb = $("#rm-ov-verb").value;
      const payload = {
        eq_engine: $("#rm-plug-eq").value,
        comp_engine: $("#rm-plug-comp").value,
        warmth: $("#rm-plug-warmth").value,
        stock_daw: $("#rm-plug-daw").value,
        blueprint_plugin_notes: notes,
      };
      try {
        const res = await ctx.callApi("rough_mix_save_plugin_prefs", payload);
        if (res && res.ok) {
          syncPrefsToOtherTabs(res.prefs || payload);
          showNotice($("#rm-plug-notice"), "Plugin setup saved and synced to Tune Template & Calibrate!", "ok");
        } else {
          showNotice($("#rm-plug-notice"), (res && res.error) || "Failed to save plugin setup.", "error");
        }
      } catch (err) {
        showNotice($("#rm-plug-notice"), String(err.message || err), "error");
      }
    });

    // ── Init Defaults (Generic & Portable — Zero Hardcoded Personal Paths) ───

    async function loadDefaults() {
      try {
        const res = await ctx.callApi("rough_mix_defaults");
        if (!res || !res.ok) return;
        defaults = res;
        if (res.plugin_prefs) {
          syncPrefsToOtherTabs(res.plugin_prefs);
        }
        if (res.default_template && !$("#rm-tpl-path").value) {
          $("#rm-tpl-path").value = res.default_template;
        }
        if (res.recording_guide) {
          $("#rm-open-rec-guide").classList.remove("hidden");
        }

        const p = res.plugins || {};
        const badges = [
          p.tdr_nova ? '<span class="pg-badge ok">TDR Nova</span>' : '<span class="pg-badge warn">No TDR Nova</span>',
          p.uad_api_2500 ? '<span class="pg-badge ok">API 2500</span>' : "",
          p.uad_la2a_silver ? '<span class="pg-badge ok">LA-2A</span>' : "",
          p.uad_pultec ? '<span class="pg-badge ok">Pultec</span>' : "",
          p.uad_oxide_tape ? '<span class="pg-badge ok">Oxide Tape</span>' : "",
        ].filter(Boolean);
        $("#rm-plugin-badges").innerHTML = badges.join(" ");

        const sel = $("#rm-ab-recent");
        sel.innerHTML = "";
        const pairs = res.recent_ab_pairs || [];
        if (pairs.length) {
          $("#rm-ab-recent-wrap").classList.remove("hidden");
          pairs.forEach((item, i) => {
            const opt = document.createElement("option");
            opt.value = String(i);
            opt.textContent = item.label;
            sel.appendChild(opt);
          });
          if (!$("#rm-ab-a").value) $("#rm-ab-a").value = pairs[0].path_a;
          if (!$("#rm-ab-b").value) $("#rm-ab-b").value = pairs[0].path_b;
        } else {
          $("#rm-ab-recent-wrap").classList.add("hidden");
        }
      } catch (err) {
        if (ctx.appendConsole) ctx.appendConsole(`Rough Mix init warning: ${err.message || err}`, "warning", "ST-11");
      }
    }

    // ── File / Folder Pickers & Shortcuts ────────────────────────────────────

    $("#rm-pick-tpl").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_file", "Select Mix Template JSON", ["JSON (*.json)", "All files (*.*)"]);
      if (r && r.ok && r.path) {
        $("#rm-tpl-path").value = r.path;
        if (tuneState) loadTuneSliders(r.path);
      }
    });
    $("#rm-use-factory").addEventListener("click", () => {
      if (defaults && defaults.factory_template) {
        $("#rm-tpl-path").value = defaults.factory_template;
        if (tuneState) loadTuneSliders(defaults.factory_template);
      }
    });
    $("#rm-goto-tune").addEventListener("click", () => {
      switchSubtab("tune");
      loadTuneSliders($("#rm-tpl-path").value.trim());
    });
    $("#rm-pick-blind-src").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_folder", "Select Multitracks or Song Folder");
      if (r && r.ok && r.path) $("#rm-blind-source").value = r.path;
    });
    $("#rm-pick-blind-out").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_folder", "Select Output Folder");
      if (r && r.ok && r.path) $("#rm-blind-out").value = r.path;
    });
    $("#rm-open-blueprint").addEventListener("click", () => {
      const bp = lastTunedBlueprint || (defaults && (defaults.default_blueprint || defaults.factory_blueprint));
      if (bp) ctx.callApi("reveal_in_finder", bp);
    });
    $("#rm-open-rec-guide").addEventListener("click", () => {
      if (defaults && defaults.recording_guide) ctx.callApi("reveal_in_finder", defaults.recording_guide);
    });
    $("#rm-pick-a").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_file", "Select Track A WAV", ["Audio (*.wav;*.aif;*.flac)", "All files (*.*)"]);
      if (r && r.ok && r.path) $("#rm-ab-a").value = r.path;
    });
    $("#rm-pick-b").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_file", "Select Track B WAV", ["Audio (*.wav;*.aif;*.flac)", "All files (*.*)"]);
      if (r && r.ok && r.path) $("#rm-ab-b").value = r.path;
    });
    $("#rm-ab-load-recent").addEventListener("click", () => {
      const pairs = (defaults && defaults.recent_ab_pairs) || [];
      const idx = Number($("#rm-ab-recent").value);
      if (!pairs[idx]) return;
      $("#rm-ab-a").value = pairs[idx].path_a;
      $("#rm-ab-b").value = pairs[idx].path_b;
      loadAbAudioPair(pairs[idx].path_a, pairs[idx].path_b);
    });
    $("#rm-ab-load-custom").addEventListener("click", () => {
      loadAbAudioPair($("#rm-ab-a").value.trim(), $("#rm-ab-b").value.trim());
    });

    // ── Run Blind Rough Mix ──────────────────────────────────────────────────

    $("#rm-run-blind").addEventListener("click", async () => {
      showNotice($("#rm-blind-notice"), "");
      $("#rm-blind-reveal").classList.add("hidden");
      $("#rm-blind-goto-ab").classList.add("hidden");
      const srcPath = $("#rm-blind-source").value.trim();
      if (!srcPath) {
        showNotice($("#rm-blind-notice"), "Select a multitracks or song folder first.", "error");
        return;
      }
      try {
        const res = await ctx.callApi("run_rough_mix_blind", {
          template_path: $("#rm-tpl-path").value.trim(),
          source_mode: $("#rm-blind-mode").value,
          source_path: srcPath,
          output_dir: $("#rm-blind-out").value.trim(),
          headroom_db: Number($("#rm-blind-headroom").value || -6.0),
          compare_ref: $("#rm-blind-ab").checked,
        });
        if (!res || !res.ok) {
          showNotice($("#rm-blind-notice"), (res && res.error) || "Failed to start rough mix.", "error");
          return;
        }
        activeJobId = res.job_id;
        activeJobKind = "blind";
        lastBlindFolder = res.output_folder || "";
        $("#rm-run-blind").disabled = true;
        $("#rm-blind-cancel").disabled = false;
        $("#rm-blind-cancel").classList.remove("hidden");
        $("#rm-blind-meta").textContent = "Rendering...";
        $("#rm-blind-prog-wrap").classList.remove("hidden");
        $("#rm-blind-prog-fill").style.width = "10%";
        $("#rm-blind-prog-label").textContent = "Applying Mix Template...";
      } catch (err) {
        showNotice($("#rm-blind-notice"), String(err.message || err), "error");
      }
    });

    $("#rm-blind-reveal").addEventListener("click", () => {
      if (lastBlindFolder) ctx.callApi("reveal_in_finder", lastBlindFolder);
    });
    $("#rm-blind-goto-ab").addEventListener("click", () => {
      switchSubtab("ab");
      loadAbAudioPair($("#rm-ab-a").value.trim(), $("#rm-ab-b").value.trim());
    });

    // ── Calibrate from Reference Stems ───────────────────────────────────────

    function renderCalTable() {
      const wrap = $("#rm-cal-table-wrap");
      const tbl = $("#rm-cal-table");
      if (!scannedSongs.length) {
        wrap.classList.add("hidden");
        return;
      }
      wrap.classList.remove("hidden");
      tbl.innerHTML = `
        <thead>
          <tr><th>Use</th><th>Song</th><th>Engineer / Session</th><th>Busses</th><th>Drum Mics</th></tr>
        </thead>
        <tbody>
          ${scannedSongs
            .map(
              (s, i) => `
            <tr>
              <td><input type="checkbox" class="rm-song-chk" data-idx="${i}" ${s.selected ? "checked" : ""}></td>
              <td><strong>${escapeHtml(s.name)}</strong></td>
              <td>${escapeHtml(s.engineer)}</td>
              <td>${escapeHtml((s.busses || []).join(", "))}</td>
              <td>${s.drum_mics || 0}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      `;
      tbl.querySelectorAll(".rm-song-chk").forEach((chk) => {
        chk.addEventListener("change", () => {
          const i = Number(chk.dataset.idx);
          if (scannedSongs[i]) scannedSongs[i].selected = chk.checked;
          const cnt = scannedSongs.filter((x) => x.selected).length;
          $("#rm-cal-scan-meta").textContent = `${scannedSongs.length} session(s) · ${cnt} selected`;
        });
      });
    }

    async function scanQuickMixes() {
      showNotice($("#rm-cal-scan-notice"), "");
      const folder = $("#rm-cal-catalog").value.trim();
      if (!folder) {
        showNotice($("#rm-cal-scan-notice"), "Select a song or catalog folder first.", "error");
        return;
      }
      $("#rm-cal-scan-meta").textContent = "Scanning...";
      try {
        const res = await ctx.callApi("rough_mix_scan_songs", folder);
        if (!res || !res.ok) {
          showNotice($("#rm-cal-scan-notice"), (res && res.error) || "Scan failed.", "error");
          $("#rm-cal-scan-meta").textContent = "Error";
          return;
        }
        scannedSongs = (res.songs || []).map((s) => ({ ...s, selected: scannedSongs.length === 0 ? true : false }));
        if (scannedSongs.length > 5) {
          scannedSongs.forEach((s, i) => { s.selected = i < 5; });
        }
        const cnt = scannedSongs.filter((x) => x.selected).length;
        $("#rm-cal-scan-meta").textContent = `${scannedSongs.length} session(s) · ${cnt} selected`;
        renderCalTable();
      } catch (err) {
        showNotice($("#rm-cal-scan-notice"), String(err.message || err), "error");
      }
    }

    $("#rm-cal-scan").addEventListener("click", scanQuickMixes);
    $("#rm-cal-pick-dir").addEventListener("click", async () => {
      const r = await ctx.callApi("pick_folder", "Select Song or Catalog Folder");
      if (r && r.ok && r.path) {
        $("#rm-cal-catalog").value = r.path;
        scanQuickMixes();
      }
    });
    $("#rm-cal-all").addEventListener("click", () => {
      scannedSongs.forEach((s) => { s.selected = true; });
      renderCalTable();
      $("#rm-cal-scan-meta").textContent = `${scannedSongs.length} session(s) · ${scannedSongs.length} selected`;
    });
    $("#rm-cal-none").addEventListener("click", () => {
      scannedSongs.forEach((s) => { s.selected = false; });
      renderCalTable();
      $("#rm-cal-scan-meta").textContent = `${scannedSongs.length} session(s) · 0 selected`;
    });

    $("#rm-run-cal").addEventListener("click", async () => {
      showNotice($("#rm-cal-notice"), "");
      $("#rm-cal-reveal").classList.add("hidden");
      const chosen = scannedSongs.filter((s) => s.selected).map((s) => s.path);
      if (!chosen.length) {
        showNotice($("#rm-cal-notice"), "Scan a folder and check at least one song session first.", "error");
        return;
      }
      try {
        const res = await ctx.callApi("run_rough_mix_calibrate", {
          song_paths: chosen,
          mode: chosen.length > 1 ? "multi" : "single",
          template_name: $("#rm-cal-tplname").value.trim() || "My Mix Template",
          bus_anchor: $("#rm-cal-anchor").value.trim(),
          eq_engine: activePluginPrefs.eq_engine || "tdr_nova",
          comp_engine: $("#rm-cal-comp").value,
          warmth: $("#rm-cal-warmth").value,
          daw: $("#rm-cal-daw").value,
          headroom_db: Number($("#rm-cal-headroom").value || -6.0),
          install_presets: $("#rm-cal-install").checked,
        });
        if (!res || !res.ok) {
          showNotice($("#rm-cal-notice"), (res && res.error) || "Failed to start calibration.", "error");
          return;
        }
        activeJobId = res.job_id;
        activeJobKind = "calibrate";
        lastCalFolder = res.output_folder || "";
        $("#rm-run-cal").disabled = true;
        $("#rm-cal-cancel").disabled = false;
        $("#rm-cal-cancel").classList.remove("hidden");
        $("#rm-cal-meta").textContent = "Calibrating...";
        $("#rm-cal-prog-wrap").classList.remove("hidden");
        $("#rm-cal-prog-fill").style.width = "10%";
        $("#rm-cal-prog-label").textContent = `Running calibration on ${chosen.length} song(s)...`;
      } catch (err) {
        showNotice($("#rm-cal-notice"), String(err.message || err), "error");
      }
    });

    $("#rm-cal-reveal").addEventListener("click", () => {
      if (lastCalFolder) ctx.callApi("reveal_in_finder", lastCalFolder);
    });

    // ── Job Event Listener ───────────────────────────────────────────────────

    ["blind", "cal"].forEach((kind) => {
      const btn = $(`#rm-${kind}-cancel`);
      btn.addEventListener("click", async () => {
        if (!activeJobId) return;
        btn.disabled = true;
        $(`#rm-${kind}-prog-label`).textContent = "Cancelling after the current step...";
        await ctx.callApi("cancel_job", activeJobId);
      });
    });

    ctx.subscribeEvents((ev) => {
      if (!activeJobId || ev.job_id !== activeJobId) return;
      const isBlind = activeJobKind === "blind";
      const fill = $(isBlind ? "#rm-blind-prog-fill" : "#rm-cal-prog-fill");
      const lbl = $(isBlind ? "#rm-blind-prog-label" : "#rm-cal-prog-label");
      const notice = $(isBlind ? "#rm-blind-notice" : "#rm-cal-notice");
      const meta = $(isBlind ? "#rm-blind-meta" : "#rm-cal-meta");
      const runBtn = $(isBlind ? "#rm-run-blind" : "#rm-run-cal");
      if (ev.kind === "done" || ev.kind === "error") {
        $(isBlind ? "#rm-blind-cancel" : "#rm-cal-cancel").classList.add("hidden");
      }

      if (ev.kind === "progress") {
        const pct = Math.max(5, Math.min(100, Math.round((ev.progress || 0) * 100)));
        if (fill) fill.style.width = `${pct}%`;
        if (lbl && ev.message) lbl.textContent = ev.message;
      } else if (ev.kind === "done") {
        activeJobId = null;
        if (runBtn) runBtn.disabled = false;
        if (fill) fill.style.width = "100%";
        if (meta) meta.textContent = "Done";
        const r = ev.payload || {};
        if (isBlind) {
          lastBlindFolder = r.output_folder || lastBlindFolder;
          $("#rm-blind-reveal").classList.remove("hidden");
          const outs = r.outputs || {};
          if (outs.ab_blind_wav) {
            $("#rm-ab-a").value = outs.ab_blind_wav;
            $("#rm-ab-b").value = outs.ab_ref_wav || "";
            $("#rm-blind-goto-ab").classList.remove("hidden");
          }
          const bm = r.blind_mix_metrics || {};
          showNotice(
            notice,
            `Rough mix complete: ${bm.lufs ?? "?"} LUFS | True Peak ${bm.true_peak_dbtp ?? "-6.0"} dBTP | Crest ${bm.crest_factor_db ?? "?"} dB`,
            "ok"
          );
        } else {
          lastCalFolder = r.output_folder || lastCalFolder;
          $("#rm-cal-reveal").classList.remove("hidden");
          if (r.template_json_path) {
            $("#rm-tpl-path").value = r.template_json_path;
            loadTuneSliders(r.template_json_path);
          }
          const msg = r.mode === "multi"
            ? `Universal Template built & ${r.installed_count || 0} preset(s) installed into DAW folders!`
            : `Single-song calibration complete! Output saved to ${lastCalFolder}`;
          showNotice(notice, msg, "ok");
          loadDefaults();
        }
      } else if (ev.kind === "error") {
        activeJobId = null;
        if (runBtn) runBtn.disabled = false;
        const cancelled = Boolean(ev.payload && ev.payload.cancelled);
        if (meta) meta.textContent = cancelled ? "Cancelled" : "Failed";
        if (lbl && cancelled) lbl.textContent = "Cancelled.";
        showNotice(notice, ev.message || "Job failed — check Console log.", cancelled ? "warn" : "error");
      }
    });

    if (window.pywebview && (!window.pywebview.api || typeof window.pywebview.api.rough_mix_defaults !== "function")) {
      window.addEventListener("pywebviewready", () => loadDefaults(), { once: true });
    } else {
      loadDefaults();
    }
    window.addEventListener("pywebviewready", () => {
      if (!defaults) loadDefaults();
    }, { once: true });
  }

  window.StellarTools.RoughMix = { mount };
})();
