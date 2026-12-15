"""Einstellungen > SumUp-Terminals: Cloud-API-Zugangsdaten + gepaarte
SumUp-Solo-Reader verwalten.

Die Werte liegen in settings.json:
    sumup_api_key         sup_sk_...   (Dashboard > For developers > API Keys)
    sumup_merchant_code   M...         (Kurz-ID des Händlers)
    sumup_affiliate_key   ap_...       (Pflichtfeld beim Reader-Checkout)
    sumup_readers         [{name, reader_id}, ...]

Hinweis: Der API-Key ist ein Secret und liegt lokal in settings.json
(Single-User-Desktop-App). Wer die Datei lesen kann, kann Zahlungen
starten – Dateizugriff entsprechend schützen.
"""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QGroupBox, QPushButton, QFormLayout,
                               QLineEdit, QMessageBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView, QInputDialog)

from settings import load_settings, save_settings
from core import sumup as sumup_api
from ui.sizing import editable_columns


class SumUpPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        outer = QVBoxLayout(self)

        gb_zugang = QGroupBox("SumUp-Zugangsdaten (Cloud API)")
        fz = QFormLayout(gb_zugang)
        s = load_settings()
        self.e_api_key = QLineEdit(s.get("sumup_api_key", ""))
        self.e_api_key.setEchoMode(QLineEdit.Password)
        self.e_api_key.setPlaceholderText("sup_sk_...")
        self.e_merchant = QLineEdit(s.get("sumup_merchant_code", ""))
        self.e_merchant.setPlaceholderText("M... (Kurz-ID des Händlers)")
        self.e_affiliate = QLineEdit(s.get("sumup_affiliate_key", ""))
        self.e_affiliate.setPlaceholderText("ap_... (App-Registrierung)")
        fz.addRow("API-Key:", self.e_api_key)
        fz.addRow("Merchant-Code:", self.e_merchant)
        fz.addRow("Affiliate-Key:", self.e_affiliate)
        outer.addWidget(gb_zugang)

        gb_reader = QGroupBox("Gepaarte SumUp-Solo-Reader")
        vr = QVBoxLayout(gb_reader)
        pairing_hint = QLabel(
            "Pairing: Auf dem Solo ausloggen > Menü > Connections > API > "
            "Connect – den angezeigten Pairing-Code hier eintragen "
            "(5 Minuten gültig).")
        pairing_hint.setWordWrap(True)
        vr.addWidget(pairing_hint)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Name", "Reader-ID", "Status"])
        editable_columns(self.tree)
        vr.addWidget(self.tree, 1)
        row = QHBoxLayout()
        b_neu = QPushButton("Reader koppeln...")
        b_neu.clicked.connect(self._koppeln)
        b_test = QPushButton("Verbindung testen")
        b_test.setProperty("class", "secondary")
        b_test.clicked.connect(self._verbindung_testen)
        b_del = QPushButton("Entfernen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._entfernen)
        row.addWidget(b_neu); row.addWidget(b_test); row.addWidget(b_del)
        row.addStretch()
        vr.addLayout(row)
        outer.addWidget(gb_reader, 1)

        hint = QLabel(
            "Hinweis: Die Cloud API steuert ausschließlich den SumUp Solo "
            "(Air/3G/PIN+ sind nicht ansteuerbar). Der API-Key liegt lokal "
            "in settings.json – Zugriffsrechte auf die Datei beachten.")
        hint.setStyleSheet("color: #8a8a8a;")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        outer.addStretch()
        self.refresh()

    # ------------------------------------------------------------- Reader
    def _readers(self):
        return list(load_settings().get("sumup_readers") or [])

    def refresh(self):
        self.tree.clear()
        for r in self._readers():
            self.tree.addTopLevelItem(QTreeWidgetItem(
                [r.get("name", ""), r.get("reader_id", ""), "-"]))

    def _speichere_readers(self, readers):
        s = load_settings()
        s["sumup_readers"] = readers
        save_settings(s)
        self.refresh()

    def _zugang_speichern(self):
        s = load_settings()
        s["sumup_api_key"] = self.e_api_key.text().strip()
        s["sumup_merchant_code"] = self.e_merchant.text().strip()
        s["sumup_affiliate_key"] = self.e_affiliate.text().strip()
        save_settings(s)

    def _koppeln(self):
        self._zugang_speichern()
        name, ok = QInputDialog.getText(
            self, "Reader koppeln", "Name für die Kasse (z. B. 'Kasse 1'):",
            text="Kasse 1")
        if not ok or not name.strip():
            return
        code, ok = QInputDialog.getText(
            self, "Reader koppeln",
            "Pairing-Code vom Solo-Display\n(Solo: Menü > Connections > "
            "API > Connect):")
        if not ok or not code.strip():
            return
        try:
            client = sumup_api.SumUpClient(
                sumup_api.load_konfig()["api_key"])
            reader = client.create_reader(
                sumup_api.load_konfig()["merchant_code"],
                code.strip(), name.strip())
        except sumup_api.SumUpFehler as exc:
            return QMessageBox.critical(self, "Kopplung fehlgeschlagen",
                                        str(exc))
        readers = self._readers()
        readers.append({"name": name.strip(),
                        "reader_id": reader.get("id", ""),
                        "modell": (reader.get("device") or {})
                        .get("model", "solo")})
        self._speichere_readers(readers)
        QMessageBox.information(
            self, "Reader koppeln",
            f"Reader '{name.strip()}' gekoppelt.\n\nStatus: "
            f"{reader.get('status', '?')} – auf dem Solo-Display kurz "
            "bestätigen (falls angezeigt).")

    def _verbindung_testen(self):
        self._zugang_speichern()
        fehler = sumup_api.konfig_fehler()
        if fehler:
            return QMessageBox.warning(self, "SumUp", fehler)
        try:
            client = sumup_api.SumUpClient(
                sumup_api.load_konfig()["api_key"])
            readers = client.list_readers(
                sumup_api.load_konfig()["merchant_code"])
        except sumup_api.SumUpFehler as exc:
            return QMessageBox.critical(self, "Verbindungstest", str(exc))
        if not readers:
            return QMessageBox.information(
                self, "Verbindungstest",
                "Verbindung OK – aber keine (Cloud-API-fähigen) Reader "
                "gepaart.")
        zeilen = "\n".join(
            f"• {r.get('name', '?')} – {r.get('status', '?')} "
            f"({(r.get('device') or {}).get('model', '?')})"
            for r in readers)
        QMessageBox.information(
            self, "Verbindungstest",
            f"Verbindung OK – {len(readers)} Reader:\n\n{zeilen}")

    def _entfernen(self):
        sel = self.tree.selectedItems()
        if not sel:
            return QMessageBox.information(
                self, "Hinweis", "Bitte Reader auswählen.")
        reader_id = sel[0].text(1)
        readers = [r for r in self._readers()
                   if r.get("reader_id") != reader_id]
        self._speichere_readers(readers)
        QMessageBox.information(
            self, "Reader entfernt",
            "Aus der App entfernt. Der Reader ist weiterhin mit dem "
            "SumUp-Konto gepaart (dort ggf. trennen: Menü > Connections > "
            "API > Disconnect).")
