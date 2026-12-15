"""Gemeinsamer Listen-Refresh für Bondruck-Tab und Bon-Designer."""

from PySide6.QtCore import QSignalBlocker


def designer_liste_aktualisieren(liste, elemente, beschriften):
    """Eine ganze Liste gebündelt aktualisieren, ohne Auswahl-Signale.

    QSignalBlocker stellt auch bei Fehlern den ursprünglichen Zustand der
    Signal-Sperre wieder her (anders als blockSignals(True/False)).
    """
    with QSignalBlocker(liste):
        liste.clear()
        liste.addItems([beschriften(element) for element in elemente])
