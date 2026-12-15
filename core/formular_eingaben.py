"""Gemeinsame, Qt-unabhängige Eingabe- und Pflichtfeldregeln.

Alte Dokumenttypen bleiben kompatibel: nicht gesetzte Pflichtfeld-Optionen
bedeuten weiterhin das bisherige Verhalten, keine impliziten Pflichtfelder.
"""
from __future__ import annotations

from datetime import datetime

STANDARD_PFLICHTFELDER = {
    'empfaenger.name': 'Empfänger: Name',
    'empfaenger.adresse': 'Empfänger: Adresse',
    'empfaenger.email': 'Empfänger: E-Mail',
    'beleg.betreff': 'Betreff',
    'beleg.positionen': 'Mindestens eine Position',
    'beleg.leistungsdatum': 'Liefer-/Leistungsdatum (Rechnung)',
    'zahlung.methode': 'Zahlungsmethode',
}


def normalisiere_datum(eingabe):
    """TTMMJJJJ, TT.MM.JJJJ und YYYY-MM-DD -> TT.MM.JJJJ, sonst ''."""
    text = str(eingabe or '').strip()
    if not text:
        return ''
    digits = ''.join(c for c in text if c.isdigit())
    if len(digits) == 8:
        if text[:4].isdigit() and '-' in text and text[4:5] == '-':
            digits = digits[6:8] + digits[4:6] + digits[:4]
        text = f'{digits[:2]}.{digits[2:4]}.{digits[4:]}'
    for fmt in ('%d.%m.%Y',):
        try:
            return datetime.strptime(text, fmt).strftime(fmt)
        except ValueError:
            pass
    return ''


def fehlende_standardfelder(cfg, eingaben):
    """Liefert die Beschriftungen aller vom Nutzer erzwungenen Standardfelder."""
    pflicht = (cfg or {}).get('formular_pflicht_standard') or []
    return [STANDARD_PFLICHTFELDER[key] for key in pflicht
            if key in STANDARD_PFLICHTFELDER
            and not bool(eingaben.get(key))]


def zahlungsregel(cfg, methode):
    """Konfiguration pro Zahlungsmethode; Überweisung hat einen Default."""
    regeln = (cfg or {}).get('zahlungs_detail_regeln') or {}
    regel = regeln.get(methode) if isinstance(regeln, dict) else None
    if isinstance(regel, dict):
        return {'konto': bool(regel.get('konto')), 'girocode': bool(regel.get('girocode'))}
    return {'konto': methode == 'Überweisung',
            'girocode': methode == 'Überweisung'}
