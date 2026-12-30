"""Incoming invoice draft fields, real supplier provenance and exact EUR cent estimates."""
from datetime import date
import re
from core.contract_draft_fields import _text,_ident,_revision,COMPANY_FIELDS
from server.followup_details import normalize_invoice_lines,invoice_position_snapshot,extended_invoice_amounts,normalize_details

SOURCE_KINDS=("suppliers","customers","company-profile")
ORIGINAL_FIELDS={"originalbelegnummer":160,"originalbelegdatum":10,"eingangsdatum":10,"original_faellig":10,"kostenkategorie":160,"zahlungsreferenz":160}
DATE_FIELDS={"originalbelegdatum","eingangsdatum","original_faellig"}
OPTIONAL_FIELDS={"subject":500,"note":8000,"discount_percent":6}
SUPPLIER_FIELDS=("lieferantennr","name","ansprechpartner","strasse","plz","ort","land","telefon","email","ust_id","status","name2","adresszusatz","adresse_zeilen")
LINE_FIELDS={"position_type","quantity","art","unit_gross","tax_rate","discount_percent","discount_amount","name","description","unit"}


def _date(value):
    if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}",value):
        d,m,y=value.split(".");value=f"{y}-{m}-{d}"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value) or date.fromisoformat(value).isoformat()!=value:raise ValueError("Invalid original invoice date")
    return value


def checked_details(details):
    if type(details) is not dict or set(details)-set(ORIGINAL_FIELDS)-set(OPTIONAL_FIELDS):raise ValueError("Invalid creditor invoice metadata")
    clean={}
    for key in ORIGINAL_FIELDS:
        # Keep the original values empty or explicitly supplied. No synthetic
        # invoice number, default date, due date or supplier terms substitution.
        limit=ORIGINAL_FIELDS[key];raw=details.get(key,"")
        value=_text(raw,limit,multiline=False)
        clean[key]=_date(value) if value and key in DATE_FIELDS else value
    for key,limit in OPTIONAL_FIELDS.items():
        value=_text(details.get(key,""),limit,multiline=(key=="note"))
        if value:
            if key=="discount_percent":value=normalize_details("Rechnung",{key:value})[key]
            clean[key]=value
    return clean


def checked_command(data):
    if type(data) is not dict or set(data)!={"beleg_richtung","supplier_source","company_revision","details","lines"} or data["beleg_richtung"]!="eingang":
        raise ValueError("Only incoming invoice drafts are supported")
    source=data["supplier_source"]
    if type(source) is not dict or set(source)!={"source_kind","source_id","source_revision"} or source["source_kind"] not in SOURCE_KINDS:
        raise ValueError("Invalid typed supplier origin")
    lines=data["lines"]
    if type(lines) is not list or len(lines)>100 or any(type(line) is not dict or line.get("position_type")!="free" or set(line)-LINE_FIELDS for line in lines):
        raise ValueError("Explicit incoming invoice positions only; no sales catalog price")
    normalized=normalize_invoice_lines(lines) if lines else []
    # Rebuild and validate cent totals even before storage. A rejected
    # position discount must never create a partially saved invoice.
    details=checked_details(data["details"])
    if normalized:extended_invoice_amounts({"lines":[invoice_position_snapshot(line) for line in normalized]},_calc_details(details))
    return {"beleg_richtung":"eingang","supplier_source":{"source_kind":source["source_kind"],"source_id":_ident(source["source_id"]),"source_revision":_revision(source["source_revision"])},
            "company_revision":_revision(data["company_revision"]),"details":details,"lines":normalized}


def _calc_details(details):
    return {"discount_percent":details["discount_percent"]} if "discount_percent" in details else {}


def command_from_snapshot(snapshot):
    return checked_command({"beleg_richtung":snapshot["beleg_richtung"],"supplier_source":snapshot["supplier_source"],
                            "company_revision":snapshot["company_profile_revision"],"details":snapshot["details"],
                            "lines":[{k:v for k,v in line.items() if k in LINE_FIELDS} for line in snapshot["lines"]]})


def build_snapshot(command,supplier,company,recorded_by):
    source=command["supplier_source"];details=command["details"]
    snapshot={k:supplier[k] for k in SUPPLIER_FIELDS if k in supplier}
    contact={"source_kind":source["source_kind"],"source_id":source["source_id"]}
    if source["source_kind"]=="suppliers":contact["lieferantennr"]=snapshot["lieferantennr"]
    for k in ("telefon","email","ust_id"):
        if snapshot.get(k):contact[k]=snapshot[k]
    address=list(snapshot["adresse_zeilen"]) if source["source_kind"]=="company-profile" else [v for v in (snapshot.get("name2"),snapshot.get("adresszusatz"),snapshot.get("strasse")," ".join(filter(None,(snapshot.get("plz"),snapshot.get("ort")))),snapshot.get("land")) if v]
    data={"status":"creditor_invoice_draft","kind":"Rechnung","beleg_richtung":"eingang","erfassung_fremdrechnung":True,
          "supplier_source":source,"supplier_snapshot":snapshot,"supplier_address":{"name":snapshot["name"],"adresse_zeilen":address},
          "supplier_contact":contact,"company_profile_revision":command["company_revision"],"company_profile_snapshot":company,
          "details":details,"recorded_by":recorded_by,"external_issuance":False,"financial_effect":False,"stock_effect":False,"liability_effect":False,
          "lines":[invoice_position_snapshot(line) for line in command["lines"]]}
    # Empty positions intentionally have no calculated total; merely saving a
    # partially entered original document must not pretend a zero liability.
    if not data["lines"]:
        data.update(calculation_version=2,totals=None)
        return data
    return extended_invoice_amounts(data,_calc_details(details))


def checked_snapshot(snapshot):
    command=command_from_snapshot(snapshot)
    supplier=snapshot["supplier_snapshot"];company=snapshot["company_profile_snapshot"];recorder=snapshot["recorded_by"]
    if type(supplier) is not dict or set(supplier)-set(SUPPLIER_FIELDS) or type(supplier.get("name")) is not str or not supplier["name"].strip():
        raise ValueError("Invalid supplier snapshot")
    kind=command["supplier_source"]["source_kind"]
    if kind=="suppliers":
        if not supplier.get("lieferantennr","").strip() or supplier.get("status","Aktiv").casefold()!="aktiv" or "adresse_zeilen" in supplier:raise ValueError("Invalid direct supplier snapshot")
    elif kind=="customers":
        if set(supplier)&{"lieferantennr","status","adresse_zeilen"}:raise ValueError("Virtual customer must not receive supplier number or synthetic status")
    else:
        if set(supplier)!={"name","adresse_zeilen","ansprechpartner","telefon","email","ust_id"} or type(supplier["adresse_zeilen"]) is not list or len(supplier["adresse_zeilen"])>20 or any(_text(v,500)!=v or not v for v in supplier["adresse_zeilen"]):raise ValueError("Invalid virtual company snapshot")
        if supplier["name"]!=company.get("name") or supplier["adresse_zeilen"]!=company.get("adresse_zeilen") or supplier["ansprechpartner"]!=company.get("kontakt") or supplier["telefon"]!=company.get("telefon") or supplier["email"]!=company.get("email") or supplier["ust_id"]!=company.get("ustid") or command["supplier_source"]["source_revision"]!=command["company_revision"]:raise ValueError("Company source must match exact selected company revision")
    if any(_text(v,160 if k=="lieferantennr" else 500)!=v for k,v in supplier.items() if k!="adresse_zeilen"):raise ValueError("Invalid supplier snapshot text")
    if type(company) is not dict or set(company)!=COMPANY_FIELDS or not company["name"].strip() or any(type(company[k]) is not str for k in COMPANY_FIELDS-{"adresse_zeilen"}) or type(company["adresse_zeilen"]) is not list or any(type(v) is not str for v in company["adresse_zeilen"]):
        raise ValueError("Invalid company snapshot")
    if not _text(recorder,160) or recorder.strip()!=recorder:raise ValueError("Invalid recorder")
    if any(snapshot[k] is not False for k in ("external_issuance","financial_effect","stock_effect","liability_effect")) or snapshot.get("erfassung_fremdrechnung") is not True:
        raise ValueError("Invalid incoming draft effects")
    if snapshot!=build_snapshot(command,supplier,company,recorder):raise ValueError("Invalid incoming invoice snapshot")
    return snapshot
