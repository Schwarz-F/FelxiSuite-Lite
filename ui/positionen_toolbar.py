"""Einheitliche Werkzeugleisten-Schaltflächen für Positionseditoren."""
from PySide6.QtWidgets import QPushButton


def positionen_werkzeug(layout, text, tooltip, slot, cls="secondary"):
    """Fügt einen kompakten Positions-Button zum Qt-Layout hinzu."""
    button = QPushButton(text)
    if cls:
        button.setProperty("class", cls)
    button.setFixedWidth(40)
    button.setMinimumHeight(28)
    button.setToolTip(tooltip)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return button
