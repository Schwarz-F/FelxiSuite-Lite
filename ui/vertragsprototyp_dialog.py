"""Vorschau und Vorlagenbearbeitung mit fiktiven Vertragsdaten."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

from integrations.reportlab_designer.vendor import vertrags_demo
from integrations.reportlab_designer.vendor.sortware_library import Bibliothek
from ui.pdf_render import PdfPreviewWidget


class VertragsprototypDialog(QDialog):
    def __init__(self, datenordner, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dienstleistungsvertrag · Prototyp")
        self.resize(720, 640)
        self.bibliothek = Bibliothek(Path(datenordner) / "vertraege" / "prototyp" / "vorlagen")
        self._pdf = None
        layout = QVBoxLayout(self)
        hinweis = QLabel("Bitte nur fiktive Daten verwenden. Die Vorlage kann gespeichert "
                         "werden. Die hier eingegebenen Beispieldaten werden nicht als Vertrag abgelegt.")
        hinweis.setWordWrap(True)
        layout.addWidget(hinweis)
        self.reiter = QTabWidget()
        layout.addWidget(self.reiter, 1)
        formular = QWidget()
        form = QFormLayout(formular)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.eingaben = {}
        for key, label, standard, pflicht in vertrags_demo.FELDER:
            eintrag = QLineEdit(standard)
            eintrag.setMaxLength(2000 if key == "leistung" else 160)
            eintrag.textChanged.connect(self._vorlage_geaendert)
            form.addRow(label + (" *" if pflicht else ""), eintrag)
            self.eingaben[key] = eintrag
        form.addRow(QLabel("* Pflichtfeld. Datumsformat JJJJ-MM-TT."))
        designer = QPushButton("Vorlage im ReportLab-Designer bearbeiten …")
        designer.clicked.connect(self._designer_oeffnen)
        form.addRow(designer)
        self.reiter.addTab(formular, "Beispieldaten")
        self.vorschau = PdfPreviewWidget()
        self.reiter.addTab(self.vorschau, "PDF-Vorschau")
        self.status = QLabel("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        knoepfe.rejected.connect(self.reject)
        anzeigen = knoepfe.addButton("Vorschau erzeugen", QDialogButtonBox.ButtonRole.ActionRole)
        anzeigen.clicked.connect(self._vorschau_erzeugen)
        self.speichern = knoepfe.addButton("Vorschau-PDF speichern …", QDialogButtonBox.ButtonRole.ActionRole)
        self.speichern.setEnabled(False)
        self.speichern.clicked.connect(self._pdf_speichern)
        layout.addWidget(knoepfe)

    def _vorlage(self):
        meta = next((eintrag for eintrag in self.bibliothek.liste()
                     if eintrag.get("dokumenttyp") == vertrags_demo.TYP), None)
        if meta is None:
            meta = self.bibliothek.anlegen(vertrags_demo.TITEL, dokumenttyp=vertrags_demo.TYP,
                                            spec=vertrags_demo.startvorlage())
        return self.bibliothek.hole(meta["id"])

    def _vorlage_geaendert(self):
        if self._pdf is not None:
            self.status.setText("Für die geänderten Daten bitte eine neue Vorschau erzeugen.")
        self._pdf = None
        self.speichern.setEnabled(False)

    def _vorschau_erzeugen(self):
        self._vorlage_geaendert()
        werte = {key: feld.text() for key, feld in self.eingaben.items()}
        try:
            vertrags_demo.kontext(werte)
            vorlage = self._vorlage()
            pdf = vertrags_demo.pdf_bytes(vorlage["spec"], werte)
            self.vorschau.load(pdf)
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(str(exc))
            self.reiter.setCurrentIndex(0)
            return
        self._pdf = pdf
        self.speichern.setEnabled(True)
        self.reiter.setCurrentWidget(self.vorschau)
        self.status.setText(f"Vorschau aus Vorlagenrevision {vorlage['revision']}.")

    def _designer_oeffnen(self):
        from integrations.reportlab_designer.launcher import starten

        try:
            ident = self._vorlage()["meta"]["id"]
            starten(ident, self.bibliothek.root)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "ReportLab-Designer", str(exc))
            return
        self._vorlage_geaendert()
        self.status.setText("Nach dem Speichern im Designer eine neue Vorschau erzeugen.")

    def _pdf_speichern(self):
        if self._pdf is None:
            return
        ziel, _ = QFileDialog.getSaveFileName(
            self, "Vertragsvorschau speichern", "Dienstleistungsvertrag-DEMO.pdf", "PDF (*.pdf)")
        if ziel:
            try:
                Path(ziel).write_bytes(self._pdf)
            except OSError as exc:
                QMessageBox.warning(self, "PDF speichern", str(exc))
