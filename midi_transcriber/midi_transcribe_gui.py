#!/usr/bin/env python3
"""
midi_transcribe_gui.py  —  Stellar Theory Lead Sheet Generator  (ST-TOOLS-002)
==============================================================================
Tkinter GUI front-end.  All musical logic lives in midi_transcribe_engine.py.
Run directly:  python midi_transcribe_gui.py
"""

import tkinter as tk
from tkinter import filedialog, messagebox
import os, subprocess, sys, threading

sys.path.insert(0, os.path.dirname(__file__))
from midi_transcribe_engine import (
    LeadSheetEngine,
    _INST_TABLE,
    find_lilypond,
    instrument_by_display,
)

# ── Stellar Theory colour palette ─────────────────────────────────────────────
C_BG       = "#1e2530"
C_PANEL    = "#252e3d"
C_BORDER   = "#3a4558"
C_RUST     = "#c4572a"
C_MUSTARD  = "#c49a2a"
C_SAGE     = "#7a9e8e"
C_BROWN    = "#6b4226"
C_TEXT     = "#e8dfc8"
C_TEXT_DIM = "#8a9aaa"
C_ERROR    = "#c4572a"

FONT_TITLE  = ("Georgia",  22, "bold")
FONT_BRAND  = ("Georgia",  11, "italic")
FONT_LABEL  = ("Courier",   8, "bold")
FONT_VALUE  = ("Courier",  10)
FONT_BUTTON = ("Georgia",  11, "bold")
FONT_LOG    = ("Courier",   9)
FONT_MONO   = ("Courier",   8)

LOG_BG = "#161c26"


# ── ToolTip ───────────────────────────────────────────────────────────────────
class ToolTip:
    PAD, DELAY_MS, WRAP = 6, 500, 280

    def __init__(self, widget, text):
        self._widget, self._text = widget, text
        self._id = self._tip_win = None
        widget.bind("<Enter>",  self._on_enter, add="+")
        widget.bind("<Leave>",  self._on_leave, add="+")
        widget.bind("<Button>", self._on_leave, add="+")

    def _on_enter(self, _=None):
        if self._id:
            self._widget.after_cancel(self._id)
        self._id = self._widget.after(self.DELAY_MS, self._show)

    def _on_leave(self, _=None):
        if self._id:
            self._widget.after_cancel(self._id); self._id = None
        self._hide()

    def _show(self):
        self._id = None
        if self._tip_win or not self._widget.winfo_exists():
            return
        x = self._widget.winfo_rootx() + 20
        y = self._widget.winfo_rooty() + self._widget.winfo_height() + 4
        self._tip_win = tw = tk.Toplevel(self._widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.configure(bg=C_MUSTARD)
        tk.Label(tw, text=self._text, font=("Courier", 9),
                 fg=C_BG, bg=C_MUSTARD, wraplength=self.WRAP,
                 justify="left", padx=self.PAD, pady=self.PAD).pack()

    def _hide(self):
        if self._tip_win:
            self._tip_win.destroy(); self._tip_win = None


# ── Helpers ───────────────────────────────────────────────────────────────────
def _divider(parent, pady=(12, 16)):
    tk.Frame(parent, bg=C_BORDER, height=1).pack(fill="x", padx=24, pady=pady)

def _section_label(parent, title, description=""):
    row = tk.Frame(parent, bg=C_BG)
    row.pack(fill="x", padx=24, pady=(0, 6))
    tk.Label(row, text=f"{title}  ", font=FONT_LABEL,
             fg=C_MUSTARD, bg=C_BG).pack(side="left")
    if description:
        rule = ("─── " + description + " " + "─" * 40)[:48]
        tk.Label(row, text=rule, font=FONT_MONO,
                 fg=C_BORDER, bg=C_BG).pack(side="left")

def _file_row(parent, label_text, var, browse_cb, tooltip=""):
    row = tk.Frame(parent, bg=C_BG)
    row.pack(fill="x", padx=24, pady=(0, 8))
    tk.Label(row, text=f"{label_text:<16}", font=FONT_LABEL,
             fg=C_MUSTARD, bg=C_BG, width=16, anchor="w").pack(side="left")
    entry = tk.Entry(row, textvariable=var, font=FONT_VALUE,
                     bg=C_PANEL, fg=C_TEXT, insertbackground=C_RUST,
                     relief="flat", bd=0, highlightthickness=1,
                     highlightbackground=C_BORDER, highlightcolor=C_RUST)
    entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
    btn = tk.Button(row, text="BROWSE", font=FONT_MONO,
                    fg=C_TEXT, bg=C_BORDER, relief="flat",
                    activeforeground=C_MUSTARD, activebackground=C_PANEL,
                    cursor="hand2", padx=8, pady=4, command=browse_cb)
    btn.pack(side="left")
    if tooltip:
        ToolTip(entry, tooltip); ToolTip(btn, tooltip)
    return entry

def _text_row(parent, label_text, var, tooltip="", width=40):
    row = tk.Frame(parent, bg=C_BG)
    row.pack(fill="x", padx=24, pady=(0, 8))
    tk.Label(row, text=f"{label_text:<16}", font=FONT_LABEL,
             fg=C_MUSTARD, bg=C_BG, width=16, anchor="w").pack(side="left")
    entry = tk.Entry(row, textvariable=var, font=FONT_VALUE, width=width,
                     bg=C_PANEL, fg=C_TEXT, insertbackground=C_RUST,
                     relief="flat", bd=0, highlightthickness=1,
                     highlightbackground=C_BORDER, highlightcolor=C_RUST)
    entry.pack(side="left", ipady=5)
    if tooltip:
        ToolTip(entry, tooltip)
    return entry


# ── Main application window ───────────────────────────────────────────────────
class LeadSheetApp(tk.Tk):

    W, H = 720, 860

    def __init__(self):
        super().__init__()
        self.title("Lead Sheet Generator")
        self.configure(bg=C_BG)
        self.resizable(False, False)
        self._centre()
        self._engine = LeadSheetEngine()
        self._auto_title = ""
        self._auto_out   = ""
        self._build_ui()
        self._check_lilypond()

    def _centre(self):
        self.update_idletasks()
        x = (self.winfo_screenwidth()  - self.W) // 2
        y = (self.winfo_screenheight() - self.H) // 2
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")

    # ── UI construction ───────────────────────────────────────────────────
    def _build_ui(self):
        self._build_header()
        _divider(self, pady=(0, 16))
        self._build_inputs()
        _divider(self)
        self._build_options()
        _divider(self)
        self._build_output_section()
        _divider(self)
        self._build_actions()
        self._build_log()

    def _build_header(self):
        hdr = tk.Frame(self, bg=C_BG)
        hdr.pack(fill="x", padx=24, pady=(20, 0))

        # Logo / icon fallback
        try:
            base_dir   = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
            assets_dir = os.path.join(base_dir, "assets")
            logo_path  = os.path.join(assets_dir, "logo_b64.txt")
            import base64, io
            from PIL import Image, ImageTk
            with open(logo_path, encoding="utf-8") as lf:
                logo_b64 = lf.read().strip()
            img_data  = base64.b64decode(logo_b64)
            img       = Image.open(io.BytesIO(img_data))
            img.thumbnail((64, 92), Image.LANCZOS)
            self._logo_img = ImageTk.PhotoImage(img)
            tk.Label(hdr, image=self._logo_img, bg=C_BG).pack(side="left", padx=(0, 18))
        except Exception:
            tk.Label(hdr, text="✦", font=("Georgia", 36),
                     fg=C_RUST, bg=C_BG).pack(side="left", padx=(0, 18))

        # Title block
        title_block = tk.Frame(hdr, bg=C_BG)
        title_block.pack(side="left", fill="y")
        tk.Label(title_block, text="LEAD SHEET GENERATOR",
                 font=FONT_TITLE, fg=C_TEXT, bg=C_BG).pack(anchor="w")
        tk.Label(title_block, text="by Stellar Theory",
                 font=FONT_BRAND, fg=C_MUSTARD, bg=C_BG).pack(anchor="w")

        # Catalogue tag (top-right)
        tag = tk.Frame(hdr, bg=C_BG)
        tag.pack(side="right", anchor="ne")
        tk.Label(tag, text="ST-TOOLS-002", font=FONT_MONO,
                 fg=C_TEXT_DIM, bg=C_BG).pack(anchor="e")
        tk.Label(tag, text="◄ SHEETS ►",  font=FONT_MONO,
                 fg=C_TEXT_DIM, bg=C_BG).pack(anchor="e")

    def _build_inputs(self):
        _section_label(self, "INPUT", "MIDI file exported from Logic Pro")

        self._midi_var = tk.StringVar()
        _file_row(self, "MIDI FILE", self._midi_var,
                  self._browse_midi,
                  "Select a MIDI file exported from Logic Pro X.\n"
                  "Expects 3 tracks: tempo/markers, chords, melody.")

        # Auto-populate title from filename on selection
        self._midi_var.trace_add("write", self._on_midi_changed)

    def _build_options(self):
        _section_label(self, "METADATA", "title, composer, instrument")

        self._title_var    = tk.StringVar()
        self._composer_var = tk.StringVar()
        _text_row(self, "TITLE",    self._title_var,
                  "Song title as it will appear on the PDF.")
        _text_row(self, "COMPOSER", self._composer_var,
                  "Composer or arranger name.")

        # Instrument dropdown
        inst_row = tk.Frame(self, bg=C_BG)
        inst_row.pack(fill="x", padx=24, pady=(0, 8))
        tk.Label(inst_row, text=f"{'INSTRUMENT':<16}", font=FONT_LABEL,
                 fg=C_MUSTARD, bg=C_BG, width=16, anchor="w").pack(side="left")

        self._inst_var  = tk.StringVar(value=_INST_TABLE["c"].display)
        inst_names      = self._instrument_menu_names()
        inst_menu = tk.OptionMenu(inst_row, self._inst_var, *inst_names)
        inst_menu.configure(
            font=FONT_VALUE, bg=C_PANEL, fg=C_TEXT,
            activebackground=C_BORDER, activeforeground=C_MUSTARD,
            highlightthickness=0, relief="flat", width=34,
        )
        inst_menu["menu"].configure(
            bg=C_PANEL, fg=C_TEXT, activebackground=C_RUST,
            activeforeground=C_BG, font=FONT_VALUE,
        )
        inst_menu.pack(side="left", ipady=3)
        ToolTip(inst_menu,
                "Select the instrument that plays the lead/melody track.\n"
                "Bb and Eb instruments are automatically transposed.")

        self._inst_var.trace_add("write", self._on_inst_changed)

        # Transposition info label
        self._trans_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._trans_var, font=FONT_MONO,
                 fg=C_TEXT_DIM, bg=C_BG).pack(anchor="w", padx=24+16+4)

    def _build_output_section(self):
        _section_label(self, "OUTPUT", "where to save the generated files")

        self._out_var = tk.StringVar()
        _file_row(self, "OUTPUT FOLDER", self._out_var,
                  self._browse_out,
                  "Folder where the .ly file and PDFs will be saved.\n"
                  "Defaults to the same folder as the MIDI file.")

        # Checkboxes: what to generate
        cb_row = tk.Frame(self, bg=C_BG)
        cb_row.pack(fill="x", padx=24, pady=(0, 4))
        tk.Label(cb_row, text=f"{'GENERATE':<16}", font=FONT_LABEL,
                 fg=C_MUSTARD, bg=C_BG, width=16, anchor="w").pack(side="left")

        self._gen_ly   = tk.BooleanVar(value=True)
        self._gen_pdf  = tk.BooleanVar(value=True)

        for var, label, tip in [
            (self._gen_ly,  "LilyPond .ly",
             "Keep the generated LilyPond (.ly) source file."),
            (self._gen_pdf, "Compile to PDF",
             "Run LilyPond to produce ChordChart.pdf and LeadSheet.pdf.\n"
             "Requires LilyPond to be installed."),
        ]:
            cb = tk.Checkbutton(
                cb_row, text=label, variable=var,
                font=FONT_VALUE, fg=C_TEXT, bg=C_BG,
                selectcolor=C_PANEL, activebackground=C_BG,
                activeforeground=C_TEXT, cursor="hand2",
            )
            cb.pack(side="left", padx=(0, 24))
            ToolTip(cb, tip)

    def _build_actions(self):
        # LilyPond status
        self._lily_status_var = tk.StringVar(value="")
        self._lily_status_lbl = tk.Label(
            self, textvariable=self._lily_status_var,
            font=FONT_MONO, fg=C_TEXT_DIM, bg=C_BG,
        )
        self._lily_status_lbl.pack(pady=(4, 0))

        # Primary button
        self._run_btn = tk.Button(
            self, text="▶   GENERATE SHEETS",
            font=FONT_BUTTON, fg=C_BG, bg=C_RUST,
            activeforeground=C_BG, activebackground=C_MUSTARD,
            relief="flat", padx=32, pady=10,
            cursor="hand2", command=self._on_run,
        )
        self._run_btn.pack(pady=(8, 4))

        # Status line
        self._status_var = tk.StringVar(value="Ready.")
        self._status_lbl = tk.Label(
            self, textvariable=self._status_var,
            font=("Courier", 9), fg=C_TEXT_DIM, bg=C_BG,
        )
        self._status_lbl.pack(pady=(0, 4))

    def _build_log(self):
        log_hdr = tk.Frame(self, bg=C_BG)
        log_hdr.pack(fill="x", padx=24, pady=(4, 2))
        tk.Label(log_hdr, text="LOG  ", font=FONT_LABEL,
                 fg=C_MUSTARD, bg=C_BG).pack(side="left")

        frame = tk.Frame(self, bg=LOG_BG, bd=0)
        frame.pack(fill="both", expand=True, padx=24, pady=(0, 20))

        self._log = tk.Text(
            frame, bg=LOG_BG, fg=C_TEXT_DIM, font=FONT_LOG,
            relief="flat", padx=10, pady=8,
            state="disabled", wrap="word",
        )
        self._log.pack(side="left", fill="both", expand=True)

        sb = tk.Scrollbar(frame, command=self._log.yview,
                          bg=C_PANEL, troughcolor=LOG_BG,
                          activebackground=C_BORDER, relief="flat", width=10)
        sb.pack(side="right", fill="y")
        self._log["yscrollcommand"] = sb.set

        # Log colour tags
        self._log.tag_configure("info",    foreground=C_TEXT)
        self._log.tag_configure("success", foreground=C_SAGE)
        self._log.tag_configure("warn",    foreground=C_MUSTARD)
        self._log.tag_configure("error",   foreground=C_ERROR)
        self._log.tag_configure("debug",   foreground=C_TEXT_DIM)

    # ── Helpers ───────────────────────────────────────────────────────────
    def _instrument_menu_names(self):
        """Build display list: C instruments first, then Bb, Eb, F."""
        seen  = set()
        order = []
        # Ordered by semitones then display name
        for st in (0, 2, 9, 7):
            for inst in sorted(
                (v for v in _INST_TABLE.values() if v.semitones_up == st),
                key=lambda i: i.display,
            ):
                if inst.display not in seen:
                    seen.add(inst.display); order.append(inst.display)
        return order

    def _log_write(self, msg: str, level: str = "info"):
        """Append a line to the log widget (safe to call from any thread)."""
        def _do():
            self._log.configure(state="normal")
            prefix = {"info": "  ", "success": "✓ ", "warn": "⚠ ",
                      "error": "✗ ", "debug": "  "}.get(level, "  ")
            self._log.insert("end", f"{prefix}{msg}\n", level)
            self._log.configure(state="disabled")
            self._log.see("end")
        self.after(0, _do)

    def _set_status(self, msg: str, colour: str = C_TEXT_DIM):
        def _do():
            self._status_var.set(msg)
            self._status_lbl.configure(fg=colour)
        self.after(0, _do)

    def _check_lilypond(self):
        """Show LilyPond install status below the run button."""
        lily = find_lilypond()
        if lily:
            self._lily_status_var.set(f"LilyPond found: {lily}")
            self._lily_status_lbl_colour(C_SAGE)
        else:
            self._lily_status_var.set(
                "⚠  LilyPond not found — PDF compile unavailable.  "
                "Download free at lilypond.org"
            )
            self._lily_status_lbl_colour(C_MUSTARD)

    def _lily_status_lbl_colour(self, colour):
        self._lily_status_lbl.configure(fg=colour)

    # ── Event handlers ────────────────────────────────────────────────────
    def _browse_midi(self):
        path = filedialog.askopenfilename(
            title      = "Select MIDI File",
            filetypes  = [("MIDI files", "*.mid *.midi"), ("All files", "*.*")],
        )
        if path:
            self._midi_var.set(path)

    def _browse_out(self):
        path = filedialog.askdirectory(title="Select Output Folder")
        if path:
            self._out_var.set(path)

    def _on_midi_changed(self, *_):
        """Auto-populate title and output folder when a new MIDI is selected."""
        midi = self._midi_var.get().strip()
        if os.path.isfile(midi):
            cur_title = self._title_var.get()
            if not cur_title or cur_title == self._auto_title:
                name = os.path.splitext(os.path.basename(midi))[0]
                self._auto_title = name
                self._title_var.set(name)
            cur_out = self._out_var.get()
            if not cur_out or cur_out == self._auto_out:
                out_dir = os.path.dirname(os.path.abspath(midi))
                self._auto_out = out_dir
                self._out_var.set(out_dir)

    def _on_inst_changed(self, *_):
        """Update transposition info label when instrument changes."""
        inst = instrument_by_display(self._inst_var.get())
        if inst.semitones_up > 0:
            key_map = {2: "D major", 7: "G major", 9: "A major"}
            key     = key_map.get(inst.semitones_up, f"+{inst.semitones_up} semitones")
            self._trans_var.set(
                f"  Transposing instrument  ·  "
                f"Written pitch +{inst.semitones_up} semitones  ·  "
                f"Key signature: {key}"
            )
        else:
            self._trans_var.set("")

    def _on_run(self):
        # Validate and snapshot all Tk variables on the main thread
        midi = self._midi_var.get().strip()
        if not midi or not os.path.isfile(midi):
            messagebox.showerror("Missing Input", "Please select a valid MIDI file.")
            return

        gen_ly  = self._gen_ly.get()
        gen_pdf = self._gen_pdf.get()
        if not gen_ly and not gen_pdf:
            messagebox.showwarning(
                "Nothing Selected",
                "Select at least one output option (LilyPond .ly or Compile to PDF).",
            )
            return

        out_dir      = self._out_var.get().strip() or os.path.dirname(os.path.abspath(midi))
        title        = self._title_var.get().strip()
        composer     = self._composer_var.get().strip()
        inst_display = self._inst_var.get()

        # Disable button, clear log
        self._run_btn.configure(state="disabled", text="▶   RUNNING…", bg=C_BROWN)
        self._set_status("Running…", C_TEXT_DIM)
        self._log.configure(state="normal"); self._log.delete("1.0", "end")
        self._log.configure(state="disabled")

        threading.Thread(
            target=self._worker,
            args=(midi, out_dir, title, composer, inst_display, gen_ly, gen_pdf),
            daemon=True,
        ).start()

    def _worker(
        self,
        midi: str,
        out_dir: str,
        title: str,
        composer: str,
        inst_display: str,
        gen_ly: bool,
        gen_pdf: bool,
    ):
        inst = instrument_by_display(inst_display)
        ly_path = None
        pdfs = []

        try:
            result = self._engine.run(
                midi_path   = midi,
                out_dir     = out_dir,
                title       = title,
                composer    = composer,
                instrument  = inst.key,
                on_progress = self._log_write,
            )
            ly_path = result.ly_path

            if gen_pdf:
                pdfs = self._engine.compile(ly_path, self._log_write)
                if pdfs:
                    self._log_write(f"PDFs saved to: {out_dir}", "success")
                if not gen_ly and ly_path and os.path.isfile(ly_path):
                    try:
                        os.unlink(ly_path)
                        self._log_write("Removed temporary .ly file (unchecked).", "debug")
                    except OSError:
                        pass
            else:
                self._log_write("PDF compile skipped (unchecked).", "debug")

            # Re-enable UI before showing any modal dialog
            self.after(0, self._on_done)
            if pdfs:
                self.after(0, self._offer_open, pdfs)

        except Exception as exc:
            self._log_write(str(exc), "error")
            self.after(0, self._on_error)

    def _on_done(self):
        self._run_btn.configure(state="normal", text="▶   GENERATE SHEETS", bg=C_RUST)
        self._set_status("Done.", C_SAGE)

    def _on_error(self):
        self._run_btn.configure(state="normal", text="▶   GENERATE SHEETS", bg=C_RUST)
        self._set_status("Error — see log.", C_ERROR)

    def _offer_open(self, pdfs):
        """Ask the user if they'd like to open the output folder."""
        if messagebox.askyesno(
            "Done",
            f"Generated {len(pdfs)} PDF(s).\n\nOpen the output folder?",
        ):
            folder = os.path.dirname(pdfs[0])
            if sys.platform == "darwin":
                subprocess.run(["open", folder])
            elif sys.platform == "win32":
                os.startfile(folder)
            else:
                subprocess.run(["xdg-open", folder])


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = LeadSheetApp()
    app.mainloop()
