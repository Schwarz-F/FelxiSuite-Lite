"""Pure typed document-draft fields shared by the API and native editor.

No local storage, Qt, master-data fallback, or issuance semantics.
"""
from datetime import date
import re
import unicodedata

COMMON={"subject":500,"customer_reference":160,"note":8000,"document_date":10}
TYPED={
    "Bestellbestätigung":{"planned_delivery_date":10},
    "Lieferschein":{"delivery_date":10,"delivery_name":500,"delivery_name2":500,
                   "delivery_address_extra":500,"delivery_street":500,"delivery_postcode":32,
                   "delivery_city":500,"delivery_country":160},
    "Leistungsnachweis":{"service_start":10,"service_end":10,"service_location":500},
}
DATE_FIELDS={"document_date","planned_delivery_date","delivery_date","service_start","service_end"}
LABELS={
    "subject":"Betreff","customer_reference":"Kundenreferenz","note":"Bemerkung",
    "document_date":"Dokumentdatum","planned_delivery_date":"Voraussichtlicher Liefertermin",
    "delivery_date":"Lieferdatum (Angabe)","delivery_name":"Empfänger","delivery_name2":"Namenszusatz",
    "delivery_address_extra":"Adresszusatz","delivery_street":"Straße / Hausnummer",
    "delivery_postcode":"PLZ","delivery_city":"Ort","delivery_country":"Land",
    "service_start":"Leistungsbeginn","service_end":"Leistungsende","service_location":"Leistungsort",
}


def normalize_details(kind, raw):
    if kind not in TYPED or type(raw) is not dict:
        raise ValueError("Ungültige Folgebelegdaten.")
    allowed={**COMMON,**TYPED[kind]}
    if set(raw)-set(allowed):raise ValueError("Nicht für diesen Dokumenttyp freigegebene Felder.")
    details={}
    for key,value in raw.items():
        limit=allowed[key]
        if type(value) is not str or len(value)>limit:
            raise ValueError("Ungültiges Feld: "+LABELS[key])
        if any(unicodedata.category(c).startswith("C") and not (key=="note" and c in "\n\r\t") for c in value):
            raise ValueError("Ungültige Steuerzeichen: "+LABELS[key])
        value=value.strip()
        if not value:continue
        if key in DATE_FIELDS:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value) or date.fromisoformat(value).isoformat()!=value:raise ValueError
            except ValueError:raise ValueError("Ungültiges Datum: "+LABELS[key]) from None
        details[key]=value
    if details.get("service_start") and details.get("service_end") and details["service_end"]<details["service_start"]:
        raise ValueError("Leistungsende liegt vor dem Leistungsbeginn.")
    return details
