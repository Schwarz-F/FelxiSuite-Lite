"""Gebündelte Qt-Modelländerungen für die Dokumentenübersicht.

Auch von der Oberfläche und den GUI-Regressionstests nutzbar. Die Qt-Signale
werden bei Ausnahmen wiederhergestellt; kein impliziter DB-/Belegzugriff.
"""
from contextlib import contextmanager
from PySide6.QtCore import QSignalBlocker


@contextmanager
def baum_gebuendelt(tree, *, reset=False):
    """Während eines vollständigen Neuaufbaus teure Zwischenlayouts vermeiden.

    Qt-Signale werden am Ende sicher wieder freigegeben – auch bei Fehlern.
    """
    vorher = tree.updatesEnabled()
    sortierung_vorher = tree.isSortingEnabled()
    blocker = QSignalBlocker(tree)
    gestartet = False
    try:
        tree.setUpdatesEnabled(False)
        if reset and hasattr(tree, "begin_full_refresh"):
            tree.begin_full_refresh()
            gestartet = True
        # Eine Exception beim Erzeugen eines Knotens darf die Sortierung
        # nicht dauerhaft abgeschaltet lassen. Das Sortieren geschieht
        # bewusst nur einmal nach dem gesamten Baumaufbau.
        tree.setSortingEnabled(False)
        yield
    finally:
        try:
            tree.setSortingEnabled(sortierung_vorher)
            if not reset and sortierung_vorher and hasattr(tree, "resort_if_needed"):
                tree.resort_if_needed()
        finally:
            try:
                if gestartet and hasattr(tree, "end_full_refresh"):
                    tree.end_full_refresh()
            finally:
                tree.setUpdatesEnabled(vorher)
                del blocker

