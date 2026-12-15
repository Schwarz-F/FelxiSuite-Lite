"""Grafischer, schlüsselbasierter Feldmapping-Editor für Stammdatenbeziehungen.

Quell- und Zielschlüssel werden aus demselben Stammdatenkatalog wie der
Formulardesigner gelesen. Keine freien, fehleranfälligen Mapping-Zeichenketten.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QTableWidget, QTableWidgetItem, QComboBox, QPushButton, QDialogButtonBox,
    QMessageBox, QHeaderView)


def bereichsfelder(bereich):
    if not bereich:
        return []
    from core.stammdaten_feldkatalog import editor_konfiguration
    from core.stammdaten_eigenschaften import laden
    cfg = editor_konfiguration(bereich, laden(bereich))
    return [(str(f.get('key')), str(f.get('label') or f.get('key')))
            for f in cfg.get('felder', []) if f.get('key')]


class FeldmappingDialog(QDialog):
    """Auswahldialog für Mapping Quellfeld -> Zielfeld, ohne Freitextparser."""

    def __init__(self, quelle, ziel, mapping=None, parent=None, *, zielfelder=None, ausgeschlossen=None):
        super().__init__(parent)
        self.setObjectName('feldmappingDialog')
        self.setWindowTitle('Felder zuordnen')
        self.resize(650, 425)
        self.quellfelder = bereichsfelder(quelle)
        self.zielfelder = (list(zielfelder) if zielfelder is not None
                           else bereichsfelder(ziel))
        ausgeschlossen = set(ausgeschlossen or ())
        self.zielfelder = [(key, label) for key, label in self.zielfelder
                          if key not in ausgeschlossen]
        self._result = None
        root = QVBoxLayout(self)
        headline = QLabel('Welche Eigenschaften sollen miteinander verknüpft werden?')
        headline.setWordWrap(True)
        root.addWidget(headline)
        self.hinweis = QLabel(self)
        self.hinweis.setWordWrap(True)
        if not self.zielfelder:
            self.hinweis.setText(
                'Keine beschreibbaren Zielfelder vorhanden. Legen Sie im '
                'Dateneditor eine weitere Eigenschaft an. Das '
                'Verknüpfungsfeld selbst kann nicht gleichzeitig Ziel sein.')
        elif not self.quellfelder:
            self.hinweis.setText('Der gewählte Quellbereich hat keine Felder.')
        else:
            self.hinweis.hide()
        root.addWidget(self.hinweis)
        self.table = QTableWidget(0, 3, self)
        self.table.setObjectName('feldmappingTabelle')
        self.table.setHorizontalHeaderLabels(['Quellfeld', 'Zielfeld', ''])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.setColumnWidth(2, 52)
        self.table.verticalHeader().setVisible(False)
        root.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton('+ Zuordnung')
        add.setObjectName('feldmappingHinzufuegen')
        add.clicked.connect(self.add_row)
        add.setEnabled(bool(self.quellfelder and self.zielfelder))
        row.addWidget(add)
        row.addStretch()
        root.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        for src, dst in (mapping or {}).items():
            self.add_row(src, dst)

    def add_row(self, quelle='', ziel=''):
        if not self.quellfelder or not self.zielfelder:
            return
        pos = self.table.rowCount()
        self.table.insertRow(pos)
        src = QComboBox(self.table)
        dst = QComboBox(self.table)
        for key, name in self.quellfelder:
            src.addItem(name + ' (' + key + ')', key)
        for key, name in self.zielfelder:
            dst.addItem(name + ' (' + key + ')', key)
        if src.findData(quelle) >= 0:
            src.setCurrentIndex(src.findData(quelle))
        elif quelle:
            src.setCurrentIndex(-1)
        if dst.findData(ziel) >= 0:
            dst.setCurrentIndex(dst.findData(ziel))
        elif ziel:
            # Ungueltige gespeicherte Schluessel nicht unbemerkt durch
            # den ersten Vorschlag ersetzen und danach ueberschreiben.
            dst.setCurrentIndex(-1)
        self.table.setCellWidget(pos, 0, src)
        self.table.setCellWidget(pos, 1, dst)
        remove = QPushButton('×', self.table)
        remove.setToolTip('Zuordnung entfernen')
        remove.clicked.connect(lambda _=False, button=remove: self._remove_button(button))
        self.table.setCellWidget(pos, 2, remove)

    def _remove_button(self, button):
        for i in range(self.table.rowCount()):
            if self.table.cellWidget(i, 2) is button:
                self.table.removeRow(i)
                return

    def mapping(self):
        result = {}
        for i in range(self.table.rowCount()):
            source = self.table.cellWidget(i, 0).currentData()
            target = self.table.cellWidget(i, 1).currentData()
            if not source or not target:
                raise ValueError('Bitte für jede Zeile ein Quell- und Zielfeld auswählen.')
            if source in result:
                raise ValueError('Ein Quellfeld darf nicht mehrfach zugeordnet werden.')
            result[source] = target
        return result

    def _accept(self):
        try:
            self._result = self.mapping()
        except ValueError as exc:
            QMessageBox.warning(self, 'Feldzuordnung', str(exc))
            return
        self.accept()

    def ergebnis(self):
        return dict(self._result if self._result is not None else self.mapping())
