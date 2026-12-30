"""Portable native POS bindings only; no local storage or sale capability."""
import re
import unicodedata
from copy import deepcopy

DEFAULT_SHORTCUTS={"bar":"F2","karte":"F3","split":"F4","rechnung":"F5","suche":"Ctrl+F","gruppe":"F6","menge_plus":"+","menge_minus":"-","entfernen":"Del","leeren":"Ctrl+Del","rabatt":"F7","belege":"F8"}
MAX_PROFILES=100
MODIFIERS=("Ctrl","Alt","Shift","Meta","Num")
KEYS=frozenset("Esc Tab Backtab Backspace Return Enter Ins Del Pause Print Home End Left Up Right Down PgUp PgDown Space Menu Help CapsLock NumLock ScrollLock".split())

def name_key(name):
    if (type(name) is not str or not 1<=len(name)<=120 or name.strip()!=name or
        any(unicodedata.category(c).startswith("C") for c in name)):
        raise ValueError("Invalid shortcut profile name")
    return unicodedata.normalize("NFKC",name).casefold()

def checked_sequence(value):
    # Use strictly canonical Qt PortableText, a bounded common cross-platform
    # subset. No system-specific native spelling or ambiguous key aliases.
    if type(value) is not str or len(value)>96:raise ValueError("Invalid key sequence")
    if not value:return value
    for chord in value.split(", "):
        rest=chord;seen=[]
        for mod in MODIFIERS:
            if rest.startswith(mod+"+"):seen.append(mod);rest=rest[len(mod)+1:]
        if not (rest in KEYS or re.fullmatch(r"F(?:[1-9]|[12][0-9]|3[0-5])",rest) or
                len(rest)==1 and (rest.isascii() and 33<=ord(rest)<=126 and not rest.islower())):
            raise ValueError("Invalid portable key")
    if len(value.split(", "))>4:raise ValueError("Too many chords")
    return value

def checked_config(data):
    if type(data) is not dict or set(data)!={"profiles","active"}:raise ValueError("Invalid shortcut configuration")
    profiles=data["profiles"];active=data["active"]
    if type(profiles) is not dict or not 1<=len(profiles)<=MAX_PROFILES or "Standard" not in profiles or type(active) is not str or active not in profiles:
        raise ValueError("Invalid shortcut profiles or active profile")
    names=set()
    for name,bindings in profiles.items():
        key=name_key(name)
        if key in names:raise ValueError("Duplicate shortcut profile name")
        names.add(key)
        if type(bindings) is not dict or set(bindings)!=set(DEFAULT_SHORTCUTS):raise ValueError("Invalid shortcut action IDs")
        values=[checked_sequence(v) for v in bindings.values() if v!=""]
        if len(set(values))!=len(values):raise ValueError("Duplicate key sequence")
        if any(a!=b and b.startswith(a+", ") for a in values for b in values):raise ValueError("Ambiguous shortcut chord prefix")
    return deepcopy(data)

def standard_config():
    return {"profiles":{"Standard":dict(DEFAULT_SHORTCUTS)},"active":"Standard"}
