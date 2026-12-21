/*
 * ST-04 — Clip Generator Tool Panel
 * Wraps clip_generator/clip_generator.py via StudioBridge.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  function secsToMmss(s) {
    if (s == null || Number.isNaN(Number(s))) return "0:00";
    const total = Math.max(0, Math.round(Number(s)));
    const m = Math.floor(total / 60);
    const sec = total % 60;
    return `${m}:${String(sec).padStart(2, "0")}`;
  }

  function mount(container, ctx) {
    let activeJobId = null;
    let lastOutputFolder = "";
    let clips = [
      { label: "hook_01", start: "0:00", end: "0:15", hook: "", caption: "" },
    ];

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Source Video &amp; Framing</h3>
          <span class="section-meta">9:16 Social / Horizontal</span>
        </div>
        <div class="section-body">
          <div class="field">
            <label class="field-label" for="cg-video" data-tip="Full-length source video to slice into short-form clips.">Source Video</label>
            <div class="input-row">
              <input type="text" id="cg-video" placeholder="/path/to/full_video.mp4" data-tip="Path to the full-length source video.">
              <button type="button" class="btn" id="cg-browse-video" data-tip="Browse for a source video file.">Browse...</button>
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="cg-outdir" data-tip="Destination folder for rendered clips. Auto-fills to clips_out/ next to the video if left blank.">Output Folder</label>
            <div class="input-row">
              <input type="text" id="cg-outdir" placeholder="Auto: clips_out/ next to source video" data-tip="Destination folder for rendered clips.">
              <button type="button" class="btn" id="cg-browse-out" data-tip="Pick an output folder.">Browse...</button>
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="cg-vmode" data-tip="How to frame horizontal footage for Reels/TikTok/Shorts:&#10;crop = center-punch 9:16&#10;blur_fill = sharp clip over blurred 9:16 backdrop&#10;fit = letterboxed 9:16&#10;none = keep original aspect">Vertical Format</label>
              <select id="cg-vmode" data-tip="9:16 framing mode or original horizontal passthrough.">
                <option value="crop" selected>9:16 Center Crop</option>
                <option value="blur_fill">9:16 Blur Fill</option>
                <option value="fit">9:16 Letterbox Fit</option>
                <option value="none">Original Aspect (None)</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="cg-cropx" data-tip="Horizontal focal anchor when using 9:16 Crop mode.">Crop Focus</label>
              <select id="cg-cropx" data-tip="Horizontal subject position for 9:16 crop.">
                <option value="center" selected>Center</option>
                <option value="left">Left</option>
                <option value="right">Right</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="cg-logo" data-tip="Optional transparent PNG logo overlaid on every clip.">Logo Overlay (optional)</label>
              <div class="input-row">
                <input type="text" id="cg-logo" placeholder="None" data-tip="Optional PNG logo file path.">
                <button type="button" class="btn" id="cg-browse-logo" data-tip="Pick a transparent PNG logo.">Pick</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Clips, Hooks &amp; Captions</h3>
          <span class="section-meta" id="cg-clip-count">1 clip</span>
        </div>
        <div class="section-body">
          <div class="action-bar" style="padding-top:0; margin-bottom:10px;">
            <div class="action-left">
              <button type="button" class="btn" id="cg-add-clip" data-tip="Append a new clip row.">+ Add Clip</button>
              <button type="button" class="btn" id="cg-load-clips" data-tip="Import clip start/end times and default_effects from a YAML/JSON file.">Load Clips YAML</button>
              <button type="button" class="btn" id="cg-load-caps" data-tip="Import hooks, captions, and style settings from a captions YAML/JSON file.">Load Captions YAML</button>
              <button type="button" class="btn" id="cg-save-yaml" data-tip="Save current clip rows to a clips.yaml file.">Save Clips YAML</button>
            </div>
          </div>
          <div id="cg-clips-list"></div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Visual Effects &amp; Logo Styling</h3>
          <span class="section-meta">Applied to All Clips</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="cg-vintage" data-tip="Warm film color curve (0 = off, 0.4 = subtle vintage warmth, 1.0 = strong).">Vintage Warmth</label>
              <input type="number" id="cg-vintage" value="0" min="0" max="1" step="0.1" data-tip="Warm film grade strength (0.0 to 1.0).">
            </div>
            <div class="field">
              <label class="field-label" for="cg-vignette" data-tip="Edge darkening strength (0 = off, 0.3–0.6 recommended).">Vignette</label>
              <input type="number" id="cg-vignette" value="0" min="0" max="1" step="0.1" data-tip="Corner vignette intensity (0.0 to 1.0).">
            </div>
            <div class="field">
              <label class="field-label" for="cg-grain" data-tip="Analog film grain noise (0 = off, 8–20 subtle).">Film Grain</label>
              <input type="number" id="cg-grain" value="0" min="0" max="60" step="2" data-tip="Film grain amount (0 to 60).">
            </div>
            <div class="field">
              <label class="field-label" for="cg-speed" data-tip="Playback speed multiplier (1.0 = normal, 0.5 = half-speed slow-mo, 1.5 = faster). Audio tempo stays synced.">Speed</label>
              <input type="number" id="cg-speed" value="1.0" min="0.25" max="4.0" step="0.05" data-tip="Playback speed multiplier (0.25x to 4.0x).">
            </div>
            <div class="field">
              <label class="field-label" for="cg-fadein" data-tip="Fade-in duration in seconds (0 = hard cut in).">Fade In (s)</label>
              <input type="number" id="cg-fadein" value="0" min="0" max="5" step="0.25" data-tip="Fade-in duration in seconds.">
            </div>
            <div class="field">
              <label class="field-label" for="cg-fadeout" data-tip="Fade-out duration in seconds (0 = hard cut out).">Fade Out (s)</label>
              <input type="number" id="cg-fadeout" value="0" min="0" max="5" step="0.25" data-tip="Fade-out duration in seconds.">
            </div>
          </div>

          <div class="form-grid" style="margin-top: 10px;">
            <div class="field">
              <label class="field-label" for="cg-logo-pos" data-tip="Corner placement for the optional PNG logo overlay.">Logo Position</label>
              <select id="cg-logo-pos">
                <option value="bottom_right" selected>Bottom Right</option>
                <option value="bottom_left">Bottom Left</option>
                <option value="top_right">Top Right</option>
                <option value="top_left">Top Left</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="cg-logo-opacity" data-tip="Logo transparency from 0.1 (faint) to 1.0 (solid).">Logo Opacity</label>
              <input type="number" id="cg-logo-opacity" value="0.9" min="0.1" max="1.0" step="0.05">
            </div>
            <div class="field">
              <label class="field-label" for="cg-hook-size" data-tip="Font size in pixels for burned-in top hook text.">Hook Font Size</label>
              <input type="number" id="cg-hook-size" value="54" min="18" max="120" step="2">
            </div>
            <div class="field">
              <label class="field-label" for="cg-cap-size" data-tip="Font size in pixels for burned-in bottom caption text.">Caption Font Size</label>
              <input type="number" id="cg-cap-size" value="38" min="16" max="96" step="2">
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">4. Render Batch</h3>
          <span class="section-meta" id="cg-state-meta">Idle</span>
        </div>
        <div class="section-body">
          <div class="action-bar">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="cg-run" data-tip="Render every clip row above via FFmpeg into the output folder.">Render Clips</button>
              <button type="button" class="btn btn-danger hidden" id="cg-cancel" data-tip="Stop batch rendering after the current clip finishes.">Cancel</button>
              <button type="button" class="btn hidden" id="cg-open-out" data-tip="Open the output folder in Finder.">Open Output Folder</button>
            </div>
          </div>

          <div class="meter-wrap">
            <div class="meter-track"><div class="meter-fill" id="cg-meter"></div></div>
            <div class="meter-label">
              <span id="cg-status">Ready.</span>
              <span id="cg-pct">0%</span>
            </div>
          </div>

          <div class="notice hidden" id="cg-notice"></div>
        </div>
      </div>
    `;

    const listEl = container.querySelector("#cg-clips-list");
    const countEl = container.querySelector("#cg-clip-count");
    const runBtn = container.querySelector("#cg-run");
    const cancelBtn = container.querySelector("#cg-cancel");
    const openOutBtn = container.querySelector("#cg-open-out");
    const meterFill = container.querySelector("#cg-meter");
    const statusEl = container.querySelector("#cg-status");
    const pctEl = container.querySelector("#cg-pct");
    const stateMeta = container.querySelector("#cg-state-meta");
    const noticeEl = container.querySelector("#cg-notice");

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

    function renderClipsList() {
      listEl.innerHTML = "";
      countEl.textContent = `${clips.length} clip${clips.length === 1 ? "" : "s"}`;
      clips.forEach((c, idx) => {
        const card = document.createElement("div");
        card.className = "clip-row-card";
        card.innerHTML = `
          <div class="clip-row-top">
            <span class="nav-code">#${String(idx + 1).padStart(2, "0")}</span>
            <input type="text" data-field="label" placeholder="label" value="">
            <input type="text" data-field="start" placeholder="0:00" value="" style="max-width:86px;" data-tip="Start timestamp (seconds or MM:SS).">
            <input type="text" data-field="end" placeholder="0:15" value="" style="max-width:86px;" data-tip="End timestamp (seconds or MM:SS).">
            <button type="button" class="btn btn-danger" data-action="remove" data-tip="Remove this clip row.">Del</button>
          </div>
          <div class="clip-row-text">
            <input type="text" data-field="hook" placeholder="Top hook text (optional)" value="">
            <input type="text" data-field="caption" placeholder="Bottom caption text (optional)" value="">
          </div>
        `;
        card.querySelector('[data-field="label"]').value = c.label || "";
        card.querySelector('[data-field="start"]').value = c.start || "";
        card.querySelector('[data-field="end"]').value = c.end || "";
        card.querySelector('[data-field="hook"]').value = c.hook || "";
        card.querySelector('[data-field="caption"]').value = c.caption || "";

        card.querySelectorAll("input[data-field]").forEach((inp) => {
          inp.addEventListener("input", () => {
            clips[idx][inp.dataset.field] = inp.value;
          });
        });
        card.querySelector('[data-action="remove"]').addEventListener("click", () => {
          clips.splice(idx, 1);
          if (clips.length === 0) {
            clips.push({ label: "clip_01", start: "0:00", end: "0:15", hook: "", caption: "" });
          }
          renderClipsList();
        });
        listEl.appendChild(card);
      });
    }

    container.querySelector("#cg-add-clip").addEventListener("click", () => {
      clips.push({
        label: `clip_${String(clips.length + 1).padStart(2, "0")}`,
        start: "0:00",
        end: "0:15",
        hook: "",
        caption: "",
      });
      renderClipsList();
    });

    container.querySelector("#cg-browse-video").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Source Video", [
        "Video Files (*.mp4;*.mov;*.mkv;*.m4v)",
        "All files (*.*)",
      ]);
      if (res && res.ok && res.path) {
        container.querySelector("#cg-video").value = res.path;
        clearNotice();
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#cg-browse-out").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_folder", "Select Clip Output Folder");
      if (res && res.ok && res.path) {
        container.querySelector("#cg-outdir").value = res.path;
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#cg-browse-logo").addEventListener("click", async () => {
      const res = await ctx.callApi("pick_file", "Select Logo PNG", ["PNG Images (*.png)", "All files (*.*)"]);
      if (res && res.ok && res.path) {
        container.querySelector("#cg-logo").value = res.path;
      } else if (res && res.error) {
        showNotice("warn", res.error);
      }
    });

    container.querySelector("#cg-load-clips").addEventListener("click", async () => {
      const pick = await ctx.callApi("pick_file", "Load Clips YAML", ["YAML/JSON (*.yaml;*.yml;*.json)", "All files (*.*)"]);
      if (!pick || !pick.ok || !pick.path) return;
      const res = await ctx.callApi("clip_gen_load_clips", pick.path);
      if (!res.ok) {
        showNotice("error", res.error || "Failed to load clips YAML.");
        return;
      }
      clips = res.clips.map((c, i) => ({
        label: c.label || `clip_${i + 1}`,
        start: secsToMmss(c.start),
        end: secsToMmss(c.end),
        hook: clips[i] ? clips[i].hook : "",
        caption: clips[i] ? clips[i].caption : "",
      }));
      const fx = res.default_effects || {};
      // YAML effects may be a number, `true`, or a settings block such as { warmth: 0.4 }
      const strength = (v, key, dflt) =>
        v && typeof v === "object" ? v[key] ?? dflt : v === true ? dflt : v || 0;
      if (fx.vintage != null) container.querySelector("#cg-vintage").value = strength(fx.vintage, "warmth", 0.3);
      if (fx.vignette != null) container.querySelector("#cg-vignette").value = strength(fx.vignette, "angle", 0.8);
      if (fx.grain != null) container.querySelector("#cg-grain").value = strength(fx.grain, "strength", 25);
      if (fx.speed != null) container.querySelector("#cg-speed").value = fx.speed;
      if (fx.fade_in != null) container.querySelector("#cg-fadein").value = fx.fade_in;
      if (fx.fade_out != null) container.querySelector("#cg-fadeout").value = fx.fade_out;
      renderClipsList();
      showNotice("ok", `Loaded ${clips.length} clip(s) from ${pick.path}`);
    });

    container.querySelector("#cg-load-caps").addEventListener("click", async () => {
      const pick = await ctx.callApi("pick_file", "Load Captions YAML", ["YAML/JSON (*.yaml;*.yml;*.json)", "All files (*.*)"]);
      if (!pick || !pick.ok || !pick.path) return;
      const res = await ctx.callApi("clip_gen_load_captions", pick.path);
      if (!res.ok) {
        showNotice("error", res.error || "Failed to load captions YAML.");
        return;
      }
      res.captions.forEach((cap, i) => {
        if (!clips[i]) {
          clips.push({ label: `clip_${String(i + 1).padStart(2, "0")}`, start: "0:00", end: "0:15", hook: "", caption: "" });
        }
        clips[i].hook = cap.hook || "";
        clips[i].caption = cap.caption || "";
      });
      const st = { ...(res.style || {}) };
      if (st.logo && typeof st.logo === "object") {
        st.logo_path = st.logo_path || st.logo.file;
        st.logo_position = st.logo_position || st.logo.position;
        st.logo_opacity = st.logo_opacity ?? st.logo.opacity;
      }
      if (st.logo_path) container.querySelector("#cg-logo").value = st.logo_path;
      if (st.logo_position) container.querySelector("#cg-logo-pos").value = st.logo_position;
      if (st.logo_opacity != null) container.querySelector("#cg-logo-opacity").value = st.logo_opacity;
      if (st.hook_font_size != null) container.querySelector("#cg-hook-size").value = st.hook_font_size;
      if (st.caption_font_size != null) container.querySelector("#cg-cap-size").value = st.caption_font_size;
      renderClipsList();
      showNotice("ok", `Applied ${res.captions.length} caption row(s) from ${pick.path}`);
    });

    container.querySelector("#cg-save-yaml").addEventListener("click", async () => {
      const save = await ctx.callApi("save_file", "Save Clips YAML", "clips.yaml", ["YAML (*.yaml)"]);
      if (!save || !save.ok || !save.path) return;
      const payload = {
        clips: clips.map((c) => ({ label: c.label, start: c.start, end: c.end })),
      };
      const res = await ctx.callApi("clip_gen_save_yaml", save.path, payload);
      if (res.ok) showNotice("ok", `Saved clips YAML to ${res.path}`);
      else showNotice("error", res.error || "Save failed.");
    });

    openOutBtn.addEventListener("click", async () => {
      if (lastOutputFolder) await ctx.callApi("reveal_in_finder", lastOutputFolder);
    });

    cancelBtn.addEventListener("click", async () => {
      if (activeJobId) {
        await ctx.callApi("cancel_job", activeJobId);
        statusEl.textContent = "Cancelling...";
      }
    });

    runBtn.addEventListener("click", async () => {
      clearNotice();
      openOutBtn.classList.add("hidden");
      meterFill.style.width = "0%";
      pctEl.textContent = "0%";

      const num = (sel, def = 0) => {
        const v = parseFloat(container.querySelector(sel).value);
        return Number.isFinite(v) ? v : def;
      };

      const fx = {};
      if (num("#cg-vintage") > 0) fx.vintage = num("#cg-vintage");
      if (num("#cg-vignette") > 0) fx.vignette = num("#cg-vignette");
      if (num("#cg-grain") > 0) fx.grain = num("#cg-grain");
      if (num("#cg-speed", 1) !== 1) fx.speed = num("#cg-speed", 1);
      if (num("#cg-fadein") > 0) fx.fade_in = num("#cg-fadein");
      if (num("#cg-fadeout") > 0) fx.fade_out = num("#cg-fadeout");

      const params = {
        video_path: container.querySelector("#cg-video").value.trim(),
        output_dir: container.querySelector("#cg-outdir").value.trim(),
        vertical_mode: container.querySelector("#cg-vmode").value,
        crop_x: container.querySelector("#cg-cropx").value,
        clips,
        effects: fx,
        style: {
          logo_path: container.querySelector("#cg-logo").value.trim(),
          logo_position: container.querySelector("#cg-logo-pos").value,
          logo_opacity: num("#cg-logo-opacity", 0.9),
          hook_font_size: parseInt(container.querySelector("#cg-hook-size").value, 10) || 54,
          caption_font_size: parseInt(container.querySelector("#cg-cap-size").value, 10) || 38,
        },
      };

      try {
        setRunning(true);
        statusEl.textContent = "Starting batch render...";
        const res = await ctx.callApi("run_clip_generator", params);
        if (!res.ok) {
          setRunning(false);
          statusEl.textContent = "Validation error.";
          showNotice("error", res.error || "Could not start clip generator.");
          return;
        }
        activeJobId = res.job_id;
        lastOutputFolder = res.output_folder || "";
      } catch (err) {
        setRunning(false);
        showNotice("error", err.message);
      }
    });

    ctx.subscribeEvents((ev) => {
      if (ev.tool !== "clip_generator" || (activeJobId && ev.job_id !== activeJobId)) return;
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
        const p = ev.payload || {};
        if (p.output_folder) lastOutputFolder = p.output_folder;
        statusEl.textContent = "Complete.";
        showNotice(
          p.errors ? "warn" : "ok",
          `Rendered ${p.rendered ?? 0} clip(s)` + (p.errors ? ` (${p.errors} error(s))` : "") + ` -> ${lastOutputFolder}`
        );
        if (lastOutputFolder) openOutBtn.classList.remove("hidden");
      } else if (ev.kind === "error") {
        setRunning(false);
        activeJobId = null;
        statusEl.textContent = ev.payload && ev.payload.cancelled ? "Cancelled." : "Error.";
        showNotice(ev.payload && ev.payload.cancelled ? "warn" : "error", ev.message || "Render failed.");
      }
    });

    renderClipsList();
  }

  window.StellarTools.ClipGenerator = { mount };
})();
