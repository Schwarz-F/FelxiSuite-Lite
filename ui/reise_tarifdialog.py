"""Auswahl eindeutig ausgewiesener Tarife beim Reiseangebotsimport."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel, QLineEdit,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)


class ReiseTarifDialog(QDialog):
    """User must explicitly confirm a specific publicly advertised tariff."""

    def __init__(self, hotel_name, tarife, parent=None):
        super().__init__(parent)
        self._tarife = list(tarife)
        self.setWindowTitle('Tarif auswählen')
        self.setMinimumSize(820, 380)
        self.resize(1000, 460)
        layout = QVBoxLayout(self)
        title = QLabel(f'Mehrere Tarife gefunden: {hotel_name}')
        title.setWordWrap(True)
        layout.addWidget(title)
        info = QLabel('Bitte den gemeinten Zimmer- und Preistarif auswählen. Preise aus Webseiten oder PDF-Ausdrucken '
                      'sind Momentaufnahmen; Buchbarkeit, Leistungen und Gesamtpreis beim Anbieter prüfen.')
        info.setWordWrap(True)
        layout.addWidget(info)
        search = QLineEdit(self)
        search.setPlaceholderText('Tarife nach Zimmer, Preis oder Bedingungen filtern …')
        layout.addWidget(search)
        table = QTableWidget(len(self._tarife), 6, self)
        table.setHorizontalHeaderLabels(('Tarif', 'Zimmer', 'Preis', 'Preisbezug', 'Bedingungen', 'Quelle'))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setWordWrap(True)
        table.setAlternatingRowColors(False)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.horizontalHeader().setStretchLastSection(True)
        for col, width in enumerate((180, 180, 110, 170, 240)):
            table.setColumnWidth(col, width)
        for row, rate in enumerate(self._tarife):
            for column, key in enumerate(('name', 'zimmer', 'preis', 'bezug', 'bedingungen')):
                item = QTableWidgetItem(str(rate.get(key) or '–'))
                item.setToolTip(str(rate.get(key) or ''))
                if column == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row, column, item)
            source = f'PDF · Seite {rate.get("pdf_seite")}' if rate.get('pdf_seite') else 'Webseite'
            item = QTableWidgetItem(source)
            item.setToolTip(str(rate.get('quelle') or rate.get('url') or source))
            table.setItem(row, 5, item)
            table.setRowHeight(row, 49)
        def filter_rows(term):
            term = term.casefold().strip()
            for row, rate in enumerate(self._tarife):
                haystack = ' '.join(str(rate.get(k) or '') for k in
                    ('name', 'zimmer', 'preis', 'bezug', 'bedingungen')).casefold()
                table.setRowHidden(row, bool(term and term not in haystack))
            if table.currentRow() >= 0 and table.isRowHidden(table.currentRow()):
                table.clearSelection()
        search.textChanged.connect(filter_rows)
        layout.addWidget(table, 1)
        buttons = QDialogButtonBox(self)
        choose = buttons.addButton('Diesen Tarif übernehmen', QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = buttons.addButton('Ohne Tarif fortfahren', QDialogButtonBox.ButtonRole.RejectRole)
        choose.setEnabled(False)
        table.itemSelectionChanged.connect(lambda: choose.setEnabled(table.currentRow() >= 0))
        choose.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        table.cellDoubleClicked.connect(lambda *_: self.accept())
        self.table = table
        layout.addWidget(buttons)

    def ausgewaehlter_tarif(self):
        row = self.table.currentRow()
        return self._tarife[row] if self.result() == QDialog.DialogCode.Accepted and 0 <= row < len(self._tarife) else None


def tarif_auswaehlen(parent, name, tarife):
    """Run on the GUI thread only; None means explicitly skip all tariffs."""
    dialog = ReiseTarifDialog(name, tarife, parent)
    dialog.exec()
    return dialog.ausgewaehlter_tarif()
