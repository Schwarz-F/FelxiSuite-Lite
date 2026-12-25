"""Configurable, repeatable additional travel services.

The ``leistung1.*`` fields are the user-editable prototype in the document
form designer. The runtime repeats that schema for any number of services.
No external provider, pricing or booking status is inferred.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from core.reisevergleich import _display_date, _money

LEISTUNG_KEY = re.compile(r'^leistung([1-9][0-9]*)\.([a-zA-Z_][a-zA-Z_0-9]*)$')
DEFAULT_ARTEN = (
    'Flug', 'Mietwagen', 'Aktivität', 'Transfer', 'Bahn', 'Fernbus',
    'Fähre', 'Eintritt / Ticket', 'Reiseversicherung', 'Sonstiges',
)


def leistungs_ids(values, include_empty=False):
    result = set()
    for key, value in (values or {}).items():
        match = LEISTUNG_KEY.fullmatch(str(key))
        if match and (include_empty or value):
            result.add(int(match.group(1)))
    if include_empty:
        try:
            stored = json.loads((values or {}).get('reise.leistungs_ids', '[]'))
            if isinstance(stored, list):
                result.update(value for value in stored if type(value) is int and 0 < value < 1000000)
        except (TypeError, ValueError):
            pass
    return sorted(result)


def leistungs_felder():
    """One freely editable base schema; categories and extra fields aren't fixed."""
    fields = [
        ('art', 'Leistungsart', 'Auswahl'),
        ('titel', 'Bezeichnung / Angebot', 'Text'),
        ('anbieter', 'Anbieter', 'Text'),
        ('link', 'Angebotslink / Quelle', 'Text'),
        ('beginn', 'Beginn / Abholung', 'Datum'),
        ('beginn_zeit', 'Uhrzeit Beginn / Abholung', 'Uhrzeit'),
        ('ende', 'Ende / Rückgabe', 'Datum'),
        ('ende_zeit', 'Uhrzeit Ende / Rückgabe', 'Uhrzeit'),
        ('von', 'Startort / Abholort / Abflughafen', 'Text'),
        ('nach', 'Zielort / Rückgabeort / Zielflughafen', 'Text'),
        ('teilnehmer', 'Reisende / Personen', 'Text'),
        ('flugnummer', 'Flugnummer / Verbindung', 'Text'),
        ('gepaeck', 'Gepäck / Tarif', 'Text'),
        ('fahrzeug', 'Fahrzeugklasse / Modell', 'Text'),
        ('kaution', 'Kaution / Selbstbeteiligung', 'Text'),
        ('treffpunkt', 'Treffpunkt / Eintritt', 'Text'),
        ('preis_wert', 'Angebotspreis', 'Text'),
        ('preis_typ', 'Preisart', 'Auswahl'),
        ('waehrung', 'Währung', 'Auswahl'),
        ('im_hotelpreis', 'Bereits im Hotelpreis enthalten', 'Ja/Nein'),
        ('status', 'Buchungs- / Angebotsstatus', 'Auswahl'),
        ('details', 'Enthaltene Leistungen / Beschreibung', 'Mehrzeilig'),
        ('bedingungen', 'Storno / Umbuchung / Bedingungen', 'Mehrzeilig'),
        ('notiz', 'Eigene Hinweise / Vergleich', 'Mehrzeilig'),
    ]
    return fields


def standard_leistungsfelder():
    options = {
        'art': ','.join(DEFAULT_ARTEN),
        'preis_typ': 'Gesamtpreis,Preis pro Person,Preis pro Tag,Referenzpreis',
        'waehrung': 'EUR,USD,GBP,CHF,CZK',
        'status': 'Unverbindlich / prüfen,Angefragt,Angebot liegt vor,Reserviert,Gebucht,Storniert',
    }
    conditions = {
        'flugnummer': ['Flug'], 'gepaeck': ['Flug'],
        'fahrzeug': ['Mietwagen'], 'kaution': ['Mietwagen'],
        'treffpunkt': ['Aktivität', 'Eintritt / Ticket'],
    }
    result = []
    for key, label, typ in leistungs_felder():
        field = {'key': f'leistung1.{key}', 'label': label, 'typ': typ, 'tab': 'Zusatzleistungen'}
        if key in options:
            field['optionen'] = options[key]
        if key in conditions:
            field['sichtbar_wenn'] = {'feld': 'leistung1.art', 'werte': conditions[key]}
        result.append(field)
    return result


def ergaenze_zusatzleistungen(cfg):
    """One-time additive migration, never restore a field the user later removes."""
    from core.reiseoptionen import ist_reiseformular
    if not ist_reiseformular(cfg):
        return False
    try:
        version = int(cfg.get('reiseoptionen_version', 0) or 0)
    except (ValueError, TypeError):
        version = 0
    if version >= 7:
        return False
    tabs, fields = cfg.get('formular_tabs'), cfg.get('formular_felder')
    if not isinstance(tabs, list) or not isinstance(fields, list):
        return False
    titles = {t.get('titel') for t in tabs if isinstance(t, dict)}
    existing = {f.get('key') for f in fields if isinstance(f, dict)}
    defaults = standard_leistungsfelder()
    missing = [f for f in defaults if f['key'] not in existing]
    if missing:
        fields.extend(missing)
    if 'Zusatzleistungen' not in titles:
        tabs.append({'titel': 'Zusatzleistungen', 'bereiche': []})
    # Existing user fields and tabs are left alone; one-time migration marker.
    cfg['reiseoptionen_version'] = 7
    return True


def zusatzleistungen(values):
    """Normalize actual entries for PDF/Word without inventing prices or bookings."""
    values = values or {}
    result = []
    for ident in leistungs_ids(values):
        prefix = f'leistung{ident}.'
        get = lambda key: values.get(prefix + key, '')
        art = str(get('art') or 'Sonstiges').strip()
        titel = str(get('titel') or '').strip()
        anbieter = str(get('anbieter') or '').strip()
        link = str(get('link') or '').strip()
        preis_raw = str(get('preis_wert')).strip() if get('preis_wert') is not None else ''
        if not any((titel, anbieter, link, preis_raw, get('beginn'), get('ende'),
                    get('von'), get('nach'), get('details'), get('notiz'))):
            continue
        currency = str(get('waehrung') or 'EUR').strip().upper()
        price, _ = _money(preis_raw, currency)
        preis_typ = str(get('preis_typ') or 'Gesamtpreis').strip()
        beginn = _display_date(get('beginn'))
        ende = _display_date(get('ende'))
        zeitraum = ' – '.join(x for x in (beginn, ende) if x) or 'Datum offen'
        uhrzeiten = ' – '.join(str(get(x) or '').strip() for x in ('beginn_zeit', 'ende_zeit') if get(x))
        if uhrzeiten:
            zeitraum += ' · ' + uhrzeiten
        inklusive = get('im_hotelpreis') is True or str(get('im_hotelpreis')).strip().casefold() in ('ja', 'true', '1')
        result.append({
            'id': ident, 'nummer': len(result) + 1, 'art': art,
            'titel': titel or art, 'anbieter': anbieter, 'link': link,
            'beginn': beginn, 'ende': ende, 'zeitraum': zeitraum,
            'von': str(get('von') or '').strip(), 'nach': str(get('nach') or '').strip(),
            'teilnehmer': str(get('teilnehmer') or '').strip(),
            'flugnummer': str(get('flugnummer') or '').strip(),
            'gepaeck': str(get('gepaeck') or '').strip(),
            'fahrzeug': str(get('fahrzeug') or '').strip(),
            'kaution': str(get('kaution') or '').strip(),
            'treffpunkt': str(get('treffpunkt') or '').strip(),
            'preis': price, 'preis_typ': preis_typ, 'waehrung': currency,
            'preis_anzeige': ('Im Hotelpreis enthalten' if inklusive else
                              f'{price} · {preis_typ}' if price else 'Preis offen'),
            'inklusive': inklusive,
            'status': str(get('status') or 'Unverbindlich / prüfen').strip(),
            'details': str(get('details') or '').strip(),
            'bedingungen': str(get('bedingungen') or '').strip(),
            'notiz': str(get('notiz') or '').strip(),
        })
    return result


def ergaenze_reisegesamtpreis(cfg, *, standard_reiseplanung=False):
    """One-time addition, never restore end-user deleted total fields later."""
    from core.reiseoptionen import ist_reiseformular
    if not ist_reiseformular(cfg):
        return False
    try:
        version = int(cfg.get('reiseoptionen_version', 0) or 0)
    except (TypeError, ValueError):
        version = 0
    if version >= 8:
        return False
    tabs = cfg.get('formular_tabs')
    fields = cfg.get('formular_felder')
    if isinstance(tabs, list) and isinstance(fields, list):
        titles = {tab.get('titel') for tab in tabs if isinstance(tab, dict)}
        tab = 'Reisedaten' if 'Reisedaten' in titles else 'Allgemein'
        existing = {field.get('key') for field in fields if isinstance(field, dict)}
        for key, label in (
                ('reise.gesamt_hotel_nr', 'Hoteloption für Gesamtsumme (Nr. aus Hotelvergleich)'),
                ('reise.gesamtpreis', 'Gesamtpreis der Reise (manuell, optional)')):
            if key not in existing:
                fields.append({'key': key, 'label': label, 'typ': 'Text', 'tab': tab})
    # 'entwurf' was the former default even for a completed travel document.
    # Keep any other custom status. Preserve the old value for transparency.
    if standard_reiseplanung and cfg.get('status_neu') == 'entwurf':
        cfg['_reise_status_neu_vor_v8'] = 'entwurf'
        cfg['status_neu'] = 'ausgestellt'
    cfg['reiseoptionen_version'] = 8
    return True
