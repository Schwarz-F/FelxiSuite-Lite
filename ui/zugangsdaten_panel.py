"""Einzige Oberfläche zur Verwaltung benutzerkonfigurierter API-Token."""
import hashlib

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QComboBox, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget)

def release_write_key(session):
    """Der Schlüssel bleibt mit vorhandenen persönlichen GitHub-Tokens kompatibel."""
    if not session or not session.darf("akt_github_release"):
        raise PermissionError("Release-Berechtigung fehlt")
    ident = session.quelle + ":" + session.login.casefold()
    return "github_write_" + hashlib.sha256(ident.encode()).hexdigest()


class ZugangsdatenPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self._inhaber = getattr(app, "session", None)
        layout = QVBoxLayout(self)
        if not self._inhaber or not self._inhaber.darf("akt_tokens_verwalten"):
            layout.addWidget(QLabel("Keine Berechtigung zur Verwaltung von Zugangsdaten."))
            return
        github = QGroupBox("GitHub")
        gh = QVBoxLayout(github)
        layout.addWidget(github)
        self._feld(gh, "github_read_token", "Lese-Token für private Releases (optional)")
        if self._inhaber.darf("akt_github_release"):
            self._feld(gh, "github_write_token", "Schreibtoken für Releases und Quellcode")
        self._feld(gh, "github_issue_token", "Token für Fehler-Tickets")
        sumup = QGroupBox("SumUp")
        su = QVBoxLayout(sumup)
        layout.addWidget(sumup)
        self._feld(su, "sumup_api_key", "API-Schlüssel für SumUp-Terminals")
        self._feld(su, "sumup_affiliate_key", "Affiliate-Schlüssel für den Reader-Checkout")
        layout.addStretch()

    def _berechtigte_sitzung(self, art):
        sitzung = getattr(self.app, "session", None)
        if sitzung is not self._inhaber or not sitzung or not sitzung.darf("akt_tokens_verwalten"):
            raise PermissionError("Keine aktuelle Berechtigung zur Tokenverwaltung")
        if art == "github_write_token" and not sitzung.darf("akt_github_release"):
            raise PermissionError("Release-Berechtigung fehlt")
        return sitzung

    def _feld(self, layout, art, titel):
        from core import token_zugriff
        from ui.bedienhinweise import als_kurzinfo

        layout.addWidget(QLabel(titel))
        row = QHBoxLayout()
        sichtbarkeit = QComboBox()
        sichtbarkeit.setObjectName(art + "_scope")
        sichtbarkeit.setAccessibleName("Geltungsbereich: " + titel)
        sichtbarkeit.addItem("Nur persönlich", "personal")
        sichtbarkeit.addItem("Für alle", "shared")
        als_kurzinfo(sichtbarkeit,
            "Nur persönlich: Zugangsdaten des angemeldeten Benutzers. "
            "Für alle: gemeinsame Zugangsdaten in diesem Datenprofil. "
            "Die Auswahl ändert keine Programmrechte.")
        aktion_scope = token_zugriff.scope(art)
        sichtbarkeit.setCurrentIndex(sichtbarkeit.findData(aktion_scope))
        row.addWidget(sichtbarkeit)
        field = QLineEdit()
        field.setObjectName(art)
        field.setAccessibleName(titel)
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText("Neuen Wert eingeben")
        als_kurzinfo(field, "Ein gespeicherter Wert wird nicht angezeigt oder exportiert.")
        row.addWidget(field, 1)
        save = QPushButton("Speichern")
        save.setObjectName(art + "_speichern")
        save.setEnabled(False)
        field.textChanged.connect(lambda text: save.setEnabled(bool(text.strip())))
        remove = QPushButton("Löschen")
        remove.setObjectName(art + "_loeschen")
        remove.setProperty("class", "danger")
        row.addWidget(save)
        row.addWidget(remove)
        layout.addLayout(row)
        status = QLabel()
        status.setWordWrap(True)
        status.hide()
        layout.addWidget(status)

        def meldung(text):
            status.setText(text)
            status.show()

        def setze_auswahl(modus):
            with QSignalBlocker(sichtbarkeit):
                sichtbarkeit.setCurrentIndex(sichtbarkeit.findData(modus))

        def aendere_scope():
            nonlocal aktion_scope
            neu = sichtbarkeit.currentData()
            if neu == aktion_scope:
                return
            try:
                self._berechtigte_sitzung(art)
                aktuell = token_zugriff.scope(art)
                if neu == aktuell:
                    aktion_scope = aktuell
                    field.clear()
                    return
            except Exception:
                setze_auswahl(aktion_scope)
                meldung("Geltungsbereich nicht geändert. Bitte Berechtigung prüfen.")
                return
            frage = (f"Geltungsbereich für „{titel}“ auf „{sichtbarkeit.currentText()}“ ändern?\n\n"
                     "Der bisher gespeicherte Wert bleibt in seinem bisherigen Bereich. "
                     "Es wird kein Token kopiert. Ein eingegebener, noch nicht gespeicherter Wert wird verworfen.")
            if QMessageBox.question(self, "Geltungsbereich ändern", frage) != QMessageBox.StandardButton.Yes:
                setze_auswahl(aktion_scope)
                return
            try:
                token_zugriff.set_scope(art, neu, self._berechtigte_sitzung(art))
            except Exception:
                setze_auswahl(aktion_scope)
                meldung("Geltungsbereich nicht geändert. Bitte Berechtigung prüfen.")
                return
            aktion_scope = neu
            field.clear()
            meldung("Geltungsbereich geändert. Der vorher gespeicherte Wert wurde nicht kopiert.")

        def schreiben(wert):
            nonlocal aktion_scope
            try:
                sitzung = self._berechtigte_sitzung(art)
                aktuell = token_zugriff.scope(art)
                if aktuell != aktion_scope:
                    aktion_scope = aktuell
                    setze_auswahl(aktuell)
                    field.clear()
                    meldung("Geltungsbereich wurde inzwischen geändert. Bitte den Wert neu eingeben.")
                    return
                token_zugriff.set_token(art, wert, sitzung)
            except Exception:
                # Rückgaben aus Fehlern der Backends können Benutzereingaben enthalten.
                meldung("Nicht geändert. Bitte Berechtigung, Schlüsselbund und Eingabe prüfen.")
            else:
                field.clear()
                meldung("Im lokalen System-Schlüsselbund gespeichert." if wert
                        else "Aus dem lokalen System-Schlüsselbund entfernt. Eine externe Vorgabe kann aktiv bleiben.")

        def bestaetigt_loeschen():
            frage = (f"Den lokal gespeicherten Wert für „{titel}“ "
                     f"im Bereich „{sichtbarkeit.currentText()}“ löschen?")
            if QMessageBox.question(self, "Zugangsdaten löschen", frage) == QMessageBox.StandardButton.Yes:
                schreiben("")

        sichtbarkeit.currentIndexChanged.connect(aendere_scope)
        save.clicked.connect(lambda: schreiben(field.text().strip()) if field.text().strip() else None)
        remove.clicked.connect(bestaetigt_loeschen)
