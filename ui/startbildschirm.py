"""Startbildschirm beim Start und nach der Anmeldung.

Nur Widgets im Qt-Hauptthread; keine künstlichen Prozentangaben. Der
unbestimmte Balken bewegt sich, solange Qt Ereignisse verarbeitet. Bei
unvermeidbarer synchroner GUI-Initialisierung werden wenigstens die
Meilensteine direkt neu gezeichnet; GUI-Widgets dürfen nicht aus einem
Worker-Thread erzeugt werden.
"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget,
)

BACKGROUND = "#262626"  # entspricht den grauen Rändern des Loginbilds
_ACTIVE_SPLASH = None


class StartBildschirm(QWidget):
    """Ein ruhiger, rahmenloser Splash mit Logo, Status und Ladeanimation."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setObjectName("sortwareStartScreen")
        self.setFixedSize(570, 555)
        self.setAccessibleName("FelxiSuite Lite – Sortware Arbeitsumgebung")
        self.setStyleSheet(f"""
        QWidget#sortwareStartScreen {{
            background: {BACKGROUND};
            color: #eeeeee;
        }}
        QLabel {{ background: transparent; color: #eeeeee; border: 0; }}
        QLabel#startTitle {{ font-size: 26px; font-weight: 700; }}
        QLabel#startSubtitle {{ font-size: 16px; color: #d0ddd5; }}
        QLabel#startStatus {{ font-size: 13px; color: #d0ddd5; }}
        QLabel#startFootnote {{ font-size: 11px; color: #888f8b; }}
        QProgressBar#startProgress {{
            background: #343a36; border: none; border-radius: 5px;
            min-height: 10px; max-height: 10px;
        }}
        QProgressBar#startProgress::chunk {{
            background: #33ae72; border-radius: 5px;
        }}
        """)
        main = QVBoxLayout(self)
        main.setContentsMargins(56, 24, 56, 30)
        main.setSpacing(7)

        logo = QLabel(self)
        logo.setAlignment(Qt.AlignCenter)
        logo.setMinimumHeight(365)
        bild = Path(__file__).resolve().parent.parent / "assets" / "login.jpg"
        if bild.is_file():
            pm = QPixmap(str(bild))
            if not pm.isNull():
                logo.setPixmap(pm.scaled(350, 365, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
        main.addWidget(logo, 1)

        titelblock = QVBoxLayout()
        titelblock.setContentsMargins(0, 0, 0, 0)
        titelblock.setSpacing(2)
        titel = QLabel("FelxiSuite Lite")
        titel.setObjectName("startTitle")
        titel.setAlignment(Qt.AlignCenter)
        titelblock.addWidget(titel)
        untertitel = QLabel("Sortware Arbeitsumgebung")
        untertitel.setObjectName("startSubtitle")
        untertitel.setAlignment(Qt.AlignCenter)
        titelblock.addWidget(untertitel)
        main.addLayout(titelblock)
        main.addSpacing(8)

        self.status = QLabel("Start wird vorbereitet …")
        self.status.setObjectName("startStatus")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setAccessibleName("Aktueller Startschritt")
        main.addWidget(self.status)

        self.balken = QProgressBar(self)
        self.balken.setObjectName("startProgress")
        self.balken.setRange(0, 0)  # Qt-Fortschrittsanimation ohne erfundene Prozentwerte
        self.balken.setTextVisible(False)
        main.addWidget(self.balken)

        self.hinweis = QLabel("Bitte warten. Deine Daten werden vorbereitet.")
        self.hinweis.setObjectName("startFootnote")
        self.hinweis.setAlignment(Qt.AlignCenter)
        main.addWidget(self.hinweis)

        # Statuspunkte laufen zusätzlich zur Qt-eigenen Busy-Animation.
        self._message = "Start wird vorbereitet"
        self._dots = 0
        self._timer = QTimer(self)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._animate)

    def _animate(self):
        self._dots = (self._dots + 1) % 4
        self.status.setText(self._message + ("." * self._dots))

    def start(self, message="FelxiSuite Lite startet"):
        self.phase(message)
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.center() - self.rect().center())
        self.raise_()
        QApplication.processEvents()

    def phase(self, message):
        # Direkte Neuzeichnung statt verschachtelter Event-Schleifen,
        # während das eigentliche QMainWindow aufgebaut wird.
        self._message = str(message or "FelxiSuite Lite startet").rstrip(" .…")
        self._dots = 0
        self.status.setText(self._message + " …")
        if self.isVisible():
            self.repaint()

    def stop(self):
        self._timer.stop()
        self.hide()


def aktiver_startbildschirm(splash=None):
    """Aktiven Splash registrieren; nur aus dem GUI-Thread benutzen."""
    global _ACTIVE_SPLASH
    _ACTIVE_SPLASH = splash


def start_phase(message):
    if _ACTIVE_SPLASH is not None:
        _ACTIVE_SPLASH.phase(message)
