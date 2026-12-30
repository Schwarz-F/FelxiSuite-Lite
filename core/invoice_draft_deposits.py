"""Unbooked deposit proposals in standalone invoice drafts; never payment evidence."""
import re
from datetime import datetime
from decimal import Decimal

FIELD="deposit_proposals"
CAPABILITY="invoice_draft_deposits"


def normalize(rows):
    if type(rows) is not list or len(rows)>100:
        raise ValueError("Maximal 100 Anzahlungs-Vormerkungen erlaubt.")
    required={"id","datum","betrag","vermerk"}
    optional={"methode","bezeichnung","quittung_anlegen"}
    result=[]; ids=set(); total=Decimal(0)
    for row in rows:
        if type(row) is not dict or not required<=set(row) or set(row)-required-optional:
            raise ValueError("Ungueltige Anzahlungs-Vormerkung.")
        if any(type(row[k]) is not str for k in set(row)-{"quittung_anlegen"}):
            raise ValueError("Ungueltiger Anzahlungs-Datentyp.")
        if not re.fullmatch(r"[0-9a-f]{32}",row["id"]) or not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,2})?",row["betrag"]):
            raise ValueError("Ungueltiger Betrag oder Anzahlungs-ID.")
        for k in set(row)-{"quittung_anlegen"}:
            row[k].encode("utf-8")
        if any(ord(c)==127 for k in set(row)-{"quittung_anlegen"} for c in row[k]):
            raise ValueError("Ungueltige Steuerzeichen.")
        try:datum=datetime.strptime(row["datum"],"%d.%m.%Y").date()
        except ValueError:raise ValueError("Ungueltiges Anzahlungsdatum.") from None
        amount=Decimal(row["betrag"].replace(",","."));total+=amount
        if datum>datetime.now().date() or amount<=0 or total>Decimal("999999999999.99"):
            raise ValueError("Anzahlungsdatum oder Betrag ungueltig.")
        if row["id"] in ids:raise ValueError("Doppelte Anzahlungs-ID.")
        ids.add(row["id"])
        text=row["vermerk"].strip(); method=row.get("methode","").strip(); label=row.get("bezeichnung","").strip()
        if len(text)>160 or len(method)>40 or len(label)>80 or any(ord(c)<32 for c in text+method+label):raise ValueError("Ungueltige Zahlungsbezeichnung oder Referenz.")
        receipt=row.get("quittung_anlegen",False)
        if type(receipt) is not bool:raise ValueError("Ungueltiger Quittungswunsch.")
        result.append({"id":row["id"],"datum":datum.strftime("%d.%m.%Y"),"betrag":f"{amount:.2f}","vermerk":text,
                       **({"methode":method} if method else {}),**({"bezeichnung":label} if label else {}),**({"quittung_anlegen":True} if receipt else {})})
    return result


def validate_snapshot(data):
    if FIELD in data and (not data[FIELD] or normalize(data[FIELD])!=data[FIELD]):
        raise ValueError("Ungueltige gespeicherte Anzahlungs-Vormerkungen.")


def for_write(command, previous, customer_id):
    """Older commands omit the field; preserve exactly under the same customer."""
    prior=(previous or {}).get(FIELD,[])
    requested=command[FIELD] if FIELD in command else prior
    if prior and previous["customer_id"]!=customer_id and requested:
        raise ValueError("Anzahlungs-Vormerkungen zuerst entfernen, bevor der Kunde gewechselt wird.")
    return normalize(requested)
