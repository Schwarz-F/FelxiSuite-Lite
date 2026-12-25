"""Gutscheinverkauf und -einlösung; unabhängig von UI und TSESimulation."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from core import storage


_CENT = Decimal('0.01')


def _geld(wert):
    try:
        result = Decimal(str(wert))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Ungültiger Gutscheinbetrag') from None
    if not result.is_finite() or result <= 0 or result >= Decimal('1e14'):
        raise ValueError('Gutscheinbetrag muss positiv und endlich sein')
    gerundet = result.quantize(_CENT, rounding=ROUND_HALF_UP)
    if gerundet <= 0 or result != gerundet:
        raise ValueError('Gutscheinbetrag muss centgenau und mindestens 0,01 EUR sein')
    return gerundet


def _position_pruefen(item, betrag, verkauf):
    # Historische reine Journalaufrufe ohne Positionsdaten bleiben lesbar.
    # Reale Warenkorbzeilen dürfen jedoch niemals vom Journalbetrag abweichen.
    if "menge" not in item and "preis" not in item:return
    try:menge=Decimal(str(item.get("menge")));preis=Decimal(str(item.get("preis")))
    except (InvalidOperation,TypeError,ValueError):raise ValueError("Ungültige Gutscheinposition") from None
    if not preis.is_finite() or menge != 1 or preis != (betrag if verkauf else -betrag):
        raise ValueError("Gutscheinposition stimmt nicht mit dem Gutscheinbetrag überein")


class GutscheinService:
    def verbuchen(self, items, datum, beleg, zeitpunkt):
        """Mit Bon/Lager/Kasse in ein und derselben SQLite-Transaktion nutzen.

        Kein erneutes Einlösen desselben Belegs; Restbetrag wird beim Commit
        geprüft, nicht nur beim Öffnen des Einlöse-Dialogs.
        """
        with storage.transaction():
            alle = storage.load_gutscheine()
            geaendert = False
            for item in items:
                neu = item.get('gutschein_neu')
                if neu and item.get('gutschein_einloesung'):raise ValueError('Gutscheinposition darf nur einen Vorgang enthalten')
                if neu:
                    code = str(neu.get('code') or '').strip()
                    if not code:
                        raise ValueError('Gutscheincode fehlt')
                    if any(str(g.get('code', '')).casefold() == code.casefold()
                           for g in alle):
                        raise ValueError('Gutscheincode ist bereits vorhanden')
                    wert = _geld(neu.get('wert'))
                    _position_pruefen(item,wert,True)
                    alle.append({'code': code, 'wert': float(wert),
                                 'eingeloest': 0.0, 'status': 'aktiv',
                                 'verkauft_am': datum, 'beleg': beleg})
                    geaendert = True
                einl = item.get('gutschein_einloesung')
                if einl:
                    code = str(einl.get('code') or '').strip()
                    treffer = [g for g in alle if str(g.get('code') or '').casefold() == code.casefold()]
                    if len(treffer) != 1:
                        raise ValueError('Gutschein nicht eindeutig oder nicht vorhanden')
                    g = treffer[0]
                    if g.get('status') != 'aktiv':
                        raise ValueError('Gutschein ist nicht mehr aktiv')
                    if any(str(v.get('beleg') or '') == str(beleg)
                           for v in g.get('verlauf', [])):
                        raise ValueError('Gutschein wurde für diesen Beleg bereits eingelöst')
                    betrag = _geld(einl.get('betrag'))
                    _position_pruefen(item,betrag,False)
                    wert = _geld(g.get('wert'))
                    verbraucht = Decimal(str(g.get('eingeloest') or 0))
                    if not verbraucht.is_finite() or verbraucht < 0 or verbraucht > wert or verbraucht != verbraucht.quantize(_CENT):
                        raise ValueError('Gutschein weist ungültigen Verbrauch auf')
                    if betrag > wert - verbraucht + Decimal('0.00001'):
                        raise ValueError('Gutscheinrestbetrag reicht nicht mehr aus')
                    g['eingeloest'] = float((verbraucht + betrag).quantize(_CENT))
                    if Decimal(str(g['eingeloest'])) >= wert:
                        g['status'] = 'verbraucht'
                    g.setdefault('verlauf', []).append({
                        'zeit': zeitpunkt, 'betrag': float(betrag), 'beleg': beleg})
                    geaendert = True
            if geaendert:
                storage.save_gutscheine(alle)
            return geaendert
