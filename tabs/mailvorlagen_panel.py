"""Untertab 'E-Mail-Vorlagen' – Outlook-Vorlagen pro Belegtyp.

Aus der alten PersonalisierungPanel (personalisierung.py) extrahiert und
in den neuen Tab 'Dokumente & Vorlagen' verschoben. Gleiche Datenbasis
(MAIL_TEMPLATES aus core/mailer.py).
"""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton,
                               QComboBox, QGroupBox)

from core.mailer import (MAIL_TEMPLATES, DEFAULT_MAIL_TEMPLATES,
                         load_mail_overrides, load_mail_templates, save_mail_templates)


class MailvorlagenPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        outer = QVBoxLayout(self)

        gb = QGroupBox("Outlook-E-Mail-Vorlagen")
        v = QVBoxLayout(gb)
        trow = QHBoxLayout()
        trow.addWidget(QLabel("Vorlage:"))
        self.mail_typ_combo = QComboBox()
        self.mail_typ_combo.addItems(list(DEFAULT_MAIL_TEMPLATES.keys()))
        self.mail_typ_combo.currentTextChanged.connect(self._laden)
        trow.addWidget(self.mail_typ_combo)
        trow.addStretch()
        v.addLayout(trow)
        v.addWidget(QLabel("Betreff:"))
        self.mail_subject = QLineEdit()
        v.addWidget(self.mail_subject)
        v.addWidget(QLabel("Nachrichtentext:"))
        self.mail_body = QPlainTextEdit()
        self.mail_body.setMinimumHeight(160)
        v.addWidget(self.mail_body)
        ph = QLabel("Platzhalter: {anrede} {name} {nummer} {typ} {datum} "
                    "{faellig} {betrag} {offen} {firma} {zahlungshinweis} "
                    "{stufe} {storno_fuer}")
        ph.setStyleSheet("color: #8a8a8a;")
        v.addWidget(ph)
        btns = QHBoxLayout()
        b_save = QPushButton("Vorlage speichern")
        b_save.clicked.connect(self._speichern)
        b_reset = QPushButton("Diese Vorlage zurücksetzen")
        b_reset.setProperty("class", "secondary")
        b_reset.clicked.connect(self._zuruecksetzen)
        btns.addWidget(b_save)
        btns.addWidget(b_reset)
        btns.addStretch()
        v.addLayout(btns)
        outer.addWidget(gb)
        outer.addStretch()

        self._laden(self.mail_typ_combo.currentText())

    # ------------------------------------------------------------- Helpers
    def _laden(self, typ):
        tpl = load_mail_templates().get(typ, {})
        self.mail_subject.setText(tpl.get("betreff", ""))
        self.mail_body.setPlainText(tpl.get("text", ""))

    def refresh_forms(self):
        self._laden(self.mail_typ_combo.currentText())

    def _speichern(self):
        typ = self.mail_typ_combo.currentText()
        vorlagen = load_mail_overrides()
        vorlagen.setdefault(typ, {}).update(betreff=self.mail_subject.text(),
                                             text=self.mail_body.toPlainText())
        save_mail_templates(vorlagen)
        MAIL_TEMPLATES.clear()
        MAIL_TEMPLATES.update(load_mail_templates())
        self.app.statusBar().showMessage(
            f"E-Mail-Vorlage '{typ}' gespeichert.", 4000)

    def _zuruecksetzen(self):
        typ = self.mail_typ_combo.currentText()
        if typ in DEFAULT_MAIL_TEMPLATES:
            vorlagen = load_mail_overrides()
            eintrag = vorlagen.get(typ, {})
            for feld in ("betreff", "text"):
                eintrag.pop(feld, None)
            if not eintrag:
                vorlagen.pop(typ, None)
            save_mail_templates(vorlagen)
            MAIL_TEMPLATES.clear()
            MAIL_TEMPLATES.update(load_mail_templates())
            self._laden(typ)
            self.app.statusBar().showMessage(
                f"E-Mail-Vorlage '{typ}' zurückgesetzt.", 4000)
