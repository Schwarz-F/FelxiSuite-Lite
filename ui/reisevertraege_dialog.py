"""Firmenbezogenes Postfach und Übersicht der ausgestellten Reiseangebote."""
from base64 import b64decode
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QSpinBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from core import reisevertrag
from core.mailer import open_outlook_mail
from services.pdf_service import im_hintergrund_mit_fortschritt
from services.reisevertrag_postfach import antworten_abrufen
from services.tmp_datei import beleg_temp_datei


class ReisevertraegeDialog(QDialog):
    def __init__(self, profil, session, parent=None):
        super().__init__(parent)
        self.profil = profil
        self.setWindowTitle(f"Reiseverträge · {profil['profil_name']}")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        konfig = reisevertrag.postfach(profil)
        einstellungen_erlaubt = session is None or session.darf('tab_einstellungen')
        self._einstellungen_erlaubt = einstellungen_erlaubt
        if einstellungen_erlaubt:
            form = QFormLayout()
            self.adresse = QLineEdit(konfig.get('adresse', ''))
            self.host = QLineEdit(konfig.get('host', ''))
            self.port = QSpinBox()
            self.port.setRange(1, 65535)
            self.port.setValue(konfig.get('port', 993))
            self.benutzer = QLineEdit(konfig.get('benutzer', ''))
            self.passwort = QLineEdit()
            self.automatisch = QCheckBox('Bei geöffneter Anwendung automatisch abrufen')
            self.automatisch.setChecked(konfig.get('automatisch', True))
            self.passwort.setEchoMode(QLineEdit.Password)
            self.passwort.setPlaceholderText('Passwort oder App-Passwort')
            if konfig:
                self.passwort.setPlaceholderText('Leer lassen, um das gespeicherte Passwort zu behalten')
            form.addRow('Antwortadresse', self.adresse)
            form.addRow('IMAP-Server (TLS)', self.host)
            form.addRow('TLS-Port', self.port)
            form.addRow('Benutzername', self.benutzer)
            form.addRow('Passwort', self.passwort)
            form.addRow(self.automatisch)
            layout.addLayout(form)

        self.liste = QTreeWidget()
        self.liste.setRootIsDecorated(False)
        self.liste.setAlternatingRowColors(True)
        self.liste.setHeaderLabels(['Reiseangebot', 'Empfänger', 'Gültig bis', 'Vorauszahlung', 'Status'])
        layout.addWidget(self.liste, 1)

        aktionen = QHBoxLayout()
        if einstellungen_erlaubt:
            speichern = QPushButton('Postfach speichern')
            speichern.clicked.connect(self._speichern)
            aktionen.addWidget(speichern)
        self.abruf = QPushButton('Antworten abrufen')
        self.abruf.clicked.connect(self._abrufen)
        aktionen.addWidget(self.abruf)
        self.bestaetigen = QPushButton('Bestätigung in Outlook')
        self.bestaetigen.clicked.connect(self._bestaetigung)
        aktionen.addWidget(self.bestaetigen)
        self.nachweis = QPushButton('Annahme-Mail speichern')
        self.nachweis.clicked.connect(self._annahme_speichern)
        aktionen.addWidget(self.nachweis)
        self.liste.itemSelectionChanged.connect(self._auswahl)
        aktionen.addStretch(1)
        schliessen = QPushButton('Schließen')
        schliessen.clicked.connect(self.reject)
        aktionen.addWidget(schliessen)
        layout.addLayout(aktionen)
        self._laden()

    def _laden(self):
        self.konfig = reisevertrag.postfach(self.profil)
        adresse = self.konfig.get('adresse')
        self.status.setText(f'Antwortpostfach {adresse}' if adresse else 'Antwortpostfach einrichten')
        self.abruf.setEnabled(bool(adresse))
        self.liste.clear()
        self.versionen = {v['code']: v for v in reisevertrag.angebote(self.profil)}
        jetzt = datetime.now(timezone.utc)
        for version in reversed(list(self.versionen.values())):
            annahme = version.get('annahme')
            if annahme:
                zeit = datetime.fromisoformat(annahme['empfangen_utc']).astimezone()
                stand = f'Angenommen am {zeit:%d.%m.%Y %H:%M}'
            elif jetzt >= datetime.fromisoformat(version['endet_utc']):
                stand = 'Abgelaufen'
            else:
                stand = 'Wartet auf Annahme'
            voraus = (reisevertrag.geld(version['anzahlung'], version['waehrung'])
                      if version['frist'] else 'Keine')
            if annahme and annahme.get('vorauszahlung_faellig'):
                faellig = datetime.fromisoformat(annahme['vorauszahlung_faellig'])
                voraus += f' · fällig am {faellig:%d.%m.%Y}'
            referenz = f"{version['nummer']} · {version['code'][:8]}"
            zeile = QTreeWidgetItem([referenz, version['kunde_mail'], version['gueltig_bis'], voraus, stand])
            zeile.setData(0, Qt.UserRole, version['code'])
            self.liste.addTopLevelItem(zeile)
        for spalte in range(4):
            self.liste.resizeColumnToContents(spalte)
        self._auswahl()

    def _aktuell(self):
        item = self.liste.currentItem()
        return self.versionen.get(item.data(0, Qt.UserRole)) if item else None

    def _auswahl(self):
        version = self._aktuell()
        self.bestaetigen.setEnabled(bool(version and version.get('annahme')))
        self.nachweis.setEnabled(self.bestaetigen.isEnabled())

    def _annahme_speichern(self):
        version = self._aktuell()
        if not version or not version.get('annahme'):
            return
        nummer = str(version['nummer']).replace('/', '-')
        pfad, _ = QFileDialog.getSaveFileName(self, 'Annahme-Mail speichern',
                                              f'Annahme_{nummer}.eml', 'E-Mail (*.eml)')
        if pfad:
            try:
                Path(pfad).write_bytes(b64decode(version['annahme']['eml'], validate=True))
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, 'Annahme-Mail', str(exc))

    def _speichern(self):
        try:
            reisevertrag.postfach_speichern(self.profil, self.adresse.text(), self.host.text(),
                                           self.port.value(), self.benutzer.text(), self.passwort.text(),
                                           automatisch=self.automatisch.isChecked())
        except Exception as exc:
            QMessageBox.warning(self, 'Antwortpostfach', str(exc))
            return
        self.passwort.clear()
        self.passwort.setPlaceholderText('Leer lassen, um das gespeicherte Passwort zu behalten')
        self._laden()
        self.adresse.setText(self.konfig['adresse'])
        self.host.setText(self.konfig['host'])
        self.benutzer.setText(self.konfig['benutzer'])

    def _abrufen(self):
        if self._einstellungen_erlaubt:
            adresse = self.adresse.text().strip()
            eingabe = dict(adresse=adresse, host=self.host.text().strip(), port=self.port.value(),
                           benutzer=self.benutzer.text().strip() or adresse,
                           automatisch=self.automatisch.isChecked())
            if self.passwort.text() or any(self.konfig.get(key, True if key == 'automatisch' else None) != wert
                                           for key, wert in eingabe.items()):
                QMessageBox.information(self, 'Antwortpostfach',
                                        'Bitte zuerst „Postfach speichern“ wählen und dann erneut abrufen.')
                return
        self.abruf.setEnabled(False)
        try:
            angenommen, ignoriert, weitere = im_hintergrund_mit_fortschritt(
                self, 'Reisevertragsantworten abrufen', lambda: antworten_abrufen(self.profil))
        except (ValueError, RuntimeError, OSError, SQLiteError) as exc:
            QMessageBox.warning(self, 'Reisevertragsantworten', str(exc))
            return
        finally:
            self.abruf.setEnabled(bool(self.konfig))
        self._laden()
        text = f'{angenommen} Annahme(n) übernommen. {ignoriert} Nachricht(en) nicht zugeordnet.'
        if weitere:
            text += ' Erneut abrufen, um weitere Antworten zu prüfen.'
        self.status.setText(text)

    def _bestaetigung(self):
        version = self._aktuell()
        if not version or not version.get('annahme'):
            return
        try:
            nr = version['nummer']
            pfad = beleg_temp_datei('Reisevertrag', f"{nr}_{version['code'][:8]}", '.pdf')
            Path(pfad).write_bytes(reisevertrag.angebot_pdf_bytes(version))
            text = (f'Guten Tag,\n\nwir bestätigen den Eingang Ihrer Annahme zum Reiseangebot {nr}. '
                    f'Die vereinbarten Vertragsbedingungen finden Sie im Anhang.\n\n'
                    + reisevertrag.zahlungsinfo(version))
            if version['annahme'].get('vorauszahlung_faellig'):
                faellig = datetime.fromisoformat(version['annahme']['vorauszahlung_faellig'])
                text += f'\nFälligkeitsdatum der Vorauszahlung {faellig:%d.%m.%Y}.'
            html = f'<p>{escape(text).replace(chr(10), "<br>")}</p>'
            _, hinweis = open_outlook_mail(version['kunde_mail'], f'Bestätigung zum Reiseangebot {nr}',
                                            text, pfad, html_body=html, anhang_erforderlich=True)
            if hinweis:
                QMessageBox.information(self, 'Vertragsbestätigung', hinweis)
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Vertragsbestätigung', str(exc))
