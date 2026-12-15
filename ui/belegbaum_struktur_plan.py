"""Konservativer, Qt-freier Plan fuer Belegbaum-Einfuegen/Entfernen.

Die sichtbare QTreeWidget-Hierarchie wird nur fuer *isolierte* Belege
inkrementell geaendert. Gruppen-, Such- und Statuswechsel, Verknuepfungen,
Mahnungen, Aenderungen an bestehenden Belegen oder unklare Alt-IDs fuehren
zu ``None`` (= regulaerer Vollaufbau).

Wichtig: Der Plan analysiert die im UI bereits vorhandene Aktivierungssignatur
und greift nicht auf SQLite oder private Nutzerdaten zu.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StrukturDelta:
    hinzugefuegt: tuple
    entfernt: tuple


# Eintraege in _aktivierungs_signatur() in tabs/uebersicht_tab.py
_REFERENZFELDER = (10, 11, 12, 13, 14, 15, 16, 17)
_AUSGESCHLOSSENE_TYPEN = frozenset({"Bestellung", "Storno", "Abbruch", "Kassenbon"})


def _indexiere(eintraege):
    ids = {}
    for eintrag in eintraege:
        if not isinstance(eintrag, tuple) or len(eintrag) != 26:
            return None
        identifier = eintrag[1]
        if not identifier or identifier in ids or not isinstance(identifier, str):
            return None
        ids[identifier] = eintrag
    return ids


def _referenzindex(eintraege):
    """Referenzen eines Snapshots einmalig lesen, statt je Delta erneut.

    Bei einem isolierten Beleg sind die eigenen Referenzfelder leer. Daher
    koennen eigene Eintraege den Treffer nicht verfaelschen. Nicht-string
    Altwerte werden wie beim bisherigen Stringvergleich ignoriert.
    """
    ids, nummern = set(), set()
    for eintrag in eintraege:
        if isinstance(eintrag[13], str) and eintrag[13]:
            ids.add(eintrag[13])
        for index in _REFERENZFELDER:
            if index == 13:
                continue
            wert = eintrag[index]
            if isinstance(wert, str) and wert:
                nummern.add(wert)
    return ids, nummern


def _isoliert(eintrag, referenzen):
    """Keine Kinder, Referenzen oder Sonderbelege am Zielknoten erlauben."""
    if eintrag[2] in _AUSGESCHLOSSENE_TYPEN or not eintrag[2]:
        return False
    if eintrag[25] or any(eintrag[index] for index in _REFERENZFELDER):
        return False
    ids, nummern = referenzen
    return eintrag[1] not in ids and eintrag[9] not in nummern


def struktur_delta(vorher, aktuell, *, maximale_aenderungen=32):
    """Liefere den sicher anwendbaren Delta-Plan oder ``None``.

    Zwischen den beiden Snapshots muessen die *verbleibenden* Objekte samt
    ihrer Werte identisch bleiben. Die alte/neue Belegliste darf gewechselt
    haben, solange die enthaltenen Objekte selbst dieselben geblieben sind.
    Die relativen Positionen verbleibender Objekte duerfen nicht wechseln.
    """
    if vorher is None or aktuell is None:
        return None
    if len(vorher) != 12 or len(aktuell) != 12:
        return None
    if vorher[3:] != aktuell[3:]:
        return None
    alt = vorher[2]
    neu = aktuell[2]
    if not isinstance(alt, tuple) or not isinstance(neu, tuple):
        return None
    alte_ids = _indexiere(alt)
    neue_ids = _indexiere(neu)
    if alte_ids is None or neue_ids is None:
        return None
    gemeinsam = alte_ids.keys() & neue_ids.keys()
    if [x[1] for x in alt if x[1] in gemeinsam] != [x[1] for x in neu if x[1] in gemeinsam]:
        return None
    if any(alte_ids[key] != neue_ids[key] for key in gemeinsam):
        return None
    entfernt = tuple(x[1] for x in alt if x[1] not in gemeinsam)
    hinzugefuegt = tuple(x[1] for x in neu if x[1] not in gemeinsam)
    if not (hinzugefuegt or entfernt) or len(hinzugefuegt) + len(entfernt) > maximale_aenderungen:
        return None
    # Die aeltere UI kann IDs im Baum erst beim Vollaufbau zugeordnet haben.
    # Keine mehrdeutigen Nummern oder referenzierten Eltern entfernen.
    # Referenzsuche ist damit O(n) statt O(n * Anzahl Delta-Belege).
    referenzen = _referenzindex((*alt, *neu))
    for identifier in entfernt:
        if not _isoliert(alte_ids[identifier], referenzen):
            return None
    for identifier in hinzugefuegt:
        if not _isoliert(neue_ids[identifier], referenzen):
            return None
    return StrukturDelta(hinzugefuegt=hinzugefuegt, entfernt=entfernt)
