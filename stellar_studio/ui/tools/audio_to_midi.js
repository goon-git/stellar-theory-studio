/*
 * ST-12 — Audio to MIDI & Stem Splitter
 * 5-tab workflow: Stem Splitter -> Chords -> Melody -> Bass -> Drums
 * Plus 1-click Full Song -> Combined 4-Track MIDI (Chords, Melody, Bass, Drums).
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  const AUDIO_FILTERS = [
    "Audio Files (*.wav;*.mp3;*.flac;*.aiff;*.aif;*.m4a;*.ogg)",
    "All files (*.*)",
  ];

  function mount(container, ctx) {
    let activeJobId = null;
    let activeTool = null;
    let lastRevealPath = "";

    container.innerHTML = `
      <div class="gt-subtabs">
        <button type="button" class="gt-subtab active" data-a2m-tab="split" data-tip="Split a full mix into Drums, Bass, Harmonic, and Lead WAV stems (or run 1-click Full Song to 4-Track MIDI).">1. Stem Splitter</button>
        <button type="button" class="gt-subtab" data-a2m-tab="chords" data-tip="Detect beat-aligned chords and export a tempo-synced .mid file with chord markers.">2. Chords</button>
        <button type="button" class="gt-subtab" data-a2m-tab="melody" data-tip="Track lead/melody pitch (sax, vocals, guitar, keys) and export a .mid file.">3. Melody</button>
        <button type="button" class="gt-subtab" data-a2m-tab="bass" data-tip="Track 4-string, 5-string, or synth basslines and export a dedicated bass .mid file.">4. Bass</button>
        <button type="button" class="gt-subtab" data-a2m-tab="drums" data-tip="Detect simultaneous Kick, Snare, Hi-Hat, Toms, and Cymbals into a GM Channel 10 .mid file.">5. Drums</button>
      </div>

      <!-- TAB 1: STEM SPLITTER & 1-CLICK COMBINED -->
      <div id="a2m-panel-split">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Source Audio &amp; Separation Engine</h3>
            <span class="section-meta" id="a2m-backend-meta">Checking engines...</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="a2m-split-in" data-tip="Full stereo mix or recording to separate into stems or extract directly to 4-track MIDI.">Audio File</label>
              <div class="input-row">
                <input type="text" id="a2m-split-in" placeholder="/path/to/song.wav">
                <button type="button" class="btn" id="a2m-split-browse">Browse...</button>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="a2m-split-out" data-tip="Destination folder for WAV stems and MIDI files (defaults next to input audio).">Output Folder</label>
              <div class="input-row">
                <input type="text" id="a2m-split-out" placeholder="Auto: same folder as input audio">
                <button type="button" class="btn" id="a2m-split-out-browse">Browse...</button>
              </div>
            </div>

            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="a2m-split-engine" data-tip="Built-in DSP Fast Split works offline with zero downloads. Demucs AI unlocks neural 4-stem and 6-stem separation when installed.">Stem Engine</label>
                <select id="a2m-split-engine">
                  <option value="dsp">Built-in DSP Fast Split (Drums / Bass / Harmonic / Lead)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-combined-bpm" data-tip="Optional exact BPM override for 1-click Combined MIDI (leave blank for Auto-Detect).">BPM Override (Optional)</label>
                <input type="number" id="a2m-combined-bpm" min="30" max="300" step="0.1" placeholder="Auto-detect">
              </div>
              <div class="field">
                <label class="field-label" for="a2m-combined-bass" data-tip="Bass register used for the Bass track during 1-Click Full Song extraction.">Combined Bass Range</label>
                <select id="a2m-combined-bass">
                  <option value="bass4">4-String Bass (E1 – G4)</option>
                  <option value="bass5">5-String Bass (B0 – G4)</option>
                  <option value="bass_sub">Synth / Sub Bass (C1 – C4)</option>
                </select>
              </div>
            </div>

            <div class="field-hint hidden" id="a2m-demucs-hint" style="margin-top: 8px;"></div>

            <div class="action-bar" style="margin-top: 12px;">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="a2m-btn-split" data-tip="Split audio into separate WAV stems and unlock 1-click routing to the Chords, Melody, Bass, and Drums tabs.">Split Stems (WAV)</button>
                <button type="button" class="btn" id="a2m-btn-combined" data-tip="Split stems, detect Chords + Melody + Bass + Drums, and export 4 individual .mid files + a combined 4-track Logic/ST-06 MIDI.">1-Click Full Song → 4-Track MIDI</button>
              </div>
            </div>

            <div class="a2m-results-box hidden" id="a2m-split-results"></div>
          </div>
        </div>
      </div>

      <!-- TAB 2: CHORDS -> MIDI -->
      <div id="a2m-panel-chords" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Chord Detection → MIDI</h3>
            <span class="section-meta" id="a2m-chords-meta">Beat-Sync CQT + Viterbi Smoothing</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="a2m-chords-in" data-tip="Full mix or isolated harmonic/keys/guitar stem.">Audio File (Mix or Harmonic Stem)</label>
              <div class="input-row">
                <input type="text" id="a2m-chords-in" placeholder="/path/to/harmonic_or_mix.wav">
                <button type="button" class="btn" id="a2m-chords-browse">Browse...</button>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="a2m-chords-out" data-tip="Output .mid file path or folder (defaults to <song>_chords.mid next to input).">Output MIDI Path (Optional)</label>
              <div class="input-row">
                <input type="text" id="a2m-chords-out" placeholder="Auto: <song>_chords.mid next to audio">
                <button type="button" class="btn" id="a2m-chords-out-browse">Folder...</button>
              </div>
            </div>

            <div class="gt-controls">
              <div class="field">
                <label class="field-label" for="a2m-chords-bpm" data-tip="Enter exact song BPM if known, or leave blank to auto-detect.">BPM (Optional)</label>
                <input type="number" id="a2m-chords-bpm" min="30" max="300" step="0.1" placeholder="Auto">
              </div>
              <div class="field">
                <label class="field-label" for="a2m-chords-vocab" data-tip="Include 7th chords (maj7, 7, m7, m7b5) or restrict strictly to triads.">Vocabulary</label>
                <select id="a2m-chords-vocab">
                  <option value="sevenths">Triads + 7ths (Recommended)</option>
                  <option value="triads">Triads Only (Maj, Min, Dim, Aug)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-chords-grid" data-tip="How often chord changes are evaluated along the beat grid.">Grid Resolution</label>
                <select id="a2m-chords-grid">
                  <option value="half_bar">Half-Bar (2 Beats)</option>
                  <option value="bar">1 Chord per Bar (4 Beats)</option>
                  <option value="beat">Every Beat</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-chords-smooth" data-tip="Higher smoothing reduces quick chord flicker; lower values follow fast passing chords.">Smoothing: <span id="a2m-chords-smooth-val">0.35</span></label>
                <input type="range" id="a2m-chords-smooth" min="0" max="0.85" step="0.05" value="0.35">
              </div>
            </div>

            <label class="check-row" style="margin-bottom: 12px;" data-tip="Suppresses drums via HPSS before analyzing chords. Leave on for full mixes; turn off for already-isolated piano/guitar stems.">
              <input type="checkbox" id="a2m-chords-hpss" checked>
              <span>Isolate harmonic layer before detection (recommended for full mixes)</span>
            </label>

            <div class="action-bar">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="a2m-btn-chords">Detect &amp; Export Chords MIDI</button>
              </div>
            </div>

            <div class="a2m-results-box hidden" id="a2m-chords-results"></div>
          </div>
        </div>
      </div>

      <!-- TAB 3: MELODY -> MIDI -->
      <div id="a2m-panel-melody" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Melody Pitch Tracking → MIDI</h3>
            <span class="section-meta">pYIN Pitch + Onset Re-Articulation (Ch 2)</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="a2m-melody-in" data-tip="Isolated sax, vocals, guitar, keys, or center-lead stem.">Audio File (Lead / Melody Stem)</label>
              <div class="input-row">
                <input type="text" id="a2m-melody-in" placeholder="/path/to/lead_or_melody.wav">
                <button type="button" class="btn" id="a2m-melody-browse">Browse...</button>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="a2m-melody-out">Output MIDI Path (Optional)</label>
              <div class="input-row">
                <input type="text" id="a2m-melody-out" placeholder="Auto: <song>_melody.mid next to audio">
                <button type="button" class="btn" id="a2m-melody-out-browse">Folder...</button>
              </div>
            </div>

            <div class="gt-controls">
              <div class="field">
                <label class="field-label" for="a2m-melody-range" data-tip="Constrains pitch tracking to the melody instrument's natural register to prevent octave jumps.">Melody Range</label>
                <select id="a2m-melody-range">
                  <option value="lead" selected>Sax / Vocals / Lead (C3 – C6)</option>
                  <option value="guitar">Guitar (E2 – E6)</option>
                  <option value="keys">Keys / Upper Melody (C3 – C7)</option>
                  <option value="full">Full Range (E2 – C7)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-melody-bpm">BPM (Optional)</label>
                <input type="number" id="a2m-melody-bpm" min="30" max="300" step="0.1" placeholder="Auto">
              </div>
              <div class="field">
                <label class="field-label" for="a2m-melody-quant" data-tip="Optionally snap detected note starts and ends to a rhythmic grid.">Quantize Grid</label>
                <select id="a2m-melody-quant">
                  <option value="0">Off (Natural Timing)</option>
                  <option value="4">1/16 Note Grid</option>
                  <option value="2">1/8 Note Grid</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-melody-minms" data-tip="Filters out brief pitch blips shorter than this duration.">Min Note (ms)</label>
                <input type="number" id="a2m-melody-minms" min="30" max="500" step="10" value="80">
              </div>
            </div>

            <label class="check-row" style="margin-bottom: 12px;">
              <input type="checkbox" id="a2m-melody-hpss">
              <span>Isolate harmonic layer first (enable if input still contains drums)</span>
            </label>

            <div class="action-bar">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="a2m-btn-melody">Detect &amp; Export Melody MIDI</button>
              </div>
            </div>

            <div class="a2m-results-box hidden" id="a2m-melody-results"></div>
          </div>
        </div>
      </div>

      <!-- TAB 4: BASS -> MIDI -->
      <div id="a2m-panel-bass" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Bassline Pitch Tracking → MIDI</h3>
            <span class="section-meta">4096-Sample Low-End pYIN + Onset Split (Ch 3)</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="a2m-bass-in" data-tip="Isolated bass DI/amp stem, split bass stem, or full mix (with low-end isolation enabled).">Audio File (Bass Stem or Full Mix)</label>
              <div class="input-row">
                <input type="text" id="a2m-bass-in" placeholder="/path/to/bass.wav">
                <button type="button" class="btn" id="a2m-bass-browse">Browse...</button>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="a2m-bass-out">Output MIDI Path (Optional)</label>
              <div class="input-row">
                <input type="text" id="a2m-bass-out" placeholder="Auto: <song>_bass.mid next to audio">
                <button type="button" class="btn" id="a2m-bass-out-browse">Folder...</button>
              </div>
            </div>

            <div class="gt-controls">
              <div class="field">
                <label class="field-label" for="a2m-bass-range" data-tip="Match your bass instrument's lowest and highest register for rock-solid fundamental tracking.">Bass Range</label>
                <select id="a2m-bass-range">
                  <option value="bass4" selected>4-String Bass (E1 – G4)</option>
                  <option value="bass5">5-String Bass (B0 – G4)</option>
                  <option value="bass_sub">Synth / Sub Bass (C1 – C4)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-bass-bpm">BPM (Optional)</label>
                <input type="number" id="a2m-bass-bpm" min="30" max="300" step="0.1" placeholder="Auto">
              </div>
              <div class="field">
                <label class="field-label" for="a2m-bass-quant">Quantize Grid</label>
                <select id="a2m-bass-quant">
                  <option value="0">Off (Natural Pocket)</option>
                  <option value="4">1/16 Note Grid</option>
                  <option value="2">1/8 Note Grid</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-bass-minms">Min Note (ms)</label>
                <input type="number" id="a2m-bass-minms" min="30" max="500" step="10" value="80">
              </div>
            </div>

            <label class="check-row" style="margin-bottom: 12px;" data-tip="Removes drums (HPSS) and low-passes below 240 Hz before pitch tracking. Turn off when feeding a clean isolated Bass DI/Amp stem.">
              <input type="checkbox" id="a2m-bass-hpss">
              <span>Isolate low-end harmonic bass first (enable if input is a full mix)</span>
            </label>

            <div class="action-bar">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="a2m-btn-bass">Detect &amp; Export Bass MIDI</button>
              </div>
            </div>

            <div class="a2m-results-box hidden" id="a2m-bass-results"></div>
          </div>
        </div>
      </div>

      <!-- TAB 5: DRUMS -> MIDI -->
      <div id="a2m-panel-drums" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Multi-Band Drum Detection → GM Ch 10 MIDI</h3>
            <span class="section-meta">Simultaneous Kick / Snare / Toms / Hats / Cymbals</span>
          </div>
          <div class="section-body">
            <div class="field">
              <label class="field-label" for="a2m-drums-in" data-tip="Drum stem or full mix (enable percussive isolation for full mixes).">Audio File (Drum Stem or Full Mix)</label>
              <div class="input-row">
                <input type="text" id="a2m-drums-in" placeholder="/path/to/drums.wav">
                <button type="button" class="btn" id="a2m-drums-browse">Browse...</button>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="a2m-drums-out">Output MIDI Path (Optional)</label>
              <div class="input-row">
                <input type="text" id="a2m-drums-out" placeholder="Auto: <song>_drums.mid next to audio">
                <button type="button" class="btn" id="a2m-drums-out-browse">Folder...</button>
              </div>
            </div>

            <div class="gt-controls">
              <div class="field">
                <label class="field-label" for="a2m-drums-bpm">BPM (Optional)</label>
                <input type="number" id="a2m-drums-bpm" min="30" max="300" step="0.1" placeholder="Auto">
              </div>
              <div class="field">
                <label class="field-label" for="a2m-drums-quant">Quantize Grid</label>
                <select id="a2m-drums-quant">
                  <option value="0">Off (Human Feel)</option>
                  <option value="4">1/16 Note Grid</option>
                  <option value="2">1/8 Note Grid</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="a2m-drums-sens" data-tip="Higher sensitivity picks up softer ghost notes and light hi-hats; lower values keep only main accents.">Sensitivity: <span id="a2m-drums-sens-val">0.55</span></label>
                <input type="range" id="a2m-drums-sens" min="0.10" max="0.95" step="0.05" value="0.55">
              </div>
            </div>

            <div class="a2m-piece-checks">
              <span class="field-label" style="margin-bottom:0; margin-right:6px;">Kit Pieces:</span>
              <label class="check-row"><input type="checkbox" class="a2m-piece" value="kick" checked><span>Kick (36)</span></label>
              <label class="check-row"><input type="checkbox" class="a2m-piece" value="snare" checked><span>Snare (38)</span></label>
              <label class="check-row"><input type="checkbox" class="a2m-piece" value="hihat" checked><span>Hi-Hat (42/46)</span></label>
              <label class="check-row"><input type="checkbox" class="a2m-piece" value="toms" checked><span>Toms (45/47/50)</span></label>
              <label class="check-row"><input type="checkbox" class="a2m-piece" value="cymbals" checked><span>Cymbals (49/51)</span></label>
            </div>

            <label class="check-row" style="margin: 10px 0 12px;">
              <input type="checkbox" id="a2m-drums-hpss" checked>
              <span>Isolate percussive layer first (recommended for full mixes; optional for clean drum stems)</span>
            </label>

            <div class="action-bar">
              <div class="action-left">
                <button type="button" class="btn btn-primary" id="a2m-btn-drums">Detect &amp; Export Drums MIDI</button>
              </div>
            </div>

            <div class="a2m-results-box hidden" id="a2m-drums-results"></div>
          </div>
        </div>
      </div>

      <!-- SHARED PROGRESS & STATUS FOOTER -->
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">Job Status &amp; Output</h3>
          <span class="section-meta" id="a2m-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="meter-wrap" style="margin-top:0;">
            <div class="meter-track"><div class="meter-fill" id="a2m-meter"></div></div>
            <div class="meter-label">
              <span id="a2m-status">Ready.</span>
              <span id="a2m-pct">0%</span>
            </div>
          </div>
          <div class="action-bar hidden" id="a2m-cancel-bar" style="margin-top:10px;">
            <div class="action-left">
              <button type="button" class="btn btn-danger" id="a2m-cancel" data-tip="Stop once the current step finishes.">Cancel</button>
            </div>
          </div>
          <div class="action-bar hidden" id="a2m-reveal-bar" style="margin-top:10px;">
            <div class="action-left">
              <button type="button" class="btn" id="a2m-btn-reveal">Open Output in Finder</button>
            </div>
          </div>
          <div class="notice hidden" id="a2m-notice"></div>
        </div>
      </div>
    `;

    const stateMeta = container.querySelector("#a2m-state-meta");
    const meterFill = container.querySelector("#a2m-meter");
    const statusEl = container.querySelector("#a2m-status");
    const pctEl = container.querySelector("#a2m-pct");
    const noticeEl = container.querySelector("#a2m-notice");
    const revealBar = container.querySelector("#a2m-reveal-bar");
    const revealBtn = container.querySelector("#a2m-btn-reveal");
    const cancelBar = container.querySelector("#a2m-cancel-bar");
    const cancelBtn = container.querySelector("#a2m-cancel");

    const allRunBtns = [
      container.querySelector("#a2m-btn-split"),
      container.querySelector("#a2m-btn-combined"),
      container.querySelector("#a2m-btn-chords"),
      container.querySelector("#a2m-btn-melody"),
      container.querySelector("#a2m-btn-bass"),
      container.querySelector("#a2m-btn-drums"),
    ];

    function setBusy(busy) {
      allRunBtns.forEach((b) => {
        b.disabled = busy;
      });
      cancelBar.classList.toggle("hidden", !busy);
      cancelBtn.disabled = false;
      stateMeta.textContent = busy ? "Running" : "Idle";
    }

    function showNotice(kind, text) {
      noticeEl.className = `notice ${kind}`;
      noticeEl.textContent = text;
      noticeEl.classList.remove("hidden");
    }

    function clearNotice() {
      noticeEl.classList.add("hidden");
    }

    function setSubtab(tabId) {
      container.querySelectorAll("[data-a2m-tab]").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.a2mTab === tabId);
      });
      ["split", "chords", "melody", "bass", "drums"].forEach((id) => {
        container.querySelector(`#a2m-panel-${id}`).classList.toggle("hidden", id !== tabId);
      });
    }

    container.querySelectorAll("[data-a2m-tab]").forEach((btn) => {
      btn.addEventListener("click", () => setSubtab(btn.dataset.a2mTab));
    });

    // Slider readouts
    container.querySelector("#a2m-chords-smooth").addEventListener("input", (e) => {
      container.querySelector("#a2m-chords-smooth-val").textContent = Number(e.target.value).toFixed(2);
    });
    container.querySelector("#a2m-drums-sens").addEventListener("input", (e) => {
      container.querySelector("#a2m-drums-sens-val").textContent = Number(e.target.value).toFixed(2);
    });

    // File / folder browsers
    async function pickAudioInto(inputId) {
      const res = await ctx.callApi("pick_file", "Select Audio File", AUDIO_FILTERS);
      if (res && res.ok && res.path) {
        container.querySelector(inputId).value = res.path;
        clearNotice();
      }
    }

    async function pickFolderInto(inputId) {
      const res = await ctx.callApi("pick_folder", "Select Output Folder");
      if (res && res.ok && res.path) {
        container.querySelector(inputId).value = res.path;
      }
    }

    container.querySelector("#a2m-split-browse").addEventListener("click", () => pickAudioInto("#a2m-split-in"));
    container.querySelector("#a2m-split-out-browse").addEventListener("click", () => pickFolderInto("#a2m-split-out"));
    container.querySelector("#a2m-chords-browse").addEventListener("click", () => pickAudioInto("#a2m-chords-in"));
    container.querySelector("#a2m-chords-out-browse").addEventListener("click", () => pickFolderInto("#a2m-chords-out"));
    container.querySelector("#a2m-melody-browse").addEventListener("click", () => pickAudioInto("#a2m-melody-in"));
    container.querySelector("#a2m-melody-out-browse").addEventListener("click", () => pickFolderInto("#a2m-melody-out"));
    container.querySelector("#a2m-bass-browse").addEventListener("click", () => pickAudioInto("#a2m-bass-in"));
    container.querySelector("#a2m-bass-out-browse").addEventListener("click", () => pickFolderInto("#a2m-bass-out"));
    container.querySelector("#a2m-drums-browse").addEventListener("click", () => pickAudioInto("#a2m-drums-in"));
    container.querySelector("#a2m-drums-out-browse").addEventListener("click", () => pickFolderInto("#a2m-drums-out"));

    cancelBtn.addEventListener("click", async () => {
      if (!activeJobId) return;
      cancelBtn.disabled = true;
      statusEl.textContent = "Cancelling after the current step...";
      await ctx.callApi("cancel_job", activeJobId);
    });

    // Tell the user how to line the audio up when the song doesn't start on the beat
    function alignmentHint(p) {
      if (p.grid_shift_sec > 0) {
        return ` To line up with this quantized MIDI, move your audio ${p.grid_shift_sec}s later.`;
      }
      if (p.first_beat_sec > 0) {
        return ` The MIDI lines up with the audio, but the song's first beat is ${p.first_beat_sec}s in, so it won't sit on your DAW's grid.`;
      }
      return "";
    }

    revealBtn.addEventListener("click", async () => {
      if (lastRevealPath) await ctx.callApi("reveal_in_finder", lastRevealPath);
    });

    async function launchJob(apiMethod, toolTag, params, startMsg) {
      clearNotice();
      revealBar.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";
      statusEl.textContent = startMsg;
      setBusy(true);
      try {
        const res = await ctx.callApi(apiMethod, params);
        if (!res || !res.ok) {
          setBusy(false);
          statusEl.textContent = "Error.";
          showNotice("error", (res && res.error) || "Could not start job.");
          return;
        }
        activeJobId = res.job_id;
        activeTool = toolTag;
      } catch (err) {
        setBusy(false);
        statusEl.textContent = "Error.";
        showNotice("error", err.message || String(err));
      }
    }

    container.querySelector("#a2m-btn-split").addEventListener("click", () => {
      launchJob(
        "run_a2m_split",
        "a2m_split",
        {
          input_path: container.querySelector("#a2m-split-in").value.trim(),
          output_dir: container.querySelector("#a2m-split-out").value.trim(),
          engine: container.querySelector("#a2m-split-engine").value,
        },
        "Starting stem separation..."
      );
    });

    container.querySelector("#a2m-btn-combined").addEventListener("click", () => {
      launchJob(
        "run_a2m_combined",
        "a2m_combined",
        {
          input_path: container.querySelector("#a2m-split-in").value.trim(),
          output_dir: container.querySelector("#a2m-split-out").value.trim(),
          engine: container.querySelector("#a2m-split-engine").value,
          bpm: container.querySelector("#a2m-combined-bpm").value.trim(),
          bass_preset: container.querySelector("#a2m-combined-bass").value,
          melody_preset: "lead",
          include_sevenths: true,
        },
        "Starting 1-click stem split + 4-track MIDI extraction..."
      );
    });

    container.querySelector("#a2m-btn-chords").addEventListener("click", () => {
      launchJob(
        "run_a2m_chords",
        "a2m_chords",
        {
          input_path: container.querySelector("#a2m-chords-in").value.trim(),
          output_path: container.querySelector("#a2m-chords-out").value.trim(),
          bpm: container.querySelector("#a2m-chords-bpm").value.trim(),
          include_sevenths: container.querySelector("#a2m-chords-vocab").value === "sevenths",
          grid_resolution: container.querySelector("#a2m-chords-grid").value,
          smoothing: parseFloat(container.querySelector("#a2m-chords-smooth").value),
          isolate_harmonic: container.querySelector("#a2m-chords-hpss").checked,
        },
        "Starting chord detection..."
      );
    });

    container.querySelector("#a2m-btn-melody").addEventListener("click", () => {
      launchJob(
        "run_a2m_melody",
        "a2m_melody",
        {
          input_path: container.querySelector("#a2m-melody-in").value.trim(),
          output_path: container.querySelector("#a2m-melody-out").value.trim(),
          range_preset: container.querySelector("#a2m-melody-range").value,
          bpm: container.querySelector("#a2m-melody-bpm").value.trim(),
          quantize_subdiv: parseInt(container.querySelector("#a2m-melody-quant").value, 10),
          min_note_ms: parseInt(container.querySelector("#a2m-melody-minms").value, 10) || 80,
          isolate_harmonic: container.querySelector("#a2m-melody-hpss").checked,
        },
        "Starting melody pitch tracking..."
      );
    });

    container.querySelector("#a2m-btn-bass").addEventListener("click", () => {
      launchJob(
        "run_a2m_bass",
        "a2m_bass",
        {
          input_path: container.querySelector("#a2m-bass-in").value.trim(),
          output_path: container.querySelector("#a2m-bass-out").value.trim(),
          range_preset: container.querySelector("#a2m-bass-range").value,
          bpm: container.querySelector("#a2m-bass-bpm").value.trim(),
          quantize_subdiv: parseInt(container.querySelector("#a2m-bass-quant").value, 10),
          min_note_ms: parseInt(container.querySelector("#a2m-bass-minms").value, 10) || 80,
          isolate_harmonic: container.querySelector("#a2m-bass-hpss").checked,
        },
        "Starting bassline pitch tracking..."
      );
    });

    container.querySelector("#a2m-btn-drums").addEventListener("click", () => {
      const pieces = Array.from(container.querySelectorAll(".a2m-piece:checked")).map((c) => c.value);
      launchJob(
        "run_a2m_drums",
        "a2m_drums",
        {
          input_path: container.querySelector("#a2m-drums-in").value.trim(),
          output_path: container.querySelector("#a2m-drums-out").value.trim(),
          bpm: container.querySelector("#a2m-drums-bpm").value.trim(),
          quantize_subdiv: parseInt(container.querySelector("#a2m-drums-quant").value, 10),
          sensitivity: parseFloat(container.querySelector("#a2m-drums-sens").value),
          isolate_percussive: container.querySelector("#a2m-drums-hpss").checked,
          enabled_pieces: pieces,
        },
        "Starting multi-band drum detection..."
      );
    });

    function renderSplitResults(payload, isCombined) {
      const box = container.querySelector("#a2m-split-results");
      box.innerHTML = "";
      box.classList.remove("hidden");

      const hdr = document.createElement("div");
      hdr.className = "a2m-res-title";
      hdr.textContent = isCombined
        ? `Combined 4-Track MIDI Ready (${payload.key} @ ${payload.bpm} BPM)`
        : `Extracted Stems (${payload.engine})`;
      box.appendChild(hdr);

      if (isCombined && payload.combined_midi_path) {
        const combP = document.createElement("div");
        combP.className = "a2m-res-sub";
        combP.textContent =
          `Combined MIDI: ${payload.combined_midi_path}  (plus individual _chords, _melody, _bass, _drums .mid files)`;
        box.appendChild(combP);
      }

      const stems = payload.stems || {};
      const list = document.createElement("div");
      list.className = "a2m-stem-list";
      Object.values(stems).forEach((st) => {
        const row = document.createElement("div");
        row.className = "a2m-stem-row";

        const info = document.createElement("div");
        info.className = "a2m-stem-info";
        const lbl = document.createElement("strong");
        lbl.textContent = st.label || st.key;
        const pathEl = document.createElement("span");
        pathEl.className = "a2m-stem-path";
        pathEl.textContent = st.path;
        info.appendChild(lbl);
        info.appendChild(pathEl);

        const actions = document.createElement("div");
        actions.className = "a2m-stem-actions";

        const sendChords = document.createElement("button");
        sendChords.type = "button";
        sendChords.className = "btn gt-load-chord-btn";
        sendChords.textContent = "→ Chords";
        sendChords.addEventListener("click", () => {
          container.querySelector("#a2m-chords-in").value = st.path;
          container.querySelector("#a2m-chords-hpss").checked = false;
          setSubtab("chords");
        });

        const sendMel = document.createElement("button");
        sendMel.type = "button";
        sendMel.className = "btn gt-load-chord-btn";
        sendMel.textContent = "→ Melody";
        sendMel.addEventListener("click", () => {
          container.querySelector("#a2m-melody-in").value = st.path;
          container.querySelector("#a2m-melody-hpss").checked = false;
          setSubtab("melody");
        });

        const sendBass = document.createElement("button");
        sendBass.type = "button";
        sendBass.className = "btn gt-load-chord-btn";
        sendBass.textContent = "→ Bass";
        sendBass.addEventListener("click", () => {
          container.querySelector("#a2m-bass-in").value = st.path;
          container.querySelector("#a2m-bass-hpss").checked = false;
          setSubtab("bass");
        });

        const sendDrums = document.createElement("button");
        sendDrums.type = "button";
        sendDrums.className = "btn gt-load-chord-btn";
        sendDrums.textContent = "→ Drums";
        sendDrums.addEventListener("click", () => {
          container.querySelector("#a2m-drums-in").value = st.path;
          container.querySelector("#a2m-drums-hpss").checked = false;
          setSubtab("drums");
        });

        actions.appendChild(sendChords);
        actions.appendChild(sendMel);
        actions.appendChild(sendBass);
        actions.appendChild(sendDrums);
        row.appendChild(info);
        row.appendChild(actions);
        list.appendChild(row);
      });
      box.appendChild(list);
    }

    function renderChordResults(payload) {
      const box = container.querySelector("#a2m-chords-results");
      box.innerHTML = "";
      box.classList.remove("hidden");

      const hdr = document.createElement("div");
      hdr.className = "a2m-res-title";
      hdr.textContent = `Detected ${payload.chord_count} Chords · Key: ${payload.key} · ${payload.bpm} BPM`;
      box.appendChild(hdr);

      const sub = document.createElement("div");
      sub.className = "a2m-res-sub";
      sub.textContent = `MIDI Saved: ${payload.midi_path}`;
      box.appendChild(sub);

      const strip = document.createElement("div");
      strip.className = "a2m-chord-strip";
      (payload.chords || []).forEach((ch) => {
        const pill = document.createElement("div");
        pill.className = "a2m-chord-pill";
        pill.title = `${ch.start_sec}s – ${ch.end_sec}s (conf ${ch.confidence})`;
        const b = document.createElement("span");
        b.className = "a2m-chord-bar";
        b.textContent = `B${ch.bar}`;
        const s = document.createElement("span");
        s.className = "a2m-chord-sym";
        s.textContent = ch.symbol;
        pill.appendChild(b);
        pill.appendChild(s);
        strip.appendChild(pill);
      });
      box.appendChild(strip);
    }

    function renderPitchResults(boxId, payload) {
      const box = container.querySelector(boxId);
      box.innerHTML = "";
      box.classList.remove("hidden");

      const hdr = document.createElement("div");
      hdr.className = "a2m-res-title";
      hdr.textContent = `Extracted ${payload.note_count} ${payload.track_name} Notes · Range: ${payload.pitch_range} · ${payload.bpm} BPM`;
      box.appendChild(hdr);

      const sub = document.createElement("div");
      sub.className = "a2m-res-sub";
      sub.textContent = `MIDI Saved: ${payload.midi_path}`;
      box.appendChild(sub);

      const preview = (payload.notes || []).slice(0, 48).map((n) => n.note_name).join("  ");
      if (preview) {
        const p = document.createElement("div");
        p.className = "a2m-note-preview";
        p.textContent = `First notes: ${preview}${payload.note_count > 48 ? " ..." : ""}`;
        box.appendChild(p);
      }
    }

    function renderDrumResults(payload) {
      const box = container.querySelector("#a2m-drums-results");
      box.innerHTML = "";
      box.classList.remove("hidden");

      const hdr = document.createElement("div");
      hdr.className = "a2m-res-title";
      hdr.textContent = `Detected ${payload.hit_count} Drum Hits · ${payload.bpm} BPM (GM Ch 10)`;
      box.appendChild(hdr);

      const sub = document.createElement("div");
      sub.className = "a2m-res-sub";
      sub.textContent = `MIDI Saved: ${payload.midi_path}`;
      box.appendChild(sub);

      const rows = payload.summary || [];
      if (rows.length) {
        const tbl = document.createElement("table");
        tbl.className = "kv-table";
        const trh = document.createElement("tr");
        ["Kit Piece", "GM Note", "Detected Hits"].forEach((col) => {
          const th = document.createElement("th");
          th.textContent = col;
          trh.appendChild(th);
        });
        tbl.appendChild(trh);
        rows.forEach((r) => {
          const tr = document.createElement("tr");
          [r.label, String(r.midi), String(r.count)].forEach((val) => {
            const td = document.createElement("td");
            td.textContent = val;
            tr.appendChild(td);
          });
          tbl.appendChild(tr);
        });
        box.appendChild(tbl);
      }
    }

    ctx.subscribeEvents((ev) => {
      if (!activeTool || ev.tool !== activeTool) return;
      if (activeJobId && ev.job_id !== activeJobId) return;

      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        meterFill.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (ev.message) statusEl.textContent = ev.message;
      } else if (ev.kind === "done") {
        const finishedTool = activeTool;
        setBusy(false);
        activeJobId = null;
        activeTool = null;
        meterFill.style.width = "100%";
        pctEl.textContent = "100%";
        statusEl.textContent = "Complete.";

        const p = ev.payload || {};
        if (finishedTool === "a2m_split") {
          lastRevealPath = p.output_dir || "";
          renderSplitResults(p, false);
          showNotice("ok", `Stems written to ${lastRevealPath}`);
        } else if (finishedTool === "a2m_combined") {
          lastRevealPath = p.midi_dir || p.combined_midi_path || "";
          renderSplitResults(p, true);
          if (p.chords) renderChordResults(p.chords);
          if (p.melody) renderPitchResults("#a2m-melody-results", p.melody);
          if (p.bass) renderPitchResults("#a2m-bass-results", p.bass);
          if (p.drums) renderDrumResults(p.drums);
          showNotice(
            "ok",
            `Combined 4-track MIDI ready (${p.key} @ ${p.bpm} BPM) -> ${p.combined_midi_path}.${alignmentHint(p)}`
          );
        } else if (finishedTool === "a2m_chords") {
          lastRevealPath = p.midi_path || "";
          renderChordResults(p);
          showNotice("ok", `${p.chord_count} chords (${p.key} @ ${p.bpm} BPM) -> ${p.midi_path}.${alignmentHint(p)}`);
        } else if (finishedTool === "a2m_melody") {
          lastRevealPath = p.midi_path || "";
          renderPitchResults("#a2m-melody-results", p);
          showNotice("ok", `${p.note_count} ${p.track_name} notes -> ${p.midi_path}.${alignmentHint(p)}`);
        } else if (finishedTool === "a2m_bass") {
          lastRevealPath = p.midi_path || "";
          renderPitchResults("#a2m-bass-results", p);
          showNotice("ok", `${p.note_count} Bass notes -> ${p.midi_path}.${alignmentHint(p)}`);
        } else if (finishedTool === "a2m_drums") {
          lastRevealPath = p.midi_path || "";
          renderDrumResults(p);
          showNotice("ok", `${p.hit_count} drum hits (GM Ch 10) -> ${p.midi_path}.${alignmentHint(p)}`);
        }

        if (lastRevealPath) revealBar.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setBusy(false);
        activeJobId = null;
        activeTool = null;
        const cancelled = Boolean(ev.payload && ev.payload.cancelled);
        statusEl.textContent = cancelled ? "Cancelled." : "Error.";
        showNotice(cancelled ? "warn" : "error", ev.message || "Audio to MIDI processing failed.");
      }
    });

    // Query backend capabilities (DSP + optional Demucs AI)
    ctx
      .callApi("a2m_capabilities")
      .then((res) => {
        if (!res || !res.ok) return;
        const engSel = container.querySelector("#a2m-split-engine");
        engSel.innerHTML = "";
        (res.backends || []).forEach((b) => {
          const opt = document.createElement("option");
          opt.value = b.id;
          opt.textContent = b.available ? b.name : `${b.name} (Not Installed)`;
          opt.disabled = !b.available;
          engSel.appendChild(opt);
        });
        const metaEl = container.querySelector("#a2m-backend-meta");
        metaEl.textContent = res.demucs_available
          ? "DSP + Demucs AI Ready"
          : "Built-in DSP Ready (Demucs Optional)";
        const hintEl = container.querySelector("#a2m-demucs-hint");
        if (res.demucs_hint) {
          hintEl.textContent = res.demucs_hint;
          hintEl.classList.remove("hidden");
        }
      })
      .catch(() => {});
  }

  window.StellarTools.AudioToMidi = { mount };
})();
