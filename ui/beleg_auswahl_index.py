"""Schlanker Lesesnapshot fuer die selektierten Belege im Qt-Baum.

Die Baumzeilen enthalten stabile Beleg-IDs. Statt fuer jede Auswahl den
vollstaendigen Belegbestand erneut linear zu durchsuchen, werden die
Positionen beim Aufbau der Ansicht indiziert. Die Methode liefert weiterhin
die Originaldatensaetze in der Reihenfolge der Belegliste; doppelte IDs in
alten Daten werden wie bisher nicht stillschweigend entfernt.

Der Aufrufer verwirft den Index vor jedem refresh(). Er ist absichtlich kein
persistenter Datenbankcache und schreibt nie in Datensaetze.
"""
from __future__ import annotations


class BelegAuswahlIndex:
    def __init__(self, records):
        self.records = records
        self.laenge = len(records)
        self.positionen = {}
        for position, record in enumerate(records):
            identifier = record.get('id')
            if identifier:
                self.positionen.setdefault(identifier, []).append(position)

    def aktuell(self, records, selected_ids=()):
        """Leichte Gueltigkeitspruefung fuer typische In-place-Aenderungen.

        Der regulaere refresh() erzeugt den Index immer neu. Bei einer
        zwischenzeitlich veraenderten Auswahl werden ungueltige/vertauschte
        Eintraege erkannt, ohne in jedem UI-Event O(n) zu scannen.
        """
        if records is not self.records or len(records) != self.laenge:
            return False
        for identifier in selected_ids:
            positions = self.positionen.get(identifier)
            if not positions:
                return False
            if any(records[pos].get('id') != identifier for pos in positions):
                return False
        return True

    def auswahl(self, selected_ids):
        """Selektierte Originaldatensaetze in Ursprungsreihenfolge liefern."""
        positions = set()
        for identifier in selected_ids:
            positions.update(self.positionen.get(identifier, ()))
        return [self.records[position] for position in sorted(positions)]
