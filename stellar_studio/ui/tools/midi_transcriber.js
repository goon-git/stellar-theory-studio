/*
 * ST-06 — MIDI Transcriber Tool Panel
 * Wraps midi_transcriber/midi_transcribe_engine.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function mount(container, ctx) {
    let activeJobId = null;
    let lastOutputFolder = "";
    let titleAuto = true;
    let outAuto = true;

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. MIDI Source &amp; Output</h3>
          <span class="section-meta" id="mt-lily-status">Checking LilyPond...</span>
        </div>
        <div class="section-body">
          <div class="field">
            <label class="field-label" for="mt-midi" data-tip="Exported Type 0 or Type 1 MIDI file (e.g. from Logic Pro) with chords and melody tracks.">MIDI File (.mid)</label>
            <div class="input-row">
              <input type="text" id="mt-midi" placeholder="/path/to/song.mid" data-tip="Path to the input .mid file.">
              <button type="button" class="btn" id="mt-browse-midi" data-tip="Browse for a MIDI file.">Browse...</button>
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="mt-outdir" data-tip="Folder where the generated ChordChart and LeadSheet PDFs / .ly file are written.">Output Folder</label>
            <div class="input-row">
              <input type="text" id="mt-outdir" placeholder="Auto: same folder as MIDI file" data-tip="Destination folder for generated charts.">
              <button type="button" class="btn" id="mt-browse-out" data-tip="Choose output folder.">Browse...</button>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Score Details &amp; Transposition</h3>
          <span class="section-meta">Concert ChordChart + Transposed LeadSheet</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="mt-title" data-tip="Title printed at the top of both PDF sheets. Auto-filled from the MIDI filename.">Song Title</label>
              <input type="text" id="mt-title" placeholder="Auto from MIDI filename">
            </div>
            <div class="field">
              <label class="field-label" for="mt-composer" data-tip="Composer credit printed in the score header.">Composer</label>
              <input type="text" id="mt-composer" value="" placeholder="Your name">
            </div>
            <div class="field">
              <label class="field-label" for="mt-inst" data-tip="Target instrument for the Lead Sheet. Bb/Eb/F instruments automatically transpose both the written melody AND lead-sheet chord symbols while keeping the Chord Chart in concert pitch.">Instrument</label>
              <select id="mt-inst" data-tip="Concert or transposing instrument (C, Bb, Eb, F).">
                <option value="c">C (Concert)</option>
              </select>
            </div>
          </div>

          <div class="form-grid" style="margin-top: 12px;">
            <div class="field">
              <label class="check-row" data-tip="Run LilyPond to compile ChordChart.pdf and LeadSheet.pdf automatically.">
                <input type="checkbox" id="mt-pdf" checked>
                <span>Compile PDFs with LilyPond</span>
              </label>
            </div>
            <div class="field">
              <label class="check-row" data-tip="Keep the generated .ly LilyPond source file for manual tweaking after PDF compilation.">
                <input type="checkbox" id="mt-ly" checked>
                <span>Keep LilyPond (.ly) source file</span>
              </label>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Transcribe</h3>
          <span class="section-meta" id="mt-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="action-bar">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="mt-run" data-tip="Parse MIDI, identify chords/melody/rehearsal marks, and generate charts.">Generate Charts</button>
              <button type="button" class="btn hidden" id="mt-open-out" data-tip="Open the output folder in Finder.">Open Output Folder</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="mt-meter"></div></div>
            <div class="meter-label">
              <span id="mt-status">Ready.</span>
              <span id="mt-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="mt-notice"></div>
        </div>
      </div>
    `;

    const midiInput = container.querySelector("#mt-midi");
    const outInput = container.querySelector("#mt-outdir");
    const titleInput = container.querySelector("#mt-title");
    const composerInput = container.querySelector("#mt-composer");
    const COMPOSER_KEY = "stellar.midiTranscriber.composer";
    try { composerInput.value = localStorage.getItem(COMPOSER_KEY) || ""; } catch (_) { /* storage unavailable */ }
    composerInput.addEventListener("change", () => {
      try { localStorage.setItem(COMPOSER_KEY, composerInput.value.trim()); } catch (_) { /* storage unavailable */ }
    });
    const instSelect = container.querySelector("#mt-inst");
    const pdfCheck = container.querySelector("#mt-pdf");
    const lyCheck = container.querySelector("#mt-ly");
    const lilyStatus = container.querySelector("#mt-lily-status");
    const runBtn = container.querySelector("#mt-run");
    const openOutBtn = container.querySelector("#mt-open-out");
    const meterFill = container.querySelector("#mt-meter");
    const statusEl = container.querySelector("#mt-status");
    const pctEl = container.querySelector("#mt-pct");
    const stateMeta = container.querySelector("#mt-state-meta");
    const noticeEl = container.querySelector("#mt-notice");

    function showNotice(kind, text) {
      noticeEl.className = `notice ${kind}`;
      noticeEl.textContent = text;
    }

    function clearNotice() {
      noticeEl.className = "notice hidden";
      noticeEl.textContent = "";
    }

    titleInput.addEventListener("input", () => {
      titleAuto = !titleInput.value.trim();
    });
    outInput.addEventListener("input", () => {
      outAuto = !outInput.value.trim();
    });

    function onMidiChosen(path) {
      midiInput.value = path;
      const parts = path.split(/[\\/]/);
      const fname = parts.pop() || "";
      const stem = fname.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
      if (titleAuto && stem) titleInput.value = stem;
      if (outAuto && parts.length) outInput.value = parts.join("/");
      clearNotice();
    }

    container.querySelector("#mt-browse-midi").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select MIDI File", ["MIDI Files (*.mid;*.midi)", "All files (*.*)"]);
      if (res && res.ok && res.path) onMidiChosen(res.path);
      else if (res && res.error) showNotice("warn", res.error);
    });

    container.querySelector("#mt-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Output Folder");
      if (res && res.ok && res.path) {
        outInput.value = res.path;
        outAuto = false;
      } else if (res && res.error) showNotice("warn", res.error);
    });

    openOutBtn.addEventListener("click", async () => {
      if (lastOutputFolder) await ctx.callApi("reveal_in_finder", lastOutputFolder);
    });

    runBtn.addEventListener("click", async () => {
      clearNotice();
      openOutBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";
      try {
        runBtn.disabled = true;
        stateMeta.textContent = "Running";
        statusEl.textContent = "Starting MIDI transcription...";
        const res = await ctx.callApi("run_midi_transcriber", {
          midi_path: midiInput.value.trim(),
          out_dir: outInput.value.trim(),
          title: titleInput.value.trim(),
          composer: composerInput.value.trim(),
          instrument: instSelect.value,
          compile_pdf: pdfCheck.checked,
          keep_ly: lyCheck.checked,
        });
        if (!res.ok) {
          runBtn.disabled = false;
          stateMeta.textContent = "Idle";
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Could not start transcription.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputFolder = res.output_folder || "";
      } catch (err) {
        runBtn.disabled = false;
        stateMeta.textContent = "Idle";
        showNotice("error", err.message);
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "midi_transcriber" || (activeJobId && ev.job_id !== activeJobId)) return;
      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        meterFill.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (ev.message) statusEl.textContent = ev.message;
      } else if (ev.kind === "done") {
        runBtn.disabled = false;
        stateMeta.textContent = "Idle";
        activeJobId = null;
        meterFill.style.width = "100%";
        pctEl.textContent = "100%";
        statusEl.textContent = "Complete.";
        const p = ev.payload || {};
        if (p.output_folder) lastOutputFolder = p.output_folder;
        const pdfCount = (p.pdfs || []).length;
        showNotice(
          "ok",
          `${p.total_measures} bars @ ${p.bpm} BPM (${p.instrument}) — ` +
            (pdfCount ? `${pdfCount} PDF(s) compiled` : "LilyPond .ly written") +
            ` -> ${lastOutputFolder}`
        );
        if (lastOutputFolder) openOutBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        runBtn.disabled = false;
        stateMeta.textContent = "Idle";
        activeJobId = null;
        statusEl.textContent = "Error.";
        showNotice("error", ev.message || "Transcription failed.");
      }
    });

    // Populate instrument list & LilyPond status
    ctx.callApi("midi_list_instruments").then((res) => {
      if (!res || !res.ok) return;
      instSelect.innerHTML = "";
      (res.instruments || []).forEach((inst) => {
        const opt = document.createElement("option");
        opt.value = inst.key;
        opt.textContent = inst.semitones_up
          ? `${inst.display} (+${inst.semitones_up} st)`
          : inst.display;
        instSelect.appendChild(opt);
      });
      lilyStatus.textContent = res.lilypond_ok ? "LilyPond: Ready" : "LilyPond: Not Found (.ly only)";
      lilyStatus.dataset.tip = res.lilypond_ok
        ? `Found at ${res.lilypond_path}`
        : "Install LilyPond (brew install lilypond) to compile PDFs directly; .ly export still works.";
      if (!res.lilypond_ok) pdfCheck.checked = false;
    }).catch(() => {});
  }

  window.StellarTools.MidiTranscriber = { mount };
})();
