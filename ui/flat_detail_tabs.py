"""Ruhige, rahmenlose Registerleisten für eingebettete Stammdatenformulare.

Qt zeichnet unter Windows unabhängig vom QSS manchmal zusätzlich eine
Basislinie. Sie wird nur bei Detail-/Editorleisten abgeschaltet, nicht im
Haupt-Ribbon. Der grüne Unterstrich des aktiven Registers bleibt bestehen.
"""
from PySide6.QtWidgets import QTabBar, QTabWidget


def ohne_register_trennlinie(widget):
    """Qt-Basislinie entfernen, vorhandenen Theme-Stil beibehalten."""
    if isinstance(widget, QTabWidget):
        widget.setDocumentMode(True)
        widget.tabBar().setDrawBase(False)
        # Die globale Theme-Regel allein unterdrückt die untere Qt-Pane-
        # Kante je nach Plattform/Style nicht zuverlässig.
        widget.setStyleSheet(widget.styleSheet() +
            "\nQTabWidget::pane { border: 0px; background: transparent; }\n"
            "QTabBar::base { border: 0px; background: transparent; }\n")
    elif isinstance(widget, QTabBar):
        widget.setDocumentMode(True)
        widget.setDrawBase(False)
        widget.setStyleSheet(widget.styleSheet() +
            "\nQTabBar { border: 0px; background: transparent; }\n"
            "QTabBar::base { border: 0px; background: transparent; }\n")
    else:
        raise TypeError(type(widget))
    return widget
