"""Separater Designer-Prozess: keine WebEngine/FastAPI-Imports in Sortware.

Bei einer installierten Windows-App kann daneben ein separat gebautes
ReportLabDesigner.exe liegen. Beim Start aus Python-Quellcode wird der
Designer als unabhängiger Python-/pythonw-Prozess mit eigener Qt-App gestartet.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from .vendor.sortware_library import Bibliothek, VorlagenFehler


VENDOR_DIR = Path(__file__).resolve().parent / "vendor"


def start_befehl(ident, bibliothek, *, frozen=None, platform=None):
    """Rückgabe (args, cwd, env) ohne Prozessstart für reproduzierbare Tests."""
    ident = str(ident or "").strip()
    Bibliothek(bibliothek).hole(ident)  # ungültige IDs/gelöschte Vorlage ablehnen
    if not (VENDOR_DIR / "desktop" / "app.ico").is_file():
        raise FileNotFoundError("Die ReportLab-Designer-Dateien fehlen im Sortware-Projekt.")
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if platform is None:
        platform = sys.platform

    parameter = ["--sortware-library", str(Path(bibliothek).expanduser().resolve()),
                 "--sortware-template", ident]
    if frozen:
        # In einer fertig gepackten Sortware-EXE ist sys.executable die
        # HAUPTANWENDUNG und darf keinesfalls mit '-m desktop' gestartet werden.
        filename = "ReportLabDesigner.exe" if platform == "win32" else "ReportLabDesigner"
        exe = VENDOR_DIR / "ReportLabDesigner" / filename  # bevorzugt: --onedir
        if not exe.is_file():
            exe = VENDOR_DIR / filename  # alternativ: --onefile
        if not exe.is_file():
            raise FileNotFoundError(
                "Die separate ReportLabDesigner-Anwendung fehlt. "
                "Für den EXE-Build bitte den Designer zusätzlich paketieren (siehe docs/REPORTLAB_INTEGRATION.md).")
        args = [str(exe), *parameter]
    else:
        python = sys.executable
        if platform == "win32" and python.lower().endswith("python.exe"):
            pythonw = Path(python).with_name("pythonw.exe")
            if pythonw.is_file():
                python = str(pythonw)
        args = [python, "-m", "desktop", *parameter]
    env = os.environ.copy()
    # Keine Sortware-Wurzel in PYTHONPATH: 'app' muss das Designer-Paket
    # und darf NIEMALS Sortwares gleichnamiges app.py sein.
    env["PYTHONPATH"] = str(VENDOR_DIR)
    return args, str(VENDOR_DIR), env


def starten(ident, bibliothek):
    args, cwd, env = start_befehl(ident, bibliothek)
    kwargs = {}
    if sys.platform == "win32":
        # Unabhängiges Fenster mit eigener Taskleistenkennung/Icon.
        kwargs["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, **kwargs)


def dokument_start_befehl(snapshot_pfad, *, frozen=None, platform=None):
    """Launch the word-processor-like document mode, not the template editor."""
    from .document_session import laden
    path = Path(snapshot_pfad).expanduser().resolve()
    laden(path)
    if frozen is None: frozen = bool(getattr(sys, 'frozen', False))
    if platform is None: platform = sys.platform
    parameter = ['--sortware-document', str(path)]
    if frozen:
        exe = VENDOR_DIR / 'ReportLabDesigner' / ('ReportLabDesigner.exe' if platform == 'win32' else 'ReportLabDesigner')
        if not exe.is_file():
            exe = VENDOR_DIR / ('ReportLabDesigner.exe' if platform == 'win32' else 'ReportLabDesigner')
        if not exe.is_file():
            raise FileNotFoundError('ReportLabDesigner.exe fehlt. Bitte Designer separat paketieren.')
        args = [str(exe), *parameter]
    else:
        python = sys.executable
        if platform == 'win32' and python.lower().endswith('python.exe'):
            pythonw = Path(python).with_name('pythonw.exe')
            if pythonw.is_file(): python = str(pythonw)
        args = [python, '-m', 'desktop', *parameter]
    env = os.environ.copy()
    env['PYTHONPATH'] = str(VENDOR_DIR)
    return args, str(VENDOR_DIR), env


def dokument_starten(snapshot_pfad):
    args, cwd, env = dokument_start_befehl(snapshot_pfad)
    from .vendor.document_session import host_info
    if (host_info(snapshot_pfad) or {}).get('embedded'):
        Path(snapshot_pfad).with_suffix('.server.json').unlink(missing_ok=True)
        args.append('--server-only')
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = (getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
                                  | getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return _editor_prozess(args, cwd, env, kwargs, snapshot_pfad)


def _editor_prozess(args, cwd, env, kwargs, snapshot):
    log = Path(snapshot).with_suffix('.start.log')
    with log.open('ab') as output:
        process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, **kwargs)
    process._sortware_startlog = str(log)
    if sys.platform == 'win32':
        import ctypes
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(process.pid)
        except (AttributeError, OSError):
            pass
    return process


def original_dokument_start_befehl(snapshot_pfad, *, frozen=None, platform=None):
    """Open the real native PDF in its own document editor, not a JSON copy."""
    from .native_pdf_session import laden
    path = Path(snapshot_pfad).expanduser().resolve()
    laden(path)
    if frozen is None:
        frozen = bool(getattr(sys, 'frozen', False))
    if platform is None:
        platform = sys.platform
    parameter = ['--sortware-original-pdf', str(path)]
    if frozen:
        filename = 'ReportLabDesigner.exe' if platform == 'win32' else 'ReportLabDesigner'
        exe = VENDOR_DIR / 'ReportLabDesigner' / filename
        if not exe.is_file():
            exe = VENDOR_DIR / filename
        if not exe.is_file():
            raise FileNotFoundError('ReportLabDesigner.exe fehlt. Bitte den Designer separat paketieren.')
        args = [str(exe), *parameter]
    else:
        python = sys.executable
        if platform == 'win32' and python.lower().endswith('python.exe'):
            pythonw = Path(python).with_name('pythonw.exe')
            if pythonw.is_file():
                python = str(pythonw)
        args = [python, '-m', 'desktop', *parameter]
    env = os.environ.copy()
    env['PYTHONPATH'] = str(VENDOR_DIR)
    return args, str(VENDOR_DIR), env


def original_dokument_starten(snapshot_pfad):
    args, cwd, env = original_dokument_start_befehl(snapshot_pfad)
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = (getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
                                  | getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return _editor_prozess(args, cwd, env, kwargs, snapshot_pfad)
