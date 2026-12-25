"""Bildvorschau mit platzneutralen Bearbeitungsaktionen."""
from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QWidget, QGridLayout, QHBoxLayout, QToolButton

from ui.shell import svg_icon


class BildAktionen(QWidget):
    def __init__(self, bild, waehlen, entfernen, *, titel="Bild"):
        super().__init__()
        self.setFixedSize(bild.size())
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(titel)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(bild, 0, 0)

        self.aktionen = QWidget(self)
        self.aktionen.setStyleSheet(
            "QToolButton {background:palette(button); border:1px solid palette(mid); border-radius:4px; padding:2px;}"
            "QToolButton:hover, QToolButton:focus {background:palette(alternate-base); border-color:palette(link);}"
        )
        row = QHBoxLayout(self.aktionen)
        row.setProperty("responsiveFixedRow", True)
        row.setContentsMargins(0, 0, 3, 3)
        row.setSpacing(3)
        self.stift = self._button(row, f"{titel} auswählen …",
                                  '<path d="M12 20h9M16 4l4 4-11 11-5 1 1-5Z"/>', waehlen)
        self.kreuz = self._button(row, f"{titel} entfernen",
                                  '<path d="m6 6 12 12M18 6 6 18"/>', entfernen)
        layout.addWidget(self.aktionen, 0, 0, Qt.AlignRight | Qt.AlignBottom)
        self.aktionen.hide()

    def _button(self, row, name, path, action):
        button = QToolButton(self.aktionen)
        button.setProperty("bildAktionPfad", path)
        self._icon_aktualisieren(button)
        button.setFixedSize(24, 24)
        button.setFocusPolicy(Qt.TabFocus)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.clicked.connect(action)
        button.installEventFilter(self)
        row.addWidget(button)
        return button

    @staticmethod
    def _icon_aktualisieren(button):
        app = QApplication.instance()
        palette = app.palette() if app is not None else button.palette()
        button.setIcon(svg_icon(button.property("bildAktionPfad"), palette.color(QPalette.ButtonText).name(), 15))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.PaletteChange, QEvent.ApplicationPaletteChange):
            for name in ("stift", "kreuz"):
                button = getattr(self, name, None)
                if button is not None:
                    self._icon_aktualisieren(button)

    def enterEvent(self, event):
        self.aktionen.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._ausblenden()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self.aktionen.show()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        QTimer.singleShot(0, self._ausblenden)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.FocusOut:
            QTimer.singleShot(0, self._ausblenden)
        return super().eventFilter(obj, event)

    def _ausblenden(self):
        if not self.underMouse() and not any(w.hasFocus() for w in (self, self.stift, self.kreuz)):
            self.aktionen.hide()
