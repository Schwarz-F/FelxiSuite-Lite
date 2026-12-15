"""Kassenbuch und Bargeldsaldo konsistent verbuchen; Qt-frei.

TSESimulation wird nicht importiert und bleibt unverändert. Die
Kassenbuch-Hashkette wird weiterhin von pos.kassenbuch verwaltet.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from core import storage
from pos.kassenbuch import kassenbuch_eintrag


class KassenBuchungsService:
    def verbuchen(self, kassenstatus, offene_buchungen):
        state = deepcopy(kassenstatus)
        with storage.transaction():
            for kind, betrag, typ, info, bon_nr in offene_buchungen:
                if kind not in ('cash', 'book'):
                    raise ValueError('Ungültige Kassenbuchung')
                try:
                    geld = Decimal(str(betrag))
                except (InvalidOperation, TypeError, ValueError):
                    raise ValueError('Ungültiger Kassenbetrag') from None
                if not geld.is_finite():
                    raise ValueError('Nicht endlicher Kassenbetrag')
                if kind == 'cash':
                    alt = Decimal(str(state.get('bargeld') or 0))
                    if not alt.is_finite():
                        raise ValueError('Ungültiger Bargeldsaldo')
                    state['bargeld'] = float(round(alt + geld, 2))
                    storage.save_kasse_state(state)
                kassenbuch_eintrag(typ, float(geld), state.get('bargeld', 0),
                                   info, bon_nr=bon_nr)
        return state
