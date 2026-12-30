"""Optionale Beleg-Ausgabe über den eingebauten visuellen ReportLab Designer.

Erst beim tatsächlich aktivierten ReportLab-Designer-Layout werden die
Renderer-Abhängigkeiten importiert. Für Kassen-/TSE-Belege gibt es absichtlich
keinen neuen Ausgabepfad. Die bestehende PDF-Engine bleibt Default.
"""
from __future__ import annotations

from pathlib import Path

from .vendor.sortware_library import Bibliothek, spec_pruefen, GESPERRTE_DOKUMENTTYPEN
from .vendor.sortware_bindings import sortware_context, bind_spec


def quellvorlage(bibliothek, typ, unternehmen, record, layout, *, mit_herkunft=False):
    """Resolve the same editable source for the editor and the PDF dispatcher."""
    def ergebnis(spec, stock=False):
        return (spec, stock) if mit_herkunft else spec

    from core.beleg_regeln import ist_eingang
    if typ in ("Rechnung","Eingangsrechnung") and ist_eingang(record):
        # Direction-specific visual source, not a second accounting type.
        # Never mistake an outgoing invoice design for an internal creditor sheet.
        lib=Bibliothek(bibliothek)
        custom = lib.vorlage_fuer("Eingangsrechnung", unternehmen)
        from .incoming_invoice_layout import eingangsrechnung_spec,_previous_default
        if custom is not None and custom["spec"].get("_sortware_eingangsrechnung") and not _previous_default(custom):
            return ergebnis(spec_pruefen(custom["spec"]))
        item=next((m for m in lib.liste() if m.get("builtin_key")=="native_eingangsrechnung"),None)
        if item is not None:
            entry=lib.hole(item["id"]);spec=entry["spec"]
            if spec.get("_sortware_eingangsrechnung") and not _previous_default(entry):return ergebnis(spec_pruefen(spec))
        return ergebnis(eingangsrechnung_spec())
    doc = Bibliothek(bibliothek).vorlage_fuer(typ, unternehmen)
    if doc is not None:
        meta = doc['meta']
        counterpart = meta.get('word_counterpart')
        generated = counterpart and meta.get('revision', 1) <= meta.get('generated_revision', 1)
        if not generated:
            return ergebnis(spec_pruefen(doc['spec']))
        if typ not in ('Rechnung', 'Rechnungskorrektur') or counterpart not in ('standard', 'rechnung_kompakt'):
            layout = counterpart
    if layout is None and doc is None and not (record.get('ausgabe') or {}).get('format_spec'):
        return ergebnis(None)
    from documents.layouts import word_template_path
    from core.doktypen import docx_vorlage_pfad, doktyp
    from core.auftragstypen import auftrag_docx_vorlage_pfad, auftragsart_cfg
    from services.docx_reportlab_import import docx_als_spec

    if typ == 'Bestellung':
        art = record.get('auftragsart') or ''
        source = auftrag_docx_vorlage_pfad(art)
        layout = layout or auftragsart_cfg(art).get('word_layout')
    else:
        source = docx_vorlage_pfad(typ)
        layout = layout or doktyp(typ).get('word_layout')
    from .standard_layout import (ist_systemquelle, ist_standard_reiseplanung,
                                  kompakter_systemstil, korrektur_layout)

    if not source and typ == 'Rechnungskorrektur' and layout in (None, 'standard', 'rechnung_kompakt'):
        layout = 'rechnung_kompakt'
    key = layout or 'standard'
    source = source or word_template_path(key)
    if not source:
        return ergebnis(None)
    builtin = ist_systemquelle(source, key)
    if key == 'reiseplanung' and str(typ).casefold() == 'reiseplanung' and ist_standard_reiseplanung(source):
        from pdfs.reisevergleich import reiseplanung_spec
        return ergebnis(reiseplanung_spec(record), True)
    if not builtin and not (record.get('ausgabe') or {}).get('format_spec') and key != 'rechnung_kompakt':
        return ergebnis(spec_pruefen(doc['spec']) if doc is not None else None)
    spec = docx_als_spec(source)
    if builtin:
        spec = kompakter_systemstil(spec, key)
        if typ == "Quittung" and record.get("quittung_zahlungsnachweis") and key == "quittung":
            # A settlement receipt is not a second sale. Keep the existing
            # standard title/header, amount and editable payment details;
            # remove the stock sales and tax table/summary only.
            spec["story"] = [node for node in spec["story"]
                if node.get("type") != "table"
                and not any(marker in str(node.get("props",{}).get("text","")) for marker in
                            ("{{summe_netto}}", "{{mwst_zeilen}}", "{{global_footer}}", "{{spende_text}}"))]
        if typ == 'Rechnungskorrektur' and key == 'rechnung_kompakt':
            spec = korrektur_layout(spec)
    return ergebnis(spec, builtin)


def _girocode_im_layout(spec, qr_data):
    """Keep the editable QR alongside the payment text, never below it.

    A native ``columns_row`` is used rather than a painted PDF overlay: its
    payment paragraph and QR image remain separate, draggable designer nodes.
    Existing user-positioned QR objects (decorations/other containers) are
    deliberately not moved. This operation is idempotent for live rebinds.
    """
    from copy import deepcopy
    import re

    result = deepcopy(spec)
    story = result.setdefault('story', [])

    def walk(nodes):
        for node in nodes or []:
            yield node
            yield from walk(node.get('children') or [])

    def is_qr(node):
        return (node.get('type') == 'image' and
                (node.get('props') or {}).get('sortwareImageId') == 'zahlung.qr')

    # Already side-by-side: update its dynamic image, preserve its geometry.
    # Other custom image placements are also respected.
    existing = [n for n in walk(story) if is_qr(n)]
    existing += [n for section in (result.get('decorations') or {}).values()
                 for n in walk(section) if is_qr(n)]
    if existing and any(n.get('type') == 'columns_row' and
                        (n.get('props') or {}).get('sortwarePaymentBlock')
                        for n in walk(story)):
        for n in existing:
            n['props']['file'] = qr_data or ''
        return result

    # Only transform the legacy adjacent image. Do not disturb any custom
    # placement deliberately made in the graphical editor.
    if existing and not any(is_qr(node) for node in story):
        for n in existing:
            n['props']['file'] = qr_data or ''
        return result

    def payment(node):
        if node.get('type') != 'paragraph':
            return False
        props = node.get('props') or {}
        text = str(props.get('text') or '')
        if any(marker in text for marker in ('zahlung_zeilen', 'zahlung_info')):
            return True
        # Already-bound custom/older designer instances have no placeholders.
        plain = re.sub(r'<[^>]+>', '', text).strip().casefold()
        return bool(re.match(r'^(zahlung(?:smethoden)?|zahlungsarten)\s*:', plain))

    idx = next((i for i, n in enumerate(story) if payment(n)), None)
    if idx is None:
        # Without a payment block there is no reliable anchor for a QR.
        # Keep an existing manually positioned image where it was placed.
        for n in existing:
            n['props']['file'] = qr_data or ''
        return result

    paragraph = story[idx]
    paragraph.setdefault('props', {})['layoutColumn'] = 0
    qr_idx = next((i for i, n in enumerate(story) if is_qr(n)), None)
    if qr_idx is not None:
        qr = story[qr_idx]
        if qr_idx != idx:
            story.pop(qr_idx)
            if qr_idx < idx:
                idx -= 1
        story.pop(idx)
    else:
        if not qr_data:
            return result
        qr = {'id': 'sortware_automatischer_girocode', 'type': 'image',
              'props': {'sortwareImageId': 'zahlung.qr',
                        'width': '28mm', 'height': '28mm', 'hAlign': 'left'},
              'children': []}
        story.pop(idx)
    qr.setdefault('props', {})['layoutColumn'] = 1
    qr['props']['file'] = qr_data or ''
    # Restore an image at the right of its payment information. The native
    # two-column layout is visible AND directly editable in the designer.
    story.insert(idx, {
        'id': 'sortware_zahlungsblock_' + str(paragraph.get('id') or 'default'),
        'type': 'columns_row',
        'props': {'sortwarePaymentBlock': True, 'leftPercent': 77,
                  'gutter': '3mm', 'spaceAfter': '3mm'},
        'children': [paragraph, qr],
    })
    return result


def _paypal_im_layout(spec, data):
    """Separates, verschiebbares Bild mit Beschriftung, ohne Girocode zu ersetzen."""
    from copy import deepcopy
    result=deepcopy(spec)
    story=result.setdefault("story",[])
    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node.get("children") or [])
    root_nodes=list(walk(story))
    for nodes in (result.get("decorations") or {}).values():root_nodes.extend(walk(nodes))
    placed=[n for n in root_nodes if (n.get("props") or {}).get("sortwareImageId")=="zahlung.paypal_qr"]
    if placed:
        for node in placed:node["props"]["file"]=data
        if not data:story[:]=[n for n in story if n.get("id") not in ("paypal_qr_caption","paypal_qr_image")]
    elif data:
        index=next((i+1 for i,n in enumerate(story) if any("PayPal" in str(c.get("props",{}).get("text","")) for c in walk([n]))),len(story))
        story[index:index]=[
            {"id":"paypal_qr_caption", "type":"paragraph", "props":{"text":"PayPal-Zahlung (QR)"}, "children":[]},
            {"id":"paypal_qr_image", "type":"image", "props":{"sortwareImageId":"zahlung.paypal_qr","file":data,"width":"28mm","height":"28mm","hAlign":"left"}, "children":[]},
        ]
    return result


def _leistungsdatum_im_kopf(spec, leistungsinfo):
    """Show an actual invoice service date in the header, above 'Fällig am'.

    This also repairs already bound, custom designer instances, which cannot
    be fixed by adding a placeholder to a newly imported Word template.
    """
    if not leistungsinfo:
        return spec
    import re
    from copy import deepcopy
    from html import escape

    result = deepcopy(spec)
    new = escape(str(leistungsinfo))
    for section in (result.get('decorations') or {}).values():
        for node in section:
            if node.get('type') != 'document_header':
                continue
            props = node.setdefault('props', {})
            details = str(props.get('details_text') or '')
            if not details or new in details:
                continue
            # Replace stale automatically generated service dates instead
            # of appending multiple lines when the invoice is edited.
            old = (r'(?:<br\s*/?>|\n)(?:Liefer-/Leistungsdatum|'
                   r'Leistungsdatum|Leistungszeitraum):[^<\n]*')
            if re.search(old, details):
                details = re.sub(old, '<br/>' + new, details, count=1)
            else:
                due = re.search(r'(?:<br\s*/?>|\n)Fällig am:', details, re.I)
                if due:
                    details = details[:due.start()] + '<br/>' + new + details[due.start():]
                else:
                    details += '<br/>' + new
            props['details_text'] = details
    return result


def dokument_rendern(pdf_path, *, bibliothek, dokumenttyp, unternehmen,
                     firma, empfaenger, beleg, positionen, instanz_spec=None,
                     layout=None, app=None, nachbearbeiten=None):
    """Return PDF-Pfad bei konfigurierter Vorlage, sonst None.

    Die aufrufende Belegschicht liefert die bereits bekannten Belegdaten;
    weder Personal- noch Kassenbestände werden abgefragt.
    """
    typ = str(dokumenttyp or '').strip()
    if typ.casefold() in {v.casefold() for v in GESPERRTE_DOKUMENTTYPEN} or typ.lower().startswith(('tse', 'kasse')):
        return None
    if not typ:
        return None
    qr_data = ''
    if instanz_spec is not None:
        # A separately edited document instance is already bound to its
        # authorized record. Never refill it with a different record's data.
        bound = spec_pruefen(instanz_spec)
        record = beleg.get('_word_record', beleg)
        from .beleg_context import _belegbilder
        qr_data = _belegbilder(record, firma).get('zahlung.qr', '')
        output=(record.get('ausgabe') or {})
        if output.get('format_spec') and bound.get('_applied_output')!=[output.get('format_id'),output.get('format_revision')]:
            bound=bind_spec(bound,sortware_context(firma,empfaenger,beleg,positionen))
    else:
        record = beleg.get('_word_record', beleg)
        safe_spec, stock = quellvorlage(bibliothek, typ, unternehmen, record, layout, mit_herkunft=True)
        if safe_spec is None:
            return None
        from .standard_layout import stock_meta_fuer_layout
        if stock:
            beleg = stock_meta_fuer_layout(beleg, record, safe_spec.get('system_layout'))
        if app is not None:
            from .beleg_context import context_fuer_beleg
            ctx = context_fuer_beleg(app, record, meta=beleg, items=positionen, company=firma)
        else:
            ctx = sortware_context(firma, empfaenger, beleg, positionen)
        if safe_spec.get('word_import') and app is None:
            from documents.fill import _werte, _item_werte
            record = {**beleg.get('_word_record', beleg), 'empfaenger': empfaenger,
                      'items': positionen}
            ctx['word_values'] = _werte(record, firma, beleg, beleg.get('footer_notes', ''),
                                        beleg.get('global_footer', ''))
            ctx['word_rows'] = _item_werte(positionen)
        if stock:
            from .standard_layout import stock_context_fuer_layout
            ctx = stock_context_fuer_layout(ctx, record, safe_spec.get('system_layout'))
        if typ == 'Reiseplanung' and not safe_spec.get('_sortware_reiseplanung'):
            from copy import deepcopy
            from pdfs.reisevertrag import zusatzleistungen_spec

            # Eigene Vorlagen beibehalten; fehlende Ausgabe der erfassten
            # Zusatzleistungen nur in dieser gerenderten Fassung ergänzen.
            safe_spec = deepcopy(safe_spec)
            text = zusatzleistungen_spec(safe_spec['story'], record.get('formular_werte'))
            ctx = {**ctx, 'custom': {**(ctx.get('custom') or {}), 'reise.zusatzleistungen': text}}
        bound = bind_spec(safe_spec, ctx)
        qr_data = (ctx.get('images') or {}).get('zahlung.qr', '')
    # Formular-Zusatzleistungen bleiben auch bei einem eigenen
    # Beleglayout lebendig. Andere eingefrorene Inhalte nicht neu binden.
    if instanz_spec is not None and typ == 'Reiseplanung' and not bound.get('_sortware_reiseplanung'):
        from copy import deepcopy
        from html import escape
        import re
        from pdfs.reisevertrag import zusatzleistungen_spec

        bound = deepcopy(bound)
        text = zusatzleistungen_spec(bound['story'], record.get('formular_werte'))
        pattern = re.compile(r'\{\{\s*custom\.reise\.zusatzleistungen\s*\}\}')
        def nur_zusatzleistungen(node):
            if isinstance(node, dict):
                return {k: nur_zusatzleistungen(v) for k, v in node.items()}
            if isinstance(node, list):
                return [nur_zusatzleistungen(v) for v in node]
            if isinstance(node, str):
                return pattern.sub(lambda _match: escape(text), node)
            return node
        bound['story'] = nur_zusatzleistungen(bound['story'])
    # QR nicht an den Stand der Vorlagenbearbeitung koppeln. Ein Schalter im
    # aktuellen Beleg ist auch in individuell editierten Instanzen wirksam.
    if instanz_spec is not None:
        from .vendor.document_header import beleginfos_in_dokument
        bound = beleginfos_in_dokument(bound, gebunden=True)
    bound = _girocode_im_layout(bound, qr_data)
    from core.paypal_zahlung import qr_png_data
    bound = _paypal_im_layout(bound, qr_png_data(record))
    # Der Designer rendert seine originale Vorlage. Das nachgeschaltete
    # Drucklayout reserviert die Anschriftzone ohne Eingriff in die Spec.
    from .vendor.app.spec import load_spec
    from .vendor.app.render import render_pdf
    if instanz_spec is not None:
        from .vendor.document_header import prepare_instance
        bound = prepare_instance(bound, output, referenz=beleg.get("referenz"))
    spec = load_spec(bound)
    raw = render_pdf(spec)
    output = Path(pdf_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Nur vollständig gerenderte Bytes schreiben, um halbfertige PDFs
    # bei Fehlern nicht zu veröffentlichen.
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix='.sortware-report-', suffix='.tmp', dir=output.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, output)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    if nachbearbeiten is not None:
        nachbearbeiten(tuple(spec.page.margins.length(side) for side in ("left", "right")))
    return str(output)
