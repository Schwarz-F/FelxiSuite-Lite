from __future__ import annotations

import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer


def _asset_path(name: str) -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", name)


def placeholder_pixmap(width: int, height: int, asset: str = "placeholder_image.svg") -> QPixmap:
    # SVG explizit rendern, statt von einem optionalen Qt-Bildplugin
    # für QPixmap(path) abhängig zu sein (auch in PyInstaller-Builds).
    width, height = max(1, int(width)), max(1, int(height))
    renderer = QSvgRenderer(_asset_path(asset))
    if not renderer.isValid():
        return QPixmap()
    # HiDPI, damit das SVG auf 125/150/200-%-Displays scharf bleibt.
    from PySide6.QtWidgets import QApplication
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


def set_placeholder(label, asset: str = "placeholder_image.svg") -> bool:
    pm = placeholder_pixmap(label.width(), label.height(), asset)
    if pm.isNull():
        label.setPixmap(QPixmap())
        return False
    label.setText("")
    label.setPixmap(pm)
    return True
