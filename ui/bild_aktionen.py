"""Bildvorschau mit platzneutralen Bearbeitungsaktionen."""
from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtWidgets import QWidget, QGridLayout, QHBoxLayout, QToolButton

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
            "QToolButton {background:#29292a; border:1px solid #555; border-radius:4px; padding:2px;}"
            "QToolButton:hover, QToolButton:focus {background:#454545;}"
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
        button.setIcon(svg_icon(path, "#eeeeee", 15))
        button.setFixedSize(24, 24)
        button.setFocusPolicy(Qt.TabFocus)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.clicked.connect(action)
        button.installEventFilter(self)
        row.addWidget(button)
        return button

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
