"""The fuzconvert window (tkinter): pick a folder, see each line with its words,
listen, fix the words, convert."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import fuzcore
from fuzconvert import convert_all

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "fuzconvert.json"

# The output formats offered, as the drop-down shows them
FORMATS = {"flac": "FLAC", "wav": "WAV (16-bit)"}

# Colours of the two looks. "odd": a length voicetrain leaves out; "bad": failed.
THEMES = {
    "light": {"bg": "#dcdad5", "fg": "#1e1e1e", "field": "#ffffff", "hint": "#666666",
              "button": "#e6e4df", "active": "#eeedea", "select": "#4a6984", "select_fg": "#ffffff",
              "border": "#9e9a91", "trough": "#c9c6bf", "heading": "#dcdad5", "disabled": "#9a9a9a",
              "odd": "#a0522d", "bad": "#b00020"},
    "dark": {"bg": "#202124", "fg": "#e3e3e3", "field": "#2b2c30", "hint": "#9aa0a6",
             "button": "#34363b", "active": "#44474d", "select": "#3d5a80", "select_fg": "#ffffff",
             "border": "#4a4c52", "trough": "#2b2c30", "heading": "#2f3034", "disabled": "#6b6f75",
             "odd": "#e0a060", "bad": "#ff6b7a"},
    # pure black behind everything, for OLED screens; the rest dimmer than dark
    "oled": {"bg": "#000000", "fg": "#c8c8c8", "field": "#000000", "hint": "#7a7f85",
             "button": "#121212", "active": "#1e1e1e", "select": "#1f3550", "select_fg": "#e6e6e6",
             "border": "#262626", "trough": "#0a0a0a", "heading": "#0c0c0c", "disabled": "#505357",
             "odd": "#b07a40", "bad": "#d04a58"},
}
# The looks, as the drop-down shows them
MODES = {"light": "Light Mode", "dark": "Dark Mode", "oled": "OLED Mode"}


def apply_theme(root, name):
    """Colour every ttk widget, and the plain Tk ones (dialogs, text box,
    file picker) through the option database."""
    c = THEMES[name]
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                 bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["trough"],
                 selectbackground=c["select"], selectforeground=c["select_fg"], insertcolor=c["fg"],
                 arrowcolor=c["fg"], focuscolor=c["select"])
    st.map(".", foreground=[("disabled", c["disabled"])])
    st.configure("TButton", background=c["button"])
    st.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["select"]), ("active", c["active"])])
    for w in ("TCheckbutton", "TRadiobutton"):
        st.configure(w, indicatorbackground=c["field"], indicatorforeground=c["fg"])
        st.map(w, background=[("active", c["bg"])],
               indicatorbackground=[("disabled", c["bg"]), ("pressed", c["active"]), ("selected", c["select"])])
    st.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"])
    st.map("TEntry", fieldbackground=[("disabled", c["bg"]), ("readonly", c["bg"])],
           foreground=[("disabled", c["disabled"])])
    st.configure("Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["fg"])
    st.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["select_fg"])])
    st.configure("Treeview.Heading", background=c["heading"], foreground=c["fg"])
    st.map("Treeview.Heading", background=[("active", c["active"])])
    st.configure("TCombobox", fieldbackground=c["field"], foreground=c["fg"], background=c["button"],
                 arrowcolor=c["fg"], selectbackground=c["field"], selectforeground=c["fg"])
    st.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])],
           background=[("active", c["active"])])
    st.configure("TScrollbar", background=c["button"], arrowcolor=c["fg"])
    st.map("TScrollbar", background=[("active", c["active"])])
    st.configure("TProgressbar", background=c["select"])
    st.configure("Hint.TLabel", foreground=c["hint"])
    root.configure(background=c["bg"])
    for opt, key in (("*Background", "bg"), ("*Foreground", "fg"), ("*selectBackground", "select"),
                     ("*selectForeground", "select_fg"), ("*insertBackground", "fg"),
                     ("*Entry.Background", "field"), ("*Text.Background", "field"),
                     ("*Listbox.Background", "field"), ("*activeBackground", "active"),
                     ("*activeForeground", "fg"), ("*highlightBackground", "bg"),
                     ("*TCombobox*Listbox.background", "field"), ("*TCombobox*Listbox.foreground", "fg"),
                     ("*TCombobox*Listbox.selectBackground", "select"),
                     ("*TCombobox*Listbox.selectForeground", "select_fg")):
        root.option_add(opt, c[key])
    return c


class App:
    def __init__(self, root):
        self.root = root
        self.tool = fuzcore.tools()
        self.clips = []
        self.scanned_folder = None
        self.events = queue.Queue()
        self.busy = False
        self.stop = threading.Event()
        self.player = None
        root.title("FUZ converter")
        root.geometry("1100x650")
        root.minsize(800, 450)

        cfg = self._load_config()
        # Dark Mode unless chosen otherwise (an older "dark": false setting means Light Mode)
        self.mode = cfg.get("mode") if cfg.get("mode") in THEMES else ("light" if cfg.get("dark") is False else "dark")
        self.colors = apply_theme(root, self.mode)
        self.folder = tk.StringVar(value=cfg.get("folder", ""))
        self.out_dir = tk.StringVar(value=cfg.get("out_dir", ""))
        self.beside = tk.BooleanVar(value=cfg.get("beside", True))
        self.data_dir = tk.StringVar(value=cfg.get("data_dir", ""))
        self.texts = tk.StringVar(value=cfg.get("texts", ""))
        self.fmt = tk.StringVar(value=cfg.get("fmt", "flac"))
        self.recursive = tk.BooleanVar(value=cfg.get("recursive", False))
        # ticked: the output folder gets the .fuz folder's subfolders; unticked: one folder, the subfolders in each name
        self.keep_tree = tk.BooleanVar(value=cfg.get("keep_tree", not cfg.get("flat", True)))
        self.overwrite = tk.BooleanVar(value=False)
        # where the words go: these are used by Save to, by Convert and by an edit
        self.to_meta = tk.BooleanVar(value=cfg.get("to_meta", True))
        self.to_txt = tk.BooleanVar(value=cfg.get("to_txt", False))
        if self.to_meta.get() and self.to_txt.get():   # one form at a time
            self.to_txt.set(False)
        self.skip_repeats = tk.BooleanVar(value=cfg.get("skip_repeats", cfg.get("leave_out", True)))
        self.skip_tags = tk.BooleanVar(value=cfg.get("skip_tags", cfg.get("leave_out", True)))
        self.dropped = {}
        self.status = tk.StringVar(value="Pick the folder with the .fuz files, then Scan.")

        pad = {"padx": 4, "pady": 3}
        top = ttk.Frame(root, padding=6)
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)

        def row(r, label, var, browse, hint):
            ttk.Label(top, text=label).grid(row=r, column=0, sticky="w", **pad)
            ttk.Entry(top, textvariable=var).grid(row=r, column=1, sticky="ew", **pad)
            ttk.Button(top, text="Browse...", command=browse).grid(row=r, column=2, **pad)
            ttk.Label(top, text=hint, style="Hint.TLabel").grid(row=r, column=3, sticky="w", **pad)

        row(0, ".fuz folder", self.folder, lambda: self._pick_dir(self.folder), "")
        ttk.Checkbutton(top, text="Subfolders too", variable=self.recursive).grid(row=0, column=3, sticky="w", **pad)
        row(1, "Game Data folder", self.data_dir, lambda: self._pick_dir(self.data_dir), "optional: reads the words from the plugins")
        row(2, "Words list", self.texts, self._pick_texts, "optional: e.g. DBReV dialogue_ref.txt")
        ttk.Label(top, text="Output folder").grid(row=3, column=0, sticky="w", **pad)
        self.out_entry = ttk.Entry(top, textvariable=self.out_dir)
        self.out_entry.grid(row=3, column=1, sticky="ew", **pad)
        self.out_button = ttk.Button(top, text="Browse...", command=lambda: self._pick_dir(self.out_dir))
        self.out_button.grid(row=3, column=2, **pad)
        out_opts = ttk.Frame(top)
        out_opts.grid(row=3, column=3, sticky="w")
        ttk.Checkbutton(out_opts, text="beside the .fuz files", variable=self.beside,
                        command=lambda: (self._sync_out(), self._rescan_targets())).pack(side="left", **pad)
        self.flat_check = ttk.Checkbutton(out_opts, text="Maintain sub-folder structure from .fuz folder",
                                          variable=self.keep_tree, command=self._rescan_targets)
        self.flat_check.pack(side="left", **pad)

        opts = ttk.Frame(root, padding=(6, 0))
        opts.pack(fill="x")
        ttk.Label(opts, text="Format").pack(side="left", **pad)
        self.fmt_box = ttk.Combobox(opts, state="readonly", width=12, values=list(FORMATS.values()))
        self.fmt_box.set(FORMATS.get(self.fmt.get(), FORMATS["flac"]))
        self.fmt_box.bind("<<ComboboxSelected>>", self._pick_format)
        self.fmt_box.pack(side="left", **pad)
        ttk.Checkbutton(opts, text="Overwrite existing converted files", variable=self.overwrite).pack(side="left", **pad)
        ttk.Checkbutton(opts, text="Exclude repeated lines", variable=self.skip_repeats,
                        command=self._rescan_targets).pack(side="left", **pad)
        ttk.Checkbutton(opts, text="Exclude <tag> lines", variable=self.skip_tags,
                        command=self._rescan_targets).pack(side="left", **pad)

        actions = ttk.Frame(root, padding=(6, 0))
        actions.pack(fill="x")
        self.scan_button = ttk.Button(actions, text="Scan", command=self.scan)
        self.scan_button.pack(side="left", **pad)
        self.convert_button = ttk.Button(actions, text="Convert all", command=lambda: self.convert(True))
        self.convert_button.pack(side="left", **pad)
        self.convert_sel_button = ttk.Button(actions, text="Convert selected", command=lambda: self.convert(False))
        self.convert_sel_button.pack(side="left", **pad)
        self.mode_box = ttk.Combobox(actions, state="readonly", width=12, values=list(MODES.values()))
        self.mode_box.set(MODES[self.mode])
        self.mode_box.bind("<<ComboboxSelected>>", self._pick_mode)
        self.mode_box.pack(side="right", **pad)

        mid = ttk.Frame(root, padding=6)
        mid.pack(fill="both", expand=True)
        cols = ("file", "length", "text", "from", "status")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        for c, w, label in (("file", 300, "File"), ("length", 60, "Seconds"), ("text", 470, "Words"),
                            ("from", 90, "Words from"), ("status", 140, "Status")):
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, stretch=(c in ("text", "file")), anchor="e" if c == "length" else "w")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._tag_colors()
        self.tree.bind("<Double-1>", lambda e: self.play())
        self.tree.bind("<Return>", lambda e: self.edit_text())
        self.tree.bind("<space>", lambda e: self.play())

        bottom = ttk.Frame(root, padding=6)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Play", command=self.play).pack(side="left", **pad)
        ttk.Button(bottom, text="Stop", command=self.stop_playing).pack(side="left", **pad)
        ttk.Button(bottom, text="Edit words (Enter)", command=self.edit_text).pack(side="left", **pad)
        ttk.Button(bottom, text="Save to", command=self.save_words).pack(side="left", **pad)
        save_to = ttk.Frame(bottom)
        save_to.pack(side="left")
        self.meta_check = ttk.Checkbutton(save_to, text="metadata.csv", variable=self.to_meta,
                                          command=lambda: self._sync_save_to(self.to_meta))
        self.meta_check.pack(anchor="w")
        self.txt_check = ttk.Checkbutton(save_to, text=".txt per clip", variable=self.to_txt,
                                         command=lambda: self._sync_save_to(self.to_txt))
        self.txt_check.pack(anchor="w")
        self._sync_save_to(None, save=False)
        ttk.Button(bottom, text="Open output folder", command=self.open_output).pack(side="left", **pad)
        self.progress = ttk.Progressbar(bottom, length=200, mode="determinate")
        self.progress.pack(side="right", **pad)
        ttk.Label(root, textvariable=self.status, padding=(10, 0, 10, 8), anchor="w").pack(fill="x")

        self._sync_out()
        missing = [n for n in ("ffmpeg", "ffprobe") if not self.tool[n]]
        if missing:
            self.status.set(f"Not installed: {', '.join(missing)}. Install ffmpeg (sudo apt install ffmpeg) to convert.")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._pump)

    # ---------------------------------------------------------------- settings
    def _load_config(self):
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_config(self):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            CONFIG.write_text(json.dumps({
                "folder": self.folder.get(), "out_dir": self.out_dir.get(), "beside": self.beside.get(),
                "data_dir": self.data_dir.get(), "texts": self.texts.get(), "fmt": self.fmt.get(),
                "recursive": self.recursive.get(), "keep_tree": self.keep_tree.get(), "skip_repeats": self.skip_repeats.get(), "skip_tags": self.skip_tags.get(), "mode": self.mode,
                "to_meta": self.to_meta.get(), "to_txt": self.to_txt.get()}, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _pick_format(self, _e=None):
        label = self.fmt_box.get()
        self.fmt.set(next(k for k, v in FORMATS.items() if v == label))
        self.fmt_box.selection_clear()
        self._rescan_targets()

    def _sync_save_to(self, changed, save=True):
        """One words form at a time: ticking one unticks the other."""
        if changed is not None and changed.get():
            (self.to_txt if changed is self.to_meta else self.to_meta).set(False)
        if save:
            self._save_config()

    def _tag_colors(self):
        self.tree.tag_configure("odd", foreground=self.colors["odd"])   # length voicetrain leaves out
        self.tree.tag_configure("bad", foreground=self.colors["bad"])

    def _pick_mode(self, _e=None):
        self.mode = next(k for k, v in MODES.items() if v == self.mode_box.get())
        self.mode_box.selection_clear()
        self.colors = apply_theme(self.root, self.mode)
        self._tag_colors()
        self._save_config()

    def close(self):
        self.stop.set()
        self.stop_playing()
        self._save_config()
        self.root.destroy()

    def _pick_dir(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or self.folder.get() or str(Path.home()))
        if d:
            var.set(d)

    def _pick_texts(self):
        f = filedialog.askopenfilename(filetypes=[("Lists", "*.csv *.tsv *.txt"), ("All files", "*")])
        if f:
            self.texts.set(f)

    def _sync_out(self):
        state = "disabled" if self.beside.get() else "normal"
        self.out_entry.configure(state=state)
        self.out_button.configure(state=state)
        self.flat_check.configure(state=state)

    def _target_dir(self):
        return None if self.beside.get() or not self.out_dir.get().strip() else self.out_dir.get().strip()

    # -------------------------------------------------------------- the list
    def _row(self, c):
        length = f"{c.seconds:.1f}" if c.seconds else ""
        name = str(c.src.relative_to(self.folder.get())) if self.recursive.get() else c.src.name
        tags = ()
        if c.status.startswith("failed"):
            tags = ("bad",)
        elif c.seconds and not (fuzcore.MIN_SECONDS <= c.seconds <= fuzcore.MAX_SECONDS):
            tags = ("odd",)
        values = (name, length, c.text, c.text_from, c.status)
        if self.tree.exists(c.key):
            self.tree.item(c.key, values=values, tags=tags)
        else:
            self.tree.insert("", "end", iid=c.key, values=values, tags=tags)

    def _selected(self):
        keys = set(self.tree.selection())
        return [c for c in self.clips if c.key in keys]

    def _rescan_targets(self):
        if self.clips and not self.busy:
            self.scan()

    # ------------------------------------------------------- background work
    def _pump(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "row":
                    self._row(payload)
                    self.progress.configure(value=min(self.progress["value"] + 1, self.progress["maximum"]))
                elif kind == "status":
                    self.status.set(payload)
                elif kind == "rows":
                    self.tree.delete(*self.tree.get_children())
                    for c in self.clips:
                        self._row(c)
                elif kind == "done":
                    self.busy = False
                    self.scan_button.configure(state="normal")
                    self.convert_button.configure(text="Convert all", command=lambda: self.convert(True), state="normal")
                    self.convert_sel_button.configure(state="normal")
                    self.status.set(payload)
                elif kind == "error":
                    messagebox.showerror("FUZ converter", payload)
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _start(self, work, label):
        self.busy = True
        self.stop.clear()
        self.scan_button.configure(state="disabled")
        self.convert_sel_button.configure(state="disabled")
        if label == "convert":
            self.convert_button.configure(text="Stop", command=self._request_stop)
        else:
            self.convert_button.configure(state="disabled")

        def runner():
            try:
                msg = work()
            except Exception as e:  # noqa: BLE001  shown to the user, not lost in a thread
                self.events.put(("error", f"{type(e).__name__}: {e}"))
                msg = "Stopped by an error."
            self.events.put(("done", msg))

        threading.Thread(target=runner, daemon=True).start()

    def _request_stop(self):
        self.stop.set()
        self.status.set("Stopping after the files in progress...")

    def scan(self):
        folder = self.folder.get().strip()
        if not folder or not Path(folder).is_dir():
            messagebox.showwarning("FUZ converter", "Pick the folder that holds the .fuz files first.")
            return
        self._save_config()
        fmt, recursive, out = self.fmt.get(), self.recursive.get(), self._target_dir()
        flat = bool(out) and not self.keep_tree.get()
        skip_repeats, skip_tags = self.skip_repeats.get(), self.skip_tags.get()
        data, texts = self.data_dir.get().strip() or None, self.texts.get().strip() or None
        if data and not Path(data).is_dir():
            messagebox.showwarning("FUZ converter", f"The game Data folder was not found:\n{data}")
            return
        if texts and not Path(texts).is_file():
            messagebox.showwarning("FUZ converter", f"The words list was not found:\n{texts}")
            return

        def work():
            self.events.put(("status", "Looking for .fuz files..."))
            clips = fuzcore.find_clips(folder, recursive, fmt, out, flat)
            if not clips:
                self.clips = []
                self.events.put(("rows", None))
                return f"No .fuz files in {folder}" + ("" if recursive else " (tick Subfolders too?)")
            self.events.put(("status", f"{len(clips)} files. Finding the words..."))
            dialogue = fuzcore.fill_texts(clips, data, texts, log=lambda m: self.events.put(("status", m)))
            found = len(clips)
            self.dropped = {}
            if skip_repeats or skip_tags:
                clips, self.dropped = fuzcore.leave_out(clips, skip_repeats, skip_tags)
            done = [c for c in clips if c.out.is_file()]
            for c in done:
                c.status = "done before"
            if done and self.tool["ffprobe"]:
                self.events.put(("status", f"Measuring {len(done)} files converted before..."))
                with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
                    for c, s in zip(done, pool.map(lambda c: fuzcore.duration(c.out, self.tool["ffprobe"]), done)):
                        c.seconds = s
            self.clips = clips
            self.scanned_folder = folder
            self.events.put(("rows", None))
            with_text = sum(1 for c in clips if c.text)
            msg = f"{len(clips)} files listed, {with_text} with words."
            if self.dropped:
                msg += f" Excluded {found - len(clips)} of {found}: " + ", ".join(f"{n} {why}" for why, n in self.dropped.items()) + "."
            if dialogue and dialogue.failed:
                msg += " Not read: " + "; ".join(f"{p} ({why})" for p, why in dialogue.failed.items() if p in fuzcore.VANILLA or why != "not in the Data folder")
            if with_text < len(clips) and not data and not texts:
                msg += " Set the game Data folder or a words list to fill in the rest."
            return msg + " Double-click a line to hear it."

        self._start(work, "scan")

    def convert(self, everything=True):
        if self.busy:
            return
        if not self.tool["ffmpeg"]:
            messagebox.showerror("FUZ converter", "ffmpeg is not installed.\nUbuntu: sudo apt install ffmpeg")
            return
        if not self.clips:
            self.scan()
            return
        if everything:
            chosen = self.clips
        else:
            chosen = self._selected()
            if not chosen:
                self.status.set("Select the lines to convert first (Ctrl or Shift + click), or use Convert all.")
                return
        fmt, overwrite = self.fmt.get(), self.overwrite.get()
        to_meta, to_txt = self.to_meta.get(), self.to_txt.get()
        # Output settings may have changed since the scan; use the ones shown now.
        out = self._target_dir()
        fuzcore.retarget(self.clips, self.scanned_folder, fmt, out, bool(out) and not self.keep_tree.get())
        self.progress.configure(maximum=len(chosen), value=0)

        def work():
            self.events.put(("status", f"Converting {len(chosen)} files..."))
            convert_all(chosen, fmt, overwrite, os.cpu_count() or 4, self.tool,
                        on_done=lambda c: self.events.put(("row", c)), should_stop=self.stop.is_set)
            saved = self._write_words(self.clips, to_meta, to_txt)
            failed = sum(1 for c in chosen if c.status.startswith("failed"))
            odd = sum(1 for c in chosen if c.seconds and not (fuzcore.MIN_SECONDS <= c.seconds <= fuzcore.MAX_SECONDS))
            no_text = sum(1 for c in chosen if not c.text)
            parts = [f"Converted {len(chosen) - failed} of {len(chosen)}"]
            if failed:
                parts.append(f"{failed} failed (in red)")
            if odd:
                parts.append(f"{odd} outside {fuzcore.MIN_SECONDS:g}-{fuzcore.MAX_SECONDS:g} s, which voicetrain skips (brown)")
            if no_text:
                parts.append(f"{no_text} without words, which voicetrain skips")
            if saved:
                parts.append(f"Words saved to {saved}")
            return ". ".join(parts) + "."

        self._start(work, "convert")

    # ------------------------------------------------------------- listening
    def stop_playing(self):
        if self.player and self.player.poll() is None:
            self.player.terminate()
        self.player = None

    def play(self):
        sel = self._selected()
        if not sel:
            return
        c = sel[0]
        self.stop_playing()
        player = None
        if self.tool["ffplay"]:
            player = [self.tool["ffplay"], "-nodisp", "-autoexit", "-loglevel", "quiet"]
        elif self.tool["paplay"]:
            player = [self.tool["paplay"]]
        elif self.tool["aplay"]:
            player = [self.tool["aplay"], "-q"]
        if not player:
            self.status.set("No player found (ffplay, paplay or aplay).")
            return
        path = c.out if c.out.is_file() else None
        if path is None or player[0] != self.tool["ffplay"]:
            try:
                tmp = Path(tempfile.gettempdir()) / "fuzconvert-preview.wav"
                fuzcore.decode_to_wav(c.src, tmp, self.tool)
                path = tmp
            except (fuzcore.FuzError, OSError) as e:
                self.status.set(f"Cannot play {c.src.name}: {e}")
                return
        self.player = subprocess.Popen(player + [str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.status.set(f"Playing {c.src.name}: {c.text or '(no words)'}")

    # ------------------------------------------------------------- the words
    def edit_text(self):
        sel = self._selected()
        if not sel:
            return
        c = sel[0]
        win = tk.Toplevel(self.root)
        win.title(c.src.name)
        win.transient(self.root)
        ttk.Label(win, text="The exact words spoken in this clip:", padding=6).pack(anchor="w")
        raw = c.extra.get("raw", "")
        if raw and raw != c.text:
            ttk.Label(win, text=f"The line as written: {raw}", padding=(6, 0), wraplength=600,
                      style="Hint.TLabel").pack(anchor="w")
        c_ = self.colors
        win.configure(background=c_["bg"])
        box = tk.Text(win, width=80, height=4, wrap="word", background=c_["field"], foreground=c_["fg"],
                      insertbackground=c_["fg"], selectbackground=c_["select"], selectforeground=c_["select_fg"],
                      highlightbackground=c_["border"], highlightcolor=c_["select"], relief="flat")
        box.insert("1.0", c.text or c.extra.get("raw", ""))
        box.pack(fill="both", expand=True, padx=6)
        box.focus_set()

        def save(_e=None):
            c.text = fuzcore.one_line(box.get("1.0", "end"))
            c.text_from = "edited" if c.text else ""
            self._row(c)
            if c.out.is_file():
                self._write_words([c], self.to_meta.get(), self.to_txt.get())
            win.destroy()
            return "break"

        buttons = ttk.Frame(win, padding=6)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Play", command=self.play).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="OK", command=save).pack(side="right", padx=6)
        box.bind("<Return>", save)
        win.bind("<Escape>", lambda e: win.destroy())

    @staticmethod
    def _write_words(clips, to_meta, to_txt):
        """Write the words in the form ticked; a description of what was written, or ""."""
        done = []
        if to_meta:
            written = fuzcore.write_metadata(clips)
            if written:
                done.append(f"{len(written)} metadata.csv")
        if to_txt:
            n = fuzcore.write_txt_files(clips)
            if n:
                done.append(f"{n} .txt files")
        return " and ".join(done)

    def save_words(self):
        if not (self.to_meta.get() or self.to_txt.get()):
            self.status.set("Tick metadata.csv or .txt per clip, then Save to.")
            return
        saved = self._write_words(self.clips, self.to_meta.get(), self.to_txt.get())
        if saved:
            self.status.set(f"Saved the words to {saved}.")
        else:
            self.status.set("Nothing to save yet: words are saved for converted clips that have words.")

    def open_output(self):
        target = self._target_dir() or self.folder.get()
        if target:
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run():
    root = tk.Tk()
    App(root)
    root.mainloop()
