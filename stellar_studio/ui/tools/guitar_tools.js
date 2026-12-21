/*
 * ST-03 — Theory & Voicings (Guitar & Bass Fretboard, Piano Keyboard & Theory Calculator)
 * Multi-instrument visualizer and diatonic theory calculator in the Mowzy vinyl palette.
 */

(function () {
  "use strict";

  window.StellarTools = window.StellarTools || {};

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const FLAT_NOTE_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
  const FLAT_ROOTS = new Set([1, 3, 5, 8, 10]); // Db, Eb, F, Ab, Bb prefer flats in chord summaries

  const STRING_TUNINGS = [4, 11, 7, 2, 9, 4]; // e, B, G, D, A, E (pitch class)
  const GUITAR_OPEN_MIDI = [64, 59, 55, 50, 45, 40]; // E4, B3, G3, D3, A2, E2
  const BASS_OPEN_MIDI = [null, null, 43, 38, 33, 28]; // -, -, G2, D2, A1, E1
  const STRING_NAMES = ["e", "B", "G", "D", "A", "E"];
  const FRETS = 15;
  const MARKED_FRETS = [3, 5, 7, 9, 15];

  // 3-octave keyboard: C3 (MIDI 48) through B5 (MIDI 83)
  const KB_START_MIDI = 48;
  const KB_END_MIDI = 83;
  const IS_BLACK_PC = [false, true, false, true, false, false, true, false, true, false, true, false];

  const TRIAD_FORMULAS = {
    major: [0, 4, 7],
    minor: [0, 3, 7],
    dim: [0, 3, 6],
    aug: [0, 4, 8],
    sus2: [0, 2, 7],
    sus4: [0, 5, 7],
  };
  const EXT7_FORMULAS = { none: [], maj7: [11], min7: [10], dim7: [9], maj6: [9], min6: [8] };
  const EXT9_FORMULAS = { none: [], maj9: [2], min9: [1], aug9: [3] };

  // Ordered to match Launchkey MK3's 6 chord-bank scales first, followed by Lydian & Locrian
  const SCALES = {
    minor: { label: "Natural Minor (Aeolian)", intervals: [0, 2, 3, 5, 7, 8, 10], chords: ["Minor", "Dim", "Major", "Minor", "Minor", "Major", "Major"] },
    major: { label: "Major (Ionian)", intervals: [0, 2, 4, 5, 7, 9, 11], chords: ["Major", "Minor", "Minor", "Major", "Major", "Minor", "Dim"] },
    dorian: { label: "Dorian", intervals: [0, 2, 3, 5, 7, 9, 10], chords: ["Minor", "Minor", "Major", "Major", "Minor", "Dim", "Major"] },
    mixolydian: { label: "Mixolydian", intervals: [0, 2, 4, 5, 7, 9, 10], chords: ["Major", "Minor", "Dim", "Major", "Minor", "Minor", "Major"] },
    phrygian: { label: "Phrygian", intervals: [0, 1, 3, 5, 7, 8, 10], chords: ["Minor", "Major", "Major", "Minor", "Dim", "Major", "Minor"] },
    harmonicMinor: { label: "Harmonic Minor", intervals: [0, 2, 3, 5, 7, 8, 11], chords: ["Minor", "Dim", "Aug", "Minor", "Major", "Major", "Dim"] },
    lydian: { label: "Lydian", intervals: [0, 2, 4, 6, 7, 9, 11], chords: ["Major", "Major", "Minor", "Dim", "Major", "Minor", "Minor"] },
    locrian: { label: "Locrian", intervals: [0, 1, 3, 5, 6, 8, 10], chords: ["Dim", "Major", "Minor", "Minor", "Major", "Major", "Minor"] },
  };

  // Extra non-7-note scales available on the Scales fretboard & keyboard visualizer
  const EXTRA_VISUALIZER_SCALES = {
    minorPentatonic: { label: "Minor Pentatonic", intervals: [0, 3, 5, 7, 10] },
    majorPentatonic: { label: "Major Pentatonic", intervals: [0, 2, 4, 7, 9] },
    blues: { label: "Blues", intervals: [0, 3, 5, 6, 7, 10] },
  };

  const LETTERS = ["C", "D", "E", "F", "G", "A", "B"];
  const LETTER_PC = [0, 2, 4, 5, 7, 9, 11];
  const ROOT_SPELLING_CANDIDATES = [
    ["C"], ["C#", "Db"], ["D"], ["Eb", "D#"], ["E"], ["F"],
    ["F#", "Gb"], ["G"], ["Ab", "G#"], ["A"], ["Bb", "A#"], ["B"],
  ];

  // Lightweight Web Audio electric-piano / bass synth for zero-dependency chord preview
  let sharedAudioCtx = null;

  function getAudioCtx() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!sharedAudioCtx) {
      sharedAudioCtx = new AudioCtx();
    }
    if (sharedAudioCtx.state === "suspended") {
      sharedAudioCtx.resume().catch(() => {});
    }
    return sharedAudioCtx;
  }

  function midiToFreq(midi) {
    return 440 * Math.pow(2, (midi - 69) / 12);
  }

  function playNote(midi, opts = {}) {
    const ctx = getAudioCtx();
    if (!ctx) return;

    const now = ctx.currentTime + (opts.delay || 0);
    const duration = opts.duration || 1.25;
    const gainPeak = opts.gain || 0.16;
    const isBass = Boolean(opts.isBass);

    const freq = midiToFreq(midi);
    const osc1 = ctx.createOscillator();
    const osc2 = ctx.createOscillator();
    const filter = ctx.createBiquadFilter();
    const amp = ctx.createGain();

    osc1.type = "triangle";
    osc1.frequency.setValueAtTime(freq, now);

    osc2.type = "sine";
    osc2.frequency.setValueAtTime(freq * (isBass ? 1 : 2), now);

    const osc2Gain = ctx.createGain();
    osc2Gain.gain.setValueAtTime(isBass ? 0.35 : 0.14, now);

    filter.type = "lowpass";
    filter.frequency.setValueAtTime(isBass ? 620 : 2100, now);
    filter.frequency.exponentialRampToValueAtTime(isBass ? 240 : 680, now + duration);

    amp.gain.setValueAtTime(0.0001, now);
    amp.gain.linearRampToValueAtTime(gainPeak, now + 0.014);
    amp.gain.exponentialRampToValueAtTime(gainPeak * 0.42, now + 0.24);
    amp.gain.exponentialRampToValueAtTime(0.0001, now + duration);

    osc1.connect(filter);
    osc2.connect(osc2Gain);
    osc2Gain.connect(filter);
    filter.connect(amp);
    amp.connect(ctx.destination);

    osc1.start(now);
    osc2.start(now);
    osc1.stop(now + duration + 0.05);
    osc2.stop(now + duration + 0.05);
  }

  function playChordMidi(midiNotes) {
    if (!midiNotes || midiNotes.length === 0) return;
    const sorted = [...midiNotes].sort((a, b) => a - b);
    const perNoteGain = Math.min(0.15, 0.44 / Math.max(2, sorted.length));
    sorted.forEach((m, idx) => {
      playNote(m, { delay: idx * 0.028, duration: 1.5, gain: perNoteGain });
    });
  }

  function playScaleMidi(midiNotes) {
    if (!midiNotes || midiNotes.length === 0) return;
    midiNotes.forEach((m, idx) => {
      const isLast = idx === midiNotes.length - 1;
      playNote(m, { delay: idx * 0.19, duration: isLast ? 1.15 : 0.45, gain: 0.15 });
    });
  }

  function getScaleDegreeLabel(interval, scaleKey) {
    switch (interval) {
      case 0: return "1";
      case 1: return "b2";
      case 2: return "2";
      case 3: return "b3";
      case 4: return "3";
      case 5: return "4";
      case 6: return scaleKey === "lydian" ? "#4" : "b5";
      case 7: return "5";
      case 8: return "b6";
      case 9: return "6";
      case 10: return "b7";
      case 11: return "7";
      default: return "";
    }
  }

  function getVisualizerScaleSpec(scaleKey) {
    return SCALES[scaleKey] || EXTRA_VISUALIZER_SCALES[scaleKey] || SCALES.minor;
  }

  function getScaleToneNoteMap(rootPc, scaleKey) {
    const spec = getVisualizerScaleSpec(scaleKey);
    const map = new Map();
    if (SCALES[scaleKey]) {
      const rootName = bestRootNameForScale(rootPc, spec.intervals);
      const spelled = spellScaleNotes(rootName, spec.intervals);
      spec.intervals.forEach((iv, idx) => {
        map.set((rootPc + iv) % 12, spelled[idx]);
      });
      return { rootName, spelled, map };
    }
    const useFlats =
      FLAT_ROOTS.has(rootPc) ||
      ((scaleKey === "minorPentatonic" || scaleKey === "blues") && [0, 2, 5, 7].includes(rootPc));
    const palette = useFlats ? FLAT_NOTE_NAMES : NOTE_NAMES;
    const spelled = spec.intervals.map((iv) => palette[(rootPc + iv) % 12]);
    spec.intervals.forEach((iv, idx) => {
      map.set((rootPc + iv) % 12, spelled[idx]);
    });
    return { rootName: palette[rootPc], spelled, map };
  }

  function computeKeyboardScaleNotes(rootPc, scaleKey, spanMode) {
    const spec = getVisualizerScaleSpec(scaleKey);
    const intervalSet = new Set(spec.intervals);
    if (spanMode === "all") {
      const notes = [];
      for (let m = KB_START_MIDI; m <= KB_END_MIDI; m++) {
        const iv = (((m % 12) - rootPc) + 12) % 12;
        if (intervalSet.has(iv)) notes.push(m);
      }
      return { notes, metaNote: "3 Octaves (C3 – B5) · Full Scale Span" };
    }
    // 1 Octave starting near Middle C (C4..B4 if root <= F, else C3..B3 -> or C3..B3 + octave always fits C3..B5!)
    const startMidi = (rootPc <= 5 ? 60 : 48) + rootPc; // C4..F4 -> C5..F5, F#3..B3 -> F#4..B4 (centered cleanly!)
    const notes = spec.intervals.map((iv) => startMidi + iv);
    notes.push(startMidi + 12); // include top octave root
    const startOct = Math.floor(startMidi / 12) - 1;
    const endOct = Math.floor((startMidi + 12) / 12) - 1;
    const rootName = getScaleToneNoteMap(rootPc, scaleKey).rootName;
    return {
      notes,
      metaNote: `1 Octave (${rootName}${startOct} – ${rootName}${endOct})`,
    };
  }

  function noteNameToPc(name) {
    const baseIdx = LETTERS.indexOf(name[0]);
    if (baseIdx === -1) return 0;
    let pc = LETTER_PC[baseIdx];
    for (let i = 1; i < name.length; i++) {
      if (name[i] === "#") pc = (pc + 1) % 12;
      else if (name[i] === "b") pc = (pc + 11) % 12;
    }
    return pc;
  }

  function spellScaleNotes(rootName, intervals) {
    const rootLetterIdx = LETTERS.indexOf(rootName[0]);
    let rootPc = LETTER_PC[rootLetterIdx];
    for (let i = 1; i < rootName.length; i++) {
      if (rootName[i] === "#") rootPc = (rootPc + 1) % 12;
      else if (rootName[i] === "b") rootPc = (rootPc + 11) % 12;
    }
    return intervals.map((interval, deg) => {
      const letterIdx = (rootLetterIdx + deg) % 7;
      const targetPc = (rootPc + interval) % 12;
      let diff = (targetPc - LETTER_PC[letterIdx] + 12) % 12;
      if (diff > 6) diff -= 12;
      const acc = diff > 0 ? "#".repeat(diff) : diff < 0 ? "b".repeat(-diff) : "";
      return LETTERS[letterIdx] + acc;
    });
  }

  function bestRootNameForScale(rootPc, intervals) {
    const candidates = ROOT_SPELLING_CANDIDATES[rootPc];
    if (candidates.length === 1) return candidates[0];
    let best = candidates[0];
    let bestScore = Infinity;
    for (const cand of candidates) {
      const notes = spellScaleNotes(cand, intervals);
      let score = 0;
      for (const n of notes) {
        const accCount = n.length - 1;
        score += accCount === 2 ? 20 : accCount;
      }
      if (score < bestScore) {
        bestScore = score;
        best = cand;
      }
    }
    return best;
  }

  function getIntervalName(interval, triadSet, extSet, ext7Key = "none") {
    switch (interval) {
      case 0: return "R";
      case 1: return "b9";
      case 2:
        if (triadSet.has(2) && extSet.has(2)) return "2/9";
        return triadSet.has(2) ? "2" : "9";
      case 3:
        if (triadSet.has(3) && extSet.has(3)) return "b3/#9";
        return triadSet.has(3) ? "b3" : "#9";
      case 4: return "3";
      case 5: return "4";
      case 6: return "b5";
      case 7: return "5";
      case 8:
        if (triadSet.has(8) && ext7Key === "min6") return "#5/b6";
        return ext7Key === "min6" ? "b6" : "#5";
      case 9:
        return ext7Key === "maj6" ? "6" : "bb7";
      case 10: return "b7";
      case 11: return "7";
      default: return "";
    }
  }

  function formatChordLabel(rootPc, triad, ext7, ext9) {
    const rootName = FLAT_ROOTS.has(rootPc) ? FLAT_NOTE_NAMES[rootPc] : NOTE_NAMES[rootPc];
    return formatChordSymbolFromName(rootName, triad, ext7, ext9);
  }

  function formatChordSymbolFromName(rootName, triad, ext7, ext9) {
    const triadLabels = {
      major: "",
      minor: "m",
      dim: "dim",
      aug: "aug",
      sus2: "sus2",
      sus4: "sus4",
    };
    const coreName = `${rootName}${triadLabels[triad] || ""}`;

    // Handle 6th and 6/9 chords cleanly (Launchkey MK3 Row 4)
    if (ext7 === "maj6" || ext7 === "min6") {
      const sixTag = ext7 === "maj6" ? "6" : "b6";
      if (ext9 === "none") {
        if (ext7 === "maj6" && (triad === "major" || triad === "minor")) return `${coreName}6`;
        return `${coreName}(${sixTag})`;
      }
      const nineTag = ext9 === "maj9" ? "9" : ext9 === "min9" ? "b9" : "#9";
      if (ext7 === "maj6" && ext9 === "maj9" && (triad === "major" || triad === "minor")) {
        return `${coreName}6/9`;
      }
      if (ext7 === "maj6" && ext9 === "aug9" && (triad === "major" || triad === "minor")) {
        return `${coreName}6(#9)`;
      }
      return `${coreName}(${sixTag}/${nineTag})`;
    }

    let base = "";
    if (triad === "dim" && ext7 === "min7") {
      base = `${rootName}m7b5`;
    } else if (triad === "dim" && ext7 === "dim7") {
      base = `${rootName}dim7`;
    } else if (triad === "minor" && ext7 === "maj7") {
      base = `${rootName}m(maj7)`;
    } else if (triad === "aug" && ext7 === "maj7") {
      base = `${rootName}maj7#5`;
    } else {
      base = coreName;
      if (ext7 === "maj7") base += "maj7";
      else if (ext7 === "min7") base += "7";
      else if (ext7 === "dim7") base += "(bb7)";
    }

    if (ext9 === "maj9") {
      if (ext7 === "none") return `${base} add9`;
      if (triad === "major" && ext7 === "maj7") return `${rootName}maj9`;
      if (triad === "major" && ext7 === "min7") return `${rootName}9`;
      if (triad === "minor" && ext7 === "min7") return `${rootName}m9`;
      if (triad === "minor" && ext7 === "maj7") return `${rootName}m(maj9)`;
      if (triad === "dim" && ext7 === "min7") return `${rootName}m9b5`;
      if (triad === "aug" && ext7 === "maj7") return `${rootName}maj9#5`;
      return `${base}(9)`;
    }
    if (ext9 === "min9") return `${base}(b9)`;
    if (ext9 === "aug9") return `${base}(#9)`;
    return base;
  }

  function getDiatonicDegreeChord(intervals, deg) {
    const p0 = intervals[deg];
    const iv3 = (intervals[(deg + 2) % 7] - p0 + 12) % 12;
    const iv5 = (intervals[(deg + 4) % 7] - p0 + 12) % 12;
    const iv6 = (intervals[(deg + 5) % 7] - p0 + 12) % 12;
    const iv7 = (intervals[(deg + 6) % 7] - p0 + 12) % 12;
    const iv9 = (intervals[(deg + 1) % 7] - p0 + 12) % 12;

    let triad = "major";
    if (iv3 === 3 && iv5 === 7) triad = "minor";
    else if (iv3 === 3 && iv5 === 6) triad = "dim";
    else if (iv3 === 4 && iv5 === 8) triad = "aug";

    let ext6 = "none";
    if (iv6 === 9) ext6 = "maj6";
    else if (iv6 === 8) ext6 = "min6";

    let ext7 = "none";
    if (iv7 === 11) ext7 = "maj7";
    else if (iv7 === 10) ext7 = "min7";
    else if (iv7 === 9) ext7 = "dim7";

    let ext9 = "none";
    if (iv9 === 2) ext9 = "maj9";
    else if (iv9 === 1) ext9 = "min9";
    else if (iv9 === 3) ext9 = "aug9";

    return { triad, ext6, ext7, ext9 };
  }

  function formatRomanNumeral(baseNumeral, triad, ext7, ext9) {
    const upper = baseNumeral.toUpperCase();
    const lower = baseNumeral.toLowerCase();
    const isMinorLike = triad === "minor" || triad === "dim";
    let r = isMinorLike ? lower : upper;

    if (ext7 === "none" && ext9 === "none") {
      if (triad === "dim") return `${r}°`;
      if (triad === "aug") return `${r}+`;
      return r;
    }

    if (ext7 === "maj6" || ext7 === "min6") {
      if (triad === "dim") r += "°";
      else if (triad === "aug") r += "+";
      const sixTag = ext7 === "maj6" ? "6" : "b6";
      if (ext9 === "none") return ext7 === "maj6" ? `${r}6` : `${r}(${sixTag})`;
      const nineTag = ext9 === "maj9" ? "9" : ext9 === "min9" ? "b9" : "#9";
      if (ext7 === "maj6" && ext9 === "maj9" && triad !== "dim" && triad !== "aug") return `${r}6/9`;
      return `${r}(${sixTag}/${nineTag})`;
    }

    if (triad === "dim" && ext7 === "min7") r += "ø";
    else if (triad === "dim" && ext7 === "dim7") r += "°";
    else if (triad === "aug") r += "+";

    if (ext9 === "maj9") {
      if (triad === "minor" && ext7 === "maj7") return `${r}(maj9)`;
      if (ext7 === "maj7") return `${r}maj9`;
      if (ext7 === "min7") return `${r}9`;
      return `${r}add9`;
    }

    if (triad === "minor" && ext7 === "maj7") r += "(maj7)";
    else if (ext7 === "maj7") r += "maj7";
    else if (ext7 === "min7" || ext7 === "dim7") r += "7";

    if (ext9 === "min9") r += "(b9)";
    else if (ext9 === "aug9") r += "(#9)";
    return r;
  }

  /**
   * Compute MIDI note numbers to highlight on the 3-octave keyboard (C3=48 .. B5=83).
   */
  function computeKeyboardVoicing(root, triad, ext7, ext9, voicingMode) {
    const triadArr = TRIAD_FORMULAS[triad];
    const ext7Arr = EXT7_FORMULAS[ext7];
    const ext9Arr = EXT9_FORMULAS[ext9];
    const activeIntervals = new Set([...triadArr, ...ext7Arr, ...ext9Arr]);

    if (voicingMode === "all") {
      const notes = [];
      for (let m = KB_START_MIDI; m <= KB_END_MIDI; m++) {
        const iv = (((m % 12) - root) + 12) % 12;
        if (activeIntervals.has(iv)) notes.push(m);
      }
      return { notes, metaNote: "3 Octaves (C3 – B5) · All Chord Tones" };
    }

    const baseRoot = KB_START_MIDI + root; // C3..B3 (48..59)

    if (voicingMode === "lhrh") {
      const lh = baseRoot;
      const upperIntervals = [...triadArr.slice(1), ...ext7Arr, ...ext9Arr];
      const rhNotes = [];
      // Place the first upper tone >= max(59, lh + 3), then stack remaining tones ascending
      let cursor = Math.max(59, lh + 3);
      upperIntervals.forEach((iv) => {
        const targetPc = (root + iv) % 12;
        let m = cursor;
        while (m % 12 !== targetPc) m++;
        if (m <= KB_END_MIDI) {
          rhNotes.push(m);
          cursor = m + 1;
        }
      });
      return {
        notes: [lh, ...rhNotes],
        metaNote: "3 Octaves (C3 – B5) · Left-Hand Root + Right-Hand Voicing",
      };
    }

    // Stacked close voicings (Root Position, 1st/2nd/3rd Inversion)
    const core = [...triadArr, ...ext7Arr].map((iv) => baseRoot + iv);
    const has7th = ext7Arr.length > 0;
    const upper9 = ext9Arr.map((iv) => baseRoot + 12 + iv);

    let rotations = 0;
    let modeLabel = "Root Position";
    if (voicingMode === "inv1") {
      rotations = 1;
      modeLabel = "1st Inversion";
    } else if (voicingMode === "inv2") {
      rotations = 2;
      modeLabel = "2nd Inversion";
    } else if (voicingMode === "inv3") {
      if (has7th) {
        rotations = 3;
        modeLabel = "3rd Inversion";
      } else {
        rotations = 0;
        modeLabel = "Root Position (select a 7th for 3rd inversion)";
      }
    }

    const voicedCore = [...core];
    for (let r = 0; r < rotations; r++) {
      const lowest = voicedCore.shift();
      voicedCore.push(lowest + 12);
    }

    // Keep 9th color tone above or clearly separated without duplicating a pitch
    const combined = [...voicedCore];
    upper9.forEach((n9) => {
      let candidate = n9;
      while (combined.includes(candidate) && candidate + 12 <= KB_END_MIDI) {
        candidate += 12;
      }
      if (!combined.includes(candidate)) combined.push(candidate);
    });

    combined.sort((a, b) => a - b);

    // Shift down an octave if top note exceeds B5 (83) and shifting keeps bottom >= C3 (48)
    while (combined[combined.length - 1] > KB_END_MIDI && combined[0] - 12 >= KB_START_MIDI) {
      for (let i = 0; i < combined.length; i++) combined[i] -= 12;
    }

    const clamped = combined.filter((m) => m >= KB_START_MIDI && m <= KB_END_MIDI);
    return {
      notes: clamped,
      metaNote: `3 Octaves (C3 – B5) · ${modeLabel}`,
    };
  }

  /**
   * Generate practical, playable fretboard chord groupings across frets 0..15.
   * Returns an array of { id, label, frets: Map<stringIdx, fret>, minFret, maxFret, bassString, bassFret, midiNotes }.
   */
  function generatePlayableFretShapes(root, triad, ext7, ext9, stringFilter) {
    const triadArr = TRIAD_FORMULAS[triad];
    const thirdIv = triadArr[1];
    const fifthIv = triadArr[2];
    const e7Iv = EXT7_FORMULAS[ext7][0];
    const e9Iv = EXT9_FORMULAS[ext9][0];
    const activeIntervals = new Set([...triadArr, ...EXT7_FORMULAS[ext7], ...EXT9_FORMULAS[ext9]]);

    const isBass4 = stringFilter === "bass4";
    let visibleStrings = [0, 1, 2, 3, 4, 5];
    if (isBass4) visibleStrings = [2, 3, 4, 5];
    else if (stringFilter === "top3") visibleStrings = [0, 1, 2];
    else if (stringFilter === "mid3") visibleStrings = [1, 2, 3];
    else if (stringFilter === "bot3") visibleStrings = [3, 4, 5];

    const isTriSet = visibleStrings.length === 3;
    const isExtended = e7Iv !== undefined || e9Iv !== undefined;

    // Precompute valid chord-tone frets (0..15) per visible string
    const fretsByString = new Map();
    visibleStrings.forEach((s) => {
      const list = [];
      for (let f = 0; f <= FRETS; f++) {
        const iv = ((STRING_TUNINGS[s] + f) % 12 - root + 12) % 12;
        if (activeIntervals.has(iv)) list.push({ fret: f, iv });
      }
      fretsByString.set(s, list);
    });

    function runSearch(maxSpan, relaxNinthOnBass) {
      const buckets = new Map();

      // Build sliding fret windows: open position [0..maxSpan] + fretted [w..w+maxSpan]
      const windows = [{ min: 0, max: Math.min(4, maxSpan + 1), allowOpen: true }];
      for (let w = 1; w <= FRETS - 1; w++) {
        windows.push({ min: w, max: Math.min(FRETS, w + maxSpan), allowOpen: false });
      }

      const openMidiTable = isBass4 ? BASS_OPEN_MIDI : GUITAR_OPEN_MIDI;

      function evaluateCombo(chosen) {
        // chosen: array of { s, fret, iv } sorted by string index ascending (0=highest pitch .. 5=lowest pitch)
        const nPlayed = chosen.length;
        if (isTriSet && nPlayed !== 3) return;
        if (isBass4 && nPlayed < 3) return;
        if (!isTriSet && !isBass4 && nPlayed < 4) return;

        // Lowest sounded string is the largest string index (since 5=low E, 0=high e)
        const bassNote = chosen[nPlayed - 1];
        const highNote = chosen[0];

        // Require root on lowest sounded string for full 6-string guitar and 4-string bass
        if (!isTriSet && bassNote.iv !== 0) return;

        // Count muted interior strings between highNote.s and bassNote.s
        let interiorMutes = 0;
        const playedSet = new Set(chosen.map((c) => c.s));
        for (let s = highNote.s + 1; s < bassNote.s; s++) {
          if (visibleStrings.includes(s) && !playedSet.has(s)) interiorMutes++;
        }
        if (interiorMutes > 1) return;

        // Check fret span & 4-finger physical playability
        const fretted = chosen.filter((c) => c.fret > 0).map((c) => c.fret);
        const hasOpen = chosen.some((c) => c.fret === 0);
        let minFret = 0;
        let maxFret = 0;
        let fingers = 0;

        if (fretted.length > 0) {
          minFret = Math.min(...fretted);
          maxFret = Math.max(...fretted);
          if (hasOpen) {
            if (maxFret > 4) return;
            fingers = fretted.length;
          } else {
            if (maxFret - minFret > maxSpan) return;
            const atMin = fretted.filter((f) => f === minFret).length;
            if (atMin >= 2) {
              // Index finger barre at minFret + remaining fretted notes
              fingers = 1 + (fretted.length - atMin);
            } else {
              fingers = fretted.length;
            }
          }
          if (fingers > 4) return;
        }

        // Verify required chord tones
        const presentIvs = new Set(chosen.map((c) => c.iv));
        if (isTriSet) {
          if (e7Iv === undefined && e9Iv === undefined) {
            if (!presentIvs.has(0) || !presentIvs.has(thirdIv) || !presentIvs.has(fifthIv)) return;
          } else if (e7Iv !== undefined && e9Iv === undefined) {
            if (!presentIvs.has(0) || !presentIvs.has(thirdIv) || !presentIvs.has(e7Iv)) return;
          } else if (e7Iv === undefined && e9Iv !== undefined) {
            if (!presentIvs.has(0) || !presentIvs.has(thirdIv) || !presentIvs.has(e9Iv)) return;
          } else {
            const hasShell9 =
              (presentIvs.has(thirdIv) && presentIvs.has(e7Iv) && presentIvs.has(e9Iv)) ||
              (presentIvs.has(0) && presentIvs.has(e7Iv) && presentIvs.has(e9Iv));
            if (!hasShell9) return;
          }
        } else {
          if (!presentIvs.has(0)) return;
          if (!presentIvs.has(thirdIv)) {
            if (!(isBass4 && relaxNinthOnBass && e7Iv !== undefined && e9Iv !== undefined && presentIvs.has(e7Iv) && presentIvs.has(e9Iv))) {
              return;
            }
          }
          if (e7Iv === undefined && e9Iv === undefined) {
            if (!presentIvs.has(fifthIv)) return;
          } else if (e7Iv !== undefined && e9Iv === undefined) {
            if (!presentIvs.has(e7Iv)) return;
          } else if (e7Iv === undefined && e9Iv !== undefined) {
            if (!presentIvs.has(e9Iv)) return;
          } else {
            if (isBass4 && relaxNinthOnBass) {
              if (!presentIvs.has(e9Iv) || (!presentIvs.has(e7Iv) && !presentIvs.has(thirdIv))) return;
            } else {
              if (!presentIvs.has(e7Iv) || !presentIvs.has(e9Iv)) return;
            }
          }
        }

        // Score ergonomics & musicality
        const span = fretted.length > 0 ? maxFret - minFret : 0;
        let score = 100;
        score -= span * 5;
        score -= interiorMutes * 10;
        score -= fingers * 2;
        if (hasOpen && maxFret <= 3) score += 8;
        if (presentIvs.has(fifthIv)) score += 6;
        if (presentIvs.has(thirdIv)) score += 4;
        if (!isExtended && !isTriSet && !isBass4) {
          score += nPlayed * 3.5; // full 5- and 6-string grips preferred for triads
        } else if (isExtended && !isTriSet) {
          score += nPlayed === 4 || nPlayed === 5 ? 6 : 2; // crisp 4-5 string voicings for 7ths/9ths
        }
        // Slightly prefer treble strings sounding on guitar grips (avoid muddy low-only chords)
        if (!isTriSet && !isBass4 && highNote.s <= 1) score += 3;

        // Deduplicate by anchor bucket so each neck zone returns its single best grip
        const bucketKey = isTriSet
          ? `${bassNote.iv}:${hasOpen ? "open" : Math.floor(minFret / 2)}`
          : `${bassNote.s}:${bassNote.fret}:${hasOpen ? 1 : 0}`;

        const prev = buckets.get(bucketKey);
        if (!prev || score > prev.score) {
          const fretMap = new Map();
          const midiNotes = [];
          chosen.forEach((c) => {
            fretMap.set(c.s, c.fret);
            const openM = openMidiTable[c.s];
            if (openM !== null) midiNotes.push(openM + c.fret);
          });
          buckets.set(bucketKey, {
            score,
            frets: fretMap,
            minFret: hasOpen ? 0 : minFret,
            maxFret,
            hasOpen,
            bassString: bassNote.s,
            bassFret: bassNote.fret,
            bassIv: bassNote.iv,
            midiNotes: midiNotes.sort((a, b) => a - b),
          });
        }
      }

      windows.forEach((win) => {
        const optsPerString = visibleStrings.map((s) => {
          const candidates = fretsByString
            .get(s)
            .filter((item) => (win.allowOpen && item.fret === 0) || (item.fret >= win.min && item.fret <= win.max));
          if (isTriSet) {
            return candidates.map((c) => ({ s, fret: c.fret, iv: c.iv }));
          }
          return [null, ...candidates.map((c) => ({ s, fret: c.fret, iv: c.iv }))];
        });

        if (isTriSet && optsPerString.some((arr) => arr.length === 0)) return;

        const chosen = [];
        function recurse(idx) {
          if (idx === optsPerString.length) {
            evaluateCombo(chosen);
            return;
          }
          const opts = optsPerString[idx];
          for (let i = 0; i < opts.length; i++) {
            const pick = opts[i];
            if (pick !== null) chosen.push(pick);
            recurse(idx + 1);
            if (pick !== null) chosen.pop();
          }
        }
        recurse(0);
      });

      return Array.from(buckets.values());
    }

    let results = runSearch(3, false);
    if (results.length < 3) {
      const wider = runSearch(4, false);
      const seenSig = new Set(results.map((r) => [...r.frets.entries()].map(([s, f]) => `${s}:${f}`).join(",")));
      wider.forEach((w) => {
        const sig = [...w.frets.entries()].map(([s, f]) => `${s}:${f}`).join(",");
        if (!seenSig.has(sig)) {
          results.push(w);
          seenSig.add(sig);
        }
      });
    }
    if (isBass4 && results.length === 0) {
      results = runSearch(4, true);
    }

    // Deduplicate identical fret signatures and sort cleanly from nut to fret 15
    const unique = [];
    const seen = new Set();
    results.sort((a, b) => a.minFret - b.minFret || a.maxFret - b.maxFret || b.score - a.score);
    for (const item of results) {
      const sig = [...item.frets.entries()]
        .sort((a, b) => a[0] - b[0])
        .map(([s, f]) => `${s}:${f}`)
        .join(",");
      if (seen.has(sig)) continue;
      seen.add(sig);
      unique.push(item);
      if (unique.length >= 7) break;
    }

    return unique.map((shape, idx) => {
      const rangeStr = shape.minFret === shape.maxFret ? `Fr ${shape.minFret}` : `${shape.minFret}–${shape.maxFret}`;
      let prefix = "";
      if (isTriSet) {
        if (shape.bassIv === 0) prefix = "Root Pos";
        else if (shape.bassIv === thirdIv) prefix = "1st Inv";
        else if (shape.bassIv === fifthIv) prefix = "2nd Inv";
        else if (shape.bassIv === e7Iv) prefix = "3rd Inv";
        else prefix = `Pos ${idx + 1}`;
      } else if (shape.hasOpen) {
        prefix = "Open";
      } else {
        prefix = `${STRING_NAMES[shape.bassString]}-Root`;
      }
      return {
        ...shape,
        id: `shape-${idx}`,
        label: `${prefix} · ${rangeStr}`,
      };
    });
  }

  function mount(container, ctx) {
    const selectedNotes = new Set();
    let activeSubtab = "calculator";
    let currentFretShapes = [];
    let selectedShapeIdx = -1; // -1 = All Neck

    const MIDI_PREFS_KEY = "st_theory_midi_prefs_v1";
    const midiState = {
      mode: "synth", // "synth" | "midi" | "both"
      portId: "virtual",
      channel: 1,
      velocity: 96,
      available: false,
      ports: [],
    };
    try {
      const saved = JSON.parse(window.localStorage.getItem(MIDI_PREFS_KEY) || "null");
      if (saved && typeof saved === "object") {
        if (["synth", "midi", "both"].includes(saved.mode)) midiState.mode = saved.mode;
        if (typeof saved.portId === "string" && saved.portId) midiState.portId = saved.portId;
        if (Number.isInteger(saved.channel) && saved.channel >= 1 && saved.channel <= 16) midiState.channel = saved.channel;
        if (Number.isInteger(saved.velocity) && saved.velocity >= 1 && saved.velocity <= 127) midiState.velocity = saved.velocity;
      }
    } catch (_) {
      // ignore storage errors
    }

    function saveMidiPrefs() {
      try {
        window.localStorage.setItem(
          MIDI_PREFS_KEY,
          JSON.stringify({
            mode: midiState.mode,
            portId: midiState.portId,
            channel: midiState.channel,
            velocity: midiState.velocity,
          })
        );
      } catch (_) {
        // ignore storage errors
      }
    }

    function sendMidiBackend(payload) {
      if (!ctx || typeof ctx.callApi !== "function") return;
      if (midiState.mode === "synth") return;
      ctx
        .callApi("midi_out_play", {
          port_id: midiState.portId,
          channel: midiState.channel,
          velocity: midiState.velocity,
          ...payload,
        })
        .catch(() => {});
    }

    function emitNote(midi, opts = {}) {
      if (midiState.mode === "synth" || midiState.mode === "both") {
        playNote(midi, opts);
      }
      if (midiState.mode === "midi" || midiState.mode === "both") {
        const durMs = Math.round((opts.duration || 1.15) * 1000);
        sendMidiBackend({ notes: [midi], duration_ms: durMs });
      }
    }

    function emitChord(midiNotes) {
      if (!midiNotes || midiNotes.length === 0) return;
      if (midiState.mode === "synth" || midiState.mode === "both") {
        playChordMidi(midiNotes);
      }
      if (midiState.mode === "midi" || midiState.mode === "both") {
        const sorted = [...midiNotes].sort((a, b) => a - b);
        sendMidiBackend({
          notes: sorted,
          stagger_ms: 16,
          duration_ms: 1350,
          release_previous: true,
        });
      }
    }

    function emitScale(midiNotes) {
      if (!midiNotes || midiNotes.length === 0) return;
      if (midiState.mode === "synth" || midiState.mode === "both") {
        playScaleMidi(midiNotes);
      }
      if (midiState.mode === "midi" || midiState.mode === "both") {
        const events = midiNotes.map((m, idx) => ({
          note: m,
          delay_ms: idx * 190,
          duration_ms: idx === midiNotes.length - 1 ? 1100 : 380,
          velocity: midiState.velocity,
        }));
        sendMidiBackend({ events, release_previous: true });
      }
    }

    const channelOptions = Array.from({ length: 16 }, (_, i) => {
      const ch = i + 1;
      return `<option value="${ch}"${ch === midiState.channel ? " selected" : ""}>Ch ${ch}</option>`;
    }).join("");

    const diatonicScaleOptions = Object.entries(SCALES)
      .map(([key, spec]) => `<option value="${key}">${spec.label}</option>`)
      .join("");

    const visualizerScaleOptions = `
      <optgroup label="Diatonic Scales">
        ${diatonicScaleOptions}
      </optgroup>
      <optgroup label="Pentatonic &amp; Blues">
        ${Object.entries(EXTRA_VISUALIZER_SCALES)
          .map(([key, spec]) => `<option value="${key}">${spec.label}</option>`)
          .join("")}
      </optgroup>
    `;

    const rootOptions = [
      "C", "C# / Db", "D", "D# / Eb", "E", "F", "F# / Gb", "G", "G# / Ab", "A", "A# / Bb", "B",
    ]
      .map((lbl, idx) => `<option value="${idx}">${lbl}</option>`)
      .join("");

    const calcRootOptions = [
      "C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B",
    ]
      .map((lbl, idx) => `<option value="${idx}">${lbl}</option>`)
      .join("");

    const chordRowHtml = (num) => `
      <div class="gt-chord-row">
        <span class="field-label">Chord ${num}</span>
        <select id="gt-c${num}-root" aria-label="Chord ${num} Root">
          <option value="-1">--</option>
          ${calcRootOptions}
        </select>
        <select id="gt-c${num}-type" aria-label="Chord ${num} Triad">
          <option value="major">Major</option>
          <option value="minor">Minor</option>
          <option value="dim">Diminished</option>
          <option value="aug">Augmented</option>
        </select>
        <select id="gt-c${num}-ext7" aria-label="Chord ${num} 6th or 7th">
          <option value="none">No 6th / 7th</option>
          <option value="maj7">Maj7 (7)</option>
          <option value="min7">Min7 (b7)</option>
          <option value="dim7">Dim7 (bb7)</option>
          <option value="maj6">Maj6 (6)</option>
          <option value="min6">Min6 (b6)</option>
        </select>
        <select id="gt-c${num}-ext9" aria-label="Chord ${num} 9th">
          <option value="none">No 9th</option>
          <option value="maj9">Maj9 (9)</option>
          <option value="min9">Min9 (b9)</option>
          <option value="aug9">Aug9 (#9)</option>
        </select>
      </div>
    `;

    container.innerHTML = `
      <div class="gt-subtabs">
        <button type="button" class="gt-subtab active" data-subtab="calculator" data-tip="View 4×8 diatonic chord grids from any scale, or reverse-lookup scales from notes or chords.">Theory Calculator</button>
        <button type="button" class="gt-subtab" data-subtab="chords" data-tip="Visualize chord voicings and extensions on Guitar/Bass fretboard and 3-octave Piano Keyboard together.">Chords</button>
        <button type="button" class="gt-subtab" data-subtab="scales" data-tip="Visualize scale patterns and degrees on Guitar/Bass fretboard and 3-octave Piano Keyboard together.">Scales</button>
      </div>

      <div class="gt-midi-bar" id="gt-midi-bar">
        <div class="gt-midi-group">
          <span class="gt-midi-label" data-tip="Choose whether chord pads, frets, and piano keys play through the built-in synth, transmit live MIDI to Logic/outboard gear, or both.">Output</span>
          <select id="gt-audio-mode" class="gt-midi-select">
            <option value="synth"${midiState.mode === "synth" ? " selected" : ""}>Built-in Synth</option>
            <option value="midi"${midiState.mode === "midi" ? " selected" : ""}>MIDI Out Only</option>
            <option value="both"${midiState.mode === "both" ? " selected" : ""}>Synth + MIDI Out</option>
          </select>
        </div>

        <div class="gt-midi-controls${midiState.mode === "synth" ? " hidden" : ""}" id="gt-midi-controls">
          <div class="gt-midi-group">
            <span class="gt-midi-label" data-tip="Select Virtual Port ('Stellar Theory Studio') to play Logic Pro / DAW plugins, or select any connected outboard MIDI hardware port.">MIDI Port</span>
            <select id="gt-midi-port" class="gt-midi-select gt-midi-port-select"></select>
            <button type="button" class="btn gt-midi-btn" id="gt-midi-refresh" data-tip="Rescan connected hardware MIDI interfaces and virtual ports.">Refresh</button>
          </div>
          <div class="gt-midi-group">
            <select id="gt-midi-ch" class="gt-midi-select gt-midi-ch-select" aria-label="MIDI Channel" data-tip="MIDI Channel (1–16) for Logic tracks or outboard synths.">${channelOptions}</select>
            <label class="gt-midi-vel-wrap" data-tip="MIDI Note-On velocity (1–127).">
              <span class="gt-midi-label">Vel</span>
              <input type="number" id="gt-midi-vel" class="gt-midi-vel-input" min="1" max="127" value="${midiState.velocity}">
            </label>
            <button type="button" class="btn gt-midi-btn gt-midi-panic" id="gt-midi-panic" data-tip="Send All Notes Off (CC 123) and All Sound Off (CC 120) if a note hangs on outboard gear.">Panic</button>
          </div>
        </div>

        <span class="gt-midi-status" id="gt-midi-status">Checking CoreMIDI...</span>
      </div>

      <div id="gt-panel-voicing">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading" id="gt-viz-heading">Chord &amp; Extension Voicing</h3>
            <span class="section-meta" id="gt-chord-summary">C — C, E, G</span>
          </div>
          <div class="section-body">
            <div class="gt-controls">
              <div class="field" id="gt-root-field">
                <label class="field-label" for="gt-root" data-tip="Root note (R) of the chord highlighted in rust-red.">Root</label>
                <select id="gt-root">${rootOptions}</select>
              </div>
              <div class="field" id="gt-triad-field">
                <label class="field-label" for="gt-triad" data-tip="Core triad or suspended quality highlighted in terracotta/amber.">Triad</label>
                <select id="gt-triad">
                  <option value="major">Major (1, 3, 5)</option>
                  <option value="minor">Minor (1, b3, 5)</option>
                  <option value="dim">Diminished (1, b3, b5)</option>
                  <option value="aug">Augmented (1, 3, #5)</option>
                  <option value="sus2">Sus2 (1, 2, 5)</option>
                  <option value="sus4">Sus4 (1, 4, 5)</option>
                </select>
              </div>
              <div class="field" id="gt-ext7-field">
                <label class="field-label" for="gt-ext7" data-tip="Optional 6th or 7th chord extension highlighted in sage.">6th / 7th</label>
                <select id="gt-ext7">
                  <option value="none">No 6th / 7th</option>
                  <option value="maj7">Major 7th (7)</option>
                  <option value="min7">Minor 7th (b7)</option>
                  <option value="dim7">Diminished 7th (bb7)</option>
                  <option value="maj6">Major 6th (6)</option>
                  <option value="min6">Minor 6th (b6)</option>
                </select>
              </div>
              <div class="field" id="gt-ext9-field">
                <label class="field-label" for="gt-ext9" data-tip="Optional 9th chord extension (9, b9, or #9) highlighted in sage.">9th</label>
                <select id="gt-ext9">
                  <option value="none">No 9th</option>
                  <option value="maj9">Major 9th (9)</option>
                  <option value="min9">Minor 9th (b9)</option>
                  <option value="aug9">Augmented 9th (#9)</option>
                </select>
              </div>

              <div class="field hidden" id="gt-scale-root-field">
                <label class="field-label" for="gt-scale-root" data-tip="Tonic / key center (1) of the scale highlighted in rust-red.">Key</label>
                <select id="gt-scale-root">${rootOptions}</select>
              </div>
              <div class="field hidden" id="gt-scale-type-field">
                <label class="field-label" for="gt-scale-type" data-tip="Select a diatonic mode, harmonic minor, pentatonic, or blues scale to display on the fretboard and keyboard.">Scale</label>
                <select id="gt-scale-type">${visualizerScaleOptions}</select>
              </div>

              <div class="field" id="gt-strings-field">
                <label class="field-label" for="gt-strings" data-tip="Choose full 6-string guitar, 4-string bass (E-A-D-G, top 4 thickest strings), or 3-string guitar voicing sets.">String Set</label>
                <select id="gt-strings">
                  <option value="all">Guitar — All 6 (E-A-D-G-B-e)</option>
                  <option value="bass4">Bass — 4-String (E-A-D-G)</option>
                  <option value="top3">Guitar — High 3 (G-B-e)</option>
                  <option value="mid3">Guitar — Middle 3 (D-G-B)</option>
                  <option value="bot3">Guitar — Low 3 (E-A-D)</option>
                </select>
              </div>
              <div class="field" id="gt-kb-voicing-field">
                <label class="field-label" for="gt-kb-voicing" data-tip="Show all chord tones across 3 octaves, or isolate a playable piano inversion or LH+RH spread voicing.">Piano Voicing</label>
                <select id="gt-kb-voicing">
                  <option value="lhrh">LH Root + RH Voicing</option>
                  <option value="root">Root Position</option>
                  <option value="inv1">1st Inversion (3rd Bass)</option>
                  <option value="inv2">2nd Inversion (5th Bass)</option>
                  <option value="inv3">3rd Inversion (7th Bass)</option>
                  <option value="all">All Chord Tones (Full Range)</option>
                </select>
              </div>
              <div class="field hidden" id="gt-scale-span-field">
                <label class="field-label" for="gt-scale-span" data-tip="Highlight a single playable 1-octave scale shape or all scale notes across all 3 octaves.">Piano Span</label>
                <select id="gt-scale-span">
                  <option value="one">1 Octave (Root – 8va)</option>
                  <option value="all">All 3 Octaves (C3 – B5)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="gt-display" data-tip="Switch markers between interval/scale degrees and pitch names.">Display</label>
                <select id="gt-display">
                  <option value="intervals">Intervals / Degrees</option>
                  <option value="notes">Note Names</option>
                </select>
              </div>
            </div>

            <div id="gt-fretboard-section" class="gt-viz-block">
              <div class="gt-viz-subheader">
                <span class="gt-viz-title" id="gt-fret-title">Fretboard</span>
                <span class="gt-viz-meta" id="gt-fret-meta">Guitar Standard Tuning (E A D G B e) · Click any fret to audition</span>
              </div>
              <div class="gt-shape-bar" id="gt-shape-bar" aria-label="Playable Fretboard Chord Groupings"></div>
              <div class="fret-numbers" id="gt-fret-numbers"></div>
              <div class="fretboard-layout" id="gt-fretboard-layout">
                <div class="string-labels" id="gt-string-labels"></div>
                <div class="fretboard-wrapper">
                  <div class="fret-markers" id="gt-fret-markers"></div>
                  <div class="fretboard" id="gt-fretboard"></div>
                </div>
              </div>
            </div>

            <div id="gt-keyboard-section" class="gt-viz-block">
              <div class="gt-viz-subheader">
                <span class="gt-viz-title">Piano / Keyboard</span>
                <span class="gt-viz-meta" id="gt-kb-meta">3 Octaves (C3 – B5) · Click any key to audition</span>
              </div>
              <div class="kb-keyboard-scroll">
                <div class="kb-keyboard" id="gt-keyboard">
                  <div class="kb-whites" id="gt-kb-whites"></div>
                  <div class="kb-blacks" id="gt-kb-blacks"></div>
                </div>
              </div>
            </div>

            <div class="gt-footer-bar">
              <div class="gt-legend" id="gt-legend">
                <div class="gt-legend-item"><span class="gt-swatch" style="background:var(--st-rust);"></span> <span id="gt-leg-1">Root</span></div>
                <div class="gt-legend-item"><span class="gt-swatch" style="background:var(--st-terracotta);"></span> <span id="gt-leg-2">Triad Tones (3, 5)</span></div>
                <div class="gt-legend-item"><span class="gt-swatch" style="background:var(--st-sage);"></span> <span id="gt-leg-3">Extensions (6, 7, 9)</span></div>
              </div>
              <button type="button" class="btn btn-primary gt-play-btn" id="gt-play-chord" data-tip="Audition the active chord or scale using the built-in synth.">Play Chord</button>
            </div>
          </div>
        </div>
      </div>

      <div id="gt-panel-calculator" class="hidden">
        <div class="section">
          <div class="section-bar">
            <h3 class="section-heading">Diatonic Scale &amp; Chord Calculator</h3>
            <span class="section-meta">Enharmonic Spelling</span>
          </div>
          <div class="section-body">
            <div class="field" style="max-width: 280px;">
              <label class="field-label" for="gt-calc-mode">Mode</label>
              <select id="gt-calc-mode">
                <option value="scaleToChords">Scale -&gt; Show Chords</option>
                <option value="notesToScale">Notes -&gt; Find Scale</option>
                <option value="chordsToScale">Chords -&gt; Find Scale</option>
              </select>
            </div>

            <div id="gt-view-scale">
              <div class="gt-calc-scale-bar">
                <div class="field">
                  <label class="field-label" for="gt-calc-root">Key</label>
                  <select id="gt-calc-root">${calcRootOptions}</select>
                </div>
                <div class="field">
                  <label class="field-label" for="gt-calc-scale">Scale</label>
                  <select id="gt-calc-scale">${diatonicScaleOptions}</select>
                </div>
                <button type="button" class="btn gt-show-scale-btn" id="gt-calc-show-scale" data-tip="Open the selected Key and Scale on the Scales fretboard &amp; keyboard tab.">Show Scale</button>
              </div>
              <div class="gt-result" id="gt-scale-result"></div>
            </div>

            <div id="gt-view-notes" class="hidden">
              <div class="field-hint">Select pitch classes to find matching scales:</div>
              <div class="gt-note-grid" id="gt-note-buttons"></div>
              <button type="button" class="btn" id="gt-clear-notes">Clear Notes</button>
              <div class="gt-result" id="gt-notes-result">Select notes to see results...</div>
            </div>

            <div id="gt-view-chords" class="hidden">
              <div class="field-hint" style="margin-bottom: 10px;">Select up to 3 diatonic chords (triads, 7ths, and/or 9ths) to find matching scales:</div>
              <div class="gt-chord-row gt-chord-row-header">
                <span></span>
                <span class="field-label">Root</span>
                <span class="field-label">Triad</span>
                <span class="field-label">6th / 7th (Opt.)</span>
                <span class="field-label">9th (Optional)</span>
              </div>
              ${chordRowHtml(1)}
              ${chordRowHtml(2)}
              ${chordRowHtml(3)}
              <button type="button" class="btn" id="gt-clear-chords" style="margin-top: 6px;">Clear Chords</button>
              <div class="gt-result" id="gt-chords-result">Select at least one chord to see results...</div>
            </div>
          </div>
        </div>
      </div>
    `;

    // ── Build Fretboard DOM ──────────────────────────────────────────────
    const fretNums = container.querySelector("#gt-fret-numbers");
    const markersEl = container.querySelector("#gt-fret-markers");
    const labelsEl = container.querySelector("#gt-string-labels");
    const boardEl = container.querySelector("#gt-fretboard");
    const fretLayoutEl = container.querySelector("#gt-fretboard-layout");

    for (let f = 0; f <= FRETS; f++) {
      const num = document.createElement("div");
      num.className = "fret-num";
      num.textContent = f === 0 ? "0" : String(f);
      fretNums.appendChild(num);

      const col = document.createElement("div");
      col.className = "fret-marker-col";
      if (MARKED_FRETS.includes(f)) {
        const dot = document.createElement("div");
        dot.className = "inlay-dot";
        col.appendChild(dot);
      } else if (f === 12) {
        const dd = document.createElement("div");
        dd.className = "double-dot";
        const d1 = document.createElement("div");
        d1.className = "inlay-dot";
        const d2 = document.createElement("div");
        d2.className = "inlay-dot";
        dd.appendChild(d1);
        dd.appendChild(d2);
        col.appendChild(dd);
      }
      markersEl.appendChild(col);
    }

    for (let s = 0; s < 6; s++) {
      const lbl = document.createElement("div");
      lbl.className = "string-label";
      lbl.id = `gt-str-lbl-${s}`;
      lbl.textContent = STRING_NAMES[s];
      labelsEl.appendChild(lbl);

      const row = document.createElement("div");
      row.className = "string-row";
      row.id = `gt-str-${s}`;
      for (let f = 0; f <= FRETS; f++) {
        const fret = document.createElement("div");
        fret.className = "fret";
        fret.dataset.string = String(s);
        fret.dataset.fret = String(f);
        fret.addEventListener("click", () => {
          const isBass = container.querySelector("#gt-strings").value === "bass4";
          const openMidi = isBass ? BASS_OPEN_MIDI[s] : GUITAR_OPEN_MIDI[s];
          if (openMidi !== null) {
            emitNote(openMidi + f, { isBass, duration: isBass ? 1.45 : 1.15, gain: isBass ? 0.24 : 0.16 });
          }
        });
        const mk = document.createElement("div");
        mk.className = "note-marker";
        mk.id = `gt-mk-${s}-${f}`;
        fret.appendChild(mk);
        row.appendChild(fret);
      }
      boardEl.appendChild(row);
    }

    // ── Build 3-Octave Piano Keyboard DOM (C3..B5) ───────────────────────
    const kbWhitesEl = container.querySelector("#gt-kb-whites");
    const kbBlacksEl = container.querySelector("#gt-kb-blacks");
    const kbKeyElements = new Map();

    // Count total white keys first so black keys align on exact seams
    const whiteMidiList = [];
    for (let m = KB_START_MIDI; m <= KB_END_MIDI; m++) {
      if (!IS_BLACK_PC[m % 12]) whiteMidiList.push(m);
    }
    const totalWhites = whiteMidiList.length; // 21

    let whitesSeen = 0;
    for (let m = KB_START_MIDI; m <= KB_END_MIDI; m++) {
      const pc = m % 12;
      const octave = Math.floor(m / 12) - 1;
      const isBlack = IS_BLACK_PC[pc];

      const keyEl = document.createElement("button");
      keyEl.type = "button";
      keyEl.className = isBlack ? "kb-key kb-black" : "kb-key kb-white";
      keyEl.dataset.midi = String(m);
      keyEl.title = `${NOTE_NAMES[pc]}${octave}`;

      const marker = document.createElement("span");
      marker.className = "kb-marker";
      keyEl.appendChild(marker);

      if (!isBlack && pc === 0) {
        const octTag = document.createElement("span");
        octTag.className = "kb-octave-tag";
        octTag.textContent = `C${octave}`;
        keyEl.appendChild(octTag);
      }

      keyEl.addEventListener("click", () => {
        emitNote(m, { duration: 1.25, gain: 0.17 });
        keyEl.classList.add("kb-pressed");
        setTimeout(() => keyEl.classList.remove("kb-pressed"), 180);
      });

      if (isBlack) {
        // Sit on the exact seam after the preceding white key
        const seamPct = (whitesSeen / totalWhites) * 100;
        const blackWidthPct = (100 / totalWhites) * 0.62;
        keyEl.style.left = `${seamPct}%`;
        keyEl.style.width = `${blackWidthPct}%`;
        kbBlacksEl.appendChild(keyEl);
      } else {
        kbWhitesEl.appendChild(keyEl);
        whitesSeen++;
      }

      kbKeyElements.set(m, { keyEl, marker });
    }

    function updateVisualizers() {
      const isScaleMode = activeSubtab === "scales";
      const stringFilter = container.querySelector("#gt-strings").value;
      const displayMode = container.querySelector("#gt-display").value;

      // ── Configure fretboard layout (Guitar 6 vs Bass 4 vs 3-string sets) ──
      const isBass4 = stringFilter === "bass4";
      fretLayoutEl.classList.toggle("bass-mode", isBass4);

      const fretTitleEl = container.querySelector("#gt-fret-title");
      const fretMetaEl = container.querySelector("#gt-fret-meta");
      if (isBass4) {
        fretTitleEl.textContent = "4-String Bass Fretboard";
        fretMetaEl.textContent = "Bass Standard Tuning (E A D G) · Click any fret to audition";
      } else {
        fretTitleEl.textContent = "Guitar Fretboard";
        fretMetaEl.textContent = "Guitar Standard Tuning (E A D G B e) · Click any fret to audition";
      }

      let visibleStrings = [0, 1, 2, 3, 4, 5];
      if (isBass4) visibleStrings = [2, 3, 4, 5];
      else if (stringFilter === "top3") visibleStrings = [0, 1, 2];
      else if (stringFilter === "mid3") visibleStrings = [1, 2, 3];
      else if (stringFilter === "bot3") visibleStrings = [3, 4, 5];

      let activeRoot = 0;
      let activeIntervals = new Set();
      let kbNotes = [];
      let kbMetaNote = "";
      let getRoleForInterval = () => "extension";
      let getLabelForNote = () => "";
      let activeShape = null;

      const shapeBarEl = container.querySelector("#gt-shape-bar");

      if (isScaleMode) {
        shapeBarEl.classList.add("hidden");
        currentFretShapes = [];
        selectedShapeIdx = -1;

        activeRoot = parseInt(container.querySelector("#gt-scale-root").value, 10);
        const scaleKey = container.querySelector("#gt-scale-type").value;
        const scaleSpan = container.querySelector("#gt-scale-span").value;
        const spec = getVisualizerScaleSpec(scaleKey);
        const { rootName, spelled, map } = getScaleToneNoteMap(activeRoot, scaleKey);

        activeIntervals = new Set(spec.intervals);
        container.querySelector("#gt-viz-heading").textContent = "Scale Visualizer";
        container.querySelector("#gt-chord-summary").textContent = `${rootName} ${spec.label} — ${spelled.join(", ")}`;

        const tonicTriadIntervals = new Set([3, 4, scaleKey === "locrian" ? 6 : 7]);
        getRoleForInterval = (iv) => {
          if (iv === 0) return "root";
          if (tonicTriadIntervals.has(iv)) return "chord";
          return "extension";
        };
        getLabelForNote = (pc, iv) =>
          displayMode === "notes" ? map.get(pc) || NOTE_NAMES[pc] : getScaleDegreeLabel(iv, scaleKey);

        const kbRes = computeKeyboardScaleNotes(activeRoot, scaleKey, scaleSpan);
        kbNotes = kbRes.notes;
        kbMetaNote = kbRes.metaNote;
      } else {
        activeRoot = parseInt(container.querySelector("#gt-root").value, 10);
        const triad = container.querySelector("#gt-triad").value;
        const ext7 = container.querySelector("#gt-ext7").value;
        const ext9 = container.querySelector("#gt-ext9").value;
        const kbVoicing = container.querySelector("#gt-kb-voicing").value;

        const triadArr = TRIAD_FORMULAS[triad];
        const triadSet = new Set(triadArr);
        const extSet = new Set([...EXT7_FORMULAS[ext7], ...EXT9_FORMULAS[ext9]]);
        activeIntervals = new Set([...triadSet, ...extSet]);

        const notePalette = FLAT_ROOTS.has(activeRoot) ? FLAT_NOTE_NAMES : NOTE_NAMES;
        const orderedIntervals = [...triadArr, ...EXT7_FORMULAS[ext7], ...EXT9_FORMULAS[ext9]];
        const uniquePcs = [];
        orderedIntervals.forEach((iv) => {
          const pc = (activeRoot + iv) % 12;
          if (!uniquePcs.includes(pc)) uniquePcs.push(pc);
        });
        const chordName = formatChordLabel(activeRoot, triad, ext7, ext9);
        const chordToneNames = uniquePcs.map((pc) => notePalette[pc]).join(", ");
        container.querySelector("#gt-viz-heading").textContent = "Chord & Extension Voicing";
        container.querySelector("#gt-chord-summary").textContent = `${chordName} — ${chordToneNames}`;

        getRoleForInterval = (iv) => {
          if (iv === 0) return "root";
          if (triadSet.has(iv)) return "chord";
          return "extension";
        };
        getLabelForNote = (pc, iv) =>
          displayMode === "notes" ? notePalette[pc] : getIntervalName(iv, triadSet, extSet, ext7);

        const kbRes = computeKeyboardVoicing(activeRoot, triad, ext7, ext9, kbVoicing);
        kbNotes = kbRes.notes;
        kbMetaNote = kbRes.metaNote;

        // Build playable fretboard grouping pills
        currentFretShapes = generatePlayableFretShapes(activeRoot, triad, ext7, ext9, stringFilter);
        if (selectedShapeIdx >= currentFretShapes.length) {
          selectedShapeIdx = -1;
        }
        activeShape = selectedShapeIdx >= 0 ? currentFretShapes[selectedShapeIdx] : null;
        renderShapeBar();
      }

      // ── 1. Paint Fretboard ─────────────────────────────────────────────
      for (let s = 0; s < 6; s++) {
        const rowEl = container.querySelector(`#gt-str-${s}`);
        const lblEl = container.querySelector(`#gt-str-lbl-${s}`);
        const vis = visibleStrings.includes(s);
        const isMutedInShape = Boolean(activeShape && vis && !activeShape.frets.has(s));

        if (isBass4 && s < 2) {
          rowEl.classList.add("hidden");
          lblEl.classList.add("hidden");
        } else {
          rowEl.classList.remove("hidden");
          lblEl.classList.remove("hidden");
          rowEl.style.opacity = !vis ? "0.2" : isMutedInShape ? "0.35" : "1";
          lblEl.style.opacity = !vis ? "0.2" : isMutedInShape ? "0.45" : "1";
        }

        lblEl.textContent = isMutedInShape ? "×" : STRING_NAMES[s];
        lblEl.classList.toggle("muted-string", isMutedInShape);

        for (let f = 0; f <= FRETS; f++) {
          const mk = container.querySelector(`#gt-mk-${s}-${f}`);
          const fretCell = mk.parentElement;
          mk.className = "note-marker";
          mk.textContent = "";

          const inShapeWindow =
            Boolean(activeShape) &&
            vis &&
            !isMutedInShape &&
            f >= activeShape.minFret &&
            f <= activeShape.maxFret &&
            (f > 0 || activeShape.hasOpen);
          fretCell.classList.toggle("fret-in-window", inShapeWindow);

          if (!vis || isMutedInShape) continue;

          if (activeShape) {
            if (activeShape.frets.get(s) !== f) continue;
          }

          const noteVal = (STRING_TUNINGS[s] + f) % 12;
          const interval = (noteVal - activeRoot + 12) % 12;
          if (!activeIntervals.has(interval)) continue;

          const label = getLabelForNote(noteVal, interval);
          const roleClass = getRoleForInterval(interval);
          mk.textContent = label;
          mk.classList.add("active", roleClass);
          if (label.length > 3) mk.classList.add("long-label");
        }
      }

      if (activeShape) {
        const tuningTag = isBass4 ? "Bass (E A D G)" : "Guitar (E A D G B e)";
        fretMetaEl.textContent = `${tuningTag} · Showing playable shape: ${activeShape.label} (× = muted string)`;
      }

      // ── 2. Paint Piano Keyboard ────────────────────────────────────────
      const kbNoteSet = new Set(kbNotes);
      container.querySelector("#gt-kb-meta").textContent = `${kbMetaNote} · Click any key to audition`;

      kbKeyElements.forEach(({ keyEl, marker }, midi) => {
        keyEl.classList.remove("active", "root", "chord", "extension");
        marker.className = "kb-marker";
        marker.textContent = "";

        if (!kbNoteSet.has(midi)) return;

        const pc = midi % 12;
        const interval = (pc - activeRoot + 12) % 12;
        const label = getLabelForNote(pc, interval);
        const roleClass = getRoleForInterval(interval);

        keyEl.classList.add("active", roleClass);
        marker.textContent = label;
        marker.classList.add("active", roleClass);
        if (label.length > 3) marker.classList.add("long-label");
      });
    }

    function renderShapeBar() {
      const shapeBarEl = container.querySelector("#gt-shape-bar");
      shapeBarEl.classList.remove("hidden");
      shapeBarEl.innerHTML = "";

      const lbl = document.createElement("span");
      lbl.className = "gt-shape-bar-label";
      lbl.textContent = "Playable Groupings:";
      shapeBarEl.appendChild(lbl);

      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = selectedShapeIdx === -1 ? "gt-shape-pill active" : "gt-shape-pill";
      allBtn.textContent = "All Neck";
      allBtn.title = "Show all chord tones across frets 0–15";
      allBtn.addEventListener("click", () => {
        selectedShapeIdx = -1;
        updateVisualizers();
      });
      shapeBarEl.appendChild(allBtn);

      if (currentFretShapes.length === 0) {
        const noneEl = document.createElement("span");
        noneEl.className = "gt-shape-empty";
        noneEl.textContent = "No 4-fret hand shape for this string set — showing full neck";
        shapeBarEl.appendChild(noneEl);
        return;
      }

      currentFretShapes.forEach((shape, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = selectedShapeIdx === idx ? "gt-shape-pill active" : "gt-shape-pill";
        btn.textContent = shape.label;
        btn.title = `Isolate playable shape (${shape.label}) and audition`;
        btn.addEventListener("click", () => {
          selectedShapeIdx = selectedShapeIdx === idx ? -1 : idx;
          updateVisualizers();
          if (selectedShapeIdx === idx && shape.midiNotes.length) {
            emitChord(shape.midiNotes);
          }
        });
        shapeBarEl.appendChild(btn);
      });
    }

    function setActiveSubtab(which) {
      activeSubtab = which;

      container.querySelectorAll(".gt-subtab").forEach((b) => {
        b.classList.toggle("active", b.dataset.subtab === which);
      });

      const isCalc = which === "calculator";
      const isScale = which === "scales";

      container.querySelector("#gt-panel-voicing").classList.toggle("hidden", isCalc);
      container.querySelector("#gt-panel-calculator").classList.toggle("hidden", !isCalc);

      if (!isCalc) {
        ["#gt-root-field", "#gt-triad-field", "#gt-ext7-field", "#gt-ext9-field", "#gt-kb-voicing-field"].forEach((id) => {
          container.querySelector(id).classList.toggle("hidden", isScale);
        });
        ["#gt-scale-root-field", "#gt-scale-type-field", "#gt-scale-span-field"].forEach((id) => {
          container.querySelector(id).classList.toggle("hidden", !isScale);
        });

        container.querySelector("#gt-leg-1").textContent = isScale ? "Root (1)" : "Root";
        container.querySelector("#gt-leg-2").textContent = isScale ? "Tonic Triad (3, 5)" : "Triad Tones (3, 5)";
        container.querySelector("#gt-leg-3").textContent = isScale ? "Scale Tones" : "Extensions (6, 7, 9)";
        container.querySelector("#gt-play-chord").textContent = isScale ? "Play Scale" : "Play Chord";
        updateVisualizers();
      }
    }

    function loadChordIntoVisualizer(rootPc, triadKey, ext7Key = "none", ext9Key = "none") {
      container.querySelector("#gt-root").value = String(rootPc);
      container.querySelector("#gt-triad").value = triadKey;
      container.querySelector("#gt-ext7").value = ext7Key;
      container.querySelector("#gt-ext9").value = ext9Key;
      selectedShapeIdx = -1;
      setActiveSubtab("chords");
    }

    function loadScaleIntoVisualizer(rootPc, scaleKey) {
      container.querySelector("#gt-scale-root").value = String(rootPc);
      container.querySelector("#gt-scale-type").value = scaleKey;
      setActiveSubtab("scales");
    }

    function runScaleCalc() {
      const rootSel = container.querySelector("#gt-calc-root");
      const scaleSel = container.querySelector("#gt-calc-scale");
      const rootLabel = rootSel.options[rootSel.selectedIndex].text;
      const scaleData = SCALES[scaleSel.value];

      const scaleNotes = spellScaleNotes(rootLabel, scaleData.intervals);
      const numerals = ["I", "II", "III", "IV", "V", "VI", "VII"];

      // Launchkey MK3 Scale Chord Mode: 8 pads across (1..7 + octave Root on pad 8)
      // 4 rows down: Triads (Blue), 7ths (Deep Blue), 9ths (Purple), 6/9ths (Pink)
      const padDegrees = [0, 1, 2, 3, 4, 5, 6, 0];
      const launchkeyRows = [
        { id: "triads", name: "Triads", formula: "1 · 3 · 5", colorClass: "lk-row-triads" },
        { id: "sevenths", name: "7ths", formula: "1 · 3 · 5 · 7", colorClass: "lk-row-7ths" },
        { id: "ninths", name: "9ths", formula: "1 · 3 · 5 · 7 · 9", colorClass: "lk-row-9ths" },
        { id: "sixNines", name: "6/9ths", formula: "1 · 3 · 5 · 6 · 9", colorClass: "lk-row-69ths" },
      ];

      const target = container.querySelector("#gt-scale-result");
      target.innerHTML = "";

      const headerBar = document.createElement("div");
      headerBar.className = "lk-header-bar";
      const h3 = document.createElement("h3");
      h3.textContent = `${rootLabel} ${scaleSel.options[scaleSel.selectedIndex].text}`;
      headerBar.appendChild(h3);

      const hint = document.createElement("span");
      hint.className = "lk-header-hint";
      hint.textContent = "Click any pad to audition · Click View for chord voicing";
      headerBar.appendChild(hint);
      target.appendChild(headerBar);

      const notesP = document.createElement("p");
      notesP.className = "lk-scale-notes";
      notesP.textContent = `Scale Notes: ${scaleNotes.join("  ·  ")}`;
      target.appendChild(notesP);

      const scrollWrap = document.createElement("div");
      scrollWrap.className = "lk-table-scroll";

      const tbl = document.createElement("table");
      tbl.className = "lk-pad-table";

      // Column headers: Row Bank + 8 Pads horizontally
      const thead = document.createElement("thead");
      const headRow = document.createElement("tr");
      const cornerTh = document.createElement("th");
      cornerTh.className = "lk-bank-th";
      cornerTh.textContent = "Row / Bank";
      headRow.appendChild(cornerTh);

      padDegrees.forEach((deg, padIdx) => {
        const degChord = getDiatonicDegreeChord(scaleData.intervals, deg);
        const degNumeral = formatRomanNumeral(numerals[deg], degChord.triad, "none", "none");
        const isRootPad = padIdx === 0 || padIdx === 7;
        const th = document.createElement("th");
        th.className = isRootPad ? "lk-pad-th lk-root-col" : "lk-pad-th";
        const padTag = document.createElement("div");
        padTag.className = "lk-pad-num";
        padTag.textContent = `PAD ${padIdx + 1}`;
        const degTag = document.createElement("div");
        degTag.className = "lk-pad-deg";
        degTag.textContent = padIdx === 7 ? `${degNumeral} (8va)` : `${degNumeral} · ${scaleNotes[deg]}`;
        th.appendChild(padTag);
        th.appendChild(degTag);
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      tbl.appendChild(thead);

      const tbody = document.createElement("tbody");

      launchkeyRows.forEach((rowDef) => {
        const tr = document.createElement("tr");
        tr.className = `lk-row ${rowDef.colorClass}`;

        const labelTd = document.createElement("th");
        labelTd.className = "lk-row-label";
        const rName = document.createElement("div");
        rName.className = "lk-row-name";
        rName.textContent = rowDef.name;
        const rSub = document.createElement("div");
        rSub.className = "lk-row-formula";
        rSub.textContent = rowDef.formula;
        labelTd.appendChild(rName);
        labelTd.appendChild(rSub);
        tr.appendChild(labelTd);

        padDegrees.forEach((deg, padIdx) => {
          const chordRoot = scaleNotes[deg];
          const degChord = getDiatonicDegreeChord(scaleData.intervals, deg);
          const isRootPad = padIdx === 0 || padIdx === 7;
          const isOctaveUp = padIdx === 7;

          let ext7Key = "none";
          let ext9Key = "none";
          const tones = [
            scaleNotes[deg],
            scaleNotes[(deg + 2) % 7],
            scaleNotes[(deg + 4) % 7],
          ];

          if (rowDef.id === "sevenths") {
            ext7Key = degChord.ext7;
            tones.push(scaleNotes[(deg + 6) % 7]);
          } else if (rowDef.id === "ninths") {
            ext7Key = degChord.ext7;
            ext9Key = degChord.ext9;
            tones.push(scaleNotes[(deg + 6) % 7], scaleNotes[(deg + 1) % 7]);
          } else if (rowDef.id === "sixNines") {
            ext7Key = degChord.ext6;
            ext9Key = degChord.ext9;
            tones.push(scaleNotes[(deg + 5) % 7], scaleNotes[(deg + 1) % 7]);
          }

          const chordDisplay = formatChordSymbolFromName(chordRoot, degChord.triad, ext7Key, ext9Key);
          const numeral = formatRomanNumeral(numerals[deg], degChord.triad, ext7Key, ext9Key);
          const rootPc = noteNameToPc(chordRoot);

          const td = document.createElement("td");
          td.className = "lk-pad-cell";

          const pad = document.createElement("div");
          pad.className = isRootPad ? "lk-pad lk-pad-root" : "lk-pad";
          pad.setAttribute("role", "button");
          pad.setAttribute("tabindex", "0");
          pad.title = `Pad ${padIdx + 1}: ${chordDisplay} (${tones.join(", ")}) — Click to play`;

          const symEl = document.createElement("div");
          symEl.className = "lk-chord-sym";
          symEl.textContent = chordDisplay;

          const numEl = document.createElement("div");
          numEl.className = "lk-chord-num";
          numEl.textContent = isOctaveUp ? `${numeral} 8va` : numeral;

          const tonesEl = document.createElement("div");
          tonesEl.className = "lk-chord-tones";
          tonesEl.textContent = tones.join(" ");

          const viewBtn = document.createElement("button");
          viewBtn.type = "button";
          viewBtn.className = "lk-view-btn";
          viewBtn.textContent = "View";
          viewBtn.title = `Load ${chordDisplay} onto Fretboard & Keyboard`;
          viewBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            loadChordIntoVisualizer(rootPc, degChord.triad, ext7Key, ext9Key);
          });

          const triggerPad = () => {
            const { notes } = computeKeyboardVoicing(rootPc, degChord.triad, ext7Key, ext9Key, "root");
            const voiced = isOctaveUp ? notes.map((m) => m + 12) : notes;
            emitChord(voiced);
            pad.classList.add("lk-pad-hit");
            setTimeout(() => pad.classList.remove("lk-pad-hit"), 260);
          };

          pad.addEventListener("click", triggerPad);
          pad.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              triggerPad();
            }
          });

          pad.appendChild(symEl);
          pad.appendChild(numEl);
          pad.appendChild(tonesEl);
          pad.appendChild(viewBtn);
          td.appendChild(pad);
          tr.appendChild(td);
        });

        tbody.appendChild(tr);
      });

      tbl.appendChild(tbody);
      scrollWrap.appendChild(tbl);
      target.appendChild(scrollWrap);

      const footnote = document.createElement("div");
      footnote.className = "lk-footnote";
      footnote.textContent = "4×8 pad layout matches Novation Launchkey MK3 Scale Chord mode.";
      target.appendChild(footnote);
    }

    function renderScaleMatches(matches, targetEl, prefixText) {
      targetEl.innerHTML = "";
      if (prefixText) {
        const p = document.createElement("p");
        p.style.margin = "0 0 8px";
        p.textContent = prefixText;
        targetEl.appendChild(p);
      }
      const hdr = document.createElement("h3");
      hdr.textContent = `Matching Scales (${matches.length})`;
      targetEl.appendChild(hdr);

      if (matches.length === 0) {
        const empty = document.createElement("div");
        empty.style.color = "var(--st-text-dim)";
        empty.textContent = "No standard scales match this exact combination.";
        targetEl.appendChild(empty);
        return;
      }

      const grouped = new Map();
      matches.forEach((m) => {
        const r = m.split(" ")[0];
        if (!grouped.has(r)) grouped.set(r, []);
        grouped.get(r).push(m);
      });

      grouped.forEach((list, r) => {
        const row = document.createElement("div");
        row.className = "gt-scale-group";
        const keySpan = document.createElement("span");
        keySpan.className = "gt-scale-root";
        keySpan.textContent = r;
        row.appendChild(keySpan);
        row.appendChild(document.createTextNode(list.join("  |  ")));
        targetEl.appendChild(row);
      });
    }

    function findScalesFromNotes() {
      const target = container.querySelector("#gt-notes-result");
      if (selectedNotes.size === 0) {
        target.textContent = "Select notes to see results...";
        return;
      }
      const matches = [];
      for (let root = 0; root < 12; root++) {
        for (const [scaleName, scaleData] of Object.entries(SCALES)) {
          const noteSet = new Set(scaleData.intervals.map((i) => (root + i) % 12));
          let ok = true;
          for (const sel of selectedNotes) {
            if (!noteSet.has(sel)) {
              ok = false;
              break;
            }
          }
          if (ok) {
            const nice = scaleName.replace(/([A-Z])/g, " $1").replace(/^./, (c) => c.toUpperCase());
            const dispRoot = bestRootNameForScale(root, scaleData.intervals);
            matches.push(`${dispRoot} ${nice}`);
          }
        }
      }
      renderScaleMatches(matches, target, "");
    }

    function findScalesFromChords() {
      const target = container.querySelector("#gt-chords-result");
      const activeNotes = new Set();
      const chosen = [];
      for (let i = 1; i <= 3; i++) {
        const r = parseInt(container.querySelector(`#gt-c${i}-root`).value, 10);
        const t = container.querySelector(`#gt-c${i}-type`).value;
        const e7 = container.querySelector(`#gt-c${i}-ext7`).value;
        const e9 = container.querySelector(`#gt-c${i}-ext9`).value;
        if (r !== -1) {
          chosen.push({ root: r, triad: t, ext7: e7, ext9: e9 });
          TRIAD_FORMULAS[t].forEach((iv) => activeNotes.add((r + iv) % 12));
          EXT7_FORMULAS[e7].forEach((iv) => activeNotes.add((r + iv) % 12));
          EXT9_FORMULAS[e9].forEach((iv) => activeNotes.add((r + iv) % 12));
        }
      }
      if (chosen.length === 0) {
        target.textContent = "Select at least one chord to see results...";
        return;
      }
      const matches = [];
      for (let root = 0; root < 12; root++) {
        for (const [scaleName, scaleData] of Object.entries(SCALES)) {
          const diatonic = scaleData.intervals.map((iv, deg) => {
            const degChord = getDiatonicDegreeChord(scaleData.intervals, deg);
            return {
              root: (root + iv) % 12,
              triad: degChord.triad,
              ext6: degChord.ext6,
              ext7: degChord.ext7,
              ext9: degChord.ext9,
            };
          });
          const ok = chosen.every((sc) =>
            diatonic.some(
              (dc) =>
                dc.root === sc.root &&
                dc.triad === sc.triad &&
                (sc.ext7 === "none" ||
                  (sc.ext7 === "maj6" || sc.ext7 === "min6" ? dc.ext6 === sc.ext7 : dc.ext7 === sc.ext7)) &&
                (sc.ext9 === "none" || dc.ext9 === sc.ext9)
            )
          );
          if (ok) {
            const nice = scaleName.replace(/([A-Z])/g, " $1").replace(/^./, (c) => c.toUpperCase());
            const dispRoot = bestRootNameForScale(root, scaleData.intervals);
            matches.push(`${dispRoot} ${nice}`);
          }
        }
      }
      const chordLabels = chosen.map((c) => formatChordLabel(c.root, c.triad, c.ext7, c.ext9)).join(", ");
      const combined = Array.from(activeNotes).map((n) => NOTE_NAMES[n]).join(", ");
      renderScaleMatches(matches, target, `Chords: ${chordLabels}  ·  Combined Notes: ${combined}`);
    }

    // ── Event Wiring ─────────────────────────────────────────────────────
    container.querySelectorAll(".gt-subtab").forEach((btn) => {
      btn.addEventListener("click", () => setActiveSubtab(btn.dataset.subtab));
    });

    ["#gt-root", "#gt-triad", "#gt-ext7", "#gt-ext9", "#gt-strings"].forEach((sel) => {
      container.querySelector(sel).addEventListener("change", () => {
        selectedShapeIdx = -1;
        updateVisualizers();
      });
    });

    ["#gt-scale-root", "#gt-scale-type", "#gt-scale-span", "#gt-kb-voicing", "#gt-display"].forEach((sel) => {
      container.querySelector(sel).addEventListener("change", updateVisualizers);
    });

    // ── Live MIDI Output Port Discovery & Controls ───────────────────────
    const audioModeEl = container.querySelector("#gt-audio-mode");
    const midiControlsEl = container.querySelector("#gt-midi-controls");
    const midiPortEl = container.querySelector("#gt-midi-port");
    const midiChEl = container.querySelector("#gt-midi-ch");
    const midiVelEl = container.querySelector("#gt-midi-vel");
    const midiStatusEl = container.querySelector("#gt-midi-status");

    function updateMidiStatusBadge() {
      if (!midiState.available) {
        midiStatusEl.textContent = "MIDI unavailable (Built-in Synth active)";
        midiStatusEl.className = "gt-midi-status gt-midi-status-dim";
        return;
      }
      const selectedPort = midiState.ports.find((p) => p.id === midiState.portId);
      const portLabel = selectedPort ? selectedPort.name : "Stellar Theory Studio";
      if (midiState.mode === "synth") {
        midiStatusEl.textContent = `MIDI Ready · ${midiState.ports.length} port${midiState.ports.length === 1 ? "" : "s"}`;
        midiStatusEl.className = "gt-midi-status gt-midi-status-dim";
      } else {
        midiStatusEl.textContent = `Live → ${portLabel} (Ch ${midiState.channel})`;
        midiStatusEl.className = "gt-midi-status gt-midi-status-live";
      }
    }

    async function refreshMidiPorts() {
      if (!ctx || typeof ctx.callApi !== "function") {
        midiState.available = false;
        updateMidiStatusBadge();
        return;
      }
      try {
        const res = await ctx.callApi("midi_out_list_ports");
        midiState.available = Boolean(res && res.available);
        midiState.ports = Array.isArray(res && res.ports) ? res.ports : [];
        if (res && res.hint) {
          midiPortEl.dataset.tip = res.hint;
        }
        midiPortEl.innerHTML = "";
        if (midiState.ports.length === 0) {
          const opt = document.createElement("option");
          opt.value = "";
          opt.textContent = res && res.error ? res.error : "No MIDI ports detected";
          midiPortEl.appendChild(opt);
        } else {
          midiState.ports.forEach((p) => {
            const opt = document.createElement("option");
            opt.value = p.id;
            opt.textContent = p.name;
            midiPortEl.appendChild(opt);
          });
          const hasSaved = midiState.ports.some((p) => p.id === midiState.portId);
          if (!hasSaved) midiState.portId = midiState.ports[0].id;
          midiPortEl.value = midiState.portId;
        }
        updateMidiStatusBadge();
      } catch (err) {
        midiState.available = false;
        midiStatusEl.textContent = "MIDI unavailable";
        midiStatusEl.className = "gt-midi-status gt-midi-status-dim";
      }
    }

    audioModeEl.addEventListener("change", () => {
      midiState.mode = audioModeEl.value;
      midiControlsEl.classList.toggle("hidden", midiState.mode === "synth");
      saveMidiPrefs();
      updateMidiStatusBadge();
      if (midiState.mode !== "synth" && midiState.ports.length === 0) {
        refreshMidiPorts();
      }
    });

    midiPortEl.addEventListener("change", () => {
      midiState.portId = midiPortEl.value;
      saveMidiPrefs();
      updateMidiStatusBadge();
    });

    midiChEl.addEventListener("change", () => {
      midiState.channel = Math.max(1, Math.min(16, parseInt(midiChEl.value, 10) || 1));
      saveMidiPrefs();
      updateMidiStatusBadge();
    });

    midiVelEl.addEventListener("change", () => {
      const v = Math.max(1, Math.min(127, parseInt(midiVelEl.value, 10) || 96));
      midiState.velocity = v;
      midiVelEl.value = String(v);
      saveMidiPrefs();
    });

    container.querySelector("#gt-midi-refresh").addEventListener("click", refreshMidiPorts);

    container.querySelector("#gt-midi-panic").addEventListener("click", () => {
      if (!ctx || typeof ctx.callApi !== "function") return;
      ctx.callApi("midi_out_panic", { port_id: midiState.portId, channel: 0 }).catch(() => {});
      const prevText = midiStatusEl.textContent;
      midiStatusEl.textContent = "All Notes Off sent";
      setTimeout(updateMidiStatusBadge, 1200);
    });

    container.querySelector("#gt-play-chord").addEventListener("click", () => {
      if (activeSubtab === "scales") {
        const root = parseInt(container.querySelector("#gt-scale-root").value, 10);
        const scaleKey = container.querySelector("#gt-scale-type").value;
        const { notes } = computeKeyboardScaleNotes(root, scaleKey, "one");
        emitScale(notes);
        return;
      }
      if (selectedShapeIdx >= 0 && currentFretShapes[selectedShapeIdx]) {
        emitChord(currentFretShapes[selectedShapeIdx].midiNotes);
        return;
      }
      const root = parseInt(container.querySelector("#gt-root").value, 10);
      const triad = container.querySelector("#gt-triad").value;
      const ext7 = container.querySelector("#gt-ext7").value;
      const ext9 = container.querySelector("#gt-ext9").value;
      const kbVoicing = container.querySelector("#gt-kb-voicing").value;
      const playMode = kbVoicing !== "all" ? kbVoicing : "lhrh";
      const { notes } = computeKeyboardVoicing(root, triad, ext7, ext9, playMode);
      emitChord(notes);
    });

    container.querySelector("#gt-calc-show-scale").addEventListener("click", () => {
      const rootPc = parseInt(container.querySelector("#gt-calc-root").value, 10);
      const scaleKey = container.querySelector("#gt-calc-scale").value;
      loadScaleIntoVisualizer(rootPc, scaleKey);
    });

    container.querySelector("#gt-calc-mode").addEventListener("change", (e) => {
      const m = e.target.value;
      container.querySelector("#gt-view-scale").classList.toggle("hidden", m !== "scaleToChords");
      container.querySelector("#gt-view-notes").classList.toggle("hidden", m !== "notesToScale");
      container.querySelector("#gt-view-chords").classList.toggle("hidden", m !== "chordsToScale");
      if (m === "scaleToChords") runScaleCalc();
    });
    container.querySelector("#gt-calc-root").addEventListener("change", runScaleCalc);
    container.querySelector("#gt-calc-scale").addEventListener("change", runScaleCalc);

    const noteBtnsEl = container.querySelector("#gt-note-buttons");
    NOTE_NAMES.forEach((name, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "gt-note-btn";
      btn.textContent = name;
      btn.addEventListener("click", () => {
        if (selectedNotes.has(idx)) {
          selectedNotes.delete(idx);
          btn.classList.remove("selected");
        } else {
          selectedNotes.add(idx);
          btn.classList.add("selected");
        }
        findScalesFromNotes();
      });
      noteBtnsEl.appendChild(btn);
    });

    container.querySelector("#gt-clear-notes").addEventListener("click", () => {
      selectedNotes.clear();
      noteBtnsEl.querySelectorAll(".gt-note-btn").forEach((b) => b.classList.remove("selected"));
      container.querySelector("#gt-notes-result").textContent = "Select notes to see results...";
    });

    for (let i = 1; i <= 3; i++) {
      container.querySelector(`#gt-c${i}-root`).addEventListener("change", findScalesFromChords);
      container.querySelector(`#gt-c${i}-type`).addEventListener("change", findScalesFromChords);
      container.querySelector(`#gt-c${i}-ext7`).addEventListener("change", findScalesFromChords);
      container.querySelector(`#gt-c${i}-ext9`).addEventListener("change", findScalesFromChords);
    }

    container.querySelector("#gt-clear-chords").addEventListener("click", () => {
      for (let i = 1; i <= 3; i++) {
        container.querySelector(`#gt-c${i}-root`).value = "-1";
        container.querySelector(`#gt-c${i}-type`).value = "major";
        container.querySelector(`#gt-c${i}-ext7`).value = "none";
        container.querySelector(`#gt-c${i}-ext9`).value = "none";
      }
      container.querySelector("#gt-chords-result").textContent = "Select at least one chord to see results...";
    });

    setActiveSubtab("calculator");
    updateVisualizers();
    runScaleCalc();
    refreshMidiPorts();
  }

  const moduleApi = { mount };
  window.StellarTools.TheoryVoicings = moduleApi;
  window.StellarTools.GuitarTools = moduleApi;
})();
