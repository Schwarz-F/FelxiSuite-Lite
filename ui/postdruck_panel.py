"""Import and preview of purchased Deutsche Post postage, never synthesizes postage."""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                               QFileDialog, QSpinBox, QCheckBox, QScrollArea)
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import Qt, Signal
from bon.postdruck import post_bild, post_druckdaten


class PostdruckPanel(QWidget):
    aktualisiert = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self._image = None
        self._path = ''
        layout = QVBoxLayout(self)
        info = QLabel('Gekaufte INTERNETMARKE als PDF oder Bild auswählen:')
        info.setWordWrap(True)
        layout.addWidget(info)
        row = QHBoxLayout()
        button = QPushButton('Post-PDF / Bild auswählen …')
        button.clicked.connect(self.auswaehlen)
        row.addWidget(button)
        row.addWidget(QLabel('PDF-Seite:'))
        self.seite = QSpinBox(); self.seite.setRange(1, 999)
        row.addWidget(self.seite)
        layout.addLayout(row)
        self.drehen = QCheckBox('Längs zur Papierrolle drehen'); self.drehen.setChecked(True)
        self.crop = QCheckBox('Weiße Außenränder entfernen'); self.crop.setChecked(True)
        self.scale = QCheckBox('Auf Papierbreite verkleinern')
        self.scale.setToolTip('Kann die Lesbarkeit der Frankierung beeinträchtigen.')
        for w in (self.drehen, self.crop, self.scale):
            layout.addWidget(w)
        self.status = QLabel('Noch keine Datei ausgewählt.'); self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)
        area = QScrollArea(); area.setWidgetResizable(True)
        self.preview_area = area
        self.bild = QLabel(); self.bild.setAlignment(Qt.AlignCenter)
        area.setWidget(self.bild); layout.addWidget(area, 1)
        self.seite.valueChanged.connect(self.aktualisieren)
        self.drehen.toggled.connect(self.aktualisieren)
        self.crop.toggled.connect(self.aktualisieren)
        self.scale.toggled.connect(lambda _checked: self.aktualisiert.emit())

    def auswaehlen(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Gekaufte Post-Frankierung öffnen', '',
                                            'Post-Dateien (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp)')
        if path:
            self._path = path
            self.seite.blockSignals(True); self.seite.setValue(1); self.seite.blockSignals(False)
            self.aktualisieren()

    def aktualisieren(self, *_):
        self._image = None
        self.bild.clear()
        if not self._path:
            self.aktualisiert.emit()
            return
        try:
            img = post_bild(self._path, self.seite.value(), self.drehen.isChecked(), self.crop.isChecked())
            self._image = img
            raw = img.convert('RGB').tobytes()
            qi = QImage(raw, img.width, img.height, img.width * 3, QImage.Format_RGB888).copy()
            self.bild.setPixmap(QPixmap.fromImage(qi).scaled(420, 600, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.status.setText(f'{self._path}\nMotiv: {img.width / 8:.1f} × {img.height / 8:.1f} mm bei 203 dpi.')
        except Exception as exc:
            self.status.setText(str(exc))
        finally:
            self.aktualisiert.emit()

    def druckdaten(self):
        if self._image is None:
            raise ValueError('Bitte zuerst eine gültige Post-Datei auswählen.')
        from bon.metrics import druck_config
        from bon.builder import _drucker_sprache
        cfg = druck_config()
        return post_druckdaten(self._image, _drucker_sprache(), cfg['width_dots'], cfg['left'], self.scale.isChecked())
