# -*- coding: utf-8 -*-
"""Beleg-Dialoge ohne zirkuläre Abhängigkeit vom Hauptfenster."""
from datetime import datetime
import uuid

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QCheckBox, QDialogButtonBox,
    QFormLayout, QLineEdit, QComboBox, QPlainTextEdit, QPushButton,
    QHBoxLayout, QFileDialog, QMessageBox, QWidget,
)
from core.beleg_konstanten import STATUS_LABELS, typ_artikel


def style_btn(btn, cls):
    btn.setProperty("class", cls)
    return btn


class ErstellAktionDialog(QDialog):
    def __init__(self, typ, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{typ} erstellt")
        self.setModal(True)
        self.result_choice = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            f"{typ_artikel(typ)} {typ} wurde gespeichert und ist in der\n"
            "Übersicht verfügbar.\n\nWas möchten Sie jetzt tun?"))
        self.cb_drucken = QCheckBox(f"{typ} drucken")
        self.cb_pdf = QCheckBox(f"{typ} als PDF exportieren")
        self.cb_pdf.setChecked(True)
        self.cb_kassenbon = QCheckBox(
            "Zusätzlich Kassenbon drucken (Thermodrucker)")
        if typ != "Kassenbon":
            lay.addWidget(self.cb_kassenbon)
        lay.addWidget(self.cb_drucken)
        lay.addWidget(self.cb_pdf)
        btns = QDialogButtonBox()
        btns.addButton("OK", QDialogButtonBox.AcceptRole)
        skip = btns.addButton("Nur speichern", QDialogButtonBox.RejectRole)
        style_btn(skip, "secondary")
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _accept(self):
        self.result_choice = (self.cb_drucken.isChecked(),
                              self.cb_pdf.isChecked(),
                              self.cb_kassenbon.isChecked())
        self.accept()


class ExterneRechnungDialog(QDialog):
    """Erfassung einer extern erstellten Rechnung."""

    def exec(self):
        from ui.browser_shell import browser_exec
        embedded = browser_exec(self)
        return super().exec() if embedded is None else embedded

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Externe Rechnung erfassen")
        self.setModal(True)
        self.result_record = None
        from ui.sizing import fit_to_screen
        from ui.responsive_forms import form_scroll
        fit_to_screen(self, 850, 720)
        outer = QVBoxLayout(self)
        host = QWidget()
        form = QFormLayout(host)
        outer.addWidget(form_scroll(host), 1)
        self.e_nummer = QLineEdit()
        self.typ_combo = QComboBox()
        self.typ_combo.addItems(["Rechnung", "Quittung", "Anforderung",
                                 "Lieferschein", "Gutschein"])
        self.e_datum = QLineEdit(datetime.now().strftime("%d.%m.%Y"))
        self.e_faellig = QLineEdit()
        self.e_empf = QLineEdit()
        self.e_empf_mail = QLineEdit()
        self.t_empf_adr = QPlainTextEdit()
        self.t_empf_adr.setFixedHeight(50)
        self.e_betrag = QLineEdit()
        self.e_bezahlt = QLineEdit("0")
        self.status_combo = QComboBox()
        self.status_combo.addItems(list(STATUS_LABELS.values()))
        self.t_positionen = QPlainTextEdit()
        self.t_positionen.setPlaceholderText(
            "Optional, eine Position pro Zeile:\n"
            "Name; Menge; Einzelpreis; MwSt")
        self.t_positionen.setFixedHeight(70)
        self.e_pdf = QLineEdit()
        self.e_pdf.setReadOnly(True)
        b_pdf = QPushButton("Original-PDF anhängen...")
        b_pdf.clicked.connect(self._pick_pdf)
        pdf_row = QHBoxLayout()
        pdf_row.addWidget(self.e_pdf)
        pdf_row.addWidget(b_pdf)
        form.addRow("Rechnungs-Nr.:", self.e_nummer)
        form.addRow("Typ:", self.typ_combo)
        form.addRow("Datum (TT.MM.JJJJ):", self.e_datum)
        form.addRow("Fällig (optional):", self.e_faellig)
        form.addRow("Empfänger:", self.e_empf)
        form.addRow("Empfänger-Adresse:", self.t_empf_adr)
        form.addRow("Empfänger-E-Mail:", self.e_empf_mail)
        form.addRow("Gesamtbetrag (EUR):", self.e_betrag)
        form.addRow("Bereits bezahlt (EUR):", self.e_bezahlt)
        form.addRow("Status:", self.status_combo)
        form.addRow("Positionen:", self.t_positionen)
        form.addRow("Original-Dokument:", pdf_row)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        outer.addWidget(btns)

    def _pick_pdf(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Original anhängen", "",
            "PDF / Bilder (*.pdf *.png *.jpg *.jpeg)")
        if p:
            self.e_pdf.setText(p)

    def _ok(self):
        try:
            betrag = float(self.e_betrag.text().replace(",", "."))
            bezahlt = float(self.e_bezahlt.text().replace(",", ".") or 0)
        except ValueError:
            return QMessageBox.critical(self, "Fehler",
                                        "Betrag/Bezahlt müssen Zahlen sein.")
        if not self.e_nummer.text().strip():
            return QMessageBox.critical(self, "Fehler",
                                        "Bitte eine Rechnungsnummer angeben.")
        items = []
        for line in self.t_positionen.toPlainText().splitlines():
            parts = [p.strip() for p in line.split(";")]
            if len(parts) >= 3 and parts[0]:
                try:
                    items.append({"name": parts[0], "beschreibung": "",
                                  "menge": float(parts[1].replace(",", ".")),
                                  "preis": float(parts[2].replace(",", ".")),
                                  "mwst": float(parts[3].replace(",", "."))
                                  if len(parts) > 3 else 19.0})
                except ValueError:
                    pass
        if not items:
            items = [{"name": "Externe Rechnung (Gesamtbetrag)",
                      "beschreibung": "importiert",
                      "menge": 1, "preis": betrag, "mwst": 0.0}]
        status_key = next((k for k, v in STATUS_LABELS.items()
                           if v == self.status_combo.currentText()),
                          "ausstehend")
        self.result_record = {
            "id": uuid.uuid4().hex,
            "rechnungsnummer": self.e_nummer.text().strip(),
            "typ": self.typ_combo.currentText(),
            "firma_snapshot": {}, "extern": True,
            "empfaenger": {"name": self.e_empf.text().strip(),
                           "adresse_zeilen":
                               [l for l in
                                self.t_empf_adr.toPlainText().splitlines()
                                if l.strip()],
                           "email": self.e_empf_mail.text().strip()},
            "items": items, "footer_notes": "",
            "datum": self.e_datum.text().strip(),
            "uhrzeit": datetime.now().strftime("%H:%M:%S"),
            "faellig": self.e_faellig.text().strip() or None,
            "gesamtbetrag": betrag, "bezahlter_betrag": bezahlt,
            "status": status_key, "mahnstufe": 0, "mahnungen": [],
            "pdf_pfad": self.e_pdf.text().strip() or None,
            "zahlung": None, "bestellnr": None,
        }
        self.accept()


