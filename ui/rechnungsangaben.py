"""Liefer-/Leistungsangaben und Käuferreferenz im Rechnungsformular."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLineEdit

from services.e_rechnung import LEISTUNGSFELDER, leistungswerte
from ui.formular_zeitfelder import DatumEingabe


class Rechnungsangaben(QGroupBox):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__("Lieferung und Leistung", parent)
        self.form = QFormLayout(self)
        self.modus = QComboBox(self)
        self.modus.addItem("Einzelnes Liefer-/Leistungsdatum", "datum")
        self.modus.addItem("Leistungszeitraum", "zeitraum")
        self.form.addRow("Lieferung oder Leistung:", self.modus)
        self.felder = {}
        for key, label in LEISTUNGSFELDER.items():
            field = self.felder[key] = (QLineEdit(self) if key == "lieferland"
                                         else DatumEingabe(self))
            field.setObjectName(key)
            field.setPlaceholderText("DE" if key == "lieferland" else "TT.MM.JJJJ")
            if key == "lieferland":
                field.setToolTip("Bei ZUGFeRD mit Leistungszeitraum erforderlich.")
            self.form.addRow(label + ":", field)
            field.textChanged.connect(self.changed)
        self.referenz = QLineEdit(self)
        self.referenz.setObjectName("kaeuferreferenz")
        self.referenz.setToolTip("Automatische Vorbelegung. Eine vom Empfänger vorgegebene Referenz, "
                                 "etwa eine Leitweg-ID, kann hier eingetragen werden.")
        self.form.addRow("Käuferreferenz / Leitweg-ID:", self.referenz)
        self.referenz.textChanged.connect(self.changed)
        self.modus.currentIndexChanged.connect(self._modus_gewechselt)
        self._modus_gewechselt()

    def _modus_gewechselt(self, *_):
        zeitraum = self.modus.currentData() == "zeitraum"
        for key, field in self.felder.items():
            visible = zeitraum if key != "leistungsdatum" else not zeitraum
            self.form.setRowVisible(field, visible or (key == "lieferland" and bool(field.text())))
        self.changed.emit()

    def laden(self, record):
        values = leistungswerte(record)
        for key, field in self.felder.items():
            field.setText(values[key])
        has_period = values["leistungszeitraum_von"] or values["leistungszeitraum_bis"]
        self.modus.setCurrentIndex(1 if has_period and not values["leistungsdatum"] else 0)
        self._modus_gewechselt()
        imported = record.get("e_rechnung_import") or {}
        reference = record.get("kaeuferreferenz", imported.get("kaeuferreferenz"))
        self.referenz.setText("" if record.get("kaeuferreferenz_automatisch")
                              else str(reference or ""))

    def daten(self, *, kundenreferenz="", ersatzreferenz=""):
        keys = ("leistungsdatum", "lieferland")
        if self.modus.currentData() == "zeitraum":
            keys = ("leistungszeitraum_von", "leistungszeitraum_bis", "lieferland")
        values = {key: field.text().strip() if key in keys else ""
                  for key, field in self.felder.items()}
        manual = self.referenz.text().strip()
        values["kaeuferreferenz"] = manual or kundenreferenz or ersatzreferenz
        values["kaeuferreferenz_automatisch"] = bool(not manual and (kundenreferenz or ersatzreferenz))
        return values
