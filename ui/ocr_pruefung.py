"""OCR mit Benutzerprüfung; nur explizit bestätigte Beträge werden übernommen."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit,
    QPushButton, QMessageBox, QPlainTextEdit, QFormLayout,
)

# Prozessweit maximal zwei parallele OCR-Analysen; die Qt-Oberfläche bleibt frei.
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="beleg-ocr")


class OcrPruefdialog(QDialog):
    def __init__(self, pfad, kategorie="", parent=None, belegnr=None):
        super().__init__(parent)
        self.setWindowTitle("Beleg hinzufügen – Betrag und Kostenart prüfen")
        self.resize(570, 440)
        self.resultat = None
        self._data = None
        self._future = _POOL.submit(self._lesen, pfad)
        layout = QVBoxLayout(self)
        self.belegnr = QLabel(
            f"Beleg Nr. {belegnr} · {Path(pfad).name}"
            if belegnr is not None else Path(pfad).name)
        self.belegnr.setStyleSheet("font-weight:600; color:#7fcaab; padding:6px 0;")
        layout.addWidget(self.belegnr)
        self.info = QLabel("Beträge werden lokal ermittelt. Bitte Betrag und Kostenart überprüfen.")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        form = QFormLayout()
        self.betraege = QComboBox()
        self.betraege.setEnabled(False)
        self.betraege.currentIndexChanged.connect(self._betrag_gewaehlt)
        form.addRow("Erkannte Beträge:", self.betraege)
        self.betrag = QLineEdit()
        self.betrag.setPlaceholderText("0,00")
        form.addRow("Geprüfter Betrag (EUR):", self.betrag)
        self.kategorie = QComboBox()
        self.kategorie.addItems(["Bitte auswählen", "Fahrt", "Übernachtung", "Verpflegung", "Bewirtung", "Sonstige"])
        self._manuell_kategorie = bool(kategorie)
        self.kategorie.setCurrentText(kategorie if kategorie else "Bitte auswählen")
        form.addRow("Kostenart:", self.kategorie)
        layout.addLayout(form)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("Fundstelle im Beleg wird hier angezeigt.")
        layout.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.ok = QPushButton("Geprüften Betrag übernehmen")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self._uebernehmen)
        abbruch = QPushButton("Abbrechen")
        abbruch.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(abbruch)
        ohne_betrag = QPushButton("Ohne Betrag anhängen")
        ohne_betrag.clicked.connect(self._ohne_betrag)
        row.addWidget(ohne_betrag)
        row.addWidget(self.ok)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._poll)
        self.finished.connect(self._ocr_schliessen)
        self.timer.start()

    def _ocr_schliessen(self, _result):
        """Geschlossene Dialoge duerfen weder pollen noch Jobs anstauen."""
        self.timer.stop()
        # cancel() stoppt wartende Aufgaben, unterbricht aber keine gerade
        # laufende OCR — diese darf im Worker kontrolliert auslaufen.
        self._future.cancel()

    @staticmethod
    def _lesen(pfad):
        from services.beleg_ocr import pruefe_beleg
        return pruefe_beleg(pfad)

    def _poll(self):
        if not self._future.done():
            return
        self.timer.stop()
        try:
            self._data = self._future.result()
        except Exception as exc:
            self.info.setText(f"OCR nicht möglich: {exc}")
            self.text.setPlainText("Bitte eine lokale Tesseract-Installation prüfen oder den Betrag manuell erfassen.")
            self.ok.setEnabled(True)  # manuelle Eingabe nach OCR-Fehler zulässig
            return
        kandidaten = self._data["kandidaten"]
        vorschlag = self._data.get("kostenart_vorschlag") or {}
        if vorschlag.get("kategorie") and not self._manuell_kategorie:
            self.kategorie.setCurrentText(vorschlag["kategorie"])
        erklaerung = (f" · Kostenart-Vorschlag: {vorschlag['kategorie']} "
                      f"({vorschlag['sicherheit']}; Hinweise: {', '.join(vorschlag.get('hinweise', [])[:3])})"
                      if vorschlag.get("kategorie") else "")
        self.info.setText(f"{self._data['quelle']}: {len(kandidaten)} mögliche Beträge" +
                          erklaerung + ". Bitte Betrag und Kostenart selbst prüfen.")
        for k in kandidaten:
            self.betraege.addItem(f"{k['betrag'].replace('.', ',')} € · {k['fundstelle'][:65]}", k)
        self.betraege.setEnabled(bool(kandidaten))
        self.ok.setEnabled(True)
        if kandidaten:
            self.betraege.setCurrentIndex(0)
            self._betrag_gewaehlt(0)
        else:
            self.text.setPlainText(self._data.get("text", "")[:1600])

    def _betrag_gewaehlt(self, index):
        item = self.betraege.itemData(index) if index >= 0 else None
        if item:
            self.betrag.setText(item["betrag"].replace(".", ","))
            self.text.setPlainText(item.get("fundstelle", ""))

    def _ohne_betrag(self):
        kat = self.kategorie.currentText()
        self.resultat = {"betrag": "", "kategorie": (
            "" if kat == "Bitte auswählen" else kat), "quelle": "Ohne Betrag"}
        self.accept()

    def _uebernehmen(self):
        try:
            from services.beleg_ocr import _zahl
            betrag = _zahl(self.betrag.text().strip())
        except (ValueError, InvalidOperation):
            betrag = None
        if betrag is None:
            QMessageBox.warning(self, "Betrag", "Bitte einen positiven Betrag mit zwei Nachkommastellen prüfen.")
            return
        kat = self.kategorie.currentText()
        if kat == "Bitte auswählen":
            QMessageBox.warning(self, "Kostenart", "Bitte zuerst die Kostenart auswählen.")
            return
        if QMessageBox.question(self, "Übernahme bestätigen",
                f"{betrag:.2f} EUR als {kat} übernehmen?\n"
                "Der Betrag wurde von dir geprüft und wird erst beim Speichern des Dokuments dauerhaft übernommen.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.resultat = {"betrag": str(betrag), "kategorie": kat,
                         "quelle": (self._data or {}).get("quelle", "Manuell geprüft")}
        self.accept()
