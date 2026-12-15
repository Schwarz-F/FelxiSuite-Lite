"""Login-Dialog beim Anwendungsstart (FelxiSuite Lite).

Design nach UI-Vorlage: dunkle Karte mit Logo und Petrol-Akzent.
Bewusst OHNE Datenquellen-Auswahl und OHNE Zugangsdaten-Hinweise –
nur Benutzer + Passwort, plus 'Beenden'.
"""
import os
import sys
import time
from datetime import date

from PySide6.QtCore import QEvent, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QInputDialog, QApplication, QDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout)

from core.auth import authenticate, ensure_admin
from ui.sizing import app_icon, fit_to_screen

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
QLabel#loginTitle {{ font-size: 24px; font-weight: 700; }}
QLabel#loginSubtitle {{ color: {MUTED}; font-size: 13px; }}
QFrame#setupNotice {{ background: #21352c; border: 1px solid #365d49;
    border-radius: 8px; }}
QLabel#setupTitle {{ color: #8bd5a5; font-size: 13px; font-weight: 700; }}
QLabel#setupBody {{ color: {TEXT}; font-size: 12px; }}
QLabel#fieldLabel {{ color: {MUTED}; font-size: 12px; font-weight: 600; }}
QLabel#loginFooter {{ color: {FAINT}; font-size: 11px; }}
QLineEdit {{ background: {BG_INPUT}; color: {TEXT};
    border: 1px solid {BORDER_INPUT}; border-radius: 8px;
    padding: 9px 12px; font-size: 13px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border: 1px solid {BORDER_FOCUS}; }}
QPushButton#loginPrimary {{ background: {ACCENT}; color: white; border: none;
    border-radius: 8px; padding: 12px; font-size: 14px; font-weight: 700; }}
QPushButton#loginPrimary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#loginPrimary:pressed {{ background: {ACCENT_PRESSED}; }}
QPushButton#loginSecondary {{ background: transparent; color: {MUTED};
    border: none; padding: 4px 8px; font-weight: 500; }}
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


class LoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        erstzugang = ensure_admin()
        self.session = None
        from core.github_updates import VERSION
        self.setWindowTitle(f"Anmeldung – FelxiSuite Lite {VERSION}")
        self.setModal(True)
        self.setStyleSheet(LOGIN_QSS)
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        fit_to_screen(self, 480, 640, min_w=400, min_h=560)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 8)
        card = QFrame()
        card.setObjectName("loginCard")
        outer.addWidget(card, 1)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(28, 22, 28, 18)
        lay.setSpacing(7)

        # ---- Logo (login.jpg) – vollständig, scharf, Seitenverhältnis
        # originalgetreu (Skalierung mit devicePixelRatio gegen Unschärfe
        # auf HiDPI-Displays) ----
        login_bild = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "assets", "login.jpg")
        pm = QPixmap(login_bild) if os.path.exists(login_bild) \
            else QPixmap()
        if not pm.isNull():
            try:
                dpr = float(self.devicePixelRatioF() or 1.0)
            except Exception:
                dpr = 1.0
            ziel = int(105 * dpr)          # kompakter Kopf, auch bei Erstanmeldung
            pm = pm.scaled(ziel, ziel, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            lbl_logo = QLabel()
            lbl_logo.setAlignment(Qt.AlignCenter)
            lbl_logo.setPixmap(pm)
            lbl_logo.setContentsMargins(0, 0, 0, 4)
            lbl_logo.setMinimumSize(
                1, int(round(pm.height() / dpr)))
            lay.addWidget(lbl_logo)
        elif not icon.isNull():
            pm2 = icon.pixmap(96, 96)
            if not pm2.isNull():
                lbl_logo = QLabel()
                lbl_logo.setAlignment(Qt.AlignCenter)
                lbl_logo.setPixmap(pm2)
                lbl_logo.setContentsMargins(0, 0, 0, 4)
                lay.addWidget(lbl_logo)

        # ---- Marke ----
        titel = QLabel("FelxiSuite Lite")
        titel.setObjectName("loginTitle")
        titel.setAlignment(Qt.AlignCenter)
        lay.addWidget(titel)

        sub = QLabel("Melde dich mit deinen Zugangsdaten an.")
        sub.setObjectName("loginSubtitle")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        if erstzugang:
            notice = QFrame()
            notice.setObjectName("setupNotice")
            notice_lay = QVBoxLayout(notice)
            notice_lay.setContentsMargins(12, 10, 12, 10)
            notice_lay.setSpacing(4)
            setup_title = QLabel("Ersteinrichtung")
            setup_title.setObjectName("setupTitle")
            notice_lay.addWidget(setup_title)
            hinweis = QLabel(
                "Das Admin-Einmalpasswort steht im Datenverzeichnis unter "
                "ADMIN_ERSTEINRICHTUNG.txt. Nach der Anmeldung bitte "
                "das Passwort ändern und die Datei löschen.")
            hinweis.setObjectName("setupBody")
            hinweis.setWordWrap(True)
            notice_lay.addWidget(hinweis)
            lay.addWidget(notice)
        lay.addSpacing(10)

        # ---- Eingaben (keine Datenquelle, keine Zugangsdaten-Hinweise) ----
        lbl_user = QLabel("Benutzer")
        lbl_user.setObjectName("fieldLabel")
        lay.addWidget(lbl_user)
        self.e_login = QLineEdit()
        self.e_login.setPlaceholderText("Benutzername")
        self.e_login.setMinimumHeight(38)
        self.e_login.returnPressed.connect(lambda: self.e_pw.setFocus())
        lay.addWidget(self.e_login)
        lay.addSpacing(10)

        lbl_pw = QLabel("Passwort")
        lbl_pw.setObjectName("fieldLabel")
        lay.addWidget(lbl_pw)
        self.e_pw = _PwFeld()
        self.e_pw.setEchoMode(QLineEdit.Password)
        self.e_pw.setMinimumHeight(38)
        self.e_pw.returnPressed.connect(self._login)
        lay.addWidget(self.e_pw)

        # ---- Caps-Lock-Warnung (nur sichtbar, wenn Feststelltaste an) ----
        self.lbl_caps = QLabel("\u21ea Feststelltaste (Caps-Lock) ist aktiv")
        self.lbl_caps.setObjectName("capsWarn")
        self.lbl_caps.setVisible(False)
        lay.addWidget(self.lbl_caps)

        lay.addStretch(1)

        # ---- Aktionen ----
        b = QPushButton("Anmelden")
        b.setObjectName("loginPrimary")
        b.setMinimumHeight(44)
        b.setCursor(Qt.PointingHandCursor)
        # "Anmelden" ist der Default-Button (Enter = Anmelden, wie
        # ueblich). Wichtig: Das Passwortfeld IGNORIERT das Return-
        # Event nach returnPressed - es laeuft dann zum Dialog zurueck
        # und klickt dort den naechstbesten AutoDefault-Button. War
        # "Anmelden" der Default, lief _login 2x (doppelte Meldung);
        # nach der Entfernung von autoDefault wurde "Beenden"
        # IMPLIZIT zum Default und Enter schloss das GESAMTE Fenster
        # (reject). Loesung: "Anmelden" explizit als Default, der
        # 250-ms-Guard in _login schluckt den zweiten, synchronen
        # Aufruf desselben Enter-Drucks.
        b.setAutoDefault(True)
        b.setDefault(True)
        b.clicked.connect(self._login)
        lay.addWidget(b)

        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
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

    # ---- Caps-Lock-Warnung -------------------------------------------
    def _caps_sync(self):
        self.lbl_caps.setVisible(_caps_lock_aktiv())

    def showEvent(self, ev):
        super().showEvent(ev)
        self._caps_sync()

    def event(self, ev):
        # WindowActivate/WindowDeactivate: Tastaturzustand kann sich
        # außerhalb des Fensters geändert haben -> neu prüfen.
        if ev.type() in (QEvent.Type.WindowActivate,
                         QEvent.Type.WindowDeactivate):
            self._caps_sync()
        return super().event(ev)

    def _login(self):
        self._caps_sync()
        # Ruefallebene gegen Doppelausloesung (Enter + Default-Button,
        # Doppelklick): Zwei Aufrufe innerhalb von 250 ms gelten als
        # dasselbe Ereignis.
        now = time.monotonic()
        if now - getattr(self, "_login_ts", 0.0) < 0.25:
            return
        self._login_ts = now
        s = authenticate(self.e_login.text().strip(), self.e_pw.text())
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
                passwort_aendern(s.login, neues)
            except ValueError as exc:
                QMessageBox.warning(self, "Passwort", str(exc))
                return
            if s.login.lower() == "admin":
                from core.storage import data_dir
                from pathlib import Path
                Path(data_dir(), "ADMIN_ERSTEINRICHTUNG.txt").unlink(missing_ok=True)
        self.session = s
        self.accept()