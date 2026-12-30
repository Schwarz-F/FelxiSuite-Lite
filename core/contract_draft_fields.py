"""Strict ordinary native contract draft input. No legal sufficiency inference."""
from datetime import date
from decimal import Decimal
from email.headerregistry import Address
from email.errors import HeaderParseError
from uuid import UUID
import re,unicodedata
from core.contract_clause_fields import pruefen
from core.vertragsangaben import DETAIL_FELDER,AUSWAHL_FELDER,bereinigen

CONTRACT_TYPES=("Dienstleistungsvertrag","Eigener Vertrag")
CONTRACT_CODES=dict(zip(CONTRACT_TYPES,("contract_service","contract_custom")))
DATES=("beginn","ende","faellig")
EDITABLE=("leistung",*DATES,"preis")
ANGABEN_KEYS={k for k,*_ in DETAIL_FELDER}|set(AUSWAHL_FELDER)
MAX_REVISION=2**63-2


def _text(value,max_length,*,multiline=False):
    if type(value) is not str:raise ValueError("Invalid contract text")
    value=value.replace("\r\n","\n").replace("\r","\n").strip()
    if len(value)>max_length or any((unicodedata.category(c).startswith("C") or unicodedata.category(c) in ("Zl","Zp")) and not(multiline and c in "\n\t") for c in value):raise ValueError("Invalid contract text")
    value.encode("utf-8");return value


def _ident(value):
    if type(value) is not str or str(UUID(value))!=value or not UUID(value).int:raise ValueError("Invalid contract identifier")
    return value


def _revision(value):
    if type(value) is not int or not 1<=value<=MAX_REVISION:raise ValueError("Invalid source revision")
    return value


def checked_command(data):
    if type(data) is not dict or set(data)!={"typ","customer_id","customer_revision","company_revision","werte","empfaenger","angaben","klauseln","source_order"} or data["typ"] not in CONTRACT_TYPES:raise ValueError("Unsupported ordinary contract kind")
    typ=data["typ"]
    values=data["werte"]
    expected=set(EDITABLE)|({"titel"} if typ=="Eigener Vertrag" else set())
    if type(values) is not dict or set(values)!=expected:raise ValueError("Only exact editable contract fields are accepted")
    values={k:_text(v,8000 if k=="leistung" else 160 if k=="titel" else 32,multiline=k=="leistung") for k,v in values.items()}
    if "titel" in values:values["titel"]=" ".join(values["titel"].split())
    for key in DATES:
        value=values[key]
        if value and (not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value) or date.fromisoformat(value).isoformat()!=value):raise ValueError("Invalid contract date")
    if values["beginn"] and values["ende"] and values["ende"]<values["beginn"]:raise ValueError("Contract end before start")
    price=values["preis"]
    if price:
        if not re.fullmatch(r"[0-9]{1,9}(?:[.,][0-9]{1,2})?",price) or Decimal(price.replace(",","."))>Decimal("999999999.99"):raise ValueError("Invalid EUR contract price")
        values["preis"]=format(Decimal(price.replace(",",".")),".2f").replace(".",",")
    recipient=_text(data["empfaenger"],320)
    if recipient:
        try:
            address=Address(addr_spec=recipient)
            if not address.username or not address.domain or address.addr_spec!=recipient or any(c.isspace() for c in recipient):raise ValueError
        except (ValueError,HeaderParseError):raise ValueError("Invalid optional recipient address") from None
    if type(data["angaben"]) is not dict or set(data["angaben"])-ANGABEN_KEYS:raise ValueError("Unknown native contract detail")
    angaben=bereinigen({k:_text(v,2500,multiline=True) for k,v in data["angaben"].items()})
    clauses=data["klauseln"]
    if type(clauses) is not list or any(type(c) is not dict or set(c)-{"id","titel","text","vor"} for c in clauses):raise ValueError("Invalid native clause fields")
    # Native draft allows incomplete contract general fields, but a saved
    # clause itself uses exactly the established complete clause validator.
    klauseln=pruefen(clauses)
    source=data["source_order"]
    if source is not None:
        if type(source) is not dict or set(source)!={"id","revision"}:raise ValueError("Invalid optional confirmed parent reference")
        source={"id":_ident(source["id"]),"revision":_revision(source["revision"])}
    return {"typ":typ,"customer_id":_ident(data["customer_id"]),"customer_revision":_revision(data["customer_revision"]),"company_revision":_revision(data["company_revision"]),"werte":values,"empfaenger":recipient,"angaben":angaben,"klauseln":klauseln,"source_order":source}


def command_from_snapshot(snapshot):
    values=snapshot["werte"]
    editable={k:values[k] for k in (*EDITABLE,*(("titel",) if snapshot["typ"]=="Eigener Vertrag" else ())) }
    source=snapshot["source_order"]
    return checked_command({"typ":snapshot["typ"],"customer_id":snapshot["customer_id"],"customer_revision":snapshot["customer_revision"],"company_revision":snapshot["company_profile_revision"],"werte":editable,"empfaenger":snapshot["empfaenger"],"angaben":snapshot["angaben"],"klauseln":snapshot["klauseln"],"source_order":({k:source[k] for k in ("id","revision")} if source is not None else None)})


CUSTOMER_FIELDS=("kundennr","name","name2","strasse","plz","ort","land","adresszusatz","email","telefon")
COMPANY_FIELDS={"name","adresse_zeilen","kontakt","email","telefon","ustid","steuernummer","footer"}


def _address(customer):
    name=customer["name"]
    lines=[customer.get("name2"),customer.get("adresszusatz"),customer.get("strasse")," ".join(filter(None,(customer.get("plz"),customer.get("ort")))),customer.get("land")]
    lines=[v for v in lines if v]
    return {"name":name,"adresse_zeilen":lines} if lines else None


def build_snapshot(command,customer,company,issuer,source):
    snapshot={k:customer[k] for k in CUSTOMER_FIELDS if k in customer}
    values={**command["werte"],"nummer":"","auftraggeber":snapshot["name"],"auftragnehmer":company["name"],"bearbeiter":issuer}
    contact={"kundennr":snapshot["kundennr"],"objekt_id":command["customer_id"]}
    if snapshot.get("telefon"):contact["telefon"]=snapshot["telefon"]
    return {"status":"contract_draft","kind":"Vertrag","typ":command["typ"],"customer_id":command["customer_id"],"customer_revision":command["customer_revision"],
            "company_profile_revision":command["company_revision"],"customer_snapshot":snapshot,"company_profile_snapshot":company,"werte":values,"empfaenger":command["empfaenger"],
            "empfaenger_daten":_address(snapshot),"empfaenger_kontakt":contact,"angaben":command["angaben"],"klauseln":command["klauseln"],"source_order":source,"issuer":issuer,
            "external_issuance":False,"stock_effect":False,"financial_effect":False}


def checked_snapshot(snapshot):
    command=command_from_snapshot(snapshot);customer=snapshot["customer_snapshot"];company=snapshot["company_profile_snapshot"];issuer=snapshot["issuer"]
    if type(customer) is not dict or set(customer)-set(CUSTOMER_FIELDS) or not all(type(v) is str for v in customer.values()) or not customer["name"].strip() or not customer["kundennr"].strip():raise ValueError("Invalid customer snapshot")
    if type(company) is not dict or set(company)!=COMPANY_FIELDS or not company["name"].strip() or any(type(company[k]) is not str for k in COMPANY_FIELDS-{"adresse_zeilen"}) or type(company["adresse_zeilen"]) is not list or any(type(v) is not str for v in company["adresse_zeilen"]):raise ValueError("Invalid company snapshot")
    if not _text(issuer,160) or issuer.strip()!=issuer:raise ValueError("Invalid issuer")
    source=snapshot["source_order"]
    if source is not None and (set(source)!={"id","revision","number"} or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6,}",source["number"])):raise ValueError("Invalid source order snapshot")
    if any(snapshot[k] is not False for k in ("external_issuance","stock_effect","financial_effect")) or snapshot!=build_snapshot(command,customer,company,issuer,source):raise ValueError("Invalid contract draft snapshot")
    return snapshot
