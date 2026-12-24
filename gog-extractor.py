#!/usr/bin/env python3
"""GOG Extractor – einfache GUI zum Entpacken von GOG-Installern unter Linux.

Windows-Installer (setup_*.exe, inkl. zugehöriger .bin-Dateien) -> innoextract
Linux-Installer   (*.sh, MojoSetup/makeself)                    -> unzip
"""
import json
import os
import queue
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

APP = "GOG Extractor"
# Wird beim Paketbau (PKGBUILD, appimage/build.sh) durch pkgver ersetzt.
VERSION = None
REPO = "Schnubbirunkel/gog-extractor"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"


def app_version():
    if VERSION:
        return VERSION
    # Direkt aus dem Git-Checkout gestartet: Version aus der PKGBUILD daneben
    try:
        here = os.path.dirname(os.path.realpath(__file__))
        with open(os.path.join(here, "PKGBUILD"), encoding="utf-8") as f:
            m = re.search(r"^pkgver=([^\s]+)", f.read(), re.M)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def install_kind():
    """appimage, pacman oder source (Skript direkt gestartet)."""
    if os.environ.get("APPIMAGE"):
        return "appimage"
    if os.path.realpath(sys.argv[0]) == "/usr/bin/gog-extractor" and shutil.which("pacman"):
        return "pacman"
    return "source"


def _ssl_context():
    ctx = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    if not (paths.cafile and os.path.exists(paths.cafile)) and \
            not (paths.capath and os.path.isdir(paths.capath)):
        # z. B. im AppImage: Zertifikate des Systems suchen
        for ca in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                   "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem"):
            if os.path.exists(ca):
                ctx.load_verify_locations(ca)
                break
    return ctx


def _open_url(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": "gog-extractor-updater", "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def latest_release():
    """Neuester Release als (version, {asset_name: url}, html_url)."""
    with _open_url(f"https://api.github.com/repos/{REPO}/releases/latest") as r:
        data = json.load(r)
    ver = data.get("tag_name", "").lstrip("v")
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    return ver, assets, data.get("html_url") or RELEASES_URL


def download(url, dest, progress=None):
    with _open_url(url, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done * 100 // total)


def download_dir():
    """XDG-Download-Ordner des Nutzers, sonst ~/Downloads, sonst das Home-Verzeichnis."""
    home = os.path.expanduser("~")
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    try:
        with open(os.path.join(cfg, "user-dirs.dirs"), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("XDG_DOWNLOAD_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"')
                    val = val.replace("${HOME}", home).replace("$HOME", home)
                    val = os.path.expanduser(val)
                    if os.path.isdir(val) and os.path.realpath(val) != os.path.realpath(home):
                        return val
    except OSError:
        pass
    fallback = os.path.join(home, "Downloads")
    return fallback if os.path.isdir(fallback) else home


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "gog-extractor", "config.json")


def load_config():
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data):
    path = config_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass  # Einstellung gilt dann nur für diese Sitzung


def system_prefers_dark():
    """Farbschema des Desktops: XDG-Portal (KDE, GNOME, …), sonst GNOME-Einstellung."""
    def ask(*cmd):
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL, text=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return p.stdout if p.returncode == 0 else ""

    m = re.search(r"uint32 (\d+)", ask(
        "gdbus", "call", "--session", "--timeout", "1",
        "--dest", "org.freedesktop.portal.Desktop",
        "--object-path", "/org/freedesktop/portal/desktop",
        "--method", "org.freedesktop.portal.Settings.Read",
        "org.freedesktop.appearance", "color-scheme"))
    if m and m.group(1) != "0":  # 0 = keine Vorgabe, 1 = dunkel, 2 = hell
        return m.group(1) == "1"
    return "prefer-dark" in ask("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} B" if unit == "B" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024


def kind_of(path):
    p = path.lower()
    if p.endswith(".exe"):
        return "exe"
    if p.endswith(".sh"):
        return "sh"
    return None


class App(tk.Tk):
    # Ruhige, neutrale Farben; ein einziger gedeckter Akzent für die Hauptaktion.
    # accent ist die Füllfarbe, accent_text der Akzent für Schrift und Linien.
    LIGHT = {
        "bg": "#f3f3f1",
        "surface": "#ffffff",
        "border": "#d6d5d1",
        "border_hover": "#bebdb8",
        "border_disabled": "#e2e1dd",
        "text": "#1e1e1c",
        "muted": "#6b6a66",
        "disabled": "#a9a8a3",
        "hover": "#ecebe7",
        "press": "#e6e5e1",
        "track": "#e4e3df",
        "accent": "#3d6650",
        "accent_hover": "#34594a",
        "accent_press": "#2c4c3e",
        "accent_disabled": "#a7b8ad",
        "on_accent": "#ffffff",
        "on_accent_disabled": "#eef2ef",
        "accent_text": "#3d6650",
        "accent_text_hover": "#34594a",
        "error": "#a33a2c",
        "select": "#dfe7e1",
        "log_bg": "#fafaf8",
        "note": "#eef2ee",
        "note_border": "#c9d6cc",
    }
    DARK = {
        "bg": "#1f1f1d",
        "surface": "#292927",
        "border": "#41403d",
        "border_hover": "#5a5954",
        "border_disabled": "#343431",
        "text": "#e6e5e1",
        "muted": "#a3a29c",
        "disabled": "#6e6d68",
        "hover": "#343431",
        "press": "#3b3b38",
        "track": "#343431",
        "accent": "#426f57",
        "accent_hover": "#4b7c62",
        "accent_press": "#385f4b",
        "accent_disabled": "#2f3d35",
        "on_accent": "#ffffff",
        "on_accent_disabled": "#7f8d85",
        "accent_text": "#8fbfa3",
        "accent_text_hover": "#abd3bb",
        "error": "#e78f80",
        "select": "#37493e",
        "log_bg": "#191917",
        "note": "#26302a",
        "note_border": "#3e5145",
    }
    THEMES = (("system", "Wie System"), ("light", "Hell"), ("dark", "Dunkel"))

    def __init__(self):
        super().__init__()
        self.title(APP)
        self.geometry("880x700")
        self.minsize(680, 480)
        self.files = []
        self.proc = None
        self.cancelled = False
        self.q = queue.Queue()

        # Ziel: automatisch neben der Installer-Datei, bis der Nutzer selbst etwas wählt
        self.auto_target = True
        self._auto_value = ""
        self.target = tk.StringVar(value="")
        self.target_hint = tk.StringVar()
        self.subdir = tk.BooleanVar(value=True)
        self.gog = tk.BooleanVar(value=True)
        self.no_temp = tk.BooleanVar(value=True)
        self.only_game = tk.BooleanVar(value=False)

        self.config_data = load_config()
        theme = self.config_data.get("theme")
        if theme not in dict(self.THEMES):
            theme = "system"
        self.theme = tk.StringVar(value=theme)

        self._fonts()
        self._style()
        self._build()
        self._style_widgets()
        self._refresh_target()
        self._check_deps()
        self.update_info = None
        self.after(100, self._poll)
        self.after(1500, lambda: self.check_updates(True))
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- UI ----------
    def _fonts(self):
        base = tkfont.nametofont("TkDefaultFont")
        if base.actual("size") < 10:
            base.configure(size=10)
        for name in ("TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=base.actual("family"), size=base.actual("size"))
        size = base.actual("size")
        self.f_title = base.copy()
        self.f_title.configure(size=size + 4, weight="bold")
        self.f_section = base.copy()
        self.f_section.configure(weight="bold")
        self.f_small = base.copy()
        self.f_small.configure(size=max(size - 1, 8))
        self.f_mono = tkfont.nametofont("TkFixedFont").copy()
        self.f_mono.configure(size=max(size - 1, 8))

    def _style(self):
        choice = self.theme.get()
        dark = system_prefers_dark() if choice == "system" else choice == "dark"
        c = self.C = self.DARK if dark else self.LIGHT
        self.configure(bg=c["bg"])
        base = tkfont.nametofont("TkDefaultFont")

        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=c["bg"], foreground=c["text"], bordercolor=c["border"],
                    lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["border"],
                    focuscolor=c["accent_text"], selectbackground=c["select"],
                    selectforeground=c["text"], insertcolor=c["text"],
                    arrowcolor=c["muted"], font=base)
        # Ersetzt die hellen Vorgaben von "clam" für Hover und deaktivierte Elemente
        s.map(".", background=[("disabled", c["bg"]), ("active", c["hover"])],
              foreground=[("disabled", c["disabled"])],
              selectbackground=[("!focus", c["select"])],
              selectforeground=[("!focus", c["text"])])
        s.configure("TFrame", background=c["bg"])
        s.configure("Card.TFrame", background=c["surface"], bordercolor=c["border"],
                    relief="solid", borderwidth=1)
        s.configure("TLabel", background=c["bg"], foreground=c["text"])
        s.configure("Title.TLabel", font=self.f_title)
        s.configure("Section.TLabel", font=self.f_section)
        s.configure("Muted.TLabel", foreground=c["muted"], font=self.f_small)
        s.configure("Card.TLabel", background=c["surface"])
        s.configure("CardMuted.TLabel", background=c["surface"], foreground=c["muted"])
        s.configure("Status.TLabel", foreground=c["muted"], font=self.f_small)
        s.configure("Note.TFrame", background=c["note"], bordercolor=c["note_border"],
                    relief="solid", borderwidth=1)
        s.configure("Note.TLabel", background=c["note"])

        s.configure("TButton", padding=(12, 5), background=c["surface"], bordercolor=c["border"],
                    lightcolor=c["surface"], darkcolor=c["surface"])
        s.map("TButton",
              background=[("disabled", c["bg"]), ("pressed", c["press"]), ("active", c["hover"])],
              lightcolor=[("pressed", c["press"]), ("active", c["hover"])],
              darkcolor=[("pressed", c["press"]), ("active", c["hover"])],
              bordercolor=[("disabled", c["border_disabled"]),
                           ("active", c["border_hover"])],
              foreground=[("disabled", c["disabled"])])
        s.configure("Accent.TButton", background=c["accent"], foreground=c["on_accent"],
                    bordercolor=c["accent"], lightcolor=c["accent"], darkcolor=c["accent"],
                    font=self.f_section)
        s.map("Accent.TButton",
              background=[("disabled", c["accent_disabled"]), ("pressed", c["accent_press"]),
                          ("active", c["accent_hover"])],
              lightcolor=[("disabled", c["accent_disabled"]), ("pressed", c["accent_press"]),
                          ("active", c["accent_hover"])],
              darkcolor=[("disabled", c["accent_disabled"]), ("pressed", c["accent_press"]),
                         ("active", c["accent_hover"])],
              bordercolor=[("disabled", c["accent_disabled"])],
              foreground=[("disabled", c["on_accent_disabled"])])
        s.configure("Link.TButton", padding=(4, 2), background=c["bg"],
                    foreground=c["accent_text"],
                    bordercolor=c["bg"], lightcolor=c["bg"], darkcolor=c["bg"], font=self.f_small)
        s.map("Link.TButton",
              background=[("active", c["bg"])], lightcolor=[("active", c["bg"])],
              darkcolor=[("active", c["bg"])], foreground=[("disabled", c["bg"]),
                                                            ("active", c["accent_text_hover"])])
        s.configure("Link.TMenubutton", width=0, padding=(4, 2), background=c["bg"],
                    foreground=c["accent_text"], bordercolor=c["bg"], lightcolor=c["bg"],
                    darkcolor=c["bg"], arrowcolor=c["accent_text"], arrowsize=4, font=self.f_small)
        s.map("Link.TMenubutton", background=[("active", c["bg"])],
              foreground=[("active", c["accent_text_hover"])])

        s.configure("TEntry", fieldbackground=c["surface"], bordercolor=c["border"],
                    lightcolor=c["surface"], darkcolor=c["surface"], padding=(6, 4))
        s.map("TEntry", bordercolor=[("focus", c["accent_text"])],
              lightcolor=[("focus", c["accent_text"])])
        s.configure("TCheckbutton", background=c["bg"], indicatorbackground=c["surface"],
                    indicatorforeground=c["accent_text"], padding=(0, 3))
        s.map("TCheckbutton", background=[("active", c["bg"])],
              indicatorbackground=[("pressed", c["select"]), ("active", c["surface"])])

        s.configure("Treeview", background=c["surface"], fieldbackground=c["surface"],
                    bordercolor=c["surface"], lightcolor=c["surface"], darkcolor=c["surface"],
                    rowheight=int(base.actual("size") * 2.6))
        s.map("Treeview", background=[("selected", c["select"])],
              foreground=[("selected", c["text"])])
        s.configure("Treeview.Heading", background=c["surface"], foreground=c["muted"],
                    bordercolor=c["border"], lightcolor=c["surface"], darkcolor=c["surface"],
                    relief="flat", font=self.f_small, padding=(6, 4))
        s.map("Treeview.Heading", background=[("active", c["surface"])])
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        s.configure("TScrollbar", background=c["bg"], troughcolor=c["surface"],
                    bordercolor=c["surface"], lightcolor=c["bg"], darkcolor=c["bg"],
                    arrowcolor=c["muted"], gripcount=0)
        s.configure("Horizontal.TProgressbar", background=c["accent"], troughcolor=c["track"],
                    bordercolor=c["track"], lightcolor=c["accent"], darkcolor=c["accent"],
                    thickness=4)

    def _style_widgets(self):
        """Färbt die klassischen Tk-Widgets, die ttk-Styles nicht erreichen."""
        c = self.C
        self.log.configure(bg=c["log_bg"], fg=c["text"], selectbackground=c["select"],
                           selectforeground=c["text"], insertbackground=c["text"])
        self.log.tag_configure("ok", foreground=c["accent_text"])
        self.log.tag_configure("err", foreground=c["error"])
        self.log.tag_configure("cmd", foreground=c["muted"])
        menu = {"background": c["surface"], "foreground": c["text"],
                "activeBackground": c["select"], "activeForeground": c["text"],
                "selectColor": c["accent_text"]}
        self.theme_menu.configure(**{k.lower(): v for k, v in menu.items()})
        for k, v in menu.items():  # Menüs, die Tk in den Dateidialogen selbst anlegt
            self.option_add(f"*Menu.{k}", v)
        self._style_file_dialogs()

    def _style_file_dialogs(self):
        """Tk malt die Dateiliste seiner Dialoge fest in Schwarz auf Weiß; hier folgt sie dem Theme."""
        try:
            # Tk hebt die Dialogfenster auf; beim nächsten Öffnen entstehen sie neu.
            self.tk.eval("destroy .__tk_filedialog .__tk_choosedir")
            self.tk.eval("""
                if {![llength [info commands ::gogIconList]]} {
                    auto_load ::tk::IconList
                    oo::class create ::gogIconList {
                        method Create {} {
                            next
                            my variable canvas fill
                            set fill [ttk::style lookup Treeview -foreground]
                            $canvas configure -background \
                                [ttk::style lookup Treeview -fieldbackground]
                        }
                    }
                    oo::define ::tk::IconList mixin ::gogIconList
                }
            """)
        except tk.TclError:
            pass  # andere Tk-Version: Dialoge bleiben hell, funktionieren aber

    def set_theme(self):
        self._style()
        self._style_widgets()
        self.config_data["theme"] = self.theme.get()
        save_config(self.config_data)

    def _build(self):
        root = ttk.Frame(self, padding=(20, 16, 20, 10))
        root.pack(fill="both", expand=True)
        self.status = tk.StringVar(value="Bereit")
        ttk.Label(root, textvariable=self.status, style="Status.TLabel").pack(
            side="bottom", fill="x", pady=(8, 0))

        # Kopf
        head = ttk.Frame(root)
        head.pack(fill="x")
        ttk.Label(head, text=APP, style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="GOG-Installer ohne Wine entpacken", style="Muted.TLabel") \
            .pack(side="left", padx=(10, 0), pady=(5, 0))
        self.btn_check = ttk.Button(head, text="Nach Updates suchen", style="Link.TButton",
                                    cursor="hand2", command=lambda: self.check_updates(False))
        self.btn_check.pack(side="right", pady=(5, 0))
        btn_theme = ttk.Menubutton(head, text="Design", style="Link.TMenubutton", cursor="hand2")
        self.theme_menu = tk.Menu(btn_theme, tearoff=False, relief="flat", borderwidth=1,
                                  activeborderwidth=0)
        for value, text in self.THEMES:
            self.theme_menu.add_radiobutton(label=text, value=value, variable=self.theme,
                                            command=self.set_theme)
        btn_theme.configure(menu=self.theme_menu)
        btn_theme.pack(side="right", padx=(0, 6), pady=(5, 0))
        ver = app_version()
        ttk.Label(head, text=f"Version {ver}" if ver else "", style="Muted.TLabel") \
            .pack(side="right", padx=(0, 6), pady=(5, 0))

        # Hinweis auf neue Version (nur sichtbar, wenn es eine gibt)
        self.upd_bar = ttk.Frame(root, style="Note.TFrame", padding=(12, 8))
        self.upd_text = tk.StringVar()
        ttk.Label(self.upd_bar, textvariable=self.upd_text, style="Note.TLabel").pack(side="left")
        ttk.Button(self.upd_bar, text="Später", command=self.upd_bar.pack_forget) \
            .pack(side="right")
        self.btn_update = ttk.Button(self.upd_bar, text="Aktualisieren", style="Accent.TButton",
                                     command=self.do_update)
        self.btn_update.pack(side="right", padx=6)
        self._upd_anchor = head

        # Installer-Liste
        sec = ttk.Frame(root)
        sec.pack(fill="x", pady=(16, 6))
        ttk.Label(sec, text="Installer", style="Section.TLabel").pack(side="left")
        ttk.Button(sec, text="Leeren", command=self.clear_files).pack(side="right")
        self.btn_remove = ttk.Button(sec, text="Entfernen", command=self.remove_files)
        self.btn_remove.pack(side="right", padx=6)
        ttk.Button(sec, text="Hinzufügen…", command=self.add_files).pack(side="right")

        card = ttk.Frame(root, style="Card.TFrame", padding=1)
        card.pack(fill="both", expand=True)
        cols = ("name", "kind", "size", "dir")
        self.tree = ttk.Treeview(card, columns=cols, show="headings", height=4,
                                 selectmode="extended")
        for col, text, w, anchor, stretch in (
                ("name", "Datei", 260, "w", True), ("kind", "Typ", 80, "w", False),
                ("size", "Größe", 90, "e", False), ("dir", "Ordner", 260, "w", True)):
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=w, minwidth=60, anchor=anchor, stretch=stretch)
        tsb = ttk.Scrollbar(card, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        tsb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Delete>", lambda e: self.remove_files())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_buttons())
        self.empty = ttk.Label(card, style="CardMuted.TLabel", justify="center",
                               text="Noch keine Installer ausgewählt.\n"
                                    "Über „Hinzufügen…“ .exe- oder .sh-Dateien wählen.")
        self.empty.bind("<Double-Button-1>", lambda e: self.add_files())

        # Ziel
        ttk.Label(root, text="Entpacken nach", style="Section.TLabel").pack(anchor="w", pady=(16, 6))
        trow = ttk.Frame(root)
        trow.pack(fill="x")
        self.entry = ttk.Entry(trow, textvariable=self.target)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<KeyRelease>", self._target_typed)
        self.entry.bind("<<Paste>>", lambda e: self.after_idle(self._target_typed))
        ttk.Button(trow, text="Ändern…", command=self.pick_target).pack(side="left", padx=(6, 0))
        ttk.Button(trow, text="Öffnen", command=self.open_target).pack(side="left", padx=(6, 0))
        hrow = ttk.Frame(root)
        hrow.pack(fill="x", pady=(4, 0))
        ttk.Label(hrow, textvariable=self.target_hint, style="Muted.TLabel").pack(side="left")
        self.btn_auto = ttk.Button(hrow, text="Wieder neben der Installer-Datei entpacken",
                                   style="Link.TButton", command=self.reset_target,
                                   cursor="hand2")
        self.btn_auto.pack(side="left", padx=(6, 0))

        # Optionen
        ttk.Label(root, text="Optionen", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        opts = ttk.Frame(root)
        opts.pack(fill="x")
        opts.columnconfigure((0, 1), weight=1, uniform="o")
        for i, (text, var) in enumerate((
                ("Für jeden Installer einen eigenen Unterordner anlegen", self.subdir),
                ("Temporäre Installer-Dateien weglassen (--exclude-temp)", self.no_temp),
                (".bin-Teile und GOG-Galaxy-Daten mit entpacken (--gog)", self.gog),
                (".sh: nur Spieldaten entpacken (data/noarch/game)", self.only_game))):
            ttk.Checkbutton(opts, text=text, variable=var).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 12))

        # Aktionen
        act = ttk.Frame(root)
        act.pack(fill="x", pady=(18, 8))
        self.btn_test = ttk.Button(act, text="Prüfen", command=lambda: self.start("test"))
        self.btn_test.pack(side="left")
        self.btn_list = ttk.Button(act, text="Inhalt anzeigen", command=lambda: self.start("list"))
        self.btn_list.pack(side="left", padx=6)
        self.btn_extract = ttk.Button(act, text="Entpacken", style="Accent.TButton",
                                      command=lambda: self.start("extract"))
        self.btn_extract.pack(side="right")
        self.btn_cancel = ttk.Button(act, text="Abbrechen", command=self.cancel, state="disabled")
        self.btn_cancel.pack(side="right", padx=6)

        pbf = ttk.Frame(root, height=4)
        pbf.pack(fill="x", pady=(0, 12))
        pbf.pack_propagate(False)
        self.pb = ttk.Progressbar(pbf, mode="determinate", value=0)
        self.pb.pack(fill="both", expand=True)

        # Protokoll
        ttk.Label(root, text="Protokoll", style="Section.TLabel").pack(anchor="w", pady=(0, 6))
        logcard = ttk.Frame(root, style="Card.TFrame", padding=1)
        logcard.pack(fill="both", expand=True)
        self.log = tk.Text(logcard, wrap="none", height=8, state="disabled", relief="flat",
                           borderwidth=0, highlightthickness=0, padx=10, pady=8,
                           font=self.f_mono)
        f_head = self.f_mono.copy()
        f_head.configure(weight="bold")
        self.log.tag_configure("head", font=f_head)
        sb = ttk.Scrollbar(logcard, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)


        self._refresh_list()

    def _check_deps(self):
        missing = [b for b in ("innoextract", "unzip") if not shutil.which(b)]
        if missing:
            self.write("Fehlende Programme: " + ", ".join(missing) + "\n"
                       "Installieren mit:  sudo pacman -S " + " ".join(missing) + "\n\n", "err")

    def _update_buttons(self):
        self.btn_remove.configure(state="normal" if self.tree.selection() else "disabled")

    def _refresh_list(self):
        if self.files:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        self._update_buttons()

    # ---------- Dateien ----------
    def add_files(self):
        paths = filedialog.askopenfilenames(
            parent=self, title="GOG-Installer wählen", initialdir=download_dir(),
            filetypes=[("GOG-Installer", "*.exe *.EXE *.sh"), ("Alle Dateien", "*")])
        for p in paths:
            if p in self.files:
                continue
            k = kind_of(p)
            if k is None:
                self.write(f"Übersprungen (unbekannter Typ): {p}\n", "err")
                continue
            try:
                size = human_size(os.path.getsize(p))
            except OSError:
                size = "?"
            self.files.append(p)
            self.tree.insert("", "end", iid=p, values=(
                os.path.basename(p), "Windows" if k == "exe" else "Linux", size,
                os.path.dirname(p)))
        self._refresh_list()
        self._refresh_target()

    def remove_files(self):
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.files.remove(iid)
        self._refresh_list()
        self._refresh_target()

    def clear_files(self):
        self.tree.delete(*self.tree.get_children())
        self.files.clear()
        self._refresh_list()
        self._refresh_target()

    # ---------- Ziel ----------
    def _refresh_target(self):
        if self.auto_target:
            dirs = list(dict.fromkeys(os.path.dirname(p) for p in self.files))
            self._auto_value = dirs[0] if len(dirs) == 1 else ""
            self.target.set(self._auto_value)
            if not dirs:
                self.target_hint.set("Wird neben der jeweiligen Installer-Datei entpackt.")
            elif len(dirs) == 1:
                self.target_hint.set("Ordner der Installer-Datei (automatisch).")
            else:
                self.target_hint.set("Jeder Installer wird in seinem eigenen Ordner entpackt.")
            self.btn_auto.pack_forget()
        else:
            self.target_hint.set("Selbst gewählter Ordner.")
            if not self.btn_auto.winfo_ismapped():
                self.btn_auto.pack(side="left", padx=(6, 0))

    def _target_typed(self, _event=None):
        # Sobald der Nutzer den Pfad selbst ändert, bleibt seine Wahl bestehen.
        if self.auto_target and self.target.get() != self._auto_value:
            self.auto_target = False
            self._refresh_target()

    def pick_target(self):
        start = self.target.get() or (os.path.dirname(self.files[0]) if self.files
                                      else download_dir())
        d = filedialog.askdirectory(parent=self, title="Zielordner wählen", initialdir=start)
        if d:
            self.auto_target = False
            self.target.set(d)
            self._refresh_target()

    def reset_target(self):
        self.auto_target = True
        self._refresh_target()

    def _base_dir(self, path):
        """Ordner, in den ein Installer entpackt wird (ohne Unterordner)."""
        if self.auto_target:
            return os.path.dirname(path)
        return os.path.expanduser(self.target.get().strip())

    def open_target(self):
        if self.auto_target:
            d = os.path.dirname(self.files[0]) if self.files else download_dir()
        else:
            d = os.path.expanduser(self.target.get().strip())
        if os.path.isdir(d) and shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", d])

    # ---------- Ablauf ----------
    def start(self, mode):
        if not self.files:
            messagebox.showinfo(APP, "Bitte zuerst Installer-Dateien hinzufügen.")
            return
        if mode == "extract" and not self.auto_target:
            if not self.target.get().strip():
                messagebox.showinfo(APP, "Bitte einen Zielordner angeben.")
                return
            try:
                os.makedirs(self._base_dir(self.files[0]), exist_ok=True)
            except OSError as e:
                messagebox.showerror(APP, f"Zielordner nicht nutzbar:\n{e}")
                return
        self.cancelled = False
        self._busy(True)
        threading.Thread(target=self._worker, args=(mode, list(self.files)), daemon=True).start()

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def _cmd(self, mode, path):
        k = kind_of(path)
        name = os.path.splitext(os.path.basename(path))[0]
        base = self._base_dir(path)
        dest = os.path.join(base, name) if self.subdir.get() else base
        if k == "exe":
            cmd = ["innoextract"]
            if self.gog.get():
                cmd.append("--gog")
            if mode == "extract":
                cmd += ["-e", "-d", dest]
                if self.no_temp.get():
                    cmd.append("--exclude-temp")
            elif mode == "test":
                cmd.append("-t")
            else:
                cmd.append("-l")
            return cmd + [path], {0}
        # .sh: makeself-Header + angehängtes ZIP; unzip meldet "extra bytes" mit Code 1 -> ok
        if mode == "extract":
            cmd = ["unzip", "-o", path, "-d", dest]
            if self.only_game.get():
                cmd.append("data/noarch/game/*")
        elif mode == "test":
            cmd = ["unzip", "-t", path]
        else:
            cmd = ["unzip", "-l", path]
        return cmd, {0, 1}

    def _worker(self, mode, files):
        ok = fail = 0
        env = dict(os.environ, TERM="dumb", LC_ALL="C")
        for n, path in enumerate(files, 1):
            if self.cancelled:
                break
            cmd, good = self._cmd(mode, path)
            tool = cmd[0]
            if not shutil.which(tool):
                self.q.put(("log", f"\n✗ {tool} ist nicht installiert (sudo pacman -S {tool})\n", "err"))
                fail += 1
                continue
            self.q.put(("status", f"[{n}/{len(files)}] {os.path.basename(path)} …"))
            self.q.put(("log", f"\n{os.path.basename(path)}\n", "head"))
            self.q.put(("log", f"$ {' '.join(cmd)}\n", "cmd"))
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, text=True, errors="replace",
                                             env=env, start_new_session=True)
                for line in self.proc.stdout:
                    self.q.put(("log", line, None))
                rc = self.proc.wait()
            except OSError as e:
                self.q.put(("log", f"Fehler: {e}\n", "err"))
                rc = -1
            if self.cancelled:
                self.q.put(("log", "Abgebrochen.\n", "err"))
                break
            if rc in good:
                ok += 1
                self.q.put(("log", "✓ OK\n", "ok"))
            else:
                fail += 1
                self.q.put(("log", f"✗ Fehlgeschlagen (Exit-Code {rc})\n", "err"))
        self.proc = None
        msg = "Abgebrochen" if self.cancelled else f"Fertig: {ok} erfolgreich, {fail} fehlgeschlagen."
        self.q.put(("done", msg))

    def _poll(self):
        try:
            while True:
                kind, data, *tag = self.q.get_nowait()
                if kind == "log":
                    self.write(data, *tag)
                elif kind == "status":
                    self.status.set(data)
                elif kind == "update":
                    self._update_result(data, *tag)
                elif kind == "updated":
                    self._update_done(data)
                elif kind == "done":
                    self.status.set(data)
                    self._busy(False)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _busy(self, on):
        st = "disabled" if on else "normal"
        for b in (self.btn_extract, self.btn_test, self.btn_list):
            b.configure(state=st)
        self.btn_cancel.configure(state="normal" if on else "disabled")
        if on:
            self.pb.configure(mode="indeterminate")
            self.pb.start(12)
        else:
            self.pb.stop()
            self.pb.configure(mode="determinate", value=0)

    def write(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------- Updates ----------
    def check_updates(self, silent):
        if not app_version():
            if not silent:
                messagebox.showinfo(APP, "Die installierte Version ist unbekannt.")
            return
        self.btn_check.configure(state="disabled")
        if not silent:
            self.status.set("Suche nach Updates …")

        def run():
            try:
                self.q.put(("update", latest_release(), silent))
            except Exception as e:  # Netzwerk, SSL, API-Limit …
                self.q.put(("update", e, silent))
        threading.Thread(target=run, daemon=True).start()

    def _update_result(self, res, silent):
        self.btn_check.configure(state="normal")
        if isinstance(res, Exception):
            if not silent:
                self.status.set("Bereit")
                messagebox.showwarning(APP, f"Update-Prüfung fehlgeschlagen:\n{res}")
            return
        ver, assets, page = res
        if version_tuple(ver) <= version_tuple(app_version()):
            if not silent:
                self.status.set("Bereit")
                messagebox.showinfo(APP, f"Du hast die aktuelle Version ({app_version()}).")
            return
        self.update_info = (ver, assets, page)
        self.upd_text.set(f"Version {ver} ist verfügbar (installiert: {app_version()}).")
        self.btn_update.configure(text="Release-Seite öffnen" if install_kind() == "source"
                                  else "Aktualisieren", state="normal")
        self.upd_bar.pack(fill="x", pady=(12, 0), after=self._upd_anchor)
        self.status.set(f"Version {ver} ist verfügbar")

    def do_update(self):
        ver, assets, page = self.update_info
        kind = install_kind()
        if kind == "appimage":
            name = next((n for n in assets if n.endswith("-x86_64.AppImage")), None)
        elif kind == "pacman":
            name = next((n for n in assets if ".pkg.tar." in n and not n.endswith(".sig")), None)
        else:
            name = None
        if not name:
            if shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", page])
            return
        if self.proc and self.proc.poll() is None:
            messagebox.showinfo(APP, "Bitte warten, bis der laufende Vorgang fertig ist.")
            return
        self.btn_update.configure(state="disabled")
        self._busy(True)
        self.btn_cancel.configure(state="disabled")
        threading.Thread(target=self._update_worker, args=(kind, ver, name, assets[name]),
                         daemon=True).start()

    def _update_worker(self, kind, ver, name, url):
        prog = lambda pct: self.q.put(("status", f"Lade Version {ver} … {pct} %"))
        self.q.put(("log", f"\nUpdate auf Version {ver}\n", "head"))
        try:
            if kind == "appimage":
                target = os.environ["APPIMAGE"]
                tmp = target + ".new"
                self.q.put(("log", f"$ Lade {name}\n", "cmd"))
                download(url, tmp, prog)
                os.chmod(tmp, 0o755)
                os.replace(tmp, target)
                self.q.put(("log", f"✓ {target} ersetzt\n", "ok"))
                self.q.put(("updated", target))
                return
            # pacman: fertiges Paket laden und mit pkexec installieren
            tmpdir = tempfile.mkdtemp(prefix="gog-extractor-")
            pkg = os.path.join(tmpdir, name)
            self.q.put(("log", f"$ Lade {name}\n", "cmd"))
            download(url, pkg, prog)
            cmd = ["pacman", "-U", "--noconfirm", pkg]
            if os.geteuid() != 0:
                if not shutil.which("pkexec"):
                    self.q.put(("log", "pkexec fehlt. Bitte im Terminal ausführen:\n"
                                f"  sudo pacman -U {pkg}\n", "err"))
                    self.q.put(("done", "Update nicht installiert"))
                    return
                cmd = ["pkexec"] + cmd
            self.q.put(("status", "Installiere Update …"))
            self.q.put(("log", "$ " + " ".join(cmd) + "\n", "cmd"))
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, text=True, errors="replace")
            self.q.put(("log", p.stdout, None))
            shutil.rmtree(tmpdir, ignore_errors=True)
            if p.returncode != 0:
                self.q.put(("log", f"✗ Installation fehlgeschlagen (Exit-Code {p.returncode})\n",
                            "err"))
                self.q.put(("done", "Update nicht installiert"))
                return
            self.q.put(("log", "✓ Paket installiert\n", "ok"))
            self.q.put(("updated", "/usr/bin/gog-extractor"))
        except Exception as e:
            if kind == "appimage":
                try:
                    os.remove(os.environ["APPIMAGE"] + ".new")
                except OSError:
                    pass
            self.q.put(("log", f"✗ Update fehlgeschlagen: {e}\n", "err"))
            self.q.put(("done", "Update fehlgeschlagen"))

    def _update_done(self, exe):
        self._busy(False)
        self.upd_bar.pack_forget()
        self.status.set("Update installiert")
        if messagebox.askyesno(APP, "Das Update ist installiert. Jetzt neu starten?"):
            self.destroy()
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("APPIMAGE") and k not in ("APPDIR", "ARGV0", "OWD")}
            os.execve(exe, [exe], env)

    def _on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno(APP, "Es läuft noch ein Vorgang. Abbrechen und beenden?"):
                return
            self.cancel()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
