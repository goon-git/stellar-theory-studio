/*
 * ST-08 — Album Visualizer Tool Panel
 * Audio-reactive cover art canvas engine (7 composable layers + WebM/MP4 recorder)
 * reskinned in the Mowzy weathered vinyl sleeve palette.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  const MODES = ["glitch", "pixelsort", "kaleidoscope", "heat", "particles", "filmburn", "vinylage"];
  const MODE_META = {
    glitch: { name: "Glitch", tag: "RGB Split / Slice", tip: "Bass-reactive RGB channel separation, horizontal slices, and scanlines." },
    pixelsort: { name: "Pixel Sort", tag: "Luminance Drag", tip: "Sorts horizontal pixel rows by brightness on heavy bass hits." },
    kaleidoscope: { name: "Kaleidoscope", tag: "Mirrored Wedges", tip: "Rotating radial kaleidoscope with bass kick acceleration." },
    heat: { name: "Heat Warp", tag: "Thermal Shimmer", tip: "Horizontal wave shimmer driven by bass amplitude." },
    particles: { name: "Particles", tag: "Radial Bursts", tip: "Audio-triggered radial bursts behind a pulsing cover square." },
    filmburn: { name: "Film Burn", tag: "Light Leak / Scratch", tip: "Warm analog light leaks, vignette, and film scratches." },
    vinylage: { name: "Vinyl Age", tag: "Polish <-> Worn", tip: "Negative = crisp fresh print polish; 0 = neutral original; positive = aged sepia, grain, foxing & creases." },
  };

  const SLIDERS = {
    glitch: [
      { id: "gl-shift", label: "RGB Shift", min: 0, max: 100, val: 55 },
      { id: "gl-slices", label: "Slice Count", min: 0, max: 100, val: 50 },
      { id: "gl-scan", label: "Scanlines", min: 0, max: 100, val: 40 },
    ],
    pixelsort: [
      { id: "ps-len", label: "Sort Length", min: 5, max: 100, val: 40 },
      { id: "ps-rows", label: "Row Density", min: 5, max: 100, val: 35 },
      { id: "ps-react", label: "Bass React", min: 0, max: 100, val: 65 },
    ],
    kaleidoscope: [
      { id: "ka-segs", label: "Segments", min: 4, max: 16, val: 8, step: 2 },
      { id: "ka-speed", label: "Spin Speed", min: 0, max: 100, val: 35 },
      { id: "ka-kick", label: "Bass Kick", min: 0, max: 100, val: 55 },
    ],
    heat: [
      { id: "ht-amp", label: "Wave Amp", min: 0, max: 100, val: 40 },
      { id: "ht-speed", label: "Shimmer Speed", min: 0, max: 100, val: 45 },
      { id: "ht-bass", label: "Bass Push", min: 0, max: 100, val: 60 },
    ],
    particles: [
      { id: "pt-thresh", label: "Bass Threshold", min: 10, max: 90, val: 38 },
      { id: "pt-speed", label: "Launch Speed", min: 10, max: 100, val: 55 },
      { id: "pt-size", label: "Particle Size", min: 10, max: 100, val: 45 },
    ],
    filmburn: [
      { id: "fb-intensity", label: "Burn Glow", min: 0, max: 100, val: 50 },
      { id: "fb-vig", label: "Vignette", min: 0, max: 100, val: 45 },
      { id: "fb-scratch", label: "Scratches", min: 0, max: 100, val: 35 },
    ],
    vinylage: [
      { id: "va-age", label: "Age (-Polish / +Worn)", min: -100, max: 100, val: 35 },
      { id: "va-react", label: "Bass React", min: 0, max: 100, val: 40 },
      { id: "va-creases", label: "Sleeve Creases", min: 0, max: 100, val: 45 },
    ],
  };

  function fmt(sec) {
    if (!Number.isFinite(sec) || sec < 0) sec = 0;
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function mount(container, ctx) {
    const S = {};
    Object.values(SLIDERS).flat().forEach((sl) => { S[sl.id] = sl.val; });
    const sv = (id) => (S[id] || 0) / 100;
    const sr = (id) => S[id] || 0;

    let art = null;
    let artObjectUrl = null;
    let audioCtx = null;
    let audioBuf = null;
    let source = null;
    let analyser = null;
    let fdom = null;
    let playing = false;
    let startT = 0;
    let pauseOff = 0;
    let raf = null;

    let mediaRecorder = null;
    let recChunks = [];
    let audioDestNode = null;
    let recStreams = [];
    let recTimer = null;
    let recStartMs = 0;

    const active = new Set(["vinylage"]);
    let layerOrder = ["vinylage"];
    let dragSrcMode = null;

    let kAngle = 0;
    let heatT = 0;
    let lastBurst = -Infinity;
    const parts = [];

    const grainSeeds = new Float32Array(512 * 512);
    for (let i = 0; i < grainSeeds.length; i++) grainSeeds[i] = Math.random();
    const creasePts = Array.from({ length: 40 }, () => ({
      x1: Math.random(), y1: Math.random(), x2: Math.random(), y2: Math.random(),
      w: Math.random() * 1.4 + 0.3, alpha: Math.random() * 0.18 + 0.04,
      curve: (Math.random() - 0.5) * 0.12,
    }));
    const foxingSpots = Array.from({ length: 60 }, () => ({
      x: Math.random(), y: Math.random(), r: Math.random() * 0.028 + 0.005,
      alpha: Math.random() * 0.22 + 0.05, hue: 25 + Math.floor(Math.random() * 30),
    }));

    // Reusable offscreen scratch canvases
    const glitchTmp = document.createElement("canvas");
    const glitchTx = glitchTmp.getContext("2d", { willReadFrequently: true });
    const ofc = document.createElement("canvas");
    const otx = ofc.getContext("2d", { willReadFrequently: true });
    const vinylTmp = document.createElement("canvas");
    const vinylTx = vinylTmp.getContext("2d", { willReadFrequently: true });
    const vinylWarpTmp = document.createElement("canvas");
    const vinylWarpTx = vinylWarpTmp.getContext("2d");

    const layers = {};
    MODES.forEach((m) => {
      const c = document.createElement("canvas");
      layers[m] = { cv: c, ctx: c.getContext("2d") };
    });

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Cover Art &amp; Audio</h3>
          <span class="section-meta">Local Browser WebAudio + Canvas</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <label class="av-drop" id="av-art-drop" data-tip="Click to load square album artwork (JPG/PNG).">
              <input type="file" id="av-art-in" accept="image/*">
              <span class="field-label">Album Artwork</span>
              <span class="field-hint" id="av-art-name">Choose JPG / PNG...</span>
            </label>
            <label class="av-drop" id="av-aud-drop" data-tip="Click to load a WAV or MP3 track for audio-reactive playback and recording.">
              <input type="file" id="av-aud-in" accept="audio/*">
              <span class="field-label">Audio Track</span>
              <span class="field-hint" id="av-aud-name">Choose WAV / MP3...</span>
            </label>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Stage &amp; Transport</h3>
          <span class="section-meta" id="av-rec-meta">Ready</span>
        </div>
        <div class="section-body">
          <div class="av-stage-wrap">
            <div class="av-stage">
              <canvas id="av-cv"></canvas>
              <div class="av-ph" id="av-ph">Load cover art &amp; audio to begin</div>
            </div>
          </div>

          <div class="av-transport">
            <button type="button" class="btn btn-primary" id="av-play" disabled data-tip="Play or pause the audio-reactive visualizer.">Play</button>
            <div class="av-prog" id="av-prog" data-tip="Click anywhere to scrub to that point in the track.">
              <div class="av-pb" id="av-pb"></div>
            </div>
            <span class="av-tlbl" id="av-tlbl">0:00 / 0:00</span>
            <button type="button" class="btn" id="av-rec" disabled data-tip="Record canvas video + audio to WebM/MP4 directly in the app.">Record</button>
          </div>
          <div class="notice hidden" id="av-notice"></div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Effect Stack &amp; Parameters</h3>
          <span class="section-meta">Toggle Multiple / Drag Order</span>
        </div>
        <div class="section-body">
          <div class="av-mode-tabs" id="av-mode-tabs"></div>
          <div class="field" style="margin-top: 10px;">
            <span class="field-label" data-tip="Effects render left-to-right (bottom layer first, top layer last). Drag chips to reorder.">Layer Render Order</span>
            <div class="av-order-strip" id="av-order-strip"></div>
          </div>
          <div id="av-sliders" style="margin-top: 12px;"></div>
        </div>
      </div>
    `;

    const cv = container.querySelector("#av-cv");
    const ctx2d = cv.getContext("2d");
    const ph = container.querySelector("#av-ph");
    const playBtn = container.querySelector("#av-play");
    const recBtn = container.querySelector("#av-rec");
    const recMeta = container.querySelector("#av-rec-meta");
    const progWrap = container.querySelector("#av-prog");
    const pb = container.querySelector("#av-pb");
    const tlbl = container.querySelector("#av-tlbl");
    const noticeEl = container.querySelector("#av-notice");

    function showNotice(kind, msg) {
      noticeEl.className = `notice ${kind}`;
      noticeEl.textContent = msg;
    }

    function resize() {
      if (mediaRecorder && mediaRecorder.state === "recording") return;
      const r = cv.parentElement.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return;
      const DPR = window.devicePixelRatio || 1;
      const pw = Math.round(r.width * DPR);
      const ph2 = Math.round(r.height * DPR);
      cv.width = pw;
      cv.height = ph2;
      MODES.forEach((m) => {
        layers[m].cv.width = pw;
        layers[m].cv.height = ph2;
      });
      if (!playing && art) drawIdle();
    }

    function drawIdle() {
      if (!art) return;
      const DPR = window.devicePixelRatio || 1;
      const W = cv.width / DPR;
      const H = cv.height / DPR;
      ctx2d.setTransform(DPR, 0, 0, DPR, 0, 0);
      ctx2d.clearRect(0, 0, W, H);
      ctx2d.drawImage(art, 0, 0, W, H);
    }

    function stopSource() {
      if (source) {
        source.onended = null;
        try { source.stop(); } catch (_) {}
        try { source.disconnect(); } catch (_) {}
        source = null;
      }
    }

    function stopPlayback() {
      if (playing && audioCtx) {
        pauseOff = Math.min(audioBuf ? audioBuf.duration : 0, Math.max(0, audioCtx.currentTime - startT));
      }
      playing = false;
      stopSource();
      if (raf) {
        cancelAnimationFrame(raf);
        raf = null;
      }
      playBtn.textContent = "Play";
      if (art) drawIdle();
    }

    function stopRecording() {
      if (mediaRecorder && mediaRecorder.state === "recording") {
        try { mediaRecorder.stop(); } catch (_) {}
      }
      if (recTimer) {
        clearInterval(recTimer);
        recTimer = null;
      }
    }

    async function startPB() {
      if (!audioBuf || !art) return;
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") await audioCtx.resume();
      if (!analyser) {
        analyser = audioCtx.createAnalyser();
        analyser.fftSize = 512;
        fdom = new Uint8Array(analyser.frequencyBinCount);
        analyser.connect(audioCtx.destination);
      }
      stopSource();
      const cur = audioCtx.createBufferSource();
      cur.buffer = audioBuf;
      cur.connect(analyser);
      const offset = Math.max(0, Math.min(audioBuf.duration - 0.01, pauseOff));
      startT = audioCtx.currentTime - offset;
      source = cur;
      playing = true;
      playBtn.textContent = "Pause";
      ph.style.opacity = "0";
      cur.onended = () => {
        if (source !== cur || !playing) return;
        playing = false;
        source = null;
        pauseOff = 0;
        lastBurst = -Infinity;
        parts.length = 0;
        if (raf) { cancelAnimationFrame(raf); raf = null; }
        pb.style.width = "0%";
        tlbl.textContent = `0:00 / ${fmt(audioBuf.duration)}`;
        playBtn.textContent = "Play";
        stopRecording();
        drawIdle();
      };
      cur.start(0, offset);
      loop();
    }

    function bandAvg(a, lo, hi) {
      let sum = 0;
      for (let i = lo; i < hi; i++) sum += a[i];
      return sum / Math.max(1, hi - lo);
    }

    function drawArtTo(c, x, y, w, h) {
      c.drawImage(art, x, y, w, h);
    }

    function fxGlitch(c, W, H, bass, DPR) {
      const sz = Math.min(W, H) * 0.88;
      const ox = (W - sz) / 2;
      const oy = (H - sz) / 2;
      const sh = bass * sv("gl-shift") * 40 + sv("gl-shift") * 4;
      const maxSlices = Math.floor(sv("gl-slices") * 14);
      const scanAlpha = sv("gl-scan") * 0.22;

      const pw = Math.max(1, Math.round(W * DPR));
      const ph2 = Math.max(1, Math.round(H * DPR));
      if (glitchTmp.width !== pw || glitchTmp.height !== ph2) {
        glitchTmp.width = pw;
        glitchTmp.height = ph2;
      }

      [0, 1, 2].forEach((ci) => {
        glitchTx.clearRect(0, 0, pw, ph2);
        const dx = [sh, 0, -sh][ci];
        const dy = [0, sh * 0.5, 0][ci];
        glitchTx.drawImage(art, (ox + dx) * DPR, (oy + dy) * DPR, sz * DPR, sz * DPR);
        const id = glitchTx.getImageData(0, 0, pw, ph2);
        for (let i = 0; i < id.data.length; i += 4) {
          if (ci !== 0) id.data[i] = 0;
          if (ci !== 1) id.data[i + 1] = 0;
          if (ci !== 2) id.data[i + 2] = 0;
        }
        glitchTx.putImageData(id, 0, 0);
        c.save();
        c.globalCompositeOperation = "screen";
        c.globalAlpha = 0.9;
        c.drawImage(glitchTmp, 0, 0, W, H);
        c.restore();
      });

      const L = layers.glitch;
      const sliceCount = Math.floor(bass * maxSlices);
      for (let i = 0; i < sliceCount; i++) {
        const sy = Math.random() * Math.max(0, H - 1);
        const sh2 = Math.min(Math.random() * 10 + 1, Math.max(1, H - sy));
        const sx = (Math.random() - 0.5) * sh * 2.5;
        const srcY = Math.min(L.cv.height - 1, Math.floor(sy * DPR));
        const srcH = Math.max(1, Math.min(L.cv.height - srcY, Math.round(sh2 * DPR)));
        c.drawImage(L.cv, 0, srcY, L.cv.width, srcH, sx, sy, W, sh2);
      }

      if (scanAlpha > 0.005) {
        c.fillStyle = `rgba(0,0,0,${scanAlpha})`;
        for (let y = 0; y < H; y += 2) c.fillRect(0, y, W, 1);
      }
    }

    function fxPixelSort(c, W, H, bass, DPR) {
      const sz = Math.min(W, H) * 0.9;
      const ox = (W - sz) / 2;
      const oy = (H - sz) / 2;
      const sortFrac = Math.min(sv("ps-len") * 0.95 + 0.02 + sv("ps-react") * bass * 0.5, 0.99);
      const rowFrac = sv("ps-rows") * 0.85 + 0.02;
      const PW = Math.max(1, Math.round(sz * DPR));
      const PH = Math.max(1, Math.round(sz * DPR));
      if (ofc.width !== PW || ofc.height !== PH) {
        ofc.width = PW;
        ofc.height = PH;
      } else {
        otx.clearRect(0, 0, PW, PH);
      }
      otx.drawImage(art, 0, 0, PW, PH);
      const id = otx.getImageData(0, 0, PW, PH);
      const d = id.data;
      const sortLen = Math.floor(sortFrac * PW);
      const rowCount = Math.floor(rowFrac * PH);
      for (let r = 0; r < rowCount; r++) {
        const row = Math.floor(Math.random() * PH);
        const start = Math.floor(Math.random() * Math.max(1, PW - sortLen));
        const pixels = [];
        for (let col = start; col < start + sortLen && col < PW; col++) {
          const idx = (row * PW + col) * 4;
          pixels.push([d[idx], d[idx + 1], d[idx + 2], d[idx + 3]]);
        }
        pixels.sort((a, b) => (a[0] + a[1] + a[2]) - (b[0] + b[1] + b[2]));
        for (let col = 0; col < pixels.length; col++) {
          const idx = (row * PW + start + col) * 4;
          [d[idx], d[idx + 1], d[idx + 2], d[idx + 3]] = pixels[col];
        }
      }
      otx.putImageData(id, 0, 0);
      c.drawImage(ofc, ox, oy, sz, sz);
    }

    function fxKaleidoscope(c, W, H, bass, t) {
      kAngle += sv("ka-speed") * 0.025 + sv("ka-kick") * bass * 0.12;
      const segs = Math.max(2, Math.round(sr("ka-segs") / 2) * 2);
      const cx = W / 2;
      const cy = H / 2;
      const sz = Math.min(W, H) * 0.78;
      const r = sz / 2;
      c.save();
      c.translate(cx, cy);
      for (let s = 0; s < segs; s++) {
        c.save();
        c.rotate(s * ((Math.PI * 2) / segs) + kAngle);
        c.beginPath();
        c.moveTo(0, 0);
        c.arc(0, 0, r, 0, (Math.PI * 2) / segs);
        c.closePath();
        c.clip();
        c.rotate(-kAngle);
        c.scale(s % 2 === 0 ? 1 : -1, 1);
        c.drawImage(art, -r, -r, sz, sz);
        c.restore();
      }
      c.restore();
      c.beginPath();
      c.arc(cx, cy, r + 2 + bass * 10, 0, Math.PI * 2);
      c.strokeStyle = `rgba(180,198,231,${0.28 + bass * 0.45})`;
      c.lineWidth = 2;
      c.stroke();
    }

    function fxHeat(c, W, H, bass) {
      heatT += sv("ht-speed") * 0.12 + 0.01;
      const strength = sv("ht-amp") * 26 + sv("ht-bass") * bass * 18;
      for (let y = 0; y < Math.ceil(H); y += 2) {
        const wx = Math.sin(y * 0.04 + heatT + y * 0.012) * strength;
        const wy = Math.cos(y * 0.03 + heatT * 0.7) * strength * 0.35;
        const srcY = Math.min(art.height - 1, (y / H) * art.height);
        const srcH = Math.max(0.5, Math.min(art.height - srcY, (2 / H) * art.height));
        c.drawImage(art, 0, srcY, art.width, srcH, wx, y + wy, W, 2.5);
      }
    }

    function fxParticles(c, W, H, bass, t) {
      const cx = W / 2;
      const cy = H / 2;
      const sz = Math.min(W, H) * (0.46 + bass * 0.08);
      const threshold = sv("pt-thresh") * 0.7 + 0.15;
      const launchSpd = sv("pt-speed") * 14 + 2;
      const pSize = sv("pt-size") * 7 + 1;
      const pCount = Math.floor(sv("pt-size") * 32 + 5);
      if (bass > threshold && (t - lastBurst > 0.1 || t < lastBurst)) {
        lastBurst = t;
        for (let i = 0; i < pCount; i++) {
          const a = Math.random() * Math.PI * 2;
          const sp = (Math.random() * 0.6 + 0.4) * launchSpd * bass;
          const palette = ["#82A0D6", "#D49488", "#FAF9F5", "#B4C6E7"];
          parts.push({
            x: cx, y: cy, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp,
            life: 1, col: palette[i % palette.length], size: pSize * (Math.random() * 0.5 + 0.5),
          });
        }
      }
      for (let i = parts.length - 1; i >= 0; i--) {
        const p = parts[i];
        c.globalAlpha = Math.max(0, p.life * 0.85);
        c.fillStyle = p.col;
        c.beginPath();
        c.arc(p.x, p.y, p.size * p.life, 0, Math.PI * 2);
        c.fill();
        p.x += p.vx;
        p.y += p.vy;
        p.vx *= 0.96;
        p.vy *= 0.96;
        p.life -= 0.02;
        if (p.life <= 0) parts.splice(i, 1);
      }
      c.globalAlpha = 1;
      drawArtTo(c, cx - sz / 2, cy - sz / 2, sz, sz);
    }

    function fxFilmBurn(c, W, H, bass, nrg) {
      c.drawImage(art, 0, 0, W, H);
      const burnMult = sv("fb-intensity");
      const burn = bass * burnMult * 1.1 + burnMult * 0.08;
      if (burn > 0.03) {
        const gx = Math.random() * W;
        const gy = Math.random() * H * 0.5;
        const g = c.createRadialGradient(gx, gy, 0, gx, gy, W * 0.65 * burn);
        g.addColorStop(0, `rgba(255,${Math.floor(140 * burn)},0,${Math.min(burn * 0.9, 1)})`);
        g.addColorStop(0.45, `rgba(255,60,0,${burn * 0.4})`);
        g.addColorStop(1, "transparent");
        c.fillStyle = g;
        c.fillRect(0, 0, W, H);
      }
      const vigStr = sv("fb-vig") * 0.7 + 0.1;
      const v = c.createRadialGradient(W / 2, H / 2, H * 0.15, W / 2, H / 2, H * 0.9);
      v.addColorStop(0, "transparent");
      v.addColorStop(1, `rgba(0,0,0,${vigStr + nrg * 0.25})`);
      c.fillStyle = v;
      c.fillRect(0, 0, W, H);
      const sc = Math.floor(nrg * sv("fb-scratch") * 10 + sv("fb-scratch") * 1.5);
      for (let i = 0; i < sc; i++) {
        const sy = Math.random() * H;
        c.strokeStyle = `rgba(255,250,200,${Math.random() * 0.45 + 0.1})`;
        c.lineWidth = Math.random() * 0.8 + 0.2;
        c.beginPath();
        c.moveTo(0, sy);
        c.lineTo(W, sy);
        c.stroke();
      }
    }

    function fxVinylAge(c, W, H, bass, t, DPR) {
      const rawAge = S["va-age"];
      c.drawImage(art, 0, 0, W, H);
      if (rawAge === 0) return;

      const react = sv("va-react") * bass * 35;
      const age = Math.max(-1, Math.min(1, (rawAge + react * Math.sign(rawAge)) / 100));
      const worn = Math.max(0, age);
      const polish = Math.max(0, -age);
      const creaseDensity = sv("va-creases");
      if (age === 0) return;

      const pw = Math.max(1, Math.round(W * DPR));
      const ph2 = Math.max(1, Math.round(H * DPR));
      if (vinylTmp.width !== pw || vinylTmp.height !== ph2) {
        vinylTmp.width = pw;
        vinylTmp.height = ph2;
      } else {
        vinylTx.clearRect(0, 0, pw, ph2);
      }
      vinylTx.drawImage(art, 0, 0, pw, ph2);
      const id = vinylTx.getImageData(0, 0, pw, ph2);
      const d = id.data;

      if (worn > 0) {
        const desat = worn * 0.72;
        const sepia = worn * 0.55;
        const fade = worn * 0.28;
        const grainAmt = worn * 42;
        const frameJitter = Math.floor(t * 8) % 7;
        for (let i = 0; i < d.length; i += 4) {
          let r = d[i], g2 = d[i + 1], b = d[i + 2];
          const gray = r * 0.299 + g2 * 0.587 + b * 0.114;
          r = r * (1 - desat) + gray * desat;
          g2 = g2 * (1 - desat) + gray * desat;
          b = b * (1 - desat) + gray * desat;
          r = Math.min(255, r + sepia * 38);
          g2 = Math.min(255, g2 + sepia * 18);
          b = Math.max(0, b - sepia * 30);
          r = r * (1 - fade) + 180 * fade;
          g2 = g2 * (1 - fade) + 170 * fade;
          b = b * (1 - fade) + 145 * fade;
          const pIdx = i / 4;
          const px = pIdx % pw;
          const py = Math.floor(pIdx / pw);
          const ni = ((py + frameJitter * 31) % 512) * 512 + ((px + frameJitter * 17) % 512);
          const gVal = (grainSeeds[ni] - 0.5) * grainAmt;
          d[i] = Math.min(255, Math.max(0, r + gVal));
          d[i + 1] = Math.min(255, Math.max(0, g2 + gVal * 0.95));
          d[i + 2] = Math.min(255, Math.max(0, b + gVal * 0.85));
        }
        vinylTx.putImageData(id, 0, 0);
        c.clearRect(0, 0, W, H);
        c.drawImage(vinylTmp, 0, 0, W, H);

        const vig = c.createRadialGradient(W / 2, H * 0.55, 0, W / 2, H * 0.55, Math.max(W, H) * 0.72);
        vig.addColorStop(0, "transparent");
        vig.addColorStop(1, `rgba(20,12,4,${worn * 0.7})`);
        c.fillStyle = vig;
        c.fillRect(0, 0, W, H);

        const foxCount = Math.floor(worn * worn * 45);
        for (let i = 0; i < foxCount; i++) {
          const f = foxingSpots[i % foxingSpots.length];
          const fx = f.x * W, fy = f.y * H, fr = f.r * Math.min(W, H);
          const fg = c.createRadialGradient(fx, fy, 0, fx, fy, fr);
          fg.addColorStop(0, `hsla(${f.hue},60%,38%,${f.alpha * worn})`);
          fg.addColorStop(1, "transparent");
          c.fillStyle = fg;
          c.fillRect(fx - fr, fy - fr, fr * 2, fr * 2);
        }

        const creaseCount = Math.floor(creaseDensity * worn * creasePts.length);
        for (let i = 0; i < creaseCount; i++) {
          const cr = creasePts[i];
          c.save();
          c.strokeStyle = `rgba(255,245,210,${cr.alpha * worn})`;
          c.lineWidth = cr.w;
          c.beginPath();
          const mx = ((cr.x1 + cr.x2) / 2) * W + cr.curve * W;
          const my = ((cr.y1 + cr.y2) / 2) * H + cr.curve * H;
          c.moveTo(cr.x1 * W, cr.y1 * H);
          c.quadraticCurveTo(mx, my, cr.x2 * W, cr.y2 * H);
          c.stroke();
          c.restore();
        }

        if (bass > 0.3 && sv("va-react") > 0.1) {
          const warpAmt = worn * sv("va-react") * bass * 6;
          if (vinylWarpTmp.width !== pw || vinylWarpTmp.height !== ph2) {
            vinylWarpTmp.width = pw;
            vinylWarpTmp.height = ph2;
          } else {
            vinylWarpTx.clearRect(0, 0, pw, ph2);
          }
          const layerCv = layers.vinylage.cv;
          vinylWarpTx.drawImage(layerCv, 0, 0, layerCv.width, layerCv.height, 0, 0, pw, ph2);
          c.clearRect(0, 0, W, H);
          for (let y = 0; y < H; y += 2) {
            const sliceH = Math.min(2, H - y);
            const srcY = Math.min(ph2 - 1, Math.round(y * DPR));
            const srcH = Math.max(1, Math.min(ph2 - srcY, Math.round(sliceH * DPR)));
            const dx = Math.sin(y * 0.03 + t * 1.2) * warpAmt;
            c.drawImage(vinylWarpTmp, 0, srcY, pw, srcH, dx, y, W, sliceH);
          }
        }
      } else if (polish > 0) {
        const satBoost = 1 + polish * 1.1;
        const contrast = 1 + polish * 0.55;
        const cOffset = 128 * (1 - contrast);
        for (let i = 0; i < d.length; i += 4) {
          const r = d[i] / 255, g2 = d[i + 1] / 255, b = d[i + 2] / 255;
          const gray = r * 0.299 + g2 * 0.587 + b * 0.114;
          const sr2 = ((r - gray) * satBoost + gray) * 255;
          const sg2 = ((g2 - gray) * satBoost + gray) * 255;
          const sb2 = ((b - gray) * satBoost + gray) * 255;
          d[i] = Math.min(255, Math.max(0, sr2 * contrast + cOffset));
          d[i + 1] = Math.min(255, Math.max(0, sg2 * contrast + cOffset));
          d[i + 2] = Math.min(255, Math.max(0, sb2 * contrast + cOffset));
        }
        vinylTx.putImageData(id, 0, 0);
        c.clearRect(0, 0, W, H);
        c.drawImage(vinylTmp, 0, 0, W, H);
      }
    }

    function loop() {
      if (!playing) return;
      raf = requestAnimationFrame(loop);
      analyser.getByteFrequencyData(fdom);
      const el = Math.max(0, audioCtx.currentTime - startT);
      if (audioBuf && audioBuf.duration > 0) {
        const pct = Math.min(100, (el / audioBuf.duration) * 100);
        pb.style.width = `${pct}%`;
        tlbl.textContent = `${fmt(el)} / ${fmt(audioBuf.duration)}`;
      }
      const bass = bandAvg(fdom, 0, 12) / 255;
      const mid = bandAvg(fdom, 12, 60) / 255;
      const tre = bandAvg(fdom, 60, 180) / 255;
      const nrg = bass * 0.5 + mid * 0.3 + tre * 0.2;
      const DPR = window.devicePixelRatio || 1;
      const W = cv.width / DPR;
      const H = cv.height / DPR;

      ctx2d.setTransform(DPR, 0, 0, DPR, 0, 0);
      ctx2d.clearRect(0, 0, W, H);

      if (layerOrder.length === 0) {
        ctx2d.drawImage(art, 0, 0, W, H);
        return;
      }

      layerOrder.forEach((m, idx) => {
        const L = layers[m];
        L.ctx.setTransform(1, 0, 0, 1, 0, 0);
        L.ctx.clearRect(0, 0, L.cv.width, L.cv.height);
        L.ctx.save();
        L.ctx.scale(DPR, DPR);
        if (m === "glitch") fxGlitch(L.ctx, W, H, bass, DPR);
        else if (m === "pixelsort") fxPixelSort(L.ctx, W, H, bass, DPR);
        else if (m === "kaleidoscope") fxKaleidoscope(L.ctx, W, H, bass, el);
        else if (m === "heat") fxHeat(L.ctx, W, H, bass);
        else if (m === "particles") fxParticles(L.ctx, W, H, bass, el);
        else if (m === "filmburn") fxFilmBurn(L.ctx, W, H, bass, nrg);
        else if (m === "vinylage") fxVinylAge(L.ctx, W, H, bass, el, DPR);
        L.ctx.restore();

        ctx2d.save();
        if (idx === 0) {
          ctx2d.globalCompositeOperation = "source-over";
          ctx2d.globalAlpha = 1;
        } else if (m === "particles" || m === "glitch") {
          ctx2d.globalCompositeOperation = "screen";
          ctx2d.globalAlpha = m === "glitch" ? 0.92 : 1;
        } else {
          ctx2d.globalCompositeOperation = "source-over";
          ctx2d.globalAlpha = 0.82;
        }
        ctx2d.drawImage(L.cv, 0, 0, W, H);
        ctx2d.restore();
      });
    }

    function renderControls() {
      const tabsEl = container.querySelector("#av-mode-tabs");
      const orderEl = container.querySelector("#av-order-strip");
      const slidersEl = container.querySelector("#av-sliders");

      tabsEl.innerHTML = "";
      MODES.forEach((m) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "seg-btn" + (active.has(m) ? " active" : "");
        btn.style.border = "1px solid rgba(124,130,148,0.55)";
        btn.textContent = MODE_META[m].name;
        btn.dataset.tip = MODE_META[m].tip;
        btn.addEventListener("click", () => {
          if (active.has(m)) {
            active.delete(m);
            layerOrder = layerOrder.filter((x) => x !== m);
          } else {
            active.add(m);
            layerOrder.push(m);
          }
          renderControls();
        });
        tabsEl.appendChild(btn);
      });

      orderEl.innerHTML = "";
      if (layerOrder.length === 0) {
        const none = document.createElement("span");
        none.className = "field-hint";
        none.textContent = "No active effects (dry artwork). Click any effect above.";
        orderEl.appendChild(none);
      } else {
        layerOrder.forEach((m, idx) => {
          const chip = document.createElement("div");
          chip.className = "av-chip";
          chip.draggable = true;
          chip.textContent = `${idx + 1}. ${MODE_META[m].name}`;
          chip.addEventListener("dragstart", () => { dragSrcMode = m; });
          chip.addEventListener("dragend", () => { dragSrcMode = null; });
          chip.addEventListener("dragover", (e) => { e.preventDefault(); });
          chip.addEventListener("drop", (e) => {
            e.preventDefault();
            if (!dragSrcMode || dragSrcMode === m) return;
            const fi = layerOrder.indexOf(dragSrcMode);
            const ti = layerOrder.indexOf(m);
            if (fi === -1 || ti === -1) return;
            layerOrder.splice(fi, 1);
            layerOrder.splice(ti, 0, dragSrcMode);
            dragSrcMode = null;
            renderControls();
          });
          orderEl.appendChild(chip);
        });
      }

      slidersEl.innerHTML = "";
      layerOrder.forEach((m) => {
        const box = document.createElement("div");
        box.className = "av-slider-box";
        const hdr = document.createElement("div");
        hdr.className = "av-slider-hdr";
        hdr.innerHTML = `<span>${MODE_META[m].name}</span><span class="section-meta">${MODE_META[m].tag}</span>`;
        box.appendChild(hdr);
        const grid = document.createElement("div");
        grid.className = "form-grid";
        (SLIDERS[m] || []).forEach((sl) => {
          const wrap = document.createElement("div");
          wrap.className = "field";
          const lbl = document.createElement("label");
          lbl.className = "field-label";
          lbl.textContent = `${sl.label}: ${S[sl.id]}`;
          const rng = document.createElement("input");
          rng.type = "range";
          rng.min = sl.min;
          rng.max = sl.max;
          rng.step = sl.step || 1;
          rng.value = S[sl.id];
          rng.style.accentColor = "var(--st-amber)";
          rng.addEventListener("input", () => {
            S[sl.id] = parseFloat(rng.value);
            lbl.textContent = `${sl.label}: ${S[sl.id]}`;
          });
          wrap.append(lbl, rng);
          grid.appendChild(wrap);
        });
        box.appendChild(grid);
        slidersEl.appendChild(box);
      });
    }

    function updateReady() {
      const ok = Boolean(art && audioBuf);
      playBtn.disabled = !ok;
      recBtn.disabled = !ok;
    }

    container.querySelector("#av-art-in").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      if (artObjectUrl) URL.revokeObjectURL(artObjectUrl);
      const url = URL.createObjectURL(f);
      artObjectUrl = url;
      const img = new Image();
      img.onload = () => {
        art = img;
        container.querySelector("#av-art-name").textContent = f.name;
        ph.style.opacity = "0";
        resize();
        drawIdle();
        updateReady();
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        artObjectUrl = null;
        showNotice("error", "Could not decode selected image file.");
      };
      img.src = url;
    });

    container.querySelector("#av-aud-in").addEventListener("change", async (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      stopRecording();
      stopPlayback();
      pauseOff = 0;
      lastBurst = -Infinity;
      parts.length = 0;
      try {
        if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        const ab = await f.arrayBuffer();
        audioBuf = await audioCtx.decodeAudioData(ab);
        container.querySelector("#av-aud-name").textContent = f.name;
        tlbl.textContent = `0:00 / ${fmt(audioBuf.duration)}`;
        pb.style.width = "0%";
        noticeEl.className = "notice hidden";
        updateReady();
      } catch (err) {
        audioBuf = null;
        showNotice("error", `Audio decode failed: ${err.message || err}`);
        updateReady();
      }
    });

    playBtn.addEventListener("click", () => {
      if (playing) stopPlayback();
      else startPB();
    });

    progWrap.addEventListener("click", (e) => {
      if (!audioBuf || (mediaRecorder && mediaRecorder.state === "recording")) return;
      const rect = progWrap.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
      pauseOff = ratio * audioBuf.duration;
      lastBurst = -Infinity;
      parts.length = 0;
      pb.style.width = `${ratio * 100}%`;
      tlbl.textContent = `${fmt(pauseOff)} / ${fmt(audioBuf.duration)}`;
      if (playing) startPB();
    });

    const SAVE_CHUNK_BYTES = 3 * 512 * 1024;

    function blobToBase64(blob) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
    }

    async function callOrThrow(method, ...args) {
      const res = await ctx.callApi(method, ...args);
      if (!res || !res.ok) throw new Error((res && res.error) || `${method} failed`);
      return res;
    }

    // The desktop webview ignores download links, so recordings are saved through the Python side there.
    async function saveRecording(blob, ext) {
      const fileName = `stellar_visualizer.${ext}`;
      const env = ctx.getEnv();
      if (!env || !env.native_dialogs) {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = fileName;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
        showNotice("ok", `Recording sent to your browser's downloads as ${fileName}`);
        return;
      }

      let saveId = null;
      try {
        const pick = await callOrThrow("save_file", "Save Recording", fileName, [`Video (*.${ext})`]);
        if (!pick.path) {
          offerRetry("warn", "Recording not saved yet.", blob, ext);
          return;
        }
        saveId = (await callOrThrow("recording_begin", pick.path)).save_id;
        for (let pos = 0; pos < blob.size; pos += SAVE_CHUNK_BYTES) {
          showNotice("ok", `Saving recording... ${Math.round((pos / blob.size) * 100)}%`);
          await callOrThrow("recording_chunk", saveId, await blobToBase64(blob.slice(pos, pos + SAVE_CHUNK_BYTES)));
        }
        const done = await callOrThrow("recording_finish", saveId, blob.size);
        showNotice("ok", `Recording saved to ${done.path}`);
      } catch (err) {
        if (saveId) ctx.callApi("recording_abort", saveId).catch(() => {});
        offerRetry("error", `Could not save recording: ${err.message || err}`, blob, ext);
      }
    }

    function offerRetry(kind, text, blob, ext) {
      showNotice(kind, `${text} `);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn";
      btn.textContent = "Save Recording...";
      btn.addEventListener("click", () => {
        btn.disabled = true;
        saveRecording(blob, ext);
      });
      noticeEl.appendChild(btn);
    }

    recBtn.addEventListener("click", async () => {
      if (mediaRecorder && mediaRecorder.state === "recording") {
        stopRecording();
        return;
      }
      if (typeof MediaRecorder === "undefined" || !cv.captureStream) {
        showNotice("error", "MediaRecorder / canvas.captureStream is unavailable in this webview.");
        return;
      }
      try {
        if (!playing) await startPB();
        if (audioDestNode && analyser) {
          try { analyser.disconnect(audioDestNode); } catch (_) {}
        }
        audioDestNode = audioCtx.createMediaStreamDestination();
        analyser.connect(audioDestNode);
        const vStream = cv.captureStream(30);
        const combined = new MediaStream([...vStream.getVideoTracks(), ...audioDestNode.stream.getAudioTracks()]);
        recStreams = [vStream, audioDestNode.stream];

        const mimes = ["video/mp4", "video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm"];
        const mimeType = mimes.find((m) => MediaRecorder.isTypeSupported(m)) || "";
        recChunks = [];
        mediaRecorder = new MediaRecorder(combined, mimeType ? { mimeType } : undefined);
        mediaRecorder.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) recChunks.push(ev.data);
        };
        mediaRecorder.onstop = () => {
          if (recTimer) { clearInterval(recTimer); recTimer = null; }
          recStreams.forEach((st) => st.getTracks().forEach((tr) => tr.stop()));
          recStreams = [];
          if (audioDestNode && analyser) {
            try { analyser.disconnect(audioDestNode); } catch (_) {}
            audioDestNode = null;
          }
          recBtn.textContent = "Record";
          recMeta.textContent = "Ready";
          if (recChunks.length) {
            const blob = new Blob(recChunks, { type: mimeType || "video/webm" });
            const ext = mimeType.includes("mp4") ? "mp4" : "webm";
            saveRecording(blob, ext);
          }
        };
        mediaRecorder.start(200);
        recStartMs = Date.now();
        recBtn.textContent = "Stop Rec";
        recTimer = setInterval(() => {
          recMeta.textContent = `REC ${fmt((Date.now() - recStartMs) / 1000)}`;
        }, 500);
      } catch (err) {
        showNotice("error", `Recording failed: ${err.message || err}`);
      }
    });

    window.addEventListener("resize", resize);
    renderControls();
    setTimeout(resize, 30);
  }

  window.StellarTools.AlbumVisualizer = { mount };
})();
