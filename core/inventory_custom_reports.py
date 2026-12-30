"""Strict reusable definition and result rules for current central stock reports."""
from decimal import Decimal
from datetime import datetime,timezone
import re,json
from uuid import UUID

FIELDS=("name","artikelnr","kategorie","beschreibung","bestand","min_bestand","ek_preis","vk_preis","lagerwert","verkaufswert","status")
JOURNAL_FIELDS=("zeit","typ","artikel","lagerort","menge","benutzer")
PERIODS=("Gesamt","Heute","Letzte 7 Tage","Dieser Monat","Dieses Jahr")
JOURNAL_FEATURE="inventory_custom_journal_reports"
JOURNAL_PROTOCOL="journal-v1"
ACTION_LABELS={"receipt":"Wareneingang","reserve":"Reservierung","release":"Reservierung aufgehoben","issue":"Warenausgang","transfer_out":"Umlagerung (Ausgang)","transfer_in":"Umlagerung (Eingang)","count_in":"Inventur (Zugang)","count_out":"Inventur (Abgang)"}
NEGATIVE_ACTIONS=frozenset(("issue","release","transfer_out","count_out"))
NUMERIC=frozenset(("bestand","min_bestand","ek_preis","vk_preis","lagerwert","verkaufswert","menge"))
SUM_FIELDS=frozenset(("bestand","lagerwert","verkaufswert"))
MAX_REPORTS=50
MAX_ROWS=2000

def uuid4_id(value):
    if type(value) is not str or str(UUID(value))!=value or UUID(value).version!=4:raise ValueError("Invalid report identifier")
    return value

def site_id(value):
    if value=="all":return value
    if type(value) is not str or str(UUID(value))!=value or not UUID(value).int:raise ValueError("Invalid warehouse")
    return value

def clean_text(value,size,required=False):
    if type(value) is not str or len(value)>size or (required and not value.strip()) or value!=value.strip() or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Invalid report text")
    value.encode("utf-8")
    return value

def definition(value):
    if type(value) is not dict or set(value)!={"id","name","quelle","zeitraum","lagerort","kategorie","filter","spalten","sortierung","summen"}:raise ValueError("Invalid report definition")
    uuid4_id(value["id"]);clean_text(value["name"],120,True)
    source=value["quelle"]
    if source=="bestand":
        if value["zeitraum"]!="Gesamt":raise ValueError("Current stock has no historical period")
        fields=FIELDS
    elif source=="bewegungen":
        if value["zeitraum"] not in PERIODS or value["kategorie"]!="" or value["summen"] is not False:raise ValueError("Invalid journal report filters")
        fields=JOURNAL_FIELDS
    else:raise ValueError("Unknown report source")
    site_id(value["lagerort"]);clean_text(value["kategorie"],500);clean_text(value["filter"],160)
    cols=value["spalten"]
    if type(cols) is not list or not 1<=len(cols)<=len(fields) or any(type(c) is not str or c not in fields for c in cols) or len(set(cols))!=len(cols) or value["sortierung"] not in cols or type(value["summen"]) is not bool:raise ValueError("Invalid report columns")
    return {**value,"spalten":list(cols)}

def definitions(values):
    if type(values) is not list or len(values)>MAX_REPORTS:raise ValueError("Invalid report registry")
    rows=[definition(value) for value in values]
    if len({r["id"] for r in rows})!=len(rows) or len({r["name"].casefold() for r in rows})!=len(rows):raise ValueError("Duplicate report")
    if len(json.dumps(rows,ensure_ascii=False,separators=(",",":")).encode())>180000:raise ValueError("Report registry too large")
    return rows

def number(value,*,signed=False):
    if type(value) is not str or not re.fullmatch((r"-?" if signed else "")+r"[0-9]{1,40}(?:\.[0-9]{1,20})?",value):raise ValueError("Invalid quantity/price")
    return Decimal(value)

def timestamp(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}\+00:00",value):raise ValueError("Invalid UTC timestamp")
    parsed=datetime.fromisoformat(value)
    if parsed.utcoffset()!=timezone.utc.utcoffset(parsed):raise ValueError("Invalid UTC timestamp")
    return parsed

def sort_value(key,value):
    if key=="zeit":return timestamp(value)
    if key in NUMERIC:return number(value,signed=key=="menge")
    return value
