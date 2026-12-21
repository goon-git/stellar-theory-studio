/*
 * ST-02 — Audio / Video Sync Tool Panel
 * Wraps sync_audio_video/syncer.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function mount(container, ctx) {
    let activeJobId = null;
    let bpmRequestId = 0;
    let bpmUserEdited = false;
    let outputUserEdited = false;
    let lastOutputPath = "";

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Source Media &amp; Output</h3>
          <span class="section-meta">FFT Two-Stage Alignment</span>
        </div>
        <div class="section-body">
          <div class="field">
            <label class="field-label" for="sync-video" data-tip="Your recorded video file. The raw camera/DAW audio inside will be replaced with the mastered track.">Recorded Video</label>
            <div class="input-row">
              <input type="text" id="sync-video" placeholder="/path/to/session_recording.mp4" data-tip="Your recorded video file. The raw camera/DAW audio inside will be replaced with the mastered track.">
              <button type="button" class="btn" id="sync-browse-video" data-tip="Browse for your recorded video file.">Browse...</button>
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="sync-audio" data-tip="Your mastered audio file. WAV or FLAC recommended for best sync accuracy.">Mastered Audio</label>
            <div class="input-row">
              <input type="text" id="sync-audio" placeholder="/path/to/master.wav" data-tip="Your mastered audio file. WAV or FLAC recommended for best sync accuracy.">
              <button type="button" class="btn" id="sync-browse-audio" data-tip="Browse for your mastered audio file. BPM will be auto-detected on selection.">Browse...</button>
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="sync-output" data-tip="Where to save the synced output video. Auto-filled when you pick a video file.">Output Video (.mp4)</label>
            <div class="input-row">
              <input type="text" id="sync-output" placeholder="Auto-filled from video path" data-tip="Where to save the synced output video. Auto-filled when you pick a video file.">
              <button type="button" class="btn" id="sync-browse-output" data-tip="Choose the destination for the synced output video.">Save As...</button>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Timing, Pre-Roll &amp; Takes</h3>
          <span class="section-meta" id="sync-bpm-status">BPM: idle</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="sync-preroll" data-tip="Bars of video to include before beat 1. Audio will be silent during this lead-in. Set to 0 to disable.">Pre-Roll (bars)</label>
              <input type="number" id="sync-preroll" value="0" min="0" max="64" step="0.5" data-tip="Bars of video to include before beat 1. Audio will be silent during this lead-in. Set to 0 to disable.">
              <div class="field-hint">Lead-in bars kept before beat 1 (0 = off).</div>
            </div>
            <div class="field">
              <label class="field-label" for="sync-bpm" data-tip="Song tempo in beats per minute. Required when pre-roll bars &gt; 0. Auto-detected when you select the audio file.">Tempo (BPM)</label>
              <div class="input-row">
                <input type="number" id="sync-bpm" placeholder="Auto" min="1" max="300" step="0.1" data-tip="Song tempo in beats per minute. Required when pre-roll bars &gt; 0. Auto-detected when you select the audio file.">
                <button type="button" class="btn" id="sync-detect-bpm" data-tip="Analyze the selected audio file with librosa to estimate BPM.">Detect</button>
              </div>
              <div class="field-hint">Required only when Pre-Roll &gt; 0.</div>
            </div>
            <div class="field">
              <label class="field-label" for="sync-timesig" data-tip="Time signature numerator — beats per bar. Use 4 for 4/4, 3 for 3/4 waltz, 5 for 5/4, etc.">Beats / Bar</label>
              <input type="number" id="sync-timesig" value="4" min="1" max="16" step="1" data-tip="Time signature numerator — beats per bar. Use 4 for 4/4, 3 for 3/4 waltz, 5 for 5/4, etc.">
              <div class="field-hint">Time signature numerator (4 for 4/4).</div>
            </div>
          </div>

          <div class="field" style="margin-top: 12px;">
            <label class="field-label" for="sync-takes" data-tip="Optional. For long session recordings: roughly where the take begins (a few seconds before playing starts). The take can be any part of the song, e.g. just the solo.&#10;For a part split across takes, list them: 3:10, 9:45. You get one clip of the whole song that cuts to each take where it starts and is black where there is no footage.&#10;Leave empty to sync the whole video as one take.">Take Start Hints (optional, comma-separated mm:ss)</label>
            <input type="text" id="sync-takes" placeholder="e.g. 14:50 or 03:10, 18:45" data-tip="Optional rough recording timestamps (mm:ss) where each wanted take begins. Leave empty to sync the whole video as one take.">
            <div class="field-hint">Leave blank for normal single-clip sync. Provide rough recording timestamps to locate &amp; stitch takes from long session videos.</div>
          </div>

          <div class="field" style="margin-top: 10px;">
            <label class="check-row" data-tip="On (recommended): the video is re-encoded at high quality so it starts on the exact frame — stays in sync in every player and upload site.&#10;Off: the video is copied losslessly and faster, but the cut snaps to a keyframe and some players will show the picture out of sync.">
              <input type="checkbox" id="sync-frame-accurate" checked>
              <span>Frame-accurate video (re-encode; uncheck for fast keyframe stream copy)</span>
            </label>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Synchronize</h3>
          <span class="section-meta" id="sync-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="action-bar">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="sync-run" data-tip="Start the sync process. The video's audio is replaced with the mastered track.">Sync Audio &amp; Video</button>
              <button type="button" class="btn btn-danger hidden" id="sync-cancel" data-tip="Stop the sync. An existing output video is left as it was.">Cancel</button>
              <button type="button" class="btn hidden" id="sync-reveal" data-tip="Reveal the synced output video in Finder.">Reveal Output</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="sync-meter"></div></div>
            <div class="meter-label">
              <span id="sync-status">Ready.</span>
              <span id="sync-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="sync-notice"></div>
        </div>
      </div>
    `;

    const videoInput = container.querySelector("#sync-video");
    const audioInput = container.querySelector("#sync-audio");
    const outputInput = container.querySelector("#sync-output");
    const prerollInput = container.querySelector("#sync-preroll");
    const bpmInput = container.querySelector("#sync-bpm");
    const timesigInput = container.querySelector("#sync-timesig");
    const takesInput = container.querySelector("#sync-takes");
    const frameAccCheck = container.querySelector("#sync-frame-accurate");
    const bpmStatus = container.querySelector("#sync-bpm-status");
    const runBtn = container.querySelector("#sync-run");
    const cancelBtn = container.querySelector("#sync-cancel");
    const revealBtn = container.querySelector("#sync-reveal");
    const meterFill = container.querySelector("#sync-meter");
    const statusEl = container.querySelector("#sync-status");
    const pctEl = container.querySelector("#sync-pct");
    const stateMeta = container.querySelector("#sync-state-meta");
    const noticeEl = container.querySelector("#sync-notice");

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

    outputInput.addEventListener("input", () => {
      outputUserEdited = outputInput.value.trim().length > 0;
    });

    bpmInput.addEventListener("input", () => {
      bpmUserEdited = bpmInput.value.trim().length > 0;
    });

    takesInput.addEventListener("input", () => {
      const hasTakes = takesInput.value.trim().length > 0;
      frameAccCheck.disabled = hasTakes;
      if (hasTakes) frameAccCheck.checked = true;
    });

    async function maybeSuggestOutput(videoPath) {
      if (!videoPath || outputUserEdited) return;
      try {
        const res = await ctx.callApi("sync_suggest_output", videoPath);
        if (res && res.ok && res.output_path) {
          outputInput.value = res.output_path;
        }
      } catch (_) {
        // ignore
      }
    }

    async function runBpmDetect(audioPath, force = false) {
      if (!audioPath) return;
      const reqId = ++bpmRequestId;
      bpmStatus.textContent = "BPM: analyzing...";
      try {
        const res = await ctx.callApi("sync_detect_bpm", audioPath);
        if (reqId !== bpmRequestId) return; // stale response
        if (res && res.ok && res.bpm) {
          if (force || !bpmUserEdited) {
            bpmInput.value = String(res.bpm);
          }
          bpmStatus.textContent = `BPM: ${res.bpm} detected`;
        } else {
          bpmStatus.textContent = "BPM: manual entry";
        }
      } catch (_) {
        if (reqId === bpmRequestId) {
          bpmStatus.textContent = "BPM: unavailable";
        }
      }
    }

    container.querySelector("#sync-browse-video").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Video File", [
        "Video Files (*.mp4;*.mov;*.mkv;*.avi;*.m4v)",
        "All files (*.*)",
      ]);
      if (res && res.ok && res.path) {
        videoInput.value = res.path;
        clearNotice();
        await maybeSuggestOutput(res.path);
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#sync-browse-audio").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Master Audio File", [
        "Audio Files (*.wav;*.flac;*.aif;*.aiff;*.mp3;*.m4a)",
        "All files (*.*)",
      ]);
      if (res && res.ok && res.path) {
        audioInput.value = res.path;
        clearNotice();
        bpmUserEdited = false;
        runBpmDetect(res.path, false);
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#sync-browse-output").addEventListener("click", async () => {
      const res = await ctx.callApi("save_file", "Save Synced Video", "synced.mp4", [
        "MP4 Video (*.mp4)",
        "All files (*.*)",
      ]);
      if (res && res.ok && res.path) {
        outputInput.value = res.path;
        outputUserEdited = true;
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#sync-detect-bpm").addEventListener("click", () => {
      const p = audioInput.value.trim();
      if (!p) {
        showNotice("warn", "Select a master audio file before detecting BPM.");
        return;
      }
      runBpmDetect(p, true);
    });

    cancelBtn.addEventListener("click", async () => {
      if (!activeJobId) return;
      statusEl.textContent = "Cancelling...";
      await ctx.callApi("cancel_job", activeJobId);
    });

    revealBtn.addEventListener("click", async () => {
      if (!lastOutputPath) return;
      const res = await ctx.callApi("reveal_in_finder", lastOutputPath);
      if (res && !res.ok && res.error) {
        showNotice("error", res.error);
      }
    });

    runBtn.addEventListener("click", async () => {
      clearNotice();
      revealBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";

      const params = {
        video_path: videoInput.value.trim(),
        audio_path: audioInput.value.trim(),
        output_path: outputInput.value.trim(),
        pre_roll_bars: parseFloat(prerollInput.value || "0"),
        bpm: bpmInput.value.trim() ? parseFloat(bpmInput.value) : null,
        beats_per_bar: parseInt(timesigInput.value || "4", 10),
        take_starts: takesInput.value.trim(),
        frame_accurate: frameAccCheck.checked,
      };

      try {
        setRunning(true);
        statusEl.textContent = "Starting sync...";
        const res = await ctx.callApi("run_sync", params);
        if (!res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Could not start sync.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputPath = res.output_path || "";
        if (!outputInput.value.trim() && lastOutputPath) {
          outputInput.value = lastOutputPath;
        }
      } catch (err) {
        setRunning(false);
        statusEl.textContent = "Failed.";
        showNotice("error", err.message);
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "sync_audio_video" || (activeJobId && ev.job_id !== activeJobId)) return;
      if (ev.kind === "log" && ev.message) {
        const m = ev.message.match(/\[(\d+)\/(\d+)\]/);
        if (m) {
          const pct = Math.min(95, Math.round((parseInt(m[1], 10) / parseInt(m[2], 10)) * 90));
          meterFill.style.width = `${pct}%`;
          pctEl.textContent = `${pct}%`;
          statusEl.textContent = ev.message.trim();
        }
      } else if (ev.kind === "progress" && typeof ev.progress === "number") {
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
        let msg = `Synced output written to ${lastOutputPath}`;
        if (p.mode === "whole") {
          msg = `Synced (${p.offset_sec >= 0 ? "+" : ""}${p.offset_sec}s, confidence ${p.confidence}, duration ${p.final_duration}s) -> ${lastOutputPath}`;
        } else if (p.mode === "takes") {
          msg = `Stitched ${(p.segments || []).length} timeline segment(s) (${p.duration}s) -> ${lastOutputPath}`;
        }
        if (p.warnings && p.warnings.length) {
          msg += `  |  Warnings: ${p.warnings.join(" ")}`;
        }
        showNotice(p.warnings && p.warnings.length ? "warn" : "ok", msg);
        if (lastOutputPath) revealBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setRunning(false);
        activeJobId = null;
        const cancelled = Boolean(ev.payload && ev.payload.cancelled);
        statusEl.textContent = cancelled ? "Cancelled." : "Sync failed.";
        showNotice(cancelled ? "warn" : "error", ev.message || "Sync failed.");
      }
    });
  }

  window.StellarTools.SyncTool = { mount };
})();
