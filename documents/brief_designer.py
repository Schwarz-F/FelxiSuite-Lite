"""Nichtdestruktive DIN-Brief-Adaption von benutzerdefinierten Designer-Specs.

Anpassungen gelten nur für das gerenderte Dokument. Die gespeicherte
Designer-Vorlage, ihre Fonts/Farben/Tabellen und alle eigenen Felder bleiben
vollständig editierbar. Der Betreff ist ein echter Flowable, keine absolute
Textgrafik: er verschiebt nachfolgende Inhalte automatisch nach unten.
"""
from __future__ import annotations

import copy
from documents.din_brief import geometrie, pruefe_adresse, adresszeilen


def brief_spec(spec, ausgabe, empfaenger, firma, *, betreff=None):
    """DIN-Layout anwenden, ohne die Quellvorlage zu überschreiben."""
    result = copy.deepcopy(spec)
    if (ausgabe or {}).get('art') != 'brief':
        return result
    umschlag = str(ausgabe.get('umschlag') or 'din-lang')
    fenster = umschlag != 'ohne-fenster'
    lines = adresszeilen(empfaenger)
    # In der Live-Vorschau und bei Entwürfen darf die Anschrift noch leer
    # sein. Sobald Zeilen vorliegen, müssen sie in das Fenster passen.
    if lines and fenster:
        pruefe_adresse(lines)
    result.setdefault('page', {})['size'] = 'A4'
    result['page']['orientation'] = 'portrait'
    margins = result['page'].setdefault('margins', {})
    result['page']['columns'] = 1
    from integrations.reportlab_designer.vendor.app.spec import parse_length
    from reportlab.lib.units import mm
    if fenster:
        g = geometrie(ausgabe.get('brief_form') or 'B', umschlag=umschlag)
        # Die DIN-Anschrift belegt einen festen Bereich am Papierrand.
        # Nur der Flow-Bereich beginnt darunter. Canvas-Dekorationen,
        # Style-Spezifikation und sonstige Story-Elemente bleiben erhalten.
        top = max(g.body_top_mm, parse_length(margins.get('top'), 0) / mm)
        margins['top'] = f'{top:.2f}mm'
        margins['left'] = f'{max(25, parse_length(margins.get("left"), 0)/mm):.2f}mm'
        decorations = result.setdefault('decorations', {})
        first = decorations.setdefault('first', [])
        address = next((e for e in first if e.get('type') == 'din_address'), None)
        if address is None and lines:
            address = {'id': 'sortware_dynamische_din_anschrift',
                       'type': 'din_address', 'children': [], 'props': {}}
            first.append(address)
        if address is not None and lines:
            address['props'] = {**address.get('props', {}),
            'form': g.form, 'umschlag': umschlag,
            'recipient_name': str((empfaenger or {}).get('name') or ''),
            'recipient_address': '\n'.join(lines[1:] if lines and lines[0] == (empfaenger or {}).get('name') else lines),
            'sender': ' · '.join(filter(None, [str((firma or {}).get('name') or ''),
                    *[str(z) for z in ((firma or {}).get('adresse_zeilen') or [])]])),
            'showGuide': False}
    else:
        # Kein Fenster: Empfänger im Briefinhalt, zusätzliche Etikett-Datei
        # im nachgelagerten Druckprozess. Keine Positionsbegrenzung des Kopfes.
        if lines:
            result.setdefault('story', []).insert(0, {
                'id': 'sortware_dynamische_empfaengeradresse', 'type': 'paragraph',
                'children': [], 'props': {'text': '\n'.join(lines)}})

    story = result.setdefault('story', [])
    # Sichtbarer, dynamischer Betreff-/Titelblock als Flow-Element am Anfang
    # des Inhalts. Schon vorhandene dynamische Titel nicht doppeln.
    if not any(e.get('id') == 'sortware_dynamischer_betreff' or
               (e.get('type') == 'heading' and ('{{beleg.titel}}' in
                str((e.get('props') or {}).get('text') or '') or
                '{{beleg.betreff}}' in str((e.get('props') or {}).get('text') or '')))
               for e in story):
        pos = 1 if not fenster and lines else 0
        story.insert(pos, {'id': 'sortware_dynamischer_betreff',
                          'type': 'heading', 'children': [],
                          'props': {'text': str(betreff) if betreff else '{{beleg.betreff}}', 'level': 0}})
    return result
