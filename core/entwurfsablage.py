"""Nebenwirkungsfreie Verwaltung von Dokumententwürfen.

Auf Entwürfe werden absichtlich weder Signierung noch Lager- oder
Rechnungsbuchungen angewandt. Das Speichern selbst erfolgt beim Aufrufer
über dieselbe zentrale Belegablage wie bei regulären Dokumenten.
"""
from __future__ import annotations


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
    is_draft = orig.get('entwurf') or orig.get('status') == 'entwurf'
    original_id = orig.get('id')
    index = next((i for i, rec in enumerate(aktuelle)
                  if is_draft and original_id and rec.get('id') == original_id), None)
    if index is not None:
        draft['id'] = aktuelle[index]['id']
        draft['rechnungsnummer'] = aktuelle[index]['rechnungsnummer']
        aktuelle[index] = draft
        return aktuelle, draft

    base = str(draft.get('rechnungsnummer') or '').strip() or 'DOKUMENT-ENTWURF'
    if not base.endswith('-ENTWURF'):
        base += '-ENTWURF'
    occupied = {str(rec.get('rechnungsnummer') or '') for rec in aktuelle}
    nummer = base
    i = 2
    while nummer in occupied:
        nummer = f'{base}-{i}'
        i += 1
    draft['rechnungsnummer'] = nummer
    aktuelle.append(draft)
    return aktuelle, draft
