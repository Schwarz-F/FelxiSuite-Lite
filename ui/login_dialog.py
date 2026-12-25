"""Kompakter Login im Sortware-Stil mit Datenquellen-Auswahl."""
import os
import sys
from datetime import date, datetime

from PySide6.QtCore import QEvent, QObject, QPointF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QInputDialog, QApplication, QDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout)

from ui.sizing import app_icon, fit_to_screen

# Lokale Anmeldung bewusst erst zur tatsächlichen Verwendung importieren.
# Der Serverclient nutzt nur die gemeinsamen visuellen Komponenten.
def authenticate(*args, **kwargs):
    from core.auth import authenticate as auth
    return auth(*args, **kwargs)


def ensure_admin(*args, **kwargs):
    from core.auth import ensure_admin as ensure
    return ensure(*args, **kwargs)


# ---- Farbwelt des Login-Screens = Palette der Anwendung --------------------
BG_OUTER = "#1e1e1e"        # BG_DARK (app.py)
BG_CARD = "#252526"         # BG_PANEL
BORDER_CARD = "#3c3c3c"     # BORDER
BG_INPUT = "#2d2d2d"        # BG_INPUT
BORDER_INPUT = "#3c3c3c"
BORDER_FOCUS = "#5a8a6f"    # Fokus-Rand wie in APP_QSS
TEXT = "#d4d4d4"            # TEXT
MUTED = "#8a8a8a"
FAINT = "#5f5f5f"
ACCENT = "#217346"          # EXCEL_GREEN (app.py)
ACCENT_HOVER = "#1a5c38"    # EXCEL_GREEN_HOVER
ACCENT_PRESSED = "#14472b"  # pressed (app.py)

LOGIN_QSS = f"""
QDialog {{ background: {BG_OUTER}; }}
QFrame#loginCard {{ background: {BG_CARD}; border: 1px solid {BORDER_CARD};
    border-radius: 14px; }}
QLabel {{ background: transparent; color: {TEXT}; }}
QLabel#loginTitle {{ font-size: 23px; font-weight: 600; }}
QLabel#loginSubtitle {{ color: {MUTED}; font-size: 13px; }}
QFrame#setupNotice {{ background: #21352c; border: 1px solid #365d49;
    border-radius: 8px; }}
QLabel#setupTitle {{ color: #8bd5a5; font-size: 13px; font-weight: 700; }}
QLabel#setupBody {{ color: {TEXT}; font-size: 12px; }}
QLabel#fieldLabel {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
QLabel#loginFooter {{ color: {MUTED}; font-size: 11px; }}
QLineEdit {{ background: {BG_INPUT}; color: {TEXT};
    border: 1px solid {BORDER_INPUT}; border-radius: 6px;
    padding: 9px 12px; font-size: 13px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border: 1px solid {BORDER_FOCUS}; }}
QPushButton#loginPrimary {{ background: {ACCENT}; color: white; border: none;
    border-radius: 6px; padding: 10px 12px; font-size: 14px; font-weight: 600; }}
QPushButton#loginPrimary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#loginPrimary:pressed {{ background: {ACCENT_PRESSED}; }}
QPushButton#loginSecondary {{ background: transparent; color: {MUTED};
    border: none; padding: 4px 8px; font-size: 13px; font-weight: 500; }}
QPushButton#loginSecondary:hover {{ color: {TEXT}; }}
QLabel#capsWarn {{ color: #E8C86A; font-size: 11px; font-weight: 600; }}
QLineEdit#pwField {{ padding-right: 34px; }}
QPushButton#pwEye {{ background: transparent; border: none; }}
"""


# ---- Prozedurale Auge-Icons für 'Passwort anzeigen' (gecacht) --------------
_AUGE_CACHE = {}


def _auge_icon(offen: bool) -> QIcon:
    """Auge-Symbol: offen = Passwort sichtbar, zu = verborgen.

    Prozedural gezeichnet in der gedimmten Login-Farbe (MUTED), damit
    das Icon zum Feld passt, ohne eine externe Grafik zu brauchen.
    """
    if offen in _AUGE_CACHE:
        return _AUGE_CACHE[offen]
    pm = QPixmap(22, 22)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    farbe = QColor(MUTED)
    p.setPen(QPen(farbe, 1.6))
    p.setBrush(Qt.NoBrush)
    cx, cy = 11.0, 11.0
    if offen:
        p.drawEllipse(QPointF(cx, cy), 7.6, 4.6)
        p.setBrush(farbe)
        p.drawEllipse(QPointF(cx, cy), 2.1, 2.1)
    else:
        # Geschlossenes Auge: nach unten gewölbter Bogen + Wimpern
        pfad = QPainterPath()
        pfad.moveTo(3.6, 10.4)
        pfad.quadTo(cx, 15.6, 18.4, 10.4)
        p.drawPath(pfad)
        for tx, ty in ((5.75, 11.8), (8.4, 12.7), (11.0, 13.0),
                       (13.6, 12.7), (16.25, 11.8)):
            endx = tx + (tx - cx) * 0.30
            p.drawLine(QPointF(tx, ty), QPointF(endx, ty + 2.2))
    p.end()
    icon = QIcon(pm)
    _AUGE_CACHE[offen] = icon
    return icon


def _caps_lock_aktiv() -> bool:
    """Feststelltaste (Caps-Lock) ermitteln – Windows und macOS.

    Qt bietet dafür (Stand 6.11) keine plattformübergreifende API,
    daher direkt über das OS: GetKeyState (Windows) bzw.
    CGEventSourceKeyState (macOS, HID-Quelle, 57 = Caps-Lock).
    Ohne Unterstützung (z. B. Linux) -> False, Warnung bleibt aus.
    """
    try:
        if sys.platform == 'win32':
            import ctypes
            return bool(ctypes.windll.user32.GetKeyState(0x14) & 1)
        if sys.platform == 'darwin':
            import ctypes
            import ctypes.util
            cg = ctypes.cdll.LoadLibrary(
                ctypes.util.find_library('CoreGraphics'))
            return bool(cg.CGEventSourceKeyState(1, 57))
    except Exception:
        pass
    return False


class _PwFeld(QLineEdit):
    """Passwortfeld mit integriertem 'Passwort anzeigen'-Auge rechts.

    Der Auge-Button liegt als Kind IN dem Feld (Overlay rechts) und
    folgt per resizeEvent jeder Groessenaenderung des Felds.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pwField")
        self._auge = QPushButton(self)
        self._auge.setObjectName("pwEye")
        self._auge.setIcon(_auge_icon(False))
        self._auge.setIconSize(QSize(20, 20))
        self._auge.setCheckable(True)
        self._auge.setFocusPolicy(Qt.NoFocus)   # Tab-Reihenfolge nicht stoeren
        self._auge.setCursor(Qt.PointingHandCursor)
        self._auge.setToolTip("Passwort anzeigen")
        self._auge.setAccessibleName("Passwort anzeigen")
        self._auge.toggled.connect(self._umschalten)

    def auge(self) -> QPushButton:
        return self._auge

    def _umschalten(self, sichtbar: bool):
        self.setEchoMode(QLineEdit.Normal if sichtbar
                         else QLineEdit.Password)
        self._auge.setIcon(_auge_icon(sichtbar))
        tt = "Passwort verbergen" if sichtbar else "Passwort anzeigen"
        self._auge.setToolTip(tt)
        self._auge.setAccessibleName(tt)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        h = self.height()
        self._auge.setFixedSize(min(30, max(16, h - 8)),
                                max(16, h - 8))
        self._auge.move(self.width() - self._auge.width() - 4,
                        (h - self._auge.height()) // 2)


def login_brand(widget, icon):
    """Gemeinsamer Markenkopf für lokale und Server-Anmeldung."""
    kopf = QHBoxLayout()
    kopf.setContentsMargins(0, 0, 0, 0)
    kopf.setSpacing(12)
    login_bild = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "assets", "login.jpg")
    pm = QPixmap(login_bild) if os.path.exists(login_bild) else QPixmap()
    logo = QLabel()
    logo.setObjectName("loginLogo")
    logo.setAlignment(Qt.AlignCenter)
    logo.setFixedSize(78, 78)
    dpr = max(1.0, float(widget.devicePixelRatioF() or 1.0))
    ziel = int(78 * dpr)
    if not pm.isNull():
        pm = pm.scaled(ziel, ziel, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        logo.setPixmap(pm)
    elif not icon.isNull():
        logo.setPixmap(icon.pixmap(ziel, ziel))
    kopf.addWidget(logo)
    marke = QVBoxLayout()
    marke.setSpacing(2)
    titel = QLabel("FelxiSuite Lite")
    titel.setObjectName("loginTitle")
    subtitle = QLabel("Sortware Arbeitsumgebung")
    subtitle.setObjectName("loginSubtitle")
    marke.addStretch(1)
    marke.addWidget(titel)
    marke.addWidget(subtitle)
    marke.addStretch(1)
    kopf.addLayout(marke, 1)
    return kopf


def set_health_status(label, error=None, *, pending=False):
    """Erreichbarkeit und Kompatibilität getrennt vom Live-Abgleich zeigen."""
    from core.beleg_konstanten import STATUS_COLORS
    if pending:
        message, color = "Server: Verbindung wird geprüft …", STATUS_COLORS["offen"]
    elif error is None:
        message, color = "Server: erreichbar", STATUS_COLORS["bezahlt"]
    elif str(error).startswith("Kein kompatibler") or getattr(error,"status",None) in (301,302,307,308,401,403,404) or isinstance(error,ValueError):
        message, color = "Server: nicht kompatibel / Adresse ungültig", STATUS_COLORS["ausstehend"]
    elif getattr(error,"status",None) is not None:
        message, color = "Server: erreichbar, aber gestört", STATUS_COLORS["offen"]
    else:
        message, color = "Server: nicht erreichbar / gestört", STATUS_COLORS["ausstehend"]
    label.setText(message)
    label.setStyleSheet(f"QLabel {{color: {color};}}")

class _HealthSignals(QObject):
    done=Signal(object)

class _HealthTask(QRunnable):
    """Speicherfreier, anonymer GET /health + /capabilities für lokalen Login."""
    def __init__(self,url):
        super().__init__()
        self.url=url;self.signals=_HealthSignals()

    def run(self):
        try:
            from services.server_client import ServerClient
            ServerClient(self.url).health()
        except Exception as error:
            self.signals.done.emit(error)
        else:
            self.signals.done.emit(None)


class LoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        erstzugang = ensure_admin()
        self.session = None
        self.neues_datenprofil = None
        self.neue_serverquelle = None
        from core.github_updates import VERSION
        self.setWindowTitle(f"Anmeldung – FelxiSuite Lite {VERSION}")
        self.setModal(True)
        self.setStyleSheet(LOGIN_QSS)
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 8)
        card = QFrame()
        card.setObjectName("loginCard")
        outer.addWidget(card, 1)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(28, 22, 28, 18)
        lay.setSpacing(6)

        lay.addLayout(login_brand(self, icon))
        lay.addSpacing(14)

        if erstzugang:
            notice = QFrame()
            notice.setObjectName("setupNotice")
            notice_lay = QVBoxLayout(notice)
            notice_lay.setContentsMargins(12, 10, 12, 10)
            notice_lay.setSpacing(4)
            setup_title = QLabel("Ersteinrichtung")
            setup_title.setObjectName("setupTitle")
            notice_lay.addWidget(setup_title)
            from pathlib import Path
            from core.storage import data_dir
            ausgabe = Path(data_dir(), "ADMIN_ERSTEINRICHTUNG.txt")
            text = ("Das Admin-Einmalpasswort steht im Datenverzeichnis unter "
                    "ADMIN_ERSTEINRICHTUNG.txt. Nach der Anmeldung bitte "
                    "das Passwort ändern und die Datei löschen.")
            if not ausgabe.is_file():
                text = ("Die Ersteinrichtung ist noch nicht abgeschlossen. "
                        "Falls die Einmalpasswort-Datei fehlt, wende dich an den Betreiber. "
                        "Es wird kein neues Passwort automatisch erzeugt.")
            hinweis = QLabel(text)
            hinweis.setObjectName("setupBody")
            hinweis.setWordWrap(True)
            notice_lay.addWidget(hinweis)
            lay.addWidget(notice)
            lay.addSpacing(8)

        # Nur die gespeicherte Serveradresse prüfen; lokale Zugangsdaten
        # und lokale Daten werden weder gelesen noch übertragen.
        from core.startprofil import gespeicherter_server
        self._server_url=gespeicherter_server()
        self._health_task=None;self._last_health=None
        self._health_timer=QTimer(self);self._health_timer.setInterval(15000)
        self._health_timer.timeout.connect(self._server_check)
        if self._server_url:
            row=QHBoxLayout()
            self.server_status=QLabel();self.server_status.setObjectName("fieldLabel")
            self.server_status.setAccessibleName("Server-Erreichbarkeit")
            self.server_status.setWordWrap(True);row.addWidget(self.server_status,1)
            self.server_test=QPushButton("Prüfen");self.server_test.setObjectName("loginSecondary")
            self.server_test.setAutoDefault(False);self.server_test.clicked.connect(self._server_check)
            row.addWidget(self.server_test);lay.addLayout(row)
            self.server_sync=QLabel("Lokaler Modus – keine Synchronisation")
            self.server_sync.setObjectName("loginSubtitle");self.server_sync.setWordWrap(True)
            lay.addWidget(self.server_sync)
            self.server_last_check=QLabel("Letzte erfolgreiche Prüfung: noch nicht bestätigt")
            self.server_last_check.setObjectName("loginSubtitle")
            self.server_last_check.setWordWrap(True);lay.addWidget(self.server_last_check);lay.addSpacing(8)
            set_health_status(self.server_status,pending=True)

        # ---- Eingaben mit konsistenten, lesbaren Beschriftungen ----
        lbl_user = QLabel("Benutzername")
        lbl_user.setObjectName("fieldLabel")
        lay.addWidget(lbl_user)
        self.e_login = QLineEdit()
        lbl_user.setBuddy(self.e_login)
        self.e_login.setAccessibleName("Benutzername")
        self.e_login.setMinimumHeight(40)
        self.e_login.installEventFilter(self)
        lay.addWidget(self.e_login)
        lay.addSpacing(8)

        lbl_pw = QLabel("Passwort")
        lbl_pw.setObjectName("fieldLabel")
        lay.addWidget(lbl_pw)
        self.e_pw = _PwFeld()
        lbl_pw.setBuddy(self.e_pw)
        self.e_pw.setAccessibleName("Passwort")
        self.e_pw.setEchoMode(QLineEdit.Password)
        self.e_pw.setMinimumHeight(40)
        self.e_pw.installEventFilter(self)
        lay.addWidget(self.e_pw)

        # ---- Caps-Lock-Warnung (nur sichtbar, wenn Feststelltaste an) ----
        self.lbl_caps = QLabel("\u21ea Feststelltaste (Caps-Lock) ist aktiv")
        self.lbl_caps.setObjectName("capsWarn")
        self.lbl_caps.setVisible(False)
        lay.addWidget(self.lbl_caps)

        lay.addSpacing(12)

        # ---- Aktionen ----
        b = QPushButton("Anmelden")
        b.setObjectName("loginPrimary")
        b.setMinimumHeight(44)
        b.setCursor(Qt.PointingHandCursor)
        # Außerhalb der beiden Eingabefelder bleibt Anmelden die Standardaktion.
        # Enter in einem Eingabefeld wird separat genau einmal verarbeitet.
        b.setAutoDefault(True)
        b.setDefault(True)
        b.clicked.connect(self._login)
        lay.addWidget(b)

        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        from ui.shell import ICONS, svg_icon
        self.b_datenquelle = QPushButton("Datenquelle")
        self.b_datenquelle.setObjectName("loginSecondary")
        self.b_datenquelle.setIcon(svg_icon(ICONS["Einstellungen"], MUTED, 18))
        self.b_datenquelle.setIconSize(QSize(18, 18))
        self.b_datenquelle.setMinimumSize(32, 28)
        self.b_datenquelle.setCursor(Qt.PointingHandCursor)
        self.b_datenquelle.setToolTip("Datenquelle ändern")
        self.b_datenquelle.setAccessibleName("Datenquelle ändern")
        self.b_datenquelle.setAutoDefault(False)
        self.b_datenquelle.clicked.connect(self._datenquelle_oeffnen)
        row.addWidget(self.b_datenquelle)
        row.addStretch()
        b_end = QPushButton("Beenden")
        b_end.setObjectName("loginSecondary")
        b_end.setCursor(Qt.PointingHandCursor)
        # Niemals AutoDefault: sonst wird "Beenden" implizit zum
        # Dialog-Default und Enter im Passwortfeld beendet die ganze
        # Anwendung statt nur die Meldung zu schliessen.
        b_end.setAutoDefault(False)
        b_end.clicked.connect(self.reject)
        row.addWidget(b_end)
        lay.addLayout(row)

        footer = QLabel(f"© {date.today().year} FelxiSuite Lite")
        footer.setObjectName("loginFooter")
        footer.setAlignment(Qt.AlignCenter)
        outer.addWidget(footer)

        self.e_login.setFocus()

        # Caps-Lock-Zustand beim Öffnen prüfen
        self._caps_sync()
        # Inhalt bestimmt die Dialoghöhe. Die Ersteinrichtung erhält
        # automatisch Platz für den Sicherheitshinweis, ohne Leerraum im Alltag.
        outer.activate()
        fit_to_screen(self, 480, self.sizeHint().height() + 8,
                      min_w=400, min_h=360)

    def _server_check(self):
        if not self.isVisible() or not self._server_url or self._health_task is not None:return
        set_health_status(self.server_status,pending=True)
        self.server_test.setEnabled(False)
        task=_HealthTask(self._server_url);self._health_task=task
        task.signals.done.connect(self._server_check_done,Qt.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    def _server_check_done(self,error):
        self._health_task=None
        set_health_status(self.server_status,error)
        if error is None:self._last_health=datetime.now()
        stamp=self._last_health.strftime("%H:%M:%S") if self._last_health else "noch nicht bestätigt"
        self.server_last_check.setText(f"Letzte erfolgreiche Prüfung: {stamp}")
        self.server_test.setEnabled(True)

    def _datenquelle_oeffnen(self):
        from core.storage import data_dir
        from core.startprofil import pruefe_ordner
        from ui.login_datenquelle import LoginDatenquelleDialog
        dlg = LoginDatenquelleDialog(data_dir(), self)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.server_auswahl:
            self.e_pw.clear()
            self.session=None
            self.neue_serverquelle=dlg.server_auswahl
            self.reject()
            return
        if not dlg.auswahl:return
        try:
            unveraendert = pruefe_ordner(data_dir()) == dlg.auswahl
        except (OSError, ValueError):
            unveraendert = False
        if unveraendert:
            return
        self.e_pw.clear()
        self.session = None
        self.neues_datenprofil = dlg.auswahl
        self.reject()

    # ---- Caps-Lock-Warnung -------------------------------------------
    def _caps_sync(self):
        self.lbl_caps.setVisible(_caps_lock_aktiv())

    def showEvent(self, ev):
        super().showEvent(ev)
        self._caps_sync()
        if self._server_url:
            self._health_timer.start()
            self._server_check()

    def hideEvent(self, ev):
        self._health_timer.stop()
        super().hideEvent(ev)

    def event(self, ev):
        # WindowActivate/WindowDeactivate: Tastaturzustand kann sich
        # außerhalb des Fensters geändert haben -> neu prüfen.
        if ev.type() in (QEvent.Type.WindowActivate,
                         QEvent.Type.WindowDeactivate):
            self._caps_sync()
        return super().event(ev)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            # QLineEdit reicht Return nach returnPressed an QDialog weiter.
            # Dort würde der Default-Button nach dem modalen Fehler erneut
            # auslösen. Das Tastenereignis hier abfangen und verbrauchen.
            if watched is self.e_login:
                if not event.isAutoRepeat():
                    self.e_pw.setFocus()
                return True
            if watched is self.e_pw:
                if not event.isAutoRepeat():
                    self._login()
                return True
        return super().eventFilter(watched, event)

    def _login(self):
        self._caps_sync()
        bisheriges_passwort = self.e_pw.text()
        s = authenticate(self.e_login.text().strip(), bisheriges_passwort)
        if not s:
            QMessageBox.warning(self, "Anmeldung",
                                "Benutzer/Passwort falsch oder "
                                "keine Berechtigung.")
            # Nach einem Fehlversuch: Benutzername bleibt stehen,
            # Passwortfeld leeren und Fokus dorthin - der naechste
            # Versuch kann sofort neu getippt werden. Verzoegert (0 ms
            # = naechster Eventloop-Durchlauf), damit der Fokus NACH
            # dem Schliessen der Meldung sitzt - direkt nach
            # QMessageBox.warning wuerde die MessageBox-Deaktivierung
            # des Dialogs den Fokus wieder fressen.
            self.e_login.setText(self.e_login.text().strip())
            self.e_pw.clear()

            def _fokus_pw():
                self.activateWindow()
                self.raise_()
                self.e_pw.setFocus()
            QTimer.singleShot(0, _fokus_pw)
            return
        from core.auth import passwortwechsel_noetig, passwort_aendern
        if s.quelle == "lokal" and passwortwechsel_noetig(s.login):
            QMessageBox.information(
                self, "Sicherheit", "Für den ersten Login muss das "
                "Administrator-Einmalpasswort geändert werden (mindestens 12 Zeichen).")
            neues, ok = QInputDialog.getText(
                self, "Passwort ändern", "Neues Passwort (mindestens 12 Zeichen):",
                QLineEdit.Password)
            if not ok:
                return
            kontrolle, ok2 = QInputDialog.getText(
                self, "Passwort bestätigen", "Neues Passwort wiederholen:",
                QLineEdit.Password)
            if not ok2:
                return
            if neues != kontrolle:
                QMessageBox.warning(self, "Passwort", "Passwörter stimmen nicht überein.")
                return
            try:
                passwort_aendern(s.login, neues, bisheriges_passwort=bisheriges_passwort,
                                  nur_erstpasswort=True)
                from core.auth import login_lokal
                erneut = login_lokal(s.login, neues)
                if erneut is None:
                    raise ValueError("Das Benutzerkonto ist nicht mehr verfügbar.")
                s = erneut
            except ValueError as exc:
                QMessageBox.warning(self, "Passwort", str(exc))
                return
            if s.login.lower() == "admin":
                from core.storage import data_dir
                from pathlib import Path
                Path(data_dir(), "ADMIN_ERSTEINRICHTUNG.txt").unlink(missing_ok=True)
        self.session = s
        self.accept()