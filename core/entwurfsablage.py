"""Nebenwirkungsfreie Verwaltung von Dokumententwürfen.

Auf Entwürfe werden absichtlich weder Signierung noch Lager- oder
Rechnungsbuchungen angewandt. Das Speichern selbst erfolgt beim Aufrufer
über dieselbe zentrale Belegablage wie bei regulären Dokumenten.
"""
from __future__ import annotations

import re

# Collision suffixes are produced by entwurf_einfuegen/freie_stapelnummer.
# Only a terminal marker on an explicitly identified draft is reserved.
_MARKER = re.compile(r"-ENTWURF(?:-([2-9]|[1-9][0-9]+))?$")


def ist_entwurf(record):
    return bool(record and record.get('status') not in ('storniert', 'abgebrochen')
                and (record.get('entwurf') or record.get('status') == 'entwurf'))


def entwurfsnummer(nummer):
    nummer = str(nummer or '').strip()
    return nummer if _MARKER.search(nummer) else nummer + '-ENTWURF'


def ohne_entwurfsmarker(nummer):
    """Only the reserved terminal suffix; never remove text in the middle."""
    nummer = str(nummer or '').strip()
    match = _MARKER.search(nummer)
    if match is None:
        return nummer
    return nummer[:match.start()] + ('-' + match.group(1) if match.group(1) else '')


def hat_signatur(record):
    """A signed/archived receipt is not a freely renumberable draft."""
    return any(value for key, value in (record or {}).items()
               if key in ('tse', 'signatur', 'signaturdaten', 'signed_at', 'kasse') or key.startswith('tse_'))


def finale_entwurfsnummer(nummer, records, original):
    """Resolve a proposed final number, refusing conflicts before committing.

    Call only for a proven draft; the actual current record is excluded by
    object identity, not just its number or company name.
    """
    if not ist_entwurf(original):
        raise ValueError('Nur ein Entwurf kann fertiggestellt werden.')
    if hat_signatur(original):
        raise ValueError('Ein signierter Beleg darf nicht umnummeriert werden.')
    final = ohne_entwurfsmarker(nummer)
    if not final or _MARKER.search(final) or any(
            rec is not original and rec.get('rechnungsnummer') == final for rec in records):
        raise ValueError('Bitte eine freie Belegnummer ohne Entwurfszusatz für die Ausgabe eingeben.')
    return final


def entwurf_einfuegen(belege, entwurf, original=None):
    """(neue Belegliste, Entwurf) ohne Änderung vorhandener Datensätze.

    Eine ausgestellte Rechnung/Auftrag wird immer beibehalten; dafür
    entsteht eine eigenständige, konfliktfreie Entwurfsnummer. Nur ein
    tatsächlich vorhandener Entwurf derselben ID darf ersetzt werden.
    """
    aktuelle = list(belege)
    draft = dict(entwurf)
    draft['entwurf'] = True
    draft['status'] = 'entwurf'
    orig = original or {}
    is_draft = ist_entwurf(orig)
    original_id = orig.get('id')
    index = next((i for i, rec in enumerate(aktuelle)
                  if is_draft and original_id and rec.get('id') == original_id), None)
    if index is not None:
        draft['id'] = aktuelle[index]['id']
        draft['rechnungsnummer'] = aktuelle[index]['rechnungsnummer']
        if draft.get('typ') == 'Bestellung':
            draft['bestellnr'] = draft['rechnungsnummer']
        aktuelle[index] = draft
        return aktuelle, draft

    base = str(draft.get('rechnungsnummer') or '').strip() or 'DOKUMENT-ENTWURF'
    base = entwurfsnummer(ohne_entwurfsmarker(base))
    occupied = {str(rec.get('rechnungsnummer') or '') for rec in aktuelle}
    nummer = base
    i = 2
    while nummer in occupied:
        nummer = f'{base}-{i}'
        i += 1
    draft['rechnungsnummer'] = nummer
    if draft.get('typ') == 'Bestellung':
        draft['bestellnr'] = nummer
    aktuelle.append(draft)
    return aktuelle, draft
