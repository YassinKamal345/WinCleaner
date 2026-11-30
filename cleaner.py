"""
WinCleaner 2.0 — limpiador de Windows con interfaz tkinter.

Solo usa la librería estándar de Python.
"""
import ctypes
import fnmatch
import glob
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

APP_VERSION = "2.0"
IS_WIN = sys.platform == "win32"

# ── Paleta ───────────────────────────────────────────────────────────────────
BG        = "#0e1016"
SURFACE   = "#171a23"
SURFACE2  = "#1f2330"
SURFACE3  = "#2a2f40"
BORDER    = "#2a2f40"
ACCENT    = "#4f8ef7"
ACCENT_HI = "#6ba3ff"
OK        = "#3dd68c"
WARNING   = "#f7c94f"
DANGER    = "#f7604f"
TEXT      = "#e8eaf0"
TEXT_DIM  = "#8a91a3"
TEXT_MUTE = "#5c6374"

SCALE = 1.0  # se recalcula según los DPI al arrancar


def S(px: float) -> int:
    return int(round(px * SCALE))


# ── Rutas del sistema ────────────────────────────────────────────────────────
WINDIR      = os.environ.get("WINDIR", r"C:\Windows")
SYSTEM_ROOT = os.environ.get("SystemDrive", "C:") + "\\"
LOCAL       = os.environ.get("LOCALAPPDATA", "")
PROGRAMDATA = os.environ.get("ProgramData", r"C:\ProgramData")
USER_TEMP   = os.environ.get("TEMP", os.path.join(LOCAL, "Temp"))

HOUR = 3600
DAY = 24 * HOUR
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


@dataclass
class Target:
    key: str
    icon: str
    title: str
    desc: str
    paths: list = field(default_factory=list)   # admite comodines glob
    min_age: int = 0          # no borrar archivos más nuevos que esto (segundos)
    patterns: tuple = ()      # si hay patrones, solo se borran esos archivos
    default: bool = True
    admin: bool = False       # necesita admin para ser efectivo
    warn: str = ""
    kind: str = "dir"         # "dir" | "recycle"


def _browser_cache_paths() -> list:
    paths = []
    chromium = [r"Google\Chrome", r"Microsoft\Edge", r"BraveSoftware\Brave-Browser",
                "Vivaldi", "Chromium"]
    for browser in chromium:
        profiles = os.path.join(LOCAL, browser, "User Data", "*")
        for sub in (r"Cache\Cache_Data", "Code Cache", "GPUCache"):
            paths.append(os.path.join(profiles, sub))
    paths.append(os.path.join(LOCAL, r"Mozilla\Firefox\Profiles\*\cache2"))
    return paths


# Iconos: fuente "Segoe Fluent Icons" (Win11) / "Segoe MDL2 Assets" (Win10)
TARGETS = [
    Target("temp", "\uE8B7", "Archivos temporales",
           "Temp de usuario y de Windows (se respetan las últimas 24 h)",
           [USER_TEMP, os.path.join(LOCAL, "Temp"), os.path.join(WINDIR, "Temp")],
           min_age=DAY),
    Target("recycle", "\uE74D", "Papelera de reciclaje",
           "Vacía la papelera de todas las unidades", kind="recycle"),
    Target("browser", "\uE774", "Caché de navegadores",
           "Chrome, Edge, Brave, Vivaldi y Firefox (cierra el navegador antes)",
           _browser_cache_paths()),
    Target("crash", "\uEBE8", "Volcados y errores",
           "Informes WER, minidumps y volcados de fallos",
           [os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportArchive"),
            os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportQueue"),
            os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\Temp"),
            os.path.join(LOCAL, "CrashDumps"),
            os.path.join(LOCAL, r"Microsoft\Windows\WER"),
            os.path.join(WINDIR, "Minidump"),
            os.path.join(WINDIR, "LiveKernelReports")],
           admin=True),
    Target("wu", "\uE895", "Caché de Windows Update",
           "Descargas de actualizaciones ya instaladas (más de 3 días)",
           [os.path.join(WINDIR, r"SoftwareDistribution\Download")],
           min_age=3 * DAY, admin=True),
    Target("logs", "\uE9F9", "Logs del sistema",
           "Archivos .log/.etl de Windows con más de 7 días",
           [os.path.join(WINDIR, "Logs"), os.path.join(WINDIR, "Panther")],
           min_age=7 * DAY, patterns=("*.log", "*.etl", "*.old", "*.bak", "*.lo_"),
           admin=True),
    Target("shader", "\uE7FC", "Caché de shaders (GPU)",
           "DirectX / NVIDIA / AMD. Se regenera; los juegos pueden tardar al abrir",
           [os.path.join(LOCAL, "D3DSCache"),
            os.path.join(LOCAL, r"NVIDIA\DXCache"),
            os.path.join(LOCAL, r"NVIDIA\GLCache"),
            os.path.join(LOCAL, r"AMD\DxCache"),
            os.path.join(LOCAL, r"AMD\DxcCache")],
           default=False),
    Target("prefetch", "\uEC4A", "Prefetch de Windows",
           "No acelera el PC: Windows lo regenera y el próximo arranque será más lento",
           [os.path.join(WINDIR, "Prefetch")],
           patterns=("*.pf",), default=False, admin=True, warn="No recomendado"),
]
# NOTA: C:\Windows\inf se eliminó a propósito. Contiene los .inf de los
# controladores; borrarlos rompe la instalación de dispositivos.


# ── Utilidades del sistema ───────────────────────────────────────────────────
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Relanza el programa elevado. Devuelve True si UAC lo aceptó."""
    script = os.path.abspath(sys.argv[0])
    if getattr(sys, "frozen", False):          # .exe de PyInstaller
        exe = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        exe = sys.executable
        pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pythonw):            # sin ventana de consola
            exe = pythonw
        # list2cmdline entrecomilla rutas con espacios ("Python Cleaner")
        params = subprocess.list2cmdline([script] + sys.argv[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", exe, params, os.path.dirname(script), 1)
    return rc > 32


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.2f} TB"


def _is_reparse(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def dir_size(path: str, stop: threading.Event = None) -> int:
    """Tamaño de una carpeta sin seguir junctions/symlinks (evita contar doble)."""
    total = 0
    stack = [path]
    while stack:
        if stop is not None and stop.is_set():
            break
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if e.is_dir(follow_symlinks=False):
                            if not _is_reparse(st):
                                stack.append(e.path)
                        else:
                            total += st.st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


@dataclass
class Stats:
    files: int = 0
    bytes: int = 0
    in_use: int = 0
    denied: int = 0
    recent: int = 0
    other: int = 0
    samples: list = field(default_factory=list)

    def fail(self, exc: OSError, path: str):
        if isinstance(exc, FileNotFoundError):
            return  # ya no existe: no es un fallo
        winerr = getattr(exc, "winerror", None)
        if winerr in (32, 33):                     # sharing / lock violation
            self.in_use += 1
            why = "en uso por otro programa"
        elif winerr == 5 or isinstance(exc, PermissionError):
            self.denied += 1
            why = "acceso denegado"
        else:
            self.other += 1
            why = exc.strerror or str(exc)
        if len(self.samples) < 5:
            self.samples.append((path, why))

    @property
    def skipped(self) -> int:
        return self.in_use + self.denied + self.other

    def merge(self, o: "Stats"):
        self.files += o.files
        self.bytes += o.bytes
        self.in_use += o.in_use
        self.denied += o.denied
        self.recent += o.recent
        self.other += o.other


def _remove_file(path: str):
    try:
        os.unlink(path)
    except PermissionError as e:
        if getattr(e, "winerror", None) in (32, 33):
            raise
        # Puede ser un archivo de solo lectura: quitar el atributo y reintentar
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)


def process_tree(root: str, stats: Stats, stop: threading.Event, *,
                 dry: bool, min_age: int = 0, patterns: tuple = ()):
    """Recorre root archivo a archivo. Si dry=False los elimina.

    A diferencia de shutil.rmtree, un archivo bloqueado no impide borrar
    el resto de la carpeta, y cada omisión se clasifica por motivo.
    """
    now = time.time()
    stack = [root]
    dirs = []
    while stack:
        if stop.is_set():
            return
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError as e:
            stats.fail(e, current)
            continue
        for entry in entries:
            if stop.is_set():
                return
            try:
                st = entry.stat(follow_symlinks=False)
                if entry.is_dir(follow_symlinks=False):
                    if not _is_reparse(st):           # nunca entrar en junctions
                        stack.append(entry.path)
                        dirs.append(entry.path)
                    continue
                if patterns and not any(fnmatch.fnmatch(entry.name.lower(), p)
                                        for p in patterns):
                    continue
                if min_age and now - max(st.st_mtime, st.st_ctime) < min_age:
                    stats.recent += 1
                    continue
                if not dry:
                    _remove_file(entry.path)
                stats.files += 1
                stats.bytes += st.st_size
            except OSError as e:
                stats.fail(e, entry.path)
    if not dry and not patterns:
        for d in reversed(dirs):     # hijos antes que padres
            try:
                os.rmdir(d)          # solo si quedó vacía
            except OSError:
                pass


def resolve_paths(targets: list) -> dict:
    """Expande comodines, descarta lo que no existe y quita duplicados
    (p. ej. %TEMP% y %LOCALAPPDATA%\\Temp son la misma carpeta)."""
    seen = set()
    out = {}
    for t in targets:
        found = []
        for p in t.paths:
            matches = glob.glob(p) if any(c in p for c in "*?") else [p]
            for m in matches:
                if not os.path.isdir(m):
                    continue
                key = os.path.normcase(os.path.realpath(m))
                if key in seen:
                    continue
                seen.add(key)
                found.append(m)
        out[t.key] = found
    return out


# Papelera de reciclaje
class SHQUERYRBINFO(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
    _fields_ = [("cbSize", ctypes.c_uint32),
                ("i64Size", ctypes.c_longlong),
                ("i64NumItems", ctypes.c_longlong)]


def recycle_bin_info() -> tuple:
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if hr == 0:
            return info.i64Size, info.i64NumItems
    except Exception:
        pass
    return 0, 0


def empty_recycle_bin() -> bool:
    try:
        fn = ctypes.windll.shell32.SHEmptyRecycleBinW
        fn.restype = ctypes.c_long
        hr = fn(None, None, 0x0007)  # sin confirmación, sin progreso, sin sonido
        return hr == 0 or (hr & 0xFFFFFFFF) == 0x8000FFFF  # 0x8000FFFF = ya vacía
    except Exception:
        return False


# Unidades
DRIVE_TYPES = {2: "Extraíble", 3: "Local", 4: "Red", 6: "RAM"}


def list_drives() -> list:
    k32 = ctypes.windll.kernel32
    k32.SetErrorMode(0x0001)  # sin popups "inserte un disco" en lectores vacíos
    mask = k32.GetLogicalDrives()
    drives = []
    for i in range(26):
        if not (mask >> i) & 1:
            continue
        letter = chr(65 + i)
        root = f"{letter}:\\"
        dtype = k32.GetDriveTypeW(root)
        if dtype not in DRIVE_TYPES:
            continue
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        ok = k32.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261)
        try:
            u = shutil.disk_usage(root)
        except OSError:
            continue
        drives.append({
            "letter": letter, "root": root, "type": DRIVE_TYPES[dtype],
            "label": name.value if ok else "", "fs": fs.value if ok else "",
            "total": u.total, "used": u.used, "free": u.free,
            "system": root.upper() == SYSTEM_ROOT.upper(),
        })
    return drives


def physical_disk_info() -> dict:
    """Letra -> {Model, Bus, Media, Health} usando el módulo Storage de Windows."""
    script = (
        "Get-Partition | Where-Object DriveLetter | ForEach-Object { "
        "$d = Get-Disk -Number $_.DiskNumber; "
        "$p = Get-PhysicalDisk | Where-Object DeviceId -eq ([string]$_.DiskNumber); "
        "[pscustomobject]@{L=[string]$_.DriveLetter; Model=$d.FriendlyName; "
        "Bus=[string]$d.BusType; Media=[string]$p.MediaType; "
        "Health=[string]$d.HealthStatus} } | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        data = json.loads(out) if out else []
        if isinstance(data, dict):
            data = [data]
        return {d["L"].upper(): d for d in data if d.get("L")}
    except Exception:
        return {}


# ── Widgets ──────────────────────────────────────────────────────────────────
ICON_FONT = "Segoe MDL2 Assets"


class FlatButton(tk.Label):
    def __init__(self, parent, text, command, *, bg=SURFACE3, fg=TEXT,
                 hover=None, icon="", font=None, padx=16, pady=8):
        label = f"{icon}  {text}" if icon else text
        super().__init__(parent, text=label, bg=bg, fg=fg, cursor="hand2",
                         font=font or ("Segoe UI Semibold", 10),
                         padx=S(padx), pady=S(pady))
        self._bg, self._fg, self._hover = bg, fg, hover or self._lighten(bg)
        self._cmd = command
        self._enabled = True
        self.bind("<Button-1>", lambda _: self._enabled and self._cmd())
        self.bind("<Enter>", lambda _: self._enabled and self.configure(bg=self._hover))
        self.bind("<Leave>", lambda _: self.configure(bg=self._bg if self._enabled else SURFACE2))

    @staticmethod
    def _lighten(color: str) -> str:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        r, g, b = (min(255, int(c + (255 - c) * 0.12)) for c in (r, g, b))
        return f"#{r:02x}{g:02x}{b:02x}"

    def set_enabled(self, on: bool):
        self._enabled = on
        self.configure(bg=self._bg if on else SURFACE2,
                       fg=self._fg if on else TEXT_MUTE,
                       cursor="hand2" if on else "arrow")


class Switch(tk.Canvas):
    def __init__(self, parent, variable: tk.BooleanVar, bg=SURFACE):
        self.w, self.h = S(38), S(20)
        super().__init__(parent, width=self.w, height=self.h, bg=bg,
                         highlightthickness=0, cursor="hand2")
        self.var = variable
        self.bind("<Button-1>", self.toggle)
        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def toggle(self, _=None):
        self.var.set(not self.var.get())

    def _draw(self):
        self.delete("all")
        w, h, on = self.w - 1, self.h - 1, self.var.get()
        fill = ACCENT if on else SURFACE3
        self.create_oval(0, 0, h, h, fill=fill, outline=fill)
        self.create_oval(w - h, 0, w, h, fill=fill, outline=fill)
        self.create_rectangle(h / 2, 0, w - h / 2, h, fill=fill, outline=fill)
        pad = S(3)
        x = w - h + pad if on else pad
        self.create_oval(x, pad, x + h - 2 * pad, h - pad, fill="white", outline="")


class Bar(tk.Canvas):
    """Barra horizontal (progreso o uso de disco)."""

    def __init__(self, parent, height=6, bg=SURFACE, track=SURFACE3, color=ACCENT):
        super().__init__(parent, height=S(height), bg=bg, highlightthickness=0)
        self._val, self._track, self._color = 0.0, track, color
        self.bind("<Configure>", lambda _: self._draw())

    def set(self, value: float, color: str = None):
        self._val = max(0.0, min(1.0, value))
        if color:
            self._color = color
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        self.create_rectangle(0, 0, w, h, fill=self._track, outline="")
        if self._val > 0:
            self.create_rectangle(0, 0, max(2, int(w * self._val)), h,
                                  fill=self._color, outline="")


class LogPanel(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=BG)
        self.text = tk.Text(self, bg="#0a0c11", fg=TEXT_DIM, font=("Consolas", 9),
                            relief="flat", bd=0, wrap="word", height=7,
                            padx=S(14), pady=S(8), state="disabled",
                            selectbackground=ACCENT)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.text.yview,
                           style="Dark.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for tag, color in (("ok", OK), ("warn", WARNING), ("err", DANGER),
                           ("info", ACCENT), ("dim", TEXT_MUTE), ("text", TEXT_DIM)):
            self.text.tag_config(tag, foreground=color)
        self.text.tag_config("header", foreground=TEXT, font=("Consolas", 9, "bold"))

    def log(self, msg: str, tag: str = "text"):
        self.text.configure(state="normal")
        self.text.insert("end", datetime.now().strftime("%H:%M:%S  "), "dim")
        self.text.insert("end", msg + "\n", tag)
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")


class TargetCard(tk.Frame):
    def __init__(self, parent, target: Target, admin: bool):
        super().__init__(parent, bg=SURFACE, highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BORDER)
        self.target = target
        self.var = tk.BooleanVar(value=target.default)

        tk.Label(self, text=target.icon, bg=SURFACE, fg=ACCENT,
                 font=(ICON_FONT, 16)).grid(row=0, column=0, rowspan=2,
                                            padx=(S(14), S(12)), pady=S(12))
        title_row = tk.Frame(self, bg=SURFACE)
        title_row.grid(row=0, column=1, sticky="sw", pady=(S(10), 0))
        tk.Label(title_row, text=target.title, bg=SURFACE, fg=TEXT,
                 font=("Segoe UI Semibold", 10)).pack(side="left")
        if target.admin and not admin:
            self._tag(title_row, "ADMIN", DANGER)

        self.desc = tk.Label(self, text=target.desc, bg=SURFACE,
                             fg=WARNING if target.warn else TEXT_DIM,
                             font=("Segoe UI", 8), anchor="w", justify="left")
        self.desc.grid(row=1, column=1, sticky="nw", pady=(0, S(10)))
        self.bind("<Configure>", lambda e: self.desc.configure(
            wraplength=max(100, e.width - S(240))))

        self.size_lbl = tk.Label(self, text="", bg=SURFACE, fg=TEXT_DIM, width=9,
                                 anchor="e", font=("Segoe UI Semibold", 10))
        self.size_lbl.grid(row=0, column=2, rowspan=2, padx=S(8))
        Switch(self, self.var).grid(row=0, column=3, rowspan=2, padx=(0, S(14)))
        self.columnconfigure(1, weight=1)

        for w in (self, title_row, self.desc, self.size_lbl) + tuple(title_row.winfo_children()):
            if not isinstance(w, Switch):
                w.bind("<Button-1>", lambda _: self.var.set(not self.var.get()), add="+")
        self.configure(cursor="hand2")

    @staticmethod
    def _tag(parent, text, color):
        tk.Label(parent, text=text, bg=SURFACE2, fg=color, font=("Segoe UI", 7, "bold"),
                 padx=S(5), pady=0).pack(side="left", padx=(S(8), 0))

    def set_size(self, text: str, color: str = TEXT_DIM):
        self.size_lbl.configure(text=text, fg=color)


# ── Vista: Limpieza ──────────────────────────────────────────────────────────
class CleanView(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.log = app.log
        self._stop = threading.Event()
        self._running = False
        self._build()

    def _build(self):
        hdr = tk.Frame(self, bg=BG)
        hdr.pack(fill="x", padx=S(24), pady=(S(18), S(10)))
        tk.Label(hdr, text="Limpieza", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 16)).pack(side="left")
        for txt, val in (("Ninguno", False), ("Todo", True)):
            lbl = tk.Label(hdr, text=txt, bg=BG, fg=ACCENT, cursor="hand2",
                           font=("Segoe UI", 9))
            lbl.pack(side="right", padx=S(6))
            lbl.bind("<Button-1>", lambda _, v=val: self._select_all(v))

        grid = tk.Frame(self, bg=BG)
        grid.pack(fill="x", padx=S(24))
        grid.columnconfigure((0, 1), weight=1, uniform="col")
        self.cards = {}
        admin = is_admin()
        for i, t in enumerate(TARGETS):
            card = TargetCard(grid, t, admin)
            card.grid(row=i // 2, column=i % 2, sticky="nsew",
                      padx=(0 if i % 2 == 0 else S(5), S(5) if i % 2 == 0 else 0),
                      pady=S(4))
            self.cards[t.key] = card

        # Resumen + acciones
        bar = tk.Frame(self, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        bar.pack(fill="x", padx=S(24), pady=(S(14), S(6)))
        left = tk.Frame(bar, bg=SURFACE)
        left.pack(side="left", padx=S(18), pady=S(12))
        self.total_lbl = tk.Label(left, text="—", bg=SURFACE, fg=TEXT,
                                  font=("Segoe UI Semibold", 20))
        self.total_lbl.pack(anchor="w")
        self.sub_lbl = tk.Label(left, text="Pulsa Analizar para calcular el espacio recuperable",
                                bg=SURFACE, fg=TEXT_DIM, font=("Segoe UI", 9))
        self.sub_lbl.pack(anchor="w")

        right = tk.Frame(bar, bg=SURFACE)
        right.pack(side="right", padx=S(16))
        self.btn_clean = FlatButton(right, "Limpiar ahora", self._clean, bg=ACCENT,
                                    fg="white", hover=ACCENT_HI, icon="\uE945",
                                    font=("Segoe UI Semibold", 10))
        self.btn_clean.pack(side="right")
        self.btn_scan = FlatButton(right, "Analizar", self._scan, icon="\uE721")
        self.btn_scan.pack(side="right", padx=S(8))
        self.btn_stop = FlatButton(right, "Cancelar", self._cancel, bg=SURFACE2, fg=DANGER)

        self.progress = Bar(self, height=4, bg=BG)
        self.progress.pack(fill="x", padx=S(24), pady=(S(4), S(12)))

    # helpers
    def _select_all(self, value: bool):
        for c in self.cards.values():
            c.var.set(value)

    def _selected(self) -> list:
        return [c.target for c in self.cards.values() if c.var.get()]

    def _set_running(self, on: bool):
        self._running = on
        self.btn_scan.set_enabled(not on)
        self.btn_clean.set_enabled(not on)
        if on:
            self.btn_stop.pack(side="right", padx=(0, S(8)))
        else:
            self.btn_stop.pack_forget()

    def _cancel(self):
        self._stop.set()
        self.log.log("Cancelando…", "warn")

    def _start(self, worker, targets):
        if self._running:
            return
        if not targets:
            self.log.log("No hay ninguna categoría seleccionada.", "warn")
            return
        self._stop.clear()
        self._set_running(True)
        self.progress.set(0, ACCENT)
        for c in self.cards.values():
            c.set_size("")
        threading.Thread(target=worker, args=(targets,), daemon=True).start()

    # analizar
    def _scan(self):
        self.log.clear()
        self.log.log("Analizando…", "info")
        self._start(self._scan_worker, self._selected())

    def _scan_worker(self, targets):
        post = self.app.post
        resolved = resolve_paths(targets)
        grand = Stats()
        for i, t in enumerate(targets, 1):
            if self._stop.is_set():
                break
            post(self.app.set_status, f"Analizando: {t.title}")
            st = Stats()
            if t.kind == "recycle":
                size, items = recycle_bin_info()
                st.bytes, st.files = size, items
            else:
                for p in resolved[t.key]:
                    process_tree(p, st, self._stop, dry=True,
                                 min_age=t.min_age, patterns=t.patterns)
            grand.merge(st)
            card = self.cards[t.key]
            post(card.set_size, human_size(st.bytes) if st.bytes else "0 B",
                 TEXT if st.bytes else TEXT_MUTE)
            extra = f"  ({st.recent} recientes protegidos)" if st.recent else ""
            post(self.log.log, f"{t.title:<32} {human_size(st.bytes):>10}  ·  "
                               f"{st.files} archivos{extra}", "text")
            post(self.progress.set, i / len(targets))

        def done():
            self.total_lbl.configure(text=human_size(grand.bytes), fg=OK)
            self.sub_lbl.configure(text=f"recuperables en {grand.files} archivos")
            self.log.log(f"Espacio recuperable estimado: {human_size(grand.bytes)}", "ok")
            self.app.set_status("Análisis completado")
            self._set_running(False)
        post(done)

    # limpiar
    def _clean(self):
        targets = self._selected()
        if self._running:
            return
        if not targets:
            self.log.log("No hay ninguna categoría seleccionada.", "warn")
            return
        names = "\n".join(f"  • {t.title}" for t in targets)
        if not messagebox.askyesno("Confirmar limpieza",
                                   f"Se van a limpiar:\n\n{names}\n\n"
                                   "Esta acción no se puede deshacer. ¿Continuar?",
                                   parent=self):
            return
        self.log.clear()
        self.log.log("Iniciando limpieza", "header")
        if not is_admin():
            self.log.log("Sin permisos de administrador: las carpetas de Windows "
                         "se omitirán. Usa el botón 'Ejecutar como admin'.", "warn")
        self._start(self._clean_worker, targets)

    def _clean_worker(self, targets):
        post = self.app.post
        resolved = resolve_paths(targets)
        grand = Stats()
        for i, t in enumerate(targets, 1):
            if self._stop.is_set():
                break
            post(self.app.set_status, f"Limpiando: {t.title}")
            card = self.cards[t.key]
            st = Stats()
            if t.kind == "recycle":
                size, items = recycle_bin_info()
                if empty_recycle_bin():
                    st.bytes, st.files = size, items
                else:
                    st.other += 1
            else:
                for p in resolved[t.key]:
                    process_tree(p, st, self._stop, dry=False,
                                 min_age=t.min_age, patterns=t.patterns)
            grand.merge(st)

            post(card.set_size, f"−{human_size(st.bytes)}" if st.bytes else "0 B",
                 OK if st.bytes else TEXT_MUTE)
            parts = [f"{st.files} borrados ({human_size(st.bytes)})"]
            if st.in_use:
                parts.append(f"{st.in_use} en uso")
            if st.denied:
                parts.append(f"{st.denied} sin permiso")
            if st.recent:
                parts.append(f"{st.recent} recientes protegidos")
            if st.other:
                parts.append(f"{st.other} otros errores")
            tag = "ok" if not st.skipped else "warn"
            post(self.log.log, f"{t.title}: " + "  ·  ".join(parts), tag)
            for path, why in st.samples[:3]:
                post(self.log.log, f"    omitido ({why}): {path}", "dim")
            post(self.progress.set, i / len(targets), OK)

        def done():
            cancelled = self._stop.is_set()
            self.total_lbl.configure(text=f"{human_size(grand.bytes)} liberados", fg=OK)
            detail = f"{grand.files} archivos eliminados"
            if grand.in_use:
                detail += f" · {grand.in_use} en uso"
            if grand.denied:
                detail += f" · {grand.denied} sin permiso"
            self.sub_lbl.configure(text=detail)
            self.log.log("─" * 56, "dim")
            self.log.log(("Cancelado" if cancelled else "Limpieza completada") +
                         f"  ·  {human_size(grand.bytes)} liberados", "ok")
            if grand.in_use:
                self.log.log("Los archivos 'en uso' pertenecen a programas abiertos; "
                             "ciérralos o reinicia y vuelve a limpiar.", "dim")
            self.app.set_status(f"Limpieza completada — {human_size(grand.bytes)} liberados")
            self.app.refresh_drives()
            self._set_running(False)
        post(done)


# ── Vista: Discos ────────────────────────────────────────────────────────────
class DriveCard(tk.Frame):
    def __init__(self, parent, drive: dict, on_click):
        super().__init__(parent, bg=SURFACE, highlightthickness=2,
                         highlightbackground=SURFACE, cursor="hand2")
        self.drive = drive
        pct = drive["used"] / drive["total"] if drive["total"] else 0

        top = tk.Frame(self, bg=SURFACE)
        top.pack(fill="x", padx=S(14), pady=(S(12), S(2)))
        tk.Label(top, text="\uEDA2", bg=SURFACE, fg=ACCENT,
                 font=(ICON_FONT, 18)).pack(side="left", padx=(0, S(10)))
        if drive["system"]:
            tk.Label(top, text="SISTEMA", bg=SURFACE2, fg=ACCENT,
                     font=("Segoe UI", 7, "bold"), padx=S(6)).pack(side="right", anchor="n")
        names = tk.Frame(top, bg=SURFACE)
        names.pack(side="left", fill="x", expand=True)
        title = f"{drive['letter']}:  {drive['label'] or 'Disco local'}"
        tk.Label(names, text=title, bg=SURFACE, fg=TEXT,
                 font=("Segoe UI Semibold", 11), anchor="w").pack(anchor="w")
        self.model_lbl = tk.Label(names, text=f"{drive['type']} · {drive['fs']}",
                                  bg=SURFACE, fg=TEXT_DIM, font=("Segoe UI", 8),
                                  anchor="w")
        self.model_lbl.pack(anchor="w")

        color = DANGER if pct > 0.9 else WARNING if pct > 0.75 else ACCENT
        bar = Bar(self, height=8, color=color)
        bar.pack(fill="x", padx=S(14), pady=(S(8), S(4)))
        bar.set(pct, color)
        tk.Label(self, text=f"{human_size(drive['free'])} libres de {human_size(drive['total'])}"
                            f"   ({pct * 100:.0f}% usado)  ·  {drive['fs']}",
                 bg=SURFACE, fg=TEXT_DIM, font=("Segoe UI", 8)).pack(
            anchor="w", padx=S(14), pady=(0, S(12)))

        self._bind_all(self, lambda _: on_click(drive))

    def _bind_all(self, widget, fn):
        widget.bind("<Button-1>", fn)
        for child in widget.winfo_children():
            self._bind_all(child, fn)

    def set_physical(self, info: dict):
        if not info:
            return
        media = info.get("Media")
        media = media if media and media != "Unspecified" else ""
        parts = [p for p in (info.get("Model"), media, info.get("Bus")) if p]
        health = info.get("Health")
        if health and health != "Healthy":
            parts.append(f"⚠ {health}")
        self.model_lbl.configure(text=" · ".join(parts))

    def set_selected(self, on: bool):
        self.configure(highlightbackground=ACCENT if on else SURFACE)


class DiskView(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.log = app.log
        self.drive_cards = []
        self.physical = {}
        self.current = SYSTEM_ROOT
        self._gen = 0
        self._stop = threading.Event()
        self._rows = {}
        self._build()

    def _build(self):
        hdr = tk.Frame(self, bg=BG)
        hdr.pack(fill="x", padx=S(24), pady=(S(18), S(10)))
        tk.Label(hdr, text="Discos", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 16)).pack(side="left")
        FlatButton(hdr, "Actualizar", self.refresh_drives, icon="\uE72C",
                   pady=5, padx=12, font=("Segoe UI", 9)).pack(side="right")

        self.drives_frame = tk.Frame(self, bg=BG)
        self.drives_frame.pack(fill="x", padx=S(24))

        # Explorador de carpetas
        tool = tk.Frame(self, bg=BG)
        tool.pack(fill="x", padx=S(24), pady=(S(16), S(6)))
        self.btn_up = FlatButton(tool, "", self._go_up, icon="\uE74A",
                                 pady=5, padx=10, font=(ICON_FONT, 10))
        self.btn_up.pack(side="left")
        FlatButton(tool, "Mi carpeta", lambda: self.open_folder(os.path.expanduser("~")),
                   icon="\uE77B", pady=5, padx=12, font=("Segoe UI", 9)).pack(
            side="left", padx=S(6))
        self.path_lbl = tk.Label(tool, text="", bg=BG, fg=TEXT_DIM,
                                 font=("Segoe UI", 9), anchor="w")
        self.path_lbl.pack(side="left", fill="x", expand=True, padx=S(6))
        self.btn_scan = FlatButton(tool, "Analizar carpeta", lambda: self.open_folder(self.current),
                                   bg=ACCENT, fg="white", hover=ACCENT_HI, icon="\uE721",
                                   pady=5, padx=12, font=("Segoe UI Semibold", 9))
        self.btn_scan.pack(side="right")

        self.scan_lbl = tk.Label(self, text="Doble clic para entrar en una carpeta · "
                                            "clic derecho para abrirla en el Explorador",
                                 bg=BG, fg=TEXT_MUTE, font=("Segoe UI", 8), anchor="w")
        self.scan_lbl.pack(side="bottom", fill="x", padx=S(24), pady=(0, S(10)))

        tree_wrap = tk.Frame(self, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        tree_wrap.pack(fill="both", expand=True, padx=S(24), pady=(0, S(4)))
        self.tree = ttk.Treeview(tree_wrap, columns=("size", "pct"), show="tree headings",
                                 style="Dark.Treeview", selectmode="browse")
        self.tree.heading("#0", text="Nombre", anchor="w")
        self.tree.heading("size", text="Tamaño", anchor="e")
        self.tree.heading("pct", text="% de la carpeta", anchor="w")
        self.tree.column("#0", width=S(330), anchor="w")
        self.tree.column("size", width=S(100), anchor="e", stretch=False)
        self.tree.column("pct", width=S(170), anchor="w", stretch=False)
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview,
                           style="Dark.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Return>", self._on_double)
        self.tree.bind("<Button-3>", self._on_right)
        self._set_path(self.current)

    # unidades
    def refresh_drives(self):
        def worker():
            drives = list_drives()
            self.app.post(self._render_drives, drives)
            if not self.physical:
                info = physical_disk_info()
                self.app.post(self._apply_physical, info)
        threading.Thread(target=worker, daemon=True).start()

    def _render_drives(self, drives):
        for c in self.drive_cards:
            c.destroy()
        self.drive_cards = []
        cols = max(1, min(3, len(drives)))
        for i in range(3):
            self.drives_frame.columnconfigure(i, weight=1 if i < cols else 0,
                                              uniform="d" if i < cols else "")
        for i, d in enumerate(drives):
            card = DriveCard(self.drives_frame, d, self._select_drive)
            card.grid(row=i // cols, column=i % cols, sticky="nsew",
                      padx=(0, S(8)) if i % cols < cols - 1 else 0, pady=S(4))
            self.drive_cards.append(card)
            card.set_physical(self.physical.get(d["letter"]))
        self._highlight_drive()
        sysd = next((d for d in drives if d["system"]), None)
        if sysd:
            self.log.log(f"Unidad del sistema {sysd['letter']}:  "
                         f"{human_size(sysd['used'])} usados de {human_size(sysd['total'])}"
                         f"  ·  {human_size(sysd['free'])} libres", "text")

    def _apply_physical(self, info):
        self.physical = info
        for c in self.drive_cards:
            c.set_physical(info.get(c.drive["letter"]))
        for letter, d in sorted(info.items()):
            self.log.log(f"{letter}:  {d.get('Model')}  ·  {d.get('Media')}  ·  "
                         f"{d.get('Bus')}  ·  estado {d.get('Health')}", "dim")

    def _select_drive(self, drive):
        self.open_folder(drive["root"])

    def _highlight_drive(self):
        cur = os.path.splitdrive(self.current)[0].upper()
        for c in self.drive_cards:
            c.set_selected(c.drive["letter"] + ":" == cur)

    # explorador
    def _set_path(self, path):
        self.current = path
        self.path_lbl.configure(text=path)
        self._highlight_drive()

    def _go_up(self):
        parent = os.path.dirname(self.current.rstrip("\\"))
        if parent and parent != self.current.rstrip("\\"):
            if len(parent) == 2:
                parent += "\\"
            self.open_folder(parent)

    def _on_double(self, _=None):
        sel = self.tree.selection()
        if sel and sel[0] in self._rows and self._rows[sel[0]]["dir"]:
            self.open_folder(self._rows[sel[0]]["path"])

    def _on_right(self, event):
        iid = self.tree.identify_row(event.y)
        if iid in self._rows:
            path = self._rows[iid]["path"]
            try:
                os.startfile(path if self._rows[iid]["dir"] else os.path.dirname(path))
            except OSError:
                pass

    def open_folder(self, path):
        self._stop.set()
        self._stop = threading.Event()
        self._gen += 1
        gen = self._gen
        self._set_path(path)
        self.tree.delete(*self.tree.get_children())
        self._rows = {}
        self.scan_lbl.configure(text="Analizando…", fg=ACCENT)
        threading.Thread(target=self._scan_worker, args=(path, gen, self._stop),
                         daemon=True).start()

    def _scan_worker(self, path, gen, stop):
        post = self.app.post
        try:
            entries = list(os.scandir(path))
        except OSError as e:
            post(self.scan_lbl.configure, {"text": f"No se puede abrir: {e.strerror}",
                                           "fg": DANGER})
            return
        dirs, loose = [], 0
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_dir(follow_symlinks=False):
                    if not _is_reparse(st):
                        dirs.append(e)
                else:
                    loose += st.st_size
            except OSError:
                pass
        if loose:
            post(self._add_row, gen, "(archivos sueltos en esta carpeta)", path, loose, False)
        t0 = time.time()
        for i, e in enumerate(dirs, 1):
            if stop.is_set():
                return
            post(self.scan_lbl.configure, {"text": f"Analizando {i}/{len(dirs)}: {e.name}",
                                           "fg": ACCENT})
            size = dir_size(e.path, stop)
            if stop.is_set():
                return
            post(self._add_row, gen, f"  {e.name}", e.path, size, True)
        secs = time.time() - t0
        post(self._scan_done, gen, len(dirs), secs)

    def _add_row(self, gen, label, path, size, is_dir):
        if gen != self._gen:
            return
        iid = self.tree.insert("", "end", text=label, values=(human_size(size), ""))
        self._rows[iid] = {"path": path, "size": size, "dir": is_dir}
        # reordenar por tamaño y recalcular porcentajes
        order = sorted(self._rows, key=lambda k: self._rows[k]["size"], reverse=True)
        total = sum(r["size"] for r in self._rows.values()) or 1
        for idx, k in enumerate(order):
            self.tree.move(k, "", idx)
            frac = self._rows[k]["size"] / total
            blocks = int(round(frac * 10))
            self.tree.set(k, "pct", f"{frac * 100:5.1f}%   {'█' * blocks}")

    def _scan_done(self, gen, n, secs):
        if gen != self._gen:
            return
        total = sum(r["size"] for r in self._rows.values())
        self.scan_lbl.configure(
            text=f"{n} carpetas · {human_size(total)} en total · {secs:.1f}s   "
                 "— doble clic para entrar, clic derecho para abrir en el Explorador",
            fg=TEXT_MUTE)
        self.app.set_status(f"Análisis de {self.current} completado")


# ── Ventana principal ────────────────────────────────────────────────────────
class WinCleaner(tk.Tk):
    def __init__(self):
        super().__init__()
        global SCALE, ICON_FONT
        SCALE = max(1.0, self.winfo_fpixels("1i") / 96.0)
        families = set(tkfont.families(self))
        ICON_FONT = "Segoe Fluent Icons" if "Segoe Fluent Icons" in families else "Segoe MDL2 Assets"

        self.title(f"WinCleaner {APP_VERSION}")
        self.configure(bg=BG)
        self._q = queue.Queue()
        self._style()
        self._geometry(1000, 760)
        self._build()
        self.after(40, self._pump)

    # hilo -> UI (tkinter no es thread-safe)
    def post(self, fn, *args):
        self._q.put((fn, args))

    def _pump(self):
        try:
            for _ in range(200):
                fn, args = self._q.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        self.after(40, self._pump)

    def _geometry(self, w, h):
        w, h = S(w), S(h)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, int(sw * 0.92)), min(h, int(sh * 0.88))
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - S(20))}")
        self.minsize(min(w, S(820)), min(h, S(620)))

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("Dark.Treeview", background=SURFACE, foreground=TEXT,
                    fieldbackground=SURFACE, borderwidth=0, rowheight=S(28),
                    font=("Segoe UI", 9))
        s.configure("Dark.Treeview.Heading", background=SURFACE2, foreground=TEXT_DIM,
                    font=("Segoe UI Semibold", 9), borderwidth=0, relief="flat",
                    padding=(S(8), S(6)))
        s.map("Dark.Treeview", background=[("selected", SURFACE3)],
              foreground=[("selected", TEXT)])
        s.map("Dark.Treeview.Heading", background=[("active", SURFACE3)])
        s.layout("Dark.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Dark.Vertical.TScrollbar", background=SURFACE3, troughcolor=BG,
                    bordercolor=BG, arrowcolor=TEXT_DIM, lightcolor=SURFACE3,
                    darkcolor=SURFACE3, gripcount=0)
        s.map("Dark.Vertical.TScrollbar", background=[("active", BORDER)])

    def _build(self):
        # Cabecera
        header = tk.Frame(self, bg=SURFACE, height=S(56))
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="\uE945", bg=SURFACE, fg=ACCENT,
                 font=(ICON_FONT, 16)).pack(side="left", padx=(S(20), S(8)))
        tk.Label(header, text="WinCleaner", bg=SURFACE, fg=TEXT,
                 font=("Segoe UI Semibold", 14)).pack(side="left")
        tk.Label(header, text=f"v{APP_VERSION}", bg=SURFACE, fg=TEXT_MUTE,
                 font=("Segoe UI", 9)).pack(side="left", padx=S(8), pady=(S(4), 0))

        if is_admin():
            tk.Label(header, text="\uEA18  Administrador", bg=SURFACE, fg=OK,
                     font=("Segoe UI Semibold", 9)).pack(side="right", padx=S(20))
        else:
            FlatButton(header, "Ejecutar como admin", self._elevate, bg=SURFACE2,
                       fg=WARNING, icon="\uEA18", pady=5, padx=12,
                       font=("Segoe UI Semibold", 9)).pack(side="right", padx=S(16))

        # Barra de estado y log (abajo)
        status = tk.Frame(self, bg=SURFACE2, height=S(24))
        status.pack(fill="x", side="bottom")
        status.pack_propagate(False)
        self._status = tk.StringVar(value="Listo")
        tk.Label(status, textvariable=self._status, bg=SURFACE2, fg=TEXT_DIM,
                 font=("Segoe UI", 8), anchor="w", padx=S(12)).pack(fill="both")
        self.log = LogPanel(self)
        self.log.pack(fill="x", side="bottom")
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", side="bottom")

        # Cuerpo: barra lateral + contenido
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True)
        sidebar = tk.Frame(body, bg=SURFACE, width=S(170))
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        content = tk.Frame(body, bg=BG)
        content.pack(side="left", fill="both", expand=True)

        self.views = {"clean": CleanView(content, self), "disk": DiskView(content, self)}
        self._nav = {}
        tk.Frame(sidebar, bg=SURFACE, height=S(12)).pack()
        for key, icon, label in (("clean", "\uE945", "Limpieza"), ("disk", "\uEDA2", "Discos")):
            row = tk.Frame(sidebar, bg=SURFACE, cursor="hand2")
            row.pack(fill="x", pady=1)
            ind = tk.Frame(row, bg=SURFACE, width=S(3))
            ind.pack(side="left", fill="y")
            ic = tk.Label(row, text=icon, bg=SURFACE, fg=TEXT_DIM, font=(ICON_FONT, 12))
            ic.pack(side="left", padx=(S(14), S(10)), pady=S(10))
            tx = tk.Label(row, text=label, bg=SURFACE, fg=TEXT_DIM, font=("Segoe UI", 10))
            tx.pack(side="left")
            for w in (row, ic, tx):
                w.bind("<Button-1>", lambda _, k=key: self.show(k))
                w.bind("<Enter>", lambda _, k=key: self._hover_nav(k, True))
                w.bind("<Leave>", lambda _, k=key: self._hover_nav(k, False))
            self._nav[key] = (row, ind, ic, tx)

        self._active = None
        self.show("clean")
        self.views["disk"].refresh_drives()
        if not is_admin():
            self.log.log("Ejecutando sin permisos de administrador: las carpetas de "
                         "Windows (Temp del sistema, Update, logs…) no se podrán limpiar.",
                         "warn")

    def _paint_nav(self, key, bg, fg, ind):
        row, bar, ic, tx = self._nav[key]
        for w in (row, ic, tx):
            w.configure(bg=bg)
        ic.configure(fg=ACCENT if ind else fg)
        tx.configure(fg=fg)
        bar.configure(bg=ACCENT if ind else bg)

    def _hover_nav(self, key, on):
        if key != self._active:
            self._paint_nav(key, SURFACE2 if on else SURFACE, TEXT if on else TEXT_DIM, False)

    def show(self, key):
        for k, v in self.views.items():
            v.pack_forget()
            self._paint_nav(k, SURFACE, TEXT_DIM, False)
        self.views[key].pack(fill="both", expand=True)
        self._paint_nav(key, SURFACE2, TEXT, True)
        self._active = key

    def set_status(self, msg: str):
        self._status.set(msg)

    def refresh_drives(self):
        self.views["disk"].refresh_drives()

    def _elevate(self):
        if relaunch_as_admin():
            self.destroy()
        else:
            self.log.log("No se concedieron permisos de administrador.", "err")


def _enable_dpi_awareness():
    """Evita que Windows escale la ventana como un bitmap (texto borroso)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main():
    if not IS_WIN:
        print("WinCleaner solo funciona en Windows.")
        return
    _enable_dpi_awareness()
    app = WinCleaner()
    if not is_admin() and "--no-elevate" not in sys.argv:
        def ask():
            if messagebox.askyesno(
                    "WinCleaner — Permisos de administrador",
                    "Para limpiar las carpetas de Windows (Temp del sistema, "
                    "Windows Update, logs, volcados…) hacen falta permisos de "
                    "administrador.\n\n¿Relanzar como administrador?", parent=app):
                if relaunch_as_admin():
                    app.destroy()
                else:
                    app.log.log("Elevación cancelada: se continúa sin permisos de administrador.",
                                "warn")
        app.after(300, ask)
    app.mainloop()


if __name__ == "__main__":
    main()
