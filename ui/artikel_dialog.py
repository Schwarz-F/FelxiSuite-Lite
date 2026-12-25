"""Popup zum Hinzufügen einer Position (statt Eingabezeile im Editor)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QComboBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView, QPushButton,
                               QAbstractItemView, QMessageBox)
from core.storage import load_artikelstamm
from ui.sizing import editable_columns, fit_to_screen
from ui.steuersatz_feld import SteuersatzFeld, steuersatz_text


class ArtikelHinzufuegenDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Position hinzufügen")
        self.setModal(True)
        fit_to_screen(self, 680, 520, min_w=540, min_h=420)
        self.result_item = None
        lay = QVBoxLayout(self)

        srow = QHBoxLayout()
        srow.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.textChanged.connect(self._refresh)
        srow.addWidget(self.e_search, 1)
        lay.addLayout(srow)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Artikel", "Artikelnr", "VK-Preis", "MwSt"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tree)
        self.tree.itemSelectionChanged.connect(self._uebernehmen_auswahl)
        self.tree.itemDoubleClicked.connect(lambda *_: self._ok())
        lay.addWidget(self.tree, 1)

        form = QFormLayout()
        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("Freitext möglich (ohne Artikelstamm)")
        self.e_beschreibung = QLineEdit()
        self.e_menge = QLineEdit()
        self.e_menge.setPlaceholderText("Leer lassen für Bemerkung")
        self.e_preis = QLineEdit()
        self.e_preis.setPlaceholderText("Leer lassen für Bemerkung")
        self.mwst_combo = SteuersatzFeld()
        form.addRow("Artikel:", self.e_name)
        form.addRow("Bemerkung:", self.e_beschreibung)
        form.addRow("Menge:", self.e_menge)
        form.addRow("Einzelpreis (EUR):", self.e_preis)
        form.addRow("MwSt (%):", self.mwst_combo)
        lay.addLayout(form)

        brow = QHBoxLayout()
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setProperty("class", "secondary")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Hinzufügen")
        b_ok.setMinimumHeight(36)
        b_ok.clicked.connect(self._ok)
        b_ok.setDefault(True)
        # Return im Suchfeld darf den Dialog nicht ohne result_item schließen.
        self.e_search.returnPressed.connect(self._enter_suche)
        brow.addWidget(b_cancel)
        brow.addStretch()
        brow.addWidget(b_ok)
        lay.addLayout(brow)
        self._refresh()

    def _refresh(self):
        q = self.e_search.text().strip().lower()
        self.tree.clear()
        for a in load_artikelstamm():
            hay = f"{a.get('name', '')} {a.get('artikelnr', '')}".lower()
            if q and q not in hay:
                continue
            it = QTreeWidgetItem([a.get("name", ""), a.get("artikelnr", ""),
                                  f"{a.get('vk_preis', 0):.2f} EUR",
                                  steuersatz_text(a.get("mwst", 19))])
            it.setData(0, Qt.UserRole, a)
            self.tree.addTopLevelItem(it)

    def _uebernehmen_auswahl(self):
        sel = self.tree.selectedItems()
        if not sel:
            return
        a = sel[0].data(0, Qt.UserRole)
        self.e_name.setText(a.get("name", ""))
        self.e_menge.setText("1")
        self.e_preis.setText(f"{a.get('vk_preis', 0):.2f}")
        self.mwst_combo.setWert(a.get("mwst", 19))

    def _enter_suche(self):
        # Bei genau einem Treffer den Artikel ohne weiteren Mausklick wählen.
        if not self.e_name.text().strip() and self.tree.topLevelItemCount() == 1:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._ok()

    def accept(self):
        # Qt ruft accept() selbst auf, sobald Enter als Default-Dialogaktion
        # verarbeitet wird. Immer erst validieren und result_item erzeugen.
        self._ok()

    def _ok(self):
        from core.positionen_bearbeitung import position_aus_dialog
        name = self.e_name.text().strip()
        art = next((a for a in load_artikelstamm()
                    if a.get("name", "").lower() == name.lower()), None)
        try:
            self.result_item = position_aus_dialog(
                name, self.e_beschreibung.text(), self.e_menge.text(),
                self.e_preis.text(), str(self.mwst_combo.wert()), art)
        except ValueError as exc:
            QMessageBox.warning(self, "Position", str(exc))
            return
        super().accept()