"""Touch-freundlicher Kunden-Auswahl-Dialog für den POS.

Großes Suchfeld, große Zeilen (≥64px), EIN Tipp auf den Kunden wählt ihn
sofort aus (kein Doppelklick, kein OK-Button nötig).
"""
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton,
                               QHBoxLayout)

from core.storage import load_kunden
from ui.sizing import fit_to_screen


class KundenTouchDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kunde wählen")
        self.setModal(True)
        fit_to_screen(self, 560, 640, min_w=420, min_h=480)
        self.selected = None
        v = QVBoxLayout(self)

        lbl = QLabel("Für wen ist die Rechnung?")
        f = QFont(); f.setPointSize(14); f.setBold(True)
        lbl.setFont(f)
        v.addWidget(lbl)

        self.e_search = QLineEdit()
        self.e_search.setPlaceholderText("Name oder Kundennr tippen …")
        self.e_search.setMinimumHeight(52)
        fs = QFont(); fs.setPointSize(12)
        self.e_search.setFont(fs)
        self.e_search.textChanged.connect(self._fuellen)
        v.addWidget(self.e_search)

        self.liste = QListWidget()
        self.liste.setIconSize(QSize(28, 28))
        self.liste.itemClicked.connect(self._waehlen)
        v.addWidget(self.liste, 1)

        row = QHBoxLayout()
        b_ohne = QPushButton("Ohne Kunden")
        b_ohne.setMinimumHeight(52)
        b_ohne.setProperty("class", "secondary")
        b_ohne.clicked.connect(self.reject)
        row.addWidget(b_ohne)
        v.addLayout(row)

        self._fuellen("")
        self.e_search.setFocus()

    def _fuellen(self, q):
        q = (q or "").strip().lower()
        self.liste.clear()
        for k in load_kunden():
            name = k.get("name", "")
            nr = k.get("kundennr", "")
            if q and q not in name.lower() and q not in nr.lower():
                continue
            freigabe = "✓ Rechnung freigeschaltet" \
                if k.get("kauf_auf_rechnung") \
                else "⚠ Nicht für Rechnung freigeschaltet"
            it = QListWidgetItem(f"{name}\n{nr} · {freigabe}")
            it.setData(Qt.UserRole, k)
            it.setSizeHint(QSize(0, 64))
            self.liste.addItem(it)

    def _waehlen(self, item):
        self.selected = item.data(Qt.UserRole)
        self.accept()
