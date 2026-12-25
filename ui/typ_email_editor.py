"""E-Mail-Vorlagen als Bestandteil der Dokument-/Auftragsart-Editoren.

Das Formular hält Änderungen lokal bis zum Speichern des Typs.
"""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QComboBox, QFormLayout, QCheckBox,
                               QGroupBox, QScrollArea, QPushButton, QMessageBox)

from core.mailer import MAIL_TEMPLATES, load_mail_overrides, load_mail_templates, save_mail_templates
from core.mailentwurf import (MAIL_FELDER, adresse_pruefen, beispielbeleg,
                              gemeinsamer_entwurf_aktiv, nachricht_rendern, regeln_fuer)


class _MailOptionen(QWidget):
    """Zwei Spalten bei Platz, sonst dieselben Eingaben untereinander."""
    def resizeEvent(self, event):
        super().resizeEvent(event)
        layout = self.layout()
        richtung = QHBoxLayout.LeftToRight if event.size().width() >= 710 else QHBoxLayout.TopToBottom
        if layout.direction() != richtung:
            layout.setDirection(richtung)


class TypEmailEditor(QWidget):
    def __init__(self, parent=None, *, kompakt=False):
        super().__init__(parent)
        self.typ = ""
        self._dokumenttyp = ""
        self._auftragsart = ""
        rahmen = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        rahmen.addWidget(scroll)
        inhalt = QWidget()
        scroll.setWidget(inhalt)
        outer = QVBoxLayout(inhalt)
        if kompakt:
            rahmen.setContentsMargins(0, 0, 0, 0)
            outer.setContentsMargins(12, 10, 12, 10)
            outer.setSpacing(6)
            self.entwurfsoptionen = _MailOptionen()
            optionen = QHBoxLayout(self.entwurfsoptionen)
            optionen.setContentsMargins(0, 0, 0, 0)
            optionen.setSpacing(8)
            optionen.setDirection(QHBoxLayout.TopToBottom)
            spalten = []
            for _ in range(2):
                form = QFormLayout()
                form.setRowWrapPolicy(QFormLayout.WrapLongRows)
                form.setVerticalSpacing(4)
                optionen.addLayout(form, 1)
                spalten.append(form)
        else:
            self.entwurfsoptionen = QWidget()
            form = QFormLayout(self.entwurfsoptionen)
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            spalten = [form, form]
        self.absender = QLineEdit()
        self.absender.setPlaceholderText("Standardkonto des Mailprogramms")
        self.reply_to = QLineEdit()
        self.reply_to.setPlaceholderText("Adresse des Absenderkontos")
        self.empfaengerregel = QComboBox()
        self.empfaengerregel.addItem("Gespeicherte Belegadresse vorwählen", "beleg")
        self.empfaengerregel.addItem("Empfänger bewusst auswählen", "auswahl")
        self.anlage = QComboBox()
        self.anlage.addItem("Beleg-PDF", "pdf")
        self.anlage.addItem("Ohne Anhang", "keine")
        self.antwortmodus = QComboBox()
        self.antwortmodus.addItem("Normale E-Mail-Antwort", "normal")
        self.antwortmodus.addItem("Keine besondere Rückmeldefunktion", "keine")
        self.ausloeser = QComboBox()
        self.ausloeser.addItem("Manuell und nach Erstellung", "alle")
        self.ausloeser.addItem("Nur manuell", "manuell")
        for i, (label, feld) in enumerate((
                ("Absenderadresse", self.absender), ("Reply-To", self.reply_to),
                ("Empfängerregel", self.empfaengerregel), ("Anhang", self.anlage),
                ("Antwortmodus", self.antwortmodus), ("Entwurf anbieten", self.ausloeser))):
            spalten[i // 3].addRow(label, feld)
        outer.addWidget(self.entwurfsoptionen)
        outer.addWidget(QLabel("E-Mail-Betreff:"))
        self.betreff = QLineEdit()
        outer.addWidget(self.betreff)
        outer.addWidget(QLabel("E-Mail-Text:"))
        self.text = QPlainTextEdit()
        self.text.setMinimumHeight(110)
        outer.addWidget(self.text)
        self.html = QPlainTextEdit()
        self.html.setPlaceholderText("Optional, z. B. <p>Guten Tag <strong>{name}</strong></p>")
        self.html.setMaximumHeight(100)
        self.html_label = QLabel("Formatierter Nachrichtentext (HTML, optional)")
        outer.addWidget(self.html_label)
        outer.addWidget(self.html)
        # Rechnung: Ausgabedatei beim regulären E-Mail-Versand. Die Wahl
        # gehört zur Dokumenttyp-Registry und nicht zum reinen Text-Template.
        self.rechnungsanlage_zeile = QWidget(self)
        anlagen_layout = QFormLayout(self.rechnungsanlage_zeile)
        anlagen_layout.setContentsMargins(0, 0, 0, 0)
        self.rechnungsanlage = QComboBox(self.rechnungsanlage_zeile)
        self.rechnungsanlage.addItem("Normale Rechnung (PDF)", "normal")
        self.rechnungsanlage.addItem("XRechnung (UBL-XML)", "xrechnung")
        self.rechnungsanlage.addItem("ZUGFeRD (PDF mit EN-16931-XML)", "zugferd")
        self.rechnungsanlage.setToolTip(
            "Bei XRechnung oder ZUGFeRD erstellt der E-Mail-Versand die "
            "strukturierte Rechnung. Fehlende Pflichtfelder werden gemeldet.")
        anlagen_layout.addRow("Rechnung als E-Mail-Anhang:", self.rechnungsanlage)
        outer.addWidget(self.rechnungsanlage_zeile)
        self.rechnungsanlage_zeile.hide()
        self.reise_antworten = QGroupBox("Rückmeldung zur Reiseplanung", self)
        reise_form = QFormLayout(self.reise_antworten)
        reise_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        reise_form.setVerticalSpacing(4)
        self.reise_antworten_aktiv = QCheckBox("Antwortmöglichkeiten in der E-Mail anzeigen")
        self.reise_antworten_aktiv.setToolTip("Zusage, Absage und Änderungswunsch in der E-Mail anbieten.")
        reise_form.addRow(self.reise_antworten_aktiv)
        self.reise_antwortadresse = QLineEdit()
        self.reise_antwortadresse.setPlaceholderText(
            "Leer lassen: E-Mail-Adresse des ausstellenden Unternehmens")
        reise_form.addRow("Antwortadresse (optional):", self.reise_antwortadresse)
        self.reise_antwort_labels = {}
        for code, bezeichnung in (("zusage", "Zusage"), ("absage", "Absage"),
                                   ("aenderung", "Änderungswunsch")):
            feld = QLineEdit()
            reise_form.addRow("Schaltfläche " + bezeichnung + ":", feld)
            self.reise_antwort_labels[code] = feld
        from ui.bedienhinweise import als_kurzinfo
        for feld in self.reise_antwort_labels.values():
            als_kurzinfo(feld, "Öffnet beim Empfänger eine vorbereitete E-Mail, keine Buchung. "
                         "Automatische Statusübernahme benötigt einen eingerichteten Postfachabruf.")
        outer.addWidget(self.reise_antworten)
        self.reise_antworten.hide()
        werkzeuge = QHBoxLayout()
        self.platzhalter = QComboBox()
        for key, label in MAIL_FELDER.items():
            self.platzhalter.addItem(label, "{" + key + "}")
        einfuegen = QPushButton("In Text einfügen")
        einfuegen.clicked.connect(lambda: self.text.insertPlainText(self.platzhalter.currentData()))
        werkzeuge.addWidget(self.platzhalter, 1)
        werkzeuge.addWidget(einfuegen)
        outer.addLayout(werkzeuge)
        aktionen = QHBoxLayout()
        vorschau = QPushButton("Mailvorschau")
        vorschau.clicked.connect(self._vorschau)
        zurueck = QPushButton("Mailvorlage auf Vorgabe zurücksetzen")
        zurueck.clicked.connect(self._zuruecksetzen)
        aktionen.addWidget(vorschau)
        aktionen.addWidget(zurueck)
        outer.addLayout(aktionen)

    def laden(self, typ, auftrag=False, cfg=None, *, vertrag=False):
        self.typ = ("auftrag:" if auftrag else "") + str(typ)
        self._dokumenttyp = "Bestellung" if auftrag else typ
        self._auftragsart = typ if auftrag else ""
        self.rechnungsanlage_zeile.setVisible(not auftrag and typ == "Rechnung")
        self.reise_antworten.setVisible(not auftrag and typ == "Reiseplanung")
        aktiv = vertrag or auftrag or gemeinsamer_entwurf_aktiv(typ, cfg)
        for feld in (self.entwurfsoptionen, self.html_label, self.html):
            feld.setVisible(aktiv)
        self.anlage.setEnabled(typ not in ("Rechnung", "Mahnung") and not (vertrag or auftrag))
        self.ausloeser.setEnabled(not vertrag)
        self._regeln_laden(load_mail_overrides())
        self.anlage.setItemText(0, "Gespeicherte Vertragsfassung (PDF)" if vertrag else "Beleg-PDF")

    def _regeln_laden(self, vorlagen):
        self._eigene_regeln = dict(vorlagen.get(self.typ, {}))
        d, self._quellen = regeln_fuer(self._dokumenttyp, auftragsart=self._auftragsart,
                                      vorlagen=vorlagen)
        for name in ("betreff", "absender", "reply_to"):
            getattr(self, name).setText(d[name])
        for name in ("text", "html"):
            getattr(self, name).setPlainText(d[name])
        for name in ("empfaengerregel", "anlage", "antwortmodus", "ausloeser"):
            combo = getattr(self, name)
            combo.setCurrentIndex(max(0, combo.findData(d[name])))
        self._anfangsregeln = self._formularregeln()

    def _formularregeln(self):
        return {
            "betreff": self.betreff.text(), "text": self.text.toPlainText(),
            "html": self.html.toPlainText(), "absender": self.absender.text().strip(),
            "reply_to": self.reply_to.text().strip(), "anlage": self.anlage.currentData(),
            "empfaengerregel": self.empfaengerregel.currentData(),
            "antwortmodus": self.antwortmodus.currentData(), "ausloeser": self.ausloeser.currentData(),
        }

    def _zuruecksetzen(self):
        vorlagen = load_mail_overrides()
        vorlagen.pop(self.typ, None)
        self._regeln_laden(vorlagen)

    def _vorschau(self):
        from ui.mailentwurf_dialog import MailentwurfDialog

        regeln = self._formularregeln()
        try:
            self.pruefen()
            nachricht = self._beispielnachricht(regeln)
        except ValueError as exc:
            QMessageBox.warning(self, "Mailvorschau", str(exc))
            return
        art = self.rechnungsanlage.currentData() if self._dokumenttyp == "Rechnung" else regeln["anlage"]
        anhaenge = {"keine": [], "xrechnung": ["DEMO-104.xml · XRechnung"],
                   "zugferd": ["DEMO-104.pdf · ZUGFeRD"]}.get(art, ["DEMO-104.pdf"])
        quellen = {feld: ("Ungespeicherte Änderung" if wert != self._anfangsregeln[feld]
                          else self._quellen[feld]) for feld, wert in regeln.items()}
        addr = "kunde@example.invalid"
        MailentwurfDialog(self, regeln, nachricht, anhaenge, [addr], beispiel=True,
                          quellen=quellen, vorauswahl=addr).exec()

    def pruefen(self, *, nur_aenderungen=False):
        regeln = self._formularregeln()
        if nur_aenderungen and regeln == self._anfangsregeln:
            return
        adresse_pruefen(regeln["absender"])
        adresse_pruefen(regeln["reply_to"])
        self._beispielnachricht(regeln)

    def _beispielnachricht(self, regeln):
        return nachricht_rendern(regeln, beispielbeleg(self._dokumenttyp),
            mahn_stufe=2 if self._dokumenttyp == "Mahnung" else None,
            zusatz={"mahnnummer": "M-2DEMO-104", "mahnforderung": "von 119.00 EUR",
                    "dokumente": "Bestellbestätigung, Rechnung"})

    def rueckmeldung_laden(self, cfg):
        from core.reise_rueckmeldung import STANDARD_LABELS
        cfg = cfg or {}
        self.reise_antworten_aktiv.setChecked(cfg.get("email_rueckmeldung_aktiv", True))
        self.reise_antwortadresse.setText(cfg.get("email_rueckmeldung_antwortadresse") or "")
        labels = cfg.get("email_rueckmeldung_labels") or {}
        for code, feld in self.reise_antwort_labels.items():
            feld.setText(str(labels.get(code) or STANDARD_LABELS[code]))

    def rueckmeldung_einstellungen(self):
        from core.reise_rueckmeldung import STANDARD_LABELS, _mailadresse
        adresse = self.reise_antwortadresse.text().strip()
        if adresse and not _mailadresse(adresse):
            raise ValueError("Die Antwortadresse für Reiseplanungen ist ungültig.")
        return {
            "email_rueckmeldung_aktiv": self.reise_antworten_aktiv.isChecked(),
            "email_rueckmeldung_antwortadresse": adresse,
            "email_rueckmeldung_labels": {
                code: feld.text().strip() or STANDARD_LABELS[code]
                for code, feld in self.reise_antwort_labels.items()
            },
        }

    def rechnungsanlage_laden(self, cfg):
        index = self.rechnungsanlage.findData(
            (cfg or {}).get("email_rechnung_anlage", "normal"))
        self.rechnungsanlage.setCurrentIndex(max(0, index))

    def speichern(self):
        if not self.typ:
            return
        vorlagen = load_mail_overrides()
        eigene = {**self._eigene_regeln, **{
            name: wert for name, wert in self._formularregeln().items()
            if wert != self._anfangsregeln[name]}}
        if eigene:
            vorlagen[self.typ] = eigene
        else:
            vorlagen.pop(self.typ, None)
        save_mail_templates(vorlagen)
        MAIL_TEMPLATES.clear()
        MAIL_TEMPLATES.update(load_mail_templates())
