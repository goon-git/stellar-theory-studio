/*
 * ST-09 — Catalog Tracker (Analog Studio Production Ledger)
 * Zero-SaaS, flat weathered-sleeve ledger replacing production_dashboard's glossy UI.
 * Loads & saves real local CSV files via StudioBridge + RFC 4180 parsing.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  const STATUS_CYCLE = ["Not Started", "In Progress", "Completed"];

  function parseCSVRows(text) {
    const clean = String(text || "").replace(/^\uFEFF/, "");
    const rows = [];
    let row = [];
    let field = "";
    let inQuotes = false;

    for (let i = 0; i < clean.length; i++) {
      const ch = clean[i];
      if (inQuotes) {
        if (ch === '"') {
          if (clean[i + 1] === '"') {
            field += '"';
            i++;
          } else {
            inQuotes = false;
          }
        } else {
          field += ch;
        }
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ",") {
        row.push(field);
        field = "";
      } else if (ch === "\r" || ch === "\n") {
        if (ch === "\r" && clean[i + 1] === "\n") i++;
        row.push(field);
        if (row.some((cell) => cell.trim() !== "")) rows.push(row);
        row = [];
        field = "";
      } else {
        field += ch;
      }
    }
    row.push(field);
    if (row.some((cell) => cell.trim() !== "")) rows.push(row);
    return rows;
  }

  function normalizeGenre(raw) {
    const s = String(raw || "").trim();
    if (!s) return "Unspecified";
    return s
      .split(",")
      .map((part) =>
        part
          .trim()
          .split(/\s+/)
          .map((w) => (w.toLowerCase() === "r&b" ? "R&B" : w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()))
          .join(" ")
      )
      .join(", ");
  }

  function normalizeStatus(val) {
    const v = String(val || "").trim().toLowerCase();
    if (v === "completed" || v === "complete" || v === "done" || v === "yes") return "Completed";
    if (v === "in progress" || v === "wip" || v === "started") return "In Progress";
    return "Not Started";
  }

  function calcPct(stages) {
    if (!stages || !stages.length) return 0;
    const done = stages.filter((s) => s === "Completed").length;
    return done / stages.length;
  }

  function csvCell(val) {
    const s = String(val == null ? "" : val);
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }

  const STATUS_WORDS = new Set([
    "completed", "complete", "done", "yes", "in progress", "wip", "started", "not started", "todo",
  ]);
  const DEFAULT_STAGES = [
    "Composition", "Recorded Guitar Rhythm", "Recorded Bass", "Recorded Guitar Lead", "Recorded Keys",
    "Recorded Drums", "Recorded Lead", "Editing", "Mix", "Mastering", "Artwork", "Video",
  ];
  const FIELD_HEADERS = { group: "Group", name: "Song Name", genre: "Type", inst: "Lead Inst", complete: "Complete" };

  // Only status-like columns become stages. Everything else (dates, ISRCs, notes...) is left alone.
  function isStageColumn(header, values) {
    const filled = values.map((v) => v.trim().toLowerCase()).filter(Boolean);
    if (!filled.length) return DEFAULT_STAGES.some((s) => s.toLowerCase() === header.trim().toLowerCase());
    return filled.filter((v) => STATUS_WORDS.has(v)).length * 2 >= filled.length;
  }

  /*
   * Returns { stages, songs, doc }. `doc` remembers the original file (headers, column roles, row order)
   * and each song keeps its original `cells`, so saving rewrites only what the user changed.
   */
  function parseCatalogFromCSV(text) {
    const rows = parseCSVRows(text);
    if (!rows.length) {
      const kinds = Object.keys(FIELD_HEADERS);
      return { stages: [], songs: [], doc: { header: Object.values(FIELD_HEADERS), kinds, layout: [], extras: [] } };
    }
    const header = rows[0];
    const body = rows.slice(1);
    const kinds = header.map(() => "extra");
    const column = (i) => body.map((r) => r[i] || "");

    const claim = (kind, exactList, subList) => {
      const low = header.map((h) => h.trim().toLowerCase());
      let idx = -1;
      for (const ex of exactList) if (idx === -1) idx = low.findIndex((h, i) => kinds[i] === "extra" && h === ex);
      for (const sub of subList) if (idx === -1) idx = low.findIndex((h, i) => kinds[i] === "extra" && h.includes(sub));
      if (idx !== -1) kinds[idx] = kind;
      return idx;
    };

    const groupIdx = claim("group", ["group"], ["group"]);
    const nameIdx = claim("name", ["song name", "song", "title", "track"], ["song", "title", "name"]);
    const genreIdx = claim("genre", ["type", "genre"], ["genre", "type"]);
    const instIdx = claim("inst", ["lead inst", "lead instrument", "instrument"], ["inst"]);
    header.forEach((h, i) => {
      const isPctName = ["complete", "progress", "%", "% complete", "percent complete"].includes(h.trim().toLowerCase());
      const isPct = column(i).every((v) => !v.trim() || /^\d+(\.\d+)?\s*%?$/.test(v.trim()));
      if (kinds[i] === "extra" && isPctName && isPct && !kinds.includes("complete")) kinds[i] = "complete";
    });

    const stageIndices = [];
    header.forEach((h, i) => {
      if (kinds[i] === "extra" && h.trim() && isStageColumn(h, column(i))) {
        kinds[i] = "stage";
        stageIndices.push(i);
      }
    });

    const songs = [];
    const layout = body.map((cells) => {
      const at = (i) => (i >= 0 ? (cells[i] || "").trim() : "");
      const name = at(nameIdx);
      if (!name) return cells; // untitled rows are not shown, but are written back unchanged
      const song = {
        group: parseInt(at(groupIdx), 10) || 1,
        name,
        genre: genreIdx >= 0 ? normalizeGenre(at(genreIdx)) : "Unspecified",
        inst: at(instIdx),
        stages: stageIndices.map((i) => normalizeStatus(cells[i])),
        cells,
      };
      song.original = { ...song, stages: song.stages.slice() };
      songs.push(song);
      return song;
    });
    const extras = header.filter((h, i) => kinds[i] === "extra" && h.trim()).map((h) => h.trim());
    return { stages: stageIndices.map((i) => header[i].trim()), songs, doc: { header, kinds, layout, extras } };
  }

  function serializeCatalogToCSV(stages, songs, doc) {
    const header = doc.header.slice();
    const kinds = doc.kinds.slice();
    const added = songs.filter((s) => !s.original);
    const addField = (kind) => { header.push(FIELD_HEADERS[kind]); kinds.push(kind); };
    // A new track may use a field the original file had no column for
    if (added.length && !kinds.includes("name")) addField("name");
    if (added.some((s) => s.group !== 1) && !kinds.includes("group")) addField("group");
    if (added.some((s) => s.genre !== "Unspecified") && !kinds.includes("genre")) addField("genre");
    if (added.some((s) => s.inst) && !kinds.includes("inst")) addField("inst");
    const savedStages = kinds.filter((k) => k === "stage").length;
    stages.slice(savedStages).forEach((st) => { header.push(st); kinds.push("stage"); });

    const songRow = (s) => {
      const o = s.original;
      const raw = s.cells || [];
      const stagesChanged = !o || s.stages.length !== o.stages.length || s.stages.some((st, i) => st !== o.stages[i]);
      let stageNo = -1;
      const out = kinds.map((kind, i) => {
        const keep = raw[i] ?? "";
        if (kind === "extra") return keep;
        if (kind === "complete") return stagesChanged ? `${(calcPct(s.stages) * 100).toFixed(2)}%` : keep;
        if (kind === "stage") {
          stageNo += 1;
          return o && s.stages[stageNo] === o.stages[stageNo] ? keep : s.stages[stageNo];
        }
        return o && s[kind] === o[kind] ? keep : s[kind];
      });
      return out.concat(raw.slice(doc.header.length));
    };

    const live = new Set(songs);
    const known = new Set(doc.layout);
    const rows = [header];
    doc.layout.forEach((item) => {
      if (Array.isArray(item)) rows.push(item);
      else if (live.has(item)) rows.push(songRow(item));
    });
    songs.filter((s) => !known.has(s)).forEach((s) => rows.push(songRow(s)));
    return rows.map((r) => r.map(csvCell).join(",")).join("\n") + "\n";
  }

  function shortStage(name) {
    const map = {
      Composition: "Comp",
      "Recorded Guitar Rhythm": "R.Gtr",
      "Recorded Bass": "Bass",
      "Recorded Guitar Lead": "L.Gtr",
      "Recorded Keys": "Keys",
      "Recorded Drums": "Drums",
      "Recorded Lead": "Lead",
      Editing: "Edit",
      Mix: "Mix",
      Mastering: "Master",
      Artwork: "Art",
      Video: "Video",
    };
    return map[name] || (name.length > 7 ? name.slice(0, 7) : name);
  }

  function mount(container, ctx) {
    let stages = [];
    let songs = [];
    let doc = parseCatalogFromCSV("").doc;
    let currentCsvPath = "";
    let dirty = false;
    let groupFilter = "all";
    let genreFilter = "all";
    let searchQuery = "";

    container.innerHTML = `
      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">1. Catalog CSV &amp; Filters</h3>
          <span class="section-meta" id="ct-file-meta">Loading catalog...</span>
        </div>
        <div class="section-body">
          <div class="action-bar" style="padding-top:0; margin-bottom:12px;">
            <div class="action-left">
              <button type="button" class="btn" id="ct-open" data-tip="Open any production status CSV file from disk.">Open CSV...</button>
              <button type="button" class="btn btn-primary" id="ct-save" data-tip="Save changes directly back to the loaded CSV file (or choose a new file).">Save CSV</button>
              <button type="button" class="btn" id="ct-save-as" data-tip="Export the current ledger to a new CSV file.">Save As...</button>
              <button type="button" class="btn" id="ct-add-song" data-tip="Add a new track row to the catalog ledger.">+ Track</button>
              <button type="button" class="btn" id="ct-add-stage" data-tip="Append a new production stage column to every track.">+ Stage</button>
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="ct-group" data-tip="Filter tracks by release group number.">Group</label>
              <select id="ct-group"><option value="all">All Groups</option></select>
            </div>
            <div class="field">
              <label class="field-label" for="ct-genre" data-tip="Filter tracks by normalized genre / sonic lane.">Genre</label>
              <select id="ct-genre"><option value="all">All Genres</option></select>
            </div>
            <div class="field">
              <label class="field-label" for="ct-search" data-tip="Search by song title or lead instrument.">Search Track / Instrument</label>
              <input type="text" id="ct-search" placeholder="e.g. Mowzy, Sax, Guitar...">
            </div>
          </div>

          <div class="ct-readout" id="ct-readout"></div>
          <div class="notice hidden" id="ct-notice"></div>
        </div>
      </div>

      <div class="section hidden" id="ct-add-form-wrap">
        <div class="section-bar">
          <h3 class="section-heading">Add Track to Ledger</h3>
          <span class="section-meta">New Row</span>
        </div>
        <div class="section-body">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="ct-new-name">Song Title</label>
              <input type="text" id="ct-new-name" placeholder="Track title">
            </div>
            <div class="field">
              <label class="field-label" for="ct-new-group">Group</label>
              <input type="number" id="ct-new-group" value="1" min="1" max="20">
            </div>
            <div class="field">
              <label class="field-label" for="ct-new-genre">Genre</label>
              <input type="text" id="ct-new-genre" placeholder="Chill, Lofi, Hip Hop">
            </div>
            <div class="field">
              <label class="field-label" for="ct-new-inst">Lead Instrument</label>
              <input type="text" id="ct-new-inst" placeholder="Guitar, Tenor Sax...">
            </div>
          </div>
          <div class="action-bar" style="margin-top: 10px;">
            <div class="action-left">
              <button type="button" class="btn btn-primary" id="ct-confirm-add">Add Track</button>
              <button type="button" class="btn" id="ct-cancel-add">Cancel</button>
            </div>
          </div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">2. Next Up (Closest to Release)</h3>
          <span class="section-meta">Top Incomplete Tracks</span>
        </div>
        <div class="section-body">
          <div class="ct-next-grid" id="ct-next"></div>
        </div>
      </div>

      <div class="section">
        <div class="section-bar">
          <h3 class="section-heading">3. Production Ledger</h3>
          <span class="section-meta">Click Any Stage Cell to Cycle Status</span>
        </div>
        <div class="section-body" style="overflow-x: auto;">
          <table class="kv-table ct-ledger" id="ct-table"></table>
        </div>
      </div>
    `;

    const fileMeta = container.querySelector("#ct-file-meta");
    const groupSel = container.querySelector("#ct-group");
    const genreSel = container.querySelector("#ct-genre");
    const searchInput = container.querySelector("#ct-search");
    const readoutEl = container.querySelector("#ct-readout");
    const noticeEl = container.querySelector("#ct-notice");
    const nextEl = container.querySelector("#ct-next");
    const tableEl = container.querySelector("#ct-table");
    const addFormWrap = container.querySelector("#ct-add-form-wrap");

    function showNotice(kind, text) {
      noticeEl.className = `notice ${kind}`;
      noticeEl.textContent = text;
    }

    function updateMeta() {
      const name = currentCsvPath ? currentCsvPath.split(/[\\/]/).pop() : "Unsaved";
      fileMeta.textContent = `${name}${dirty ? " *" : ""}`;
    }

    function rebuildFilterOptions() {
      const groups = Array.from(new Set(songs.map((s) => s.group))).sort((a, b) => a - b);
      const genres = Array.from(new Set(songs.map((s) => s.genre))).sort();

      groupSel.innerHTML = '<option value="all">All Groups</option>';
      groups.forEach((g) => {
        const o = document.createElement("option");
        o.value = String(g);
        o.textContent = `Group ${g}`;
        groupSel.appendChild(o);
      });
      if (!groups.map(String).includes(groupFilter)) groupFilter = "all";
      groupSel.value = groupFilter;

      genreSel.innerHTML = '<option value="all">All Genres</option>';
      genres.forEach((g) => {
        const o = document.createElement("option");
        o.value = g;
        o.textContent = g;
        genreSel.appendChild(o);
      });
      if (!genres.includes(genreFilter)) genreFilter = "all";
      genreSel.value = genreFilter;
    }

    function filteredSongs() {
      const q = searchQuery.trim().toLowerCase();
      return songs
        .map((song, idx) => ({ song, idx }))
        .filter(({ song }) => {
          if (groupFilter !== "all" && String(song.group) !== groupFilter) return false;
          if (genreFilter !== "all" && song.genre !== genreFilter) return false;
          if (q && !song.name.toLowerCase().includes(q) && !song.inst.toLowerCase().includes(q)) return false;
          return true;
        });
    }

    function renderAll() {
      updateMeta();
      const rows = filteredSongs();
      const avgPct = rows.length
        ? Math.round((rows.reduce((acc, r) => acc + calcPct(r.song.stages), 0) / rows.length) * 100)
        : 0;
      const fullyDone = rows.filter((r) => calcPct(r.song.stages) >= 0.999).length;
      const inProg = rows.filter((r) => r.song.stages.includes("In Progress")).length;

      readoutEl.textContent =
        `SHOWING ${rows.length}/${songs.length} TRACKS   |   AVG COMPLETE: ${avgPct}%   |   100% READY: ${fullyDone}   |   ACTIVE WIP: ${inProg}`;

      // Next Up (top 4 incomplete sorted by highest % then group)
      nextEl.innerHTML = "";
      const nextCandidates = rows
        .filter((r) => calcPct(r.song.stages) < 0.999)
        .sort((a, b) => calcPct(b.song.stages) - calcPct(a.song.stages) || a.song.group - b.song.group)
        .slice(0, 4);

      if (nextCandidates.length === 0) {
        const empty = document.createElement("div");
        empty.className = "field-hint";
        empty.textContent = "All matching tracks are 100% complete.";
        nextEl.appendChild(empty);
      } else {
        nextCandidates.forEach(({ song }) => {
          const nextIdx = song.stages.findIndex((st) => st !== "Completed");
          const nextStage = nextIdx >= 0 ? stages[nextIdx] : "Done";
          const nextState = nextIdx >= 0 ? song.stages[nextIdx] : "Completed";
          const item = document.createElement("div");
          item.className = "ct-next-item";
          const top = document.createElement("div");
          top.className = "ct-next-top";
          const nm = document.createElement("strong");
          nm.textContent = song.name;
          const pc = document.createElement("span");
          pc.textContent = `${Math.round(calcPct(song.stages) * 100)}%`;
          top.append(nm, pc);

          const sub = document.createElement("div");
          sub.className = "field-hint";
          sub.textContent = `Grp ${song.group} | Next: ${nextStage} (${nextState})`;

          item.append(top, sub);
          nextEl.appendChild(item);
        });
      }

      // Ledger table
      tableEl.innerHTML = "";
      const thead = document.createElement("tr");
      ["Grp", "Track", "Genre / Lead", "%", ...stages.map(shortStage), ""].forEach((lbl, i) => {
        const th = document.createElement("th");
        th.textContent = lbl;
        if (i >= 4 && i < 4 + stages.length) {
          th.dataset.tip = stages[i - 4];
          th.style.textAlign = "center";
        }
        thead.appendChild(th);
      });
      tableEl.appendChild(thead);

      rows.forEach(({ song, idx }) => {
        const tr = document.createElement("tr");
        const tdGrp = document.createElement("td");
        tdGrp.textContent = `G${song.group}`;

        const tdName = document.createElement("td");
        tdName.style.fontWeight = "600";
        tdName.style.color = "var(--st-text-bright)";
        tdName.textContent = song.name;

        const tdMeta = document.createElement("td");
        tdMeta.style.color = "var(--st-text-dim)";
        tdMeta.textContent = song.inst ? `${song.genre} · ${song.inst}` : song.genre;

        const tdPct = document.createElement("td");
        tdPct.textContent = `${Math.round(calcPct(song.stages) * 100)}%`;

        tr.append(tdGrp, tdName, tdMeta, tdPct);

        song.stages.forEach((st, sIdx) => {
          const td = document.createElement("td");
          td.className = "ct-pip-cell";
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className =
            "ct-pip " +
            (st === "Completed" ? "done" : st === "In Progress" ? "wip" : "todo");
          btn.textContent = st === "Completed" ? "■" : st === "In Progress" ? "◐" : "·";
          btn.dataset.tip = `${song.name} — ${stages[sIdx]}: ${st}\nClick to cycle status.`;
          btn.addEventListener("click", () => {
            const next = STATUS_CYCLE[(STATUS_CYCLE.indexOf(song.stages[sIdx]) + 1) % STATUS_CYCLE.length];
            song.stages[sIdx] = next;
            dirty = true;
            renderAll();
          });
          td.appendChild(btn);
          tr.appendChild(td);
        });

        const tdDel = document.createElement("td");
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "console-btn";
        delBtn.textContent = "X";
        delBtn.dataset.tip = `Remove '${song.name}' from ledger.`;
        delBtn.addEventListener("click", () => {
          songs.splice(idx, 1);
          dirty = true;
          rebuildFilterOptions();
          renderAll();
        });
        tdDel.appendChild(delBtn);
        tr.appendChild(tdDel);
        tableEl.appendChild(tr);
      });
    }

    async function loadFromPath(path) {
      const res = await ctx.callApi("catalog_load_csv", path || null);
      if (!res || !res.ok) {
        fileMeta.textContent = "No CSV loaded";
        if (res && res.error) showNotice("warn", res.error);
        return;
      }
      const parsed = parseCatalogFromCSV(res.text);
      stages = parsed.stages;
      songs = parsed.songs;
      doc = parsed.doc;
      currentCsvPath = res.path || "";
      dirty = false;
      noticeEl.className = "notice hidden";
      if (doc.extras.length) {
        showNotice("ok", `Not shown, but kept unchanged when you save: ${doc.extras.join(", ")}`);
      }
      rebuildFilterOptions();
      renderAll();
    }

    async function saveToPath(path) {
      const csv = serializeCatalogToCSV(stages, songs, doc);
      const res = await ctx.callApi("catalog_save_csv", path, csv);
      if (res && res.ok) {
        currentCsvPath = res.path;
        dirty = false;
        updateMeta();
        showNotice("ok", `Saved ${songs.length} tracks to ${res.path}`);
      } else {
        showNotice("error", (res && res.error) || "Save failed.");
      }
    }

    groupSel.addEventListener("change", () => { groupFilter = groupSel.value; renderAll(); });
    genreSel.addEventListener("change", () => { genreFilter = genreSel.value; renderAll(); });
    searchInput.addEventListener("input", () => { searchQuery = searchInput.value; renderAll(); });

    container.querySelector("#ct-open").addEventListener("click", async () => {
      const pick = await ctx.callApi("pick_file", "Open Catalog CSV", ["CSV Files (*.csv)", "All files (*.*)"]);
      if (pick && pick.ok && pick.path) await loadFromPath(pick.path);
    });

    container.querySelector("#ct-save").addEventListener("click", async () => {
      if (currentCsvPath) {
        await saveToPath(currentCsvPath);
      } else {
        const pick = await ctx.callApi("save_file", "Save Catalog CSV", "Production_Status.csv", ["CSV (*.csv)"]);
        if (pick && pick.ok && pick.path) await saveToPath(pick.path);
      }
    });

    container.querySelector("#ct-save-as").addEventListener("click", async () => {
      const pick = await ctx.callApi("save_file", "Save Catalog CSV As", "Production_Status.csv", ["CSV (*.csv)"]);
      if (pick && pick.ok && pick.path) await saveToPath(pick.path);
    });

    container.querySelector("#ct-add-song").addEventListener("click", () => {
      addFormWrap.classList.toggle("hidden");
    });
    container.querySelector("#ct-cancel-add").addEventListener("click", () => {
      addFormWrap.classList.add("hidden");
    });
    container.querySelector("#ct-confirm-add").addEventListener("click", () => {
      const name = container.querySelector("#ct-new-name").value.trim();
      if (!name) {
        showNotice("warn", "Enter a song title.");
        return;
      }
      const grp = parseInt(container.querySelector("#ct-new-group").value, 10) || 1;
      const genre = normalizeGenre(container.querySelector("#ct-new-genre").value);
      const inst = container.querySelector("#ct-new-inst").value.trim();
      songs.push({ group: grp, name, genre, inst, stages: stages.map(() => "Not Started") });
      container.querySelector("#ct-new-name").value = "";
      addFormWrap.classList.add("hidden");
      dirty = true;
      rebuildFilterOptions();
      renderAll();
    });

    container.querySelector("#ct-add-stage").addEventListener("click", () => {
      const stageName = window.prompt("New production stage column name (e.g. Spotify Canvas, ISRC, Sync Mix):");
      if (!stageName || !stageName.trim()) return;
      stages.push(stageName.trim());
      songs.forEach((s) => s.stages.push("Not Started"));
      dirty = true;
      renderAll();
    });

    loadFromPath(null);
  }

  window.StellarTools.CatalogTracker = { mount };
})();
