"""Validierung direkter Positionsbearbeitung, ohne Qt- oder Datenbank-Abhängigkeit.

Wird vom Rechnungseditor, Kassenbon, Lieferschein und großen
Positionseditor genutzt. Es werden nur vorhandene Felder geändert;
bei ungültigen Zahlen bleibt der ursprüngliche Datensatz unverändert.
"""
from __future__ import annotations

import math

TEXTFELDER = frozenset(("name", "artikelnr", "beschreibung"))
ZAHLENFELDER = frozenset(("menge", "preis", "mwst"))


def positions_zahl(text: str, extras: str = "") -> float:
    """Komma-Dezimalzahlen inkl. optionaler EUR/%-Suffixe lesen."""
    wert = str(text)
    for zeichen in extras:
        wert = wert.replace(zeichen, "")
    zahl = float(wert.strip().replace(",", "."))
    if not math.isfinite(zahl):
        raise ValueError("Keine endliche Zahl")
    return zahl


def position_aendern(position: dict, feld: str | None, eingabe: str) -> bool:
    """Eine Zelle atomar übernehmen; False bei unzulässiger Eingabe.

    Wie bisher darf ein Preis negativ sein (Rabattposition), die Menge
    muss aber positiv sein. Leere Textfelder bleiben erlaubt.
    """
    if feld in TEXTFELDER:
        position[feld] = str(eingabe).strip()
        return True
    if feld not in ZAHLENFELDER:
        return False
    if feld == "preis" and not str(eingabe).strip():
        position[feld] = 0.0  # Leeres Preisfeld = reine Textposition
        position['preis_eingegeben'] = False
        return True
    try:
        zahl = positions_zahl(eingabe, "EUR" if feld == "preis" else
                                     "%" if feld == "mwst" else "")
    except (TypeError, ValueError):
        return False
    if feld == "menge" and zahl <= 0:
        return False
    if feld == "mwst" and zahl < 0:
        return False
    position[feld] = zahl
    if feld == 'preis':
        position['preis_eingegeben'] = True
    return True


def ist_textposition(position):
    """Text-/Bemerkungszeilen ohne Preis: im Druck keine Mengen/Beträge."""
    try:
        preis = float(position.get('preis') or 0)
    except (ValueError, TypeError):
        return False
    return preis == 0 and not position.get('preis_eingegeben') and (bool(position.get('leerzeile'))
                           or position.get('text') == 'Freitext'
                           or (not position.get('aus_lager')
                               and not position.get('artikelnr')))


def position_aus_dialog(name, beschreibung, menge_text, preis_text,
                        mwst_text, artikel=None):
    """Neue Artikel- oder Bemerkungsposition; leere Mengen/Preise = Text.

    Ein ausdrücklich angegebener Nullpreis bleibt eine normale
    Preisposition. Leere Mengen bei einem Preis bedeuten 1 Stück.
    """
    name = str(name or '').strip()
    beschreibung = str(beschreibung or '').strip()
    if not (name or beschreibung):
        raise ValueError('Bitte Artikel oder Bemerkung eingeben.')
    menge_text = str(menge_text or '').strip()
    preis_text = str(preis_text or '').strip()
    if not preis_text and not menge_text:
        return {'name': name, 'beschreibung': beschreibung,
                'leerzeile': True, 'menge': 1.0, 'preis': 0.0,
                'mwst': 0.0, 'aus_lager': False, 'art': 'Text'}
    if not preis_text:
        raise ValueError('Bitte für eine Mengenposition einen Preis eingeben, '
                         'oder Menge und Preis für eine reine Bemerkung leeren.')
    try:
        menge = positions_zahl(menge_text) if menge_text else 1.0
        preis = positions_zahl(preis_text, 'EUR')
        mwst = positions_zahl(mwst_text, '%')
    except (TypeError, ValueError):
        raise ValueError('Menge, Preis und MwSt müssen gültige Zahlen sein.') from None
    if menge <= 0:
        raise ValueError('Die Menge muss größer als null sein.')
    if mwst < 0:
        raise ValueError('Der Steuersatz darf nicht negativ sein.')
    art = dict(artikel or {})
    art_ware = art.get('art')
    if art_ware not in ('Ware', 'Dienstleistung'):
        art_ware = 'Ware'
    return {'name': name, 'artikelnr': art.get('artikelnr', ''),
            **({'artikel_id': art['id']} if art.get('id') else {}),
            'beschreibung': beschreibung, 'menge': menge, 'preis': preis,
            'mwst': mwst, 'aus_lager': bool(artikel), 'art': art_ware,
            'preis_eingegeben': True}
