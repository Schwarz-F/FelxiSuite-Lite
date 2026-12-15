"""Gebündelter Neuaufbau bestehender QTreeWidget-Stammdatenlisten.

Nur die Darstellung wird ersetzt; Datenmodelle, Editoren, Kontextmenüs,
Spalteneinstellungen und die öffentlichen QTreeWidget-Schnittstellen bleiben.
"""

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import QTreeWidget


def ersetze_baumzeilen(tree, eintraege, *, auswahl=None, auswahl_spalte=0,
                      auswahl_rolle=Qt.DisplayRole):
    """Alle Zeilen in einem Qt-Update ersetzen und ggf. einen Eintrag wählen.

    ``auswahl`` ist ein vorhandener Schlüssel oder ``None``. Bei leerem oder
    ausgefiltertem Schlüssel bleibt die Liste unselektiert. Die Reihenfolge
    des Nutzers, versteckte Spalten und die aktuelle Sortierung bleiben erhalten.
    Auswahl-Signale werden beim Umbau unterdrückt, damit keine Detail-Dialoge
    auf halbfertige Tabellen reagieren.
    """
    if not isinstance(tree, QTreeWidget):
        raise TypeError('QTreeWidget erwartet')

    items = list(eintraege)
    sortierung = tree.isSortingEnabled()
    spalte = tree.sortColumn()
    richtung = tree.header().sortIndicatorOrder()
    updates = tree.updatesEnabled()
    gefunden = False
    with QSignalBlocker(tree):
        tree.setUpdatesEnabled(False)
        try:
            if sortierung:
                tree.setSortingEnabled(False)
            tree.clear()
            if items:
                tree.addTopLevelItems(items)
            if sortierung:
                tree.setSortingEnabled(True)
                if spalte >= 0:
                    tree.sortItems(spalte, richtung)
            if auswahl is not None:
                # Die neu erzeugten Item-Objekte sind auch nach Qt-Sortierung
                # weiterhin dieselben Python-Wrapper; kein linearer Suchlauf
                # durch die GUI-Struktur ist nötig.
                ziel = next((item for item in items
                             if item.data(auswahl_spalte, auswahl_rolle) == auswahl), None)
                if ziel is not None:
                    tree.setCurrentItem(ziel)
                    gefunden = True
        finally:
            if tree.isSortingEnabled() != sortierung:
                tree.setSortingEnabled(sortierung)
            tree.setUpdatesEnabled(updates)
    return gefunden
