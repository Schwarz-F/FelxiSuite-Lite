"""Einstellungen → Daten → Aufträge: ausschließlich Spalten und Filter."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QPushButton,
                               QMessageBox, QGroupBox)
from settings import load_ui_state
from core.auftragsansicht_config import SPALTEN, filter_ids, filter_speichern, spalten_speichern
from core.beleg_kategorien import konfiguration


class AuftragsAnsichtEditor(QWidget):
    def __init__(self, app=None, parent=None):
        super().__init__(parent)
        self.app = app
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Angezeigte Spalten und Filter"))
        cols = QGroupBox("Tabellenspalten (Reihenfolge mit ↑/↓ ändern)")
        cv = QVBoxLayout(cols)
        self.spalten = QListWidget()
        self.spalten.setAlternatingRowColors(False)
        self.spalten.setStyleSheet("""
            QListWidget { background:#242424; color:#e6e6e6;
                         border:1px solid #414141; outline:0; }
            QListWidget::item { min-height:25px; padding:3px 8px; }
            QListWidget::item:hover { background:#303b34; }
            QListWidget::item:selected { background:#24553d; color:#ffffff; }
        """)
        cv.addWidget(self.spalten)
        btns = QHBoxLayout()
        for name, delta in (("↑", -1), ("↓", 1)):
            b = QPushButton(name)
            b.clicked.connect(lambda _c=False, d=delta: self._bewegen(d))
            btns.addWidget(b)
        btns.addStretch()
        cv.addLayout(btns)
        layout.addWidget(cols, 2)
        filters = QGroupBox("Verfügbare Filter im Aufträge-Reiter")
        fv = QVBoxLayout(filters)
        self.filterliste = QListWidget()
        fv.addWidget(self.filterliste)
        layout.addWidget(filters, 1)
        zeile = QHBoxLayout()
        zeile.addStretch()
        reset = QPushButton("Neu laden")
        reset.clicked.connect(self.aktualisieren)
        save = QPushButton("Ansicht speichern")
        save.clicked.connect(self.speichern)
        zeile.addWidget(reset)
        zeile.addWidget(save)
        layout.addLayout(zeile)
        self.aktualisieren()

    def aktualisieren(self):
        state = load_ui_state().get("spalten", {}).get("auftraege.belege", {})
        order = state.get("reihenfolge") or list(SPALTEN)
        all_cols = [x for x in order if x in SPALTEN]
        all_cols.extend(x for x in SPALTEN if x not in all_cols)
        visible = state.get("sichtbar") or list(SPALTEN)
        self.spalten.clear()
        for x in all_cols:
            item = QListWidgetItem(x)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if x in visible else Qt.Unchecked)
            self.spalten.addItem(item)
        self.filterliste.clear()
        active = filter_ids()
        possible = (("alle", "Alle · Debitoren und Kreditoren"),
                    ("ausgang", "Debitoren · Ausgangsrechnungen"),
                    ("eingang", "Kreditoren · Eingangsrechnungen"))
        for id, txt in list(possible) + [("kategorie:"+x, x)
                        for x in konfiguration()["kategorien"]
                        if x not in ("Debitoren", "Kreditoren")]:
            item = QListWidgetItem(txt)
            item.setData(Qt.UserRole, id)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if id in active else Qt.Unchecked)
            self.filterliste.addItem(item)

    def _bewegen(self, delta):
        current = self.spalten.currentRow()
        ziel = current + delta
        if current < 0 or ziel < 0 or ziel >= self.spalten.count():
            return
        item = self.spalten.takeItem(current)
        self.spalten.insertItem(ziel, item)
        self.spalten.setCurrentRow(ziel)

    def speichern(self):
        visible = [self.spalten.item(i).text() for i in range(self.spalten.count())
                   if self.spalten.item(i).checkState() == Qt.Checked]
        order = [self.spalten.item(i).text() for i in range(self.spalten.count())]
        ids = [self.filterliste.item(i).data(Qt.UserRole)
               for i in range(self.filterliste.count())
               if self.filterliste.item(i).checkState() == Qt.Checked]
        if not visible or not ids:
            QMessageBox.warning(self, "Ansicht", "Mindestens eine Spalte und ein Filter erforderlich.")
            return
        spalten_speichern(visible, order)
        filter_speichern(ids)
        target = getattr(self.app, "uebersicht_tab", None)
        if target is not None:
            try:
                target.filter_neu_laden()
                from ui.spalten_wahl import wende_zustand_an
                wende_zustand_an(target.tree, "auftraege.belege")
            except (AttributeError, RuntimeError):
                pass
        QMessageBox.information(self, "Ansicht", "Spalten und Filter gespeichert.")
