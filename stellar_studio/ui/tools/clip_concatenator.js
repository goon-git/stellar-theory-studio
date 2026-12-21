/*
 * ST-05 — Clip Concatenator Tool Panel
 * Wraps clip_concatenator/concat_clips.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function mount(container, ctx) {
    let clips = []; // { path, info? }
    let activeJobId = null;
    let lastOutputPath = "";

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Ordered Clip Queue</h3>
          <span class="section-meta" id="cc-mode-badge">Add 2+ clips</span>
        </div>
        <div class="section-body">
          <div class="action-bar" style="padding-top:0; margin-bottom:10px;">
            <div class="action-left">
              <button type="button" class="btn" id="cc-add" data-tip="Add one or more video clips to the end of the queue.">+ Add Clips...</button>
              <button type="button" class="btn" id="cc-probe" data-tip="Inspect codecs, resolutions, frame rates, and audio tracks with ffprobe.">Probe Queue</button>
              <button type="button" class="btn" id="cc-clear" data-tip="Clear all clips from the queue.">Clear</button>
            </div>
          </div>

          <div class="field" style="margin-bottom: 10px;">
            <div class="input-row">
              <input type="text" id="cc-manual-path" placeholder="Or paste a clip path and press Add" data-tip="Type or paste a full video path to append manually.">
              <button type="button" class="btn" id="cc-add-manual">Add Path</button>
            </div>
          </div>

          <div id="cc-list"></div>
          <div class="notice hidden" id="cc-probe-note"></div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Output &amp; Strategy</h3>
          <span class="section-meta" id="cc-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="field">
            <label class="field-label" for="cc-output" data-tip="Destination .mp4 file path. Cannot overwrite one of the source clips.">Output File (.mp4)</label>
            <div class="input-row">
              <input type="text" id="cc-output" placeholder="Auto: concatenated.mp4 next to first clip" data-tip="Destination .mp4 file path.">
              <button type="button" class="btn" id="cc-browse-out" data-tip="Choose where to save the stitched video.">Save As...</button>
            </div>
          </div>

          <div class="field" style="margin-top: 8px;">
            <label class="check-row" data-tip="By default, uniform clips use instant lossless stream copy (-c copy). Check this to always re-encode and normalize video + audio.">
              <input type="checkbox" id="cc-force-reencode">
              <span>Force re-encode &amp; normalize (H.264 + AAC)</span>
            </label>
          </div>

          <div class="action-bar" style="margin-top: 12px;">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="cc-run" data-tip="Stitch all clips in order into a single MP4.">Concatenate Clips</button>
              <button type="button" class="btn btn-danger hidden" id="cc-cancel" data-tip="Stop stitching. An existing output video is left as it was.">Cancel</button>
              <button type="button" class="btn hidden" id="cc-reveal" data-tip="Reveal the concatenated video in Finder.">Reveal Output</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="cc-meter"></div></div>
            <div class="meter-label">
              <span id="cc-status">Ready.</span>
              <span id="cc-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="cc-notice"></div>
        </div>
      </div>
    `;

    const listEl = container.querySelector("#cc-list");
    const modeBadge = container.querySelector("#cc-mode-badge");
    const probeNote = container.querySelector("#cc-probe-note");
    const outInput = container.querySelector("#cc-output");
    const runBtn = container.querySelector("#cc-run");
    const cancelBtn = container.querySelector("#cc-cancel");
    const revealBtn = container.querySelector("#cc-reveal");
    const meterFill = container.querySelector("#cc-meter");
    const statusEl = container.querySelector("#cc-status");
    const pctEl = container.querySelector("#cc-pct");
    const stateMeta = container.querySelector("#cc-state-meta");
    const noticeEl = container.querySelector("#cc-notice");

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

    function renderQueue() {
      listEl.innerHTML = "";
      if (clips.length === 0) {
        const empty = document.createElement("div");
        empty.className = "field-hint";
        empty.textContent = "No clips queued yet. Add 2 or more videos in playback order.";
        listEl.appendChild(empty);
        modeBadge.textContent = "Add 2+ clips";
        return;
      }

      const tbl = document.createElement("table");
      tbl.className = "kv-table";
      tbl.innerHTML = "<tr><th>#</th><th>Clip</th><th>Specs</th><th>Order</th></tr>";
      clips.forEach((item, idx) => {
        const tr = document.createElement("tr");
        const name = item.path.split(/[\\/]/).pop() || item.path;
        const spec = item.info
          ? `${item.info.width}x${item.info.height} ${item.info.codec} ${Number(item.info.fps || 0).toFixed(2)}fps` +
            (item.info.has_audio ? ` / ${item.info.audio_codec || "audio"}` : " / silent")
          : "Not probed";

        const tdIdx = document.createElement("td");
        tdIdx.textContent = String(idx + 1).padStart(2, "0");

        const tdName = document.createElement("td");
        tdName.textContent = name;
        tdName.title = item.path;

        const tdSpec = document.createElement("td");
        tdSpec.textContent = spec;
        tdSpec.style.color = "var(--st-text-dim)";

        const tdAct = document.createElement("td");
        tdAct.style.whiteSpace = "nowrap";
        const mkBtn = (lbl, tip, fn, disabled = false) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "console-btn";
          b.style.marginRight = "4px";
          b.textContent = lbl;
          b.dataset.tip = tip;
          b.disabled = disabled;
          b.addEventListener("click", fn);
          return b;
        };
        tdAct.appendChild(mkBtn("Up", "Move clip earlier", () => {
          [clips[idx - 1], clips[idx]] = [clips[idx], clips[idx - 1]];
          renderQueue();
        }, idx === 0));
        tdAct.appendChild(mkBtn("Dn", "Move clip later", () => {
          [clips[idx + 1], clips[idx]] = [clips[idx], clips[idx + 1]];
          renderQueue();
        }, idx === clips.length - 1));
        tdAct.appendChild(mkBtn("Dup", "Duplicate clip in queue", () => {
          clips.splice(idx + 1, 0, { path: item.path, info: item.info });
          renderQueue();
        }));
        tdAct.appendChild(mkBtn("X", "Remove clip", () => {
          clips.splice(idx, 1);
          renderQueue();
        }));

        tr.append(tdIdx, tdName, tdSpec, tdAct);
        tbl.appendChild(tr);
      });
      listEl.appendChild(tbl);
      modeBadge.textContent = `${clips.length} clip(s)`;
    }

    async function probeQueue() {
      if (clips.length === 0) return;
      probeNote.className = "notice hidden";
      const res = await ctx.callApi("concat_probe_clips", clips.map((c) => c.path));
      if (!res || !res.ok) {
        probeNote.className = "notice warn";
        probeNote.textContent = (res && res.error) || "Probe failed (check FFmpeg / ffprobe).";
        return;
      }
      res.clips.forEach((info, i) => {
        if (clips[i]) clips[i].info = info;
      });
      renderQueue();
      if (clips.length >= 2) {
        if (res.uniform) {
          modeBadge.textContent = "Lossless (-c copy)";
          probeNote.className = "notice ok";
          probeNote.textContent = "All clips match in codec, resolution, fps, pixel format, and audio — lossless concat ready.";
        } else {
          modeBadge.textContent = "Re-encode Normalize";
          probeNote.className = "notice warn";
          probeNote.textContent = `Clips differ (${res.reasons.join("; ")}) — will re-encode & normalize automatically.`;
        }
      }
    }

    container.querySelector("#cc-add").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_files", "Add Video Clips", [
        "Video Files (*.mp4;*.mov;*.mkv;*.m4v;*.webm)",
        "All files (*.*)",
      ]);
      if (res && res.ok && Array.isArray(res.paths) && res.paths.length) {
        res.paths.forEach((p) => clips.push({ path: p, info: null }));
        renderQueue();
        clearNotice();
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#cc-add-manual").addEventListener("click", () => {
      const inp = container.querySelector("#cc-manual-path");
      const val = inp.value.trim();
      if (!val) return;
      clips.push({ path: val, info: null });
      inp.value = "";
      renderQueue();
    });

    container.querySelector("#cc-probe").addEventListener("click", probeQueue);

    container.querySelector("#cc-clear").addEventListener("click", () => {
      clips = [];
      probeNote.className = "notice hidden";
      renderQueue();
    });

    container.querySelector("#cc-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("save_file", "Save Concatenated Video", "concatenated.mp4", ["MP4 Video (*.mp4)"]);
      if (res && res.ok && res.path) outInput.value = res.path;
      else if (res && res.error) showNotice("warn", res.error);
    });

    cancelBtn.addEventListener("click", async () => {
      if (!activeJobId) return;
      statusEl.textContent = "Cancelling...";
      await ctx.callApi("cancel_job", activeJobId);
    });

    revealBtn.addEventListener("click", async () => {
      if (lastOutputPath) await ctx.callApi("reveal_in_finder", lastOutputPath);
    });

    runBtn.addEventListener("click", async () => {
      clearNotice();
      revealBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";
      try {
        setRunning(true);
        statusEl.textContent = "Starting concatenation...";
        const res = await ctx.callApi("run_concat", {
          clips: clips.map((c) => c.path),
          output_path: outInput.value.trim(),
          force_reencode: container.querySelector("#cc-force-reencode").checked,
        });
        if (!res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Could not start concatenation.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputPath = res.output_path || "";
        if (!outInput.value.trim() && lastOutputPath) outInput.value = lastOutputPath;
      } catch (err) {
        setRunning(false);
        showNotice("error", err.message);
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "clip_concatenator" || (activeJobId && ev.job_id !== activeJobId)) return;
      if (ev.kind === "progress" && typeof ev.progress === "number") {
        const pct = Math.round(ev.progress * 100);
        meterFill.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (ev.message) statusEl.textContent = ev.message;
      } else if (ev.kind === "done") {
        setRunning(false);
        activeJobId = null;
        meterFill.style.width = "100%";
        pctEl.textContent = "100%";
        statusEl.textContent = "Complete.";
        const p = ev.payload || {};
        if (p.output_path) lastOutputPath = p.output_path;
        showNotice("ok", `Stitched ${p.clip_count ?? clips.length} clips (${p.mode || "done"}) -> ${lastOutputPath}`);
        if (lastOutputPath) revealBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setRunning(false);
        activeJobId = null;
        const cancelled = Boolean(ev.payload && ev.payload.cancelled);
        statusEl.textContent = cancelled ? "Cancelled." : "Error.";
        showNotice(cancelled ? "warn" : "error", ev.message || "Concatenation failed.");
      }
    });

    renderQueue();
  }

  window.StellarTools.ClipConcatenator = { mount };
})();
