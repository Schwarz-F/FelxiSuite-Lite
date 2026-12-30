"""Exact incoming invoice draft using the normal compact portable invoice."""
from datetime import date
from decimal import Decimal
from core.creditor_invoice_fields import checked_snapshot
from server.portable_design import validate_design,design_hash
from server.creditor_design import CODE,MARKER,validate_creditor_design,no_outgoing_content
from server.design_render import _context,_money,_unit_money,_validate_snapshot_text,_audit_bound
from integrations.reportlab_designer.vendor import sortware_bindings
from integrations.reportlab_designer.vendor.app.spec import load_spec
from integrations.reportlab_designer.vendor.app.render import render_pdf

WATERMARK="UNVERBINDLICHER EINGANGSRECHNUNGSENTWURF - KEINE BUCHUNG"


def context(data,resolved):
    supplier=data["supplier_snapshot"];details=data["details"]
    # Reuse the ordinary invoice monetary display, never assign a fictitious
    # customer number to a real supplier.
    private={**data,"customer_snapshot":{"name":supplier["name"],"kundennr":""},
             "issuer":data["recorded_by"],"details":{}}
    if not data["lines"]:
        private.update(totals={"gross":"0","net":"0","vat":"0","tax_groups":[]},
                       original_gross="0",line_discount_gross="0",subtotal_after_line_discounts="0",
                       invoice_discount_gross="0",discount_percent="0")
    ctx=_context(private,resolved)
    addr=data["supplier_address"]["adresse_zeilen"]
    ctx["kunde"].update(adresse="\n".join(addr),adresse_zeilen=addr)
    ctx["kunde"].pop("kundennr",None)
    ctx["kunde"]["lieferantennr"]=supplier.get("lieferantennr","")
    doc=ctx["beleg"];doc.pop("nummer",None);doc.pop("nummer_label",None);doc.pop("bestellnr",None)
    def d(k):return date.fromisoformat(details[k]).strftime("%d.%m.%Y") if details.get(k) else ""
    doc.update(titel="Eingangsrechnung",typ="Rechnung",originalbelegnummer=details.get("originalbelegnummer",""),
               originalbelegdatum=d("originalbelegdatum"),betreff=details.get("subject",""),
               bemerkung=details.get("note",""))
    labels={"eingangsdatum":"Eingangsdatum","original_faellig":"Fällig am (Original)","kostenkategorie":"Kostenkategorie","zahlungsreferenz":"Zahlungsreferenz","subject":"Betreff"}
    for k in ("eingangsdatum","original_faellig","kostenkategorie","zahlungsreferenz"):
        doc[k]=d(k) if k in ("eingangsdatum","original_faellig") else details.get(k,"")
    extra=[labels[k]+": "+(d(k) if k in ("eingangsdatum","original_faellig") else details[k]) for k in labels if details.get(k)]
    if supplier.get("lieferantennr"):extra.append("Lieferantennr.: "+supplier["lieferantennr"])
    if data["lines"]:extra.append(doc["intro_text"])
    else:
        doc.update(gesamt="Nicht erfasst",netto="",mwst="")
        extra.append("Noch keine Positionen erfasst")
    doc["intro_text"]="\n".join(extra)
    return ctx


def render_creditor_preview(data,resolved):
    checked_snapshot(data);_validate_snapshot_text(data)
    binding=resolved["binding"]
    if binding["code"]!=CODE or type(binding["revision"]) is not int or binding["revision"]<1:raise ValueError("Exact creditor binding required")
    specs={}
    for role in ("template","output"):
        d=resolved[role];spec=specs[role]=validate_design(d["spec"],role)
        if (d["id"],d["revision"])!=(binding["data"][role+"_id"],binding["data"][role+"_revision"]) or design_hash(spec)!=d["sha256"]:raise ValueError("Exact creditor design revisions required")
    spec=validate_creditor_design(specs["template"]);spec.pop(MARKER)
    no_outgoing_content(specs["output"])
    ctx=context(data,resolved)
    bound=sortware_bindings.bind_spec(spec,ctx)
    _audit_bound(bound);warnings=[]
    pdf=render_pdf(load_spec(bound),warnings=warnings,ensure_page=True)
    if warnings:raise ValueError("Native creditor layout incomplete")
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype="pdf") as document:
        if not 1<=document.page_count<=100 or document.is_encrypted or document.embfile_count():raise ValueError("Invalid native creditor preview")
        texts=[]
        for page in document:
            if page.get_links():raise ValueError("Active creditor links forbidden")
            texts.append(page.get_text())
            box=fitz.Rect(0,0,page.rect.width,19)
            if any(fitz.Rect(*word[:4]).intersects(box) for word in page.get_text("words")):raise ValueError("Text overlaps creditor watermark")
            page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
            if page.insert_textbox(box+fitz.Rect(4,4,-4,-1),WATERMARK,fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)<0:raise ValueError("Creditor draft watermark unavailable")
        visible=" ".join(" ".join(texts).split())
        doc=ctx["beleg"]; required=[ctx["firma"]["name"],ctx["kunde"]["name"],*ctx["firma"]["adresse_zeilen"],*ctx["kunde"]["adresse_zeilen"],
            doc["titel"],doc["originalbelegnummer"],doc["originalbelegdatum"],doc["bearbeiter"],doc["gesamt"],doc["bemerkung"],*doc["intro_text"].splitlines()]
        for line in data["lines"]:
            p=line["product_snapshot"]
            required.extend((p["name"],p.get("beschreibung",""),str(line["quantity"]).replace(".",","),_unit_money(p["unit_gross"]),_money(line["gross"]),
               "Basis: "+_money(line["original_gross"]),"Pos.-Rabatt: -"+_money(line["line_discount_gross"]),
               "Gesamtrabatt-Anteil: -"+_money(line["invoice_discount_gross"]),"MwSt. "+p["tax_rate"].replace(".",",")+" %"))
        if any(" ".join(v.split()) not in visible for v in required if v):raise ValueError("Native layout omits creditor data or totals")
        result=document.tobytes(garbage=4,deflate=True)
    if len(result)>4*1024*1024 or not result.startswith(b"%PDF-"):raise ValueError("Invalid creditor preview bytes")
    return result
