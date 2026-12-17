"""Asynchrone Migrationsanzeige und direkte Fehlerbehebung vor dem Login."""
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (QDialog, QLabel, QProgressBar, QPushButton,
                               QHBoxLayout, QVBoxLayout, QMessageBox)


class _MigrationWorker(QThread):
    fortschritt = Signal(str, int, int)
    erfolgreich = Signal()
    fehlgeschlagen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fixes = None

    def run(self):
        from core import database
        try:
            database.initialize(progress=self.fortschritt.emit,
                                repair_fixes=self.fixes)
        except Exception as exc:
            self.fehlgeschlagen.emit(str(exc))
        else:
            self.erfolgreich.emit()
        finally:
            # SQLite-Verbindungen gehören ausschließlich zum Worker-Thread.
            database._close_thread_connection()


class MigrationsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('FelxiSuite Lite – Altdaten migrieren')
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowCloseButtonHint)
        self.setMinimumWidth(520)
        self._fehlermeldung = None
        self._laufend = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 26)
        lay.setSpacing(14)
        titel = QLabel('Daten werden nach SQLite übernommen')
        titel.setStyleSheet('font-size: 16px; font-weight: 600;')
        lay.addWidget(titel)
        self.status = QLabel('Migration wird vorbereitet …')
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.balken = QProgressBar()
        self.balken.setRange(0, 0)
        lay.addWidget(self.balken)
        hilfe = QLabel('Vor dem Import wird eine Sicherung angelegt. '
                       'Bei Fehlern kannst du die Daten direkt hier reparieren.')
        hilfe.setWordWrap(True)
        lay.addWidget(hilfe)
        buttons = QHBoxLayout()
        self.btn_cancel = QPushButton('Beenden')
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_cancel.hide()
        buttons.addWidget(self.btn_cancel)
        buttons.addStretch(1)
        self.btn_repair = QPushButton('Migrationsfehler beheben …')
        self.btn_repair.clicked.connect(self._repair)
        self.btn_repair.hide()
        buttons.addWidget(self.btn_repair)
        lay.addLayout(buttons)

        self.worker = _MigrationWorker(self)
        self.worker.fortschritt.connect(self._fortschritt)
        self.worker.erfolgreich.connect(self._success)
        self.worker.fehlgeschlagen.connect(self._fehler)

    def _start(self):
        if self.worker.isRunning():
            return
        self._fehlermeldung = None
        self.btn_cancel.hide()
        self.btn_repair.hide()
        self.balken.setRange(0, 0)
        self.status.setText('Daten werden geprüft und migriert …')
        self._laufend = True
        self.worker.start()

    def _fortschritt(self, nachricht, erledigt, gesamt):
        self.status.setText(nachricht)
        if gesamt > 0:
            self.balken.setRange(0, gesamt)
            self.balken.setValue(erledigt)
        else:
            self.balken.setRange(0, 0)

    def _success(self):
        self._laufend = False
        self.accept()

    def _fehler(self, meldung):
        self._laufend = False
        self._fehlermeldung = meldung
        self.balken.setRange(0, 1)
        self.balken.setValue(0)
        self.status.setText('Migration angehalten: ' + meldung + '\n\n'
                            'Du kannst die betroffenen Datensätze jetzt prüfen und korrigieren.')
        self.btn_cancel.show()
        self.btn_repair.show()

    def _repair(self):
        # Worker vollständig stoppen, bevor eine weitere Verbindung lesend
        # auf die alten Daten zugreift. Keine SQL-Verbindung im GUI-Thread.
        self.worker.wait()
        from ui.migration_repair_dialog import MigrationsReparaturDialog
        dialog = MigrationsReparaturDialog(self._fehlermeldung or '', self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.worker.fixes = dialog.fixes
        self._start()

    def reject(self):
        if self._laufend or self.worker.isRunning():
            return
        super().reject()

    def exec(self):
        QTimer.singleShot(0, self._start)
        result = super().exec()
        self.worker.wait()
        return result


def vor_login_migrieren(bedarf=None):
    """Migration nur wenn noetig; bekannte Pruefung nicht erneut ausfuehren.

    ``bedarf=None`` ist fuer bestehende Aufrufer rueckwaertskompatibel.
    Bei einem echten Migrationsbedarf wird weiterhin der gleiche
    bestaetigte Worker-Dialog verwendet (kein Aufschieben bis nach Login).
    """
    if bedarf is None:
        from core.database import migration_required
        bedarf = migration_required()
    if bedarf:
        return MigrationsDialog().exec() == QDialog.Accepted
    return True
