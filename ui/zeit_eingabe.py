"""Uhrzeiten mit vier Ziffern eingeben; gespeichert wird HH:mm."""
from PySide6.QtCore import Qt, QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator, QKeySequence
from PySide6.QtWidgets import QLineEdit, QApplication


def normalisiere_uhrzeit(text):
    text = str(text or "").strip()
    if text.isdigit() and len(text) == 4:
        return text[:2] + ":" + text[2:]
    return text


class ZeitEingabe(QLineEdit):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setPlaceholderText("HHMM · z. B. 0930")
        self.setMaxLength(5)
        self.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"(?:[01][0-9]|2[0-3]):?[0-5][0-9]"), self))
        self.textEdited.connect(self._formatieren)
        self.setText(text)

    def setText(self, text):
        super().setText(normalisiere_uhrzeit(text))

    def _formatieren(self, text):
        if text.isdigit() and len(text) in (2, 3, 4):
            cursor = self.cursorPosition()
            super().setText(text[:2] + ":" + text[2:])
            self.setCursorPosition(cursor + (1 if cursor >= 2 else 0))

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Paste):
            self.insert(normalisiere_uhrzeit(QApplication.clipboard().text()))
            return
        if event.key() == Qt.Key_Backspace and not self.hasSelectedText() and self.cursorPosition() == 3 and self.text()[2:3] == ":":
            super().setText(self.text()[:1] + self.text()[3:])
            self.setCursorPosition(1)
            return
        super().keyPressEvent(event)
