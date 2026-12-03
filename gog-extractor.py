#!/usr/bin/env python3
"""GOG Extractor – einfache GUI zum Entpacken von GOG-Installern unter Linux.

Windows-Installer (setup_*.exe, inkl. zugehöriger .bin-Dateien) -> innoextract
Linux-Installer   (*.sh, MojoSetup/makeself)                    -> unzip
"""
import os
import queue
import shutil
import signal
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP = "GOG Extractor"


def kind_of(path):
    p = path.lower()
    if p.endswith(".exe"):
        return "exe"
    if p.endswith(".sh"):
        return "sh"
    return None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP)
        self.geometry("820x560")
        self.minsize(640, 420)
        self.files = []
        self.proc = None
        self.cancelled = False
        self.q = queue.Queue()

        self.target = tk.StringVar(value=os.path.expanduser("~/Games"))
        self.subdir = tk.BooleanVar(value=True)
        self.gog = tk.BooleanVar(value=True)
        self.no_temp = tk.BooleanVar(value=True)
        self.only_game = tk.BooleanVar(value=False)

        self._build()
        self._check_deps()
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- UI ----------
    def _build(self):
        pad = {"padx": 8, "pady": 4}

        f1 = ttk.LabelFrame(self, text="Installer-Dateien (.exe / .sh)")
        f1.pack(fill="both", expand=False, **pad)
        self.lst = tk.Listbox(f1, height=6, selectmode="extended")
        self.lst.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        bf = ttk.Frame(f1)
        bf.pack(side="right", fill="y", padx=4)
        ttk.Button(bf, text="Hinzufügen…", command=self.add_files).pack(fill="x", pady=2)
        ttk.Button(bf, text="Entfernen", command=self.remove_files).pack(fill="x", pady=2)
        ttk.Button(bf, text="Leeren", command=self.clear_files).pack(fill="x", pady=2)

        f2 = ttk.LabelFrame(self, text="Ziel")
        f2.pack(fill="x", **pad)
        ttk.Entry(f2, textvariable=self.target).pack(side="left", fill="x", expand=True, padx=4, pady=4)
        ttk.Button(f2, text="Durchsuchen…", command=self.pick_target).pack(side="right", padx=4)

        f3 = ttk.LabelFrame(self, text="Optionen")
        f3.pack(fill="x", **pad)
        ttk.Checkbutton(f3, text="Für jeden Installer eigenen Unterordner anlegen",
                        variable=self.subdir).grid(row=0, column=0, sticky="w", padx=4)
        ttk.Checkbutton(f3, text="GOG-Galaxy-Daten / .bin-Teile mit entpacken (--gog)",
                        variable=self.gog).grid(row=1, column=0, sticky="w", padx=4)
        ttk.Checkbutton(f3, text="Temporäre Installer-Dateien weglassen (--exclude-temp)",
                        variable=self.no_temp).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Checkbutton(f3, text=".sh: nur Spieldaten (data/noarch/game)",
                        variable=self.only_game).grid(row=1, column=1, sticky="w", padx=4)

        f4 = ttk.Frame(self)
        f4.pack(fill="x", **pad)
        self.btn_extract = ttk.Button(f4, text="Entpacken", command=lambda: self.start("extract"))
        self.btn_extract.pack(side="left")
        self.btn_test = ttk.Button(f4, text="Prüfen", command=lambda: self.start("test"))
        self.btn_test.pack(side="left", padx=4)
        self.btn_list = ttk.Button(f4, text="Inhalt anzeigen", command=lambda: self.start("list"))
        self.btn_list.pack(side="left")
        self.btn_cancel = ttk.Button(f4, text="Abbrechen", command=self.cancel, state="disabled")
        self.btn_cancel.pack(side="left", padx=4)
        self.btn_open = ttk.Button(f4, text="Zielordner öffnen", command=self.open_target)
        self.btn_open.pack(side="right")

        self.pb = ttk.Progressbar(self, mode="indeterminate")
        self.pb.pack(fill="x", **pad)

        f5 = ttk.Frame(self)
        f5.pack(fill="both", expand=True, **pad)
        self.log = tk.Text(f5, wrap="none", height=10, state="disabled")
        sb = ttk.Scrollbar(f5, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

        self.status = tk.StringVar(value="Bereit.")
        ttk.Label(self, textvariable=self.status, anchor="w").pack(fill="x", padx=8, pady=(0, 6))

    def _check_deps(self):
        missing = [b for b in ("innoextract", "unzip") if not shutil.which(b)]
        if missing:
            self.write("Fehlende Programme: " + ", ".join(missing) + "\n"
                       "Installieren mit:  sudo pacman -S " + " ".join(missing) + "\n\n")

    # ---------- Dateien ----------
    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="GOG-Installer wählen",
            initialdir=os.path.expanduser("~/Downloads"),
            filetypes=[("GOG-Installer", "*.exe *.sh *.EXE"), ("Alle Dateien", "*")])
        for p in paths:
            if p not in self.files:
                if kind_of(p) is None:
                    self.write(f"Übersprungen (unbekannter Typ): {p}\n")
                    continue
                self.files.append(p)
                self.lst.insert("end", p)

    def remove_files(self):
        for i in reversed(self.lst.curselection()):
            self.lst.delete(i)
            del self.files[i]

    def clear_files(self):
        self.lst.delete(0, "end")
        self.files.clear()

    def pick_target(self):
        d = filedialog.askdirectory(title="Zielordner wählen", initialdir=self.target.get())
        if d:
            self.target.set(d)

    def open_target(self):
        d = self.target.get()
        if os.path.isdir(d) and shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", d])

    # ---------- Ablauf ----------
    def start(self, mode):
        if not self.files:
            messagebox.showinfo(APP, "Bitte zuerst Installer-Dateien hinzufügen.")
            return
        if mode == "extract":
            try:
                os.makedirs(self.target.get(), exist_ok=True)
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
        dest = os.path.join(self.target.get(), name) if self.subdir.get() else self.target.get()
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
                self.q.put(("log", f"\n✗ {tool} ist nicht installiert (sudo pacman -S {tool})\n"))
                fail += 1
                continue
            self.q.put(("status", f"[{n}/{len(files)}] {os.path.basename(path)} …"))
            self.q.put(("log", f"\n=== {path}\n$ {' '.join(cmd)}\n"))
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, text=True, errors="replace",
                                             env=env, start_new_session=True)
                for line in self.proc.stdout:
                    self.q.put(("log", line))
                rc = self.proc.wait()
            except OSError as e:
                self.q.put(("log", f"Fehler: {e}\n"))
                rc = -1
            if self.cancelled:
                self.q.put(("log", "Abgebrochen.\n"))
                break
            if rc in good:
                ok += 1
                self.q.put(("log", "✓ OK\n"))
            else:
                fail += 1
                self.q.put(("log", f"✗ Fehlgeschlagen (Exit-Code {rc})\n"))
        self.proc = None
        msg = "Abgebrochen." if self.cancelled else f"Fertig: {ok} erfolgreich, {fail} fehlgeschlagen."
        self.q.put(("done", msg))

    def _poll(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "log":
                    self.write(data)
                elif kind == "status":
                    self.status.set(data)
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
        self.pb.start(12) if on else self.pb.stop()

    def write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno(APP, "Es läuft noch ein Vorgang. Abbrechen und beenden?"):
                return
            self.cancel()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
