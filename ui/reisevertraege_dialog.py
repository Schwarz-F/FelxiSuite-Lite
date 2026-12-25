"""Firmenbezogenes Postfach und Übersicht der ausgestellten Reiseangebote."""
from base64 import b64decode
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QTreeWidget, QWidget,
                               QTreeWidgetItem, QVBoxLayout)

from core import reisevertrag
from core.mailer import open_outlook_mail
from services.pdf_service import im_hintergrund_mit_fortschritt
from services.reisevertrag_postfach import antworten_abrufen
from services.reiseplanung_postfach import rueckmeldungen_abrufen
from services.tmp_datei import beleg_temp_datei


class ReisevertraegeDialog(QDialog):
    def _mail_app(self):
        app = self.parentWidget()
        while app is not None and not hasattr(app, "kommunikation_tab"):
            app = app.parentWidget()
        return app

    def __init__(self, profil, session, parent=None):
        super().__init__(parent)
        self.profil = profil
        self.setWindowTitle(f"Reiseverträge · {profil['profil_name']}")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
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

        self.ansichten = QTabWidget()
        layout.addWidget(self.ansichten, 1)
        vertraege = QWidget()
        vertragslayout = QVBoxLayout(vertraege)
        self.ansichten.addTab(vertraege, 'Vertragsannahmen')
        self.liste = QTreeWidget()
        self.liste.setRootIsDecorated(False)
        self.liste.setAlternatingRowColors(True)
        self.liste.setHeaderLabels(['Reiseangebot', 'Empfänger', 'Gültig bis', 'Vorauszahlung', 'Status'])
        vertragslayout.addWidget(self.liste, 1)
        self.hinweis = QLabel()
        self.hinweis.setWordWrap(True)
        vertragslayout.addWidget(self.hinweis)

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
        rueckmeldungen = QWidget()
        rl = QVBoxLayout(rueckmeldungen)
        self.ansichten.addTab(rueckmeldungen, 'Rückmeldungen')
        self.rueck_status = QLabel('Unverbindliche Zusagen, Absagen und Änderungswünsche zur Reiseplanung. '
                                   'Erst „Rückmeldungen abrufen“ zeigt passende E-Mails aus dem Posteingang.')
        self.rueck_status.setWordWrap(True)
        self.rueck_status.setTextFormat(Qt.TextFormat.PlainText)
        rl.addWidget(self.rueck_status)
        suche = QHBoxLayout()
        suchlabel = QLabel('Reiseplanungsnummer (optional)')
        self.rueck_nummer = QLineEdit()
        self.rueck_nummer.setMaxLength(80)
        self.rueck_nummer.setPlaceholderText('z. B. RP-123')
        self.rueck_nummer.setToolTip('Nach dieser Nummer suchen, auch wenn zur Planung keine '
                                     'Empfängeradresse gespeichert ist. Der Absender wird nicht geprüft.')
        suchlabel.setBuddy(self.rueck_nummer)
        suche.addWidget(suchlabel)
        suche.addWidget(self.rueck_nummer, 1)
        rl.addLayout(suche)
        self.rueck_liste = QTreeWidget()
        self.rueck_liste.setRootIsDecorated(False)
        self.rueck_liste.setHeaderLabels(['Reiseplanung', 'Rückmeldung', 'Absender', 'Empfangen'])
        rl.addWidget(self.rueck_liste, 2)
        self.rueck_text = QPlainTextEdit()
        self.rueck_text.setReadOnly(True)
        self.rueck_text.setPlaceholderText('Rückmeldung auswählen, um den Nachrichtentext zu lesen.')
        rl.addWidget(self.rueck_text, 1)
        self.rueck_liste.currentItemChanged.connect(self._rueck_auswahl)
        self.rueck_abruf = QPushButton('Rückmeldungen abrufen')
        self.rueck_abruf.clicked.connect(self._rueck_abrufen)
        self.rueck_nummer.returnPressed.connect(self.rueck_abruf.click)
        aktionen.insertWidget(1 if einstellungen_erlaubt else 0, self.rueck_abruf)
        self.ansichten.currentChanged.connect(self._ansicht_gewechselt)
        self._laden()
        self._ansicht_gewechselt(0)

    def _ansicht_gewechselt(self, index):
        self.rueck_abruf.setVisible(index == 1)
        self.status.setVisible(index == 0)
        for knopf in (self.abruf, self.bestaetigen, self.nachweis):
            knopf.setVisible(index == 0)

    def _rueck_auswahl(self, aktuell, _vorher):
        self.rueck_text.setPlainText(aktuell.data(0, Qt.UserRole) if aktuell else '')

    def _rueck_abrufen(self):
        if not self._gespeichert():
            return
        self.rueck_liste.clear()
        self.rueck_text.clear()
        nummer_suche = self.rueck_nummer.text().strip()
        self.rueck_abruf.setEnabled(False)
        self.rueck_nummer.setEnabled(False)
        try:
            from services.aerion_mail import fachtransport
            transport = fachtransport(self._mail_app(),self.profil)
            eingang, begrenzt, hat_planungen = im_hintergrund_mit_fortschritt(
                self, 'Unverbindliche Reiserückmeldungen abrufen',
                lambda: rueckmeldungen_abrufen(self.profil, suchnummer=nummer_suche, **({"transport":transport} if transport else {})))
        except (ValueError, RuntimeError, OSError, SQLiteError) as exc:
            self.rueck_status.setText(f'Abruf fehlgeschlagen: {exc}')
            return
        finally:
            self.rueck_abruf.setEnabled(bool(self.konfig.get('adresse')))
            self.rueck_nummer.setEnabled(True)
        for _uid, nummer, art, absender, eingegangen, text in eingang:
            zeit = eingegangen.astimezone().strftime('%d.%m.%Y %H:%M') if eingegangen else 'Unbekannt'
            zeile = QTreeWidgetItem([nummer, art, absender, zeit])
            zeile.setData(0, Qt.UserRole, text or 'Keine Textvorschau verfügbar.')
            self.rueck_liste.addTopLevelItem(zeile)
        if eingang:
            self.rueck_liste.setCurrentItem(self.rueck_liste.topLevelItem(0))
        if not hat_planungen:
            stand = ('Keine gespeicherte Reiseplanung mit Empfängeradresse für dieses Unternehmen. '
                     'Gib die Reiseplanungsnummer aus dem Mailbetreff ein und rufe erneut ab.')
        elif not eingang:
            stand = ('Keine unverbindliche Rückmeldung mit genau dieser Nummer im Posteingang.'
                     if nummer_suche else
                     'Keine automatisch zugeordnete Rückmeldung. Suche bei Bedarf nach der Nummer aus dem Betreff.')
        else:
            stand = f'{len(eingang)} unverbindliche Rückmeldung(en). Es wird kein Vertrag angelegt.'
            if nummer_suche:
                stand += ' Manuelle Nummernsuche: Absender nicht geprüft, kein Beleg zugeordnet.'
        if begrenzt:
            stand += ' Geprüft wurden höchstens die 100 neuesten Treffer im Posteingang.'
        self.rueck_status.setText(stand)

    def _laden(self):
        self.konfig = reisevertrag.postfach(self.profil)
        adresse = self.konfig.get('adresse')
        self.status.setText(f'Antwortpostfach {adresse}' if adresse else 'Antwortpostfach einrichten')
        self.abruf.setEnabled(bool(adresse))
        self.rueck_abruf.setEnabled(bool(adresse))
        self.liste.clear()
        self.versionen = {v['code']: v for v in reisevertrag.angebote(self.profil)}
        self.hinweis.setVisible(not self.versionen)
        self.hinweis.setText(
            'Für dieses Unternehmen gibt es noch kein ausgestelltes Reiseangebot. '
            'Erstelle in der Reiseplanung zuerst ein verbindliches Angebot über den E-Mail-Versand. '
            'Der Empfänger muss den Annahmelink im Angebot verwenden. Erst nach einer '
            'zugeordneten Annahme sind Bestätigung und Mail-Nachweis verfügbar.')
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
        self.rueck_liste.clear()
        self.rueck_text.clear()
        self.rueck_status.setText('Postfach gespeichert. Rückmeldungen können erneut abgerufen werden.')
        self.passwort.clear()
        self.passwort.setPlaceholderText('Leer lassen, um das gespeicherte Passwort zu behalten')
        self._laden()
        self.adresse.setText(self.konfig['adresse'])
        self.host.setText(self.konfig['host'])
        self.benutzer.setText(self.konfig['benutzer'])

    def _gespeichert(self):
        if self._einstellungen_erlaubt:
            adresse = self.adresse.text().strip()
            eingabe = dict(adresse=adresse, host=self.host.text().strip(), port=self.port.value(),
                           benutzer=self.benutzer.text().strip() or adresse,
                           automatisch=self.automatisch.isChecked())
            if self.passwort.text() or any(self.konfig.get(key, True if key == 'automatisch' else None) != wert
                                           for key, wert in eingabe.items()):
                QMessageBox.information(self, 'Antwortpostfach',
                                        'Bitte zuerst „Postfach speichern“ wählen und dann erneut abrufen.')
                return False
        return True

    def _abrufen(self):
        if not self._gespeichert():
            return
        self.abruf.setEnabled(False)
        try:
            from services.aerion_mail import fachvertragsabruf
            transport = fachvertragsabruf(self._mail_app(),self.profil)
            angenommen, ignoriert, weitere = im_hintergrund_mit_fortschritt(
                self, 'Reisevertragsantworten abrufen', lambda: antworten_abrufen(self.profil, **({"transport":transport} if transport else {})))
        except (ValueError, RuntimeError, OSError, SQLiteError) as exc:
            self.status.setText(f'Abruf fehlgeschlagen: {exc}')
            QMessageBox.warning(self, 'Reisevertragsantworten', str(exc))
            return
        finally:
            self.abruf.setEnabled(bool(self.konfig))
        self._laden()
        text = f'{angenommen} Annahme(n) übernommen. {ignoriert} Nachricht(en) nicht zugeordnet.'
        if not angenommen and not ignoriert:
            text = 'Postfach erreicht. Keine neue Reisevertragsantwort im Posteingang.'
        elif ignoriert:
            text += ' Für eine Zuordnung müssen Absender, Annahmecode und Annahmeerklärung zum noch gültigen Angebot passen.'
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
            from services.aerion_mail import route_draft
            app = self.parentWidget()
            while app is not None and not hasattr(app, 'kommunikation_tab'):
                app = app.parentWidget()
            _, hinweis = route_draft(app, open_outlook_mail, version['kunde_mail'], f'Bestätigung zum Reiseangebot {nr}',
                                            text, pfad, html_body=html, anhang_erforderlich=True, scope_firma=self.profil['profil_name'])
            if hinweis:
                QMessageBox.information(self, 'Vertragsbestätigung', hinweis)
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Vertragsbestätigung', str(exc))
