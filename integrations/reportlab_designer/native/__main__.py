"""Nativer Einstieg für ReportLab Document Designer / Dokumenteditor.

ReportLab-Spezifikation und PDF-Erzeugung laufen direkt im Python-Prozess;
weder Server noch Browser/WebEngine werden geladen.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Optional, Sequence


def argumente(argv):
    parser = argparse.ArgumentParser(description="ReportLab Document Designer (nativer PySide6-Editor)")
    parser.add_argument("--sortware-library")
    parser.add_argument("--sortware-template")
    parser.add_argument("--sortware-document")
    parser.add_argument("--sortware-original-pdf")
    parser.add_argument("--version", action="store_true")
    args, qt_args = parser.parse_known_args(argv)
    if (args.sortware_library is None) != (args.sortware_template is None):
        parser.error("Sortware-Vorlagenbibliothek und Vorlagen-ID müssen gemeinsam angegeben werden.")
    if sum(bool(x) for x in (args.sortware_library, args.sortware_document,
                              args.sortware_original_pdf)) > 1:
        parser.error("Vorlagen-, Dokument- und Original-PDF-Modus sind exklusiv.")
    if any(a == "--server-only" or a.startswith("--port") or a.startswith("--url") for a in qt_args):
        parser.error("Die native Anwendung unterstützt keinen HTTP-Server- oder Browser-Modus.")
    return args, qt_args


def create_native_window(args):
    """Erstellt die echte native Arbeitsoberfläche; der Aufrufer besitzt Qt."""
    from .window import apply_designer_theme
    from ..vendor.desktop.icons import anwendungs_icon
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Eine QApplication wird für den Designer benötigt.")
    apply_designer_theme()
    app.setWindowIcon(anwendungs_icon())
    if args.sortware_original_pdf:
        from .original_pdf import NativeOriginalPdfWindow
        window = NativeOriginalPdfWindow(args.sortware_original_pdf)
        window.setWindowIcon(anwendungs_icon())
        return window
    from .session import NativeSession
    from .model import NativeModel
    from .window import DesignerWindow
    session = NativeSession(library=args.sortware_library,
                            template_id=args.sortware_template,
                            document_path=args.sortware_document)
    model = NativeModel(session)
    return DesignerWindow(model,
                          glass_mode=os.environ.get("FELXI_DESIGNER_GLASS_MODE"),
                          glass_strength=os.environ.get("FELXI_DESIGNER_GLASS_STRENGTH"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args, qt_args = argumente(argv[1:])
    if args.version:
        print("ReportLab Document Designer 1.0.0 (native PySide6)")
        return 0
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication, QMessageBox
    QCoreApplication.setOrganizationName("ReportLabDesigner")
    QCoreApplication.setApplicationName("SortwareDokumentEditor" if
        (args.sortware_document or args.sortware_original_pdf) else "ReportLabDocumentDesigner")
    QCoreApplication.setApplicationVersion("1.0.0")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Sortware.DocumentDesigner")
        except (AttributeError, OSError):
            pass
    app = QApplication([argv[0], *qt_args])
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(True)
    try:
        window = create_native_window(args)
    except Exception as exc:
        # Startfehler dürfen niemals einen Browser öffnen oder einen
        # bestehenden Snapshot überschreiben.
        print(f"Nativer Designer-Start: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        QMessageBox.warning(None, "Dokumenteditor", str(exc))
        return 1
    window.show()
    # Per-window HICON without altering the separate process AppUserModelID
    # or replacing a native AeroUI window procedure.
    from ui.taskbar_icon import _set_native_icon, DESIGNER_ICO
    _set_native_icon(window, DESIGNER_ICO)
    window.raise_()
    window.activateWindow()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
