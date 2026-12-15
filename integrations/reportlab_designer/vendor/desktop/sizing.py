"""Fenstergrößen an die Arbeitsfläche anpassen.

Entspricht ``ui.sizing.fit_to_screen()`` der Designrichtlinie: nie blind
``resize()``, sondern die verfügbare Bildschirmfläche gewinnt immer.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget


def arbeitsfläche(widget: QWidget) -> QRect:
    """Verfügbare Geometrie des Bildschirms, auf dem das Fenster liegt."""
    screen = None
    try:
        screen = widget.screen()
    except Exception:  # noqa: BLE001 – noch nicht verbundenes Widget
        screen = None
    screen = screen or QGuiApplication.primaryScreen()
    return screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)


def fit_to_screen(widget: QWidget, w: int, h: int, min_w: int = 0,
                  min_h: int = 0) -> None:
    """``widget`` auf ``w × h`` setzen, auf den Bildschirm begrenzen und
    zentrieren – Mindestgrößen werden nur gesetzt, wenn sie hineinpassen."""
    avail = arbeitsfläche(widget)
    width = int(min(w, avail.width()))
    height = int(min(h, avail.height()))
    if min_w:
        width = max(width, min(int(min_w), avail.width()))
    if min_h:
        height = max(height, min(int(min_h), avail.height()))
    widget.resize(width, height)
    widget.move(avail.center() - QPoint(width // 2, height // 2))
