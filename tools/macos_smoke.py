#!/usr/bin/env python3
"""Headless-Qt-Basisprüfung unter macOS, ohne Benutzerdateien zu verändern."""
import os
import tempfile
from pathlib import Path


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.storage import setze_datenverzeichnis
    from core.formular_schema import beispiel_reisekosten
    from bon.auto_format import automatische_elemente
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix="sortware_mac_smoke_") as root:
        setze_datenverzeichnis(root)
        from tabs.dokumente_tab import DokumenteTab
        from ui.typ_email_editor import TypEmailEditor
        from ui.typ_workflow_editor import AuftragWorkflowEditor
        class Dummy:
            def statusBar(self):
                return None
        view = DokumenteTab(Dummy())
        assert view.table.rowCount() > 0
        # Nur UI-Konstruktion, kein Speichern oder Druckversuch.
        assert any(x.get("typ") == "text" for x in automatische_elemente(
            "Reisekostenabrechnung"))
        email = TypEmailEditor()
        email.laden("Reisekostenabrechnung")
        wf = AuftragWorkflowEditor()
        wf.laden("Bestellung")
        view.deleteLater()
        # Echte Mac-Rastervorschau smoke-testen (kein QtPdfWidgets nötig).
        from ui.pdf_render import PdfPreviewWidget, raster_vorschau_bevorzugt
        import pymupdf
        assert raster_vorschau_bevorzugt()
        doc = pymupdf.open()
        doc.new_page().insert_text((36, 55), 'Sortware macOS PDF preview')
        pdf_bytes = doc.tobytes()
        doc.close()
        viewer = PdfPreviewWidget(breite=500)
        viewer.resize(330, 460)
        viewer.show()
        app.processEvents()
        viewer.load(pdf_bytes)
        app.processEvents()
        assert len(viewer._labels) == 1
        assert not viewer._labels[0].pixmap().isNull()
        viewer.close()
        viewer.deleteLater()
    print("Qt-Dokumentverwaltung und macOS-PDF-Vorschau: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
