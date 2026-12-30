"""Portable validation for centrally stored contact records (no storage I/O)."""
from unicodedata import category

FIELDS=("name","funktion","email","telefon","anrede")

def normalize(raw):
    if type(raw) is not dict or set(raw)-set(FIELDS):raise ValueError("Invalid contact fields")
    data={key:raw.get(key,"") for key in FIELDS}
    for key,value in data.items():
        if type(value) is not str or len(value)>320 or any(category(c).startswith("C") for c in value):raise ValueError("Invalid contact field")
        data[key]=value.strip()
    if not data["name"]:raise ValueError("Contact name required")
    if data["anrede"] not in ("","Herr","Frau","Firma","Divers"):raise ValueError("Invalid salutation")
    return data
