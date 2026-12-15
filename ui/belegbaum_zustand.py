"""Ansichtszustand eines modellbasierten Belegbaums über Vollrefresh erhalten.

Ein Wechsel des QAbstractItemModel-Reset invalidiert QModelIndex und Knoten.
Deshalb werden nur stabile Beleg-/Mahnstufen-/Gruppenschlüssel gespeichert.
Der oberste sichtbare Eintrag dient als Scrollanker statt einer bloßen Zeilennummer.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt

from ui.belegbaum_auswahl import auswahl_sichern, ausklappschluessel, zeilenschluessel


@dataclass(frozen=True)
class BaumAnsichtszustand:
    ausgewaehlt: frozenset
    aktuell: tuple | None
    ausgeklappt: frozenset
    sichtanker: tuple | None
    scroll_vertikal: int
    scroll_horizontal: int


def _durchlaufen(tree):
    """Iterativ traversieren, auch bei tief verschachtelten Altbelegen."""
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount() - 1, -1, -1)]
    while stack:
        node = stack.pop()
        yield node
        for i in range(node.childCount() - 1, -1, -1):
            stack.append(node.child(i))


def zustand_sichern(tree, *, user_role=Qt.UserRole):
    ausgewaehlt, aktuell = auswahl_sichern(tree, user_role)
    ausgeklappt = frozenset(
        key for node in _durchlaufen(tree) if tree.is_item_expanded(node)
        if (key := ausklappschluessel(node, user_role)) is not None
    )
    anchor = None
    if tree.isVisible():
        item = tree.itemAt(QPoint(2, 2))
        if item is not None:
            anchor = zeilenschluessel(item, user_role)
    return BaumAnsichtszustand(
        frozenset(ausgewaehlt), aktuell, ausgeklappt, anchor,
        tree.verticalScrollBar().value(), tree.horizontalScrollBar().value(),
    )


def zustand_wiederherstellen(tree, zustand, *, extra_ausgeklappt=(),
                             user_role=Qt.UserRole):
    """Zustand nach Modell-Reset anhand neuer Knoten wiederherstellen."""
    ausgeklappt = zustand.ausgeklappt.union(extra_ausgeklappt)
    selektiert, erweitert, aktuell, sichtanker = [], [], None, None
    for node in _durchlaufen(tree):
        key = zeilenschluessel(node, user_role)
        if key in ausgeklappt:
            erweitert.append(node)
        if key in zustand.ausgewaehlt:
            selektiert.append(node)
        if key is not None and key == zustand.aktuell:
            aktuell = node
        if key is not None and key == zustand.sichtanker and sichtanker is None:
            sichtanker = node

    tree.restore_items(selektiert, aktuell, erweitert)
    # Nach der Wiederherstellung von Selektion/Aufklappzustand erst scrollen:
    # Qt kann beim Setzen des aktuellen Eintrags die Scrollposition ändern.
    if sichtanker is not None and tree.isVisible():
        index = tree.model().index_for_item(sichtanker)
        if index.isValid():
            tree.scrollTo(index, tree.ScrollHint.PositionAtTop)
        else:
            tree.verticalScrollBar().setValue(zustand.scroll_vertikal)
    else:
        tree.verticalScrollBar().setValue(zustand.scroll_vertikal)
    tree.horizontalScrollBar().setValue(zustand.scroll_horizontal)
