"""TSE-Dokumentregeln in Einstellungen; verwendet die Dokumenttypen-Registry."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox,
    QAbstractItemView, QComboBox, QFileDialog, QGroupBox,
)
from core.doktypen import load_doktypen, save_doktypen
from core.tse_regeln import POS_DOKUMENTTYPEN, tse_pflicht


class TSEEinstellungen(QWidget):
    """Je Dokumenttyp konfigurierbare Pflicht – POS-Sicherheitsregel bleibt fix."""

    def __init__(self, app=None, parent=None):
        super().__init__(parent)
        self.app = app
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        hint = QLabel(
            "TSE-Signierung je Dokumenttyp. Bei Kassenvorgängen ist sie immer erforderlich; "
            "der Dokumenttyp-Schalter darf die POS-Signierung nicht umgehen. "
            "Die derzeitige Sortware-TSE ist eine Simulation und keine zertifizierte TSE. "
            "Bei TSE-pflichtigen Dokumenten wird eine Testsignatur erstellt und sichtbar "
            "als SIMULATION gekennzeichnet; keine steuerliche Fiskalisierung.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        # Die Alt-Simulation wird nicht überschrieben. Ein Testcontroller
        # ist bewusst nur nach manueller Aktivierung verwendbar.
        gruppe = QGroupBox("SE-API-Testcontroller (DeJuPo-orientiert)")
        bereich = QVBoxLayout(gruppe)
        warn = QLabel("NUR ENTWICKLUNG: Keine zertifizierte TSE, keine BSI-konformen "
                      "Daten-/DSFinV-K-Exporte. Test-Schlüssel werden lokal gespeichert. "
                      "Im Testmodus können POS-Abschlüsse nicht als fiskalisiert gelten.")
        warn.setWordWrap(True)
        bereich.addWidget(warn)
        modus_zeile = QHBoxLayout()
        modus_zeile.addWidget(QLabel("TSE-Backend:"))
        self.modus = QComboBox()
        self.modus.addItem("Bisherige Simulation (Standard)", "legacy")
        self.modus.addItem("Nativer SE-API-Testcontroller (Python)", "se_api_native")
        from settings import load_settings
        aktiver_modus = load_settings(include_secrets=False).get("tse_backend", "legacy")
        if aktiver_modus == "se_api_demo":
            # Alt-Eintrag wird durch die neuere native Variante ersetzt.
            from settings import save_settings
            config = load_settings(include_secrets=False)
            config["tse_backend"] = "se_api_native"
            save_settings(config)
            aktiver_modus = "se_api_native"
        index = self.modus.findData(aktiver_modus)
        self.modus.setCurrentIndex(max(index, 0))
        modus_zeile.addWidget(self.modus, 1)
        modus_speichern = QPushButton("Backend übernehmen")
        modus_speichern.setProperty("class", "secondary")
        modus_speichern.clicked.connect(self.backend_speichern)
        modus_zeile.addWidget(modus_speichern)
        bereich.addLayout(modus_zeile)
        btnzeile = QHBoxLayout()
        self._native_aktionen = []
        for text, methode in (("Initialisieren & Clients registrieren", self.demo_einrichten),
                              ("Status / Signaturen prüfen", self.demo_pruefen),
                              ("Testprotokolle als TAR exportieren", self.demo_export)):
            btn = QPushButton(text)
            btn.setProperty("class", "secondary")
            btn.clicked.connect(methode)
            self._native_aktionen.append(btn)
            btnzeile.addWidget(btn)
        bereich.addLayout(btnzeile)
        self.modus.currentIndexChanged.connect(self._backend_auswahl)
        self._backend_auswahl()
        self.demo_status = QLabel("")
        self.demo_status.setWordWrap(True)
        bereich.addWidget(self.demo_status)
        layout.addWidget(gruppe)
        self.demo_status_aktualisieren()
        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Dokumenttyp", "TSE erforderlich", "Hinweis"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        compare = QPushButton("Simulator-Abgleich anzeigen")
        compare.setProperty("class", "secondary")
        compare.clicked.connect(self.vergleich_anzeigen)
        buttons.addWidget(compare)
        save = QPushButton("TSE-Regeln speichern")
        save.clicked.connect(self.speichern)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self._dirty = False
        self.table.itemChanged.connect(self._aenderung)
        self.laden()
        self._timer = QTimer(self)
        self._timer.setInterval(1800)
        self._timer.timeout.connect(self.automatisch_aktualisieren)

    def showEvent(self, event):
        super().showEvent(event)
        self.automatisch_aktualisieren()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _aenderung(self, item):
        if item.column() == 1:
            self._dirty = True

    def automatisch_aktualisieren(self):
        """Aktualisiert Backend-Status und externe Typänderungen ohne Button.

        Nicht gespeicherte Haken werden niemals durch den Timer verworfen.
        """
        self.demo_status_aktualisieren()
        if not self._dirty:
            daten = load_doktypen()
            snapshot = tuple(sorted((name, tse_pflicht(name, cfg)) for name, cfg in daten.items()))
            if snapshot != getattr(self, "_snapshot", None):
                self.laden(daten)

    def laden(self, daten=None):
        daten = load_doktypen() if daten is None else daten
        self.table.blockSignals(True)
        self.table.setRowCount(len(daten))
        for row, (name, cfg) in enumerate(sorted(daten.items())):
            item = QTableWidgetItem(name)
            item.setData(Qt.UserRole, name)
            self.table.setItem(row, 0, item)
            enabled = QTableWidgetItem()
            enabled.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            if name in POS_DOKUMENTTYPEN:
                enabled.setFlags(Qt.ItemIsEnabled)
            enabled.setCheckState(Qt.Checked if tse_pflicht(name, cfg) else Qt.Unchecked)
            self.table.setItem(row, 1, enabled)
            self.table.setItem(row, 2, QTableWidgetItem(
                "POS: verpflichtend, nicht abschaltbar" if name in POS_DOKUMENTTYPEN
                else "Testsignierung bei Erstellung; keine zertifizierte TSE"))
        self.table.blockSignals(False)
        self._dirty = False
        self._snapshot = tuple(sorted((name, tse_pflicht(name, cfg)) for name, cfg in daten.items()))

    def speichern(self):
        daten = load_doktypen()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            flag = self.table.item(row, 1)
            if item is None or flag is None:
                continue
            name = item.data(Qt.UserRole)
            if name in daten:
                daten[name]["tse_erforderlich"] = (
                    name in POS_DOKUMENTTYPEN or flag.checkState() == Qt.Checked)
        save_doktypen(daten)
        self.laden()
        QMessageBox.information(self, "TSE-Einstellungen",
                                "Die TSE-Regeln der Dokumenttypen wurden gespeichert.")

    def vergleich_anzeigen(self):
        """Vergleich mit dem veröffentlichten SE-API-Simulator, nur lesend."""
        from core.tse_abgleich import referenzpruefung
        stand = referenzpruefung()
        zeilen = ["Lokale TSE: " + stand["lokaler_typ"],
                  "Vergleich mit " + stand["referenz"],
                  "", "Erforderliche Funktionen:"]
        zeilen.extend(f"{name}: {'vorhanden' if ok else 'FEHLT'}"
                      for name, ok in stand["funktionen"].items())
        zeilen += ["", "Neue SE-API-orientierte TESTengine:"]
        zeilen.extend(f"{name}: {'vorhanden' if ok else 'FEHLT'}"
                      for name, ok in stand["neuer_testcontroller_funktionen"].items())
        zeilen += ["", "Erweiterter nativer Python-Testcontroller:"]
        zeilen.extend(f"{name}: {'vorhanden' if ok else 'FEHLT'}"
                      for name, ok in stand["native_funktionen"].items())
        zeilen += ["", "Die Python-Testengine ist NICHT die Java-Referenzimplementierung.",
                   stand["hinweis"],
                   "Quelle: https://github.com/DeJuPo/TSE-Simulator"]
        QMessageBox.warning(self, "TSE-Kompatibilitätsabgleich", "\n".join(zeilen))


    def _backend_auswahl(self, *_args):
        for button in self._native_aktionen:
            button.setEnabled(self.modus.currentData() == "se_api_native")
        if hasattr(self, "demo_status"):
            self.demo_status_aktualisieren()

    def backend_speichern(self):
        from settings import load_settings, save_settings
        konfig = load_settings(include_secrets=False)
        modus = self.modus.currentData()
        if modus == konfig.get("tse_backend", "legacy"):
            self.demo_status_aktualisieren()
            return
        if modus == "se_api_native":
            response = QMessageBox.warning(
                self, "Nur für Entwicklung", "Der neue Controller erzeugt echte "
                "kryptografische TEST-Signaturen, aber keine zertifizierte TSE-Signierung. "
                "Nicht für steuerlich relevante Kassengeschäfte verwenden. "
                "Testmodus trotzdem aktivieren?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if response != QMessageBox.Yes:
                return
        konfig["tse_backend"] = modus
        save_settings(konfig)
        self.demo_status_aktualisieren()

    def _testcontroller(self):
        from core.tse_dejupo_native import TSEControllerNative
        return TSEControllerNative()

    def demo_status_aktualisieren(self):
        from settings import load_settings
        modus = load_settings(include_secrets=False).get("tse_backend", "legacy")
        ausgewaehlt = self.modus.currentData()
        notiz = "  |  Auswahl noch nicht übernommen" if ausgewaehlt != modus else ""
        if modus == "legacy":
            self.demo_status.setText("Aktiv: bisherige Simulation (Legacy)" + notiz)
            return
        try:
            info = self._testcontroller().getInfo()
            self.demo_status.setText(
                f"Aktiv: native SE-API-Testsimulation  |  Initialisiert: {'ja' if info['initialisiert'] else 'nein'}  |  "
                f"Clients: {', '.join(info['clients']) or 'keine'}  |  "
                f"Transaktionen: {info['transaktionszaehler']}  |  "
                f"Signaturen: {info['signaturzaehler']}  |  "
                f"Offen: {info['offene_transaktionen']}" + notiz)
        except Exception as exc:
            self.demo_status.setText("Nativer Testcontroller nicht bereit: " + str(exc) + notiz)

    def demo_einrichten(self):
        """Initialisierung erfordert Administratoranmeldung (Demo-Zugang)."""
        from core.tse_se_api import DEMO_ADMIN_ID, DEMO_ADMIN_PIN, CLIENT_POS
        from core.tse_dokumente import CLIENT_DOKUMENTE
        try:
            controller = self._testcontroller()
            controller.authenticateUser(DEMO_ADMIN_ID, DEMO_ADMIN_PIN)
            controller.initialize()
            controller.registerClient(CLIENT_POS)
            controller.registerClient(CLIENT_DOKUMENTE)
            QMessageBox.information(self, "SE-API-Testcontroller",
                                    "Testcontroller initialisiert und POS- sowie Dokument-Client registriert. "
                                    "Keine zertifizierte TSE!")
        except Exception as exc:
            QMessageBox.critical(self,"TSE-Testcontroller",str(exc))
        self.demo_status_aktualisieren()

    def demo_pruefen(self):
        try:
            ok, number = self._testcontroller().verifyLog()
            QMessageBox.information(self,"TSE-Testsignaturen",
                ("Prüfung bestanden" if ok else "Prüfung FEHLGESCHLAGEN") +
                f". Geprüfter Zähler: {number}. Nur Entwicklungsprüfung, keine BSI-Zertifizierung.")
        except Exception as exc:
            QMessageBox.critical(self,"TSE-Testcontroller",str(exc))
        self.demo_status_aktualisieren()

    def demo_export(self):
        pfad, _ = QFileDialog.getSaveFileName(self,"Testexport speichern",
                                               "tse-testdaten.tar", "TAR (*.tar)")
        if not pfad:
            return
        try:
            self._testcontroller().exportData(pfad)
            QMessageBox.information(self,"Testexport",
                                    "Testprotokolle exportiert. Dieser TAR ist KEIN amtlicher TSE-/DSFinV-K-Export.")
        except Exception as exc:
            QMessageBox.critical(self,"TSE-Testcontroller",str(exc))
