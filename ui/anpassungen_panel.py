"""Einstellungen > Anpassungen übertragen (vollständige Konfigurationspakete)."""
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
                               QLabel, QPushButton, QFileDialog, QMessageBox)

from core import anpassungen_transfer


class AnpassungenPanel(QWidget):
    def __init__(self, app, owner=None):
        super().__init__()
        self.app = app
        self.owner = owner
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(14)

        titel = QLabel("Einstellungen und Anpassungen übertragen")
        titel.setStyleSheet("font-size: 17px; font-weight: 600;")
        outer.addWidget(titel)
        einleitung = QLabel(
            "Alle konfigurierbaren Oberflächen- und Dokumentanpassungen als "
            "gemeinsames ZIP-Paket übertragen: Ribbon, Navigation, Themes, "
            "Darstellung, Tastatur, Formulare, Dokument- und Auftragstypen, "
            "Workflows, E-Mail-Texte, Word-Vorlagen und bearbeitete "
            "Dokumentlayouts (einschließlich Designer-Vorlagen).")
        einleitung.setWordWrap(True)
        outer.addWidget(einleitung)

        rahmen = QGroupBox("Anpassungspaket")
        spalte = QVBoxLayout(rahmen)
        info = QLabel(
            "Export: aktuelles Datenprofil als übertragbares .zip speichern.\n"
            "Import: dieselben Anpassungen aus einem Paket übernehmen. "
            "Vorhandene Einstellungen und gleichnamige Vorlagen werden ersetzt; "
            "vorher wird automatisch eine Sicherung erstellt.")
        info.setWordWrap(True)
        spalte.addWidget(info)
        buttons = QHBoxLayout()
        self.btn_export = QPushButton("Anpassungen exportieren …")
        self.btn_export.setMinimumHeight(38)
        self.btn_export.clicked.connect(self.exportieren)
        buttons.addWidget(self.btn_export)
        self.btn_import = QPushButton("Anpassungen importieren …")
        self.btn_import.setProperty("class", "secondary")
        self.btn_import.setMinimumHeight(38)
        self.btn_import.clicked.connect(self.importieren)
        buttons.addWidget(self.btn_import)
        buttons.addStretch()
        spalte.addLayout(buttons)
        outer.addWidget(rahmen)

        sicherheit = QLabel(
            "Nicht enthalten: ausgestellte Rechnungen/Belege, Geschäfts- und "
            "Personaldaten, Benutzerkonten, Zugangsdaten oder TSE-Daten. "
            "Die TSE-Simulation wird nicht verändert. "
            "Nach einem Import die Anwendung neu starten, damit sämtliche "
            "Module und Dokumentvorlagen den neuen Stand übernehmen.")
        sicherheit.setWordWrap(True)
        sicherheit.setStyleSheet("color: palette(mid);")
        outer.addWidget(sicherheit)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        outer.addStretch()

    def exportieren(self):
        name = f"FelxiSuite_Lite_Anpassungen_{datetime.now():%Y-%m-%d_%H-%M}.zip"
        pfad, _ = QFileDialog.getSaveFileName(
            self, "Anpassungen exportieren", name,
            "FelxiSuite Lite Anpassungen (*.zip)")
        if not pfad:
            return
        try:
            info = anpassungen_transfer.exportieren(pfad)
        except Exception as exc:
            QMessageBox.critical(self, "Export fehlgeschlagen", str(exc))
            return
        self.status.setText("Anpassungen exportiert: " + info["pfad"])
        QMessageBox.information(self, "Export abgeschlossen",
            f"{info['konfigurationen']} Konfigurationen und "
            f"{info['vorlagendateien']} Vorlagen-/Designdateien "
            f"wurden gespeichert.\n\n{info['pfad']}")

    def importieren(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "Anpassungen importieren", "",
            "FelxiSuite Lite Anpassungen (*.zip)")
        if not pfad:
            return
        try:
            pruefung = anpassungen_transfer.pruefen(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Paket ungültig", str(exc))
            return
        meldung = (
            f"Paket: {Path(pfad).name}\n"
            f"{pruefung['konfigurationen']} Konfigurationen und "
            f"{pruefung['vorlagendateien']} Vorlagendateien.\n\n"
            "Bestehende Anpassungen werden überschrieben. Der bisherige "
            "Stand wird automatisch gesichert. Geschäftsdaten und "
            "TSE-Simulation bleiben unverändert.\n\nImport ausführen?")
        if QMessageBox.question(self, "Anpassungen übernehmen", meldung,
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            ergebnis = anpassungen_transfer.importieren(pfad)
            if self.owner is not None:
                from settings import load_settings
                self.owner.settings = load_settings(include_secrets=False)
        except Exception as exc:
            QMessageBox.critical(self, "Import fehlgeschlagen", str(exc))
            return
        self.status.setText("Anpassungen importiert. Bitte FelxiSuite Lite neu starten.")
        QMessageBox.information(self, "Import abgeschlossen",
            f"{ergebnis['konfigurationen']} Konfigurationen und "
            f"{ergebnis['vorlagendateien']} Vorlagendateien übernommen.\n\n"
            f"Sicherung:\n{ergebnis['sicherung']}\n\n"
            "Bitte FelxiSuite Lite neu starten, um alle Änderungen anzuwenden.")
