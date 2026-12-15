"""Kategorie-Auswahl im Allgemein-Register von Dokument- und Auftragsarten."""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget, QHBoxLayout, QComboBox, QPushButton, QInputDialog, QMessageBox
from core.beleg_kategorien import konfiguration, kategorie, anlegen, zuordnen

class BelegKategorieEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.auswahl = QComboBox(self)
        self.auswahl.setMinimumWidth(160)
        row.addWidget(self.auswahl, 1)
        self.neu = QPushButton("+ Kategorie", self)
        self.neu.setToolTip("Neue Kategorie für Dokumente und Aufträge erstellen")
        self.neu.clicked.connect(self._neu)
        row.addWidget(self.neu)
        self.laden("", "dokument")

    def laden(self, name, art):
        self._name, self._art = name, art
        current = kategorie(name, art=art) if name else "Dokumente"
        with QSignalBlocker(self.auswahl):
            self.auswahl.clear()
            for text in konfiguration()["kategorien"]:
                self.auswahl.addItem(text, text)
            self.auswahl.setCurrentIndex(max(0, self.auswahl.findData(current)))

    def speichern(self, name, art):
        wert = self.auswahl.currentData()
        if wert:
            zuordnen(art, name, wert)

    def _neu(self):
        name, ok = QInputDialog.getText(self, "Kategorie anlegen", "Kategoriename:")
        if not ok:
            return
        try:
            anlegen(name)
        except ValueError as exc:
            QMessageBox.warning(self, "Kategorie", str(exc))
            return
        self.laden(self._name, self._art)
        self.auswahl.setCurrentIndex(self.auswahl.findData(name.strip()))
