import re
from decimal import Decimal, InvalidOperation
from PySide6.QtWidgets import QComboBox


def steuersatz_text(wert):
    original = str(wert if wert is not None else '').strip()
    try:
        zahl = Decimal(original.removesuffix('%').strip().replace(',', '.'))
        if not zahl.is_finite() or not 0 <= zahl <= 100:
            return original
        text = format(zahl, 'f')
    except InvalidOperation:
        return original
    return (text.rstrip('0').rstrip('.') if '.' in text else text).replace('.', ',') + ' %'


class SteuersatzFeld(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.addItems([steuersatz_text(n) for n in (19, 7, 0)])
        self.setAccessibleName("Steuersatz in Prozent")
        self.setToolTip("Prozentsatz zwischen 0 und 100 eingeben. Komma oder Punkt ist möglich.")
        self.lineEdit().editingFinished.connect(self._anzeigen)

    def setWert(self, wert):
        self.setEditText(steuersatz_text(wert))

    def wert(self):
        text = self.currentText().strip().removesuffix('%').strip().replace(',', '.')
        if not re.fullmatch(r'[0-9]+(?:[.][0-9]+)?', text) or not 0 <= Decimal(text) <= 100:
            raise ValueError("Bitte einen Steuersatz zwischen 0 und 100 Prozent eingeben.")
        return float(Decimal(text))

    def _anzeigen(self):
        try:
            self.wert()
        except ValueError:
            return  # Eingabe bis zur Korrektur behalten.
        text = self.currentText().strip().removesuffix('%').strip().replace(',', '.')
        self.setWert(Decimal(text))
