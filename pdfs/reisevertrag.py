"""Verbindliches Reiseangebot im *selben* Layout wie die Reiseplanung.

Anders als die laufend editierbare Planung wird jede Version inklusive
Reise-/Briefkopf-Snapshot einmalig gerendert und unveränderlich gespeichert.
"""
from datetime import datetime
from io import BytesIO

from pdfs.reisevergleich import build_reisevergleich_pdf


def render_angebot(angebot):
    """Vollständiges Reiseangebot inkl. Vergleichs-/Reisedaten und Annahme-Link."""
    daten = angebot.get('reise_snapshot') or {}
    firma = angebot.get('firma_snapshot') or {
        'name': angebot.get('firma'), 'adresse_zeilen': angebot.get('firma_adresse') or []}
    empfaenger = angebot.get('kunde_snapshot') or {
        'name': angebot.get('kunde') or angebot.get('kunde_mail'),
        'email': angebot.get('kunde_mail')}
    erzeugt = angebot.get('erstellt_utc')
    try:
        datum = datetime.fromisoformat(erzeugt).astimezone().strftime('%d.%m.%Y') if erzeugt else ''
    except (ValueError, TypeError, OverflowError):
        datum = ''
    stream = BytesIO()
    build_reisevergleich_pdf(
        stream,
        company=firma,
        recipient=empfaenger,
        meta={'nummer_label': 'Angebots-Nr.', 'nummer': angebot['nummer'], 'datum': datum,
              'bearbeiter': angebot.get('issuer', '')},
        record=daten,
        verbindliches_angebot=angebot,
    )
    return stream.getvalue()


TYP = 'vertrag.reise'


def startvorlage():
    from integrations.reportlab_designer.vendor.sortware_library import blank_spec
    from integrations.reportlab_designer.vendor.vertrags_demo import (
        modernes_layout, modernes_layout_uebernehmen, vorlage_mit_briefkopf,
    )

    spec = modernes_layout_uebernehmen(blank_spec('Verbindliches Reiseangebot'), modernes_layout(reise=True))
    return vorlage_mit_briefkopf(spec)


def zusatzleistungen_spec(story, plan, vor=None):
    """Echte Leistungen aus dem Snapshot, ohne interne Notizen oder erfundene Preise."""
    import re
    from html import escape
    from core.reisezusatzleistungen import zusatzleistungen

    leistungen = [extra for extra in zusatzleistungen(plan)
                  if extra['status'].casefold() != 'storniert']
    zeilen = []
    for extra in leistungen:
        titel, art = extra['titel'], extra['art']
        beschriftung = f'{art}: {titel}' if titel != art else art
        preis = extra['preis_anzeige'] if extra['preis'] or extra['inklusive'] else ''
        route = ' → '.join(filter(None, (extra['von'], extra['nach'])))
        zeilen.append([wert for wert in (
            beschriftung, extra['zeitraum'] if extra['zeitraum'] != 'Datum offen' else '',
            route, extra['anbieter'], extra['flugnummer'], extra['gepaeck'],
            extra['fahrzeug'], extra['kaution'], extra['treffpunkt'],
            extra['teilnehmer'], preis, extra['details'], extra['bedingungen'],
        ) if wert])

    muster = re.compile(r'\{\{\s*custom\.reise\.zusatzleistungen\s*\}\}')
    def gebunden(wert):
        if isinstance(wert, dict):
            return any(gebunden(v) for v in wert.values())
        if isinstance(wert, list):
            return any(gebunden(v) for v in wert)
        return isinstance(wert, str) and (bool(muster.search(wert)) or '{{/leistungen}}' in wert)
    if zeilen and not gebunden(story):
        def literal(text):
            return escape(text, quote=False).replace('{', '&#123;').replace('}', '&#125;').replace('\n', '<br/>')

        ids = {n.get('id') for n in story}
        def knoten(typ, nummer, text):
            ident = f'sortware-reise-zusatzleistung-{nummer}'
            while ident in ids:
                ident += '-1'
            ids.add(ident)
            return {'id': ident, 'type': typ, 'props': {'text': text, **({'level': 1} if typ == 'heading' else {})}}
        block = [knoten('paragraph', 0, '<b>Zusatzleistungen aus der Reiseplanung</b>')]
        for i, eintrag in enumerate(zeilen, 1):
            kopf = '<b>' + literal(eintrag[0]) + '</b>'
            text = ' · '.join(map(literal, eintrag[1:]))
            block.append(knoten('paragraph', i, kopf + ('<br/>' + text if text else '')))
        pos = next((i for i, node in enumerate(story) if vor and vor(node)), len(story))
        story[pos:pos] = block
    return '; '.join(' · '.join(eintrag) for eintrag in zeilen)


def entwurf_spec(spec, angebot, *, entwurfswerte=None):
    from copy import deepcopy
    from core.reisevertrag import annahmelink, geld, zahlungsinfo
    from integrations.reportlab_designer.vendor.vertrags_demo import briefkopf_spec

    spec = deepcopy(spec)
    def hat_link(nodes):
        return any('href="{{custom.reise.annahmelink}}"' in str(n.get('props', {}).get('text', ''))
                   or hat_link(n.get('children', [])) for n in nodes)
    # A company template can move/relabel acceptance but must not block it.
    if entwurfswerte is None and not hat_link(spec['story']):
        spec['story'].append({
            'id': 'pflicht-annahme-reiseangebot', 'type': 'paragraph',
            'props': {'text': '<link href="{{custom.reise.annahmelink}}" color="#154A72">Angebot annehmen</link>'},
        })
    from pdfs.reisevergleich import _display_date

    plan = (angebot.get('reise_snapshot') or {}).get('formular_werte') or {}
    zusatztext = zusatzleistungen_spec(spec['story'], plan, lambda node: hat_link([node]))
    reisezeit = ' bis '.join(filter(None, (_display_date(plan.get('reise.beginn')),
                                            _display_date(plan.get('reise.ende')))))
    if angebot.get('pauschalreise'):
        from html import escape

        # Information stays in the issued snapshot even if a customized
        # letterhead/body omits placeholders for the package-only section.
        story = spec['story']
        pos = next((i for i, node in enumerate(story) if hat_link([node])), len(story))
        used = {n.get('id') for n in story}
        def node(art, text, nummer):
            ident = f'pauschalreise-angaben-{nummer}'
            while ident in used:
                ident += '-1'
            used.add(ident)
            literal = escape(str(text), quote=False).replace('{', '&#123;').replace('}', '&#125;')
            return {'id': ident, 'type': art,
                    'props': {'text': literal.replace('\n', '<br/>'),
                              **({'level': 1} if art == 'heading' else {})}}
        block = [node('heading', 'Angaben zur Pauschalreise', 0)]
        for i, eintrag in enumerate(angebot['pauschalreise'], 1):
            block.extend([node('heading', eintrag['label'], 2 * i - 1),
                          node('paragraph', eintrag['text'], 2 * i)])
        story[pos:pos] = block

    if entwurfswerte is None:
        werte = {
            'nummer': angebot['nummer'], 'kunde': angebot.get('kunde', ''),
            'leistung': angebot['leistung'], 'preis': geld(angebot['preis'], angebot['waehrung']),
            'gueltig_bis': _display_date(angebot['gueltig_bis']), 'zahlung': zahlungsinfo(angebot),
            'annahmelink': annahmelink(angebot),
        }
    else:
        import re
        # Eine unvollständige Fassung erhält weder einen Code noch einen
        # simulierten Annahmelink. Der sichtbare Platz bleibt im Layout.
        def ohne_annahme(value):
            if isinstance(value, dict):
                return {k: ohne_annahme(v) for k, v in value.items()}
            if isinstance(value, list):
                return [ohne_annahme(v) for v in value]
            if isinstance(value, str) and '{{custom.reise.annahmelink}}' in value:
                return re.sub(r'<link\b[^>]*\{\{custom\.reise\.annahmelink\}\}[^>]*>.*?</link>',
                              'Annahme erst nach Ausgabe möglich.', value,
                              flags=re.IGNORECASE | re.DOTALL).replace(
                                  '{{custom.reise.annahmelink}}', '')
            return value
        spec = ohne_annahme(spec)
        werte = {**entwurfswerte, 'annahmelink': ''}
    werte.update(
        zusatzleistungen=zusatztext,
        reiseziel=plan.get('reise.ziel') or 'Nicht angegeben',
        reisende=plan.get('reise.reisende') or 'Nicht angegeben',
        reisezeit=reisezeit or 'Nicht angegeben',
    )
    return briefkopf_spec(spec, angebot.get('firma_snapshot') or {}, angebot.get('kunde_snapshot') or {},
                         {'ausgabe': (angebot.get('reise_snapshot') or {}).get('ausgabe'),
          'bearbeiter': angebot.get('issuer', '')},
                         custom={f'reise.{key}': value for key, value in werte.items()})

def render_planungsentwurf(record, profil):
    """Echte Felder mit Platzhaltern, ohne Annehmecode, Speicherung oder Ausgabe."""
    from core import reisevertrag
    from core.reisevertrag_formular import PAUSCHAL, PAUSCHAL_ANGABEN, KEINE, VOLL, PROZENT, BETRAG
    from integrations.reportlab_designer.vendor.app.render import render_pdf
    from integrations.reportlab_designer.vendor.app.spec import load_spec
    from services.vertragsakte import reisevorlage_fuer
    from copy import deepcopy
    from datetime import date
    import pymupdf

    plan = record.get('formular_werte') or {}
    kunde = deepcopy(record.get('empfaenger') or {})
    if not kunde.get('adresse_zeilen'):
        ort = ' '.join(str(kunde.get(k) or '').strip() for k in ('plz', 'ort')).strip()
        kunde['adresse_zeilen'] = [t for t in (str(kunde.get('strasse') or '').strip(), ort) if t]
    firma = {**(profil or {}), **(record.get('firma_snapshot') or {})}
    daten = {
        'firma_snapshot': firma,
        'kunde_snapshot': kunde,
        'reise_snapshot': {'formular_werte': plan, 'ausgabe': record.get('ausgabe')},
        'issuer': record.get('bearbeiter') or record.get('ersteller') or '',
    }
    if plan.get('vertrag.reiseart') == PAUSCHAL:
        daten['pauschalreise'] = [
            {'label': label, 'text': text[:4000]} for key, label in PAUSCHAL_ANGABEN
            if (text := str(plan.get(f'vertrag.pauschal.{key}') or '').strip())
        ]
    fehlt = 'Noch nicht angegeben'
    preis_text = fehlt
    try:
        preis = reisevertrag._zahl(plan.get('vertrag.preis'), 'Gesamtpreis')
        waehrung = str(plan.get('vertrag.waehrung') or 'EUR')
        if waehrung in {'EUR', 'USD', 'GBP', 'CHF', 'CZK'}:
            preis_text = reisevertrag.geld(preis, waehrung)
    except ValueError:
        pass
    frist_text = fehlt
    try:
        frist = datetime.strptime(str(plan.get('vertrag.gueltig_bis') or ''), '%d.%m.%Y').date()
        frist_text = frist.strftime('%d.%m.%Y') + (' (abgelaufen)' if frist < date.today() else '')
    except ValueError:
        pass
    modus = plan.get('vertrag.vorauszahlung')
    felder = {
        'nummer': record.get('rechnungsnummer') or fehlt,
        'kunde': kunde.get('name') or fehlt,
        'leistung': str(plan.get('vertrag.leistung') or '').strip() or fehlt,
        'preis': preis_text,
        'gueltig_bis': frist_text,
        'zahlung': ('Keine Vorauszahlung.' if modus == KEINE else
                    f'{modus}; Details in den Planungsdaten prüfen.' if modus in (VOLL, PROZENT, BETRAG)
                    else 'Zahlungsbedingungen noch nicht festgelegt.'),
    }
    spec = reisevorlage_fuer(profil)[1]['spec'] if profil else startvorlage()
    pdf = render_pdf(load_spec(entwurf_spec(spec, daten, entwurfswerte=felder)))
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        for page in doc:
            for link in page.get_links():
                page.delete_link(link)
            hinweis = 'ENTWURF - NICHT AUSGEGEBEN'
            groesse = min(9, max(5, page.rect.width / 34))
            breite = pymupdf.get_text_length(hinweis, fontname='hebo', fontsize=groesse)
            page.insert_text((max(2, (page.rect.width - breite) / 2), groesse + 4),
                             hinweis, fontsize=groesse, fontname='hebo',
                             color=(.55, .14, .12), overlay=True)
        return doc.tobytes(garbage=3, deflate=True)
