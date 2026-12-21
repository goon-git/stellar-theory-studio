/*
 * Stellar Theory Studio — Unified Frontend Shell
 * Talks to window.pywebview.api in desktop mode, or POST /api/<method> in --browser mode.
 */

(function () {
  "use strict";

  const TOOL_GROUPS = [
    { id: "audio_video", label: "Audio & Video" },
    { id: "visualizers", label: "Visualizers" },
    { id: "theory_catalog", label: "Theory & Catalog" },
  ];

  const TOOLS = [
    {
      id: "silent_buffer",
      code: "ST-01",
      name: "Silent Buffer",
      subtitle: "Prepend clean silence & micro fade-in to WAV masters (+ optional MP3)",
      group: "audio_video",
      mount: () => window.StellarTools.SilentBuffer,
    },
    {
      id: "sync_audio_video",
      code: "ST-02",
      name: "Audio / Video Sync",
      subtitle: "FFT cross-correlation alignment & multi-take stitching to master WAV",
      group: "audio_video",
      mount: () => window.StellarTools.SyncTool,
    },
    {
      id: "clip_generator",
      code: "ST-04",
      name: "Clip Generator",
      subtitle: "Short-form 9:16 social clip cutter with hooks, captions & effects",
      group: "audio_video",
      mount: () => window.StellarTools.ClipGenerator,
    },
    {
      id: "clip_concatenator",
      code: "ST-05",
      name: "Clip Concatenator",
      subtitle: "Lossless or normalized multi-clip video stitcher",
      group: "audio_video",
      mount: () => window.StellarTools.ClipConcatenator,
    },
    {
      id: "parallax",
      code: "ST-07",
      name: "Parallax Visualizer",
      subtitle: "16-bit beat-reactive pixel-art parallax renderer",
      group: "visualizers",
      mount: () => window.StellarTools.ParallaxTool,
    },
    {
      id: "music_visualizer",
      code: "ST-08",
      name: "Album Visualizer",
      subtitle: "Audio-reactive cover art effects & WebM/MP4 recorder",
      group: "visualizers",
      mount: () => window.StellarTools.AlbumVisualizer,
    },
    {
      id: "guitar_tools",
      code: "ST-03",
      name: "ST Theory",
      subtitle: "Diatonic theory calculator, chord voicings & scale visualizer for guitar, bass & keys",
      group: "theory_catalog",
      mount: () => window.StellarTools.TheoryVoicings || window.StellarTools.GuitarTools,
    },
    {
      id: "midi_transcriber",
      code: "ST-06",
      name: "MIDI Transcriber",
      subtitle: "Logic Pro MIDI to transposed LilyPond chord charts & lead sheets",
      group: "theory_catalog",
      mount: () => window.StellarTools.MidiTranscriber,
    },
    {
      id: "production_tracker",
      code: "ST-09",
      name: "Catalog Tracker",
      subtitle: "Analog production ledger, stage tracker & local CSV sync",
      group: "theory_catalog",
      mount: () => window.StellarTools.CatalogTracker,
    },
    {
      id: "pack_generator",
      code: "ST-10",
      name: "Pack Generator",
      subtitle: "Automated Game Audio Packs (seamless loops) & Sample / Drum Kit Packs",
      group: "audio_video",
      mount: () => window.StellarTools.PackGenerator,
    },
    {
      id: "rough_mix",
      code: "ST-11",
      name: "Rough Mix Studio",
      subtitle: "1-click Universal Template rough mix, gapless A/B player & Logic/VST3 preset builder",
      group: "audio_video",
      mount: () => window.StellarTools.RoughMix,
    },
    {
      id: "audio_to_midi",
      code: "ST-12",
      name: "Audio to MIDI",
      subtitle: "Stem splitter + chord, melody, bass & multi-band drum detection to Logic-ready MIDI",
      group: "audio_video",
      mount: () => window.StellarTools.AudioToMidi,
    },
  ];

  const state = {
    activeToolId: "silent_buffer",
    env: null,
    lastSeq: 0,
    pollTimer: null,
    listeners: new Set(),
    mountedViews: new Map(),
  };

  function hasPyWebView(method = "get_environment") {
    return Boolean(
      window.pywebview &&
      window.pywebview.api &&
      typeof window.pywebview.api[method] === "function"
    );
  }

  async function callApi(method, ...args) {
    if (hasPyWebView(method)) {
      return await window.pywebview.api[method](...args);
    }
    // If running inside pywebview before pywebviewready has attached methods, wait briefly for it
    if (window.pywebview && !hasPyWebView(method)) {
      await new Promise((resolve) => {
        const done = () => resolve();
        window.addEventListener("pywebviewready", done, { once: true });
        setTimeout(done, 1500);
      });
      if (hasPyWebView(method)) {
        return await window.pywebview.api[method](...args);
      }
    }
    const resp = await fetch(`/api/${encodeURIComponent(method)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ args }),
    });
    const text = await resp.text();
    let data = null;
    try {
      data = JSON.parse(text);
    } catch (_) {
      throw new Error(`Backend bridge not ready for ${method} (HTTP ${resp.status}). Launch via ./stellar_studio/run.sh`);
    }
    if (!resp.ok || !data.ok) {
      throw new Error((data && data.error) || `API call ${method} failed`);
    }
    return data.result;
  }

  function appendConsole(text, level = "info", tag = "") {
    const body = document.getElementById("console-body");
    if (!body) return;
    const line = document.createElement("div");
    line.className = `log-line ${level}`;
    if (tag) {
      const span = document.createElement("span");
      span.className = "log-tag";
      span.textContent = `[${tag}]`;
      line.appendChild(span);
    }
    line.appendChild(document.createTextNode(text));
    body.appendChild(line);
    body.scrollTop = body.scrollHeight;
  }

  function setConsoleStatus(text) {
    const el = document.getElementById("console-status");
    if (el) el.textContent = text;
  }

  function dispatchEvent(ev) {
    if (!ev || typeof ev.seq !== "number") return;
    if (ev.seq <= state.lastSeq) return;
    state.lastSeq = ev.seq;

    if (ev.kind === "log" && ev.message) {
      appendConsole(ev.message, ev.level || "info", ev.tool);
    } else if (ev.kind === "status" && ev.message) {
      setConsoleStatus(ev.message);
    } else if (ev.kind === "done") {
      setConsoleStatus(`${ev.tool}: Complete.`);
      appendConsole("Job finished cleanly.", "ok", ev.tool);
    } else if (ev.kind === "error") {
      setConsoleStatus(`${ev.tool}: Error.`);
      appendConsole(ev.message || "Job failed.", ev.level || "error", ev.tool);
    }

    state.listeners.forEach((fn) => {
      try {
        fn(ev);
      } catch (err) {
        console.error(err);
      }
    });
  }

  window.__onStudioEvent = dispatchEvent;

  async function pollEventsOnce() {
    try {
      const events = await callApi("get_job_events", state.lastSeq);
      if (Array.isArray(events)) {
        events.forEach(dispatchEvent);
      }
    } catch (_) {
      // ignore transient polling errors
    }
  }

  function startEventPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(pollEventsOnce, 250);
  }

  function subscribeEvents(fn) {
    state.listeners.add(fn);
    return () => state.listeners.delete(fn);
  }

  function renderNav() {
    const nav = document.getElementById("rail-nav");
    nav.innerHTML = "";

    TOOL_GROUPS.forEach((grp, idx) => {
      const lbl = document.createElement("div");
      lbl.className = "rail-section-label" + (idx > 0 ? " spaced" : "");
      lbl.textContent = grp.label;
      nav.appendChild(lbl);

      TOOLS.filter((t) => t.group === grp.id).forEach((tool) => {
        nav.appendChild(makeNavButton(tool));
      });
    });
  }

  function makeNavButton(tool) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "nav-item" + (tool.group === "planned" ? " planned" : "");
    btn.dataset.toolId = tool.id;
    btn.dataset.tip = `${tool.code} ${tool.name}: ${tool.subtitle}`;
    if (tool.id === state.activeToolId) {
      btn.classList.add("active");
    }

    const code = document.createElement("span");
    code.className = "nav-code";
    code.textContent = tool.code;

    const name = document.createElement("span");
    name.className = "nav-name";
    name.textContent = tool.name;

    btn.appendChild(code);
    btn.appendChild(name);
    btn.addEventListener("click", () => selectTool(tool.id));
    return btn;
  }

  function renderPlannedPlaceholder(tool) {
    const wrap = document.createElement("div");
    wrap.className = "tool-view";

    const section = document.createElement("div");
    section.className = "section";

    const bar = document.createElement("div");
    bar.className = "section-bar";
    const h = document.createElement("h3");
    h.className = "section-heading";
    h.textContent = `${tool.code} — Scheduled for Phase 2 Migration`;
    const meta = document.createElement("span");
    meta.className = "section-meta";
    meta.textContent = "Standalone Available";
    bar.appendChild(h);
    bar.appendChild(meta);

    const body = document.createElement("div");
    body.className = "section-body";

    const p1 = document.createElement("p");
    p1.style.margin = "0 0 10px";
    p1.textContent = tool.subtitle + ".";

    const p2 = document.createElement("p");
    p2.style.margin = "0";
    p2.style.color = "var(--st-text-dim)";
    p2.textContent = `Existing standalone entry point remains intact at: ${tool.cliPath}`;

    body.appendChild(p1);
    body.appendChild(p2);
    section.appendChild(bar);
    section.appendChild(body);
    wrap.appendChild(section);
    return wrap;
  }

  function selectTool(toolId) {
    const tool = TOOLS.find((t) => t.id === toolId);
    if (!tool) return;
    state.activeToolId = toolId;

    document.querySelectorAll(".nav-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.toolId === toolId);
    });

    document.getElementById("header-code").textContent = tool.code;
    document.getElementById("header-title").textContent = tool.name;
    document.getElementById("header-subtitle").textContent = tool.subtitle;

    const viewport = document.getElementById("tool-viewport");
    for (const [id, node] of state.mountedViews.entries()) {
      node.classList.toggle("hidden", id !== toolId);
    }

    if (!state.mountedViews.has(toolId)) {
      let node;
      const mod = typeof tool.mount === "function" ? tool.mount() : null;
      if (mod && typeof mod.mount === "function") {
        node = document.createElement("div");
        node.className = "tool-view";
        try {
          mod.mount(node, StudioContext);
        } catch (err) {
          appendConsole(`Failed to mount ${tool.code} ${tool.name}: ${err.message || err}`, "error", "studio");
          node.innerHTML = `<div class="section"><div class="section-body"><div class="notice error">Failed to mount ${tool.code}: ${err.message || err}</div></div></div>`;
        }
      } else {
        node = renderPlannedPlaceholder(tool);
      }
      viewport.appendChild(node);
      state.mountedViews.set(toolId, node);
    }
  }

  function renderEnvironment(env) {
    state.env = env;

    const list = document.getElementById("env-list");
    list.innerHTML = "";
    const checks = env.checks || {};
    const items = [
      ["ffmpeg", "FFmpeg"],
      ["ffprobe", "FFprobe"],
      ["soundfile", "SoundFile"],
      ["librosa", "Librosa"],
      ["scipy", "SciPy"],
      ["pedalboard", "Pedalboard"],
      ["lilypond", "LilyPond"],
    ];

    items.forEach(([key, label]) => {
      const info = checks[key] || { ok: false, detail: "Unavailable" };
      const row = document.createElement("div");
      row.className = "env-row";
      row.dataset.tip = `${label}: ${info.ok ? "OK" : "Unavailable"}${info.detail ? "\n" + info.detail : ""}`;

      const led = document.createElement("span");
      led.className = "led " + (info.ok ? "ok" : "bad");

      const txt = document.createElement("span");
      txt.textContent = label;

      row.appendChild(led);
      row.appendChild(txt);
      list.appendChild(row);
    });

    const banner = document.getElementById("env-banner");
    if (checks.ffmpeg && !checks.ffmpeg.ok) {
      banner.textContent = `FFmpeg check failed: ${checks.ffmpeg.detail || "not executable"}`;
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }
  }

  function bindConsoleControls() {
    const drawer = document.getElementById("console-drawer");
    const toggleBtn = document.getElementById("btn-console-toggle");
    const clearBtn = document.getElementById("btn-console-clear");
    const copyBtn = document.getElementById("btn-console-copy");

    toggleBtn.addEventListener("click", () => {
      const collapsed = drawer.classList.toggle("collapsed");
      toggleBtn.textContent = collapsed ? "Show" : "Hide";
    });

    clearBtn.addEventListener("click", () => {
      document.getElementById("console-body").innerHTML = "";
      setConsoleStatus("Cleared");
    });

    copyBtn.addEventListener("click", async () => {
      const text = document.getElementById("console-body").innerText || "";
      try {
        await navigator.clipboard.writeText(text);
        setConsoleStatus("Console copied");
      } catch (_) {
        setConsoleStatus("Copy unavailable");
      }
    });
  }

  const StudioContext = {
    callApi,
    appendConsole,
    setConsoleStatus,
    subscribeEvents,
    getEnv: () => state.env,
  };

  function initTooltips() {
    const tip = document.createElement("div");
    tip.className = "st-tooltip";
    tip.setAttribute("role", "tooltip");
    document.body.appendChild(tip);

    let timer = null;
    let activeTarget = null;
    const DELAY_MS = 350;

    function positionTip(target) {
      const rect = target.getBoundingClientRect();
      tip.style.left = "0px";
      tip.style.top = "0px";
      const tw = tip.offsetWidth;
      const th = tip.offsetHeight;
      const pad = 10;

      let left = rect.left;
      if (left + tw > window.innerWidth - pad) {
        left = window.innerWidth - tw - pad;
      }
      if (left < pad) left = pad;

      let top = rect.bottom + 6;
      if (top + th > window.innerHeight - pad) {
        top = rect.top - th - 6;
      }
      if (top < pad) top = pad;

      tip.style.left = `${Math.round(left)}px`;
      tip.style.top = `${Math.round(top)}px`;
    }

    function hideTip() {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      activeTarget = null;
      tip.classList.remove("visible");
    }

    document.addEventListener("mouseover", (e) => {
      const target = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (!target) {
        hideTip();
        return;
      }
      if (target === activeTarget) return;
      hideTip();
      const text = target.getAttribute("data-tip");
      if (!text) return;
      activeTarget = target;
      timer = setTimeout(() => {
        if (activeTarget !== target || !document.body.contains(target)) return;
        tip.textContent = text;
        positionTip(target);
        tip.classList.add("visible");
      }, DELAY_MS);
    });

    document.addEventListener("mouseout", (e) => {
      if (!activeTarget) return;
      const related = e.relatedTarget;
      if (!related || !activeTarget.contains(related)) {
        hideTip();
      }
    });

    document.addEventListener("mousedown", hideTip);
    document.addEventListener("scroll", hideTip, true);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") hideTip();
    });
  }

  async function loadEnvironment() {
    try {
      const env = await callApi("get_environment");
      renderEnvironment(env);
      const modeLabel = env.native_dialogs ? "pywebview desktop" : "browser mode";
      const fromSource = !env.app_version || env.app_version === "source";
      const versionLabel = fromSource ? "(from source)" : `v${env.app_version}`;
      const railVersion = document.getElementById("rail-version");
      if (railVersion && !fromSource) railVersion.textContent = `Studio Toolkit v${env.app_version}`;
      appendConsole(`Stellar Theory Studio ${versionLabel} ready (${modeLabel}).`, "info", "studio");
    } catch (err) {
      appendConsole(`Environment check failed: ${err.message}`, "warning", "studio");
    }
  }

  let uiReady = false;
  let apiConnected = false;

  function bootUI() {
    if (uiReady) return;
    uiReady = true;
    initTooltips();
    renderNav();
    bindConsoleControls();
    selectTool(state.activeToolId);
  }

  function connectBackend() {
    if (apiConnected) return;
    apiConnected = true;
    startEventPolling();
    loadEnvironment();
  }

  function startApp() {
    bootUI();
    if (hasPyWebView()) {
      connectBackend();
      return;
    }
    // Always listen for pywebviewready (pywebview v5/v6 serves over http://127.0.0.1 as well as file://)
    window.addEventListener("pywebviewready", () => {
      if (!apiConnected) connectBackend();
      else if (!state.env) loadEnvironment();
    }, { once: true });

    const isFileProtocol = window.location.protocol === "file:";
    if (isFileProtocol) {
      const waitBridge = setInterval(() => {
        if (hasPyWebView()) {
          clearInterval(waitBridge);
          connectBackend();
        }
      }, 50);
      setTimeout(() => clearInterval(waitBridge), 10000);
      return;
    }

    // Over http://, give pywebview a brief moment to inject window.pywebview.api before assuming --browser mode
    let waited = 0;
    const waitHttpBridge = setInterval(() => {
      waited += 50;
      if (hasPyWebView() || waited >= 350) {
        clearInterval(waitHttpBridge);
        connectBackend();
      }
    }, 50);
  }

  if (document.readyState === "loading") {
    window.addEventListener("DOMContentLoaded", startApp, { once: true });
  } else {
    startApp();
  }
})();
