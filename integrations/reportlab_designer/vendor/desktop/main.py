"""Einstieg der Desktop-Shell.

Startet den lokalen Server in einem Hintergrund-Thread und öffnet das
Fenster mit der Weboberfläche.

Aufrufe::

    python -m desktop
    python -m desktop --port 8765     # festen Port erzwingen
    python -m desktop --url http://127.0.0.1:8765   # fremden Server nutzen
"""
from __future__ import annotations

import argparse
import sys
import secrets
from urllib.parse import quote
from typing import Optional, Sequence

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from .icons import anwendungs_icon
from .theme import APP_QSS


def _argumente(argv: Sequence[str]):
    """Kommandozeile zerlegen – Qt-eigene Argumente bleiben erhalten."""
    parser = argparse.ArgumentParser(
        prog="python -m desktop",
        description="ReportLab Document Designer als Desktop-Anwendung "
                    "(PySide6-Shell um die Weboberfläche).",
    )
    parser.add_argument("--port", type=int, default=None,
                        help="Server-Port (Voreinstellung: 8765, falls frei)")
    parser.add_argument("--url", default=None,
                        help="Bereits laufenden Server verwenden statt einen "
                             "eigenen zu starten")
    parser.add_argument("--sortware-library", default=None,
                        help="Sortware Vorlagenbibliothek im gewählten Datenordner")
    parser.add_argument("--sortware-template", default=None,
                        help="Eindeutige Sortware-Vorlagen-ID")
    parser.add_argument("--sortware-document", default=None,
                        help="Separater bearbeitbarer Dokument-Snapshot, keine Vorlage")
    parser.add_argument("--sortware-original-pdf", default=None,
                        help="Original-PDF aus dem Python-ReportLab-Builder unverändert bearbeiten")
    parser.add_argument("--server-only", action="store_true", help="Designer im Sortware-Fenster bereitstellen")
    parser.add_argument("--version", action="store_true",
                        help="Version ausgeben und beenden")
    args, qt_args = parser.parse_known_args(argv[1:])
    return args, qt_args


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Anwendung starten; Rückgabecode wie bei jedem Qt-Programm."""
    argv = list(sys.argv if argv is None else argv)
    args, qt_args = _argumente(argv)

    if args.version:
        print("ReportLab Document Designer 1.0.0")
        return 0

    # QSettings-Bezeichner festlegen, bevor das erste Fenster sie nutzt
    QCoreApplication.setOrganizationName("ReportLabDesigner")
    QCoreApplication.setApplicationName("SortwareDokumentEditor" if (args.sortware_document or args.sortware_original_pdf) else "ReportLabDocumentDesigner")
    QCoreApplication.setApplicationVersion("1.0.0")

    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Sortware.DocumentDesigner")
    # A server-only child must not initialise native windowing or Chromium.
    # On macOS these native components can abort the process before an
    # exception can be displayed in the parent application.
    if args.server_only:
        app = QCoreApplication([argv[0]] + list(qt_args))
    else:
        app = QApplication([argv[0]] + list(qt_args))
        app.setStyle("Fusion")
        app.setStyleSheet(APP_QSS)
        app.setQuitOnLastWindowClosed(True)
        app.setWindowIcon(anwendungs_icon())

    if args.sortware_original_pdf:
        # Ein nativer, durch Python generierter ReportLab-Beleg besitzt keine
        # Designer-JSON-Layoutquelle. Seine PDF-Originalansicht darf NICHT
        # heimlich durch einen bearbeitbaren Nachbau ersetzt werden.
        if args.sortware_document or args.sortware_library or args.sortware_template or args.url:
            QMessageBox.critical(None, "Dokumenteditor",
                "Original-PDF-Modus darf nicht mit der Vorlagenverwaltung kombiniert werden.")
            return 1
        from .original_pdf_window import OriginalPdfFenster
        fenster = OriginalPdfFenster(args.sortware_original_pdf)
        fenster.show()
        fenster.raise_()
        fenster.activateWindow()
        return int(app.exec())

    # Nur auf expliziten Aufruf der Sortware-Integration aktivieren;
    # gewöhnlicher Designer-Start bleibt völlig unverändert.
    token = None
    if args.sortware_document and (args.sortware_library or args.sortware_template or args.url):
        QMessageBox.critical(None, "Dokumenteditor", "Vorlagen- und Dokumentmodus dürfen nicht kombiniert werden.")
        return 1
    if args.sortware_document:
        token = secrets.token_urlsafe(32)
        from app.main import configure_sortware_document
        configure_sortware_document(args.sortware_document, token)
    elif args.sortware_library or args.sortware_template:
        if not (args.sortware_library and args.sortware_template) or args.url:
            QMessageBox.critical(None, "Designer-Start", "Ungültige Sortware-Verbindung.")
            return 1
        token = secrets.token_urlsafe(32)
        from app.main import configure_sortware
        configure_sortware(args.sortware_library, args.sortware_template, token)

    from .server import DesignServer
    server: Optional[DesignServer] = None
    if args.url:
        url = str(args.url).rstrip("/")
    else:
        server = DesignServer(port=args.port)
        try:
            url = server.start()
        except Exception as exc:  # noqa: BLE001 – Fehler im Startlog sichtbar
            if args.server_only:
                print(f"Designer-Server konnte nicht gestartet werden: {exc}",
                      file=sys.stderr, flush=True)
            else:
                QMessageBox.critical(
                    None, "Server nicht erreichbar",
                    f"Der lokale Server konnte nicht gestartet werden:\n\n{exc}")
            return 1

    if token:
        url += "?sortware_token=" + quote(token)
        if args.sortware_document:
            url += "&sortware_document=1"
    if args.server_only:
        if not args.sortware_document or not server:
            raise ValueError('Der eingebettete Designer benötigt eine Dokumentsitzung.')
        from pathlib import Path
        from document_session import _write
        _write(Path(args.sortware_document).with_suffix('.server.json'), {'url':url})
        try:return int(app.exec())
        finally:server.stop()
    from .window import DesignerFenster
    fenster = DesignerFenster(url, server)
    fenster.show()
    fenster.raise_()
    fenster.activateWindow()

    code = int(app.exec())
    if server is not None:
        server.stop()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
