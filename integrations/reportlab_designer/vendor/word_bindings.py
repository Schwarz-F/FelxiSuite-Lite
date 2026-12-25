"""Portable Word-Markerbindung für den isolierten Designer (ohne Sortware-/Qt-Import)."""
import copy
import re
from html import escape
from decimal import Decimal, InvalidOperation


_HOTEL_INHALT = frozenset({
    'name', 'link', 'anbieter', 'adresse', 'zimmer', 'tarif', 'angebot', 'details', 'bedingungen',
    'gesamtpreis', 'preis_pro_nacht', 'preis_pro_person', 'referenzpreis', 'preis_wert',
    'kurzbeschreibung', 'vergleich_notiz', 'foto',
})


def druckbare_hotel_ids(values):
    """Defaults such as currencies, dates and empty skeleton options are not quotes."""
    return sorted({int(m[1]) for key, value in (values or {}).items()
                   if isinstance(key, str) and isinstance(value, (str, int, float))
                   and not isinstance(value, bool) and str(value).strip()
                   and (m := re.fullmatch(r"hotel([1-9][0-9]*)\.([A-Za-z_0-9]+)", key))
                   and m[2] in _HOTEL_INHALT})


def _conditions(text, values):
    pattern=re.compile(r"\{\{\s*#([\w.]+)\s*\}\}(.*?)\{\{\s*/\1\s*\}\}",re.S)
    for _ in range(20):
        new=pattern.sub(lambda m:m[2] if values.get(m[1]) else "",text)
        if new==text: return text
        text=new
    return text


def _values(context, rec):
    # Produktiv liefert der Host dieselben Werte wie documents.fill. Der
    # Standalone-Designer benötigt nur eine eigenständige Demo-Abbildung.
    if isinstance(context.get("word_values"),dict):
        return context["word_values"],context.get("word_rows",[])
    firma=context.get("firma",{});kunde=context.get("kunde",{});beleg=context.get("beleg",{})
    def money(value):
        try: return Decimal(str(value or 0).replace(",","."))
        except InvalidOperation: return Decimal(0)
    values={**(context.get("custom") or {}),**{k:v for k,v in beleg.items() if isinstance(v,(str,int,float))}}
    values.update({"firma."+k:v for k,v in firma.items() if isinstance(v,(str,int,float))})
    values.update({"empfaenger."+k:v for k,v in kunde.items() if isinstance(v,(str,int,float))})
    rows=[];total=Decimal(0);netto=Decimal(0);taxes={}
    for i,item in enumerate(context.get("positionen",[]),1):
        qty=money(item.get("menge"));price=money(item.get("preis"));rate=money(item.get("mwst"));gross=money(item["gesamt"]) if item.get("_rabatt_gebunden") else qty*price
        total+=gross;netto+=gross/(1+rate/100)
        taxes[rate]=taxes.get(rate,Decimal(0))+gross
        try:
            from .sortware_bindings import _textposition
        except ImportError:
            from sortware_bindings import _textposition
        note = _textposition(item)
        rows.append({"item.pos":"" if note else str(i),"item.name":item.get("name",""),"item.beschreibung":item.get("beschreibung",""),
                     "item.leistungsdatum":"" if note else item.get("leistungsdatum", ""),
                     **({"datum": ""} if note else {"datum": item["leistungsdatum"]} if item.get("leistungsdatum") else {}),
                     "item.artikelnr":"" if note else item.get("artikelnr","-"),
                     "item.menge":"" if note else f"{qty:g}",
                     "item.preis":"" if note else f"{price:.2f} EUR",
                     "item.gesamt":"" if note else (f"{item['belastung_brutto']:.2f} EUR\n-{item['rabatt_abzug']:.2f} EUR" if item.get("_rabatt_gebunden") else f"{gross:.2f} EUR"),
                     "item.rabatt":"" if note else item.get("rabatt_fmt",""),
                     "item.mwst":"" if note else f"{rate:g}%"})
    values.setdefault("bestellnr_label", "Referenz")
    values.setdefault("preise_anzeigen","1")
    values.update(summe_brutto=f"{total:.2f} EUR",summe_netto=f"{netto:.2f} EUR",mwst_summe=f"{total-netto:.2f} EUR")
    paid=money(beleg.get("bezahlter_betrag"))
    values.setdefault("summe_bezahlt",f"{paid:.2f} EUR")
    if beleg.get("typ") == "Rechnung":
        values.update({
            "aenderung.fuer": beleg.get("nummer", "R-2026-001"),
            "aenderung.betrag_vorher": f"{total - 10:.2f} EUR",
            "aenderung.betrag_nachher": f"{total:.2f} EUR",
            "aenderung.differenz": "10.00 EUR",
            "aenderung.details": "Beispiel: Position korrigiert.",
            "aenderung.aussteller": "Eigener Rechnungsaussteller",
            "aenderung.hinweis": "",
        })
    values.setdefault("saldo",f"{money(beleg.get('gesamtbetrag',total))-paid:.2f} EUR")
    values.setdefault("zahlung_zeilen",beleg.get("zahlung_info",""))
    values.setdefault("mwst_zeilen","\n".join(f"{rate:g}%: {gross-gross/(1+rate/100):.2f} EUR MwSt. auf {gross:.2f} EUR" for rate,gross in taxes.items() if rate))
    values.setdefault("firma.ustid",firma.get("ustid") or firma.get("ust_id", ""))
    for key in ("intro_text","footer_notes","global_footer","anrede","abbruch_grund"):
        values.setdefault(key,beleg.get(key,""))
    try:
        from .word_fields import word_felder
    except ImportError:
        from word_fields import word_felder
    for feld in word_felder():
        if not feld["key"].startswith("item."):
            values.setdefault(feld["key"], "")
    return values,rows


def binde_word_spec(spec, context):
    """Word-Platzhalter und wiederholte Tabellenzeilen ohne zweite Formularlogik."""
    try:
        from .app.spec import table_row_heights
        from .sortware_bindings import bild_quelle
    except ImportError:
        from app.spec import table_row_heights
        from sortware_bindings import bild_quelle
    spec=copy.deepcopy(spec)
    beleg=context.get("beleg") or {}
    rec={**beleg.get("_word_record",beleg), "empfaenger":context.get("kunde",{}),
         "items":context.get("positionen",[]),"formular_werte":context.get("custom",{})}
    values, rows = _values(context, rec)
    # Hotel blocks use the same flat snapshot keys in the portable designer.
    values = dict(values)
    ids = druckbare_hotel_ids(values)
    for nummer, ident in enumerate(ids, 1):
        key = f'hotel{ident}.name'
        if not str(values.get(key) or '').strip():
            values[key] = f'Hoteloption {nummer}'

    def repeat_block(nodes, gruppe, singular, id_liste):
        begin, finish = '{{' + gruppe + '}}', '{{/' + gruppe + '}}'
        start = next((i for i,n in enumerate(nodes) if n.get('props',{}).get('text','').strip() == begin),None)
        if start is None:return
        end = next((i for i in range(start+1,len(nodes)) if nodes[i].get('props',{}).get('text','').strip() == finish),None)
        if end is None:
            raise ValueError(f'Wiederholungsblock ohne Endmarke {finish}')
        source = nodes[start+1:end]; expanded=[]
        import json
        suffixes = set(re.findall(r"\{\{[#/]?" + singular + r"\.([A-Za-z_][A-Za-z_0-9]*)\}\}", json.dumps(source)))
        def rename(node,ident):
            mapping={}
            def ids(value):
                if isinstance(value,dict):
                    if 'id' in value:mapping[value['id']]=value['id']+'_'+singular+str(ident)
                    for child in value.values():ids(child)
                elif isinstance(value,list):
                    for child in value:ids(child)
            ids(node)
            def transform(value):
                if isinstance(value,dict):return {key:transform(item) for key,item in value.items()}
                if isinstance(value,list):return [transform(item) for item in value]
                if isinstance(value,str):
                    if value == singular + '.foto':
                        return f'{singular}{ident}.foto'
                    value=mapping.get(value,value)
                    for prefix in ('{{', '{{#', '{{/'):
                        value = value.replace(f'{prefix}{singular}.', f'{prefix}{singular}{ident}.')
                    return value
                return value
            return transform(node)
        for number,ident in enumerate(id_liste,1):
            for suffix in suffixes:values.setdefault(f'{singular}{ident}.{suffix}','')
            values[f'{singular}{ident}.nummer']=str(number)
            for node in source:
                clone = rename(node, ident)
                if gruppe == 'hotels' and clone.get('type') == 'paragraph':
                    import html
                    raw = clone.get('props', {}).get('text', '')
                    if '{{#' in raw:
                        visible = _conditions(raw, values)
                        if not html.unescape(re.sub(r'<[^>]+>', '', visible)).strip():
                            continue
                expanded.append(clone)
        # The legacy template put this fixed heading before the repeat marker.
        # Remove it and precisely the intervening empty layout spacers only.
        if gruppe == 'hotels' and not expanded:
            from html import unescape
            def plain(node):
                return unescape(re.sub(r'<[^>]+>', '', node.get('props', {}).get('text', ''))).strip().casefold()
            pos = start - 1
            while pos >= 0 and (nodes[pos].get('type') == 'spacer'
                                or (nodes[pos].get('type') == 'paragraph' and not plain(nodes[pos]))):
                pos -= 1
            if pos >= 0 and plain(nodes[pos]) == 'die hoteloptionen im detail':
                start = pos
        nodes[start:end+1]=expanded
    repeat_block(spec['story'], 'hotels', 'hotel', ids)
    service_ids = sorted(int(match[1]) for key, value in values.items()
                         if value and (match := re.fullmatch(r"leistung([1-9][0-9]*)\.nummer", key)))
    repeat_block(spec['story'], 'leistungen', 'leistung', service_ids)
    values.setdefault('zusatzvergleich', 'Keine Zusatzleistungen eingetragen')
    def text(t, extra=None):
        v={**values,**(extra or {})}
        # Kompakte Rechnungs-Zeile enthält ein festes Multiplikations-
        # zeichen zwischen Mengen- und Preis-Marker. Bei Textpositionen
        # den GANZEN Ausdruck entfernen, nicht nur beide Zahlen.
        if (extra is not None and extra.get('item.menge') == ''
                and extra.get('item.preis') == ''):
            t = re.sub(r'(?:<br\s*/?>\s*)?\{\{item\.menge\}\}\s*[×x]\s*\{\{item\.preis\}\}',
                       '', t)
        t=_conditions(t,v)
        return re.sub(r"\{\{\s*([\w.]+)\s*\}\}",
                      lambda m: escape(str(v[m[1]])).replace("\n","<br/>") if m[1] in v else m[0], t)
    bindings = spec.setdefault("_sortwareDocumentBindings", {})
    def mark(node, slot, raw, row_index=None):
        keys=[]
        for token in re.findall(r"\{\{\s*([\w.]+)\s*\}\}", raw if isinstance(raw,str) else ""):
            if row_index is not None and token.startswith("item."):
                token += ":" + str(row_index)
            if token not in keys:
                keys.append(token)
        if keys and node.get("id"):
            bindings.setdefault(node["id"], {})[slot] = keys
    def visit(nodes,extra=None,row_index=None):
        for node in nodes:
            p=node.get("props",{})
            if node.get('type') == 'document_header':
                for key in ('company_text', 'recipient_text', 'details_text', 'sender_text'):
                    mark(node,key,p.get(key,""),row_index)
                    p[key] = text(p.get(key, ''), extra)
            if node.get("type")=="table" and p.get("wordRepeatRows"):
                children={x["id"]:x for x in node.get("children",[])}
                source_rows = p.get("data", [])
                source_heights = table_row_heights(p.get("rowHeights"), len(source_rows))
                data=[]; newchildren=[]; indexmap={}; heights=[]; discount_pairs=[]
                for i,row in enumerate(source_rows):
                    start=len(data)
                    repeats=rows if i in p["wordRepeatRows"] else [None]
                    for repeat_index, item in enumerate(repeats):
                        # A compact position contains name, quantity/price and an
                        # optional multi-line description. The deduction must be
                        # at the same physical baseline as its caption, even if
                        # the description wraps. Split only the logical item's
                        # presentation into a borderless continuation row.
                        discount=None
                        if item and item.get("item.rabatt") and p.get("wordPositionTable") and p.get("borders")=="none":
                            amounts=str(item.get("item.gesamt", "")).splitlines()
                            label="Rabatt: "+str(item["item.rabatt"])
                            desc=str(item.get("item.beschreibung", ""))
                            columns={}
                            for column,source_cell in enumerate(row):
                                if not isinstance(source_cell,dict):continue
                                for nid in source_cell.get("nodes",[]):
                                    candidate=children.get(nid,{})
                                    raw=candidate.get("props",{}).get("text", "")
                                    for field in ("beschreibung","gesamt"):
                                        if candidate.get("type")=="paragraph" and "{{item."+field+"}}" in raw:
                                            columns[field]=(column,candidate)
                            if (len(amounts)==2 and amounts[1].startswith("-") and desc.endswith(label)
                                and set(columns)=={"beschreibung","gesamt"} and columns["beschreibung"][0]!=columns["gesamt"][0]):
                                discount=(label,amounts[1],columns)
                                item={**item,"item.beschreibung":desc[:-len(label)].rstrip("\n"),"item.gesamt":amounts[0]}
                        if source_heights is not None:
                            heights.append(source_heights[i])
                        newrow=[]
                        for col, cell in enumerate(row):
                            if isinstance(cell,dict):
                                copied=[copy.deepcopy(children[n]) for n in cell.get("nodes",[]) if n in children]
                                for c in copied: c["id"] = c["id"] + "_row" + str(repeat_index)
                                visit(copied,item,repeat_index if item is not None else row_index)
                                newchildren.extend(copied)
                                newrow.append({"nodes":[c["id"] for c in copied]})
                            else:
                                mark(node,f"data:{len(data)}:{col}",cell,repeat_index if item is not None else row_index)
                                newrow.append(text(cell,item) if isinstance(cell,str) else cell)
                        data.append(newrow)
                        if discount:
                            label,abzug,columns=discount
                            main_index=len(data)-1
                            continuation=["" for _ in row]
                            for field,value in (("beschreibung",label),("gesamt",abzug)):
                                col,template=columns[field]
                                sub=copy.deepcopy(template)
                                sub["id"]=template["id"]+"_discount_row"+str(repeat_index)
                                # Preserve the selected column's original font/style;
                                # use only the explicit rebate label or signed amount.
                                raw=template["props"].get("text", "")
                                font=re.match(r"(<font\b[^>]*>).*?</font>\s*$",raw,re.S)
                                token="{{item.rabatt}}" if field=="beschreibung" else "{{item.gesamt}}"
                                sub["props"]["text"]=(font[1]+token+"</font>") if font else token
                                visit([sub],{**item,"item.rabatt":label,"item.gesamt":abzug},repeat_index)
                                newchildren.append(sub)
                                continuation[col]={"nodes":[sub["id"]]}
                            data.append(continuation)
                            if source_heights is not None:heights.append(None)
                            discount_pairs.append((main_index,len(data)-1,len(str(item.get("item.beschreibung", "")))<900 and str(item.get("item.beschreibung", "")).count("\n")<12))
                    indexmap[i]=(start,max(start,len(data)-1))
                p["data"]=data
                if source_heights is not None:
                    p["rowHeights"] = heights
                for cmd in p.get("commands",[]):
                    if isinstance(cmd,list) and len(cmd)>2:
                        if cmd[1][1]>=0: cmd[1][1]=indexmap[cmd[1][1]][0]
                        if cmd[2][1]>=0: cmd[2][1]=indexmap[cmd[2][1]][1]
                if discount_pairs:
                    cmds=p.setdefault("commands",[])
                    for upper,lower,keep_together in discount_pairs:
                        # No new visible position number, date, charge separator
                        # or extra vertical cell margin between both halves.
                        cmds.extend([["BOTTOMPADDING",[0,upper],[-1,upper],0],
                                     ["TOPPADDING",[0,lower],[-1,lower],0]])
                        if keep_together:cmds.append(["NOSPLIT",[0,upper],[-1,lower]])
                node["children"]=newchildren
                p.pop("wordRepeatRows",None)
                continue
            if node.get("type") == "table" and isinstance(p.get("data"), list):
                for ri,row in enumerate(p["data"]):
                    if isinstance(row,list):
                        for ci,cell in enumerate(row):
                            mark(node,f"data:{ri}:{ci}",cell,row_index)
                p["data"] = [[text(cell, extra) if isinstance(cell, str) else cell for cell in row]
                             if isinstance(row, list) else row for row in p["data"]]
            for key in ("text", "title", "subtitle", "caption"):
                if isinstance(p.get(key), str):
                    mark(node,key,p[key],row_index)
                    p[key] = text(p[key], extra)
            if p.get("sortwareImageId"): p["file"]=bild_quelle(p["sortwareImageId"],context)
            visit(node.get("children",[]),extra,row_index)
    visit(spec["story"])
    for nodes in spec.get("decorations",{}).values(): visit(nodes)
    return spec

