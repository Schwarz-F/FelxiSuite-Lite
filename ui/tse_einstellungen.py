"""TSE-Backend fuer Kassenvorgaenge."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QMessageBox, QComboBox, QFileDialog, QGroupBox,
)


class TSEEinstellungen(QWidget):
    """Je Dokumenttyp konfigurierbare Pflicht – POS-Sicherheitsregel bleibt fix."""

    def __init__(self, app=None, parent=None):
        super().__init__(parent)
        self.app = app
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        hint = QLabel("TSE nur fuer Dokumente aus der Kasse, unabhaengig vom Dokumenttyp. "
                      "Die vorhandenen Testcontroller sind keine zertifizierte TSE.")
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
        for text, methode in (("Initialisieren & POS-Client registrieren", self.demo_einrichten),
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
        buttons = QHBoxLayout()
        buttons.addStretch()
        compare = QPushButton("Simulator-Abgleich anzeigen")
        compare.setProperty("class", "secondary")
        compare.clicked.connect(self.vergleich_anzeigen)
        buttons.addWidget(compare)
        layout.addLayout(buttons)
        layout.addStretch(1)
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

    def automatisch_aktualisieren(self):
        self.demo_status_aktualisieren()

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
        try:
            controller = self._testcontroller()
            controller.authenticateUser(DEMO_ADMIN_ID, DEMO_ADMIN_PIN)
            controller.initialize()
            controller.registerClient(CLIENT_POS)
            QMessageBox.information(self, "SE-API-Testcontroller",
                                    "Testcontroller initialisiert und POS-Client registriert. "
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
