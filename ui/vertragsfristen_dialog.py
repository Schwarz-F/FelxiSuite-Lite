"""Interne Fristen einer Vertragsakte anzeigen und pflegen."""

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from services import vertragsakte


def datum_anzeigen(wert):
    return date.fromisoformat(wert).strftime("%d.%m.%Y")


class VertragsfristenDialog(QDialog):
    def __init__(self, fristen_laden, parent=None, *, speichern=None, erledigen=None):
        super().__init__(parent)
        self.fristen_laden = fristen_laden
        self.speichern = speichern
        self.erledigen = erledigen
        self.setWindowTitle("Vertragsfristen")
        self.resize(550, 370)
        layout = QVBoxLayout(self)
        self.liste = QTreeWidget()
        self.liste.setRootIsDecorated(False)
        self.liste.setHeaderLabels(["Frist", "Datum", "Status"])
        self.liste.itemSelectionChanged.connect(self._auswahl_geaendert)
        layout.addWidget(self.liste)
        if speichern:
            aktionen = QHBoxLayout()
            neu = QPushButton("Interne Frist hinzufügen …")
            neu.clicked.connect(lambda: self._bearbeiten(neu=True))
            self.bearbeiten = QPushButton("Bearbeiten …")
            self.bearbeiten.clicked.connect(self._bearbeiten)
            self.status = QPushButton("Erledigen")
            self.status.clicked.connect(self._wechseln)
            for button in (neu, self.bearbeiten, self.status):
                aktionen.addWidget(button)
            layout.addLayout(aktionen)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        knoepfe.rejected.connect(self.reject)
        layout.addWidget(knoepfe)
        self._laden()

    def _laden(self):
        self.liste.clear()
        for frist in self.fristen_laden():
            row = QTreeWidgetItem([frist["titel"], datum_anzeigen(frist["datum"]),
                                   vertragsakte.friststatus(frist)])
            row.setData(0, Qt.ItemDataRole.UserRole, frist)
            self.liste.addTopLevelItem(row)
        if self.liste.topLevelItemCount():
            self.liste.setCurrentItem(self.liste.topLevelItem(0))
        self._auswahl_geaendert()

    def _aktuell(self):
        item = self.liste.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _auswahl_geaendert(self):
        if not self.speichern:
            return
        frist = self._aktuell() or {}
        self.bearbeiten.setEnabled(bool(frist.get("manuell")))
        self.status.setEnabled(bool(frist) and self.erledigen is not None)
        self.status.setText("Wieder öffnen" if frist.get("erledigt") else "Erledigen")

    def _bearbeiten(self, *, neu=False):
        frist = {} if neu else self._aktuell()
        if not self.speichern or frist is None or (not neu and not frist.get("manuell")):
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Interne Frist")
        form = QFormLayout(dialog)
        titel = QLineEdit(frist.get("titel", ""))
        datum = QLineEdit(datum_anzeigen(frist["datum"]) if frist else "")
        datum.setPlaceholderText("TT.MM.JJJJ")
        form.addRow("Bezeichnung", titel)
        form.addRow("Datum", datum)
        fehler = QLabel()
        fehler.setWordWrap(True)
        form.addRow(fehler)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                  | QDialogButtonBox.StandardButton.Cancel)
        knoepfe.rejected.connect(dialog.reject)
        form.addRow(knoepfe)

        def speichern():
            try:
                self.speichern(titel.text(), datum.text(), frist.get("id"))
            except (ValueError, RuntimeError, OSError) as exc:
                fehler.setText(str(exc))
                return
            dialog.accept()

        knoepfe.accepted.connect(speichern)
        if dialog.exec():
            self._laden()

    def _wechseln(self):
        frist = self._aktuell()
        if not frist or self.erledigen is None:
            return
        try:
            self.erledigen(frist["id"], not frist["erledigt"])
            self._laden()
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertragsfrist", str(exc))
