"""Mausrad darf Auswahl von Drop-downs nicht unbeabsichtigt verstellen.

Eine einzige QApplication-Filterinstanz gilt auch fuer dynamisch erstellte
Formulare (Dokumentendesigner, Kunden, Lager, Einstellungen, Dialoge).
"""
from PySide6.QtCore import QObject, QEvent
from PySide6.QtWidgets import QApplication, QComboBox


class ComboWheelGuard(QObject):
    def eventFilter(self, watched, event):
        if event.type() != QEvent.Wheel:
            return False
        # Geschlossene Combos ändern bei einem Scrollen nicht den Wert.
        # Die offene Liste muss dagegen normal mit dem Rad scrollen.
        candidate = watched
        while candidate is not None:
            if isinstance(candidate, QComboBox):
                view = candidate.view()
                if view.isVisible() and (watched is view or view.isAncestorOf(watched)):
                    return False
                event.accept()
                return True
            candidate = candidate.parent() if hasattr(candidate, 'parent') else None
        return False


def installiere_combo_wheel_guard(app=None):
    app = app or QApplication.instance()
    if app is None:
        return None
    guard = getattr(app, '_sortware_combo_wheel_guard', None)
    if guard is None:
        guard = ComboWheelGuard(app)
        app.installEventFilter(guard)
        app._sortware_combo_wheel_guard = guard
    return guard
