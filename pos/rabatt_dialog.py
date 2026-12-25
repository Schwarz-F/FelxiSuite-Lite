"""Touch- und tastaturbedienbare Rabatt-Eingabe für den Warenkorb."""

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout)

from core.format_de import fmt_eur
from ui.shell import svg_icon
from ui.sizing import fit_to_screen


def rabatt_betrag(gesamt, wert, einheit):
    """Gemeinsame Berechnung für Vorschau und tatsächlichen Warenkorb."""
    from core.berechnung import nachlass_betrag
    return nachlass_betrag(gesamt, wert, einheit)


class RabattDialog(QDialog):
    def __init__(self, gesamt, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rabatt")
        self.setModal(True)
        self.gesamt = gesamt
        self.einheit = "%"
        self.rabatt = None
        fit_to_screen(self, 480, 450)
        layout = QVBoxLayout(self)
        self.anzeige = QLineEdit()
        self.anzeige.setReadOnly(True)
        self.anzeige.setPlaceholderText("0")
        self.anzeige.setAccessibleName("Rabattwert")
        self.anzeige.setAlignment(Qt.AlignRight)
        self.anzeige.setMinimumHeight(52)
        font = self.anzeige.font()
        font.setPointSize(font.pointSize() + 8)
        self.anzeige.setFont(font)
        layout.addWidget(self.anzeige)
        self.live_euro = QLabel()
        self.live_euro.setAccessibleName("Rabattbetrag in Euro")
        layout.addWidget(self.live_euro)
        self.anzeige.textChanged.connect(self._euro_aktualisieren)

        unit = QHBoxLayout()
        self.einheiten = {}
        for zeichen, name in (("%", "Prozent"), ("€", "Euro")):
            button = QPushButton(zeichen)
            button.setAccessibleName(name)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setFixedHeight(48)
            button.clicked.connect(lambda _checked=False, u=zeichen: self._einheit_setzen(u))
            unit.addWidget(button)
            self.einheiten[zeichen] = button
        layout.addLayout(unit)

        feld = QGridLayout()
        self.tasten = {}
        for index, zeichen in enumerate(("7", "8", "9", "4", "5", "6", "1", "2", "3", "C", "0", ",")):
            button = QPushButton(zeichen)
            if zeichen == "C":
                button.setAccessibleName("Eingabe leeren")
            elif zeichen == ",":
                button.setAccessibleName("Komma")
            button.setProperty("class", "secondary")
            button.setAutoDefault(False)
            button.setFixedHeight(48)
            button.clicked.connect(lambda _checked=False, z=zeichen: self._eingeben(z))
            feld.addWidget(button, index // 3, index % 3)
            self.tasten[zeichen] = button
        rueck = QPushButton("⌫")
        rueck.setAccessibleName("Letztes Zeichen löschen")
        rueck.setToolTip(rueck.accessibleName())
        rueck.setProperty("class", "secondary")
        rueck.setAutoDefault(False)
        rueck.setFixedHeight(48)
        rueck.clicked.connect(lambda: self._eingeben("backspace"))
        feld.addWidget(rueck, 4, 0, 1, 3)
        self.tasten["backspace"] = rueck
        layout.addLayout(feld)
        self.hinweis = QLabel()
        self.hinweis.setWordWrap(True)
        self.hinweis.hide()
        layout.addWidget(self.hinweis)
        buttons = QDialogButtonBox()
        self.abbrechen = QPushButton()
        self.anwenden = QPushButton()
        for knopf, name, icon, klasse, rolle in (
            (self.abbrechen, "Abbrechen", '<path d="M6 6l12 12M18 6L6 18"/>',
             "danger", QDialogButtonBox.ButtonRole.RejectRole),
            (self.anwenden, "Rabatt anwenden", '<path d="m5 12 4 4L19 6"/>',
             "primary", QDialogButtonBox.ButtonRole.AcceptRole),
        ):
            knopf.setAccessibleName(name)
            knopf.setToolTip(name)
            knopf.setProperty("class", klasse)
            knopf.setIcon(svg_icon(icon, self.palette().brightText().color().name(), size=24))
            knopf.setIconSize(QSize(24, 24))
            knopf.setFixedSize(52, 48)
            buttons.addButton(knopf, rolle)
        self.anwenden.setDefault(True)
        self.anwenden.clicked.connect(self._bestaetigen)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for kind in (self.anzeige, *self.einheiten.values(), *self.tasten.values(),
                     self.anwenden, self.abbrechen):
            kind.installEventFilter(self)
        self._einheit_setzen(self.einheit)
        self.anzeige.setFocus()

    def _einheit_setzen(self, zeichen):
        self.einheit = zeichen
        for key, btn in self.einheiten.items():
            btn.setChecked(key == zeichen)
            btn.setProperty("class", "primary" if key == zeichen else "secondary")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.anzeige.setAccessibleDescription(self.einheiten[zeichen].accessibleName())
        self.hinweis.hide()
        self._euro_aktualisieren()

    def _euro_aktualisieren(self):
        self.live_euro.setVisible(self.einheit == "%")
        if self.einheit != "%":
            return
        try:
            wert = float(self.anzeige.text().replace(",", "."))
            betrag = fmt_eur(rabatt_betrag(self.gesamt, wert, "%"))
        except ValueError:
            betrag = "–"
        self.live_euro.setText("Rabattbetrag: " + betrag)

    def _eingeben(self, zeichen):
        alt = self.anzeige.text()
        if zeichen == "C":
            neu = ""
        elif zeichen == "backspace":
            neu = alt[:-1]
        elif zeichen in (".", ","):
            neu = (alt or "0") + "," if "," not in alt else alt
        elif len(alt) < 14:
            neu = alt + zeichen
        else:
            return
        self.anzeige.setText(neu)
        self.hinweis.hide()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            if obj is self.abbrechen and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.reject()
                return True
            if self._taste_bearbeiten(event):
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if self._taste_bearbeiten(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    def _taste_bearbeiten(self, event):
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        taste, text = event.key(), event.text()
        if taste in (Qt.Key_Return, Qt.Key_Enter):
            self._bestaetigen()
        elif taste == Qt.Key_Backspace:
            self._eingeben("backspace")
        elif taste in (Qt.Key_C, Qt.Key_Delete):
            self._eingeben("C")
        elif text in ("%", "€"):
            self._einheit_setzen(text)
        elif Qt.Key_0 <= taste <= Qt.Key_9:
            self._eingeben(str(taste - Qt.Key_0))
        elif taste in (Qt.Key_Comma, Qt.Key_Period) or text in (",", "."):
            self._eingeben(",")
        else:
            return False
        return True

    def _bestaetigen(self):
        try:
            wert = float(self.anzeige.text().replace(",", "."))
        except ValueError:
            return self._fehler("Bitte einen gültigen Rabattwert eingeben.")
        try:
            rabatt_betrag(self.gesamt, wert, self.einheit)
        except ValueError as exc:
            return self._fehler(str(exc))
        self.rabatt = (wert, self.einheit)
        self.accept()

    def _fehler(self, text):
        self.hinweis.setText(text)
        self.hinweis.show()
        self.anzeige.setFocus()
