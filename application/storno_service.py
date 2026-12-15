"""Transaktionsgrenze für Belegstorno und lokale Lager-Rückbuchung.

Druck und PDF sind bewusst NICHT Teil der Buchungstransaktion und werden
vom aufrufenden UI erst nach erfolgreichem Commit angestoßen.
"""
from __future__ import annotations

from core import storage
from core.normalized_store import _digest
from application.berechtigungen import FachlicheBerechtigung


class StornoKonflikt(ValueError):
    """Der Beleg wurde bereits storniert oder widerspricht dem Datenbestand."""


class StornoService:
    def __init__(self, session=None):
        self._rechte = FachlicheBerechtigung(session)

    def buchen(self, belege, original, stornodatensatz, bestand_rueckbuchen=None):
        """Beleg + optionalen Lagerzugang atomar speichern.

        ``belege``/``original`` sind die schon existierenden UI-Datenobjekte;
        ein Fehler stellt auch deren ursprünglichen Zustand wieder her.
        """
        self._rechte.erfordern('akt_storno')
        nummer = str(original.get("rechnungsnummer") or "")
        if not nummer:
            raise StornoKonflikt("Storno erfordert eine Belegnummer")
        if original.get("status") in ("storniert", "abgebrochen"):
            raise StornoKonflikt(f"Beleg {nummer} ist bereits beendet")
        if original not in belege:
            raise StornoKonflikt("Der ausgewählte Beleg ist nicht in der Belegliste")
        original_status = original.get("status")
        original_hat_status = "status" in original
        try:
            with storage.transaction():
                persistiert = storage.load_belege()
                if _digest(persistiert) != _digest(belege):
                    raise StornoKonflikt('Belegliste wurde zwischenzeitlich geändert')
                # Bereits vorhandene Stornierungen auf Datenbankebene prüfen;
                # so wird auch ein Doppelklick/erneuter GUI-Aufruf erkannt.
                if any(str(r.get("storno_fuer") or "") == nummer
                       for r in persistiert):
                    raise StornoKonflikt(f"Für {nummer} existiert bereits eine Stornierung")
                alter_beleg = next((r for r in persistiert
                                    if r.get("rechnungsnummer") == nummer), None)
                if alter_beleg is not None and alter_beleg.get("status") in (
                        "storniert", "abgebrochen"):
                    raise StornoKonflikt(f"Beleg {nummer} wurde bereits bearbeitet")
                original["status"] = "storniert"
                belege.append(stornodatensatz)
                storage.save_belege(belege)
                if bestand_rueckbuchen is not None:
                    bestand_rueckbuchen(original.get("items", []))
        except BaseException:
            if stornodatensatz in belege:
                belege.remove(stornodatensatz)
            if original_hat_status:
                original["status"] = original_status
            else:
                original.pop("status", None)
            raise
        return stornodatensatz

    def massen_buchen(self, belege, paare, bestand_rueckbuchen=None):
        """Mehrere reine Belegstornos als *ein* atomarer Geschäftsfall.

        Jeder Eintrag in ``paare`` ist (Original, Stornodatensatz). Eine
        optionale Lagerfunktion erhält die Items des Originals. Die Ausgabe
        (PDF/Bon) darf erst NACH dieser Methode ausgelöst werden.
        """
        self._rechte.erfordern('akt_storno')
        paare = list(paare)
        if not paare:
            return []
        nummern = [str(o.get('rechnungsnummer') or '') for o, _s in paare]
        if not all(nummern) or len(set(nummern)) != len(nummern):
            raise StornoKonflikt('Doppelte oder fehlende Belegnummern im Massenstorno')
        if any(o not in belege or o.get('status') in ('storniert', 'abgebrochen')
               for o, _s in paare):
            raise StornoKonflikt('Mindestens ein Originalbeleg ist nicht stornierbar')
        if any(s.get('storno_fuer') != n or not s.get('id')
               for n, (_o, s) in zip(nummern, paare)):
            raise StornoKonflikt('Stornodatensatz hat eine unpassende Referenz')
        stati = [(o, 'status' in o, o.get('status')) for o, _s in paare]
        neue = [s for _o, s in paare]
        try:
            with storage.transaction():
                disk = storage.load_belege()
                if _digest(disk) != _digest(belege):
                    raise StornoKonflikt('Belegliste wurde zwischenzeitlich geändert')
                # Gleichzeitig geänderte Originale und andere Stornos erkennen.
                for nr, (original, _s) in zip(nummern, paare):
                    gespeichert = next((x for x in disk
                                        if str(x.get('rechnungsnummer') or '') == nr), None)
                    if (gespeichert is None or
                        _digest(gespeichert) != _digest(original) or
                        any(str(x.get('storno_fuer') or '') == nr for x in disk)):
                        raise StornoKonflikt(f'Beleg {nr} wurde zwischenzeitlich geändert')
                if any(s.get('rechnungsnummer') in
                       {r.get('rechnungsnummer') for r in disk} for s in neue):
                    raise StornoKonflikt('Stornobelegnummer bereits vergeben')
                for original, storno in paare:
                    original['status'] = 'storniert'
                    belege.append(storno)
                storage.save_belege(belege)
                if bestand_rueckbuchen is not None:
                    for original, _storno in paare:
                        bestand_rueckbuchen(original.get('items', []))
        except BaseException:
            for original, hat_status, alter_status in stati:
                if hat_status:
                    original['status'] = alter_status
                else:
                    original.pop('status', None)
            for storno in neue:
                if storno in belege:
                    belege.remove(storno)
            raise
        return neue
