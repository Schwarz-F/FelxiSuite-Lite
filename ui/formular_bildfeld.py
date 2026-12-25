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

    def __init__(self, parent=None, *, hover_aktionen=False):
        super().__init__(parent)
        self._value = ''
        self._preview_size = (120, 50)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.preview = QLabel('Kein Bild')
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumWidth(90)
        self.preview.setFixedHeight(54)
        self.preview.setStyleSheet('QLabel {border:1px solid palette(mid); border-radius:5px; background:palette(base);}')
        row.addWidget(self.preview, 1)
        self.bild_aktionen = None
        if hover_aktionen:
            from ui.bild_aktionen import BildAktionen
            from ui.placeholder_images import set_placeholder
            row.removeWidget(self.preview)
            self._preview_size = (90, 90)
            self.preview.setFixedSize(96, 96)
            set_placeholder(self.preview)
            self.bild_aktionen = BildAktionen(self.preview, self._waehlen, lambda: self.setText(''),
                                               titel='Hotelfoto')
            self.waehlen, self.entfernen = self.bild_aktionen.stift, self.bild_aktionen.kreuz
            self.entfernen.setEnabled(False)
            row.addWidget(self.bild_aktionen)
            row.addStretch(1)
            return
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
            if self.bild_aktionen is not None:
                from ui.placeholder_images import set_placeholder
                set_placeholder(self.preview)
        else:
            self.preview.setText('')
            self.preview.setPixmap(pix.scaled(*self._preview_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if self.bild_aktionen is not None:
            self.entfernen.setEnabled(bool(value))
        self.changed.emit()

    def setPreviewSize(self, width, height):
        self._preview_size = (width, height)
        if self.bild_aktionen is not None:
            self.preview.setFixedSize(width + 6, height + 6)
            self.bild_aktionen.setFixedSize(self.preview.size())
        else:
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
