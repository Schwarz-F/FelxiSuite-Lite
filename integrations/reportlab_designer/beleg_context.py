"""Belegdaten des gerade geöffneten Sortware-Formulars für den Dokument Editor.

Der Dokument Editor darf weder einen früheren (noch nicht gespeicherten)
Belegzustand noch Demo-Daten verwenden. Diese Abbildung wird erst bei der
Benutzeraktion »Im Dokument Editor bearbeiten« aufgerufen, fragt keine
zusätzlichen Fremddaten ab und verändert keinen Datensatz.
"""
from __future__ import annotations

import base64
from pathlib import Path
from decimal import Decimal, InvalidOperation

from .vendor.sortware_bindings import sortware_context


def _money(value):
    try:
        return Decimal(str(value or 0).replace(',', '.'))
    except (ValueError, InvalidOperation):
        return Decimal(0)


def _company(app, record):
    """Verbindlicher Firmen-Snapshot vor aktiver Firma, niemals Musterlogo."""
    current = dict(app.get_company_data() or {})
    snap = record.get('firma_snapshot') or {}
    if not isinstance(snap, dict):
        snap = {}
    if snap:
        # Ein gespeicherter Beleg ist auf seinen Firmenstand festgelegt;
        # das Verzeichnis/Logo der heute aktiven Firma darf ihn nicht ersetzen.
        data = {k: v for k, v in snap.items()
                if k not in ('logo_b64', 'logo_ext', 'profil_name')}
        data['logo_b64'] = snap.get('logo_b64') or ''
        data['logo_ext'] = snap.get('logo_ext') or '.png'
        data['logo_path'] = ''
    else:
        data = current
    if not data.get('logo_b64'):
        path = str(data.get('logo_path') or '').strip()
        if path:
            file = Path(path)
            if file.is_file() and file.stat().st_size <= 5_000_000:
                data['logo_b64'] = base64.b64encode(file.read_bytes()).decode('ascii')
                data['logo_ext'] = file.suffix.lower() or '.png'
    return data


def context_fuer_beleg(app, record, *, meta=None, items=None, company=None):
    """Einheitlicher Snapshot aus dem *aktuellen* Erstellformular.

    Die Datenbindung und die endgültige PDF-Ausgabe benutzen denselben
    ReportLab-Feldkatalog. Der aktuelle Formularinhalt gewinnt gegenüber
    einem alten »rec«; insbesondere Positionen und Zwischensummen werden
    niemals aus einer gespeicherten Vorlagenvorschau übernommen.
    """
    rec = dict(record or {})
    if meta is None:
        from documents.dispatcher import meta_fuer
        meta, _ = meta_fuer(app, rec)
    if items is None:
        from documents.dispatcher import _items_fuer_a4
        items = _items_fuer_a4(rec)
    from documents.fill import positionen_mit_ausgabedatum
    items = positionen_mit_ausgabedatum(items, rec)
    meta = dict(meta or {})
    if rec.get('pdf_preise') is not None:
        meta['preise_anzeigen'] = bool(rec['pdf_preise'])
    if rec.get('pdf_unterschrift') is not None:
        meta['unterschrift_anzeigen'] = bool(rec['pdf_unterschrift'])
    if rec.get('typ') in ('Bestellung', 'Abbruch') and not rec.get('dokumente') and app is not None:
        from documents.dispatcher import _bestellungs_dokumente
        rec['dokumente'] = _bestellungs_dokumente(app, rec)
    meta['_word_record'] = rec
    from core.berechnung import brutto_summe
    explicit = rec.get('gesamtbetrag')
    if explicit is None:
        explicit = rec.get('gesamt')
    amount = _money(explicit if explicit is not None else brutto_summe(items or []))
    # Die Ausgabe erwartet einen belegbezogenen Wert; ein fehlender Wert
    # durfte bisher zu einer unsichtbaren Gesamtsumme führen.
    value = f'{amount:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.') + ' €'
    if meta.get('gesamt') not in (None, ''):
        value = str(meta['gesamt'])
    from .vendor.issuer import dokument_issuer
    supply = {
        **meta, 'typ': rec.get('typ') or 'Beleg',
        'bearbeiter': dokument_issuer(rec, meta),
        'gesamt': value, 'gesamtbetrag': float(amount),
        'formular_werte': rec.get('formular_werte') or {},
        'bemerkung': rec.get('bemerkung') or '',
        'intro_text': rec.get('intro_text') or meta.get('intro_text') or '',
        'footer_notes': rec.get('footer_notes') or '',
    }
    lieferung = rec.get('lieferung') or {}
    if isinstance(lieferung, dict):
        supply['versand_info'] = ' · '.join(
            f'{label}: {lieferung[key]}' for key, label in
            (('dienstleister', 'Versand'), ('tracking_nr', 'Tracking'),
             ('versanddatum', 'Versanddatum')) if lieferung.get(key))
    if company is None:
        company = _company(app, rec)
    context = sortware_context(company, rec.get('empfaenger') or {}, supply, items or [])
    from documents.fill import _werte, _item_werte
    global_footer = (rec.get('global_footer_override') or rec.get('global_footer') or
                     (app.get_footer_text() if hasattr(app, 'get_footer_text') else ''))
    context['word_values'] = _werte(rec, company, supply, rec.get('footer_notes', ''),
                                   global_footer)
    context['word_rows'] = _item_werte(items)
    context['images'] = _belegbilder(rec, company)
    return context


def _belegbilder(rec, company):
    """Dynamische Druckbilder aus den gleichen Quellen wie im Word-Beleg."""
    import os
    from core.girocode import girocode_for_record
    from documents.barcode import code128_png

    paths = {}
    from core.girocode import girocode_gewuenscht
    if girocode_gewuenscht(rec.get('zahlung')):
        try:
            qr, _ = girocode_for_record({**rec, "firma_snapshot": {"name": company.get("name", "")}})
            paths["zahlung.qr"] = qr
        except (OSError, TypeError, ValueError):
            pass
    code = rec.get("gutschein_code") or (rec.get("rechnungsnummer") if rec.get("typ") == "Gutschein" else None)
    if code:
        try:
            paths["gutschein.barcode"] = code128_png(code)
        except (ValueError, OSError):
            pass
    images = {}
    for ident, path in paths.items():
        if path:
            try:
                images[ident] = "data:image/png;base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii")
            finally:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
    from core.paypal_zahlung import qr_png_data
    try:
        paypal_qr = qr_png_data(rec)
        if paypal_qr:images["zahlung.paypal_qr"]=paypal_qr
    except (ImportError,ValueError,OSError):pass
    return images


def firmenfelder_ersetzen(spec, alt, neu, alte_zahlung=None, neue_zahlung=None):
    """Refresh known bound company values without rebuilding edited layout nodes."""
    from copy import deepcopy
    from html import escape
    import re
    from .vendor.sortware_bindings import bild_quelle

    replacements = {}
    for key in ('name', 'kontakt', 'ustid', 'email', 'telefon', 'website'):
        if alt.get(key) and alt.get(key) != neu.get(key):
            replacements[str(alt[key])] = str(neu.get(key) or '')
    old_address = alt.get('adresse_zeilen') or []
    new_address = neu.get('adresse_zeilen') or []
    for separator in ('<br/>', '\n', ' · '):
        if old_address and old_address != new_address:
            replacements[separator.join(old_address)] = separator.join(new_address)
    old_accounts = (alte_zahlung or {}).get('konten') or alt.get('konten') or []
    new_accounts = (neue_zahlung or {}).get('konten') or neu.get('konten') or []
    for index, konto in enumerate(old_accounts):
        target = new_accounts[index] if index < len(new_accounts) else {}
        for key in ('iban', 'bic'):
            if konto.get(key) and konto.get(key) != target.get(key):
                replacements[konto[key]] = target.get(key) or ''
    for old, new in tuple(replacements.items()):
        replacements[escape(old).replace('&lt;br/&gt;', '<br/>')] = escape(new).replace('&lt;br/&gt;', '<br/>')
    values = sorted(replacements, key=len, reverse=True)
    pattern = (re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, values)) + r')(?!\w)')
               if values else None)

    def update(value):
        if isinstance(value, str) and pattern:
            return pattern.sub(lambda match: replacements[match[0]], value)
        if isinstance(value, list):
            return [update(item) for item in value]
        return value

    def visit(nodes):
        for node in nodes:
            props = node.get('props', {})
            if props.get('sortwareImageId') == 'firma.logo':
                props['file'] = bild_quelle('firma.logo', {'firma': neu})
            for key in ('company_text', 'sender_text', 'text', 'title', 'subtitle', 'data'):
                if key in props:
                    props[key] = update(props[key])
            visit(node.get('children', []))

    updated = deepcopy(spec)
    visit(updated.get('story', []))
    for nodes in updated.get('decorations', {}).values():
        visit(nodes)
    return updated


def ungebundene_felder_auffuellen(spec, context):
    """Alte Dokumentkopien nicht zerstören: nur ungelöste Felder nachziehen.

    Historische Instanzen konnten ohne Firmenlogo und ohne bereits
    ausgefüllte Positionen gespeichert werden. Ihre manuell geänderten
    Texte/Tabellen müssen dabei unangetastet bleiben.
    """
    from copy import deepcopy
    from .vendor.sortware_bindings import bind_spec
    original = deepcopy(spec)
    complete = bind_spec(original, context)
    return aktualisiere_auto_felder(original, original, complete,
                                    nur_ungebunden=True)


def aktualisiere_auto_felder(edited, previous, current, *, nur_ungebunden=False):
    """Neue Belegdaten übernehmen, aber individuelle Dokumentänderungen schützen.

    Ein Feld wird nur aktualisiert, wenn es noch mit der zuletzt automatisch
    gebundenen Version übereinstimmt. Per Hand geänderte Texte, Zeilen,
    Bilddateien und Tabellen bleiben erhalten; der Seitenaufbau wird nie
    verändert. `nur_ungebunden` repariert ausschließlich alte Leer-/
    Platzhalter-Werte in historischen Dokumentkopien.
    """
    from copy import deepcopy
    from re import search

    result = deepcopy(edited)
    def children(spec_obj):
        acc = {}
        def visit(nodes):
            for node in nodes or []:
                if isinstance(node, dict) and node.get('id'):
                    acc[node['id']] = node
                    visit(node.get('children'))
        visit(spec_obj.get('story') or [])
        for branch in ('all', 'first', 'later'):
            visit((spec_obj.get('decorations') or {}).get(branch) or [])
        return acc

    prev = children(previous)
    next_data = children(current)
    current_nodes = children(result)
    for ident, node in current_nodes.items():
        before = prev.get(ident, {}).get('props') or {}
        after = next_data.get(ident, {}).get('props') or {}
        props = node.get('props') or {}
        if node.get('type') == 'document_header':
            props['_output'] = deepcopy(after.get('_output') or {})
        for key in ('text', 'title', 'subtitle', 'caption', 'file', 'data', 'items', 'labels', 'categories',
                    'company_text', 'recipient_text', 'details_text', 'sender_text'):
            if key not in after or after[key] == before.get(key):
                continue
            if props.get(key) != before.get(key):
                continue
            if nur_ungebunden:
                old = props.get(key)
                if key == 'file':
                    if not node.get('props', {}).get('sortwareImageId') or old:
                        continue
                elif key == 'data':
                    # Statische Empfänger-/Metadatentabellen dürfen ebenfalls
                    # unresolved {{...}}-Felder enthalten. Nur in diesem
                    # Fall (oder bei leerer dynamischer Tabelle) nachbinden.
                    unresolved = (isinstance(old, list) and any(
                        isinstance(cell, str) and search(r'\{\{[^{}]+\}\}', cell)
                        for row in old if isinstance(row, list) for cell in row))
                    dynamic_empty = (bool(props.get('sortwareRows'))
                                     and isinstance(old, list) and len(old) <= 1)
                    if not (unresolved or dynamic_empty):
                        continue
                elif key in ('text', 'title', 'subtitle', 'caption', 'company_text', 'recipient_text', 'details_text', 'sender_text'):
                    if not isinstance(old, str) or not search(r'\{\{[^{}]+\}\}', old):
                        continue
                else:
                    continue
            props[key] = deepcopy(after[key])
    from .vendor.document_header import prepare_headers
    return prepare_headers(result)
