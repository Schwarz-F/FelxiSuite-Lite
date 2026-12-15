"""Bild-Feld in Dokumentformularen: Datei-Upload mit Inline-Vorschau.

Speichert ein validiertes/auf 1400 Pixel skaliertes PNG als data-URI im
Beleg-Snapshot. Keine absoluten Nutzer-Dateipfade in Vorlagen speichern.
"""
from __future__ import annotations
import base64
from PySide6.QtCore import Qt, Signal, QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton, QFileDialog, QMessageBox


class BildFeld(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = ''
        self._preview_size = (120, 50)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.preview = QLabel('Kein Bild')
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumWidth(90)
        self.preview.setFixedHeight(54)
        self.preview.setStyleSheet('QLabel {border:1px solid #444; border-radius:5px;}')
        row.addWidget(self.preview, 1)
        self.waehlen = QPushButton('Bild wählen …')
        self.waehlen.clicked.connect(self._waehlen)
        row.addWidget(self.waehlen)
        self.entfernen = QPushButton('Entfernen')
        self.entfernen.clicked.connect(lambda: self.setText(''))
        row.addWidget(self.entfernen)

    def text(self):
        return self._value

    def setText(self, value):
        value = str(value or '')
        if value and not value.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,')):
            return
        if len(value) > 8_000_000:
            return
        self._value = value
        pix = QPixmap()
        if value:
            try:
                pix.loadFromData(base64.b64decode(value.split(',', 1)[1], validate=True))
            except (ValueError, IndexError):
                pix = QPixmap()
        if pix.isNull():
            self.preview.setPixmap(QPixmap())
            self.preview.setText('Kein Bild')
        else:
            self.preview.setText('')
            self.preview.setPixmap(pix.scaled(*self._preview_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.changed.emit()

    def setPreviewSize(self, width, height):
        self._preview_size = (width, height)
        self.preview.setFixedHeight(height + 6)
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self):
            self.setText(self._value)

    def _waehlen(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Bild für Dokument wählen', '',
                                              'Bilder (*.png *.jpg *.jpeg)')
        if not path:
            return
        try:
            from pathlib import Path
            source = Path(path)
            if source.stat().st_size > 5_000_000:
                raise ValueError('Das ausgewählte Bild ist größer als 5 MB.')
            reader = QImageReader(str(source))
            if reader.format().data().lower() not in (b'png', b'jpeg', b'jpg'):
                raise ValueError('Nur PNG und JPEG sind erlaubt.')
            size = reader.size()
            if not size.isValid() or size.width() * size.height() > 25_000_000:
                raise ValueError('Das Bild besitzt zu viele Pixel.')
            image = reader.read()
            if image.isNull():
                raise ValueError('Bilddatei konnte nicht gelesen werden.')
            scaled = image.scaled(1400, 1400, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            if not scaled.save(buffer, 'PNG'):
                raise ValueError('Bild konnte nicht verarbeitet werden.')
            encoded = 'data:image/png;base64,' + base64.b64encode(bytes(buffer.data())).decode('ascii')
            if len(encoded) > 8_000_000:
                raise ValueError('Bild zu groß.')
            self.setText(encoded)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Bild importieren', str(exc))
