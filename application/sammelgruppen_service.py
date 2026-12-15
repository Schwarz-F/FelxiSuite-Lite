"""Konfliktgeschützte Sammelgruppenpflege ohne Qt.

Seit Schema V8 besitzt jede Sammelgruppe einen eigenen normalisierten
Business-Record. BEGIN IMMEDIATE und optionale Vergleichsstände schützen
vor unbemerktem Überschreiben anderer Änderungen.
"""
from __future__ import annotations

from copy import deepcopy
from core import storage, record_operations as records
from core.normalized_store import _digest
from core.record_operations import DatensatzKonflikt


class SammelgruppenService:
    def hole(self, gid):
        gruppe, fingerprint = records.hole(storage.KASSE_PATH,
                                           'sammelgruppen', 'id', str(gid))
        return (deepcopy(gruppe), fingerprint) if gruppe is not None else (None, None)

    def anlegen(self, daten):
        neu = deepcopy(daten)
        if not isinstance(neu, dict) or not str(neu.get('id') or '').strip():
            raise ValueError('Sammelgruppe benötigt eine eindeutige ID')
        if not str(neu.get('name') or '').strip():
            raise ValueError('Sammelgruppe benötigt einen Namen')
        with storage.transaction():
            if self.hole(neu['id'])[0] is not None:
                raise ValueError('Sammelgruppen-ID bereits vorhanden')
            storage.append_array_item(storage.KASSE_PATH, 'sammelgruppen', neu)
        return deepcopy(neu)

    def aendern(self, gid, aenderungen, *, erwartet=None, nur_leer=False):
        if not isinstance(aenderungen, dict) or not aenderungen:
            raise ValueError('Änderungen fehlen')
        if 'id' in aenderungen:
            raise ValueError('Die interne Gruppen-ID ist unveränderlich')
        with storage.transaction():
            gruppe, fingerprint = self.hole(gid)
            if gruppe is None:
                raise DatensatzKonflikt('Sammelgruppe wurde entfernt')
            if erwartet is not None and erwartet != fingerprint:
                raise DatensatzKonflikt('Sammelgruppe wurde inzwischen geändert')
            if nur_leer and gruppe.get('items'):
                raise DatensatzKonflikt('Gruppe enthält inzwischen offene Posten')
            gruppe.update(deepcopy(aenderungen))
            if not str(gruppe.get('name') or '').strip():
                raise ValueError('Sammelgruppe benötigt einen Namen')
            records.ersetze(storage.KASSE_PATH, 'sammelgruppen', 'id',
                            str(gid), gruppe, erwartet=fingerprint)
            return deepcopy(gruppe)

    def loeschen(self, gid, *, erwartet=None):
        with storage.transaction():
            gruppe, fingerprint = self.hole(gid)
            if gruppe is None:
                raise DatensatzKonflikt('Sammelgruppe wurde entfernt')
            if erwartet is not None and erwartet != fingerprint:
                raise DatensatzKonflikt('Sammelgruppe wurde inzwischen geändert')
            if gruppe.get('items'):
                raise DatensatzKonflikt('Gruppe hat noch offene Posten')
            records.entferne(storage.KASSE_PATH, 'sammelgruppen', 'id',
                             str(gid), erwartet=fingerprint)
            return deepcopy(gruppe)

    def abrechnen(self, gid, beleg_items):
        """Wird innerhalb des übergeordneten POS-Abschluss-Commits aufgerufen."""
        with storage.transaction():
            gruppe, fingerprint = self.hole(gid)
            if gruppe is None:
                raise ValueError('Sammelgruppe wurde zwischenzeitlich entfernt')
            if gruppe.get('items') != beleg_items:
                raise ValueError('Sammelgruppe wurde zwischenzeitlich verändert')
            if gruppe.get('permanent'):
                gruppe['items'] = []
                gruppe['status'] = 'offen'
                records.ersetze(storage.KASSE_PATH, 'sammelgruppen', 'id',
                                str(gid), gruppe, erwartet=fingerprint)
            else:
                records.entferne(storage.KASSE_PATH, 'sammelgruppen', 'id',
                                 str(gid), erwartet=fingerprint)
