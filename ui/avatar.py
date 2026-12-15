"""Gemeinsames Benutzer-Avatar für Sidebar und Ribbon."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap


def initials(name):
    """Initialen für den Avatar-Badge ('Fabian K.' -> 'FK')."""
    parts = [p for p in (name or "").replace(",", " ").split() if p]
    if not parts:
        return "--"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def avatar_icon(name):
    """Identische HiDPI-fähige Avatar-Zeichnung für beide Ansichten."""
    pm = QPixmap(56, 56)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#3a3a3a"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, 52, 52)
    painter.setPen(QColor("#d4d4d4"))
    font = QFont()
    font.setPixelSize(22)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pm.rect(), Qt.AlignCenter, initials(name))
    painter.end()
    return QIcon(pm)
