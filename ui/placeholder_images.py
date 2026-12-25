from __future__ import annotations

import os
import re
from functools import lru_cache
from PySide6.QtCore import QByteArray, QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QColor, QPalette, QPixmap, QPainter
from PySide6.QtWidgets import QApplication
from PySide6.QtSvg import QSvgRenderer


def _asset_path(name: str) -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", name)


# Umfärbung ist ausschließlich für unsere drei mitgelieferten SVGs erlaubt.
_MITGELIEFERT = {"placeholder_image.svg", "kunden_placeholder.svg", "person_placeholder.svg"}


@lru_cache(maxsize=3)
def _datei(name):
    with open(_asset_path(name), "rb") as f:
        return f.read()


def _themen_svg(asset):
    app = QApplication.instance()
    palette = app.palette() if app is not None else QPalette()
    base, window = palette.color(QPalette.Base), palette.color(QPalette.Window)
    accent, text = palette.color(QPalette.Link), palette.color(QPalette.Text)

    def mix(a, b, anteil):
        return QColor(*(round(x + (y - x) * anteil) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))

    gruppen = (
        (("#2d3032",), base),
        (("#242729",), mix(base, window, .65)),
        (("#464d50", "#515a59"), mix(base, text, .28)),
        (("#353b3c", "#313e38"), mix(base, accent, .18)),
        (("#4a5e56", "#52655f", "#64706e"), mix(base, accent, .48)),
        (("#657d74", "#677f73", "#667c72"), mix(base, accent, .65)),
        (("#899f93",), mix(accent, text, .42)),
    )
    ersatz = {hexwert.encode("ascii"): neu.name().encode("ascii")
              for alt, neu in gruppen for hexwert in alt}
    return QByteArray(re.sub(rb"#[0-9a-f]{6}", lambda m: ersatz.get(m[0], m[0]), _datei(asset)))


def placeholder_pixmap(width: int, height: int, asset: str = "placeholder_image.svg") -> QPixmap:
    # SVG explizit rendern, statt von einem optionalen Qt-Bildplugin
    # für QPixmap(path) abhängig zu sein (auch in PyInstaller-Builds).
    width, height = max(1, int(width)), max(1, int(height))
    try:
        renderer = QSvgRenderer(_themen_svg(asset) if asset in _MITGELIEFERT else _asset_path(asset))
    except OSError:
        return QPixmap()
    if not renderer.isValid():
        return QPixmap()
    # HiDPI, damit das SVG auf 125/150/200-%-Displays scharf bleibt.
    app = QApplication.instance()
    dpr = app.devicePixelRatio() if app is not None else 1.0
    pm = QPixmap(round(width * dpr), round(height * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    from PySide6.QtCore import QRectF
    ratio = renderer.defaultSize().width() / max(1, renderer.defaultSize().height())
    out_width = min(width, height * ratio)
    out_height = out_width / max(.001, ratio)
    painter.translate((width - out_width) / 2, (height - out_height) / 2)
    renderer.render(painter, QRectF(0, 0, out_width, out_height))
    painter.end()
    return pm


class _PlatzhalterAnpassung(QObject):
    def __init__(self, label):
        super().__init__(label)
        self.label = label
        self.asset = ""
        self.key = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._aktualisieren)
        label.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.PaletteChange, QEvent.ApplicationPaletteChange,
                            QEvent.Resize, QEvent.Show):
            self.timer.start(0)
        return False

    def _aktualisieren(self):
        # Ein echtes Bild ist am neuen Pixmap-Schlüssel zu erkennen.
        # Bei einem Wechsel des Themes weder seine Anzeige noch Quelle anfassen.
        if self.key is not None and self.label.pixmap().cacheKey() == self.key:
            self.anzeigen(self.asset)

    def anzeigen(self, asset):
        self.asset = asset
        pm = placeholder_pixmap(self.label.width(), self.label.height(), asset)
        if not pm.isNull():
            self.label.setText("")
        self.label.setPixmap(pm)
        self.key = pm.cacheKey() if not pm.isNull() else None
        return not pm.isNull()


def set_placeholder(label, asset: str = "placeholder_image.svg") -> bool:
    controller = getattr(label, "_platzhalter_anpassung", None)
    if controller is None:
        controller = label._platzhalter_anpassung = _PlatzhalterAnpassung(label)
    return controller.anzeigen(asset)
