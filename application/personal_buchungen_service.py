"""Transaktionale Zeit-, Abwesenheits- und Dienstplanbuchungen.

Das alte Personal-Datenformat und SQL-Schema 7 bleiben unverändert.
Jede Änderung lädt die jeweilige Sammlung *innerhalb* BEGIN IMMEDIATE,
validiert die betroffenen Einträge und schreibt das Audit im selben Commit.
Daraus folgt: keine still verlorenen gleichzeitigen Änderungen oder Audits.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, time
from uuid import uuid4

from core import storage
from core.payroll import daten
from core.payroll import dienstplan, zeitregeln
from core.normalized_store import _digest
from core.record_operations import DatensatzKonflikt


class PersonalBuchungsService:
    def eigenen_antrag_speichern(self, persnr, werte, antrag_id=None, erwartet=None):
        """Nur eigene offene Anträge ändern; Datum und Status atomar prüfen."""
        von, bis = date.fromisoformat(werte["von"]), date.fromisoformat(werte["bis"])
        if bis < von:
            raise ValueError("Das Enddatum liegt vor dem Startdatum.")
        aenderung = {k: deepcopy(werte[k]) for k in ("typ", "von", "bis", "halbe_tage", "bemerkung") if k in werte}
        with storage.transaction():
            if antrag_id:
                original = self._find(daten.load_antraege(), antrag_id)
                if str(original.get("persnr")) != str(persnr):
                    raise PermissionError("Dieser Antrag gehört einem anderen Mitarbeiter.")
                if original.get("status") != "beantragt":
                    raise ValueError("Nur offene Anträge können bearbeitet werden.")
                fingerprint = self.fingerprint(erwartet) if isinstance(erwartet, dict) else erwartet
                self._pruefen(original, fingerprint)
                return self.aendern("urlaubsantraege", antrag_id, aenderung, erwartet=self.fingerprint(original),
                                    beschreibung="Eigener Antrag bearbeitet")
            return self.anlegen("urlaubsantraege", {**aenderung, "persnr": persnr,
                "status": "beantragt", "erstellt": datetime.now().isoformat(timespec="seconds")},
                beschreibung="Portal-Antrag eingereicht")

    _sammlungen = {
        "zeiten": (daten.load_zeiten, daten.save_zeiten, "zeit"),
        "urlaubsantraege": (daten.load_antraege, daten.save_antraege, "urlaub"),
        "dienstplan": (daten.load_schichten, daten.save_schichten, "dienstplan"),
    }

    @classmethod
    def _io(cls, quelle):
        if quelle == 'plan_wuensche':
            return daten.load_plan_wuensche, daten.save_plan_wuensche, 'dienstplan'
        try:
            return cls._sammlungen[quelle]
        except KeyError:
            raise ValueError('Unbekannte Personal-Sammlung') from None

    @staticmethod
    def _find(sammlung, eintrag_id):
        result = [x for x in sammlung if str(x.get('id') or '') == str(eintrag_id)]
        if len(result) > 1:
            raise ValueError('Doppelte Datensatz-ID in Personal-Sammlung')
        if not result:
            raise DatensatzKonflikt('Datensatz wurde inzwischen gelöscht')
        return result[0]

    @staticmethod
    def _pruefen(original, erwartet):
        if erwartet is not None and _digest(original) != erwartet:
            raise DatensatzKonflikt('Datensatz wurde zwischenzeitlich verändert')

    @staticmethod
    def fingerprint(eintrag):
        return _digest(eintrag)

    def anlegen(self, quelle, eintrag, beschreibung=None):
        laden, speichern, audittyp = self._io(quelle)
        wert = deepcopy(eintrag)
        wert.setdefault('id', uuid4().hex)
        if quelle == 'zeiten':
            wert.setdefault('datum', '')
            wert.setdefault('von', '')
            wert.setdefault('bis', '')
            wert.setdefault('typ', 'arbeit')
            wert.setdefault('pause_min', 0)
        if not str(wert['id']):
            raise ValueError('Leere Datensatz-ID')
        with storage.transaction():
            alle = laden()
            if any(str(x.get('id')) == str(wert['id']) for x in alle):
                raise DatensatzKonflikt('Datensatz-ID bereits vergeben')
            alle.append(wert)
            speichern(alle)
            daten.audit(audittyp, beschreibung or 'Datensatz angelegt',
                        {'persnr': wert.get('persnr'), 'id': wert['id']})
        return wert

    def aendern(self, quelle, eintrag_id, aenderungen, erwartet=None,
                beschreibung=None):
        laden, speichern, audittyp = self._io(quelle)
        with storage.transaction():
            alle = laden()
            eintrag = self._find(alle, eintrag_id)
            self._pruefen(eintrag, erwartet)
            if 'id' in aenderungen and str(aenderungen['id']) != str(eintrag_id):
                raise ValueError('Datensatz-ID darf nicht geändert werden')
            if quelle == "zeiten" and "bis_datum" not in aenderungen and any(
                    k in aenderungen and aenderungen[k] != eintrag.get(k) for k in ("datum", "von", "bis")):
                # Manuell geänderte Uhrzeiten verwenden wieder die übliche Nachtlogik.
                eintrag.pop("bis_datum", None)
            eintrag.update(deepcopy(aenderungen))
            speichern(alle)
            daten.audit(audittyp, beschreibung or 'Datensatz geändert',
                        {'persnr': eintrag.get('persnr'), 'id': eintrag_id})
            return deepcopy(eintrag)

    def loeschen(self, quelle, eintrag_id, erwartet=None, beschreibung=None):
        laden, speichern, audittyp = self._io(quelle)
        with storage.transaction():
            alle = laden()
            eintrag = self._find(alle, eintrag_id)
            self._pruefen(eintrag, erwartet)
            alle.remove(eintrag)
            speichern(alle)
            daten.audit(audittyp, beschreibung or 'Datensatz gelöscht',
                        {'persnr': eintrag.get('persnr'), 'id': eintrag_id})
            return deepcopy(eintrag)

    def stempeln(self, persnr, art, datum=None, zeit=None, name=None):
        """Kommen/Gehen/Pausen innerhalb einer Transaktion ohne Race Condition."""
        if art not in ('kommen', 'gehen', 'pause_start', 'pause_ende'):
            raise ValueError('Ungültiger Zeitvorgang')
        heute = datum or date.today().isoformat()
        jetzt = zeit or datetime.now().strftime('%H:%M')
        zeitpunkt = datetime.combine(date.fromisoformat(heute), time.fromisoformat(jetzt))
        with storage.transaction():
            zeiten = daten.load_zeiten()
            offen = [z for z in zeiten if str(z.get('persnr')) == str(persnr)
                     and not z.get('bis')]
            arbeiten = [z for z in offen if (z.get('typ') or 'arbeit') == 'arbeit']
            pausen = [z for z in offen if z.get('pause_block')]
            if len(arbeiten) > 1 or len(pausen) > 1:
                raise ValueError('Mehrere offene Stempelungen – bitte zuerst klären')
            arbeit = arbeiten[0] if arbeiten else None
            pause = pausen[0] if pausen else None
            for z in (arbeit, pause):
                if z is None:
                    continue
                start = datetime.combine(date.fromisoformat(z['datum']), time.fromisoformat(z['von']))
                if zeitpunkt < start:
                    raise ValueError('Stempelzeit liegt vor Beginn der laufenden Buchung')
                if (zeitpunkt - start).total_seconds() >= 86400:
                    raise ValueError('Offene Stempelung älter als 24 Stunden – bitte manuell klären')
            if art == 'kommen':
                if arbeit or pause:
                    raise ValueError('Bereits eingestempelt')
                zeiten.append({'id': uuid4().hex, 'persnr': persnr,
                               'datum': heute, 'von': jetzt, 'bis': '',
                               'pause_min': 0, 'typ': 'arbeit'})
                text = 'Kommen erfasst'
            elif art == 'pause_start':
                if not arbeit:
                    raise ValueError('Keine laufende Arbeitszeit')
                if pause:
                    raise ValueError('Pause läuft bereits')
                zeiten.append({'id': uuid4().hex, 'persnr': persnr,
                               'datum': heute, 'von': jetzt, 'bis': '',
                               'pause_min': 0, 'typ': 'sonstige',
                               'pause_block': True})
                text = 'Pause gestartet'
            else:
                if not arbeit:
                    raise ValueError('Nicht eingestempelt')
                if art == 'pause_ende' and not pause:
                    raise ValueError('Keine laufende Pause')
                if pause:
                    pause['bis'] = jetzt
                    pause['bis_datum'] = heute
                    minuten = int(round((zeitpunkt - datetime.combine(
                        date.fromisoformat(pause['datum']), time.fromisoformat(pause['von']))).total_seconds() / 60))
                    arbeit['pause_min'] = int(arbeit.get('pause_min') or 0) + minuten
                if art == 'gehen':
                    arbeit['bis'] = jetzt
                    arbeit['bis_datum'] = heute
                    text = 'Gehen erfasst'
                else:
                    text = 'Pause beendet'
            daten.save_zeiten(zeiten)
            daten.audit('zeit', f'{text} ({name or persnr})', {'persnr': persnr})
            return text

    def schicht_setzen(self, persnr, jahr, kw, wochentag, ergebnis):
        """Eine Tagesschicht ersetzen oder entfernen, atomar inkl. Audit."""
        jahr, kw, wochentag = int(jahr), int(kw), int(wochentag)
        date.fromisocalendar(jahr, kw, wochentag + 1)
        with storage.transaction():
            alle = daten.load_schichten()
            treffer = [s for s in alle if str(s.get('persnr')) == str(persnr)
                       and int(s.get('jahr', 0)) == jahr and int(s.get('kw', 0)) == kw
                       and int(s.get('wochentag', -1)) == wochentag]
            if len(treffer) > 1:
                raise DatensatzKonflikt('Mehrere Schichten für denselben Tag')
            if ergebnis is None:
                if not treffer:
                    return None
                alle.remove(treffer[0])
                text = 'Schicht gelöscht'
            else:
                # Schlüssel und Datensatzidentität sind kein Teil der
                # editierbaren Formulardaten. Ein manipuliertes Widget darf
                # eine Schicht weder verschieben noch ihre ID austauschen.
                werte = deepcopy(ergebnis)
                for feld, soll in (('persnr', persnr), ('jahr', jahr),
                                   ('kw', kw), ('wochentag', wochentag)):
                    if feld in werte and str(werte[feld]) != str(soll):
                        raise ValueError(f'Schichtzuordnung {feld} darf nicht geändert werden')
                    werte.pop(feld, None)
                if treffer:
                    if 'id' in werte and str(werte['id']) != str(treffer[0].get('id')):
                        raise ValueError('Schicht-ID darf nicht geändert werden')
                    werte.pop('id', None)
                    treffer[0].update(werte)
                    geaendert = treffer[0]
                else:
                    werte.pop('id', None)
                    geaendert = {**werte, 'id': uuid4().hex, 'persnr': persnr,
                                 'jahr': jahr, 'kw': kw, 'wochentag': wochentag}
                    alle.append(geaendert)
                text = 'Schicht gespeichert'
            daten.save_schichten(alle)
            daten.audit('dienstplan', f'{text} KW{kw} Tag{wochentag}',
                        {'persnr': persnr})
            return deepcopy(geaendert if ergebnis is not None else None)

    def wunsch_status(self, wunsch_id, status, *, persnr=None):
        """Genehmigung und Schicht-Einplanung sind ein gemeinsamer Commit."""
        if status not in ('beantragt', 'genehmigt', 'abgelehnt', 'storniert'):
            raise ValueError('Unbekannter Wunschstatus')
        with storage.transaction():
            alle = daten.load_plan_wuensche()
            w = self._find(alle, wunsch_id)
            if persnr is not None and str(w.get('persnr')) != str(persnr):
                raise PermissionError('Wunsch gehört einem anderen Mitarbeiter')
            if persnr is not None and (w.get('status') != 'beantragt' or status != 'storniert'):
                raise ValueError('Nur offene eigene Wünsche dürfen storniert werden')
            if w.get('status') == status:
                return deepcopy(w)
            if status == 'genehmigt':
                von, bis = str(w.get('von') or '').strip(), str(w.get('bis') or '').strip()
                if not von or not bis:
                    raise ValueError('Wunsch ohne Von/Bis kann nicht eingeplant werden')
                schichten = daten.load_schichten()
                z = [s for s in schichten if str(s.get('persnr')) == str(w.get('persnr'))
                     and int(s.get('jahr', 0)) == int(w.get('jahr', 0))
                     and int(s.get('kw', 0)) == int(w.get('kw', 0))
                     and int(s.get('wochentag', -1)) == int(w.get('wochentag', -1))]
                if len(z) > 1:
                    raise DatensatzKonflikt('Mehrere Schichten für denselben Tag')
                felder = {'von': von, 'bis': bis, 'pause_min': 0,
                          'notiz': f"Wunsch: {w.get('notiz', '')}".strip(': ')}
                if z:
                    z[0].update(felder)
                else:
                    schichten.append({**felder, 'id': uuid4().hex,
                                     'persnr': w.get('persnr'), 'jahr': w.get('jahr'),
                                     'kw': w.get('kw'), 'wochentag': w.get('wochentag')})
                daten.save_schichten(schichten)
            w['status'] = status
            w['entschieden'] = datetime.now().isoformat()[:19]
            daten.save_plan_wuensche(alle)
            daten.audit('dienstplan', f'Wunsch: {status}', {'persnr': w.get('persnr')})
            return deepcopy(w)

    def woche_kopieren(self, quell_jahr, quell_kw, ziel_jahr, ziel_kw):
        with storage.transaction():
            alle = daten.load_schichten()
            neu = dienstplan.woche_kopieren(alle, quell_jahr, quell_kw, ziel_jahr, ziel_kw)
            if not neu:
                return 0
            # Keine Mehrfachschicht für eine Person am gleichen Wochentag.
            keys = {(str(s.get('persnr')), int(s.get('jahr', 0)), int(s.get('kw', 0)),
                     int(s.get('wochentag', -1))) for s in alle}
            for s in neu:
                key = (str(s.get('persnr')), int(s.get('jahr', 0)), int(s.get('kw', 0)),
                       int(s.get('wochentag', -1)))
                if key in keys:
                    raise DatensatzKonflikt('Zielwoche enthält bereits Schichten')
                keys.add(key)
            daten.save_schichten(alle + neu)
            daten.audit('dienstplan', f'Woche {quell_kw}/{quell_jahr} -> {ziel_kw}/{ziel_jahr} kopiert')
            return len(neu)
