"""Flat, editable hotel option snapshots shared by UI and document output."""
import json
import re

HOTEL_KEY = re.compile(r'^hotel([1-9][0-9]*)\.(.+)$')


LEGACY_FIELDS = {
    'link', 'name', 'foto', 'foto_url', 'foto_quelle', 'details', 'angebot', 'bedingungen'
}


def ist_reiseformular(cfg):
    """Travel fields remain available even with a customized output template."""
    if not isinstance(cfg, dict):
        return False
    if cfg.get('reiseplanung_aktiv') is False:
        return False
    if cfg.get('reiseplanung_aktiv') is True or cfg.get('word_layout') == 'reiseplanung':
        return True
    return bool(cfg.get('reiseoptionen_version') and any(
        isinstance(f, dict) and (str(f.get('key', '')).startswith('hotel1.')
                                 or str(f.get('key', '')).startswith('leistung1.'))
        for f in cfg.get('formular_felder', [])))


def hotel_ids(values, include_empty=False):
    result = set()
    for key, value in (values or {}).items():
        match = HOTEL_KEY.fullmatch(str(key))
        if match and (include_empty or value):
            result.add(int(match[1]))
    if include_empty:
        try:
            ids = json.loads((values or {}).get('reise.hotel_ids', '[]'))
            result.update(i for i in ids if isinstance(i, int) and 0 < i < 1_000_000)
        except (ValueError, TypeError):
            pass
    return sorted(result)


def hotel_felder():
    return [
        ('link', 'Hotel-Link', 'Text'),
        ('anbieter', 'Anbieter', 'Text'),
        ('name', 'Hotelname', 'Text'),
        ('empfehlung', 'Empfehlung', 'Ja/Nein'),
        ('foto', 'Hotelfoto', 'Bild'),
        ('foto_url', 'Eigene Foto-URL (optional)', 'Text'),
        ('foto_quelle', 'Fotoquelle', 'Text'),
        ('zimmer', 'Zimmer', 'Text'),
        ('tarif', 'Tarif', 'Text'),
        ('anreise', 'Anreise (dieses Angebot)', 'Datum'),
        ('abreise', 'Abreise (dieses Angebot)', 'Datum'),
        ('naechte', 'Nächte', 'Text'),
        ('personen', 'Personen', 'Text'),
        ('zimmeranzahl', 'Zimmeranzahl', 'Text'),
        ('preis_wert', 'Preis', 'Text'),
        ('preis_typ', 'Preisart', 'Auswahl'),
        ('waehrung', 'Währung', 'Auswahl'),
        ('steuern_gebuehren', 'Steuern / Gebühren', 'Text'),
        ('verpflegung', 'Verpflegung', 'Auswahl'),
        ('kostenlose_stornierung', 'Kostenlose Stornierung', 'Ja/Nein'),
        ('stornierbar_bis', 'Stornierbar bis', 'Datum'),
        ('umbuchbar', 'Umbuchbar', 'Ja/Nein'),
        ('jetzt_zahlen', 'Jetzt zahlen', 'Ja/Nein'),
        ('spaeter_zahlen', 'Später zahlen', 'Ja/Nein'),
        ('nicht_erstattbar', 'Nicht erstattbar', 'Ja/Nein'),
        ('verfuegbarkeit', 'Verfügbarkeit / Status', 'Auswahl'),
        ('kurzbeschreibung', 'Beschreibung / Leistungen', 'Mehrzeilig'),
        ('vergleich_notiz', 'Vergleich / Importnotiz', 'Mehrzeilig'),
        ('import_diagnose', 'Importdiagnose / Quelle', 'Mehrzeilig'),
    ]


def hotel_preisansicht(values, ident):
    """Effective nights and optional arithmetic nightly rate; never modifies form input."""
    from core.reisevergleich import _hotel_nights
    from core.reisegesamtpreis import _price, _format_amount

    prefix = f'hotel{ident}.'
    date_nights, nights = _hotel_nights(
        values.get(prefix + 'anreise') or values.get('reise.beginn'),
        values.get(prefix + 'abreise') or values.get('reise.ende'),
        values.get(prefix + 'naechte'))
    nightly = ''
    if nights and values.get(prefix + 'preis_typ') == 'Gesamtpreis':
        total = _price(values.get(prefix + 'preis_wert'), values.get(prefix + 'waehrung') or 'EUR')
        if total:
            nightly = _format_amount(total[0] / nights, total[1])
    return date_nights, nights, nightly


def _hotel_tab_mapping():
    return {
        'link': 'Hotelangebot', 'anbieter': 'Hotelangebot', 'name': 'Hotelangebot',
        'foto': 'Hotelangebot', 'foto_url': 'Hotelangebot', 'foto_quelle': 'Hotelangebot',
        'zimmer': 'Hotelangebot', 'tarif': 'Hotelangebot',
        'anreise': 'Preis & Reisezeit', 'abreise': 'Preis & Reisezeit', 'naechte': 'Preis & Reisezeit',
        'personen': 'Preis & Reisezeit', 'zimmeranzahl': 'Preis & Reisezeit',
        'preis_wert': 'Preis & Reisezeit', 'preis_typ': 'Preis & Reisezeit', 'waehrung': 'Preis & Reisezeit',
        'steuern_gebuehren': 'Preis & Reisezeit',
        'verpflegung': 'Leistungen', 'kostenlose_stornierung': 'Leistungen', 'stornierbar_bis': 'Leistungen',
        'umbuchbar': 'Leistungen',
        'jetzt_zahlen': 'Leistungen', 'spaeter_zahlen': 'Leistungen', 'nicht_erstattbar': 'Leistungen',
        'verfuegbarkeit': 'Leistungen',
        'kurzbeschreibung': 'Weitere Details', 'vergleich_notiz': 'Weitere Details',
        'import_diagnose': 'Weitere Details',
    }


def _apply_standard_reisevergleich_layout(cfg):
    """Repair legacy travel tabs without discarding configured user fields.

    Some older configurations already declare the new tab title but still
    reference ``Reiseablauf & Angebote`` in their field definitions.  A
    validation failure then made the editor silently omit the four travel
    fields.  Do not replace the complete tab list: user tabs must survive.
    """
    if not ist_reiseformular(cfg):
        return False
    tabs = cfg.get('formular_tabs')
    fields = cfg.get('formular_felder')
    if not isinstance(tabs, list) or not isinstance(fields, list):
        return False
    changed = False
    titles = {str(t.get('titel', '')) for t in tabs if isinstance(t, dict)}
    target = 'Reiseablauf & Hinweise'
    old_titles = ('Reiseablauf & Angebote', 'Reiseablauf und Angebote',
                  'Reiseablauf & Hotelangebote')
    # Prefer an existing, active itinerary tab. If there is none, keep the
    # original title to preserve the original look of customized layouts.
    if target not in titles and any(t in titles for t in old_titles):
        target = next(t for t in old_titles if t in titles)
    itinerary_keys = {'reise.ablauf', 'reise.anreise', 'reise.empfehlung', 'reise.hinweise'}
    for field in fields:
        if not isinstance(field, dict):
            continue
        key = str(field.get('key') or '')
        field_tab = str(field.get('tab') or 'Allgemein')
        if key in itinerary_keys and field_tab not in titles:
            if target not in titles:
                tabs.append({'titel': target, 'bereiche': []})
                titles.add(target)
                changed = True
            field['tab'] = target
            changed = True
        elif field_tab not in titles and key.startswith('hotel1.'):
            # Always retain imported hotel fields, even custom additions.
            option_tab = ('Hotelangebot' if 'Hotelangebot' in titles else
                          next((t for t in ('Angebotsvergleich', 'Hoteloptionen')
                                if t in titles), ''))
            if not option_tab:
                option_tab = 'Hotelangebot'
                tabs.append({'titel': option_tab, 'bereiche': []})
                titles.add(option_tab)
                changed = True
            field['tab'] = option_tab
            changed = True
        elif field_tab not in titles and field_tab in old_titles:
            # Other historical fields (including user-added itinerary fields)
            # must not vanish during the upgrade either.
            if target not in titles:
                tabs.append({'titel': target, 'bereiche': []})
                titles.add(target)
                changed = True
            field['tab'] = target
            changed = True
    return changed


def ergaenze_fotofelder(cfg):
    """Upgrade structured travel-offer forms while preserving custom fields."""
    if not ist_reiseformular(cfg):
        return False
    changed = False
    definitions = cfg.get('formular_felder')
    if isinstance(definitions, list) and int(cfg.get('reiseoptionen_version', 0) or 0) < 4:
        prototype = next((f for f in definitions if str(f.get('key', '')).startswith('hotel1.')), None)
        if prototype:
            existing_keys = {f.get('key') for f in definitions}
            tab = prototype.get('tab', 'Angebotsvergleich')
            # Historical, freely customized forms may still use the older
            # explicit price fields. Preserve them rather than dropping user
            # layout/data while upgrading the *current* standard form.
            legacy_prices = (
                ('gesamtpreis', 'Gesamtpreis'),
                ('preis_pro_nacht', 'Preis pro Nacht'),
                ('preis_pro_person', 'Preis pro Person'),
                ('referenzpreis', 'Referenzpreis'),
            )
            missing = [dict(key='hotel1.' + key, label=label, typ=typ, tab=tab)
                       for key,label,typ in hotel_felder() if 'hotel1.'+key not in existing_keys]
            missing.extend(dict(key='hotel1.'+key, label=label, typ='Text', tab=tab)
                           for key,label in legacy_prices
                           if 'hotel1.'+key not in existing_keys)
            if missing:
                index = max(i for i,f in enumerate(definitions) if str(f.get('key', '')).startswith('hotel1.'))+1
                definitions[index:index] = missing
                changed = True
            cfg['reiseoptionen_version'] = 4
    changed = _apply_standard_reisevergleich_layout(cfg) or changed
    return changed


def ergaenze_hoteloptionen_v9(cfg):
    """Erst nach den älteren Reise-Leistungs- und Preis-Migrationen ergänzen."""
    if not ist_reiseformular(cfg):
        return False
    definitions = cfg.get('formular_felder')
    changed = False
    if isinstance(definitions, list) and int(cfg.get('reiseoptionen_version', 0) or 0) == 8:
        prefix = 'hotel1.'
        existing = {str(f.get('key') or '') for f in definitions}
        for key, label, typ, near in (
            ('empfehlung', 'Empfehlung', 'Ja/Nein', 'name'),
            ('stornierbar_bis', 'Stornierbar bis', 'Datum', 'kostenlose_stornierung'),
        ):
            if prefix + key in existing or (key == 'empfehlung' and any(
                    str(f.get('key') or '').startswith(prefix) and f.get('typ') == 'Ja/Nein'
                    and 'empfehl' in str(f.get('label', '')).casefold() for f in definitions)):
                continue
            index = next((i for i, f in enumerate(definitions) if f.get('key') == prefix + near), None)
            if index is not None:
                definitions.insert(index + 1, dict(key=prefix + key, label=label, typ=typ,
                                                   tab=definitions[index]['tab']))
        cfg['reiseoptionen_version'] = 9
        changed = True
    return changed
