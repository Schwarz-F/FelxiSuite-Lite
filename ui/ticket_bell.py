"""Gemeinsame Glocke für private Ticket-Antworten und Reise-Rückmeldungen."""
from PySide6.QtCore import QEvent, QObject, QRunnable, QSize, QThreadPool, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (QBoxLayout, QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget)

from ui.topbar_actions import TopbarIconButton

GLOCKE_SVG = ('<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9m-8 12a2 2 0 0 0 4 0"/>')


def _antworten(sitzung):
    from core import ticket_nachrichten
    return ticket_nachrichten.own_replies(sitzung)


def _markieren(sitzung, nummer):
    from core import ticket_nachrichten
    return ticket_nachrichten.mark_seen(sitzung, nummer)


def _antwort_senden(sitzung, nummer, text):
    from core import ticket_nachrichten
    return ticket_nachrichten.reply_to_own_ticket(sitzung, nummer, text)


def _ticket_schliessen(sitzung, nummer):
    from core import ticket_nachrichten
    return ticket_nachrichten.close_own_ticket(sitzung, nummer)


_TICKET_STATUS = {"open": "Offen", "closed": "Geschlossen", "unknown": "Status unbekannt"}


def ticket_menu_einrichten(datei_menu, glocke, erstellen=None):
    tickets = datei_menu.addMenu("Tickets")
    anlegen = tickets.addAction("Ticket erstellen …")
    anlegen.setToolTip("Fehlermeldung oder Supportanfrage direkt in FelxiSuite Lite einreichen")
    anlegen.triggered.connect(erstellen or glocke.ticket_erstellen)
    glocke.act_support_ticket = anlegen
    legacy = tickets.addAction("Legacy-Ticket (Jotform) …")
    legacy.setToolTip("Altes externes Jotform öffnen, ohne automatische Datenübertragung")
    legacy.triggered.connect(glocke.legacy_ticket_oeffnen)
    aktion = tickets.addAction("Eigenes Ticket schließen …")
    aktion.triggered.connect(glocke.schliessauswahl_oeffnen)
    return tickets


def _entfernen(sitzung, nummer, bis_id):
    from core import ticket_nachrichten
    return ticket_nachrichten.dismiss_notification(sitzung, nummer, through_id=bis_id)


def _profil():
    from core.storage import data_dir
    return data_dir()


def _reise_meldungen(app):
    # Lokaler Fachpost-Eingang; kein IMAP- oder GitHub-Abruf.
    from services.reise_benachrichtigungen import notifications
    return notifications(app)


def _reise_markieren(app, ident):
    from services.reise_benachrichtigungen import mark_seen
    return mark_seen(app, ident)


def _reise_eintraege(werte):
    """Nur die für Anzeige/Navigation erlaubten Metadaten übernehmen."""
    if not isinstance(werte, (list, tuple)):
        return []
    ergebnis, gesehen = [], set()

    def klartext(wert, laenge):
        return " ".join(wert.split())[:laenge] if isinstance(wert, str) else ""

    for roh in werte:
        if not isinstance(roh, dict) or roh.get("unread") is not True:
            continue
        ident = roh.get("id")
        if not ((type(ident) is str and 0 < len(ident) <= 256)
                or (type(ident) is int and ident > 0)) or ident in gesehen:
            continue
        gesehen.add(ident)
        beleg = roh.get("beleg_id")
        if not (type(beleg) is int or (type(beleg) is str and len(beleg) <= 256)):
            beleg = None
        ergebnis.append({
            "id": ident,
            "nummer": klartext(roh.get("nummer"), 100),
            "art": klartext(roh.get("art"), 100),
            "zeit": klartext(roh.get("zeit"), 100),
            "beleg_id": beleg,
            "status": klartext(roh.get("status"), 100),
            "grund": klartext(roh.get("grund"), 250),
            "unread": True,
        })
    return ergebnis


def _eintraege(werte):
    if not isinstance(werte, (list, tuple)):
        return []
    ergebnis = []
    nummern = set()
    for wert in werte:
        if not isinstance(wert, dict):
            continue
        nummer = wert.get("number")
        if type(nummer) is not int or not 1 <= nummer <= 2_147_483_647 or nummer in nummern:
            continue
        nummern.add(nummer)
        ungelesen = wert.get("unread")
        vorschau = wert.get("preview")
        status = wert.get("state")
        notification_id = wert.get("notification_id")
        ergebnis.append({
            "number": nummer,
            "state": status if isinstance(status, str) and status in _TICKET_STATUS else "unknown",
            "dismissed": wert.get("dismissed") is True,
            "notification_id": notification_id if type(notification_id) is int and notification_id >= 0 else None,
            "unread": max(0, ungelesen) if type(ungelesen) is int else 0,
            "preview": vorschau.strip()[:2040] if isinstance(vorschau, str) else "",
        })
    return ergebnis


class _Signale(QObject):
    fertig = Signal(object, object, bool)


class _Abruf(QRunnable):
    def __init__(self, referenz):
        super().__init__()
        self.referenz = referenz
        self.signale = _Signale()

    def run(self):
        try:
            ergebnis = _eintraege(_antworten(self.referenz[1]))
        except Exception:
            self.signale.fertig.emit(self.referenz, [], False)
        else:
            self.signale.fertig.emit(self.referenz, ergebnis, True)


class _AntwortSenden(QRunnable):
    def __init__(self, referenz, nummer, text):
        super().__init__()
        self.referenz, self.nummer, self.text = referenz, nummer, text
        self.signale = _Signale()

    def run(self):
        from core.fehlerbericht import IssueStatusUnknown
        try:
            kommentar = _antwort_senden(self.referenz[1], self.nummer, self.text)
            ergebnis = "ok" if type(kommentar) is int and kommentar > 0 else "unklar"
        except IssueStatusUnknown:
            ergebnis = "unklar"
        except Exception:
            ergebnis = "fehler"
        finally:
            self.text = ""
        self.signale.fertig.emit(self.referenz, (self.nummer, ergebnis), ergebnis == "ok")


class _TicketSchliessen(QRunnable):
    def __init__(self, referenz, nummer):
        super().__init__()
        self.referenz, self.nummer = referenz, nummer
        self.signale = _Signale()

    def run(self):
        from core.fehlerbericht import IssueStatusUnknown
        try:
            ergebnis = "closed" if _ticket_schliessen(self.referenz[1], self.nummer) == "closed" else "unklar"
        except IssueStatusUnknown:
            ergebnis = "unklar"
        except Exception:
            ergebnis = "fehler"
        self.signale.fertig.emit(self.referenz, (self.nummer, ergebnis), ergebnis == "closed")


class _AntwortDialog(QDialog):
    senden = Signal(str)

    def __init__(self, parent, nummer):
        super().__init__(parent)
        self.setObjectName("ticketReplyDialog")
        self.setWindowTitle(f"Antwort auf Ticket #{nummer}")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(490, 300)
        self.blockiert = False
        layout = QVBoxLayout(self)
        hinweis = QLabel(f"Deine Antwort wird im privaten GitHub-Fehlerticket #{nummer} gespeichert. "
                        "Bitte keine Zugangsdaten, Kundendaten oder anderen vertraulichen Inhalte eingeben.")
        hinweis.setWordWrap(True)
        layout.addWidget(hinweis)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("ticketReplyText")
        self.editor.setAccessibleName("Antwort als Klartext")
        self.editor.setPlaceholderText("Antwort schreiben …")
        layout.addWidget(self.editor)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        knoepfe = QHBoxLayout()
        knoepfe.addStretch()
        schliessen = QPushButton("Schließen")
        schliessen.clicked.connect(self.reject)
        self.absenden = QPushButton("Antwort senden")
        self.absenden.setObjectName("sendTicketReply")
        self.absenden.clicked.connect(self._absenden)
        knoepfe.addWidget(schliessen)
        knoepfe.addWidget(self.absenden)
        layout.addLayout(knoepfe)
        self.editor.textChanged.connect(self._eingabe)
        self._eingabe()
        self.editor.setFocus()

    def _eingabe(self):
        text = self.editor.toPlainText()
        self.absenden.setEnabled(not self.blockiert and len(text) <= 2000 and bool(text.strip()))
        if not self.blockiert:
            self.status.setText(f"{len(text)} / 2.000 Zeichen")

    def _absenden(self):
        text = self.editor.toPlainText()
        if not self.blockiert and len(text) <= 2000 and text.strip():
            self.senden.emit(text.strip())

    def in_arbeit(self):
        self.blockiert = True
        self.editor.setReadOnly(True)
        self.absenden.setEnabled(False)
        self.status.setText("Antwort wird gesendet …")

    def senden_fertig(self, ergebnis):
        if ergebnis == "ok":
            self.editor.clear()
            self.status.setText("Antwort gesendet.")
        elif ergebnis == "unklar":
            self.status.setText("GitHub hat das Senden nicht bestätigt. Bitte vor einem neuen Versuch im Ticket nachsehen.")
        else:
            self.blockiert = False
            self.editor.setReadOnly(False)
            self._eingabe()
            self.status.setText("Antwort konnte nicht gesendet werden. Bitte Zugang und Verbindung prüfen.")


class _TicketVorschau(QTextEdit):
    """Selektierbarer Klartext, bricht auch einzelne lange Wörter vollständig um."""

    def __init__(self, text, parent):
        super().__init__(parent)
        self.setObjectName("ticketPanelPreview")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(3)
        self.document().documentLayout().documentSizeChanged.connect(self._anpassen)
        self.setPlainText(text)
        self._anpassen(self.document().size())

    def _anpassen(self, groesse):
        hoehe = max(int(groesse.height() + 0.99), self.fontMetrics().height() + 6)
        if self.height() != hoehe:
            self.setFixedHeight(hoehe)


class _AntwortBereich(QFrame):
    """Schmale seitliche Arbeitsfläche neben, nicht über, dem Inhalt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ticketNotificationPanel")
        self.setFixedWidth(300)
        self.setFocusPolicy(Qt.StrongFocus)
        self._host = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 7)
        outer.setSpacing(4)
        self._title = QLabel("Benachrichtigungen", self)
        self._title.setObjectName("ticketPanelHeading")
        self._title.setWordWrap(True)
        self._hinweis = QLabel(self)
        self._hinweis.setObjectName("ticketPanelStatus")
        self._hinweis.setTextFormat(Qt.PlainText)
        self._hinweis.setWordWrap(True)
        self._hinweis.hide()
        kopf = QHBoxLayout()
        kopf.setContentsMargins(0, 0, 0, 0)
        kopf.addWidget(self._title, 1)
        schliessen = QToolButton(self)
        schliessen.setObjectName("ticketPanelAction")
        schliessen.setText("×")
        schliessen.setToolTip("Benachrichtigungen schließen")
        # Bestehender Ticket-Bedienpfad bleibt auch für Assistenztechnik
        # verfügbar; mit Reisezeilen erhält der Button die neue Bezeichnung.
        schliessen.setAccessibleName("Ticket-Antworten schließen")
        self._schliessknopf = schliessen
        schliessen.setFixedSize(24, 24)
        schliessen.clicked.connect(self.hide)
        kopf.addWidget(schliessen)
        outer.addLayout(kopf)
        outer.addWidget(self._hinweis)
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        esc.setContext(Qt.WidgetWithChildrenShortcut)
        esc.activated.connect(self.hide)
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("ticketPanelScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self._scroll.setWidgetResizable(True)
        self._scroll.viewport().installEventFilter(self)
        self._list = QWidget()
        self._list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self._zeilen_timer = QTimer(self)
        self._zeilen_timer.setSingleShot(True)
        self._zeilen_timer.timeout.connect(self._zeilenhoehe)
        self._rows = QVBoxLayout(self._list)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(3)
        self._rows.setAlignment(Qt.AlignTop)
        self._rows.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._scroll.setWidget(self._list)
        outer.addWidget(self._scroll, 1)
        self._actions = []
        self._aktionszeilen = []
        self.hide()

    def clear(self):
        for action in self._actions:
            action.deleteLater()
        self._actions.clear()
        self._aktionszeilen.clear()
        while self._rows.count():
            row = self._rows.takeAt(0).widget()
            if row:
                row.hide()
                row.deleteLater()
        self._zeilen_timer.start(0)

    def _zeilenhoehe(self):
        breite = self._scroll.viewport().width()
        for zeile, knoepfe in self._aktionszeilen:
            benoetigt = sum(knopf.sizeHint().width() for knopf in knoepfe) + 2 * max(0, len(knoepfe) - 1)
            richtung = QBoxLayout.LeftToRight if benoetigt <= breite else QBoxLayout.TopToBottom
            if zeile.direction() != richtung:
                zeile.setDirection(richtung)
        layout = self._rows
        hoehe = layout.heightForWidth(breite) if layout.hasHeightForWidth() else layout.sizeHint().height()
        self._list.setMinimumHeight(max(0, hoehe))

    def actions(self):
        return list(self._actions)

    def _knopf(self, text, kurz=None):
        action = QAction(text, self)
        self._actions.append(action)
        button = QToolButton(self._list)
        button.setObjectName("ticketPanelAction")
        button.setText(kurz if kurz is not None else text)
        button.setAccessibleName(text)
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        button.setToolTip(text.replace("&&", "&"))
        button.clicked.connect(action.trigger)
        action.changed.connect(lambda: button.setEnabled(action.isEnabled()))
        return action, button

    def addAction(self, text):
        action, button = self._knopf(text)
        self._rows.addWidget(button)
        self._zeilen_timer.start(0)
        return action

    def addTicket(self, nummer, titel, text, status, *, nur_schliessen, freigegeben):
        row = QWidget(self._list)
        row.setObjectName("ticketPanelRow")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(3)
        kopf = QHBoxLayout()
        kopf.setContentsMargins(0, 0, 0, 0)
        kopf.setSpacing(4)
        item, link = self._knopf(titel)
        kopf.addWidget(link, 1)
        status_label = QLabel(_TICKET_STATUS.get(status, _TICKET_STATUS["unknown"]))
        status_label.setObjectName("ticketState")
        status_label.setTextFormat(Qt.PlainText)
        status_label.setWordWrap(True)
        layout.addLayout(kopf)
        layout.addWidget(status_label)
        if text:
            vorschau = _TicketVorschau(text, row)
            vorschau.document().documentLayout().documentSizeChanged.connect(
                lambda _size: self._zeilen_timer.start(0))
            layout.addWidget(vorschau)
        knoepfe = QHBoxLayout()
        knoepfe.setContentsMargins(0, 0, 0, 0)
        knoepfe.setSpacing(2)
        aktionen = []
        antworten = None
        if not nur_schliessen:
            antworten, answer = self._knopf(f"Antworten … · Ticket #{nummer}", "Antworten")
            answer.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            antworten.setEnabled(freigegeben)
            knoepfe.addWidget(answer)
            aktionen.append(answer)
        schliessen, close = self._knopf(f"Schließen … · Ticket #{nummer}", "Schließen")
        close.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        schliessen.setEnabled(freigegeben)
        knoepfe.addWidget(close)
        aktionen.append(close)
        knoepfe.addStretch()
        layout.addLayout(knoepfe)
        self._aktionszeilen.append((knoepfe, aktionen))
        entfernen = None
        if not nur_schliessen:
            entfernen, ausblenden = self._knopf(f"Aus der Glocke entfernen · Ticket #{nummer}", "Entfernen")
            ausblenden.setAccessibleName("Aus der Glocke entfernen")
            ausblenden.setToolTip("Nur die Meldung entfernen. Das Ticket auf GitHub bleibt unverändert.")
            layout.addWidget(ausblenden)
        self._rows.addWidget(row)
        self._zeilen_timer.start(0)
        return item, antworten, schliessen, entfernen

    def addHeading(self, text):
        titel = QLabel(text, self._list)
        titel.setObjectName("ticketPanelHeading")
        titel.setTextFormat(Qt.PlainText)
        titel.setWordWrap(True)
        self._rows.addWidget(titel)

    def addReise(self, eintrag, *, shared=False):
        """Schmale Fachpostzeile, ohne E-Mail-Inhalt oder Ticket-Aktionen."""
        row = QWidget(self._list)
        row.setObjectName("ticketPanelRow")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(3)
        nummer = eintrag.get("nummer") or "Ohne Nummer"
        art = eintrag.get("art") or "Rückmeldung"
        titel = QLabel(nummer, row)
        titel.setObjectName("ticketPanelHeading")
        titel.setTextFormat(Qt.PlainText)
        titel.setWordWrap(True)
        layout.addWidget(titel)
        detail = QLabel(art, row)
        detail.setObjectName("ticketState")
        detail.setTextFormat(Qt.PlainText)
        detail.setWordWrap(True)
        layout.addWidget(detail)
        knoepfe = QBoxLayout(QBoxLayout.LeftToRight)
        knoepfe.setContentsMargins(0, 0, 0, 0)
        knoepfe.setSpacing(2)
        oeffnen, button = self._knopf(f"Reiseplanung {nummer} · {art} öffnen", "Öffnen")
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        entfernen, ausblenden = self._knopf(f"Aus der Glocke entfernen · Reise {nummer}", "Entfernen")
        ausblenden.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        ausblenden.setToolTip("Nur diesen Hinweis in dieser Sitzung ausblenden. Die Firmenklärung bleibt offen." if shared else "Nur den Hinweis als gelesen markieren. Die Fachmail bleibt erhalten.")
        knoepfe.addWidget(button)
        knoepfe.addWidget(ausblenden)
        knoepfe.addStretch()
        layout.addLayout(knoepfe)
        self._aktionszeilen.append((knoepfe, [button, ausblenden]))
        self._rows.addWidget(row)
        self._zeilen_timer.start(0)
        return oeffnen, entfernen

    def modus_anzeigen(self, nur_schliessen, *, mit_reisen=False):
        self._title.setText("Eigenes Ticket schließen" if nur_schliessen else "Benachrichtigungen")
        self._schliessknopf.setAccessibleName(
            "Benachrichtigungen schließen" if mit_reisen else "Ticket-Antworten schließen")

    def hinweis(self, text):
        self._hinweis.setText(text)
        self._hinweis.setVisible(bool(text))

    def addSeparator(self):
        rule = QFrame(self._list)
        rule.setObjectName("ticketPanelSeparator")
        rule.setFixedHeight(1)
        self._rows.addWidget(rule)

    def _seitenbreite(self):
        if not self._host:
            return False
        verfuegbar = self._host.width()
        if verfuegbar < 440:
            return False
        self.setFixedWidth(max(190, min(318, verfuegbar // 3)))
        return True

    def vorbereiten(self):
        # The real workspace layout reparents the dock after construction.
        if self._host is not self.parentWidget():
            if self._host is not None:
                self._host.removeEventFilter(self)
            self._host = self.parentWidget()
            self._host.installEventFilter(self)
        return self._seitenbreite()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            if watched is getattr(self, "_host", None) and self.isVisible():
                if not self._seitenbreite():
                    self.hide()
            elif hasattr(self, "_zeilen_timer") and watched is self._scroll.viewport():
                self._zeilen_timer.start(0)
        return super().eventFilter(watched, event)


_TICKET_HINT = "Neue Antwort auf ein privates Ticket"


class TicketGlocke(TopbarIconButton):
    def __init__(self, icon, parent=None):
        # Keep the existing constructor interface; use the shared palette-aware glyph.
        super().__init__(GLOCKE_SVG,parent,name="ticketNotifications",expand=True)
        self.antwortbereich = _AntwortBereich(parent)
        self._menu = self.antwortbereich
        self._server_mode=False;self._server_notifications=None
        self._eintraege = []
        self._stand = None
        self._reise_eintraege = []
        self._reise_stand = None
        self._reise_fehler = False
        self._job = None
        self._antwort_job = None
        self._schluss_job = None
        self._schluss_bestaetigung = None
        self._geschlossen_lokal = set()
        self._entfernt_lokal = {}
        self._entfernt_revision = 0
        self._abruf_revision = 0
        self._erstellen_dialog = None
        self._legacy_dialog = None
        self._nur_schliessen = False
        self._antwort_dialog = None
        self._antwort_ziel = None
        self._generation = 0
        self._fehlgeschlagen = False
        self._timer = QTimer(self)
        self._timer.setInterval(120_000)
        self._timer.timeout.connect(self._laden)
        self._erster_abruf = QTimer(self)
        self._erster_abruf.setSingleShot(True)
        self._erster_abruf.timeout.connect(self._laden)
        self.clicked.connect(self._oeffnen)
        self._zeichne_glocke()

    def server_notifications(self,controller):
        # Being a server shell is permanent, even when the scope is inactive.
        # Local profile/token/Fachpost paths must never be reached.
        self._server_mode=True;self._server_notifications=controller;self._generation+=1
        self._timer.stop();self._erster_abruf.stop()
        self._eintraege.clear();self._reise_eintraege.clear();self._stand=None;self._reise_stand=None
        self._menu.hide();self._menu.clear();self._menu.hinweis("")
        self.setText("");self.setToolTip("Benachrichtigungen");self.setAccessibleName("Benachrichtigungen")
        self.setEnabled(controller is not None)
        self.setVisible(controller is not None)

    def showEvent(self, event):
        super().showEvent(event)
        if self._server_mode:return
        self._timer.start()
        self._erster_abruf.start(6000)
        self.reise_aktualisieren()

    def hideEvent(self, event):
        self._timer.stop()
        self._erster_abruf.stop()
        if self._server_mode:self._menu.hide();self._menu.clear()
        else:self.privacy_changed()
        super().hideEvent(event)

    def _kontext(self):
        if self._server_mode:return None
        app = self.window()
        if (not self.isVisible() or getattr(app, "_gesperrt", False)
                or getattr(app, "_logged_out", False) or not getattr(app, "session", None)):
            return None
        return (self._generation, app.session, _profil())

    @staticmethod
    def _gleicher_kontext(a, b):
        return bool(a and b and a[0] == b[0] and a[1] is b[1] and a[2] == b[2])

    def _reise_kontext(self):
        """Ticket-Identität plus aktive Firma/Generation für Fachpost."""
        kontext = self._kontext()
        if kontext is None:
            return None
        app = self.window()
        auswahl = getattr(getattr(app, "tabs", None), "company_pick", None)
        if auswahl is None:
            return None
        try:
            firma = auswahl.currentText()
        except RuntimeError:
            return None
        if not firma:
            return None
        return (kontext, firma, getattr(app, "_mail_scope_generation", 0))

    @classmethod
    def _gleicher_reisekontext(cls, a, b):
        return bool(a and b and cls._gleicher_kontext(a[0], b[0])
                    and a[1:] == b[1:])

    def reise_aktualisieren(self):
        """Benachrichtigungen aus der lokalen Firmen-Fachpost neu lesen."""
        kontext = self._reise_kontext()
        if self._kontext() is None:
            # Auch ein einzelner Fachpost-Callback nach einer Sperre darf
            # keine alten Zeilen oder Zähler sichtbar lassen.
            if (self._reise_stand is not None or self._reise_eintraege
                    or self._eintraege or self._menu.isVisible()):
                self.privacy_changed()
            return
        eintraege, fehler = [], False
        if kontext is not None:
            try:
                eintraege = _reise_eintraege(_reise_meldungen(self.window()))
            except Exception:
                fehler = True
        aktuell = self._reise_kontext()
        if kontext is not None and not self._gleicher_reisekontext(kontext, aktuell):
            eintraege, kontext, fehler = [], None, False
        anders = (not self._gleicher_reisekontext(self._reise_stand, kontext)
                  or eintraege != self._reise_eintraege or fehler != self._reise_fehler)
        self._reise_stand = kontext
        self._reise_eintraege = eintraege
        self._reise_fehler = fehler
        self._zeichne_glocke()
        if anders and self._menu.isVisible() and not self._nur_schliessen:
            self._menue_aktualisieren(self._kontext())

    def _reise_aktueller_eintrag(self, kontext, ident):
        """Veraltete Aktionen nie gegen eine andere Firma oder Sitzung ausführen."""
        if (not self._gleicher_reisekontext(kontext, self._reise_kontext())
                or not self._gleicher_reisekontext(kontext, self._reise_stand)):
            return None
        try:
            frisch = _reise_eintraege(_reise_meldungen(self.window()))
        except Exception:
            self.reise_aktualisieren()
            return None
        if not self._gleicher_reisekontext(kontext, self._reise_kontext()):
            return None
        eintrag = next((e for e in frisch if e["id"] == ident), None)
        if eintrag is None:
            self.reise_aktualisieren()
        return eintrag

    def _reise_oeffnen(self, kontext, ident):
        eintrag = self._reise_aktueller_eintrag(kontext, ident)
        if eintrag is None:
            return
        oeffnen = getattr(self.window(), "reise_benachrichtigung_oeffnen", None)
        if not callable(oeffnen):
            return
        # Die app markiert erst bei erfolgreicher Navigation als gesehen.
        if oeffnen(eintrag):
            self._menu.hide()
        self.reise_aktualisieren()

    def _reise_entfernen(self, kontext, ident):
        if self._reise_aktueller_eintrag(kontext, ident) is None:
            return
        try:
            entfernt = _reise_markieren(self.window(), ident)
        except Exception:
            entfernt = False
        if not entfernt:
            self._menu.hinweis("Die Reisemeldung konnte nicht entfernt werden.")
            return
        self.reise_aktualisieren()
        self._menu.hinweis("Hinweis entfernt. Die Fachmail bleibt erhalten.")

    def privacy_changed(self):
        """Sperre/Abmeldung: Popup und Vorschauen auch während eines Abrufs verwerfen."""
        if self._server_mode:
            self._menu.hide();self._menu.clear();self._menu.hinweis("");self.setText("")
            return
        self._generation += 1
        self._menu.close()
        bar_factory = getattr(self.window(), 'statusBar', None)
        if callable(bar_factory) and bar_factory().currentMessage() == _TICKET_HINT:
            bar_factory().clearMessage()
        self._menu.clear()
        self._menu.hinweis("")
        self._geschlossen_lokal.clear()
        self._entfernt_lokal.clear()
        if self._erstellen_dialog is not None:
            self._erstellen_dialog.close()
        if self._legacy_dialog is not None:
            self._legacy_dialog.close()
        self._nur_schliessen = False
        if self._schluss_bestaetigung is not None:
            self._schluss_bestaetigung.reject()
        if self._antwort_dialog is not None:
            self._antwort_dialog.editor.clear()
            self._antwort_dialog.reject()
        self._stand = None
        self._eintraege = []
        self._reise_eintraege = []
        self._reise_stand = None
        self._reise_fehler = False
        self._fehlgeschlagen = False
        self._zeichne_glocke()
        if self._kontext():
            self._erster_abruf.start(800)

    def _zeichne_glocke(self):
        if self._server_mode:return
        tickets = sum(e["unread"] for e in self._eintraege if not e.get("dismissed"))
        reisen = (len(self._reise_eintraege)
                  if self._gleicher_reisekontext(self._reise_stand, self._reise_kontext())
                  else 0)
        anzahl = tickets + reisen
        self.setText(("99+" if anzahl > 99 else str(anzahl)) if anzahl else "")
        hinweis = (f"Benachrichtigungen · {anzahl} ungelesen" if anzahl else "Benachrichtigungen")
        if anzahl:
            hinweis += f" (Tickets: {tickets}, Reise: {reisen})"
        self.setAccessibleName(hinweis)
        self.setToolTip(hinweis)

    def _laden(self):
        kontext = self._kontext()
        if self._stand is not None and not self._gleicher_kontext(self._stand, kontext):
            self.privacy_changed()
            kontext = self._kontext()
        if kontext is None or self._job is not None:
            return
        self._abruf_revision = self._entfernt_revision
        self._job = _Abruf(kontext)
        self._job.signale.fertig.connect(self._uebernehmen, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, object, bool)
    def _uebernehmen(self, referenz, antworten, erfolg):
        self._job = None
        if not self._gleicher_kontext(referenz, self._kontext()):
            if self._kontext():
                self._erster_abruf.start(800)
            return
        self._stand = referenz
        self._fehlgeschlagen = not erfolg
        vorher = {e["number"]: e["unread"] for e in self._eintraege if not e.get("dismissed")}
        if erfolg:
            for eintrag in antworten:
                nummer = eintrag["number"]
                entfernt = self._entfernt_lokal.get(nummer)
                if entfernt is not None:
                    revision, bis_id = entfernt
                    neue_id = eintrag.get("notification_id")
                    if bis_id is not None and neue_id is not None and neue_id > bis_id:
                        self._entfernt_lokal.pop(nummer, None)
                    elif revision > self._abruf_revision:
                        eintrag["dismissed"] = True
                    else:
                        self._entfernt_lokal.pop(nummer, None)
                if nummer in self._geschlossen_lokal:
                    if eintrag.get("state") == "closed":
                        self._geschlossen_lokal.discard(nummer)
                    else:
                        eintrag["state"] = "closed"
            self._eintraege = antworten
            if (self._antwort_dialog is not None and self._antwort_ziel is not None
                    and not self._ist_offen(self._antwort_ziel[1])):
                self._antwort_dialog.reject()
        self._zeichne_glocke()
        if self._menu.isVisible():
            self._menue_aktualisieren(referenz)
        elif (erfolg and self._antwort_dialog is None and self.window().isActiveWindow()
              and any(not e.get("dismissed") and e["unread"] > vorher.get(e["number"], 0) for e in self._eintraege)):
            bar_factory = getattr(self.window(), 'statusBar', None)
            if callable(bar_factory):
                bar_factory().showMessage(_TICKET_HINT, 4500)

    def _oeffnen(self):
        if self._server_mode:
            if self._server_notifications is not None:self._server_notifications.toggle(self)
            return
        if self._menu.isVisible():
            self._menu.hide()
            return
        self._bereich_oeffnen(False)

    def ticket_erstellen(self):
        if self._kontext() is None:
            return
        dialog = self._erstellen_dialog
        if dialog is not None and dialog.isVisible():
            dialog.raise_()
            dialog.activateWindow()
            return
        from ui.support_ticket_dialog import support_form_oeffnen
        dialog = support_form_oeffnen(self.window())
        self._erstellen_dialog = dialog
        if dialog is not None:
            dialog.destroyed.connect(lambda *_: setattr(self, "_erstellen_dialog", None))

    def legacy_ticket_oeffnen(self):
        if self._kontext() is None:
            return
        dialog = self._legacy_dialog
        if dialog is not None and dialog.isVisible():
            dialog.raise_()
            dialog.activateWindow()
            return
        from ui.legacy_ticket_jotform import open_legacy_ticket
        dialog = self._legacy_dialog = open_legacy_ticket(self.window())
        if dialog is not None:
            def vergessen(*_):
                if self._legacy_dialog is dialog:
                    self._legacy_dialog = None
            dialog.destroyed.connect(vergessen)

    def schliessauswahl_oeffnen(self):
        self._bereich_oeffnen(True)

    def _bereich_oeffnen(self, nur_schliessen):
        kontext = self._kontext()
        if kontext is None:
            return
        self._nur_schliessen = nur_schliessen
        self._menu.hinweis("")
        frisch = self._gleicher_kontext(self._stand, kontext)
        if not frisch:
            self._eintraege = []
            self._fehlgeschlagen = False
            self._zeichne_glocke()
        if not self._menu.vorbereiten():
            status = getattr(self.window(), "statusBar", None)
            if callable(status):
                status().showMessage("Fenster verbreitern, um die Ticketleiste zu öffnen.", 4000)
            return
        # Even with a cached result, opening must start a fresh read.
        if not nur_schliessen:
            self.reise_aktualisieren()
        self._laden()
        self._menue_aktualisieren(self._kontext())
        self._menu.show()
        self._menu.setFocus(Qt.OtherFocusReason)

    def _menue_aktualisieren(self, kontext):
        self._menu.clear()
        if not self._gleicher_kontext(kontext, self._kontext()):
            return
        reisekontext = self._reise_kontext()
        reisen = (self._reise_eintraege
                  if not self._nur_schliessen and self._gleicher_reisekontext(
                      self._reise_stand, reisekontext) else [])
        self._menu.modus_anzeigen(self._nur_schliessen, mit_reisen=bool(reisen))
        if reisen:
            self._menu.addHeading("Reise-Rückmeldungen")
            for eintrag in reisen[:60]:
                oeffnen, entfernen = self._menu.addReise(eintrag)
                oeffnen.triggered.connect(
                    lambda _checked=False, ident=eintrag["id"], k=reisekontext: self._reise_oeffnen(k, ident))
                entfernen.triggered.connect(
                    lambda _checked=False, ident=eintrag["id"], k=reisekontext: self._reise_entfernen(k, ident))
            self._menu.addSeparator()
        sichtbar = [a for a in self._eintraege
                    if (a.get("state") == "open" if self._nur_schliessen else not a.get("dismissed"))]
        if reisen and sichtbar:
            self._menu.addHeading("Ticket-Antworten")
        for antwort in sorted(sichtbar, key=lambda a: not a["unread"])[:60]:
            nummer = antwort["number"]
            text = f"Ticket #{nummer}"
            if antwort["unread"]:
                text += f" · {antwort['unread']} neu"
            status = antwort.get("state", "unknown")
            item, antworten, schliessen, entfernen = self._menu.addTicket(
                nummer, text, antwort["preview"], status, nur_schliessen=self._nur_schliessen,
                freigegeben=status == "open" and self._schluss_job is None and self._antwort_job is None)
            item.triggered.connect(lambda _checked=False, n=nummer, k=kontext: self._ticket_oeffnen(k, n))
            if antworten is not None:
                antworten.triggered.connect(lambda _checked=False, n=nummer, k=kontext: self._antwort_schreiben(k, n))
            schliessen.triggered.connect(lambda _checked=False, n=nummer, k=kontext: self._schluss_frage(k, n))
            if entfernen is not None:
                entfernen.triggered.connect(lambda _checked=False, n=nummer, k=kontext: self._meldung_entfernen(k, n))
        if self._reise_fehler and not self._nur_schliessen:
            self._menu.addAction("Reisemeldungen konnten nicht geladen werden.").setEnabled(False)
        if self._fehlgeschlagen or (not sichtbar and (not reisen or self._job is not None)):
            info = ("Tickets konnten nicht geladen werden." if self._fehlgeschlagen else
                    "Tickets werden geladen …" if self._job is not None else
                    "Keine eigenen offenen Tickets." if self._nur_schliessen else
                    "Keine Benachrichtigungen vorhanden.")
            self._menu.addAction(info).setEnabled(False)
        self._menu.addSeparator()
        aktualisieren = self._menu.addAction("Aktualisieren")
        aktualisieren.setEnabled(self._job is None)
        aktualisieren.triggered.connect(self._alle_aktualisieren)

    def _alle_aktualisieren(self):
        if not self._nur_schliessen:
            self.reise_aktualisieren()
        self._laden()

    def _meldung_entfernen(self, kontext, nummer):
        if not self._gleicher_kontext(kontext, self._kontext()):
            return
        eintrag = next((e for e in self._eintraege if e["number"] == nummer and not e.get("dismissed")), None)
        if eintrag is None:
            return
        try:
            _entfernen(kontext[1], nummer, eintrag.get('notification_id'))
        except Exception:
            self._menu.hinweis("Die Meldung konnte nicht entfernt werden.")
            return
        self._entfernt_revision += 1
        self._entfernt_lokal[nummer] = (self._entfernt_revision, eintrag.get('notification_id'))
        eintrag["dismissed"] = True
        self._zeichne_glocke()
        self._menu.hinweis("Meldung entfernt. Bei einer neuen Antwort erscheint das Ticket wieder.")
        self._menue_aktualisieren(kontext)

    def _ist_offen(self, nummer):
        return any(wert["number"] == nummer and wert.get("state") == "open" for wert in self._eintraege)

    def _schluss_frage(self, kontext, nummer):
        if (self._schluss_job is not None or self._antwort_job is not None
                or self._schluss_bestaetigung is not None
                or not self._gleicher_kontext(kontext, self._kontext())
                or not self._ist_offen(nummer)):
            return
        frage = QMessageBox(QMessageBox.Icon.Question, "Eigenes Ticket schließen",
                            f"Dein privates Ticket #{nummer} auf GitHub schließen?",
                            QMessageBox.StandardButton.No | QMessageBox.StandardButton.Yes, self)
        frage.button(QMessageBox.StandardButton.Yes).setText("Ticket schließen")
        frage.button(QMessageBox.StandardButton.No).setText("Abbrechen")
        frage.setDefaultButton(QMessageBox.StandardButton.No)
        frage.setEscapeButton(QMessageBox.StandardButton.No)
        self._schluss_bestaetigung = frage

        def abgeschlossen(_ergebnis):
            self._schluss_bestaetigung = None
            if frage.standardButton(frage.clickedButton()) == QMessageBox.StandardButton.Yes:
                self._schluss_start(kontext, nummer)
            frage.deleteLater()

        frage.finished.connect(abgeschlossen)
        frage.open()

    def _schluss_start(self, kontext, nummer):
        if (self._schluss_job is not None or self._antwort_job is not None
                or not self._gleicher_kontext(kontext, self._kontext())
                or not self._ist_offen(nummer)):
            return
        self._schluss_job = _TicketSchliessen(kontext, nummer)
        self._schluss_job.signale.fertig.connect(self._schluss_fertig, Qt.ConnectionType.QueuedConnection)
        self._menu.hinweis(f"Ticket #{nummer} wird geschlossen …")
        self._menue_aktualisieren(kontext)
        QThreadPool.globalInstance().start(self._schluss_job)

    @Slot(object, object, bool)
    def _schluss_fertig(self, kontext, ergebnis, erfolg):
        self._schluss_job = None
        if not self._gleicher_kontext(kontext, self._kontext()):
            return
        nummer, status = ergebnis
        if erfolg:
            self._geschlossen_lokal.add(nummer)
            for wert in self._eintraege:
                if wert["number"] == nummer:
                    wert["state"] = "closed"
            if self._antwort_dialog is not None and self._antwort_ziel == (kontext, nummer):
                self._antwort_dialog.reject()
            self._menu.hinweis(f"Ticket #{nummer} geschlossen.")
        elif status == "unklar":
            self._menu.hinweis(f"GitHub hat das Schließen von Ticket #{nummer} nicht bestätigt. Bitte erst das Ticket prüfen.")
        else:
            self._menu.hinweis(f"Ticket #{nummer} konnte nicht geschlossen werden. Bitte Zugang und Verbindung prüfen.")
        if self._menu.isVisible():
            self._menue_aktualisieren(kontext)
        self._laden()

    def _antwort_schreiben(self, kontext, nummer):
        if (self._schluss_job is not None or not self._gleicher_kontext(kontext, self._kontext())
                or not self._ist_offen(nummer)):
            return
        if self._antwort_dialog is not None:
            self._antwort_dialog.raise_()
            return
        if self._antwort_job is not None:
            return
        self._menu.close()
        dialog = _AntwortDialog(self, nummer)
        self._antwort_dialog = dialog
        self._antwort_ziel = (kontext, nummer)
        dialog.finished.connect(lambda _result, d=dialog: self._antwort_schliessen(d))
        dialog.senden.connect(lambda text: self._antwort_absenden(kontext, nummer, text))
        dialog.open()

    def _antwort_schliessen(self, dialog):
        if dialog is self._antwort_dialog:
            self._antwort_dialog = None
            self._antwort_ziel = None
        dialog.editor.clear()
        dialog.deleteLater()

    def _antwort_absenden(self, kontext, nummer, text):
        if (self._schluss_job is not None or self._antwort_job is not None or not self._antwort_dialog
                or self._antwort_ziel != (kontext, nummer)
                or not self._gleicher_kontext(kontext, self._kontext())
                or not 1 <= len(text) <= 2000
                or not self._ist_offen(nummer)):
            return
        self._antwort_dialog.in_arbeit()
        self._antwort_job = _AntwortSenden(kontext, nummer, text)
        self._antwort_job.signale.fertig.connect(self._antwort_fertig, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self._antwort_job)

    @Slot(object, object, bool)
    def _antwort_fertig(self, kontext, ergebnis, erfolg):
        self._antwort_job = None
        if not self._gleicher_kontext(kontext, self._kontext()):
            return
        nummer, status = ergebnis
        if self._antwort_dialog is not None and self._antwort_ziel == (kontext, nummer):
            self._antwort_dialog.senden_fertig(status)
        if erfolg:
            self._laden()

    def _ticket_oeffnen(self, kontext, nummer):
        if not self._gleicher_kontext(kontext, self._kontext()):
            return
        if not any(wert["number"] == nummer for wert in self._eintraege):
            return
        from core.fehlerbericht import ISSUE_REPO
        self._menu.close()
        if not QDesktopServices.openUrl(QUrl(f"https://github.com/{ISSUE_REPO}/issues/{nummer}")):
            return
        try:
            _markieren(kontext[1], nummer)
        except Exception:
            return
        for wert in self._eintraege:
            if wert["number"] == nummer:
                wert["unread"] = 0
        self._zeichne_glocke()
