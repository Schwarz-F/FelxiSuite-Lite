"""Native Reiseplanung fields; draft-only deterministic estimates, never a booking."""
import json,re
from datetime import date
from urllib.parse import urlsplit
from core.contract_draft_fields import _text,_ident,_revision,CUSTOMER_FIELDS,COMPANY_FIELDS,_address
from core.reiseoptionen import hotel_felder
from core.reisezusatzleistungen import leistungs_felder,standard_leistungsfelder
from core.reisegesamtpreis import gesamtkalkulation,_price
from core.reisevergleich import hotelangebote,_hotel_nights

GENERAL={"ziel":"Text","beginn":"Datum","ende":"Datum","reisende":"Text","budget":"Mehrzeilig","gesamt_hotel_nr":"Text","gesamtpreis":"Text","ablauf":"Mehrzeilig","anreise":"Mehrzeilig","empfehlung":"Mehrzeilig","hinweise":"Mehrzeilig"}
HOTEL_FIELDS={k:t for k,_,t in hotel_felder() if k not in ("foto","foto_url","foto_quelle","import_diagnose")}
EXTRA_FIELDS={k:t for k,_,t in leistungs_felder()}
HOTEL_OPTIONS={"preis_typ":("Gesamtpreis","Preis pro Nacht","Preis pro Person","Referenzpreis"),
"waehrung":("EUR","USD","GBP","CHF","CZK"),
"verpflegung":("Ohne Verpflegung","Frühstück","Halbpension","Vollpension","All Inclusive"),
"verfuegbarkeit":("Unverbindlich / beim Anbieter prüfen","Verfügbar laut Angebot","Nur auf Anfrage","Ausverkauft / nicht verfügbar")}
EXTRA_OPTIONS={f["key"].split(".")[1]:tuple(f["optionen"].split(",")) for f in standard_leistungsfelder() if "optionen" in f}
EXTRA_OPTIONS["status"]=("Unverbindlich / prüfen","Angefragt","Angebot liegt vor")
ID_KEYS={"reise.hotel_ids":"hotel","reise.leistungs_ids":"leistung"}
SLOT=re.compile(r"(hotel|leistung)([1-9][0-9]{0,5})\.([a-z_0-9]+)")
MAX_SLOTS=30


def _date(value):
    if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}",value):
        d,m,y=value.split(".");value=f"{y}-{m}-{d}"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value) or date.fromisoformat(value).isoformat()!=value:raise ValueError("Invalid travel date")
    return value


def _native_value(value,kind,key,options):
    if kind=="Ja/Nein":
        if type(value) is not bool:raise ValueError("Invalid travel checkbox")
        return value
    value=_text(value,4000 if kind=="Mehrzeilig" else 1000 if key=="link" else 320,multiline=kind=="Mehrzeilig")
    if not value:return value
    if kind=="Datum":return _date(value)
    if kind=="Uhrzeit" and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",value):raise ValueError("Invalid travel time")
    if kind=="Auswahl" and value not in options.get(key,()):raise ValueError("Unsupported travel option")
    if key=="link":
        url=urlsplit(value)
        if url.scheme not in ("https","http") or not url.hostname or url.username is not None or url.password is not None or any(c.isspace() for c in value):raise ValueError("Only inert HTTP(S) travel source links are allowed")
    return value


def _ids(value):
    if type(value) is not str or len(value)>500:raise ValueError("Invalid travel slot list")
    ids=json.loads(value)
    if type(ids) is not list or len(ids)>MAX_SLOTS or any(type(i) is not int or not 1<=i<1_000_000 for i in ids) or len(set(ids))!=len(ids):raise ValueError("Invalid travel slot list")
    return ids


def _pair(values,a,b,*,strict=False):
    if values.get(a) and values.get(b) and (values[b]<values[a] or strict and values[b]==values[a]):raise ValueError("Invalid travel period")


def checked_values(values):
    if type(values) is not dict or len(values)>1500:raise ValueError("Invalid travel native fields")
    result={};slots={"hotel":set(),"leistung":set()}
    for key,value in values.items():
        if type(key) is not str:raise ValueError("Unknown travel field")
        if key in ID_KEYS:
            ids=_ids(value);slots[ID_KEYS[key]].update(ids);result[key]=json.dumps(sorted(ids),separators=(",",":"));continue
        if key.startswith("reise.") and key[6:] in GENERAL:
            result[key]=_native_value(value,GENERAL[key[6:]],key[6:],{});continue
        m=SLOT.fullmatch(key)
        if not m:raise ValueError("Unsupported travel field")
        category,ident,field=m.groups();slots[category].add(int(ident))
        schema,options=(HOTEL_FIELDS,HOTEL_OPTIONS) if category=="hotel" else (EXTRA_FIELDS,EXTRA_OPTIONS)
        if field not in schema:raise ValueError("Unsupported travel field")
        result[key]=_native_value(value,schema[field],field,options)
    if sum(len(s) for s in slots.values())>MAX_SLOTS or sum(len(str(v)) for v in result.values())>150000:raise ValueError("Travel draft too large")
    _pair(result,"reise.beginn","reise.ende")
    for group,ids in slots.items():
        for ident in ids:
            prefix=f"{group}{ident}.";get=lambda k:result.get(prefix+k,"")
            price=get("preis_wert");currency=get("waehrung") or "EUR"
            parsed=_price(price,currency)
            if parsed and parsed[1]!=currency:raise ValueError("Quote currency differs from selected currency")
            if group=="hotel":
                begin=get("anreise") or result.get("reise.beginn");end=get("abreise") or result.get("reise.ende")
                if begin and end and end<=begin:raise ValueError("Invalid hotel period")
                raw=get("naechte")
                if raw and not re.fullmatch(r"(?:[1-9][0-9]{0,2})",raw):raise ValueError("Invalid manual nights")
                if raw and int(raw)>365:raise ValueError("Invalid manual nights")
                date_nights,nights=_hotel_nights(begin,end,raw)
                if begin and end and date_nights is None:raise ValueError("Hotel period exceeds supported duration")
                if date_nights is not None:result[prefix+"naechte"]=str(date_nights)
            else:
                _pair(result,prefix+"beginn",prefix+"ende")
                if get("beginn") and get("beginn")==get("ende") and get("beginn_zeit") and get("ende_zeit") and get("ende_zeit")<get("beginn_zeit"):raise ValueError("Invalid add-on time range")
    if result.get("reise.gesamt_hotel_nr") and (not re.fullmatch(r"[1-9][0-9]{0,2}",result["reise.gesamt_hotel_nr"]) or int(result["reise.gesamt_hotel_nr"])>len(hotelangebote(result))):raise ValueError("Selected hotel alternative unavailable")
    return result


def checked_command(data):
    if type(data) is not dict or set(data)!={"customer_id","customer_revision","company_revision","werte"}:raise ValueError("Invalid travel draft fields")
    return {"customer_id":_ident(data["customer_id"]),"customer_revision":_revision(data["customer_revision"]),"company_revision":_revision(data["company_revision"]),"werte":checked_values(data["werte"])}


def command_from_snapshot(snapshot):
    return checked_command({"customer_id":snapshot["customer_id"],"customer_revision":snapshot["customer_revision"],"company_revision":snapshot["company_profile_revision"],"werte":snapshot["werte"]})


def build_snapshot(command,customer,company,issuer):
    snapshot={k:customer[k] for k in CUSTOMER_FIELDS if k in customer}
    contact={"kundennr":snapshot["kundennr"],"objekt_id":command["customer_id"]}
    if snapshot.get("telefon"):contact["telefon"]=snapshot["telefon"]
    values=command["werte"]
    return {"status":"travel_draft","kind":"Reiseplanung","customer_id":command["customer_id"],"customer_revision":command["customer_revision"],"company_profile_revision":command["company_revision"],"customer_snapshot":snapshot,"company_profile_snapshot":company,"werte":values,"empfaenger_daten":_address(snapshot),"empfaenger_kontakt":contact,"issuer":issuer,"calculation":gesamtkalkulation(values),"external_issuance":False,"stock_effect":False,"financial_effect":False,"booking_effect":False}


def checked_snapshot(snapshot):
    command=command_from_snapshot(snapshot);customer=snapshot["customer_snapshot"];company=snapshot["company_profile_snapshot"];issuer=snapshot["issuer"]
    if type(customer) is not dict or set(customer)-set(CUSTOMER_FIELDS) or not all(type(v) is str for v in customer.values()) or not customer["name"].strip() or not customer["kundennr"].strip():raise ValueError("Invalid customer snapshot")
    if type(company) is not dict or set(company)!=COMPANY_FIELDS or not company["name"].strip() or any(type(company[k]) is not str for k in COMPANY_FIELDS-{"adresse_zeilen"}) or type(company["adresse_zeilen"]) is not list or any(type(v) is not str for v in company["adresse_zeilen"]):raise ValueError("Invalid company snapshot")
    if not _text(issuer,160) or issuer.strip()!=issuer:raise ValueError("Invalid issuer")
    if any(snapshot[k] is not False for k in ("external_issuance","stock_effect","financial_effect","booking_effect")) or snapshot!=build_snapshot(command,customer,company,issuer):raise ValueError("Invalid travel draft snapshot")
    return snapshot
