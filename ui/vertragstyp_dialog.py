"""Bearbeitung des Vertragstyps aus der gemeinsamen Dokumenttypenliste."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core.storage import load_profiles
from ui.typ_email_editor import TypEmailEditor


class VertragstypDialog(QDialog):
    def __init__(self, app, name, parent=None):
        super().__init__(parent)
        self.app = app
        self.vertragstyp = name
        self.setWindowTitle(f"{name} bearbeiten")
        self.resize(640, 590)
        layout = QVBoxLayout(self)
        reiter = QTabWidget()
        layout.addWidget(reiter)
        daten = QWidget()
        form = QFormLayout(daten)
        form.addRow("Bezeichnung", self._text(name))
        form.addRow("Art", self._text("Vertrag"))
        form.addRow("PDF", self._text("ReportLab · firmenspezifische Vertragsvorlage"))
        form.addRow("Ablauf", self._text("Entwurf → PDF-Fassung → manueller Nachweis"))
        vorlage = QPushButton("Vertragsvorlage gestalten …")
        vorlage.setEnabled(self._darf("akt_vertraege_vorlage"))
        vorlage.clicked.connect(self._vorlage_bearbeiten)
        form.addRow(vorlage)
        akte = QPushButton("Verträge in Aufträgen öffnen")
        akte.setEnabled(self._darf("tab_vertraege") and self._darf("tab_uebersicht"))
        akte.clicked.connect(self._vertraege_oeffnen)
        form.addRow(akte)
        reiter.addTab(daten, "Allgemein")
        self.email_editor = TypEmailEditor()
        self.email_editor.laden(name, vertrag=True)
        reiter.addTab(self.email_editor, "E-Mail & Rückmeldungen")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _text(text):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _darf(self, recht):
        session = getattr(self.app, "session", None)
        return session is None or session.darf(recht)

    def _vorlage_bearbeiten(self):
        from ui.vertragsgestaltung_dialog import VertragsgestaltungDialog

        if not self._darf("akt_vertraege_vorlage"):
            return
        name = self.app.tabs.company_pick.currentText()
        profil = next((p for p in load_profiles() if p["profil_name"] == name), None)
        if profil is None:
            QMessageBox.information(self, "Vertragsvorlage", "Bitte zuerst ein Unternehmen auswählen.")
            return
        try:
            from core.vertragstypen import REISEVERTRAG
            if self.vertragstyp == REISEVERTRAG:
                from integrations.reportlab_designer.launcher import starten
                from services.vertragsakte import reisevorlage_fuer
                bibliothek, vorlage = reisevorlage_fuer(profil, anlegen=True)
                starten(vorlage["meta"]["id"], bibliothek.root)
            else:
                VertragsgestaltungDialog(self.app, profil, self, vertragstyp=self.vertragstyp).exec()
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsvorlage", str(exc))

    def _vertraege_oeffnen(self):
        ziel = self.app.uebersicht_tab
        if not (self._darf("tab_vertraege") and self._darf("tab_uebersicht")):
            return
        self.reject()
        index = self.app.tabs.indexOf(ziel)
        if index >= 0:
            self.app.tabs.setCurrentIndex(index)
            if self.app.tabs.currentWidget() is ziel:
                ziel.vertragsansicht_oeffnen()

    def _speichern(self):
        if not self._darf("tab_einstellungen"):
            return
        try:
            self.email_editor.pruefen(nur_aenderungen=True)
            self.email_editor.speichern()
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "E-Mail & Rückmeldungen", str(exc))
            return
        self.accept()
