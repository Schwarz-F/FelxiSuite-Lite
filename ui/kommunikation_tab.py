"""Kundenkommunikation mit getrennten Reise-Rückmeldungen."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QTabWidget,
                               QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

# Import the legacy customer/travel implementation only on the local path.
# In particular its PDF rendering imports load local design state at import
# time, which is not appropriate for an authenticated server workspace.
from services import aerion_mail as mail


def load_profiles():
    from core.storage import load_profiles as load
    return load()


def im_hintergrund_mit_fortschritt(*args,**kwargs):
    from services.pdf_service import im_hintergrund_mit_fortschritt as run
    return run(*args,**kwargs)


def __getattr__(name):
    # Keep the existing module address for local tests/extensions while
    # avoiding eager imports when the central provider is injected.
    if name=="dienst":
        from services import reise_kommunikation
        globals()[name]=reise_kommunikation
        return reise_kommunikation
    raise AttributeError(name)


class KundenReiseKommunikation(QWidget):
    def _mail_scope(self, profil):
        return mail.scope_for_company(self.app, profil["profil_name"]) if profil else None

    def _sichtbarer_eingang(self, profil):
        return dienst.sichtbarer_eingang(profil, self._mail_scope(profil)) if profil else {}

    def __init__(self, app):
        from ui.kundenkommunikation import Kundenkommunikation
        if "dienst" not in globals():__getattr__("dienst")
        super().__init__()
        self.app = app
        self.profil = None
        self._vorschauen = {}
        self._eingang = {}
        self._belegnummern = {}
        layout = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(layout, oben=9, unten=9)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)
        self.split = split
        layout.addWidget(split)
        self.kunden = Kundenkommunikation(self)
        split.addWidget(self.kunden.auswahl)
        self.bereiche = QTabWidget()
        split.addWidget(self.bereiche)
        split.setStretchFactor(1, 1)
        split.setSizes([250, 750])
        self.bereiche.addTab(self.kunden, "Kundenpost")
        self.kunden.liste.currentItemChanged.connect(
            lambda item, _: self.bereiche.setCurrentIndex(0) if item else None)
        self.kunden.liste.itemClicked.connect(lambda _: self.bereiche.setCurrentIndex(0))
        reise = QWidget()
        self.bereiche.addTab(reise, "Reise-Rückmeldungen")
        layout = QVBoxLayout(reise)
        zeile = QHBoxLayout()
        self.suchnummer = QLineEdit()
        self.suchnummer.setProperty("glasSuchfeld", True)
        self.suchnummer.setPlaceholderText("Reiseplanungsnummer für manuelle Suche")
        self.suchnummer.setMaxLength(80)
        zeile.addWidget(self.suchnummer, 1)
        self.abruf = QPushButton("Posteingang abrufen")
        self.abruf.clicked.connect(self._abrufen)
        zeile.addWidget(self.abruf)
        layout.addLayout(zeile)
        self.status = QLabel("Bitte ein Unternehmen wählen.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.reiter = QTabWidget()
        layout.addWidget(self.reiter, 2)
        self.listen = []
        for titel in ("Eingang", "Klärung"):
            liste = QTreeWidget()
            liste.setRootIsDecorated(False)
            liste.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            liste.setHeaderLabels(["Reiseplanung", "Rückmeldung", "Absender", "Eingang", "Zuordnung"])
            liste.itemSelectionChanged.connect(self._auswahl)
            self.reiter.addTab(liste, titel)
            self.listen.append(liste)
        self.reiter.currentChanged.connect(self._auswahl)
        self.vorschau = QPlainTextEdit()
        self.vorschau.setReadOnly(True)
        layout.addWidget(self.vorschau, 1)
        aktionen = QHBoxLayout()
        self.zuordnung = QPushButton("Zuordnung setzen oder ändern …")
        self.zuordnung.clicked.connect(self._zuordnen)
        self.entfernen = QPushButton("Zuordnung aufheben")
        self.entfernen.clicked.connect(self._aufheben)
        aktionen.addWidget(self.zuordnung)
        aktionen.addWidget(self.entfernen)
        aktionen.addStretch()
        layout.addLayout(aktionen)
        self._auswahl()

    def use_inline_navigation(self):
        """Die Mailordner-Navigation steuert Fachbereiche und Unterlisten."""
        self.bereiche.tabBar().hide()
        self.reiter.tabBar().hide()
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(0)
        self.bereiche.setDocumentMode(True)
        self.reiter.setDocumentMode(True)
        for liste in self.listen:
            liste.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            liste.header().setSectionResizeMode(QHeaderView.Stretch)
        # Reise-Liste und Vorschau nebeneinander, wie Mailkarten und Lesebereich.
        page = self.bereiche.widget(1)
        layout = page.layout()
        layout.removeWidget(self.reiter)
        layout.removeWidget(self.vorschau)
        split = QSplitter(Qt.Orientation.Horizontal, page)
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        split.addWidget(self.reiter)
        split.addWidget(self.vorschau)
        split.setSizes([500, 700])
        split.setStretchFactor(1, 1)
        layout.insertWidget(2, split, 1)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        # Fachaktionen kompakt in der Kopfzeile statt unter dem Lesebereich.
        from ui.shell import svg_icon, ICON_AKZENT
        from ui.ribbon import ICONS
        head = layout.itemAt(0).layout()
        footer = layout.itemAt(layout.count()-1).layout()
        for button, icon, label in ((self.abruf, "refresh", "Reise-Rückmeldungen abrufen"),
                                    (self.zuordnung, "link", "Zuordnung setzen oder ändern"),
                                    (self.entfernen, "x_circle", "Zuordnung aufheben")):
            if button is not self.abruf:
                footer.removeWidget(button)
                head.addWidget(button)
            button.setText("")
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setProperty("class", "ghost")
            button.setFixedSize(32, 32)
            button.setIcon(svg_icon(ICONS[icon],
                                    ICON_AKZENT.get(icon, "#6fbf92"), 18))
        layout.removeItem(footer)
        self.kunden.auswahl.layout().setContentsMargins(3, 3, 3, 3)
        self.kunden.layout().setContentsMargins(3, 3, 3, 3)

    def select_section(self, section):
        customer = section == "kunden"
        self.kunden.auswahl.setVisible(customer)
        self.bereiche.setCurrentIndex(0 if customer else 1)
        if not customer:
            self.reiter.setCurrentIndex(1 if section == "klaerung" else 0)

    def clear_private(self):
        self.profil = None
        self._vorschauen.clear()
        self._eingang.clear()
        self._belegnummern.clear()
        self.suchnummer.clear()
        self.kunden.refresh(None)
        self._anzeigen()
        self.abruf.setEnabled(False)
        self.status.clear()

    def _darf(self, recht):
        from services.aerion_mail import darf
        return darf(self.app, recht)

    def refresh(self):
        name = self.app.tabs.company_pick.currentText()
        if not self._darf("tab_kommunikation"):
            name = ""
        profil = next((p for p in load_profiles() if p["profil_name"] == name), None)
        if profil != self.profil:
            self._vorschauen.clear()
            self.suchnummer.clear()
        self.profil = profil
        self.kunden.refresh(profil)
        self.abruf.setEnabled(profil is not None)
        self._eingang = self._sichtbarer_eingang(profil)
        self._belegnummern = {p["id"]: p["nummer"] for p in dienst.reiseplanungen(profil)} if self._eingang else {}
        self._anzeigen()
        self.status.setText("Reise-Rückmeldungen sind unverbindlich."
                            if profil else "Bitte ein Unternehmen wählen.")

    def _anzeigen(self, gefunden=None):
        for liste in self.listen:
            liste.clear()
        for eintrag in sorted(self._eingang.values(), key=lambda e: (e["zeit"], e["uid"]), reverse=True):
            if gefunden is not None and eintrag["id"] not in gefunden:
                continue
            liste = self.listen[0 if eintrag["beleg_id"] else 1]
            ziel = self._belegnummern.get(eintrag["beleg_id"], "")
            grund = f"{ziel} · {eintrag['grund']}" if ziel else eintrag["grund"]
            row = QTreeWidgetItem([eintrag["nummer"], eintrag["art"], eintrag["absender"],
                                   eintrag["zeit"][:16].replace("T", " "), grund])
            row.setData(0, Qt.ItemDataRole.UserRole, eintrag["id"])
            liste.addTopLevelItem(row)
        self._auswahl()

    def _abrufen(self):
        if not self.profil or not self._darf("tab_kommunikation"):
            return
        profil, nummer = self.profil, self.suchnummer.text().strip()
        generation = getattr(self.app, "_mail_scope_generation", 0)
        self.abruf.setEnabled(False)
        try:
            from services.aerion_mail import fachtransport
            transport = fachtransport(self.app, profil)
            vorschauen, begrenzt = im_hintergrund_mit_fortschritt(
                self, "Reise-Rückmeldungen abrufen", lambda: dienst.abrufen(profil, suchnummer=nummer, **({"transport": transport} if transport else {})))
        except (ValueError, RuntimeError, OSError) as exc:
            self.status.setText(f"Abruf nicht möglich. {exc}")
            return
        finally:
            self.abruf.setEnabled(self.profil is not None)
        if profil != self.profil or generation != getattr(self.app, "_mail_scope_generation", 0) or not self._darf("tab_kommunikation"):
            return
        self._vorschauen = vorschauen
        self._eingang = self._sichtbarer_eingang(profil)
        self._belegnummern = {p["id"]: p["nummer"] for p in dienst.reiseplanungen(profil)} if self._eingang else {}
        self._anzeigen(vorschauen if nummer else None)
        if vorschauen and nummer:
            self.reiter.setCurrentIndex(1 if self.listen[1].topLevelItemCount() else 0)
        offen = sum(not self._eingang[key]["beleg_id"] for key in vorschauen)
        text = (f"{len(vorschauen)} Rückmeldung(en) angezeigt, {offen} zu klären."
                if vorschauen else "Keine passenden Nachrichten gefunden.")
        if nummer:
            text += " Manuelle Suche · Absender ungeprüft."
        if begrenzt:
            text += " Der Abruf wurde auf die neuesten Nachrichten begrenzt."
        self.status.setText(text)

    def _aktuell(self):
        liste = self.reiter.currentWidget()
        row = liste.currentItem() if liste else None
        return self._eingang.get(row.data(0, Qt.ItemDataRole.UserRole)) if row else None

    def reiseplanung_anzeigen(self, beleg):
        from core.firmen_snapshot import beleg_profilname, firmenprofil_index

        self.refresh()
        name = beleg_profilname(beleg, firmenprofil_index(load_profiles()))
        if not self.profil or self.profil["profil_name"] != name:
            self.status.setText("Bitte zuerst das Unternehmen der Reiseplanung auswählen.")
            return
        nummer = str(beleg.get("rechnungsnummer") or "")
        self.bereiche.setCurrentIndex(1)
        self.suchnummer.setText(nummer)
        ident = str(beleg.get("id") or "")
        self._anzeigen({key for key, e in self._eingang.items()
                        if e["beleg_id"] == ident or e["nummer"].casefold() == nummer.casefold()})
        self.status.setText(f"Gespeicherte Rückmeldungen zu {nummer}.")

    def _auswahl(self):
        aktuell = self._aktuell()
        erlaubt = self._darf("akt_kommunikation_zuordnen")
        self.zuordnung.setEnabled(bool(aktuell and erlaubt))
        self.entfernen.setEnabled(bool(aktuell and erlaubt and aktuell["beleg_id"]))
        self.vorschau.setPlainText((self._vorschauen.get(aktuell["id"])
                                     or "Keine Textvorschau vorhanden. Bei Bedarf erneut abrufen.")
                                    if aktuell else "")

    def _zuordnen(self):
        aktuell, profil = self._aktuell(), self.profil
        if not aktuell or not profil or not self._darf("akt_kommunikation_zuordnen"):
            return
        optionen = {f"{p['nummer']} · {p['name']} [{p['id']}]": p["id"]
                    for p in dienst.reiseplanungen(profil)}
        if not optionen:
            self.status.setText("Keine Reiseplanung für dieses Unternehmen vorhanden.")
            return
        auswahl, ok = QInputDialog.getItem(
            self, "Rückmeldung zuordnen", "Reiseplanung auswählen · Absender bleibt ungeprüft",
            list(optionen), 0, False)
        if ok and profil == self.profil:
            self._speichern(aktuell["id"], optionen[auswahl])

    def _aufheben(self):
        aktuell = self._aktuell()
        if aktuell and aktuell["beleg_id"]:
            self._speichern(aktuell["id"], None)

    def _speichern(self, ident, beleg_id):
        if not self.profil or not self._darf("akt_kommunikation_zuordnen"):
            return
        try:
            dienst.zuordnen(self.profil, ident, beleg_id, scope=self._mail_scope(self.profil))
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Rückmeldung", str(exc))
            return
        self._eingang = self._sichtbarer_eingang(self.profil)
        self._belegnummern = {p["id"]: p["nummer"] for p in dienst.reiseplanungen(self.profil)} if self._eingang else {}
        self._anzeigen()
        self.reiter.setCurrentIndex(0 if beleg_id else 1)
        self.status.setText("Zuordnung gespeichert. Der Reisebeleg wurde nicht geändert.")


class KommunikationTab(QWidget):
    """Integrierte Mailarbeitsfläche, lokale oder injizierte zentrale Daten."""
    def __init__(self, app, data_source=None):
        super().__init__()
        from PySide6.QtWidgets import QStackedWidget
        from ui.aerion_mail_tab import AerionMailTab
        self.app=app;self.data_source=data_source
        root=QVBoxLayout(self)
        root.setContentsMargins(3,0,3,3);root.setSpacing(0)
        self.stack=QStackedWidget();root.addWidget(self.stack,1)
        self.legacy=KundenReiseKommunikation(app) if data_source is None else None
        if self.legacy is not None:self.legacy.use_inline_navigation()
        self.mail=AerionMailTab(self,self.legacy,data_source=data_source)
        self.stack.addWidget(self.mail)
        self.stack.setCurrentWidget(self.mail)
    def __getattr__(self,name):
        legacy=self.__dict__.get("legacy")
        if legacy is not None and hasattr(legacy,name):
            return getattr(legacy,name)
        raise AttributeError(name)
    def show_legacy(self):
        self.mail.select_business("kunden")
    def show_mail(self):
        if self.data_source is None:self.mail.select_inbox()
        elif self.active() and self.data_source.bound.inbox:self.mail._select_ref({"all":True})
    def refresh(self):
        self.mail.refresh()
        if self.legacy is not None:self.legacy.refresh()
    def privacy_changed(self):
        self.app._mail_scope_generation = getattr(self.app, "_mail_scope_generation", 0)+1
        self.mail.privacy_changed()
        if self.legacy is not None:
            self.legacy.clear_private()
            if not (getattr(self.app,"_gesperrt",False) or getattr(self.app,"_logged_out",False)):
                self.refresh()
    def reiseplanung_anzeigen(self,beleg):
        return self.mail.reiseplanung_anzeigen(beleg) if self.legacy is not None else False
    def bind(self,client,session):
        if self.data_source is not None:
            from ui.aerion_server_binding import bind
            bind(self.mail,client,session)
    def active(self):return bool(self.data_source and self.data_source.active())
    def activate(self):
        if self.active():self.mail.refresh()
    def clear_scope(self):
        if self.data_source is not None:self.mail.privacy_changed()
