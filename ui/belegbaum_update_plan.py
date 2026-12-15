"""Konservativer Änderungsplan für die Belegübersicht (ohne Qt-Abhängigkeit).

Die Belegansichten benutzen QTreeView mit einem eigenständigen Datenmodell.
Dieses Modul trennt die Entscheidung *Teilaktualisierung oder vollständiger Neuaufbau* von
der Darstellung. Beziehungen, Filter und zusätzliche Kindknoten erfordern einen
vollständigen Neuaufbau. Nur rein sichtbare Werte können zeilenweise aktualisiert
werden. ``None`` heißt ausdrücklich: vollständiger Neuaufbau notwendig.
"""

from __future__ import annotations


# Indexpositionen innerhalb der pro Beleg gespeicherten Aktivierungssignatur.
# Datum, Uhrzeit, Fälligkeit, Gesamtbetrag und Zahlung verändern keine
# Zuordnung zwischen Auftrag, Dokument und Unterdokument.
_ZEILENWERTE = frozenset({4, 5, 6, 7, 8})
_ZAHLUNGSSTATUS = frozenset({"ausstehend", "zu bezahlen", "teilweise", "bezahlt"})


def geaenderte_zeilen(vorher, aktuell, *, maximale_aenderungen=128, zahlung_ids=()):
    """Ermittle eindeutige Beleg-IDs für einen sicheren Teilrefresh.

    Das Ergebnis ist ein Tupel in Beleg-Reihenfolge, oder ``None`` bei jeder
    Unsicherheit. Leere Änderungen führen ebenfalls zum Vollrefresh, weil ein
    explizites ``refresh()`` auch andere UI-/Einstellungsänderungen meinen kann.
    """
    if vorher is None or aktuell is None:
        return None
    if len(vorher) != 12 or len(aktuell) != 12:
        return None
    if vorher[:2] != aktuell[:2] or vorher[3:] != aktuell[3:]:
        return None
    alte_eintraege, neue_eintraege = vorher[2], aktuell[2]
    if len(alte_eintraege) != len(neue_eintraege):
        return None

    geaendert = []
    ids = set()
    zahlung_ids = set(zahlung_ids)
    for alt, neu in zip(alte_eintraege, neue_eintraege):
        if len(alt) != len(neu) or len(alt) < 26:
            return None
        # Nur die stabile Beleg-ID bestimmt die Knotenzuordnung. Ein
        # Copy-on-write-Commit darf das Python-Objekt ersetzen, solange
        # ausschließlich erlaubte Zeilenwerte geändert wurden. Ein bloßer
        # Objektaustausch ohne sichtbare Änderung bleibt ein Vollrefresh:
        # so können sich nicht erfasste Fachfelder nicht verstecken.
        if alt[1] != neu[1] or not neu[1] or neu[1] in ids:
            return None
        ids.add(neu[1])
        if alt == neu:
            continue
        erlaubte_felder = _ZEILENWERTE
        # Bekannte Zahlungen dürfen den Status ändern. Der Refresh berechnet
        # anschließend den Status betroffener Aufträge aus ihren Rechnungen.
        if (neu[1] in zahlung_ids and neu[2] in ("Rechnung", "Anforderung", "Eingangsrechnung")
                and alt[3] in _ZAHLUNGSSTATUS and neu[3] in _ZAHLUNGSSTATUS):
            erlaubte_felder = _ZEILENWERTE | {3}
        if (alt[0] != neu[0]
                and not any(alt[i] != neu[i] for i in erlaubte_felder)):
            return None
        if any(alt[i] != neu[i] for i in range(1, len(alt))
               if i not in erlaubte_felder):
            return None
        geaendert.append(neu[1])
        if len(geaendert) > maximale_aenderungen:
            return None
    return tuple(geaendert) if geaendert else None
