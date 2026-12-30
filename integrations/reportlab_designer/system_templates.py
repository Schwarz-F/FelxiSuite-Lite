"""ReportLab-Gegenstücke werden ausschließlich aus den echten Word-Layouts abgeleitet."""
from .vendor.sortware_library import _lock, _write_atomic

VORLAGEN = {"Rechnung": "Rechnung",
            "Angebot": "Angebot", "Lieferschein": "Lieferschein"}


def systemvorlage(dokumenttyp, design=None):
    from services.docx_reportlab_import import docx_als_spec
    from documents.layouts import word_template_path, KNOWN_VORLAGEN, vorlagen_anzeigename
    key={"Rechnung":"rechnung_kompakt","Angebot":"angebot","Lieferschein":"lieferschein"}.get(dokumenttyp,dokumenttyp)
    source=word_template_path(key)
    if not source: raise ValueError("Word-Systemvorlage nicht gefunden: "+str(key))
    title = vorlagen_anzeigename(key, KNOWN_VORLAGEN.get(key, key))
    from .standard_layout import ist_systemquelle, ist_standard_reiseplanung, kompakter_systemstil
    if key == 'reiseplanung' and ist_standard_reiseplanung(source):
        from pdfs.reisevergleich import reiseplanung_spec
        spec = reiseplanung_spec()
        spec['_sortware_reiseplanung_template'] = True
        return spec
    spec = docx_als_spec(source, title)
    return kompakter_systemstil(spec, key) if ist_systemquelle(source, key) else spec


def vorlage_in_bibliothek_uebernehmen(bibliothek, dokumenttyp, unternehmen="", *, design=None, eigentuemer=""):
    spec=systemvorlage(dokumenttyp,design)
    return bibliothek.anlegen(spec["name"],dokumenttyp=dokumenttyp,spec=spec,eigentuemer=eigentuemer)


def _aufgeraeumter_name(bibliothek, meta, title):
    """Nur automatisch benannte Gegenstücke umbenennen, nicht eigene Titel.

    Auch ein benutzerbearbeiteter Layoutstand darf seinen alten technischen
    Standardnamen verlieren. Es entsteht ausschließlich eine Namensrevision;
    seine Layoutinhalte, Zuordnung und alte bearbeitete Revision bleiben erhalten.
    """
    alt = str(meta.get("name") or "")
    technical = alt.casefold().startswith("word-gegenstück")
    if not technical or alt == title:
        return meta
    entry = bibliothek.hole(meta["id"])
    spec = entry["spec"]
    vorher = spec.get("name")
    if vorher and vorher != alt and not str(vorher).casefold().startswith("word-gegenstück"):
        # Ein abweichender, ausdrücklich selbst vergebener Name ist vorrangig.
        return meta
    spec["name"] = title
    if isinstance(spec.get("meta"), dict):
        old_title = str(spec["meta"].get("title") or "")
        if old_title == alt or old_title.casefold().startswith("word-gegenstück"):
            spec["meta"]["title"] = title
    was_generated = int(meta.get("revision", 1)) == int(meta.get("generated_revision", 0))
    updated = bibliothek.speichern(meta["id"], spec, erwartet=meta["revision"])
    if was_generated:
        # Keep the generated version marker synchronized only when this was
        # truly an unedited generated template. Edited stock stays edited.
        with _lock(bibliothek.root):
            catalog = bibliothek._catalog()
            item = catalog["vorlagen"][updated["id"]]
            if item["revision"] == updated["revision"]:
                item["generated_revision"] = updated["revision"]
                _write_atomic(bibliothek.root / "katalog.json", catalog)
                updated = dict(item)
    return updated


def alle_systemvorlagen_sichern(bibliothek):
    """Jede Word-Vorlage einmal ableiten, unveränderte Ableitungen aktualisieren.

    Frühere generische Systemkopien werden archiviert. Bearbeitete Versionen
    und eigene Vorlagen bleiben erhalten; das Archiv ist wiederherstellbar.
    """
    from documents.layouts import registrierte_vorlagen, word_template_path
    from services.docx_reportlab_import import VERSION
    import hashlib
    from pathlib import Path
    bibliothek.konvertierungsfehler = {}
    entries=bibliothek.liste(include_archived=True)
    legacy=[]
    for meta in entries:
        if meta.get("word_counterpart"): continue
        generated = bool(meta.get("system_key"))
        if not generated and not meta.get("archiviert") and meta.get("name") in (
                "Rechnung – Sortware-Systemlayout", "Angebot – Sortware-Systemlayout", "Lieferschein – Sortware-Systemlayout"):
            old_spec = bibliothek.hole(meta["id"])["spec"]
            generated = "sw_company" in old_spec.get("styles", {}) and not old_spec.get("word_import")
        if generated and int(meta.get("revision",1))==1:
            if not meta.get("archiviert"):
                bibliothek.archivieren(meta["id"])
            legacy.append(meta["id"])
    if legacy:
        with _lock(bibliothek.root):
            mappings = bibliothek.zuordnungen()
            updated = {key: ident for key, ident in mappings.items() if ident not in legacy}
            if updated != mappings:
                _write_atomic(bibliothek.root / "zuordnungen.json", updated)
    existing={x.get("word_counterpart"):x for x in entries if x.get("word_counterpart") and not x.get("archiviert")}
    result=[]
    for key,title in registrierte_vorlagen("word").items():
        try:
            quelle = word_template_path(key)
            if not quelle:
                raise FileNotFoundError("Word-Systemvorlage fehlt: " + key)
            fingerprint = hashlib.sha256(Path(quelle).read_bytes()).hexdigest()
        except OSError as exc:
            bibliothek.konvertierungsfehler[key] = str(exc)
            continue
        from .standard_layout import ist_standard_reiseplanung
        native_travel = key == 'reiseplanung' and ist_standard_reiseplanung(quelle)
        converter_version = 'native-reiseplanung-1' if native_travel else VERSION
        meta=existing.get(key)
        if meta and meta.get("word_hash")==fingerprint and meta.get("converter_version")==converter_version:
            # One-time, non-destructive upgrade of unedited system templates.
            # Editable user versions are never silently rewritten.
            if int(meta.get('revision', 1)) <= int(meta.get('generated_revision', 1)):
                from .standard_layout import ist_systemquelle
                from .vendor.document_header import stock_bearbeiter_field
                entry = bibliothek.hole(meta['id'])
                old_spec = entry['spec']
                from .standard_layout import gesicherte_systemvorlage_aktualisieren
                updated = (stock_bearbeiter_field(gesicherte_systemvorlage_aktualisieren(entry))
                           if ist_systemquelle(quelle, key) else old_spec)
                if key in ('rechnung_kompakt', 'standard'):
                    from .document_output import _girocode_im_layout
                    updated = _girocode_im_layout(updated, '')
                if updated != old_spec:
                    meta = bibliothek.speichern(meta['id'], updated,
                                               erwartet=meta['revision'])
                    with _lock(bibliothek.root):
                        catalog = bibliothek._catalog()
                        meta['generated_revision'] = meta['revision']
                        catalog['vorlagen'][meta['id']].update(meta)
                        _write_atomic(bibliothek.root / 'katalog.json', catalog)
            result.append(meta); continue
        # Eine bearbeitete Ableitung nicht still überschreiben.
        if meta and int(meta.get("revision",1)) > int(meta.get("generated_revision", 1)):
            result.append(meta); continue
        try:
            spec = systemvorlage(key)
        except (ValueError, OSError) as exc:
            bibliothek.konvertierungsfehler[key] = str(exc)
            continue
        if meta:
            meta=bibliothek.speichern(meta["id"],spec,erwartet=meta["revision"])
        else:
            meta=bibliothek.anlegen(spec["name"],dokumenttyp=key,spec=spec)
        with _lock(bibliothek.root):
            catalog=bibliothek._catalog()
            meta.update(word_counterpart=key, word_hash=fingerprint, converter_version=converter_version,
                        generated_revision=meta["revision"])
            catalog["vorlagen"][meta["id"]].update(meta)
            _write_atomic(bibliothek.root/"katalog.json",catalog)
        result.append(meta)
    compact = next((meta["id"] for meta in result if meta.get("word_counterpart") == "rechnung_kompakt"), None)
    old_invoice = existing.get("standard")
    if compact and old_invoice and old_invoice.get("revision", 1) <= old_invoice.get("generated_revision", 1):
        with _lock(bibliothek.root):
            mappings = bibliothek.zuordnungen()
            updated = {key: (compact if key.split("\n", 1)[0] == "Rechnung"
                       and ident == old_invoice["id"] else ident) for key, ident in mappings.items()}
            if updated != mappings:
                _write_atomic(bibliothek.root / "zuordnungen.json", updated)
    # Zusätzlich ein echtes DIN-Brief-Layout anbieten. Bereits selbst
    # bearbeitete Vorlagen niemals überschreiben.
    din_brief = next((e for e in bibliothek.liste()
                      if e.get('name') == 'DIN 5008 – Brief mit Fenster (Form B)'), None)
    if din_brief:
        result.append(din_brief)
    else:
        try:
            spec = brief_din5008_vorlage()
            result.append(bibliothek.anlegen(spec['name'], dokumenttyp='brief', spec=spec))
        except (OSError, ValueError) as exc:
            bibliothek.konvertierungsfehler['din5008'] = str(exc)
    from .contract_templates import standardvertraege_sichern
    result.extend(standardvertraege_sichern(bibliothek))
    from .incoming_invoice_layout import standard_eingangsrechnung_sichern
    result.append(standard_eingangsrechnung_sichern(bibliothek))
    titles = registrierte_vorlagen("word")
    return [_aufgeraeumter_name(bibliothek, m, titles[m["word_counterpart"]])
            if m.get("word_counterpart") in titles else m for m in result]


def brief_din5008_vorlage():
    """Native DIN-window-letter designer preset, available in the palette.

    No conversion from Word tables is used here because their flow heights
    cannot accurately express the physical position of an envelope window.
    """
    from .vendor.sortware_library import blank_spec
    spec = blank_spec('DIN 5008 – Brief mit Fenster (Form B)')
    spec['page']['margins'] = {'top':'105mm', 'right':'20mm',
                               'bottom':'20mm', 'left':'25mm'}
    spec['decorations']['first'].append({
        'id':'din5008_empfaenger', 'type':'din_address', 'children':[],
        'props': {'form':'B', 'sender':'{{firma.name}} · {{firma.adresse}}',
                  'recipient_name':'{{kunde.name}}',
                  'recipient_address':'{{kunde.adresse}}', 'showGuide':False}})
    spec['story'] = [
        {'id':'brief_title', 'type':'heading', 'props':{'text':'{{beleg.titel}}',
                                                 'level':0},'children':[]},
        {'id':'brief_issuer', 'type':'paragraph', 'props':{'text':'Issuer: {{beleg.bearbeiter}}'}, 'children':[]},
        {'id':'brief_body', 'type':'paragraph', 'props':{'text':'{{beleg.intro_text}}'},
         'children':[]},
        {'id':'brief_note', 'type':'paragraph', 'props':{'text':'{{beleg.bemerkung}}'},
         'children':[]},
    ]
    return spec
