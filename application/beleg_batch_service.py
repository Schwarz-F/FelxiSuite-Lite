"""Atomare Belegstapel für Dokumenten- und Auftragsworkflows.

Bis zum erfolgreichen SQLite-Commit werden vorhandene Belegobjekte nicht
verändert. Erst nach dem Commit wird die UI-Liste synchronisiert; unveränderte
Objekte und gezielt aktualisierte Bestandsobjekte behalten ihre Identität.
Druck, E-Mail und PDF-Rendering gehören *nicht* in diese Transaktion.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime

from core import storage


class BelegKonflikt(RuntimeError):
    """Ein anderer Vorgang hat den gespeicherten Belegbestand geaendert."""


class BelegBatch:
    """Kleiner Copy-on-write-Arbeitsbereich für einen Geschäftsfall.

    Die Datenbanktransaktion wird erst in ``commit()`` eröffnet, damit
    langsame Formular- und TSE-Aufbereitung keine SQLite-Schreibsperre hält.
    Andere schreibende Prozesse werden beim Speichern durch SQLite geschützt;
    die üblichen Belegnummern-/ID-Prüfungen des Datenbankschemas bleiben aktiv.
    """

    def __init__(self, belege):
        self._belege = belege
        from core.normalized_store import _digest
        self._basis_digest = _digest(belege)
        self._staged = list(belege)
        self._updates = {}  # id(original) -> (original, bearbeitete Kopie)
        # Identitaetsindex: bei vielen parallel bearbeiteten Belegen muss
        # nicht vor jeder Aenderung der ganze Bestand durchsucht werden.
        self._indices = {}
        for index, rec in enumerate(self._staged):
            self._indices.setdefault(id(rec), index)
        self._original_fuer_kopie = {}
        self._original_ids = set(self._indices)
        self._committed = False
        self._entfernungen = False

    def _offen(self):
        if self._committed:
            raise RuntimeError('Dieser Belegstapel wurde bereits gespeichert')

    def _index(self, record):
        index = self._indices.get(id(record))
        if index is not None and 0 <= index < len(self._staged):
            aktuell = self._staged[index]
            if aktuell is record:
                return index
            update = self._updates.get(id(record))
            if update is not None and aktuell is update[1]:
                return index
        # Fallback fuer mehrfach eingehangene Objektidentitaeten aus
        # importierten Altbestaenden. Der normale Weg bleibt O(1).
        for index, aktuell in enumerate(self._staged):
            if aktuell is record or (id(record) in self._updates
                                    and aktuell is self._updates[id(record)][1]):
                self._indices[id(record)] = index
                return index
        raise ValueError('Der Beleg gehört nicht zum aktuellen Belegbestand')

    def entfernen(self, record):
        """Einzelentfernung mit derselben Validierung wie bei Sammelaktionen."""
        self.entfernen_viele((record,))

    def entfernen_viele(self, records):
        """Mehrere Belege in einem Durchgang aus dem Arbeitsbestand nehmen.

        Die bisherige Einzelentfernung hat nach *jedem* ``pop`` alle
        Listenpositionen neu indexiert (bei n Entfernungen quadratisch).
        Hier werden zuerst alle Identitaeten validiert, danach wird die
        verbleibende Liste einmalig durchlaufen. Bereits bearbeitete Kopien
        werden entfernt, ohne spaeter doch noch ins Original kopiert zu werden.
        """
        self._offen()
        indices = set()
        for record in records:
            index = self._index(record)
            if index in indices:
                # Importierte Altbestaende koennen dieselbe Dictionary-
                # Instanz mehrfach enthalten. Die seltene Mehrfachidentitaet
                # wie bei wiederholtem entfernen() einzeln abarbeiten.
                update = self._updates.get(id(record))
                kopie = update[1] if update is not None else None
                index = next((pos for pos, aktuell in enumerate(self._staged)
                              if pos not in indices and
                              (aktuell is record or aktuell is kopie)), None)
                if index is None:
                    raise ValueError('Der Beleg wurde mehrfach zur Entfernung angegeben')
            indices.add(index)
        if not indices:
            return 0
        self._entfernungen = True
        for index in indices:
            aktuell = self._staged[index]
            original_id = self._original_fuer_kopie.pop(id(aktuell), id(aktuell))
            self._updates.pop(original_id, None)
        self._staged = [record for index, record in enumerate(self._staged)
                        if index not in indices]
        self._indices = {}
        for index, record in enumerate(self._staged):
            self._indices.setdefault(id(record), index)
        for owner, (_original, kopie) in self._updates.items():
            index = self._indices.get(id(kopie))
            if index is not None:
                self._indices[owner] = index
        return len(indices)

    def hinzufuegen(self, record):
        self._offen()
        if not isinstance(record, dict):
            raise TypeError('Ein Beleg muss ein Dictionary sein')
        self._indices.setdefault(id(record), len(self._staged))
        self._staged.append(record)
        return record

    def bearbeiten(self, record):
        """Liefert eine private bearbeitbare Kopie, nie das Original."""
        self._offen()
        index = self._index(record)
        if id(record) in self._updates:
            return self._updates[id(record)][1]
        if id(record) in self._original_fuer_kopie:
            return record
        staged = deepcopy(record)
        self._updates[id(record)] = (record, staged)
        self._original_fuer_kopie[id(staged)] = id(record)
        self._staged[index] = staged
        self._indices[id(staged)] = index
        return staged

    def eintraege(self):
        """Momentane Belegsammlung zur reinen Fachprüfung (keine UI-Liste)."""
        return tuple(self._staged)

    def geaenderte_ids(self):
        """IDs bearbeiteter Bestandsbelege nach einem erfolgreichen Commit."""
        if not self._committed:
            return ()
        return tuple(original['id'] for original, _ in self._updates.values()
                     if isinstance(original.get('id'), str))

    def suchen(self, *, typ=None, nummer=None):
        for record in self._staged:
            if typ is not None and record.get('typ') != typ:
                continue
            if nummer is not None and record.get('rechnungsnummer') != nummer:
                continue
            return record
        return None

    def verlauf(self, nummer, text, *, zeit=None, bezug=None):
        self._offen()
        if not nummer:
            return False
        kandidaten = [r for r in self._staged if r.get('typ') == 'Bestellung'
                      and r.get('rechnungsnummer') == nummer]
        if bezug is not None:
            from core.beleg_hierarchie import gleiche_firma, firmenindex
            index = firmenindex()
            kandidaten = [r for r in kandidaten if gleiche_firma(r, bezug, index)]
        if len(kandidaten) != 1:
            return False
        record = kandidaten[0]
        # Neu erzeugte Belege dürfen direkt bearbeitet werden; bei vorhandenen
        # Belegen wird eine private Kopie erstellt.
        if id(record) in self._original_ids:
            record = self.bearbeiten(record)
        record.setdefault('verlauf', []).append({
            'zeit': zeit or datetime.now().strftime('%d.%m.%Y %H:%M:%S'),
            'text': text,
        })
        return True

    def commit(self, *, vor_commit=None, pruefe_bestand=False):
        """Genau ein fachlicher SQLite-Commit, danach In-Memory-Publikation.

        Bei Fehlern in ``save_belege`` oder beim SQLite-Commit bleiben die
        ursprüngliche UI-Liste und ihre Bestandsobjekte unangetastet.
        """
        self._offen()
        from core.normalized_store import _digest
        from core.record_operations import DatensatzKonflikt
        try:
            with storage.transaction():
                stand = self._staged
                # Ein unberührter Delta-Bestand wird im SQL-Schreiblock
                # bereits Zeile für Zeile geprüft. Löschung, direkte
                # Änderungen oder sonstiger Fallback prüfen die initiale
                # Basis, nicht eine später veränderte UI-Liste.
                basis_unveraendert = _digest(self._belege) == self._basis_digest
                if not self._entfernungen and basis_unveraendert and len(stand) >= len(self._belege):
                    positionen = []
                    for pos, original in enumerate(self._belege):
                        if stand[pos] is original:
                            continue
                        update = self._updates.get(id(original))
                        if update is None or stand[pos] is not update[1]:
                            break
                        positionen.append(pos)
                    else:
                        stand = storage.BelegAenderungen(stand, self._belege, positionen,
                                                        self._basis_digest)
                if pruefe_bestand or not isinstance(stand, storage.BelegAenderungen):
                    if _digest(storage.load_belege(firmenmigration=False)) != self._basis_digest:
                        raise BelegKonflikt(
                            'Der Belegbestand wurde zwischenzeitlich geaendert. '
                            'Bitte die Uebersicht aktualisieren und erneut versuchen.')
                storage.save_belege(stand)
                if vor_commit is not None:
                    vor_commit()
        except DatensatzKonflikt as exc:
            raise BelegKonflikt(str(exc)) from exc
        for original, neu in self._updates.values():
            # Kein quadratischer Scan durch alle staged-Belege pro Update.
            index = self._indices.get(id(neu))
            if index is not None and self._staged[index] is neu:
                original.clear()
                original.update(neu)
                self._staged[index] = original
        self._belege[:] = self._staged
        self._committed = True
        return self._belege
