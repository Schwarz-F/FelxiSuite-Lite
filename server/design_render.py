"""Shared, headless ReportLab renderer for verified portable central snapshots."""
from decimal import Decimal
from server.portable_design import validate_design, design_hash, STORY_TYPES, DECORATION_TYPES, _Markup, _image
from server.followup_details import normalize_details,LABELS,DATE_FIELDS
from integrations.reportlab_designer.vendor import sortware_bindings
from integrations.reportlab_designer.vendor.issuer import dokument_issuer
from integrations.reportlab_designer.vendor.app.spec import load_spec
from integrations.reportlab_designer.vendor.app.render import render_pdf
from datetime import date
import json
import re
import unicodedata

def _money(x):
    return f"{Decimal(x):,.2f}".replace(","," ").replace(".",",").replace(" ",".")+" EUR"

def _unit_money(x):
    value=format(Decimal(x),"f")
    whole,dot,fraction=value.partition(".")
    return whole+","+fraction.ljust(2,"0")+" EUR"

def _context(data,resolved,*,number=None):
    company=data["company_profile_snapshot"]; customer=data["customer_snapshot"];kind=data["kind"]
    details=normalize_details(kind,data.get("details",{}))
    financial=kind in ("Bestellbestätigung","Rechnung")
    addr=[customer.get("name2"),customer.get("strasse"),customer.get("adresszusatz"),
          " ".join(filter(None,(customer.get("plz"),customer.get("ort")))),customer.get("land")]
    doc={"titel":kind+" (Entwurf)","typ":kind,"nummer_label":"Interner Bezugsauftrag" if data.get("parent_number") else "Status","nummer":data.get("parent_number") or "Entwurf ohne Nummer",
         "bestellnr":data.get("parent_number",""),"datum":date.fromisoformat(details["document_date"]).strftime("%d.%m.%Y") if details.get("document_date") else "",
         "bearbeiter":dokument_issuer({"bearbeiter": data.get("issuer")}),"betreff":details.get("subject",""),"bemerkung":details.get("note",""),
         "referenz":details.get("customer_reference",""),"gesamt":_money(data["totals"]["gross"]) if financial else "",
         "netto":_money(data["totals"]["net"]) if financial else "",
         "mwst":_money(data["totals"]["vat"]) if financial else ""}
    if number is not None:
        doc.update(titel=kind,nummer_label="Dokumentnummer",nummer=number)
    extra=[]
    for key in ("subject","document_date","customer_reference","planned_delivery_date","delivery_date","service_start","service_end","service_location","payment_due_date"):
        if key in details:extra.append(LABELS[key]+": "+(date.fromisoformat(details[key]).strftime("%d.%m.%Y") if key in DATE_FIELDS else details[key]))
    for key in ("delivery_name","delivery_name2","delivery_address_extra","delivery_street","delivery_postcode","delivery_city","delivery_country"):
        if details.get(key):extra.append(LABELS[key]+": "+details[key])
    if kind=="Rechnung":
        extra.append("Brutto vor Rabatt: "+_money(data["original_gross"]))
        if data.get("calculation_version")==2:
            extra.extend(("Positionsrabatte: -"+_money(data["line_discount_gross"]),"Brutto nach Positionsrabatten: "+_money(data["subtotal_after_line_discounts"]),"Gesamtrabatt "+data["discount_percent"].replace(".",",")+" %: -"+_money(data["invoice_discount_gross"])))
        else:extra.append("Rabatt "+data["discount_percent"]+" %: -"+_money(data["discount_gross"]))
        extra.extend(("Netto: "+doc["netto"],"MwSt.: "+doc["mwst"]))
        for group in data["totals"]["tax_groups"]:
            extra.append("MwSt. "+group["tax_rate"].replace(".",",")+" %: "+_money(group["vat"]))
    if kind=="Rechnung" and number is not None:
        extra.append("Steuerreferenz: "+(company.get("ustid") or company.get("steuernummer") or ""))
    if data.get("status")=="travel_contract_invoice_draft":
        source=data["source_contract"];contract=data["source_contract_snapshot"];plan=contract["source_travel"]
        extra.extend(("Bezug: Reisevertragsentwurf (Revision "+str(source["revision"])+")",
                      "Vertragsquelle: "+source["id"],
                      "Reiseplanung: "+contract["plan_snapshot"]["werte"]["reise.ziel"]+" | Planungsrevision "+str(plan["revision"])))
        if data.get("note") and data["note"]!=doc["bemerkung"]:extra.append("Entwurfsnotiz: "+data["note"])
    doc["intro_text"]="\n".join(extra)
    doc["_word_record"]={"ausgabe":{"format_spec":resolved["output"]["spec"],**resolved["output"]["spec"]["output_format"],
            "format_id":resolved["output"]["id"],"format_revision":resolved["output"]["revision"]}}
    rows=[]
    for i,line in enumerate(data["lines"],1):
        p=line["product_snapshot"]
        row={"nr":str(i),"name":p["name"],"artikelnr":p["artikelnr"],"beschreibung":p.get("beschreibung",""),
             "menge":str(line["quantity"]).replace(".",","),"einheit":p.get("einheit","")}
        if financial:row.update(preis_fmt=_money(p["unit_gross"]),gesamt_fmt=_money(line["gross"]),preis=p["unit_gross"],gesamt=line["gross"],mwst=p["tax_rate"])
        if kind=="Rechnung" and data.get("calculation_version")==2:
            row["preis_fmt"]=_unit_money(p["unit_gross"])
            row["name"] += "\n"+" | ".join(("Basis: "+_money(line["original_gross"]),"Pos.-Rabatt: -"+_money(line["line_discount_gross"]),"Rest: "+_money(Decimal(line["original_gross"])-Decimal(line["line_discount_gross"])),"Gesamtrabatt-Anteil: -"+_money(line["invoice_discount_gross"]),"MwSt. "+p["tax_rate"].replace(".",",")+" %"))
            if p.get("beschreibung"):row["name"] += "\n"+p["beschreibung"]
        elif kind=="Rechnung":
            if Decimal(line["discount_gross"]):row["name"] += " (Rabatt: -"+_money(line["discount_gross"])+")"
            if number is not None:
                row["name"] += " | MwSt. "+p["tax_rate"].replace(".",",")+" %"
                if p.get("beschreibung"):row["name"] += "\n"+p["beschreibung"]
        if data.get("status")=="travel_contract_invoice_draft" and p.get("artikelnr"):row["name"] += "\nArtikel: "+p["artikelnr"]
        rows.append(row)
    return {"firma":{"name":company["name"],"adresse":"\n".join(company["adresse_zeilen"]),"adresse_zeilen":company["adresse_zeilen"],
                     "kontakt":company["kontakt"],"email":company["email"],"telefon":company["telefon"],"ust_id":company["ustid"],"logo":""},
            "kunde":{"name":customer["name"],"kundennr":customer["kundennr"],"adresse":"\n".join(x for x in addr if x),"adresse_zeilen":[x for x in addr if x]},
            "beleg":doc,"positionen":rows,"custom":{},"formular":{}}

def _validate_snapshot_text(value):
    # Do not let data values turn into a second pass of template substitutions,
    # or inject invisible control characters into a rendered document.
    if isinstance(value, str):
        if re.search(r"\{\{\s*[A-Za-z_]", value) or any(unicodedata.category(c).startswith("C") and c not in "\n\r\t" for c in value):
            raise ValueError("Nicht darstellbarer Belegtext.")
    elif isinstance(value, dict):
        for item in value.values():_validate_snapshot_text(item)
    elif isinstance(value, list):
        for item in value:_validate_snapshot_text(item)


def _audit_bound(bound):
    if bound.get("fonts") or bound.get("build",{}).get("toc") or len(json.dumps(bound,ensure_ascii=False).encode("utf-8"))>2*1024*1024:
        raise ValueError("Gebundenes Layout außerhalb der Servergrenzen.")
    cells=0
    for nodes,allowed in [(bound.get("story",[]),STORY_TYPES),*((nodes,DECORATION_TYPES) for nodes in bound.get("decorations",{}).values())]:
        for node in nodes:
            if node["type"] not in allowed or node.get("children"):
                raise ValueError("Unsicherer gebundener Layouttyp.")
            props=node["props"]
            if "file" in props:_image(props["file"])
            if "data" in props:
                for row in props["data"]:
                    cells+=len(row)
                    for cell in row:
                        if not isinstance(cell,str):raise ValueError("Ungültiger Tabelleninhalt.")
                        parser=_Markup();parser.feed(cell);parser.close()
            for key in ("text","company_text","recipient_text","details_text","sender_text","caption","format"):
                if key in props:
                    parser=_Markup();parser.feed(props[key]);parser.close()
    if cells>20000:raise ValueError("Gebundene Tabellen zu groß.")


def render_followup(data,resolved):
    """Render a draft only, with an unavoidable visible watermark on every page."""
    return _render(data,resolved)


def _render(data,resolved,*,number=None):
    if data["kind"] not in ("Bestellbestätigung","Lieferschein","Leistungsnachweis","Rechnung") or not 1<=len(data["lines"])<=100:
        raise ValueError("Ungültiger Folgebeleg.")
    linked=data.get("status")=="travel_contract_invoice_draft"
    if linked:
        from core.travel_contract_invoice_fields import checked_snapshot
        checked_snapshot(data)
        if number is not None:raise ValueError("Linked draft cannot be issued")
    _validate_snapshot_text(data)
    spec=validate_design(resolved["template"]["spec"],"template")
    output=validate_design(resolved["output"]["spec"],"output")
    for role,validated in (("template",spec),("output",output)):
        if resolved[role].get("sha256") is not None and design_hash(validated)!=resolved[role]["sha256"]:
            raise ValueError("Vorlagenprüfsumme verändert.")
    ctx=_context(data,resolved,number=number)
    if number is not None and data["kind"]=="Rechnung" and ctx["beleg"]["bestellnr"]:
        # A default invoice uses its ordinary editable details paragraph for
        # the parent reference. Custom layouts with a dedicated binding keep
        # that binding alone, to avoid duplicate reference labels.
        body="\n".join(node["props"].get("text","") for node in spec["story"] if node["type"] in ("paragraph","heading"))
        if not re.search(r"\{\{\s*beleg\.bestellnr\s*\}\}",body):
            ctx["beleg"]["intro_text"] += "\nBezugsauftrag: "+ctx["beleg"]["bestellnr"]
    if linked:_validate_linked_preview_layout(resolved,spec,ctx)
    if number is not None:
        if data["kind"]=="Rechnung":_validate_invoice_candidate_layout(data,resolved,spec,ctx,number)
        else:_validate_confirmation_layout(data,resolved,spec,output,ctx,number)
    bound=sortware_bindings.bind_spec(spec,ctx)
    _audit_bound(bound)
    warnings=[]
    pdf=render_pdf(load_spec(bound),warnings=warnings,ensure_page=True)
    if warnings:raise ValueError("Layout konnte nicht vollständig gerendert werden.")
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype="pdf") as doc:
        if not 1<=doc.page_count<=100 or doc.is_encrypted or doc.embfile_count():raise ValueError("Ungültige Layoutvorschau.")
        for page in doc:
            if page.get_links():raise ValueError("Externe oder aktive Verknüpfungen nicht erlaubt.")
            if number is not None:continue
            box=fitz.Rect(0,0,page.rect.width,19)
            if linked and page.get_text("words",clip=box):raise ValueError("Content overlaps draft watermark")
            page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
            remaining=page.insert_textbox(box+fitz.Rect(4,4,-4,-1),"UNVERBINDLICHER ENTWURF - NICHT ZUR ZAHLUNG",
                                fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)
            if remaining<0:raise ValueError("Entwurfskennzeichnung konnte nicht eingefügt werden.")
        if data["kind"]=="Rechnung":
            # A user-bound template may rearrange the summary, but cannot present a
            # misleading invoice draft by silently suppressing the authoritative figures.
            visible=" ".join(" ".join(page.get_text() for page in doc).split())
            required=[ctx["beleg"]["titel"],ctx["beleg"]["gesamt"],ctx["beleg"]["netto"],ctx["beleg"]["mwst"],"Brutto vor Rabatt: "+_money(data["original_gross"])]
            if data.get("calculation_version")==2:
                # Bind real position columns rather than allowing a custom template
                # to omit prices/quantities or replace them with a static summary.
                columns=[]
                for node in spec.get("story",[]):
                    props=node["props"]
                    if node["type"]=="table" and props.get("sortwareRows")=="positionen":
                        columns.append({value.split(":",1)[0] for value in props.get("sortwareColumns","").split(";")})
                if not any({"name","menge","preis_fmt","gesamt_fmt"}<=col for col in columns):raise ValueError("Rechnungsentwurfsvorlage benötigt Positions-, Mengen-, Preis- und Gesamtspalten.")
                required.extend(("Positionsrabatte: -"+_money(data["line_discount_gross"]),"Brutto nach Positionsrabatten: "+_money(data["subtotal_after_line_discounts"]),"-"+_money(data["invoice_discount_gross"])))
                for line in data["lines"]:
                    p=line["product_snapshot"]
                    required.extend((p["name"],"Basis: "+_money(line["original_gross"]),"Pos.-Rabatt: -"+_money(line["line_discount_gross"]),"Gesamtrabatt-Anteil: -"+_money(line["invoice_discount_gross"]),_unit_money(p["unit_gross"]),_money(line["gross"]),"MwSt. "+p["tax_rate"].replace(".",",")+" %"))
                    if p.get("beschreibung"):required.append(p["beschreibung"])
            else:required.append("-"+_money(data["discount_gross"]))
            if linked:
                required.extend((ctx["firma"]["name"],*ctx["firma"]["adresse_zeilen"],ctx["kunde"]["name"],*ctx["kunde"]["adresse_zeilen"],ctx["beleg"]["nummer"],ctx["beleg"]["bearbeiter"],"Issuer:",ctx["beleg"]["bemerkung"],*ctx["beleg"]["intro_text"].splitlines()))
                for position in ctx["positionen"]:required.extend((position["menge"],position["einheit"],position["artikelnr"]))
            if not all(" ".join(value.split()) in visible for value in required):raise ValueError("Rechnungsentwurfsvorlage zeigt nicht alle Summen und Rabatte.")
        if number is not None:
            _validate_candidate_text(doc,ctx,required_issuer=bool(data.get("issuer")),required_unit=data["kind"]=="Rechnung")
            if data["kind"]=="Rechnung":
                # Deliberately never produce a payable invoice from the closed pilot.
                for page in doc:
                    box=fitz.Rect(0,0,page.rect.width,19)
                    page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
                    if page.insert_textbox(box+fitz.Rect(4,4,-4,-1),"TECHNISCHER ARCHIVTEST - NICHT ZUR ZAHLUNG",fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)<0:raise ValueError("Missing pilot watermark")
        result=doc.tobytes(garbage=4,deflate=True)
    if not result.startswith(b"%PDF-") or len(result)>4*1024*1024:raise ValueError("Ungültige Layoutvorschau.")
    return result


def render_confirmation_candidate(data,resolved,number):
    """Internal pre-commit rendering candidate. No issuance, API or number allocation.

    This is only the technical layout gate for a future atomic issuance service.
    Caller must authenticate, allocate the number transactionally and archive the
    exact returned bytes before allowing final output. No legal sufficiency claim.
    """
    if data["kind"]!="Bestellbestätigung" or not isinstance(number,str) or not number:raise ValueError("Confirmation number required")
    return _render(data,resolved,number=number)


def _validate_confirmation_layout(data,resolved,spec,output,ctx,number):
    from server.followup_details import missing_draft_details
    from server.numbering import _format
    if data["kind"]!="Bestellbestätigung" or missing_draft_details(data["kind"],data["details"]):
        raise ValueError("Incomplete confirmation")
    binding=resolved.get("binding",{})
    fmt=binding.get("data",{})
    if binding.get("code")!="confirmation" or type(binding.get("revision")) is not int or binding["revision"]<1:
        raise ValueError("Confirmation binding required")
    for role in ("template","output"):
        if (fmt.get(role+"_id"),fmt.get(role+"_revision"))!=(resolved[role].get("id"),resolved[role].get("revision")) or not resolved[role].get("sha256"):
            raise ValueError("Exact bound revisions required")
    d=date.fromisoformat(data["details"]["document_date"])
    if fmt["period"] not in ("year","month") or fmt["prefix"]=="BEST":raise ValueError("Confirmation numbering format invalid")
    period=f"{d.year:04d}-{d.month:02d}" if fmt["period"]=="month" else f"{d.year:04d}"
    _format("FOLLOWUP_CONFIRMATION",period,fmt["prefix"],fmt["width"])
    if not re.fullmatch(re.escape(fmt["prefix"]+"-"+period+"-")+r"[0-9]{"+str(fmt["width"])+r"}",number) or int(number.rsplit("-",1)[1])<1:
        raise ValueError("Document number does not match bound format")
    if not ctx["firma"]["name"].strip() or not ctx["firma"]["adresse_zeilen"] or not ctx["kunde"]["name"].strip() or any(not data["customer_snapshot"].get(k,"").strip() for k in ("strasse","plz","ort")):
        raise ValueError("Missing party details")
    # Technical minimum: require real bindings, not a coincidentally matching
    # literal in the template. Use the existing native position table.
    story=spec.get("story",[])
    body="\n".join(node["props"].get("text","") for node in story if node["type"] in ("paragraph","heading"))
    required={"beleg.titel","beleg.nummer","beleg.datum","beleg.bestellnr","beleg.gesamt","beleg.netto","beleg.mwst"}
    if data.get("issuer"):
        required.add("beleg.bearbeiter")
    if not required<=set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}",body)):
        raise ValueError("Required confirmation bindings missing")
    tables=[node for node in story if node["type"]=="table" and node["props"].get("sortwareRows")=="positionen"]
    if len(tables)!=1:raise ValueError("One bound position table required")
    fields={col.split(":",1)[0].strip() for col in tables[0]["props"].get("sortwareColumns","").split(";")}
    if not {"name","artikelnr","menge","preis_fmt","gesamt_fmt"}<=fields:
        raise ValueError("Incomplete position table bindings")
    if ctx["beleg"]["bemerkung"] and "{{beleg.bemerkung}}" not in body.replace(" ",""):
        raise ValueError("Note binding missing")
    if ctx["beleg"]["intro_text"] and "{{beleg.intro_text}}" not in body.replace(" ",""):
        raise ValueError("Details binding missing")


def _validate_candidate_text(pdf,ctx,*,required_issuer=False,required_unit=False):
    """Reject visibly omitted core data; not a legal or arbitrary-template audit."""
    def norm(text):return " ".join(text.split())
    text=norm("\n".join(p.get_text() for p in pdf))
    if "UNVERBINDLICHER ENTWURF" in text.upper() or "NICHT ZUR ZAHLUNG" in text.upper():
        raise ValueError("Draft marking in candidate")
    wanted=[ctx["firma"]["name"],*ctx["firma"]["adresse_zeilen"],ctx["kunde"]["name"],*ctx["kunde"]["adresse_zeilen"]]
    wanted.extend(ctx["beleg"][k] for k in ("titel","nummer","bestellnr","datum","gesamt","netto","mwst","bemerkung"))
    wanted.extend(ctx["beleg"]["intro_text"].splitlines())
    if required_issuer:
        wanted.append(ctx["beleg"]["bearbeiter"])
        if "Issuer:" not in text:
            raise ValueError("Confirmation PDF misses Issuer label")
    for row in ctx["positionen"]:
        wanted.extend(row[k] for k in ("name","artikelnr","menge","preis_fmt","gesamt_fmt"))
        if required_unit:wanted.append(row["einheit"])
    if any(norm(value) not in text for value in wanted if value):
        raise ValueError("Confirmation PDF misses required snapshot text")


def render_invoice_archive_candidate(data,resolved,number):
    """Closed technical archive only; every page remains explicitly not payable."""
    if data["kind"]!="Rechnung" or not isinstance(number,str) or not number:raise ValueError("Invoice number required")
    return _render(data,resolved,number=number)


def _validate_invoice_candidate_layout(data,resolved,spec,ctx,number):
    from server.followup_details import missing_draft_details
    from server.numbering import _format
    if missing_draft_details("Rechnung",data["details"]) or not data.get("issuer"):
        raise ValueError("Incomplete invoice archive candidate")
    company=data["company_profile_snapshot"]
    if not company.get("ustid") and not company.get("steuernummer"):
        raise ValueError("Missing tax reference")
    if not ctx["firma"]["name"].strip() or not ctx["firma"]["adresse_zeilen"] or not ctx["kunde"]["name"].strip() or any(not data["customer_snapshot"].get(k,"").strip() for k in ("strasse","plz","ort")):
        raise ValueError("Missing party details")
    binding=resolved["binding"]; fmt=binding["data"]
    if binding["code"]!="invoice" or type(binding["revision"]) is not int or binding["revision"]<1:
        raise ValueError("Invoice binding required")
    for role in ("template","output"):
        if (fmt.get(role+"_id"),fmt.get(role+"_revision"))!=(resolved[role].get("id"),resolved[role].get("revision")) or not resolved[role].get("sha256"):
            raise ValueError("Exact bound revisions required")
    d=date.fromisoformat(data["details"]["document_date"])
    if fmt["period"] not in ("year","month") or fmt["prefix"]=="BEST":raise ValueError("Invoice numbering format invalid")
    period=f"{d.year:04d}-{d.month:02d}" if fmt["period"]=="month" else str(d.year)
    _format("FOLLOWUP_INVOICE",period,fmt["prefix"],fmt["width"])
    if not re.fullmatch(re.escape(fmt["prefix"]+"-"+period+"-")+r"[0-9]{"+str(fmt["width"])+r"}",number) or int(number.rsplit("-",1)[1])<1:
        raise ValueError("Number does not match binding")
    story=spec.get("story",[])
    body="\n".join(node["props"].get("text","") for node in story if node["type"] in ("paragraph","heading"))
    required={"beleg.titel","beleg.nummer","beleg.datum","beleg.bearbeiter","beleg.gesamt","beleg.intro_text"}
    if ctx["beleg"]["bemerkung"]:required.add("beleg.bemerkung")
    if ctx["beleg"]["bestellnr"] and ("Bezugsauftrag: "+ctx["beleg"]["bestellnr"]) not in ctx["beleg"]["intro_text"].splitlines():
        required.add("beleg.bestellnr")
    if not required<=set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}",body)):raise ValueError("Required invoice bindings missing")
    tables=[node for node in story if node["type"]=="table" and node["props"].get("sortwareRows")=="positionen"]
    if len(tables)!=1:raise ValueError("One bound position table required")
    fields={col.split(":",1)[0].strip() for col in tables[0]["props"].get("sortwareColumns","").split(";")}
    if not {"name","artikelnr","menge","einheit","preis_fmt","gesamt_fmt"}<=fields:raise ValueError("Incomplete position table bindings")
    if any(not str(row.get("einheit","")).strip() for row in ctx["positionen"]):raise ValueError("Explicit invoice position unit required")


def _validate_linked_preview_layout(resolved,spec,ctx):
    from server.creditor_design import _nodes,_strings,OUTGOING_MARKER,OUTGOING_LITERAL
    binding=resolved["binding"];fmt=binding["data"]
    if binding.get("code")!="invoice" or type(binding.get("revision")) is not int or binding["revision"]<1:raise ValueError("Exact normal invoice binding required")
    for role in ("template","output"):
        if (fmt.get(role+"_id"),fmt.get(role+"_revision"))!=(resolved[role].get("id"),resolved[role].get("revision")) or not resolved[role].get("sha256"):raise ValueError("Exact bound revisions required")
    for node in _nodes(spec):
        if node["type"]=="image":raise ValueError("Standalone images not allowed in linked invoice draft")
        for value in _strings({k:v for k,v in node.get("props",{}).items() if k!="file"}):
            if OUTGOING_LITERAL.search(value) or any(OUTGOING_MARKER.search(m) for m in re.findall(r"\{\{\s*([\w.]+)\s*\}\}",value)):raise ValueError("Payment content forbidden in linked invoice draft")
    body="\n".join(node["props"].get("text","") for node in spec["story"] if node["type"] in ("paragraph","heading"))
    required={"beleg.titel","beleg.nummer","beleg.bearbeiter","beleg.gesamt","beleg.intro_text"}
    if ctx["beleg"]["bemerkung"]:required.add("beleg.bemerkung")
    if not required<=set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}",body)):raise ValueError("Linked invoice source or data binding missing")
    tables=[n for n in spec["story"] if n["type"]=="table" and n["props"].get("sortwareRows")=="positionen"]
    if len(tables)!=1:raise ValueError("Normal invoice position table required")
    columns={v.split(":",1)[0] for v in tables[0]["props"].get("sortwareColumns","").split(";")}
    if not {"name","menge","einheit","preis_fmt","gesamt_fmt"}<=columns:raise ValueError("Complete invoice table required")
