"""Kundenliste und Vorschau für allgemeine Nachrichten."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from core import storage
from services.kundenpost import kundenliste, kundenpost
from services.pdf_service import im_hintergrund_mit_fortschritt


class Kundenkommunikation(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self._app = parent.app
        self._profil = None
        self._kunden = []
        self._vorschauen = {}
        self.auswahl = QWidget()
        links = QVBoxLayout(self.auswahl)
        innen = links.contentsMargins()
        links.setContentsMargins(0, innen.top(), innen.right(), innen.bottom())
        links.addWidget(QLabel("Kunden"))
        self.suche = QLineEdit()
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText("Name, Nummer oder E-Mail suchen")
        self.suche.setAccessibleName("Kunden suchen")
        links.addWidget(self.suche)
        self.liste = QListWidget()
        self.liste.setAccessibleName("Kunden")
        links.addWidget(self.liste, 1)
        rechts = QVBoxLayout(self)
        self.titel = QLabel()
        self.titel.setTextFormat(Qt.TextFormat.PlainText)
        self.titel.setWordWrap(True)
        rechts.addWidget(self.titel)
        self.abruf = QPushButton("Kundenpost abrufen")
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(self.abruf, "Liest Nachrichten im Firmenpostfach anhand der hinterlegten "
                     "Absenderadresse. Kein Versand und keine automatische Belegzuordnung.")
        aktionen = QHBoxLayout()
        aktionen.addWidget(self.abruf)
        self.neu = QPushButton("E-Mail-Entwurf …")
        self.antworten = QPushButton("Antwortentwurf …")
        self.neu.clicked.connect(lambda: self._mailentwurf())
        self.antworten.clicked.connect(lambda: self._mailentwurf(antwort=True))
        aktionen.addWidget(self.neu)
        aktionen.addWidget(self.antworten)
        aktionen.addStretch()
        rechts.addLayout(aktionen)
        self.hinweis = QLabel()
        self.hinweis.setTextFormat(Qt.TextFormat.PlainText)
        self.hinweis.setWordWrap(True)
        rechts.addWidget(self.hinweis)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        rechts.addWidget(split, 1)
        self.nachrichten = QTreeWidget()
        self.nachrichten.setRootIsDecorated(False)
        self.nachrichten.setHeaderLabels(["Betreff", "Eingang"])
        self.nachrichten.header().setStretchLastSection(False)
        self.nachrichten.header().setSectionResizeMode(0, self.nachrichten.header().ResizeMode.Stretch)
        self.nachrichten.header().setSectionResizeMode(1, self.nachrichten.header().ResizeMode.ResizeToContents)
        split.addWidget(self.nachrichten)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Nachrichtenvorschau")
        split.addWidget(self.text)
        self.suche.textChanged.connect(self._anzeigen)
        self.liste.currentItemChanged.connect(self._wechsel)
        self.nachrichten.currentItemChanged.connect(self._vorschau)
        self.abruf.clicked.connect(self._abrufen)
        self._native_search = None
        self._wechsel()

    def refresh(self, profil):
        self._profil = profil
        self._kunden = kundenliste(profil, storage.load_kunden()) if profil else []
        self._anzeigen()

    def _anzeigen(self, *_):
        alter_kunde = self._kunde()
        suchtext = self.suche.text().strip().casefold()
        self.liste.blockSignals(True)
        try:
            self.liste.clear()
            for kunde in self._kunden:
                name, nr, mail = (str(kunde.get(k) or "") for k in ("name", "kundennr", "email"))
                if suchtext not in " ".join((name, nr, mail)).casefold():
                    continue
                zeile = QListWidgetItem(f"{name or 'Unbenannt'} · {nr}")
                zeile.setData(Qt.ItemDataRole.UserRole, kunde)
                self.liste.addItem(zeile)
                if alter_kunde and kunde == alter_kunde:
                    self.liste.setCurrentItem(zeile)
        finally:
            self.liste.blockSignals(False)
        self._wechsel()

    def _kunde(self):
        item = self.liste.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _wechsel(self, *_):
        kunde = self._kunde()
        email = str(kunde.get("email") or "").strip() if kunde else ""
        self._vorschauen.clear()
        self.nachrichten.clear()
        self.text.clear()
        self.titel.setText(f"{kunde.get('name') or kunde['kundennr']} · {email or 'Keine E-Mail-Adresse'}"
                           if kunde else "Kunden auswählen")
        self.abruf.setEnabled(bool(self._profil and email))
        self.neu.setEnabled(bool(self._profil and email and self._darf_entwurf()))
        self.antworten.setEnabled(False)
        self._status_anzeigen("")

    def _status_anzeigen(self, text):
        self.hinweis.setText(text)
        self.hinweis.setVisible(bool(text))

    def _abrufen(self):
        profil, kunde, datenprofil = self._profil, self._kunde(), storage.data_dir()
        if not profil or not kunde or getattr(self._app, "_gesperrt", False) or getattr(self._app, "_logged_out", False):
            return
        generation = getattr(self._app, "_mail_scope_generation", 0)
        if self._native_search and self._native_search(kunde):
            return
        self._wechsel()
        self.abruf.setEnabled(False)
        try:
            from services.aerion_mail import fachtransport
            transport = fachtransport(self._app, profil)
            zeilen, begrenzt = im_hintergrund_mit_fortschritt(
                self, "Kundenpost abrufen", lambda: kundenpost(profil, kunde, **({"transport": transport} if transport else {})))
        except (RuntimeError, ValueError, OSError) as exc:
            if profil == self._profil and kunde == self._kunde() and datenprofil == storage.data_dir():
                self._status_anzeigen(str(exc))
            return
        finally:
            self.abruf.setEnabled(bool(self._profil and self._kunde() and self._kunde().get("email")))
        if (profil != self._profil or kunde != self._kunde() or datenprofil != storage.data_dir()
                or generation != getattr(self._app, "_mail_scope_generation", 0)):
            return
        for uid, (betreff, _, _), zeit, text in zeilen:
            zeile = QTreeWidgetItem([betreff, zeit[:16].replace("T", " ")])
            zeile.setToolTip(0, betreff)
            zeile.setData(0, Qt.ItemDataRole.UserRole, uid)
            self._vorschauen[uid] = text
            self.nachrichten.addTopLevelItem(zeile)
        if zeilen:
            self.nachrichten.setCurrentItem(self.nachrichten.topLevelItem(0))
        self._status_anzeigen((f"{len(zeilen)} Nachricht(en) gefunden." if zeilen
                              else "Keine passenden Nachrichten gefunden.") +
                             (" Auf die neuesten Treffer begrenzt." if begrenzt else ""))

    def _vorschau(self, zeile, *_):
        self.text.setPlainText((self._vorschauen.get(zeile.data(0, Qt.ItemDataRole.UserRole))
                                or "Keine Textvorschau verfügbar.") if zeile else "")
        self.antworten.setEnabled(bool(zeile and self.neu.isEnabled()))

    def _darf_entwurf(self):
        session = getattr(self._app, "session", None)
        if getattr(self._app, "_gesperrt", False) or getattr(self._app, "_logged_out", False):
            return False
        return session is None or (
            session.darf("tab_kommunikation") and session.darf_aktion("auftraege.email"))

    def _mailentwurf(self, *, antwort=False):
        from core.mailentwurf import adresse_pruefen, regeln_fuer
        from core.mailer import open_outlook_mail
        from ui.mailentwurf_dialog import MailentwurfDialog

        profil, kunde, datenprofil = self._profil, self._kunde(), storage.data_dir()
        zeile = self.nachrichten.currentItem() if antwort else None
        if not (profil and kunde and self._darf_entwurf()) or (antwort and zeile is None):
            return

        def aktuell():
            return (profil == self._profil and kunde == self._kunde()
                    and datenprofil == storage.data_dir() and self._darf_entwurf())

        try:
            adresse = adresse_pruefen(kunde.get("email"))
            if not adresse:
                return
            regeln, _ = regeln_fuer("Kundenkommunikation", firma=profil)
            regeln["absender"] = adresse_pruefen(regeln["absender"])
            regeln["reply_to"] = adresse_pruefen(regeln["reply_to"])
        except ValueError as exc:
            QMessageBox.warning(self, "E-Mail-Entwurf", str(exc))
            return

        betreff = zeile.text(0) if zeile else ""
        if betreff and not betreff.casefold().startswith(("re:", "aw:")):
            betreff = "Re: " + betreff
        dialog = QDialog(self)
        dialog.setWindowTitle("Antwortentwurf" if antwort else "Neue Kunden-E-Mail")
        dialog.resize(550, 385)
        form = QFormLayout(dialog)
        an = QLabel(adresse)
        an.setTextFormat(Qt.TextFormat.PlainText)
        an.setWordWrap(True)
        form.addRow("An", an)
        eingabe = QLineEdit(betreff)
        eingabe.setMaxLength(320)
        form.addRow("Betreff", eingabe)
        text = QPlainTextEdit()
        form.addRow("Nachricht", text)
        hinweis = QLabel("Nur Entwurf: Gesendet wird erst in deinem Mailprogramm.")
        hinweis.setWordWrap(True)
        form.addRow(hinweis)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        weiter = buttons.addButton("Zur Vorschau", QDialogButtonBox.ButtonRole.AcceptRole)
        weiter.setEnabled(False)
        form.addRow(buttons)

        def pruefen():
            weiter.setEnabled(bool(eingabe.text().strip() and text.toPlainText().strip()))

        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        eingabe.textChanged.connect(pruefen)
        text.textChanged.connect(pruefen)
        if not dialog.exec() or not aktuell():
            return
        betreff, inhalt = eingabe.text().strip(), text.toPlainText().strip()
        if not betreff or not inhalt:
            return

        # Kein automatisches Zitat oder Kopieren eines potenziell fremden Reply-To.
        regeln["empfaengerregel"] = "beleg"
        vorschau = MailentwurfDialog(self, regeln, (betreff, inhalt, None, ()), (),
                                     [adresse], vorauswahl=adresse)
        if vorschau.exec() and aktuell():
            from services.aerion_mail import route_draft
            ok, grund = route_draft(self._app, open_outlook_mail, vorschau.empfaengeradresse(), betreff, inhalt,
                                          absender=regeln["absender"], reply_to=regeln["reply_to"],
                                          mailto_erlaubt=False, scope_firma=profil['profil_name'])
            if ok:
                self._status_anzeigen("Entwurf geöffnet. Ein Versand wurde nicht bestätigt.")
            else:
                QMessageBox.warning(self, "Entwurf nicht geöffnet", grund or "Keine Übergabe möglich.")

