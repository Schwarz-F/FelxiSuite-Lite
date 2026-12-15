"""Dauerhaftes Ausgabejournal für POS-Bons/PDFs, ohne Qt-Abhängigkeit.

Ein Beleg ist beim Start dieses Dienstes bereits gebucht. Ein Druckfehler darf
diesen Abschluss nie rückgängig machen. Wiederholungen erfolgen ausschließlich
nach expliziter Prüfung und Benutzerentscheidung (Doppeldruck vermeiden).
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from core import storage
from application.ausgabe_fehler import AusgabeAbgebrochen


class AusgabeAuftragService:
    FELD = 'pos_ausgabeauftraege'

    @staticmethod
    def _zeit():
        return datetime.now(timezone.utc).isoformat()

    def alle(self, status=None):
        data = storage._load(storage.KASSE_PATH, self.FELD, [])
        return [dict(x) for x in data if status is None or x.get('status') == status]

    def vorbereiten(self, beleg_id, rechnungsnummer, art):
        if not beleg_id or not rechnungsnummer or art not in ('bon', 'rechnung', 'pdf'):
            raise ValueError('Ausgabeauftrag benötigt Beleg und gültige Ausgabeart')
        eintrag = {
            'id': uuid4().hex, 'beleg_id': str(beleg_id),
            'rechnungsnummer': str(rechnungsnummer), 'art': art,
            'status': 'offen', 'erstellt_utc': self._zeit(),
            'aktualisiert_utc': None, 'fehler': '',
        }
        with storage.transaction():
            daten = self.alle()
            daten.append(eintrag)
            storage._save(storage.KASSE_PATH, self.FELD, daten)
        return dict(eintrag)

    def _status(self, auftrag_id, status, fehler=''):
        with storage.transaction():
            daten = self.alle()
            eintrag = next((x for x in daten if x.get('id') == auftrag_id), None)
            if eintrag is None:
                raise ValueError('Ausgabeauftrag wurde zwischenzeitlich entfernt')
            if eintrag['status'] != 'offen':
                raise ValueError('Ausgabeauftrag ist bereits abgeschlossen')
            eintrag['status'] = status
            eintrag['aktualisiert_utc'] = self._zeit()
            eintrag['fehler'] = str(fehler)[:500]
            storage._save(storage.KASSE_PATH, self.FELD, daten)
            return dict(eintrag)

    def manuelle_pruefung(self, auftrag_id, *, benutzer, bemerkung,
                         als_geklaert=False):
        """Dokumentiert die menschliche Kontrolle, ohne neu zu drucken.

        'erfolgreich' heißt Übergabe an das Drucksystem, NICHT dass Papier
        physisch ausgegeben wurde. Offen und fehlgeschlagen dürfen nur nach
        Beleg-/Druckerkontrolle als manuell geprüft markiert werden.
        """
        if not str(benutzer or '').strip() or not str(bemerkung or '').strip():
            raise ValueError('Benutzer und Prüfnotiz erforderlich')
        with storage.transaction():
            daten = self.alle()
            eintrag = next((e for e in daten if e.get('id') == auftrag_id), None)
            if eintrag is None:
                raise ValueError('Ausgabeauftrag nicht gefunden')
            if eintrag.get('status') == 'abgebrochen':
                raise ValueError('Abgebrochene Ausgaben benötigen keine Druckprüfung')
            eintrag.setdefault('pruefprotokoll', []).append({
                'utc': self._zeit(), 'benutzer': str(benutzer).strip()[:100],
                'bemerkung': str(bemerkung).strip()[:500],
                'geklaert': bool(als_geklaert),
            })
            eintrag['manuell_geklaert'] = bool(als_geklaert)
            storage._save(storage.KASSE_PATH, self.FELD, daten)
            return dict(eintrag)

    def ungeklärt(self):
        return [e for e in self.alle()
                if e.get('status') in ('offen', 'fehlgeschlagen')
                and not e.get('manuell_geklaert')]

    def ausfuehren(self, *, beleg, art, funktion):
        """Protokolliert Ausgabe getrennt von der bereits gebuchten Kasse."""
        if not callable(funktion):
            raise TypeError('Ausgabefunktion fehlt')
        auftrag = self.vorbereiten(beleg['id'], beleg['rechnungsnummer'], art)
        try:
            funktion()
        except Exception as exc:
            try:
                # Absichtlich abgebrochene Dialoge sind kein technischer
                # Druckerfehler und werden nicht als ungeklärt gemeldet.
                status = 'abgebrochen' if isinstance(exc, AusgabeAbgebrochen) else 'fehlgeschlagen'
                self._status(auftrag['id'], status, str(exc))
            except Exception:
                # Auftrag verbleibt offen: nicht automatisch erneut drucken.
                pass
            raise
        self._status(auftrag['id'], 'erfolgreich')
        return auftrag['id']
