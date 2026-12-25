"""Kassenbuch und Bargeldsaldo konsistent verbuchen; Qt-frei.

TSESimulation wird nicht importiert und bleibt unverändert. Die
Kassenbuch-Hashkette wird weiterhin von pos.kassenbuch verwaltet.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import isfinite
from uuid import uuid4

from core import storage
from pos.kassenbuch import kassenbuch_eintrag, load_kassenbuch

def _geld(betrag):
    try:
        zahl = Decimal(str(betrag))
        if not zahl.is_finite() or not isfinite(float(zahl)):
            raise ValueError
        return zahl.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        raise ValueError("Ungültiger Kassenbetrag") from None

def _gespeicherter_status():
    wert = storage._load(storage.KASSE_PATH, "state", None)
    return wert if isinstance(wert, dict) else None

def _oeffnungsschluessel(state):
    return tuple(state.get(k) for k in ("sitzung_id", "geoeffnet_am", "verkaufsort", "terminal_name", "card_only"))



class KassenBuchungsService:
    def verbuchen(self, kassenstatus, offene_buchungen):
        with storage.transaction():
            gespeichert = _gespeicherter_status()
            state = deepcopy(gespeichert if gespeichert is not None else kassenstatus)
            if gespeichert is not None:
                if not state.get("offen") or _oeffnungsschluessel(state) != _oeffnungsschluessel(kassenstatus):
                    raise ValueError("Kasse wurde zwischenzeitlich geschlossen oder gewechselt")
            for kind, betrag, typ, info, bon_nr in offene_buchungen:
                if kind not in ('cash', 'book'):
                    raise ValueError('Ungültige Kassenbuchung')
                geld = _geld(betrag)
                if kind == 'cash':
                    if state.get("card_only"):
                        raise ValueError("Keine Bargeldbuchung in der Kartenzahlungskasse")
                    saldo = _geld(state.get('bargeld') or 0) + geld
                    if saldo < 0:
                        raise ValueError("Nicht genug Bargeld in der Kasse")
                    state['bargeld'] = float(saldo)
                    storage.save_kasse_state(state)
                kassenbuch_eintrag(typ, float(geld), state.get('bargeld', 0),
                                   info, bon_nr=bon_nr)
        return state


class KassenLifecycleService:
    """Öffnung, Bargeldbewegung und Z-Bericht unter derselben Schreibsperre."""

    @staticmethod
    def snapshot():
        with storage.transaction():
            buch = load_kassenbuch()
            return (str(storage.data_dir()), storage.load_kasse_state(),
                    buch[-1].get("hash") if buch else None)

    @staticmethod
    def _pruefen(erwartet):
        aktuell = KassenLifecycleService.snapshot()
        if aktuell != erwartet:
            raise ValueError("Kassenstand wurde zwischenzeitlich geändert. Bitte erneut öffnen und zählen.")
        return aktuell[1]

    def oeffnen(self, erwartet, state, info, zaehlung):
        with storage.transaction():
            alt = self._pruefen(erwartet)
            if alt.get("offen"):
                raise ValueError("Kasse ist bereits geöffnet")
            saldo = _geld(state.get("bargeld", 0))
            if saldo < 0 or (state.get("card_only") and saldo):
                raise ValueError("Ungültiger Anfangsbestand")
            neu = {**alt, **state, "offen": True, "sitzung_id": uuid4().hex,
                   "bargeld": float(saldo)}
            storage.save_kasse_state(neu)
            kassenbuch_eintrag("Öffnung", float(saldo), float(saldo), info,
                               stueckelung=zaehlung)
            return neu

    def bewegung(self, erwartet, typ, betrag, grund, zaehlung):
        with storage.transaction():
            state = self._pruefen(erwartet)
            if not state.get("offen") or state.get("card_only"):
                raise ValueError("Bargeldkasse ist nicht geöffnet")
            geld = _geld(betrag)
            if typ not in ("Einlage", "Entnahme") or geld <= 0 or not grund.strip():
                raise ValueError("Ungültige Bargeldbewegung")
            delta = -geld if typ == "Entnahme" else geld
            saldo = _geld(state.get("bargeld", 0)) + delta
            if saldo < 0:
                raise ValueError("Nicht genug Bargeld in der Kasse")
            state["bargeld"] = float(saldo)
            kassenbuch_eintrag(typ, float(delta), float(saldo), grund,
                               stueckelung=zaehlung)
            storage.save_kasse_state(state)
            return state

    def abschliessen(self, erwartet, bericht, info, zaehlung):
        with storage.transaction():
            state = self._pruefen(erwartet)
            if not state.get("offen"):
                raise ValueError("Kasse ist bereits geschlossen")
            soll = _geld(state.get("bargeld", 0))
            ist = _geld(bericht["ist"])
            diff = ist - soll
            if ist < 0 or _geld(bericht["soll"]) != soll or _geld(bericht["differenz"]) != diff:
                raise ValueError("Ungültige Abschlussbeträge")
            if state.get("card_only") and (soll or ist):
                raise ValueError("Ungültiger Bargeldbestand der Kartenzahlungskasse")
            if diff and not str(bericht.get("differenz_grund") or "").strip():
                raise ValueError("Differenz muss erläutert werden")
            abschluesse = storage.load_abschluesse()
            nr = max((int(a.get("nr") or 0) for a in abschluesse), default=0) + 1
            neu = {**bericht, "nr": nr}
            kassenbuch_eintrag("Abschluss (Z-Bericht)", 0.0, float(ist),
                               f"Z{nr}: {info}", stueckelung=zaehlung)
            storage.save_abschluesse(abschluesse + [neu])
            storage.save_kasse_state({**state, "offen": False, "card_only": False,
                                      "bargeld": 0.0, "geoeffnet_am": None,
                                      "sitzung_id": None, "verkaufsort": None,
                                      "terminal": None, "terminal_name": None,
                                      "oeffnung_zaehlung": {}})
            return neu
