/*
 * ST-01 — Silent Buffer Tool Panel
 * Wraps silent_buffer/silent_buffer.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function mount(container, ctx) {
    let mode = "folder";
    let activeJobId = null;
    let lastOutputFolder = "";

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Source Audio</h3>
          <span class="section-meta">WAV Master Input</span>
        </div>
        <div class="section-body">
          <div class="field">
            <span class="field-label" data-tip="Choose whether to process a single WAV master or batch-process an entire folder of WAV files.">Input Mode</span>
            <div class="seg-group" id="sb-mode-group">
              <button type="button" class="seg-btn active" data-mode="folder" data-tip="Batch-process every WAV in a folder; output goes to processed_uploads/ inside it.">Folder Batch</button>
              <button type="button" class="seg-btn" data-mode="file" data-tip="Process a single WAV file and output to processed_uploads/ next to it.">Single WAV File</button>
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="sb-path" id="sb-path-label" data-tip="Path to your WAV file or folder. You can also type or paste a path directly.">Source Folder</label>
            <div class="input-row">
              <input type="text" id="sb-path" placeholder="/path/to/masters/folder" data-tip="Path to your WAV file or folder. You can also type or paste a path directly.">
              <button type="button" class="btn" id="sb-browse" data-tip="Open a native file picker to select a WAV file or folder.">Browse...</button>
            </div>
            <div class="field-hint">Outputs write to a <code>processed_uploads/</code> subfolder. Original masters are never overwritten.</div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Buffer &amp; Export Parameters</h3>
          <span class="section-meta">24/32-bit Preserved</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="sb-buffer-ms" data-tip="How much silence to prepend (ms). 500 ms is the recommended minimum for most DAWs and streaming platforms.">Silence Buffer (ms)</label>
              <input type="number" id="sb-buffer-ms" value="500" min="1" max="10000" step="50" data-tip="How much silence to prepend (ms). 500 ms is the recommended minimum for most DAWs and streaming platforms.">
              <div class="field-hint">Required leading silence (default 500 ms).</div>
            </div>
            <div class="field">
              <label class="field-label" for="sb-fade-ms" data-tip="Fade-in applied to the very start of the audio (ms). Prevents a click at the zero-crossing when silence is joined to audio.">Micro Fade-In (ms)</label>
              <input type="number" id="sb-fade-ms" value="10" min="0" max="500" step="1" data-tip="Fade-in applied to the very start of the audio (ms). Prevents a click at the zero-crossing when silence is joined to audio.">
              <div class="field-hint">Prevents zero-crossing click on cut starts.</div>
            </div>
            <div class="field">
              <label class="field-label" for="sb-threshold" data-tip="If the leading buffer window of audio is quieter than this level (dBFS), the file is considered already silent and is copied as-is without modification.">Silence Threshold (dBFS)</label>
              <input type="number" id="sb-threshold" value="-60" min="-120" max="-10" step="1" data-tip="If the leading buffer window of audio is quieter than this level (dBFS), the file is considered already silent and is copied as-is without modification.">
              <div class="field-hint">Intro RMS at or below this passes untouched.</div>
            </div>
          </div>

          <div class="form-grid" style="margin-top: 12px; align-items: end;">
            <div class="field">
              <label class="check-row" data-tip="Also export an MP3 alongside the processed WAV. Useful for upload-ready delivery files.">
                <input type="checkbox" id="sb-gen-mp3" checked>
                <span>Also export MP3 alongside WAV</span>
              </label>
            </div>
            <div class="field">
              <label class="field-label" for="sb-bitrate" data-tip="MP3 encoding bitrate. 320k is the highest quality and recommended for music distribution.">MP3 Bitrate</label>
              <select id="sb-bitrate" data-tip="MP3 encoding bitrate. 320k is the highest quality and recommended for music distribution.">
                <option value="320k" selected>320 kbps (CBR)</option>
                <option value="256k">256 kbps (CBR)</option>
                <option value="192k">192 kbps (CBR)</option>
                <option value="128k">128 kbps (CBR)</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Run Pipeline</h3>
          <span class="section-meta" id="sb-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="action-bar">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="sb-run" data-tip="Start processing. Output files are saved to a processed_uploads/ folder next to your source.">Run Silent Buffer</button>
              <button type="button" class="btn btn-danger hidden" id="sb-cancel" data-tip="Stop batch processing after the current file finishes.">Cancel</button>
              <button type="button" class="btn hidden" id="sb-open-out" data-tip="Open the processed_uploads/ folder in Finder.">Open Output Folder</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="sb-meter"></div></div>
            <div class="meter-label">
              <span id="sb-status">Ready.</span>
              <span id="sb-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="sb-notice"></div>
        </div>
      </div>
    `;

    const pathInput = container.querySelector("#sb-path");
    const pathLabel = container.querySelector("#sb-path-label");
    const browseBtn = container.querySelector("#sb-browse");
    const genMp3 = container.querySelector("#sb-gen-mp3");
    const bitrateSelect = container.querySelector("#sb-bitrate");
    const runBtn = container.querySelector("#sb-run");
    const cancelBtn = container.querySelector("#sb-cancel");
    const openOutBtn = container.querySelector("#sb-open-out");
    const meterFill = container.querySelector("#sb-meter");
    const statusEl = container.querySelector("#sb-status");
    const pctEl = container.querySelector("#sb-pct");
    const stateMeta = container.querySelector("#sb-state-meta");
    const noticeEl = container.querySelector("#sb-notice");

    function showNotice(kind, text) {
      noticeEl.className = `notice ${kind}`;
      noticeEl.textContent = text;
    }

    function clearNotice() {
      noticeEl.className = "notice hidden";
      noticeEl.textContent = "";
    }

    function setRunning(running) {
      runBtn.disabled = running;
      cancelBtn.classList.toggle("hidden", !running);
      stateMeta.textContent = running ? "Running" : "Idle";
    }

    container.querySelectorAll("#sb-mode-group .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        mode = btn.dataset.mode;
        container.querySelectorAll("#sb-mode-group .seg-btn").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        pathLabel.textContent = mode === "folder" ? "Source Folder" : "Source WAV File";
        pathInput.placeholder =
          mode === "folder" ? "/path/to/masters/folder" : "/path/to/master_track.wav";
      });
    });

    genMp3.addEventListener("change", () => {
      bitrateSelect.disabled = !genMp3.checked;
    });

    browseBtn.addEventListener("click", async () => {
      try {
        const res =
          mode === "folder"
            ? await ctx.callApi("pick_folder", "Select WAV Master Folder")
            : await ctx.callApi("pick_file", "Select WAV File", ["WAV Audio (*.wav)", "All files (*.*)"]);
        if (res && res.ok && res.path) {
          pathInput.value = res.path;
          clearNotice();
        } else if (res && res.error) {
          showNotice("warn", res.error);
        }
      } catch (err) {
        showNotice("error", err.message);
      }
    });

    openOutBtn.addEventListener("click", async () => {
      if (!lastOutputFolder) return;
      const res = await ctx.callApi("reveal_in_finder", lastOutputFolder);
      if (res && !res.ok && res.error) {
        showNotice("error", res.error);
      }
    });

    cancelBtn.addEventListener("click", async () => {
      if (!activeJobId) return;
      await ctx.callApi("cancel_job", activeJobId);
      statusEl.textContent = "Cancelling...";
    });

    runBtn.addEventListener("click", async () => {
      clearNotice();
      openOutBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";

      const params = {
        target_path: pathInput.value.trim(),
        mode,
        buffer_ms: parseInt(container.querySelector("#sb-buffer-ms").value, 10),
        fade_ms: parseInt(container.querySelector("#sb-fade-ms").value, 10),
        threshold_db: parseFloat(container.querySelector("#sb-threshold").value),
        generate_mp3: genMp3.checked,
        bitrate: bitrateSelect.value,
      };

      try {
        setRunning(true);
        statusEl.textContent = "Starting...";
        const res = await ctx.callApi("run_silent_buffer", params);
        if (!res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Failed to start Silent Buffer.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputFolder = res.output_folder || "";
      } catch (err) {
        setRunning(false);
        statusEl.textContent = "Failed.";
        showNotice("error", err.message);
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "silent_buffer" || (activeJobId && ev.job_id !== activeJobId)) return;
      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        meterFill.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (ev.message) statusEl.textContent = ev.message;
      } else if (ev.kind === "status" && ev.message) {
        statusEl.textContent = ev.message;
      } else if (ev.kind === "done") {
        setRunning(false);
        activeJobId = null;
        meterFill.style.width = "100%";
        pctEl.textContent = "100%";
        const p = ev.payload || {};
        if (p.output_folder) lastOutputFolder = p.output_folder;
        const summary = `Processed ${p.processed ?? 0} file(s)` + (p.errors ? ` (${p.errors} error(s))` : "") + `. Output: ${lastOutputFolder}`;
        statusEl.textContent = "Complete.";
        showNotice(p.errors ? "warn" : "ok", summary);
        if (lastOutputFolder) openOutBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setRunning(false);
        activeJobId = null;
        statusEl.textContent = ev.payload && ev.payload.cancelled ? "Cancelled." : "Error.";
        showNotice(ev.payload && ev.payload.cancelled ? "warn" : "error", ev.message || "Job failed.");
      }
    });
  }

  window.StellarTools.SilentBuffer = { mount };
})();
