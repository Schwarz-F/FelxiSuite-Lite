"""Lagerbewegungen für WWS und POS ohne PySide6 oder WWS-Importkette.

Einzelartikel und zugehörige Journaleinträge werden unter derselben
SQLite-Schreibtransaktion gespeichert. Keine Ganzlisten-Replacements.
TSESimulation und Zahlungsregeln werden nicht berührt.
"""
from __future__ import annotations

from datetime import datetime
from math import isfinite
from uuid import uuid4

from core import storage
from core.record_operations import DatensatzKonflikt
from repositories.artikel_repository import ArtikelRepository


class LagerbewegungService:
    def __init__(self, repository=None):
        self.repository = repository or ArtikelRepository()

    @staticmethod
    def _menge(wert):
        try:
            menge = float(wert)
        except (ValueError, TypeError, OverflowError):
            raise ValueError('Lagermenge ist ungültig') from None
        if not isfinite(menge) or menge <= 0:
            raise ValueError('Lagermenge muss positiv und endlich sein')
        return menge

    @staticmethod
    def _orte():
        orte = storage._load(storage.WWS_PATH, 'lagerorte', [])
        return orte if orte else [{'id': 'hl', 'name': 'Hauptlager'}]

    def _bestand(self, art):
        if art.get('bestand') is None:
            return None
        try:
            bestand = float(art.get('bestand') or 0)
        except (ValueError, TypeError):
            raise ValueError('Ungültiger Artikelbestand') from None
        if not isfinite(bestand) or bestand < 0:
            raise ValueError('Ungültiger Artikelbestand')
        bo = art.get('bestand_orte')
        if bo is None or not isinstance(bo, dict):
            bo = {str(self._orte()[0]['id']): bestand}
        else:
            bo = {str(k): float(v or 0) for k, v in bo.items()}
        if any(not isfinite(v) or v < 0 for v in bo.values()):
            raise ValueError('Ungültiger Lagerortbestand')
        if abs(sum(bo.values()) - bestand) > 0.00011:
            raise ValueError('Bestandsabweichung zwischen Lagerorten und Gesamtbestand')
        return bo

    @staticmethod
    def _journal(typ, name, delta, ek, info='', ort='', benutzer='System'):
        storage.append_array_item(storage.WWS_PATH, 'journal', {
            'zeit': datetime.now().strftime('%d.%m.%Y %H:%M:%S'),
            'typ': typ, 'artikel': name, 'menge': round(delta, 4),
            'wert': round(delta * ek, 2), 'info': info,
            'lagerort': ort, 'benutzer': benutzer or 'System',
        })

    def bewegung(self, name, delta, ort_id, *, typ, info='',
                 ort_name='', ek_preis=None, benutzer='System',
                 unbegrenzt_umstellen=False, neu_anlegen=False):
        """Wareneingang/Ausgang/Korrektur, einschließlich Journaleintrag.

        Bei positiven Mengen kann ein noch unbekannter Artikel optional
        angelegt und eine unbegrenzte Bestandsführung aktiviert werden.
        """
        menge = self._menge(abs(delta))
        if not isfinite(float(delta)):
            raise ValueError('Nicht endliche Lagerbewegung')
        ort_id = str(ort_id)
        with storage.transaction():
            art, rev = self.repository.hole(name)
            if art is None:
                if not neu_anlegen or delta < 0:
                    raise ValueError('Artikel nicht gefunden')
                art = {'id': uuid4().hex, 'name': name, 'beschreibung': '',
                       'ek_preis': 0.0, 'vk_preis': 0.0, 'mwst': 19.0,
                       'bestand': 0.0, 'bestand_orte': {}}
            elif art.get('bestand') is None and unbegrenzt_umstellen:
                art['bestand'] = 0.0
                art['bestand_orte'] = {}
            bo = self._bestand(art)
            if bo is not None:
                vorher = bo.get(ort_id, 0.0)
                if delta < 0 and vorher + 0.0000001 < menge:
                    raise ValueError(f'Nur {vorher:g} am Lagerort verfügbar')
                bo[ort_id] = round(max(0.0, vorher + delta), 4)
                for o in self._orte():
                    bo.setdefault(str(o['id']), 0.0)
                art['bestand_orte'] = bo
                art['bestand'] = round(sum(bo.values()), 4)
            if ek_preis is not None:
                ek = float(ek_preis)
                if not isfinite(ek) or ek < 0:
                    raise ValueError('Ungültiger Einkaufspreis')
                art['ek_preis'] = ek
            ek = float(art.get('ek_preis') or 0)
            if not isfinite(ek) or ek < 0:
                raise ValueError('Ungültiger Artikel-Einkaufspreis')
            if rev is None:
                self.repository.anlegen(art)
            elif bo is not None or ek_preis is not None:
                self.repository.aendern(name, art, rev)
            self._journal(typ, art['name'], delta, ek, info, ort_name, benutzer)
            return art

    def umlagern(self, name, von, nach, menge, *, von_name='', nach_name='',
                  benutzer='System'):
        menge = self._menge(menge)
        if str(von) == str(nach):
            raise ValueError('Quell- und Ziellagerort müssen verschieden sein')
        with storage.transaction():
            art, rev = self.repository.hole(name)
            if art is None:
                raise DatensatzKonflikt('Artikel wurde gelöscht')
            bo = self._bestand(art)
            if bo is None:
                raise ValueError('Unbegrenzt geführter Artikel kann nicht umgelagert werden')
            if bo.get(str(von), 0) + 1e-8 < menge:
                raise ValueError('Nicht genügend Bestand am Quellort')
            bo[str(von)] = round(bo.get(str(von), 0) - menge, 4)
            bo[str(nach)] = round(bo.get(str(nach), 0) + menge, 4)
            art['bestand_orte'] = bo
            art['bestand'] = round(sum(bo.values()), 4)
            self.repository.aendern(name, art, rev)
            self._journal('Umlagerung', name, 0, 0,
                          f'{von_name or von} -> {nach_name or nach}',
                          nach_name, benutzer)
            return art

    def pos_buchen(self, items, ort_id, info='', benutzer='System'):
        """Alle Positionen eines Bons atomar buchen; bei Fehler kein Journal.

        Artikel, die nicht im Stamm geführt werden, werden wie im alten
        POS nur im Journal erfasst (z. B. frei hinzugefügte Posten).
        """
        with storage.transaction():
            for it in items:
                if float(it.get('preis') or 0) < 0:
                    continue
                menge = self._menge(it.get('menge'))
                name = str(it.get('name') or '')
                if not name:
                    raise ValueError('Bonposition ohne Artikelbezeichnung')
                art, rev = self.repository.hole(name)
                ek = float(art.get('ek_preis') or 0) if art else 0.0
                if art and art.get('bestand') is not None:
                    bo = self._bestand(art)
                    vorher = bo.get(str(ort_id), 0.0)
                    if vorher + 1e-8 < menge:
                        raise ValueError(f'Nicht genügend Bestand: {name}')
                    bo[str(ort_id)] = round(max(0.0, vorher - menge), 4)
                    art['bestand_orte'] = bo
                    art['bestand'] = round(sum(bo.values()), 4)
                    self.repository.aendern(name, art, rev)
                ort_name = next((o.get('name', '') for o in self._orte()
                                 if str(o['id']) == str(ort_id)), '')
                self._journal('Verkauf (Kasse)', name, -menge, ek, info,
                              ort_name, benutzer)

    def storno_rueckbuchen(self, items, ort_id='hl', info='Storno',
                          benutzer='System'):
        """Storno mit gezielten Artikeländerungen und einem SQL-Commit.

        Keine Ganzlisten-Speicherung; ein Journalfehler macht die gesamte
        Korrektur rückgängig. Freitext/negative Positionen werden wie bisher
        ignoriert, unbegrenzte Bestände bleiben unverändert.
        """
        from collections import defaultdict
        delta = defaultdict(float)
        for it in items:
            if it.get('text') == 'Freitext' or not str(it.get('name') or '').strip():
                continue
            if float(it.get('preis') or 0) < 0:
                continue
            delta[str(it['name'])] += self._menge(it.get('menge'))
        ort_name = next((x.get('name', '') for x in self._orte()
                         if str(x.get('id')) == str(ort_id)), '')
        with storage.transaction():
            aktualisiert = []
            for name, menge in delta.items():
                art, rev = self.repository.hole(name)
                if not art or art.get('bestand') is None:
                    continue
                bo = self._bestand(art)
                bo[str(ort_id)] = round(bo.get(str(ort_id), 0.0) + menge, 4)
                art['bestand_orte'] = bo
                art['bestand'] = round(sum(bo.values()), 4)
                self.repository.aendern(name, art, rev)
                self._journal('Storno', name, menge,
                              float(art.get('ek_preis') or 0),
                              info, ort_name, benutzer)
                aktualisiert.append(name)
            return aktualisiert

    def gruppen_korrektur(self, name, delta, ort_id, info='POS-Gruppe'):
        if not delta:
            return
        typ = 'Verkauf (Kasse)' if delta < 0 else 'Korrektur (Kasse)'
        ort_name = next((o.get('name', '') for o in self._orte()
                         if str(o['id']) == str(ort_id)), '')
        # Freie Positionen bleiben wie bisher journalfähig, ohne einen
        # künstlichen Artikel im Stamm zu erzeugen.
        with storage.transaction():
            if self.repository.hole(name)[0] is None:
                self._journal(typ, name, float(delta), 0.0, info, ort_name)
                return
            return self.bewegung(name, delta, ort_id, typ=typ,
                                 info=info, ort_name=ort_name)
