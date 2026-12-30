"""Native ReportLab contract draft projection, with mandatory watermark on every page."""
from datetime import date
from decimal import Decimal
from html import unescape
import re
from copy import deepcopy
from core.contract_draft_fields import checked_snapshot,CONTRACT_CODES as CODES
from core.contract_clause_fields import ist_klauselknoten
from server.portable_design import validate_design,design_hash
from server.design_render import _audit_bound,_validate_snapshot_text
from integrations.reportlab_designer.vendor import sortware_bindings,vertrags_demo
from integrations.reportlab_designer.vendor.app.spec import load_spec
from integrations.reportlab_designer.vendor.app.render import render_pdf
from services.vertragsklauseln import einsetzen,_text

WATERMARK="UNVERBINDLICHER VERTRAGSENTWURF - NICHT UNTERZEICHNEN"


def draft_context(data,resolved):
    # The final native kontext() requires an actual contract number and all
    # compulsory fields. Drafts intentionally remain incomplete and unnumbered.
    values=dict(data["werte"])
    for k in ("beginn","ende","faellig"):
        if values[k]:values[k]=date.fromisoformat(values[k]).strftime("%d.%m.%Y")
    if values["preis"]:values["preis"]=f"{Decimal(values['preis'].replace(',','.')):.2f}".replace(".",",")+" EUR"
    custom={"vertrag."+key:value for key,value in values.items()}
    customer=data["customer_snapshot"];company=data["company_profile_snapshot"]
    address=(data["empfaenger_daten"] or {}).get("adresse_zeilen",[])
    custom.update(vertrags_demo.angaben_kontext(data["angaben"]))
    custom["vertrag.briefempfaenger"]="\n".join([customer["name"],*address])
    title=data["werte"].get("titel") if data["typ"]=="Eigener Vertrag" else data["typ"]
    return {"firma":{"name":company["name"],"adresse":"\n".join(company["adresse_zeilen"]),"adresse_zeilen":company["adresse_zeilen"],"kontakt":company["kontakt"],"email":company["email"],"telefon":company["telefon"],"ust_id":company["ustid"],"logo":""},
            "kunde":{"name":customer["name"],"kundennr":customer["kundennr"],"adresse":"\n".join(address),"adresse_zeilen":address},
            "beleg":{"titel":title or "","typ":data["typ"],"nummer":"","bearbeiter":data["issuer"],"referenz":(data["source_order"] or {}).get("number",""),"_word_record":{"ausgabe":{"format_spec":resolved["output"]["spec"],**resolved["output"]["spec"]["output_format"],"format_id":resolved["output"]["id"],"format_revision":resolved["output"]["revision"]}}},"custom":custom,"formular":custom,"positionen":[]}


def _plain(text):
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",text)).split())


def render_contract_preview(data,resolved):
    checked_snapshot(data)
    _validate_snapshot_text({k:v for k,v in data.items() if k!="klauseln"})
    binding=resolved["binding"];code=CODES[data["typ"]]
    if binding["code"]!=code or type(binding["revision"]) is not int or binding["revision"]<1:raise ValueError("Exact contract design binding required")
    specs={}
    for role in ("template","output"):
        d=resolved[role];spec=specs[role]=validate_design(d["spec"],role)
        if (d["id"],d["revision"])!=(binding["data"][role+"_id"],binding["data"][role+"_revision"]) or design_hash(spec)!=d["sha256"]:raise ValueError("Exact contract design revision required")
    spec=specs["template"]
    if any(ist_klauselknoten(n["id"]) for n in spec["story"]):raise ValueError("Draft clauses must not be stored in template")
    anchors={n["id"] for n in spec["story"]}|{"__ende__"}
    if any("vor" in c and c["vor"] not in anchors for c in data["klauseln"]):raise ValueError("Clause anchor is not part of selected design")
    # Keep the native contract clause/paragraph numbering and filled legal
    # detail projection, not a second summary layout.
    prepared=vertrags_demo.angaben_spec(einsetzen(spec,data["klauseln"]),data["angaben"],vertragstyp=data["typ"])
    ctx=draft_context(data,resolved)
    bound=sortware_bindings.bind_spec(prepared,ctx)
    # Only generated native clause groups may introduce nested flowables.
    # Their children were created exclusively by the approved pure projection.
    audit=deepcopy(bound);flat=[]
    for node in audit["story"]:
        if node["type"]=="keep_together":
            if not ist_klauselknoten(node["id"]) or node["props"].get("sortwareContractClause") is not True or not node["children"]:raise ValueError("Unexpected clause group")
            if any(not ist_klauselknoten(c["id"]) or c["type"] not in ("heading","paragraph") for c in node["children"]):raise ValueError("Unexpected clause content")
            flat+=node["children"]
        else:flat.append(node)
    audit["story"]=flat
    _audit_bound(audit)
    warnings=[];pdf=render_pdf(load_spec(bound),warnings=warnings,ensure_page=True)
    if warnings:raise ValueError("Incomplete contract draft layout")
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype="pdf") as document:
        if not 1<=document.page_count<=100 or document.is_encrypted or document.embfile_count():raise ValueError("Invalid contract preview")
        texts=[]
        for page in document:
            if page.get_links():raise ValueError("Active links not allowed")
            texts.append(page.get_text())
            box=fitz.Rect(0,0,page.rect.width,19)
            if any(fitz.Rect(*word[:4]).intersects(box) for word in page.get_text("words")):raise ValueError("Text overlaps mandatory contract watermark area")
            page.draw_rect(box,color=None,fill=(1,1,1),overlay=True)
            if page.insert_textbox(box+fitz.Rect(4,4,-4,-1),WATERMARK,fontsize=8,fontname="hebo",color=(.65,.08,.08),align=1,overlay=True)<0:raise ValueError("Contract preview watermark unavailable")
        visible=" ".join(" ".join(texts).split())
        required=[ctx["firma"]["name"],ctx["kunde"]["name"],data["issuer"],ctx["beleg"]["titel"]]
        for k in ("leistung","beginn","ende","preis","faellig"):
            if ctx["custom"]["vertrag."+k]:required.append(ctx["custom"]["vertrag."+k])
        for c in data["klauseln"]:
            required.append(c["titel"])
            # Native clause markup escapes plain text and resolves only known
            # contract variables, so compare the actual bound text content.
            for part in re.split(r"\n[ \t]*\n+",c["text"]):
                required.append(_plain(sortware_bindings.bind_text(_text(part,felder=True),ctx)))
        if any(" ".join(v.split()) not in visible for v in required if v):raise ValueError("Contract template omits draft content")
        result=document.tobytes(garbage=4,deflate=True)
    if len(result)>4*1024*1024 or not result.startswith(b"%PDF-"):raise ValueError("Invalid contract preview")
    return result
