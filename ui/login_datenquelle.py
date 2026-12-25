"""Datenquellen-Auswahl vor Anmeldung; Lokaler Modus und separat gestarteter Server-Pilot."""

from PySide6.QtCore import Qt, QThreadPool, Slot
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QComboBox, QPushButton, QFileDialog, QMessageBox)

from core.startprofil import pruefe_ordner, neues_profil
from ui.sizing import fit_to_screen


class LoginDatenquelleDialog(QDialog):
    def __init__(self, aktuell, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Datenquelle")
        self.setModal(True)
        self.auswahl = None
        self.server_auswahl = None
        self._getestet = None
        self._server_task = None
        self.aktuell = str(aktuell)
        from ui.login_dialog import LOGIN_QSS
        self.setStyleSheet(LOGIN_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        beschriftung = QLabel("Betriebsart")
        beschriftung.setObjectName("fieldLabel")
        layout.addWidget(beschriftung)
        self.modus = QComboBox()
        self.modus.addItem("Lokaler Datenordner (SQLite)", "lokal")
        self.modus.addItem("Serverbetrieb (Pilot)", "server")
        self.modus.setToolTip("Gemeinsame Serverdatenquelle ohne Zugriff auf lokale Daten.")
        layout.addWidget(self.modus)

        lbl = QLabel("Datenpfad")
        lbl.setObjectName("fieldLabel")
        layout.addWidget(lbl)
        zeile = QHBoxLayout()
        self.pfad = QLineEdit(self.aktuell)
        self.pfad.setMinimumHeight(38)
        self.pfad.setPlaceholderText("Lokalen Datenordner auswählen")
        self.pfad.setAccessibleName("Datenpfad")
        self.pfad.setToolTip(self.aktuell)
        self.pfad.setCursorPosition(0)
        self.pfad.textChanged.connect(self.pfad.setToolTip)
        zeile.addWidget(self.pfad, 1)
        waehlen = QPushButton("Auswählen")
        waehlen.setObjectName("loginSecondary")
        waehlen.setAutoDefault(False)
        waehlen.clicked.connect(self._ordner)
        zeile.addWidget(waehlen)
        layout.addLayout(zeile)
        self._lokale_anzeige = (lbl, self.pfad, waehlen)
        from core.startprofil import gespeicherter_server
        self.server_label=QLabel("Serveradresse");self.server_label.setObjectName("fieldLabel")
        layout.addWidget(self.server_label)
        server_row=QHBoxLayout()
        self.server=QLineEdit(gespeicherter_server());self.server.setAccessibleName("Serveradresse")
        self.server.setPlaceholderText("https://server.example.test"); self.server.textChanged.connect(self._adresse_geaendert)
        server_row.addWidget(self.server,1)
        self.testen=QPushButton("Verbindung testen");self.testen.setObjectName("loginSecondary")
        self.testen.setAutoDefault(False);self.testen.clicked.connect(self._server_testen);server_row.addWidget(self.testen)
        layout.addLayout(server_row)
        self.server_status=QLabel("");self.server_status.setWordWrap(True);layout.addWidget(self.server_status)

        hinweis = QLabel("Beim Wechsel wird FelxiSuite mit dem ausgewählten Profil neu gestartet. Bestehende Daten werden weder verschoben noch kopiert.")
        hinweis.setObjectName("loginSubtitle")
        hinweis.setWordWrap(True)
        self.hinweis=hinweis
        layout.addWidget(hinweis)
        row = QHBoxLayout()
        cancel = QPushButton("Abbrechen")
        cancel.setObjectName("loginSecondary")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addStretch(1)
        self.uebernehmen = QPushButton("Übernehmen")
        self.uebernehmen.setObjectName("loginPrimary")
        self.uebernehmen.setAutoDefault(True)
        self.uebernehmen.clicked.connect(self._uebernehmen)
        row.addWidget(self.uebernehmen)
        layout.addLayout(row)
        self.modus.currentIndexChanged.connect(self._modus_geaendert)
        self._modus_geaendert()
        fit_to_screen(self, 560, max(290, self.sizeHint().height()), min_w=480, min_h=270)

    def _modus_geaendert(self):
        server=self.modus.currentData()=="server"
        for widget in self._lokale_anzeige:widget.setVisible(not server)
        for widget in (self.server_label,self.server,self.testen,self.server_status):widget.setVisible(server)
        self.hinweis.setText("Die Anmeldung wechselt ohne Programmneustart zur Serverdatenquelle. Lokale Daten bleiben unverändert." if server else "Beim Wechsel wird FelxiSuite mit dem ausgewählten Profil neu gestartet. Bestehende Daten werden weder verschoben noch kopiert.")
        self.uebernehmen.setEnabled(not server or (self._getestet is not None and self._server_task is None))

    def _adresse_geaendert(self):
        self._getestet=None;self.server_status.clear()
        if self.modus.currentData()=="server":self.uebernehmen.setEnabled(False)

    def _server_testen(self):
        from services.server_client import ServerClient
        if self._server_task is not None:return
        try: client=ServerClient(self.server.text())
        except ValueError as exc:self.server_status.setText(str(exc));return
        from ui.server_workspace import _Task
        self._getestet=None;self.uebernehmen.setEnabled(False);self.testen.setEnabled(False)
        self.server_status.setText("Verbindung wird geprüft …")
        self._test_url=client.base_url
        task=_Task(1,client.health);self._server_task=task
        task.signals.done.connect(self._server_test_fertig,Qt.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    @Slot(int,object,object)
    def _server_test_fertig(self,number,result,error):
        from services.server_client import server_url
        self._server_task=None;self.testen.setEnabled(True)
        try: aktuell=server_url(self.server.text())
        except ValueError:aktuell=None
        if aktuell!=self._test_url:return
        if error is not None:
            self.server_status.setText(str(error));return
        self._getestet=aktuell
        self.server_status.setText("Kompatibler Server erreichbar.")
        self._modus_geaendert()

    def _ordner(self):
        ziel = QFileDialog.getExistingDirectory(self, "Datenordner auswählen", self.pfad.text())
        if ziel:
            self.pfad.setText(ziel)
            self.pfad.setCursorPosition(0)

    def _uebernehmen(self):
        if self.modus.currentData() == "server":
            from services.server_client import server_url
            try: url=server_url(self.server.text())
            except ValueError as exc:self.server_status.setText(str(exc));return
            if self._getestet != url or self._server_task is not None:return
            self.server_auswahl=url
            self.accept()
            return
        try:
            ziel = pruefe_ordner(self.pfad.text())
            neu = neues_profil(ziel)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Datenquelle", str(exc))
            return
        if neu:
            text = "Dieser Ordner ist leer. Ein neues, unabhängiges Datenprofil wird eingerichtet; deine bestehenden Daten bleiben unverändert. Fortfahren?"
            if QMessageBox.question(self, "Neues Datenprofil", text,
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self.auswahl = ziel
        self.accept()
