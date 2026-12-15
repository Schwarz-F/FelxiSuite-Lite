"""E-Mail-Vorlagen als Bestandteil der Dokument-/Auftragsart-Editoren.

Das Formular hält Änderungen lokal bis zum Speichern des Typs.
"""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QComboBox, QFormLayout, QCheckBox, QGroupBox)

from core.mailer import (DEFAULT_MAIL_TEMPLATES, MAIL_TEMPLATES,
                         load_mail_templates, save_mail_templates)


class TypEmailEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.typ = ""
        outer = QVBoxLayout(self)
        outer.addWidget(QLabel("E-Mail-Betreff:"))
        self.betreff = QLineEdit()
        outer.addWidget(self.betreff)
        outer.addWidget(QLabel("E-Mail-Text:"))
        self.text = QPlainTextEdit()
        outer.addWidget(self.text, 1)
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
        self.reise_antworten_aktiv = QCheckBox(
            "Antwortmöglichkeiten (Zusage, Absage, Änderungswunsch) in der Mail anzeigen")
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
        info = QLabel("Die Antwort öffnet beim Empfänger eine vorbereitete E-Mail. "
                      "Sie ist keine kostenpflichtige Buchung und wird ohne "
                      "eingerichteten Postfachabruf nicht automatisch als Status übernommen.")
        info.setWordWrap(True)
        reise_form.addRow(info)
        outer.addWidget(self.reise_antworten)
        self.reise_antworten.hide()
        hilfe = QLabel("Platzhalter: {name}, {nummer}, {typ}, {datum}, {firma}, "
                       "{betrag}, {faellig}, {anrede}, {offen}, {zahlungshinweis}")
        hilfe.setWordWrap(True)
        outer.addWidget(hilfe)

    def laden(self, typ, auftrag=False):
        self.typ = ("auftrag:" if auftrag else "") + str(typ)
        self.rechnungsanlage_zeile.setVisible(not auftrag and typ == "Rechnung")
        self.reise_antworten.setVisible(not auftrag and typ == "Reiseplanung")
        vorlagen = load_mail_templates()
        d = vorlagen.get(self.typ) or vorlagen.get(typ) or \
            DEFAULT_MAIL_TEMPLATES.get(typ) or {
                "betreff": "{typ} {nummer} – {firma}",
                "text": ("{anrede}\n\nanbei erhalten Sie {typ} {nummer} "
                         "vom {datum}.\n\nMit freundlichen Grüßen\n{firma}"),
            }
        self.betreff.setText(d.get("betreff", ""))
        self.text.setPlainText(d.get("text", ""))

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
        vorlagen = load_mail_templates()  # kein Mischen verschiedener Datenprofile
        vorlagen[self.typ] = {"betreff": self.betreff.text(),
                             "text": self.text.toPlainText()}
        save_mail_templates(vorlagen)
        MAIL_TEMPLATES.clear()
        MAIL_TEMPLATES.update(vorlagen)
