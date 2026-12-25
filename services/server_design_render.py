"""Native ReportLab rendering from a verified central draft and design snapshot."""
from copy import deepcopy
from decimal import Decimal
from server.portable_design import validate_design
from server.followup_details import normalize_details,LABELS,DATE_FIELDS
from integrations.reportlab_designer.vendor import sortware_bindings
from integrations.reportlab_designer.vendor.app.spec import load_spec
from integrations.reportlab_designer.vendor.app.render import render_pdf
from datetime import date

def _money(x):
    return f"{Decimal(x):,.2f}".replace(","," ").replace(".",",").replace(" ",".")+" EUR"

def _context(data,resolved):
    company=data["company_profile_snapshot"]; customer=data["customer_snapshot"];kind=data["kind"]
    details=normalize_details(kind,data.get("details",{}))
    financial=kind=="Bestellbestätigung"
    addr=[customer.get("name2"),customer.get("strasse"),customer.get("adresszusatz"),
          " ".join(filter(None,(customer.get("plz"),customer.get("ort")))),customer.get("land")]
    doc={"titel":kind+" (Entwurf)","typ":kind,"nummer_label":"Interner Bezugsauftrag","nummer":data["parent_number"],
         "bestellnr":data["parent_number"],"datum":date.fromisoformat(details["document_date"]).strftime("%d.%m.%Y") if details.get("document_date") else "",
         "bearbeiter":"","betreff":details.get("subject",""),"bemerkung":details.get("note",""),
         "referenz":details.get("customer_reference",""),"gesamt":_money(data["totals"]["gross"]) if financial else "",
         "netto":_money(data["totals"]["net"]) if financial else "",
         "mwst":_money(data["totals"]["vat"]) if financial else ""}
    extra=[]
    for key in ("subject","document_date","customer_reference","planned_delivery_date","delivery_date","service_start","service_end","service_location"):
        if key in details:extra.append(LABELS[key]+": "+(date.fromisoformat(details[key]).strftime("%d.%m.%Y") if key in DATE_FIELDS else details[key]))
    for key in ("delivery_name","delivery_name2","delivery_address_extra","delivery_street","delivery_postcode","delivery_city","delivery_country"):
        if details.get(key):extra.append(LABELS[key]+": "+details[key])
    doc["intro_text"]="\n".join(extra)
    doc["_word_record"]={"ausgabe":{"format_spec":resolved["output"]["spec"],**resolved["output"]["spec"]["output_format"],
            "format_id":resolved["output"]["id"],"format_revision":resolved["output"]["revision"]}}
    rows=[]
    for i,line in enumerate(data["lines"],1):
        p=line["product_snapshot"]
        row={"nr":str(i),"name":p["name"],"artikelnr":p["artikelnr"],"beschreibung":p.get("beschreibung",""),
             "menge":str(line["quantity"]).replace(".",","),"einheit":p.get("einheit","")}
        if financial:row.update(preis_fmt=_money(p["unit_gross"]),gesamt_fmt=_money(line["gross"]),preis=p["unit_gross"],gesamt=line["gross"],mwst=p["tax_rate"])
        rows.append(row)
    return {"firma":{"name":company["name"],"adresse":"\n".join(company["adresse_zeilen"]),"adresse_zeilen":company["adresse_zeilen"],
                     "kontakt":company["kontakt"],"email":company["email"],"telefon":company["telefon"],"ust_id":company["ustid"],"logo":""},
            "kunde":{"name":customer["name"],"kundennr":customer["kundennr"],"adresse":"\n".join(x for x in addr if x),"adresse_zeilen":[x for x in addr if x]},
            "beleg":doc,"positionen":rows,"custom":{},"formular":{}}

def render_followup(data,resolved):
    """Render a draft only, with an unavoidable visible watermark on every page."""
    spec=validate_design(resolved["template"]["spec"],"template")
    validate_design(resolved["output"]["spec"],"output")
    ctx=_context(data,resolved)
    bound=sortware_bindings.bind_spec(spec,ctx)
    pdf=render_pdf(load_spec(bound),ensure_page=True)
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype="pdf") as doc:
        if doc.page_count>100:raise ValueError("Vorschau zu groß.")
        for page in doc:
            box=fitz.Rect(0,0,page.rect.width,19)
            page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
            page.insert_textbox(box+fitz.Rect(4,4,-4,-1),"UNVERBINDLICHER ENTWURF - NICHT ZUR ZAHLUNG",
                                fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)
        result=doc.tobytes(garbage=4,deflate=True)
    if not result.startswith(b"%PDF-") or len(result)>4*1024*1024:raise ValueError("Ungültige Layoutvorschau.")
    return result
