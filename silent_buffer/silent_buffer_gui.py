#!/usr/bin/env python3
"""
Stellar Theory — Silent Buffer GUI
Tkinter wrapper for silent_buffer.py with warm earth-tone design language.
"""

import queue
import sys
import threading
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, ttk
except ImportError:
    print("tkinter not found. Install python3-tk.")
    sys.exit(1)

script_dir = Path(__file__).parent
sys.path.insert(0, str(script_dir))


# ══════════════════════════════════════════════════════════════════════
# DESIGN TOKENS
# ══════════════════════════════════════════════════════════════════════

ST = {
    "bg_deep":      "#0D0B08",
    "bg_dark":      "#141209",
    "bg_mid":       "#1C1810",
    "bg_lift":      "#242018",
    "bg_groove":    "#2C2820",
    "amber":        "#C8832A",
    "amber_lt":     "#E09840",
    "amber_dim":    "#7A4E18",
    "sepia":        "#8B7355",
    "sepia_lt":     "#A08060",
    "sepia_dim":    "#4A3D2A",
    "text_bright":  "#E8D8B0",
    "text_main":    "#C4A870",
    "text_dim":     "#7A6840",
    "text_ghost":   "#4A3E28",
    "green":        "#4A8A50",
    "red":          "#8A3A2A",
    "font_heading": ("Georgia", 13, "bold"),
    "font_brand":   ("Georgia", 10, "italic"),
    "font_body":    ("Courier", 10),
    "font_label":   ("Courier", 9),
    "font_small":   ("Courier", 8),
    "font_log":     ("Courier", 9),
}


# ══════════════════════════════════════════════════════════════════════
# WIDGET HELPERS
# ══════════════════════════════════════════════════════════════════════

def _bg(w):
    try:
        return w.cget("bg")
    except Exception:
        return ST["bg_dark"]

def st_label(parent, text="", style="body", **kw):
    fonts = {
        "heading": ST["font_heading"],
        "brand":   ST["font_brand"],
        "body":    ST["font_body"],
        "label":   ST["font_label"],
        "small":   ST["font_small"],
    }
    kw.setdefault("bg", _bg(parent))
    kw.setdefault("fg", ST["text_main"])
    kw.setdefault("font", fonts.get(style, ST["font_body"]))
    return tk.Label(parent, text=text, **kw)

def st_entry(parent, width=20, **kw):
    kw.setdefault("bg", ST["bg_mid"])
    kw.setdefault("fg", ST["text_bright"])
    kw.setdefault("insertbackground", ST["amber"])
    kw.setdefault("relief", "flat")
    kw.setdefault("font", ST["font_body"])
    kw.setdefault("bd", 3)
    return tk.Entry(parent, width=width, **kw)

def st_button(parent, text="", command=None, accent=False, small=False, **kw):
    bg_ = ST["amber"] if accent else ST["bg_lift"]
    fg_ = ST["bg_deep"] if accent else ST["text_main"]
    font = ST["font_small"] if small else ST["font_body"]
    kw.setdefault("relief", "flat")
    kw.setdefault("cursor", "hand2")
    kw.setdefault("bd", 0)
    kw.setdefault("padx", 6 if small else 12)
    kw.setdefault("pady", 3 if small else 6)
    return tk.Button(
        parent, text=text, command=command,
        bg=bg_, fg=fg_, font=font,
        activebackground=ST["amber_lt"],
        activeforeground=ST["bg_deep"],
        **kw,
    )

def st_check(parent, text="", variable=None, **kw):
    kw.setdefault("bg", _bg(parent))
    kw.setdefault("fg", ST["text_main"])
    kw.setdefault("selectcolor", ST["bg_mid"])
    kw.setdefault("activebackground", _bg(parent))
    kw.setdefault("activeforeground", ST["amber"])
    kw.setdefault("font", ST["font_body"])
    kw.setdefault("relief", "flat")
    kw.setdefault("bd", 0)
    kw.setdefault("cursor", "hand2")
    return tk.Checkbutton(parent, text=text, variable=variable, **kw)

def st_spinbox(parent, from_=0, to=100, width=7, **kw):
    kw.setdefault("bg", ST["bg_mid"])
    kw.setdefault("fg", ST["text_bright"])
    kw.setdefault("insertbackground", ST["amber"])
    kw.setdefault("relief", "flat")
    kw.setdefault("font", ST["font_body"])
    kw.setdefault("bd", 3)
    kw.setdefault("buttonbackground", ST["bg_groove"])
    kw.setdefault("highlightthickness", 0)
    return tk.Spinbox(parent, from_=from_, to=to, width=width, **kw)

def st_combo(parent, values=None, width=8, textvariable=None, **kw):
    style = ttk.Style()
    style.theme_use("default")
    style.configure(
        "ST.TCombobox",
        fieldbackground=ST["bg_mid"],
        background=ST["bg_lift"],
        foreground=ST["text_bright"],
        selectbackground=ST["amber_dim"],
        selectforeground=ST["text_bright"],
        arrowcolor=ST["amber"],
        borderwidth=0,
        relief="flat",
    )
    cb = ttk.Combobox(
        parent, values=values or [], width=width,
        style="ST.TCombobox", textvariable=textvariable,
        state="readonly", **kw,
    )
    cb.configure(font=ST["font_body"])
    return cb

def section_header(parent, text):
    f = tk.Frame(parent, bg=_bg(parent))
    f.pack(fill="x", padx=10, pady=(10, 2))
    tk.Label(
        f, text=text, bg=_bg(parent), fg=ST["amber"],
        font=ST["font_label"],
    ).pack(side="left")
    tk.Frame(f, bg=ST["amber_dim"], height=1).pack(
        side="left", fill="x", expand=True, padx=(6, 0), pady=5,
    )


# ══════════════════════════════════════════════════════════════════════
# TOOLTIP
# ══════════════════════════════════════════════════════════════════════

class ToolTip:
    """Shows a styled popup when the user hovers over a widget."""
    PAD      = 6
    DELAY_MS = 500
    WRAP     = 280

    def __init__(self, widget, text: str):
        self._widget  = widget
        self._text    = text
        self._id      = None
        self._tip_win = None
        widget.bind("<Enter>",  self._on_enter, add="+")
        widget.bind("<Leave>",  self._on_leave, add="+")
        widget.bind("<Button>", self._on_leave, add="+")

    def _on_enter(self, event=None):
        if self._id:
            self._widget.after_cancel(self._id)
        self._id = self._widget.after(self.DELAY_MS, self._show)

    def _on_leave(self, event=None):
        if self._id:
            self._widget.after_cancel(self._id)
            self._id = None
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
        tw.configure(bg=ST["amber"])
        tk.Label(
            tw, text=self._text,
            font=ST["font_small"],
            fg=ST["bg_deep"], bg=ST["amber"],
            wraplength=self.WRAP,
            justify="left",
            padx=self.PAD, pady=self.PAD,
        ).pack()

    def _hide(self):
        if self._tip_win:
            self._tip_win.destroy()
            self._tip_win = None


# ══════════════════════════════════════════════════════════════════════
# MAIN APPLICATION
# ══════════════════════════════════════════════════════════════════════

class SilentBufferApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Silent Buffer — Stellar Theory")
        self.configure(bg=ST["bg_deep"])
        self.resizable(True, True)
        self.minsize(540, 640)

        self._log_queue = queue.Queue()
        self._running = False

        self._build_header()
        self._build_mode_path()
        self._build_settings()
        self._build_run_button()
        self._build_log()

        self.after(100, self._poll_log)

    # ── Header ────────────────────────────────────────────────────────

    def _build_header(self):
        hdr = tk.Frame(self, bg=ST["bg_dark"], pady=12)
        hdr.pack(fill="x")

        tk.Label(
            hdr, text="STELLAR THEORY",
            bg=ST["bg_dark"], fg=ST["amber"],
            font=ST["font_heading"],
        ).pack(side="left", padx=16)

        tk.Label(
            hdr, text="Silent Buffer",
            bg=ST["bg_dark"], fg=ST["text_dim"],
            font=ST["font_brand"],
        ).pack(side="right", padx=16)

        tk.Frame(self, bg=ST["amber_dim"], height=1).pack(fill="x")

    # ── Mode + Path ───────────────────────────────────────────────────

    def _build_mode_path(self):
        outer = tk.Frame(self, bg=ST["bg_deep"])
        outer.pack(fill="x", padx=12, pady=(10, 0))

        # Mode row
        mode_row = tk.Frame(outer, bg=ST["bg_deep"])
        mode_row.pack(fill="x", pady=(0, 6))

        tk.Label(
            mode_row, text="MODE", bg=ST["bg_deep"],
            fg=ST["text_dim"], font=ST["font_label"],
            width=8, anchor="w",
        ).pack(side="left")

        self._mode = tk.StringVar(value="file")
        mode_tips = {
            "file":   "Process a single WAV file and output to processed_uploads/ next to it.",
            "folder": "Batch-process every WAV in a folder; output goes to processed_uploads/ inside it.",
        }
        for label, val in [("Single File", "file"), ("Folder", "folder")]:
            rb = tk.Radiobutton(
                mode_row, text=label, variable=self._mode, value=val,
                bg=ST["bg_deep"], fg=ST["text_main"],
                selectcolor=ST["bg_mid"],
                activebackground=ST["bg_deep"],
                activeforeground=ST["amber"],
                font=ST["font_body"],
                relief="flat", bd=0, cursor="hand2",
                command=self._on_mode_change,
            )
            rb.pack(side="left", padx=(0, 16))
            ToolTip(rb, mode_tips[val])

        # Path row
        path_row = tk.Frame(outer, bg=ST["bg_deep"])
        path_row.pack(fill="x")

        tk.Label(
            path_row, text="PATH", bg=ST["bg_deep"],
            fg=ST["text_dim"], font=ST["font_label"],
            width=8, anchor="w",
        ).pack(side="left")

        self._path_var = tk.StringVar()
        entry = st_entry(path_row, width=42, textvariable=self._path_var)
        entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ToolTip(entry, "Path to your WAV file or folder. You can also type or paste a path directly.")

        self._browse_btn = st_button(
            path_row, text="Browse", command=self._browse, small=True,
        )
        self._browse_btn.pack(side="left")
        ToolTip(self._browse_btn, "Open a file picker to select a WAV file or folder.")

    def _on_mode_change(self):
        self._path_var.set("")

    def _browse(self):
        if self._mode.get() == "file":
            path = filedialog.askopenfilename(
                title="Select WAV File",
                filetypes=[("WAV Files", "*.wav *.WAV"), ("All Files", "*.*")],
            )
        else:
            path = filedialog.askdirectory(title="Select Folder")
        if path:
            self._path_var.set(path)

    # ── Settings ──────────────────────────────────────────────────────

    def _build_settings(self):
        section_header(self, "SETTINGS")

        panel = tk.Frame(self, bg=ST["bg_lift"], padx=12, pady=8)
        panel.pack(fill="x", padx=12, pady=(2, 8))

        def row(label_text, widget_factory, tip=""):
            r = tk.Frame(panel, bg=ST["bg_lift"])
            r.pack(fill="x", pady=3)
            lbl = tk.Label(
                r, text=label_text, bg=ST["bg_lift"],
                fg=ST["text_dim"], font=ST["font_label"],
                width=20, anchor="w",
            )
            lbl.pack(side="left")
            w = widget_factory(r)
            w.pack(side="left")
            if tip:
                ToolTip(lbl, tip)
                ToolTip(w, tip)
            return r

        # Buffer Duration
        self._buffer_ms = tk.IntVar(value=500)
        r1 = row(
            "Buffer Duration",
            lambda p: st_spinbox(p, from_=100, to=5000, width=6, textvariable=self._buffer_ms),
            tip="How much silence to prepend (ms). 500ms is the recommended minimum for most DAWs and streaming platforms.",
        )
        tk.Label(r1, text="ms", bg=ST["bg_lift"], fg=ST["text_dim"],
                 font=ST["font_label"]).pack(side="left", padx=(4, 0))

        # Fade Duration
        self._fade_ms = tk.IntVar(value=10)
        r2 = row(
            "Fade Duration",
            lambda p: st_spinbox(p, from_=0, to=100, width=6, textvariable=self._fade_ms),
            tip="Fade-in applied to the very start of the audio (ms). Prevents a click at the zero-crossing when silence is joined to audio.",
        )
        tk.Label(r2, text="ms", bg=ST["bg_lift"], fg=ST["text_dim"],
                 font=ST["font_label"]).pack(side="left", padx=(4, 0))

        # Silence Threshold
        self._threshold = tk.DoubleVar(value=-60.0)
        r3 = row(
            "Silence Threshold",
            lambda p: st_spinbox(p, from_=-120, to=-20, width=7,
                                 textvariable=self._threshold, increment=0.5, format="%.1f"),
            tip="If the leading buffer window of audio is quieter than this level (dBFS), the file is considered already silent and is copied as-is without modification.",
        )
        tk.Label(r3, text="dBFS", bg=ST["bg_lift"], fg=ST["text_dim"],
                 font=ST["font_label"]).pack(side="left", padx=(4, 0))

        # MP3 row
        mp3_row = tk.Frame(panel, bg=ST["bg_lift"])
        mp3_row.pack(fill="x", pady=3)

        self._gen_mp3 = tk.BooleanVar(value=True)
        cb = st_check(mp3_row, text="Generate MP3", variable=self._gen_mp3)
        cb.configure(bg=ST["bg_lift"])
        cb.pack(side="left")
        ToolTip(cb, "Also export an MP3 alongside the processed WAV. Useful for upload-ready delivery files.")

        tk.Label(
            mp3_row, text="Bitrate", bg=ST["bg_lift"],
            fg=ST["text_dim"], font=ST["font_label"],
        ).pack(side="left", padx=(20, 6))

        self._bitrate = tk.StringVar(value="320k")
        combo = st_combo(
            mp3_row,
            values=["128k", "192k", "256k", "320k"],
            textvariable=self._bitrate,
            width=6,
        )
        combo.pack(side="left")
        ToolTip(combo, "MP3 encoding bitrate. 320k is the highest quality and recommended for music distribution.")

    # ── Run button ────────────────────────────────────────────────────

    def _build_run_button(self):
        row = tk.Frame(self, bg=ST["bg_deep"])
        row.pack(fill="x", padx=12, pady=(0, 8))

        self._run_btn = st_button(
            row, text="RUN PIPELINE", command=self._run, accent=True,
        )
        self._run_btn.configure(font=ST["font_heading"], pady=10)
        self._run_btn.pack(fill="x")
        ToolTip(self._run_btn, "Start processing. Output files are saved to a processed_uploads/ folder next to your source.")

    # ── Log panel ─────────────────────────────────────────────────────

    def _build_log(self):
        section_header(self, "LOG")

        log_frame = tk.Frame(self, bg=ST["bg_deep"])
        log_frame.pack(fill="both", expand=True, padx=12, pady=(2, 12))

        vsb = tk.Scrollbar(log_frame, orient="vertical", bg=ST["bg_groove"],
                           troughcolor=ST["bg_dark"], width=7,
                           relief="flat", bd=0)
        vsb.pack(side="right", fill="y")

        self._log = tk.Text(
            log_frame,
            bg="#0A0906",
            fg=ST["text_main"],
            font=ST["font_log"],
            relief="flat",
            bd=0,
            wrap="word",
            state="disabled",
            yscrollcommand=vsb.set,
            insertbackground=ST["amber"],
            selectbackground=ST["amber_dim"],
            padx=8, pady=6,
        )
        self._log.pack(side="left", fill="both", expand=True)
        vsb.configure(command=self._log.yview)

        self._log.tag_config("verified",   foreground=ST["green"])
        self._log.tag_config("processing", foreground=ST["amber"])
        self._log.tag_config("error",      foreground=ST["red"])
        self._log.tag_config("dim",        foreground=ST["text_dim"])
        self._log.tag_config("bright",     foreground=ST["text_bright"])

    # ── Pipeline execution ────────────────────────────────────────────

    def _run(self):
        if self._running:
            return

        path = self._path_var.get().strip()
        if not path:
            self._append_log("[!] ERROR: No path selected.\n", "error")
            return

        # Read and validate all Tk variables on the main thread before spawning worker
        try:
            mode      = self._mode.get()
            buffer_ms = self._buffer_ms.get()
            fade_ms   = self._fade_ms.get()
            threshold = self._threshold.get()
            gen_mp3   = self._gen_mp3.get()
            bitrate   = self._bitrate.get()
        except (tk.TclError, ValueError) as exc:
            self._append_log(f"[!] ERROR: Invalid setting value ({exc}). Check your numeric fields.\n", "error")
            return

        if buffer_ms <= 0:
            self._append_log("[!] ERROR: Buffer Duration must be greater than 0 ms.\n", "error")
            return
        if fade_ms < 0:
            self._append_log("[!] ERROR: Fade Duration must be 0 ms or greater.\n", "error")
            return

        self._running = True
        self._run_btn.configure(state="disabled", bg=ST["amber_dim"])

        t = threading.Thread(
            target=self._pipeline_thread,
            args=(path, mode, buffer_ms, fade_ms, threshold, gen_mp3, bitrate),
            daemon=True,
        )
        t.start()

    def _pipeline_thread(self, path, mode, buffer_ms, fade_ms, threshold, gen_mp3, bitrate):
        try:
            from silent_buffer import run_audio_pipeline
            run_audio_pipeline(
                target_path=path,
                mode=mode,
                target_buffer_ms=buffer_ms,
                fade_ms=fade_ms,
                silence_threshold_db=threshold,
                generate_mp3=gen_mp3,
                mp3_bitrate=bitrate,
                on_log=self._log_queue.put,
            )
        except ModuleNotFoundError as exc:
            self._log_queue.put(
                f"[!] MISSING DEPENDENCY: {exc}\n"
                f"    Run:  pip install soundfile numpy"
            )
        except Exception as exc:
            self._log_queue.put(f"[!] EXCEPTION: {exc}")
        finally:
            self._log_queue.put(None)  # sentinel — pipeline done

    # ── Log polling ───────────────────────────────────────────────────

    def _poll_log(self):
        try:
            while True:
                item = self._log_queue.get_nowait()
                if item is None:
                    self._on_pipeline_done()
                else:
                    self._append_log(item + "\n")
        except queue.Empty:
            pass
        self.after(100, self._poll_log)

    def _append_log(self, text, tag=None):
        if tag is None:
            if text.startswith("[-]"):
                tag = "verified"
            elif text.startswith("[+]"):
                tag = "processing"
            elif text.startswith("[!]"):
                tag = "error"
            elif text.startswith("="):
                tag = "dim"
            else:
                tag = "bright"

        self._log.configure(state="normal")
        self._log.insert("end", text, tag)
        self._log.see("end")
        self._log.configure(state="disabled")

    def _on_pipeline_done(self):
        self._append_log("─" * 52 + "\n", "dim")
        self._running = False
        self._run_btn.configure(state="normal", bg=ST["amber"])


# ══════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    app = SilentBufferApp()
    app.mainloop()
