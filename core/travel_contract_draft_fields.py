"""Nonbinding contract preparation from one exact saved native travel plan."""
import json
from hashlib import sha256
from core.travel_draft_fields import checked_snapshot as checked_plan
from core.contract_draft_fields import _ident,_revision,_text
from core.reisevergleich import hotelangebote
from core.reisegesamtpreis import reiseoptionen_kalkulation


def checked_command(data):
    if type(data) is not dict or set(data)!={"source_travel"} or type(data["source_travel"]) is not dict or set(data["source_travel"])!={"id","revision"}:raise ValueError("Exact source planning revision required")
    return {"source_travel":{"id":_ident(data["source_travel"]["id"]), "revision":_revision(data["source_travel"]["revision"])}}


def plan_hash(plan):
    return sha256(json.dumps(plan,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def readiness(plan):
    checked_plan(plan);values=plan["werte"];missing=[]
    for key,label in (("reise.ziel","Reiseziel"),("reise.beginn","Reisebeginn"),("reise.ende","Reiseende"),("reise.reisende","Reisende")):
        if not values.get(key):missing.append(label)
    if not (plan.get("empfaenger_daten") or {}).get("adresse_zeilen"):missing.append("Kundenanschrift")
    if not plan["company_profile_snapshot"]["adresse_zeilen"]:missing.append("Firmenanschrift")
    hotels=hotelangebote(values);scenarios=reiseoptionen_kalkulation(values);selection=values.get("reise.gesamt_hotel_nr")
    if len(hotels)==1 and not selection:selection=str(hotels[0]["number"])
    hotel=next((x for x in hotels if str(x["number"])==selection),None)
    scenario=next((x for x in scenarios if str(x["nummer"])==selection),None)
    if hotel is None:missing.append("Eindeutige Hoteloption auswählen")
    else:
        if not str(values.get(f"hotel{hotel['id']}.name") or "").strip():missing.append("Hotelname")
        if not hotel.get("anreise") or not hotel.get("abreise"):missing.append("Hotelaufenthalt")
        if "Ausverkauft" in str(hotel.get("verfuegbarkeit") or ""):missing.append("Verfügbare Hoteloption auswählen")
    if scenario is None or not scenario["vollstaendig"]:missing.append("Vollständige Preisgrundlage der ausgewählten Hoteloption und Zusatzleistungen")
    if scenario and scenario["vollstaendig"] and values.get("reise.gesamtpreis") and plan["calculation"]["gesamtpreis"]!=scenario["gesamtpreis"]:missing.append("Manuellen Gesamtpreis mit der ausgewählten Szenariosumme abstimmen")
    if missing:return {"ready":False,"missing":missing,"selection":None}
    return {"ready":True,"missing":[],"selection":{"hotel_id":hotel["id"],"hotel_number":hotel["number"],"hotel_name":hotel["name"],"scenario":scenario,"estimated_total":scenario["gesamtpreis"]}}


def build_snapshot(command,plan,issuer):
    command=checked_command(command);state=readiness(plan)
    if not state["ready"]:raise ValueError("Travel planning incomplete")
    if not _text(issuer,160) or issuer.strip()!=issuer:raise ValueError("Invalid issuer")
    return {"status":"travel_contract_draft","kind":"Vertrag","typ":"Reisevertrag","source_travel":command["source_travel"],
            "customer_id":plan["customer_id"],"customer_revision":plan["customer_revision"],"company_profile_revision":plan["company_profile_revision"],
            "plan_snapshot":plan,"plan_sha256":plan_hash(plan),"selected_scenario":state["selection"],"issuer":issuer,
            "external_issuance":False,"stock_effect":False,"financial_effect":False,"booking_effect":False,"binding_effect":False}


def checked_snapshot(snapshot):
    if type(snapshot) is not dict:raise ValueError("Invalid travel contract draft")
    expected=build_snapshot({"source_travel":snapshot["source_travel"]},snapshot["plan_snapshot"],snapshot["issuer"])
    if snapshot!=expected:raise ValueError("Invalid linked travel contract draft")
    return snapshot
