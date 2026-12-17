"""Modaler Touch-Sperrbildschirm, nur per Benutzer-PIN entsperrbar.

Die PIN wird niemals angezeigt oder unverschlüsselt gespeichert.
"""
import os
import time
from PySide6.QtCore import Qt, QTimer, QEvent, Signal, QSize
from PySide6.QtGui import QPixmap, QPainter, QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QComboBox, QLineEdit, QWidget,
                               QFrame, QInputDialog, QMessageBox, QApplication,
                               QScrollArea, QSizePolicy, QBoxLayout, QGridLayout)
from core.auth import pin_vorhanden, pin_einrichten, pin_pruefen


class Sperrbildschirm(QWidget):
    entsperrt = Signal(bool)  # True: abmelden
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.abmelden = False
        self._erlaubt = False
        self._fehler = 0
        self._bis = 0.0
        self._tastatur_filter_aktiv = False
        self.setWindowTitle("FelxiSuite Lite – Gesperrt")
        # Echte eingebettete Sperrfläche: kein eigenes Betriebssystemfenster
        # und insbesondere KEIN WindowStaysOnTopHint. Der Desktop bleibt nutzbar.
        self.setWindowFlags(Qt.Widget)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setObjectName("sortwareLockOverlay")
        # Ein QWidget mit Stylesheet-Hintergrund ist nicht auf jedem Qt-/Windows-
        # Renderpfad deckend. Der eigene Paint-Handler füllt daher bei jedem
        # Neuzeichnen die komplette Sperrfläche mit einer *opaken* Farbe.
        self._hintergrundfarbe = QColor("#262626")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAutoFillBackground(False)
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())
        self.setStyleSheet("""
            QWidget#sortwareLockOverlay {background:#262626;}
            QFrame#lockCard {background:transparent;border:0;}
            QLabel {color:#dde7df;background:transparent;}
            QPushButton {background:#303a34;color:#eef5f0;border:1px solid #47594d;
                         border-radius:7px;font-size:18px;padding:3px;}
            QPushButton:hover {background:#405b49;}
            QLineEdit {background:#202822;color:white;border:1px solid #618b70;
                       border-radius:7px;font-size:22px;padding:4px;}
            QComboBox {background:#303a34;color:white;padding:4px;font-size:14px;}
        """)
        container = QVBoxLayout(self)
        container.setContentsMargins(16, 12, 16, 12)
        self.lock_scroll = QScrollArea(self)
        self.lock_scroll.setFrameShape(QFrame.NoFrame)
        self.lock_scroll.setWidgetResizable(True)
        self.lock_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lock_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lock_scroll.setStyleSheet('QScrollArea{border:0;background:transparent;}')
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addStretch()
        self.card = QFrame()
        self.card.setObjectName('lockCard')
        self.card.setMaximumWidth(740)
        self.card.setMinimumWidth(280)
        self.card_row = QBoxLayout(QBoxLayout.LeftToRight, self.card)
        self.card_row.setContentsMargins(24, 20, 24, 20)
        self.card_row.setSpacing(24)
        self.identity = QWidget()
        identity_layout = QVBoxLayout(self.identity)
        identity_layout.setContentsMargins(0, 0, 0, 0)
        identity_layout.setSpacing(8)
        identity_layout.addStretch()
        self._lock_logo = QLabel()
        self._lock_logo.setFixedSize(72, 72)
        self._lock_logo.setAlignment(Qt.AlignCenter)
        self._lock_logo_original = QPixmap(os.path.join(os.path.dirname(__file__), '..', 'assets', 'login.jpg'))
        identity_layout.addWidget(self._lock_logo, 0, Qt.AlignHCenter)
        title = QLabel('SORTWARE')
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet('font-size:24px;font-weight:700;color:#7bc79a;')
        identity_layout.addWidget(title)
        self.lock_subtitle = QLabel('Gesperrt · Mit PIN entsperren')
        self.lock_subtitle.setAlignment(Qt.AlignCenter)
        identity_layout.addWidget(self.lock_subtitle)
        self.users = QComboBox()
        self.users.addItem(session.name, session.login)
        self.users.setAccessibleName('Angemeldeter Benutzer auswählen')
        self.users.setMinimumHeight(36)
        identity_layout.addWidget(self.users)
        identity_layout.addStretch()
        self.card_row.addWidget(self.identity, 1)
        keypad = QWidget()
        v = QVBoxLayout(keypad)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        self.pin = QLineEdit()
        self.pin.setEchoMode(QLineEdit.Password)
        self.pin.setMaxLength(10)
        self.pin.setPlaceholderText('PIN')
        self.pin.setAlignment(Qt.AlignCenter)
        self.pin.setFixedHeight(42)
        self.pin.setAccessibleName('Sicherheits-PIN')
        self.pin.returnPressed.connect(self._entsperren)
        v.addWidget(self.pin)
        grid = QWidget()
        gl = QGridLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        self.pin_buttons = []
        from ui.shell import svg_icon
        for i, label in enumerate(('1','2','3','4','5','6','7','8','9','←','0','✓')):
            button = QPushButton('' if label in ('←','✓') else label)
            button.setMinimumWidth(54)
            button.setFixedHeight(46)
            if label == '←':
                button.setIcon(svg_icon('<path d="M9 14L4 9l5-5M4 9h11a5 5 0 0 1 0 10h-2"/>', '#eeeeee', 22))
            elif label == '✓':
                button.setIcon(svg_icon('<path d="M5 12l5 5L20 7"/>', '#7adcaa', 22))
            button.setIconSize(QSize(22, 22))
            button.setAccessibleName('PIN löschen' if label == '←' else 'Entsperren' if label == '✓' else f'Ziffer {label}')
            button.clicked.connect(lambda _=False, digit=label: self._taste(digit))
            gl.addWidget(button, i // 3, i % 3)
            self.pin_buttons.append(button)
        v.addWidget(grid)
        self.message = QLabel('')
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(18)
        self.message.setStyleSheet('color:#ef9e85;font-size:12px;')
        v.addWidget(self.message)
        self.b_logout = QPushButton('Zur Anmeldung / Abmelden')
        self.b_logout.setFixedHeight(34)
        self.b_logout.setStyleSheet('font-size:13px;')
        self.b_logout.clicked.connect(self._logout)
        v.addWidget(self.b_logout)
        self.card_row.addWidget(keypad, 1)
        content_layout.addWidget(self.card, 0, Qt.AlignHCenter)
        content_layout.addStretch()
        self.lock_scroll.setWidget(content)
        container.addWidget(self.lock_scroll)
        self._logo_aktualisieren()
        self.pin.setFocus()

    def _logo_aktualisieren(self):
        if not hasattr(self, 'card_row'):
            return
        portrait = self.width() < 650
        self.card_row.setDirection(QBoxLayout.TopToBottom if portrait else QBoxLayout.LeftToRight)
        self._lock_logo.setVisible(not portrait or self.height() >= 680)
        self.lock_subtitle.setVisible(not portrait or self.height() >= 620)
        if not self._lock_logo_original.isNull():
            self._lock_logo.setPixmap(self._lock_logo_original.scaled(
                72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._logo_aktualisieren()

    def aktiviere_tastatureingabe(self):
        """PIN-Tasten ab sofort unabhängig vom Fokus innerhalb von Sortware.

        Der Filter gilt nur für Ereignisse dieser Qt-Anwendung und ist nur
        während der Sperre aktiv. Andere Programme erhalten ihre Tasten normal.
        """
        if not self._tastatur_filter_aktiv:
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
                self._tastatur_filter_aktiv = True
        self.pin.setFocus(Qt.OtherFocusReason)

    def beende_tastatureingabe(self):
        """Ereignisfilter nach dem Entsperren/Abmelden zuverlässig entfernen."""
        if self._tastatur_filter_aktiv:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._tastatur_filter_aktiv = False

    def paintEvent(self, event):
        # Nicht nur abdunkeln: Hintergrund der Anwendung vollständig abdecken.
        # Ein echter deckender Anstrich verhindert durchscheinende Tabellen,
        # Ribbon-Elemente oder Belege unter dem Sperrbildschirm.
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._hintergrundfarbe)
        painter.end()

    def _taste(self, taste):
        if taste == "←":
            self.pin.backspace()
        elif taste == "✓":
            self._entsperren()
        elif len(self.pin.text()) < 10:
            self.pin.insert(taste)

    def _entsperren(self):
        if time.monotonic() < self._bis:
            self.message.setText("Zu viele Fehlversuche. Bitte später erneut versuchen.")
            return
        candidate = self.pin.text()
        self.pin.clear()
        if pin_pruefen(self.session.login, candidate):
            self._erlaubt = True
            self.beende_tastatureingabe()
            self.entsperrt.emit(False)
            return
        self._fehler += 1
        if self._fehler % 5 == 0:
            self._bis = time.monotonic() + min(300, 30 * (self._fehler // 5))
            QTimer.singleShot(31000, lambda: self.message.setText("PIN erneut eingeben."))
        self.message.setText("Ungültige PIN." if self._bis <= time.monotonic()
                             else "Zu viele Fehlversuche – vorübergehend gesperrt.")

    def _logout(self):
        self.abmelden = True
        self._erlaubt = True
        self.beende_tastatureingabe()
        self.entsperrt.emit(True)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
            self._logo_aktualisieren()
        if self._tastatur_filter_aktiv:
            # Die App kann Fokus auf Buttons/ComboBoxen haben; dennoch jede
            # PIN-Eingabe an das verdeckte PIN-Feld weiterleiten.
            if event.type() == QEvent.KeyPress:
                key = event.key()
                modifiers = event.modifiers()
                # F11 bleibt auch während der Sperre nutzbar. Die Sperre
                # bleibt eine deckende Fläche im gleichen Hauptfenster.
                if key == Qt.Key_F11:
                    parent = self.parentWidget()
                    if parent is not None and hasattr(parent, '_vollbild_umschalten'):
                        parent._vollbild_umschalten()
                        self.setGeometry(parent.rect())
                        self.raise_()
                    event.accept()
                    return True
                # Keine System-/Anwendungs-Shortcuts als PIN missverstehen.
                if not modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
                    if key in (Qt.Key_Return, Qt.Key_Enter):
                        self._entsperren()
                    elif key == Qt.Key_Backspace:
                        self._taste("←")
                    else:
                        digit = event.text()
                        if not (len(digit) == 1 and "0" <= digit <= "9"):
                            # Auch Ziffernblock-Events ohne Unicode-Text.
                            if not digit and Qt.Key_0 <= key <= Qt.Key_9:
                                digit = str(int(key) - int(Qt.Key_0))
                        if len(digit) == 1 and "0" <= digit <= "9":
                            self._taste(digit)
                # Andere Tasten nicht an die gesperrte Oberfläche durchlassen.
                event.accept()
                return True
            if event.type() in (QEvent.KeyRelease, QEvent.ShortcutOverride):
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def reject(self):
        # Escape, Alt+F4, Klick auf X dürfen keine Entsperrung bewirken.
        return

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11:
            parent = self.parentWidget()
            if parent is not None and hasattr(parent, '_vollbild_umschalten'):
                parent._vollbild_umschalten()
                self.setGeometry(parent.rect())
                self.raise_()
            event.accept()
            return
        if event.key() == Qt.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if not self._erlaubt:
            event.ignore()
        else:
            event.accept()


def pin_vorbereiten(session, parent):
    if session is None or session.quelle != "lokal":
        QMessageBox.warning(parent, "Anwendung sperren",
                            "Der Touch-PIN-Sperrbildschirm benötigt ein lokales Benutzerkonto.")
        return False
    if pin_vorhanden(session.login):
        return True
    password, ok = QInputDialog.getText(parent, "PIN einrichten",
        "Zur Einrichtung das aktuelle Benutzerpasswort bestätigen:",
        QLineEdit.Password)
    if not ok:
        return False
    pin, ok = QInputDialog.getText(parent, "PIN einrichten",
        "Neue PIN (4–10 Ziffern):", QLineEdit.Password)
    if not ok:
        return False
    confirm, ok = QInputDialog.getText(parent, "PIN bestätigen",
        "PIN wiederholen:", QLineEdit.Password)
    if not ok:
        return False
    if pin != confirm:
        QMessageBox.warning(parent, "PIN", "Die beiden Eingaben stimmen nicht überein.")
        return False
    try:
        pin_einrichten(session.login, pin, password)
    except ValueError as exc:
        QMessageBox.warning(parent, "PIN", str(exc))
        return False
    return True
