#!/usr/bin/env python3
"""
Stellar Theory — Parallax Visualizer GUI
Tkinter control panel for the retro parallax engine, in the warm earth-tone
design language shared by the Stellar Theory tools.
"""

import queue
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog
except ImportError:
    print("tkinter not found. Run with /usr/local/bin/python3 (python.org build).")
    sys.exit(1)

script_dir = Path(__file__).parent
sys.path.insert(0, str(script_dir))

import parallax_asset_gen as ag  # noqa: E402
import parallax_engine as pe  # noqa: E402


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

def st_scale(parent, from_=0, to=100, resolution=1, variable=None, **kw):
    kw.setdefault("bg", _bg(parent))
    kw.setdefault("fg", ST["text_main"])
    kw.setdefault("troughcolor", ST["bg_mid"])
    kw.setdefault("activebackground", ST["amber_lt"])
    kw.setdefault("highlightthickness", 0)
    kw.setdefault("sliderrelief", "flat")
    kw.setdefault("sliderlength", 14)
    kw.setdefault("width", 10)
    kw.setdefault("bd", 0)
    kw.setdefault("showvalue", 0)
    kw.setdefault("cursor", "hand2")
    return tk.Scale(parent, from_=from_, to=to, resolution=resolution,
                    orient="horizontal", variable=variable, **kw)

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
        self._id = self._widget.after(self.DELAY_MS, self._show)

    def _on_leave(self, event=None):
        if self._id:
            self._widget.after_cancel(self._id)
            self._id = None
        self._hide()

    def _show(self):
        if self._tip_win:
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

AUDIO_TYPES = [("Audio Files", "*.wav *.mp3 *.flac *.ogg *.m4a *.aiff *.aif"), ("All Files", "*.*")]


class ParallaxVisualizerGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Parallax Visualizer — Stellar Theory")
        self.configure(bg=ST["bg_deep"])
        self.resizable(True, True)
        self.minsize(620, 760)

        # Worker threads never touch widgets: they enqueue callables that the
        # main thread runs from _poll_ui (Cocoa Tk is not thread-safe).
        self._ui_queue: queue.Queue = queue.Queue()
        self._audio_cache: dict[tuple, pe.AudioAnalysisData] = {}
        self._cache_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._cancel = threading.Event()
        self._busy = False
        self._preview_proc: subprocess.Popen | None = None
        self._worker: threading.Thread | None = None
        self._poll_id = None
        self._tmp_dir = tempfile.TemporaryDirectory(prefix="parallax_gui_")

        self._build_header()
        self._build_inputs()
        self._build_motion()
        self._build_effects()
        self._build_output()
        self._build_actions()
        self._build_status_bar()     # packed to the bottom before the log so it never gets squeezed out
        self._build_log()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_id = self.after(50, self._poll_ui)
        self._log("Pick an audio file, then Live Preview or Render MP4.", "dim")
        if not (script_dir / "scenes").is_dir():
            self._log("No ./scenes folder yet — click Generate Starter Assets.", "processing")

    # ── Header ────────────────────────────────────────────────────────

    def _build_header(self):
        hdr = tk.Frame(self, bg=ST["bg_dark"], pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="STELLAR THEORY", bg=ST["bg_dark"], fg=ST["amber"],
                 font=ST["font_heading"]).pack(side="left", padx=16)
        tk.Label(hdr, text="Parallax Visualizer", bg=ST["bg_dark"], fg=ST["text_dim"],
                 font=ST["font_brand"]).pack(side="right", padx=16)
        tk.Frame(self, bg=ST["amber_dim"], height=1).pack(fill="x")

    # ── Inputs ────────────────────────────────────────────────────────

    def _path_row(self, parent, label, var, browse, tip):
        row = tk.Frame(parent, bg=ST["bg_deep"])
        row.pack(fill="x", pady=(0, 6))
        tk.Label(row, text=label, bg=ST["bg_deep"], fg=ST["text_dim"],
                 font=ST["font_label"], width=8, anchor="w").pack(side="left")
        entry = st_entry(row, width=42, textvariable=var)
        entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        btn = st_button(row, text="Browse", command=browse, small=True)
        btn.pack(side="left")
        ToolTip(entry, tip)
        return entry

    def _build_inputs(self):
        section_header(self, "INPUTS")
        outer = tk.Frame(self, bg=ST["bg_deep"])
        outer.pack(fill="x", padx=12, pady=(4, 0))

        default_sprite = script_dir / "sprites" / "character_run.png"
        self._audio_var = tk.StringVar()
        self._scenes_var = tk.StringVar(value=str(script_dir / "scenes"))
        self._sprite_var = tk.StringVar(value=str(default_sprite) if default_sprite.exists() else "")

        self._path_row(outer, "AUDIO", self._audio_var, self._browse_audio,
                       "Track to visualize. BPM, beats and sub-bass are analyzed once per file and cached.")
        self._path_row(outer, "SCENES", self._scenes_var, self._browse_scenes,
                       "Folder of scene subfolders. Each subfolder holds layer PNGs, back to front by file name.")
        self._path_row(outer, "SPRITE", self._sprite_var, self._browse_sprite,
                       "Optional horizontal sprite strip (square frames). Leave blank for no character.")

        row = tk.Frame(outer, bg=ST["bg_deep"])
        row.pack(fill="x")
        self._gen_btn = st_button(row, text="Generate Starter Assets", command=self._generate_assets, small=True)
        self._gen_btn.pack(side="right")
        ToolTip(self._gen_btn, "Create 4 seamless pixel-art biomes in ./scenes and 2 sprite strips in ./sprites.")

    def _browse_audio(self):
        path = filedialog.askopenfilename(title="Select Audio File", filetypes=AUDIO_TYPES)
        if path:
            self._audio_var.set(path)
            if not self._title_var.get().strip() or self._title_auto:
                self._setting_title = True
                try:
                    self._title_var.set(Path(path).stem.replace("_", " ").upper())
                    self._title_auto = True
                finally:
                    self._setting_title = False
            if not self._out_var.get().strip() or self._out_auto:
                self._setting_out = True
                try:
                    self._out_var.set(str(Path(path).with_name(Path(path).stem + "_parallax.mp4")))
                    self._out_auto = True
                finally:
                    self._setting_out = False

    def _browse_scenes(self):
        path = filedialog.askdirectory(title="Select Scenes Folder", initialdir=self._scenes_var.get() or None)
        if path:
            self._scenes_var.set(path)

    def _browse_sprite(self):
        path = filedialog.askopenfilename(title="Select Sprite Strip",
                                          filetypes=[("PNG Images", "*.png"), ("All Files", "*.*")])
        if path:
            self._sprite_var.set(path)

    # ── Motion sliders ────────────────────────────────────────────────

    def _slider_row(self, panel, label, var, lo, hi, res, fmt, tip):
        r = tk.Frame(panel, bg=ST["bg_lift"])
        r.pack(fill="x", pady=3)
        lbl = tk.Label(r, text=label, bg=ST["bg_lift"], fg=ST["text_dim"],
                       font=ST["font_label"], width=18, anchor="w")
        lbl.pack(side="left")
        readout = tk.Label(r, bg=ST["bg_lift"], fg=ST["amber"], font=ST["font_body"],
                           width=7, anchor="e")
        readout.pack(side="right")
        scale = st_scale(r, from_=lo, to=hi, resolution=res, variable=var,
                         command=lambda _v: readout.configure(text=fmt.format(var.get())))
        scale.pack(side="left", fill="x", expand=True, padx=(0, 8))
        readout.configure(text=fmt.format(var.get()))
        ToolTip(lbl, tip)
        ToolTip(scale, tip)

    def _build_motion(self):
        section_header(self, "MOTION")
        panel = tk.Frame(self, bg=ST["bg_lift"], padx=12, pady=8)
        panel.pack(fill="x", padx=12, pady=(2, 4))
        d = pe.VisualizerConfig()
        self._stride = tk.IntVar(value=d.stride_pixels)
        self._beats_cycle = tk.DoubleVar(value=d.beats_per_cycle)
        self._beats_scene = tk.IntVar(value=d.beats_per_scene)
        self._bass_sens = tk.DoubleVar(value=d.bass_sensitivity)

        self._slider_row(panel, "Stride", self._stride, 4, 128, 4, "{} px",
                         "Foreground pixels scrolled per animation cycle. Back layers move at 1/2, 1/4… of this.")
        self._slider_row(panel, "Beats / Cycle", self._beats_cycle, 0.5, 8, 0.5, "{:.1f}",
                         "Beats per sprite run cycle (and per stride of scrolling). Lower = faster.")
        self._slider_row(panel, "Beats / Scene", self._beats_scene, 4, 64, 4, "{}",
                         "Beats before cutting to the next biome. Scenes cycle in folder order.")
        self._slider_row(panel, "Bass Sensitivity", self._bass_sens, 0.5, 3.0, 0.1, "{:.1f}",
                         "Gain on the sub-bass envelope that drives the camera bump, chroma glitch and HUD meter.")

    # ── Effects ───────────────────────────────────────────────────────

    def _build_effects(self):
        section_header(self, "EFFECTS")
        panel = tk.Frame(self, bg=ST["bg_lift"], padx=12, pady=8)
        panel.pack(fill="x", padx=12, pady=(2, 4))
        d = pe.VisualizerConfig()
        self._bump = tk.BooleanVar(value=d.enable_screen_bump)
        self._chroma = tk.BooleanVar(value=d.enable_chroma)
        self._crt = tk.BooleanVar(value=d.enable_crt)
        self._hud = tk.BooleanVar(value=d.show_hud)

        checks = tk.Frame(panel, bg=ST["bg_lift"])
        checks.pack(fill="x")
        for i, (text, var, tip) in enumerate([
            ("Bass Camera Bump", self._bump, "Kick the whole scene up a few pixels on sub-bass hits."),
            ("RGB Aberration", self._chroma, "Split red/blue by one pixel on strong bass hits (export only)."),
            ("CRT Scanlines", self._crt, "Darken every third line and add a soft vignette (export only)."),
            ("HUD Overlay", self._hud, "Show track title, BPM, elapsed time and a bass meter."),
        ]):
            cb = st_check(checks, text=text, variable=var)
            cb.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 24), pady=2)
            ToolTip(cb, tip)

        r = tk.Frame(panel, bg=ST["bg_lift"])
        r.pack(fill="x", pady=(6, 0))
        tk.Label(r, text="HUD Title", bg=ST["bg_lift"], fg=ST["text_dim"],
                 font=ST["font_label"], width=18, anchor="w").pack(side="left")
        self._title_var = tk.StringVar()
        self._title_auto = True
        self._setting_title = False
        self._title_var.trace_add("write", lambda *_: None if self._setting_title else setattr(self, "_title_auto", False))
        e = st_entry(r, width=30, textvariable=self._title_var)
        e.pack(side="left", fill="x", expand=True)
        ToolTip(e, "Text shown top-left in the HUD. Defaults to the audio file name.")

    # ── Output ────────────────────────────────────────────────────────

    def _build_output(self):
        section_header(self, "OUTPUT")
        outer = tk.Frame(self, bg=ST["bg_deep"])
        outer.pack(fill="x", padx=12, pady=(4, 0))

        self._out_var = tk.StringVar()
        self._out_auto = True
        self._setting_out = False
        self._out_var.trace_add("write", lambda *_: None if self._setting_out else setattr(self, "_out_auto", False))
        self._path_row(outer, "SAVE TO", self._out_var, self._browse_output,
                       "Destination MP4 (1920x1080, H.264, AAC).")

        srow = tk.Frame(outer, bg=ST["bg_deep"])
        srow.pack(fill="x", pady=(0, 6))
        tk.Label(srow, text="SLICE", bg=ST["bg_deep"], fg=ST["text_dim"],
                 font=ST["font_label"], width=8, anchor="w").pack(side="left")
        self._slice_var = tk.StringVar()
        se = st_entry(srow, width=16, textvariable=self._slice_var)
        se.pack(side="left")
        st_label(srow, "e.g. 0:30-1:15   blank = whole track", style="small",
                 fg=ST["text_ghost"]).pack(side="left", padx=(8, 0))
        ToolTip(se, "Render or preview only part of the track: MM:SS-MM:SS or SS-SS.")

    def _browse_output(self):
        path = filedialog.asksaveasfilename(title="Save Video As", defaultextension=".mp4",
                                            filetypes=[("MP4 Video", "*.mp4")])
        if path:
            self._out_var.set(path)
            self._out_auto = False

    # ── Actions + progress ────────────────────────────────────────────

    def _build_actions(self):
        row = tk.Frame(self, bg=ST["bg_deep"])
        row.pack(fill="x", padx=12, pady=(8, 4))

        self._preview_btn = st_button(row, text="LIVE PREVIEW", command=self._start_preview)
        self._preview_btn.configure(font=ST["font_heading"], pady=10)
        self._preview_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ToolTip(self._preview_btn, "Open a real-time preview window with audio. Space = pause, Esc = close.")

        self._render_btn = st_button(row, text="RENDER MP4", command=self._start_render, accent=True)
        self._render_btn.configure(font=ST["font_heading"], pady=10)
        self._render_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ToolTip(self._render_btn, "Export the video. Frames stream straight into ffmpeg — no temp files.")

        self._cancel_btn = st_button(row, text="Cancel", command=self._cancel_render, small=True,
                                     state="disabled")
        self._cancel_btn.pack(side="left", fill="y")

        self._progress = tk.Canvas(self, height=6, bg=ST["bg_groove"], highlightthickness=0, bd=0)
        self._progress.pack(fill="x", padx=12, pady=(2, 0))
        self._progress_bar = self._progress.create_rectangle(0, 0, 0, 6, fill=ST["amber"], width=0)
        self._progress_frac = 0.0
        self._progress.bind("<Configure>", lambda _e: self._set_progress(self._progress_frac))

    def _set_progress(self, frac: float):
        self._progress_frac = max(0.0, min(frac, 1.0))
        w = self._progress.winfo_width()
        self._progress.coords(self._progress_bar, 0, 0, int(w * self._progress_frac), 6)

    # ── Log + status bar ──────────────────────────────────────────────

    def _build_log(self):
        section_header(self, "LOG")
        log_frame = tk.Frame(self, bg=ST["bg_deep"])
        log_frame.pack(fill="both", expand=True, padx=12, pady=(2, 8))

        vsb = tk.Scrollbar(log_frame, orient="vertical", bg=ST["bg_groove"],
                           troughcolor=ST["bg_dark"], width=7, relief="flat", bd=0)
        vsb.pack(side="right", fill="y")
        self._log_text = tk.Text(
            log_frame, bg="#0A0906", fg=ST["text_main"], font=ST["font_log"],
            relief="flat", bd=0, wrap="word", state="disabled", height=8,
            yscrollcommand=vsb.set, insertbackground=ST["amber"],
            selectbackground=ST["amber_dim"], padx=8, pady=6,
        )
        self._log_text.pack(side="left", fill="both", expand=True)
        vsb.configure(command=self._log_text.yview)
        self._log_text.tag_config("verified",   foreground=ST["green"])
        self._log_text.tag_config("processing", foreground=ST["amber"])
        self._log_text.tag_config("error",      foreground=ST["red"])
        self._log_text.tag_config("dim",        foreground=ST["text_dim"])
        self._log_text.tag_config("bright",     foreground=ST["text_bright"])

    def _build_status_bar(self):
        bar = tk.Frame(self, bg=ST["bg_dark"], pady=4)
        bar.pack(fill="x", side="bottom")
        tk.Frame(self, bg=ST["amber_dim"], height=1).pack(fill="x", side="bottom")
        self._status = tk.Label(bar, text="Ready", bg=ST["bg_dark"], fg=ST["text_dim"],
                                font=ST["font_small"], anchor="w")
        self._status.pack(side="left", padx=12)
        self._cache_label = tk.Label(bar, text="", bg=ST["bg_dark"], fg=ST["text_ghost"],
                                     font=ST["font_small"], anchor="e")
        self._cache_label.pack(side="right", padx=12)

    def _log(self, text: str, tag: str = "bright"):
        self._log_text.configure(state="normal")
        self._log_text.insert("end", text + "\n", tag)
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _set_status(self, text: str):
        self._status.configure(text=text)

    # ── Thread → UI marshalling ───────────────────────────────────────

    def _ui(self, fn, *args):
        """Schedule `fn(*args)` on the Tk main thread (safe to call from any thread)."""
        self._ui_queue.put((fn, args))

    def _poll_ui(self):
        try:
            while True:
                fn, args = self._ui_queue.get_nowait()
                try:
                    fn(*args)
                except tk.TclError:
                    return
        except queue.Empty:
            pass
        with self._proc_lock:
            exited = self._preview_proc is not None and self._preview_proc.poll() is not None
            if exited:
                self._preview_proc = None
        if exited and not self._busy:
            try:
                self._preview_btn.configure(state="normal")
                self._set_status("Ready")
            except tk.TclError:
                return
        try:
            self._poll_id = self.after(50, self._poll_ui)
        except tk.TclError:
            self._poll_id = None

    def _set_busy(self, busy: bool, rendering: bool = False):
        self._busy = busy
        state = "disabled" if busy else "normal"
        self._render_btn.configure(state=state, bg=ST["amber_dim"] if busy else ST["amber"])
        self._gen_btn.configure(state=state)
        with self._proc_lock:
            has_preview = self._preview_proc is not None
        if not has_preview:
            self._preview_btn.configure(state=state)
        self._cancel_btn.configure(state="normal" if (busy and rendering) else "disabled")

    # ── Settings snapshot (main thread only) ──────────────────────────

    def _config(self) -> pe.VisualizerConfig:
        return pe.VisualizerConfig(
            stride_pixels=int(self._stride.get()),
            beats_per_cycle=float(self._beats_cycle.get()),
            beats_per_scene=int(self._beats_scene.get()),
            bass_sensitivity=float(self._bass_sens.get()),
            enable_screen_bump=self._bump.get(),
            enable_chroma=self._chroma.get(),
            enable_crt=self._crt.get(),
            show_hud=self._hud.get(),
            track_title=self._title_var.get().strip() or "RETRO VISUALIZER",
        )

    def _validated_inputs(self) -> dict | None:
        audio = self._audio_var.get().strip()
        scenes = self._scenes_var.get().strip()
        sprite = self._sprite_var.get().strip()
        if not audio or not Path(audio).is_file():
            self._log("[!] Select an existing audio file first.", "error")
            return None
        if not scenes or not Path(scenes).is_dir():
            self._log("[!] Scenes folder not found — pick one or Generate Starter Assets.", "error")
            return None
        if sprite and not Path(sprite).is_file():
            self._log(f"[!] Sprite strip not found: {sprite}", "error")
            return None
        return {"audio": audio, "scenes": scenes, "sprite": sprite or None,
                "slice": self._slice_var.get().strip() or None, "cfg": self._config()}

    # ── Audio analysis cache ──────────────────────────────────────────

    def _ensure_audio_data(self, audio_path: str, cutoff: float) -> pe.AudioAnalysisData:
        """Analyze once per (file, cutoff, mtime); later previews/renders reuse the result."""
        p = Path(audio_path).resolve()
        key = (str(p), float(cutoff), p.stat().st_mtime_ns)
        with self._cache_lock:
            cached = self._audio_cache.get(key)
        if cached is not None:
            self._ui(self._log, f"Using cached analysis for {p.name}", "dim")
            return cached
        self._ui(self._set_status, f"Analyzing {p.name}…")
        data = pe.analyze_audio(str(p), cutoff, progress_cb=lambda m: self._ui(self._log, m, "processing"))
        with self._cache_lock:
            self._audio_cache[key] = data
            n_cached = len(self._audio_cache)
        self._ui(self._cache_label.configure, {"text": f"cached: {n_cached} track(s)"})
        return data

    # ── Generate assets ───────────────────────────────────────────────

    def _generate_assets(self):
        if self._busy:
            return
        scenes = Path(self._scenes_var.get().strip() or script_dir / "scenes")
        sprites = script_dir / "sprites"
        sprite_empty = not self._sprite_var.get().strip()
        self._set_busy(True)
        self._set_status("Generating starter assets…")

        def set_default_sprite():
            if sprite_empty and not self._sprite_var.get().strip():
                self._sprite_var.set(str(sprites / "character_run.png"))

        def work():
            try:
                ag.generate_all_starter_assets(str(scenes), str(sprites))
                self._ui(self._log, f"[-] Starter assets written to {scenes} and {sprites}", "verified")
                self._ui(set_default_sprite)
            except Exception as exc:
                self._ui(self._log, f"[!] Asset generation failed: {exc}", "error")
            finally:
                self._ui(self._set_busy, False)
                self._ui(self._set_status, "Ready")

        t = threading.Thread(target=work, daemon=True)
        with self._proc_lock:
            self._worker = t
        t.start()

    # ── Live preview (separate process: SDL and Tk can't share the Cocoa main thread) ──

    def _start_preview(self):
        with self._proc_lock:
            has_preview = self._preview_proc is not None
        if self._busy or has_preview:
            return
        inputs = self._validated_inputs()
        if inputs is None:
            return
        self._set_busy(True)
        self._preview_btn.configure(state="disabled")

        def work():
            proc = None
            try:
                cfg = inputs["cfg"]
                audio = self._ensure_audio_data(inputs["audio"], cfg.bass_freq_cutoff)
                pe.parse_slice_string(inputs["slice"], audio["duration"])   # validate early
                npz = Path(self._tmp_dir.name) / "analysis.npz"
                pe.save_analysis(audio, str(npz))
                cmd = [sys.executable, str(script_dir / "parallax_cli.py"), "--preview",
                       "--audio", inputs["audio"], "--scenes", inputs["scenes"],
                       "--analysis", str(npz), *self._cfg_args(cfg)]
                if inputs["sprite"]:
                    cmd += ["--sprite", inputs["sprite"]]
                if inputs["slice"]:
                    cmd += ["--slice", inputs["slice"]]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, cwd=script_dir)
                with self._proc_lock:
                    if self._cancel.is_set():
                        proc.terminate()
                        return
                    self._preview_proc = proc
                self._ui(self._log, "[+] Preview window opened (Space = pause, Esc = close)", "processing")
                self._ui(self._set_status, "Previewing…")
                try:
                    for line in proc.stdout:
                        line = line.rstrip()
                        if line:
                            self._ui(self._log, line, "error" if line.startswith(("error", "Traceback")) else "dim")
                finally:
                    if proc.stdout is not None:
                        try:
                            proc.stdout.close()
                        except OSError:
                            pass
                    proc.wait()
            except Exception as exc:
                self._ui(self._log, f"[!] Preview failed: {exc}", "error")
                self._ui(self._set_status, "Ready")
            finally:
                if proc is not None and proc.stdout is not None and not proc.stdout.closed:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                self._ui(self._set_busy, False)

        t = threading.Thread(target=work, daemon=True)
        with self._proc_lock:
            self._worker = t
        t.start()

    @staticmethod
    def _cfg_args(cfg: pe.VisualizerConfig) -> list[str]:
        args = ["--stride", str(cfg.stride_pixels), "--beats-per-cycle", str(cfg.beats_per_cycle),
                "--beats-per-scene", str(cfg.beats_per_scene),
                "--bass-sensitivity", str(cfg.bass_sensitivity), "--title", cfg.track_title]
        if not cfg.enable_screen_bump:
            args.append("--no-bump")
        if not cfg.show_hud:
            args.append("--no-hud")
        return args

    # ── Render ────────────────────────────────────────────────────────

    def _start_render(self):
        if self._busy:
            return
        inputs = self._validated_inputs()
        if inputs is None:
            return
        out = self._out_var.get().strip()
        if not out:
            self._log("[!] Choose where to save the MP4.", "error")
            return
        self._cancel.clear()
        self._set_busy(True, rendering=True)
        self._set_progress(0.0)

        def progress(frac: float, msg: str):
            self._ui(self._set_progress, frac)
            self._ui(self._set_status, f"Rendering {frac * 100:4.1f}%  —  {msg}")

        def work():
            try:
                cfg = inputs["cfg"]
                scenes = pe.load_scenes(inputs["scenes"], cfg.base_w, cfg.base_h)
                metas = pe.load_scene_meta(inputs["scenes"])
                sprites = pe.load_sprite_strip(inputs["sprite"])
                audio = self._ensure_audio_data(inputs["audio"], cfg.bass_freq_cutoff)
                start, end = pe.parse_slice_string(inputs["slice"], audio["duration"])
                self._ui(self._log, f"[+] Rendering {end - start:.1f}s ({len(scenes)} scenes, "
                                    f"{audio['bpm']:.1f} BPM) → {out}", "processing")
                pe.run_export(inputs["audio"], scenes, sprites, audio, cfg, out,
                              start_sec=start, end_sec=end, progress_cb=progress,
                              should_cancel=self._cancel.is_set, metas=metas)
                if self._cancel.is_set():
                    self._ui(self._log, "Render cancelled — partial file removed.", "dim")
                    self._ui(self._set_progress, 0.0)
                    self._ui(self._set_status, "Cancelled")
                else:
                    self._ui(self._log, f"[-] Saved {out}", "verified")
                    self._ui(self._set_status, "Done")
            except Exception as exc:
                self._ui(self._log, f"[!] Render failed: {exc}", "error")
                self._ui(self._log, traceback.format_exc().rstrip(), "dim")
                self._ui(self._set_status, "Render failed")
            finally:
                self._ui(self._set_busy, False)

        t = threading.Thread(target=work, daemon=True)
        with self._proc_lock:
            self._worker = t
        t.start()

    def _cancel_render(self):
        self._cancel.set()
        self._cancel_btn.configure(state="disabled")
        self._set_status("Cancelling…")

    # ── Shutdown ──────────────────────────────────────────────────────

    def _on_close(self):
        self._cancel.set()
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        with self._proc_lock:
            proc = self._preview_proc
            worker = self._worker
            self._preview_proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        self._tmp_dir.cleanup()
        self.destroy()


# ══════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    app = ParallaxVisualizerGUI()
    app.mainloop()
