"""Exact central Reiseplanung draft rendered by the native ReportLab projection."""
from copy import deepcopy
import re
from core.travel_draft_fields import checked_snapshot
from core.reisevergleich import hotelangebote
from core.reisezusatzleistungen import zusatzleistungen
from server.portable_design import validate_design,design_hash,_Markup,_font,_number,_color
from server.design_render import _audit_bound,_validate_snapshot_text
from server.travel_design import CODE,render_spec
from integrations.reportlab_designer.vendor import sortware_bindings
from integrations.reportlab_designer.vendor.app.spec import load_spec
from integrations.reportlab_designer.vendor.app.render import render_pdf

WATERMARK="UNVERBINDLICHE REISEPLANUNG - KEINE BUCHUNG"


class _TravelMarkup(_Markup):
    """The native travel table uses font name and decimal point sizes."""
    def handle_starttag(self,tag,attrs):
        if tag!="font":return super().handle_starttag(tag,attrs)
        if len({k for k,_ in attrs})!=len(attrs):raise ValueError("Duplicate travel font attribute")
        for key,value in attrs:
            if key=="color":_color(value)
            elif key in ("name","face"):_font(value)
            elif key=="size":
                if not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,2})?",value or ""):raise ValueError("Invalid native travel font size")
                _number(float(value),4,72)
            else:raise ValueError("Unexpected travel font attribute")


def _commands(commands,rows,cols):
    if type(commands) is not list or len(commands)>60:raise ValueError("Unexpected travel table style")
    for item in commands:
        if type(item) is not list or len(item) not in (6,7):raise ValueError("Invalid native travel table command")
        op,r1,c1,r2,c2,*values=item
        if any(type(x) is not int for x in (r1,c1,r2,c2)) or not(0<=r1<rows and 0<=c1<cols and -1<=r2<rows and -1<=c2<cols):raise ValueError("Invalid native travel table range")
        if op=="BACKGROUND" and len(values)==1:_color(values[0])
        elif op=="LINEBELOW" and len(values)==2:_number(values[0],0,2);_color(values[1])
        elif op in ("LEFTPADDING","RIGHTPADDING","TOPPADDING","BOTTOMPADDING") and len(values)==1:_number(values[0],0,18)
        else:raise ValueError("Invalid native travel table style")


def _audit_travel(bound):
    # All real cells came from the approved native projection; audit their
    # limited markup and command syntax, then reuse the existing bound audit
    # for structural limits and output letterhead.
    if len(bound.get("story",[]))>500:raise ValueError("Travel layout exceeds safe bounds")
    copy=deepcopy(bound)
    for node in copy["story"]:
        if node["type"] not in ("paragraph","table","spacer") or node.get("children"):raise ValueError("Unexpected native travel element")
        p=node["props"]
        if node["type"]=="table":
            data=p["data"]
            if type(data) is not list or not 1<=len(data)<=61:raise ValueError("Invalid native travel table")
            cols=len(data[0])
            if not 1<=cols<=5 or any(type(row) is not list or len(row)!=cols for row in data):raise ValueError("Invalid native travel columns")
            _commands(p.get("commands",[]),len(data),cols)
            for row in data:
                for cell in row:
                    if type(cell) is not str:raise ValueError("Invalid travel table cell")
                    parser=_TravelMarkup();parser.feed(cell);parser.close()
            p["data"]=[[""]*cols for _ in data]
    _audit_bound(copy)


def render_travel_preview(data,resolved):
    checked_snapshot(data);_validate_snapshot_text(data)
    binding=resolved["binding"]
    if binding["code"]!=CODE or type(binding["revision"]) is not int or binding["revision"]<1:raise ValueError("Exact native travel binding required")
    specs={}
    for role in ("template","output"):
        d=resolved[role];spec=specs[role]=validate_design(d["spec"],role)
        if (d["id"],d["revision"])!=(binding["data"][role+"_id"],binding["data"][role+"_revision"]) or design_hash(spec)!=d["sha256"]:raise ValueError("Exact travel design revisions required")
    values=data["werte"];company=data["company_profile_snapshot"];customer=data["customer_snapshot"]
    addr=(data["empfaenger_daten"] or {}).get("adresse_zeilen",[])
    output={"format_spec":specs["output"],**specs["output"]["output_format"],"format_id":resolved["output"]["id"],"format_revision":resolved["output"]["revision"]}
    record={"typ":"Reiseplanung","formular_werte":values,"ausgabe":output,"bearbeiter":data["issuer"]}
    # Exact native dynamic travel tables (not a generic document summary).
    links={v for k,v in values.items() if k.endswith(".link") and v}
    spec=render_spec(specs["template"],record,links)
    ctx={"firma":{"name":company["name"],"adresse":"\n".join(company["adresse_zeilen"]),"adresse_zeilen":company["adresse_zeilen"],"kontakt":company["kontakt"],"email":company["email"],"telefon":company["telefon"],"ust_id":company["ustid"],"logo":""},
         "kunde":{"name":customer["name"],"kundennr":customer["kundennr"],"adresse":"\n".join(addr),"adresse_zeilen":addr},
         "beleg":{"titel":"Reiseplanung","typ":"Reiseplanung","nummer":"","bearbeiter":data["issuer"],"_word_record":record},"custom":values,"formular":values,"positionen":[]}
    bound=sortware_bindings.bind_spec(spec,ctx)
    _audit_travel(bound);warnings=[]
    pdf=render_pdf(load_spec(bound),warnings=warnings,ensure_page=True)
    if warnings:raise ValueError("Native travel layout incomplete")
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype="pdf") as document:
        if not 1<=document.page_count<=100 or document.is_encrypted or document.embfile_count():raise ValueError("Invalid native travel preview")
        texts=[]
        for page in document:
            if page.get_links():raise ValueError("Active travel links forbidden")
            texts.append(page.get_text())
            box=fitz.Rect(0,0,page.rect.width,19)
            if any(fitz.Rect(*word[:4]).intersects(box) for word in page.get_text("words")):raise ValueError("Text overlaps travel watermark")
            page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
            if page.insert_textbox(box+fitz.Rect(4,4,-4,-1),WATERMARK,fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)<0:raise ValueError("Travel draft watermark unavailable")
        visible=" ".join(" ".join(texts).split())
        required=[company["name"],customer["name"],data["issuer"],values.get("reise.ziel",""),data["calculation"]["gesamtpreis"]]
        for scenario in data["calculation"]["szenarien"]:
            required.extend((scenario["hotelpreis"],scenario["gesamtpreis"]))
        for hotel in hotelangebote(values):required.append(hotel["name"][:65])
        for extra in zusatzleistungen(values):required.append(extra["titel"][:65])
        if any(" ".join(v.split()) not in visible for v in required if v):raise ValueError("Native layout omits travel data or totals")
        result=document.tobytes(garbage=4,deflate=True)
    if len(result)>4*1024*1024 or not result.startswith(b"%PDF-"):raise ValueError("Invalid travel preview bytes")
    return result
