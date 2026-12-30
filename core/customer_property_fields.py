"""Portable safe subset of the native customer property schema, no storage I/O."""
import math
import re
from datetime import datetime
from copy import deepcopy

TARGETS={"kunden":"formular_werte","firmen":"firmen_formular_werte"}
TYPES=("Text","Mehrzeilig","Zahl","Betrag","Ja/Nein","Auswahl","Datum","Uhrzeit")
KEY=re.compile(r"^(?:feld_[A-Za-z0-9_]+|(?:kunden|firmen)\.[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)$")

def empty():
    return {target:{"tabs":["Eigenschaften"],"felder":[]} for target in TARGETS}

def scalar(value):
    if type(value) is str and len(value)<=8000 and "\x00" not in value:
        value.encode("utf-8",errors="strict")
        return value
    if type(value) is bool:return value
    if type(value) in (int,float) and abs(value)<=1e12 and math.isfinite(value):return value
    raise ValueError("Invalid property value")

def value_map(raw):
    if type(raw) is not dict or len(raw)>200:raise ValueError("Invalid property values")
    if any(type(key) is not str or len(key)>80 or not KEY.fullmatch(key) for key in raw):raise ValueError("Invalid property key")
    return {key:scalar(val) for key,val in raw.items()}

def _value(field,val):
    val=scalar(val);typ=field["typ"]
    if typ=="Ja/Nein":
        if type(val) is not bool:raise ValueError("Boolean required")
    elif typ in ("Zahl","Betrag"):
        if type(val) not in (int,float):raise ValueError("Number required")
    else:
        if type(val) is not str:raise ValueError("Text required")
        if field["pflicht"] and not val.strip():raise ValueError("Required property missing")
        if typ=="Auswahl" and val and val not in field["optionen"].split(","):raise ValueError("Unknown option")
        if typ in ("Datum","Uhrzeit") and val:
            fmt="%d.%m.%Y" if typ=="Datum" else "%H:%M"
            if datetime.strptime(val,fmt).strftime(fmt)!=val:raise ValueError("Invalid date/time")
    return val

def normalize(config):
    if type(config) is not dict or set(config)!=set(TARGETS):raise ValueError("Invalid property configuration")
    result={}
    for target,section in config.items():
        if type(section) is not dict or set(section)!={"tabs","felder"} or section["tabs"]!=["Eigenschaften"] or type(section["felder"]) is not list or len(section["felder"])>100:raise ValueError("Unsupported property layout")
        seen=set();fields=[]
        for field in section["felder"]:
            permitted={"key","label","typ","tab","pflicht","optionen","standard","modus"}
            if type(field) is not dict or set(field)-permitted:raise ValueError("Unsupported property definition")
            key=field.get("key");kind=field.get("typ","Text");label=field.get("label")
            if type(key) is not str or len(key)>80 or not KEY.fullmatch(key) or key in seen or kind not in TYPES or type(label) is not str or not label.strip() or len(label)>100 or "\x00" in label:raise ValueError("Invalid property definition")
            if field.get("tab","Eigenschaften")!="Eigenschaften" or field.get("modus","beide")!="beide":raise ValueError("Unsupported property layout")
            opts=field.get("optionen","");default=field.get("standard","");required=field.get("pflicht",False)
            if type(opts) is not str or len(opts)>2000 or type(default) is not str or len(default)>8000 or type(required) is not bool:raise ValueError("Invalid property options")
            for text in (opts,default,label):scalar(text)
            options=[x.strip() for x in opts.split(",") if x.strip()]
            if (kind=="Auswahl" and (not options or len(options)!=len(set(options)) or len(options)>100)) or (kind!="Auswahl" and options):raise ValueError("Invalid selection options")
            f={"key":key,"label":label.strip(),"typ":kind,"tab":"Eigenschaften","pflicht":required,"optionen":",".join(options),"standard":default,"modus":"beide"}
            # Empty default is allowed even for mandatory text fields.
            if default:
                if kind in ("Zahl","Betrag"):
                    _value(f,float(default.replace(",",".")))
                elif kind=="Ja/Nein":
                    if default.casefold() not in ("true","false","ja","nein","1","0"):raise ValueError("Invalid boolean default")
                else:_value(f,default)
            seen.add(key);fields.append(f)
        result[target]={"tabs":["Eigenschaften"],"felder":fields}
    return result

def merge(config,target,old,submitted):
    """Only configured keys can be edited. Retired values remain unchanged."""
    previous=value_map(old);incoming=value_map(submitted)
    defs={f["key"]:f for f in config[target]["felder"]}
    if set(incoming)!=set(defs):raise ValueError("Complete active property values required")
    result=deepcopy(previous)
    for key,field in defs.items():result[key]=_value(field,incoming[key])
    return value_map(result)
