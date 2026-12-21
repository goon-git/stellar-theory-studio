/*
 * ST-07 — Parallax Visualizer Tool Panel
 * Wraps parallax/parallax_engine.py & parallax_asset_gen.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function mount(container, ctx) {
    let activeJobId = null;
    let lastOutputPath = "";
    let presets = [];

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Audio, Scene Pack &amp; Sprite</h3>
          <span class="section-meta">320x180 Pixel Art Upscaled</span>
        </div>
        <div class="section-body">
          <div class="field">
            <label class="field-label" for="px-audio" data-tip="Mastered WAV or MP3 track driving BPM scroll speed, beat-synced scene cuts, and sub-bass screen bump.">Audio Track</label>
            <div class="input-row">
              <input type="text" id="px-audio" placeholder="/path/to/track.wav" data-tip="Path to the audio file.">
              <button type="button" class="btn" id="px-browse-audio" data-tip="Browse for WAV/MP3 audio.">Browse...</button>
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="px-preset" data-tip="Quick-load a built-in Parallax scene pack (Starter Biomes or Delainey Pack).">Built-In Scene Preset</label>
              <select id="px-preset" data-tip="Select a built-in scene pack to fill the scenes &amp; sprite paths."></select>
            </div>
            <div class="field">
              <label class="field-label" for="px-scenes" data-tip="Folder containing numbered scene subfolders (each with 00_sky.png .. 03_near.png and optional scene.json).">Scenes Folder</label>
              <div class="input-row">
                <input type="text" id="px-scenes" placeholder="/path/to/scenes">
                <button type="button" class="btn" id="px-browse-scenes" data-tip="Pick a scenes folder.">Pick</button>
              </div>
            </div>
          </div>

          <div class="form-grid" style="margin-top: 10px;">
            <div class="field">
              <label class="field-label" for="px-sprite" data-tip="Optional horizontal PNG sprite sheet (e.g. character_run.png). Per-scene _sprite.png in scene.json overrides this automatically.">Global Sprite Sheet (optional)</label>
              <div class="input-row">
                <input type="text" id="px-sprite" placeholder="Optional PNG strip">
                <button type="button" class="btn" id="px-browse-sprite" data-tip="Pick a sprite strip PNG.">Pick</button>
              </div>
            </div>
            <div class="field">
              <label class="field-label" for="px-output" data-tip="Destination MP4 file path. Auto-fills next to the audio file if left blank.">Output MP4</label>
              <div class="input-row">
                <input type="text" id="px-output" placeholder="Auto: <track>_parallax.mp4">
                <button type="button" class="btn" id="px-browse-out" data-tip="Choose output MP4 destination.">Save As...</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Visuals, Timing &amp; Preview</h3>
          <span class="section-meta" id="px-preview-meta">Preview idle</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="px-title" data-tip="Title rendered in the retro top-left HUD bar (when Show HUD is enabled).">HUD Track Title</label>
              <input type="text" id="px-title" value="STELLAR THEORY">
            </div>
            <div class="field">
              <label class="field-label" for="px-scale" data-tip="Nearest-neighbor pixel upscale factor from 320x180 (6x = 1920x1080 Full HD, 4x = 1280x720).">Resolution Scale</label>
              <select id="px-scale">
                <option value="6" selected>6x (1920x1080)</option>
                <option value="4">4x (1280x720)</option>
                <option value="3">3x (960x540)</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="px-fps" data-tip="Output video frame rate. 24 fps gives crisp retro pacing and fast renders.">FPS</label>
              <select id="px-fps">
                <option value="24" selected>24 fps</option>
                <option value="30">30 fps</option>
                <option value="12">12 fps (Lo-Fi)</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="px-bps" data-tip="Number of detected musical beats before cycling to the next scene folder.">Beats / Scene</label>
              <input type="number" id="px-bps" value="16" min="2" max="128" step="2">
            </div>
            <div class="field">
              <label class="field-label" for="px-trans" data-tip="Bayer-dithered dissolve length in beats between scenes (0 = crisp hard cut).">Dissolve (beats)</label>
              <input type="number" id="px-trans" value="1" min="0" max="8" step="0.5">
            </div>
            <div class="field">
              <label class="field-label" for="px-start" data-tip="Optional trim range (MM:SS or seconds) to export a short social clip instead of the whole song.">Trim Start / End</label>
              <div class="input-row">
                <input type="text" id="px-start" placeholder="0:00">
                <input type="text" id="px-end" placeholder="Full">
              </div>
            </div>
          </div>

          <div class="form-grid" style="margin-top: 12px;">
            <label class="check-row" data-tip="Apply retro CRT horizontal scanlines and subtle corner vignette."><input type="checkbox" id="px-crt" checked><span>CRT Scanlines</span></label>
            <label class="check-row" data-tip="Subtle RGB chromatic aberration split on heavy sub-bass hits."><input type="checkbox" id="px-chroma" checked><span>Bass Chroma</span></label>
            <label class="check-row" data-tip="Vertical 1-2px screen thump triggered by sub-bass peaks."><input type="checkbox" id="px-bump" checked><span>Bass Bump</span></label>
            <label class="check-row" data-tip="Display pixel-art track title and BPM bar at the top (honors scene.json hud:false)."><input type="checkbox" id="px-hud" checked><span>Show HUD</span></label>
          </div>

          <div class="action-bar" style="margin-top: 14px;">
            <div class="action-left">
              <button type="button" class="btn" id="px-render-preview" data-tip="Render a single 640x360 frame at the timestamp below to check scene, sprite, and CRT look.">Preview Frame</button>
              <input type="number" id="px-preview-sec" value="2" min="0" step="1" style="width:76px;" data-tip="Timestamp (seconds) for the still frame preview.">
              <button type="button" class="btn" id="px-gen-assets" data-tip="Regenerate the 4 built-in procedural pixel-art biomes and sprite strips.">Generate Starter Assets</button>
            </div>
          </div>

          <div id="px-preview-box" class="px-preview-box hidden">
            <img id="px-preview-img" alt="Parallax frame preview">
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Export MP4</h3>
          <span class="section-meta" id="px-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="action-bar">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="px-run" data-tip="Analyze audio BPM/sub-bass and stream pixel-art frames directly into FFmpeg MP4.">Render Parallax MP4</button>
              <button type="button" class="btn btn-danger hidden" id="px-cancel" data-tip="Abort export and remove the partial MP4.">Cancel</button>
              <button type="button" class="btn hidden" id="px-reveal" data-tip="Reveal the exported MP4 in Finder.">Reveal Output</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="px-meter"></div></div>
            <div class="meter-label">
              <span id="px-status">Ready.</span>
              <span id="px-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="px-notice"></div>
        </div>
      </div>
    `;

    const audioInput = container.querySelector("#px-audio");
    const presetSel = container.querySelector("#px-preset");
    const scenesInput = container.querySelector("#px-scenes");
    const spriteInput = container.querySelector("#px-sprite");
    const outInput = container.querySelector("#px-output");
    const runBtn = container.querySelector("#px-run");
    const cancelBtn = container.querySelector("#px-cancel");
    const revealBtn = container.querySelector("#px-reveal");
    const previewBox = container.querySelector("#px-preview-box");
    const previewImg = container.querySelector("#px-preview-img");
    const previewMeta = container.querySelector("#px-preview-meta");
    const meterFill = container.querySelector("#px-meter");
    const statusEl = container.querySelector("#px-status");
    const pctEl = container.querySelector("#px-pct");
    const stateMeta = container.querySelector("#px-state-meta");
    const noticeEl = container.querySelector("#px-notice");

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

    function collectParams() {
      return {
        audio_path: audioInput.value.trim(),
        scenes_dir: scenesInput.value.trim(),
        sprite_path: spriteInput.value.trim(),
        output_path: outInput.value.trim(),
        track_title: container.querySelector("#px-title").value.trim(),
        scale: parseInt(container.querySelector("#px-scale").value, 10) || 6,
        fps: parseInt(container.querySelector("#px-fps").value, 10) || 24,
        beats_per_scene: parseInt(container.querySelector("#px-bps").value, 10) || 16,
        transition_beats: parseFloat(container.querySelector("#px-trans").value) || 0,
        start_time: container.querySelector("#px-start").value.trim(),
        end_time: container.querySelector("#px-end").value.trim(),
        enable_crt: container.querySelector("#px-crt").checked,
        enable_chroma: container.querySelector("#px-chroma").checked,
        enable_screen_bump: container.querySelector("#px-bump").checked,
        show_hud: container.querySelector("#px-hud").checked,
        preview_sec: parseFloat(container.querySelector("#px-preview-sec").value) || 2,
      };
    }

    presetSel.addEventListener("change", () => {
      const p = presets.find((x) => x.id === presetSel.value);
      if (!p) return;
      scenesInput.value = p.scenes_dir;
      spriteInput.value = p.sprite_path || "";
    });

    container.querySelector("#px-browse-audio").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Audio Track", ["Audio (*.wav;*.mp3;*.flac;*.m4a)", "All files (*.*)"]);
      if (res && res.ok && res.path) {
        audioInput.value = res.path;
        const stem = res.path.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
        if (stem) container.querySelector("#px-title").value = stem.toUpperCase();
        clearNotice();
      } else if (res && res.error) showNotice("warn", res.error);
    });

    container.querySelector("#px-browse-scenes").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Scenes Folder");
      if (res && res.ok && res.path) scenesInput.value = res.path;
      else if (res && res.error) showNotice("warn", res.error);
    });

    container.querySelector("#px-browse-sprite").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Sprite Sheet PNG", ["PNG (*.png)", "All files (*.*)"]);
      if (res && res.ok && res.path) spriteInput.value = res.path;
      else if (res && res.error) showNotice("warn", res.error);
    });

    container.querySelector("#px-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("save_file", "Save Parallax MP4", "parallax.mp4", ["MP4 Video (*.mp4)"]);
      if (res && res.ok && res.path) outInput.value = res.path;
      else if (res && res.error) showNotice("warn", res.error);
    });

    container.querySelector("#px-render-preview").addEventListener("click", async () => {
      clearNotice();
      previewMeta.textContent = "Rendering preview...";
      const res = await ctx.callApi("parallax_preview_frame", collectParams());
      if (!res || !res.ok) {
        previewMeta.textContent = "Preview failed";
        showNotice("error", (res && res.error) || "Preview failed.");
        return;
      }
      previewImg.src = res.data_url;
      previewBox.classList.remove("hidden");
      previewMeta.textContent = `${res.scene_count} scene(s) | ${res.bpm} BPM`;
    });

    container.querySelector("#px-gen-assets").addEventListener("click", async () => {
      clearNotice();
      setRunning(true);
      statusEl.textContent = "Generating starter pixel-art assets...";
      const res = await ctx.callApi("parallax_generate_assets", {});
      if (!res.ok) {
        setRunning(false);
        showNotice("error", res.error || "Asset generation failed.");
        return;
      }
      activeJobId = res.job_id;
    });

    cancelBtn.addEventListener("click", async () => {
      if (activeJobId) {
        await ctx.callApi("cancel_job", activeJobId);
        statusEl.textContent = "Cancelling...";
      }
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
        statusEl.textContent = "Starting Parallax render...";
        const res = await ctx.callApi("run_parallax_export", collectParams());
        if (!res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Export failed to start.");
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
      if (ev.tool !== "parallax" || (activeJobId && ev.job_id !== activeJobId)) return;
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
        if (p.scenes_dir) {
          scenesInput.value = p.scenes_dir;
          if (p.sprite_path) spriteInput.value = p.sprite_path;
          showNotice("ok", `Generated starter scenes & sprites in ${p.scenes_dir}`);
        } else {
          if (p.output_path) lastOutputPath = p.output_path;
          showNotice("ok", `Exported Parallax MP4 (${p.bpm || "?"} BPM) -> ${lastOutputPath}`);
          if (lastOutputPath) revealBtn.classList.remove("hidden");
        }
      } else if (ev.kind === "error") {
        setRunning(false);
        activeJobId = null;
        statusEl.textContent = ev.payload && ev.payload.cancelled ? "Cancelled." : "Error.";
        showNotice(ev.payload && ev.payload.cancelled ? "warn" : "error", ev.message || "Parallax job failed.");
      }
    });

    ctx.callApi("parallax_get_presets").then((res) => {
      if (!res || !res.ok) return;
      presets = res.presets || [];
      presetSel.innerHTML = "";
      presets.forEach((p) => {
        const opt = document.createElement("option");
        opt.value = p.id;
        opt.textContent = p.label;
        presetSel.appendChild(opt);
      });
      if (presets.length) {
        scenesInput.value = presets[0].scenes_dir;
        spriteInput.value = presets[0].sprite_path || "";
      }
    }).catch(() => {});
  }

  window.StellarTools.ParallaxTool = { mount };
})();
