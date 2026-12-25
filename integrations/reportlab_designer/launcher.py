"""Native Designer-Prozesse und eingebettete Lebensdauer (ohne Server).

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
PROJECT_ROOT = Path(__file__).resolve().parents[2]
NATIVE_MODULE = "integrations.reportlab_designer.native"


def _start_umgebung():
    env = os.environ.copy()
    # Voll qualifizierte Importe trennen Sortwares app.py vom Vendor-Paket app.
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    try:
        from settings import load_settings
        einstellungen = load_settings(include_secrets=False)
        env["FELXI_DESIGNER_GLASS_MODE"] = str(einstellungen.get("fensterglas_modus") or "aus")
        env["FELXI_DESIGNER_GLASS_STRENGTH"] = str(einstellungen.get("fensterglas_inhalt") or "ausgewogen")
    except (ImportError, OSError, ValueError, RuntimeError):
        pass
    return env


class EingebetteterDesignerHandle:
    """Lebensdauer-Kennung für den nativen QWidget-Host, kein Subprozess.

    Bestehende Dokumenteditor-Guards verwenden poll/terminate auch bei einem
    eingebetteten Editor. Die Kennung schützt vor doppeltem Start; sie
    öffnet keinen Server, keinen Port und keinen Browser.
    """
    returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0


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
        args = [python, "-m", NATIVE_MODULE, *parameter]
    return args, str(PROJECT_ROOT), _start_umgebung()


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
        args = [python, '-m', NATIVE_MODULE, *parameter]
    return args, str(PROJECT_ROOT), _start_umgebung()


def dokument_starten(snapshot_pfad):
    from .vendor.document_session import host_info, laden
    laden(snapshot_pfad)
    if (host_info(snapshot_pfad) or {}).get('embedded'):
        # Die native Oberfläche wird im vorhandenen Dokumentdialog erzeugt.
        # Keine Prozesse oder HTTP-Sitzungen für den integrierten Editor.
        return EingebetteterDesignerHandle()
    args, cwd, env = dokument_start_befehl(snapshot_pfad)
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
        args = [python, '-m', NATIVE_MODULE, *parameter]
    return args, str(PROJECT_ROOT), _start_umgebung()


def original_dokument_starten(snapshot_pfad):
    args, cwd, env = original_dokument_start_befehl(snapshot_pfad)
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = (getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
                                  | getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return _editor_prozess(args, cwd, env, kwargs, snapshot_pfad)
