"""Typspezifische Vorschlagslisten für die Reiseanbieter-Eingaben."""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ui.bedienhinweise import als_kurzinfo


class ReiseAnbieterlistenEditor(QWidget):
    SCHLUESSEL = "reise_anbieter_vorschlaege"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._werte = {}
        self._aktiv = None
        self._extra_gruppen = set()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        kopf = QHBoxLayout()
        label = QLabel("Anbieterliste:")
        self.liste = QComboBox()
        label.setBuddy(self.liste)
        self.liste.setAccessibleName("Anbieterliste")
        kopf.addWidget(label)
        kopf.addWidget(self.liste, 1)
        self.zuruecksetzen = QPushButton("Standard verwenden")
        self.zuruecksetzen.setProperty("class", "secondary")
        self.zuruecksetzen.clicked.connect(self._standard_wiederherstellen)
        kopf.addWidget(self.zuruecksetzen)
        layout.addLayout(kopf)
        self.eintraege = QPlainTextEdit()
        self.eintraege.setAccessibleName("Anbietervorschläge, ein Anbieter pro Zeile")
        self.eintraege.setPlaceholderText("Ein Anbieter pro Zeile")
        als_kurzinfo(self.eintraege, "Eine leere Liste schaltet die Vorschläge für diese Art aus. "
                     "Freie Eingaben bleiben möglich.")
        layout.addWidget(self.eintraege, 1)
        self.liste.currentTextChanged.connect(self._auswahl_gewechselt)
        self.eintraege.textChanged.connect(self._werte_uebernehmen)
        self.laden({})

    def laden(self, cfg):
        override = cfg.get(self.SCHLUESSEL)
        self._werte = {k: list(v) for k, v in (override or {}).items() if isinstance(v, list)} \
            if isinstance(override, dict) else {}
        self._extra_gruppen = set()
        self.gruppen_aktualisieren(cfg, bevorzugt="Hotel")

    def gruppen_aktualisieren(self, cfg, bevorzugt=None):
        from core.reise_anbieter import STANDARD_ANBIETER

        def optionen(feld):
            roh = feld.get("optionen") or []
            if isinstance(roh, str):
                roh = roh.split(",")
            return [x.strip() for x in roh if isinstance(x, str) and x.strip()]

        self._extra_gruppen.update(
            x for feld in (cfg.get("formular_felder") or []) if isinstance(feld, dict)
            and feld.get("key") == "leistung1.art" for x in optionen(feld))
        name = bevorzugt or self._aktiv
        extras = sorted((set(self._werte) | self._extra_gruppen) - set(STANDARD_ANBIETER), key=str.casefold)
        with QSignalBlocker(self.liste):
            self.liste.clear()
            self.liste.addItems([*STANDARD_ANBIETER, *extras])
            index = self.liste.findText(name or "")
            self.liste.setCurrentIndex(max(0, index))
        self._auswahl_gewechselt(self.liste.currentText())

    def _auswahl_gewechselt(self, gruppe):
        from core.reise_anbieter import anbieter_vorschlaege

        self._aktiv = gruppe
        with QSignalBlocker(self.eintraege):
            self.eintraege.setPlainText("\n".join(anbieter_vorschlaege({self.SCHLUESSEL: self._werte}, gruppe)))
        self.zuruecksetzen.setEnabled(gruppe in self._werte)

    def _werte_uebernehmen(self):
        if not self._aktiv:
            return
        eintraege, gesehen = [], set()
        for zeile in self.eintraege.toPlainText().splitlines():
            text = zeile.strip()
            if text and text.casefold() not in gesehen:
                eintraege.append(text)
                gesehen.add(text.casefold())
        self._werte[self._aktiv] = eintraege
        self.zuruecksetzen.setEnabled(True)

    def _standard_wiederherstellen(self):
        self._werte.pop(self._aktiv, None)
        self._auswahl_gewechselt(self.liste.currentText())

    def konfiguration(self):
        return {key: list(value) for key, value in self._werte.items()}
