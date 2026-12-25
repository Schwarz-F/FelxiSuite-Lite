"""Vorschau und Freigabe zur Übergabe an ein lokales Mailprogramm."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QTabWidget, QTextBrowser, QVBoxLayout)

from core.mailentwurf import MAIL_FELDER, REGEL_NAMEN, adresse_pruefen


class MailentwurfDialog(QDialog):
    def __init__(self, parent, regeln, nachricht, anhaenge, kandidaten, *,
                 beispiel=False, quellen=None, vorauswahl=""):
        super().__init__(parent)
        self.setWindowTitle("Mailvorschau mit Beispieldaten" if beispiel else "E-Mail-Entwurf prüfen")
        self.resize(620, 480)
        betreff, text, html, fehlend = nachricht
        layout = QVBoxLayout(self)
        daten = QFormLayout()
        layout.addLayout(daten)
        self.empfaenger = QComboBox()
        self.empfaenger.setEditable(True)
        self.empfaenger.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.empfaenger.addItem("")
        self.empfaenger.addItems(kandidaten)
        if vorauswahl and regeln["empfaengerregel"] == "beleg":
            self.empfaenger.setCurrentText(vorauswahl)
        daten.addRow("An", self.empfaenger)
        daten.addRow("Absenderkonto", self._text(
            regeln["absender"] or "Standardkonto des Mailprogramms"))
        daten.addRow("Antwortadresse", self._text(regeln["reply_to"] or "Adresse des Absenderkontos"))
        daten.addRow("Betreff", self._text(betreff))
        daten.addRow("Anhänge", self._text("\n".join(anhaenge) or "Keine"))

        folgen = QTabWidget()
        reintext = QTextBrowser()
        reintext.setPlainText(text)
        folgen.addTab(reintext, "Text")
        if html:
            formatiert = QTextBrowser()
            formatiert.setOpenLinks(False)
            formatiert.setHtml(html)
            folgen.addTab(formatiert, "HTML")
        if quellen:
            herkunft = QTextBrowser()
            herkunft.setPlainText("\n".join(f"{REGEL_NAMEN[feld]}: {quelle}"
                                           for feld, quelle in quellen.items()))
            folgen.addTab(herkunft, "Herkunft")
        layout.addWidget(folgen, 1)

        if fehlend:
            layout.addWidget(self._text("Leere Platzhalter: " +
                             ", ".join(MAIL_FELDER[feld] for feld in fehlend)))
        if not beispiel:
            layout.addWidget(self._text("Absenderkonto und Antwortadresse beim Öffnen prüfen. "
                                        "Die Übergabe bestätigt keinen Versand."))
        self.hinweis = self._text("")
        layout.addWidget(self.hinweis)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Close if beispiel
                                   else QDialogButtonBox.StandardButton.Cancel)
        knoepfe.rejected.connect(self.reject)
        layout.addWidget(knoepfe)
        if not beispiel:
            self.oeffnen = knoepfe.addButton("Im Mailprogramm öffnen", QDialogButtonBox.ButtonRole.AcceptRole)
            self.oeffnen.clicked.connect(self.accept)
            self.empfaenger.currentTextChanged.connect(self._adresse_aktualisieren)
            self._adresse_aktualisieren()

    @staticmethod
    def _text(text):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _adresse_aktualisieren(self):
        try:
            adresse = self.empfaengeradresse()
            hinweis = "" if adresse else "Bitte eine Empfängeradresse auswählen oder eingeben."
        except ValueError as exc:
            hinweis = str(exc)
        self.hinweis.setText(hinweis)
        self.oeffnen.setEnabled(not hinweis)

    def empfaengeradresse(self):
        return adresse_pruefen(self.empfaenger.currentText())
