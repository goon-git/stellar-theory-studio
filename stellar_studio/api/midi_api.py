"""Thin lazy-loaded adapter wrapping midi_transcriber/midi_transcribe_engine.py."""

from __future__ import annotations

import os
import sys
from typing import Any

from stellar_common import JobContext, JobRunner, repo_root


def _load_midi_module():
    tool_dir = str(repo_root() / "midi_transcriber")
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import midi_transcribe_engine as mte  # type: ignore

    return mte


def list_midi_instruments() -> dict[str, Any]:
    """Return deduplicated instrument list and LilyPond discovery status."""
    mte = _load_midi_module()
    seen = set()
    items = []
    for key, inst in mte._INST_TABLE.items():
        if inst.display in seen:
            continue
        seen.add(inst.display)
        items.append({
            "key": key,
            "display": inst.display,
            "semitones_up": inst.semitones_up,
            "lily_trans": inst.lily_trans,
        })
    lily = mte.find_lilypond()
    return {"ok": True, "instruments": items, "lilypond_path": lily, "lilypond_ok": bool(lily)}


def start_midi_job(runner: JobRunner, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and generate LilyPond chord chart & lead sheet (+ optional PDF)."""
    midi_path = str(params.get("midi_path") or "").strip()
    out_dir = str(params.get("out_dir") or "").strip()
    title = str(params.get("title") or "").strip()
    composer = str(params.get("composer") or "").strip()
    instrument = str(params.get("instrument") or "c").strip()
    compile_pdf = bool(params.get("compile_pdf", True))
    keep_ly = bool(params.get("keep_ly", True))

    if not midi_path or not os.path.isfile(midi_path):
        raise ValueError("Select a valid MIDI (.mid) file.")
    if not out_dir:
        out_dir = os.path.dirname(os.path.abspath(midi_path))
    if not title:
        title = os.path.splitext(os.path.basename(midi_path))[0].replace("_", " ")

    abs_out = os.path.abspath(out_dir)

    def _run(ctx: JobContext) -> dict[str, Any]:
        mte = _load_midi_module()
        ctx.status("Parsing MIDI & building LilyPond score...")
        ctx.progress(0.15, "Analyzing MIDI tracks, chords, and melody...")
        os.makedirs(abs_out, exist_ok=True)

        def on_prog(msg: str, level: str = "info"):
            mapped = "warning" if level == "warn" else ("info" if level == "success" else level)
            ctx.log(msg, level=mapped)

        engine = mte.LeadSheetEngine()
        res = engine.run(
            midi_path=midi_path,
            out_dir=abs_out,
            title=title,
            composer=composer,
            instrument=instrument,
            on_progress=on_prog,
        )
        ctx.log(
            f"Generated {os.path.basename(res.ly_path)} — "
            f"{res.total_measures} bars @ {res.bpm} BPM ({res.instrument.display})"
        )

        pdfs: list[str] = []
        if compile_pdf:
            ctx.progress(0.6, "Compiling PDFs with LilyPond...")
            pdfs = mte.compile_lilypond(res.ly_path, on_progress=on_prog)
            for pdf in pdfs:
                ctx.log(f"  -> PDF: {pdf}")
            if not keep_ly and os.path.isfile(res.ly_path):
                try:
                    os.remove(res.ly_path)
                    ctx.log("Removed intermediate .ly file (Keep .ly unchecked).")
                except OSError:
                    pass

        ctx.progress(1.0, "Complete.")
        return {
            "output_folder": abs_out,
            "ly_path": res.ly_path if (keep_ly or not compile_pdf) else None,
            "pdfs": pdfs,
            "bpm": res.bpm,
            "total_measures": res.total_measures,
            "instrument": res.instrument.display,
            "warnings": list(res.warnings),
        }

    job_id = runner.start("midi_transcriber", _run)
    return {"job_id": job_id, "output_folder": abs_out}
