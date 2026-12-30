"""Central inventory selection CSV; never reads local data; atomic master updates only."""
import csv
from decimal import Decimal
from io import StringIO
from math import isfinite
import re
from uuid import UUID
from services.server_client import ServerError

MAX_SELECTION=100
_TEXT={"artikelnr":160,"name":500,"ean":500,"warengruppe":500,"einheit":500}
_NUM={"min_bestand","ek_preis","vk_preis"}
_FIELDS=set(_TEXT)|_NUM|{"pos_sichtbar"}


def allowed(client,session,field="csv"):
    if not client or not session or getattr(session,"expired",True) or not client.inventory_allowed(session,"read") or "resource.read" not in session.permissions:return False
    if field=="csv":return "inventory_bulk_export" in client.features
    return bool(field in ("kategorie","pos_sichtbar","min_bestand") and "inventory_bulk_master" in client.features
                and "resource.write" in session.permissions and client.inventory_allowed(session,"write"))


def canonical_selection(refs):
    if type(refs) not in (tuple,list) or not 1<=len(refs)<=MAX_SELECTION:raise ValueError("Bitte 1 bis 100 Artikel auswählen.")
    result={}
    for ident,rev in refs:
        if type(ident) is not str or str(UUID(ident))!=ident or not UUID(ident).int or ident in result or type(rev) is not int or not 1<=rev<2**63:raise ValueError("Artikelauswahl nicht eindeutig.")
        result[ident]=rev
    return tuple(sorted(result.items()))


def _decimal(v):
    if type(v) is not str or not re.fullmatch(r"[0-9]{1,24}\.[0-9]{3}",v):raise ValueError("Invalid stock")
    return Decimal(v)


def _checked(result,session,refs):
    if type(result) is not dict or set(result)!={"tenant_id","company_id","actor_id","items"} or (result["tenant_id"],result["company_id"],result["actor_id"])!=(session.tenant_id,session.company_id,session.user["id"]) or type(result["items"]) is not list:raise ValueError
    seen=[]
    for row in result["items"]:
        if type(row) is not dict or set(row)!={"id","revision","data","stock_rows","on_hand","reserved","available"}:raise ValueError
        seen.append((row["id"],row["revision"]))
        d=row["data"]
        if type(d) is not dict or set(d)-_FIELDS or not d.get("artikelnr") or not d.get("name"):raise ValueError
        for k,v in d.items():
            if k in _TEXT and (type(v) is not str or len(v)>_TEXT[k] or "\x00" in v):raise ValueError
            if k in _NUM and (type(v) not in (int,float) or not isfinite(v) or not 0<=v<=10**9):raise ValueError
            if k=="pos_sichtbar" and type(v) is not bool:raise ValueError
        n=row["stock_rows"]
        if type(n) is not int or not 0<=n<2**63:raise ValueError
        if not n:
            if any(row[k] is not None for k in ("on_hand","reserved","available")):raise ValueError
        elif _decimal(row["on_hand"])-_decimal(row["reserved"])!=_decimal(row["available"]):raise ValueError
    if canonical_selection(seen)!=refs or tuple(seen)!=refs:raise ValueError
    return result


def _literal(v):
    return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v


def _numeric(v):
    return "" if v is None else str(v).replace(".",",")


def export_bytes(result):
    stream=StringIO(newline="");w=csv.writer(stream,delimiter=";",lineterminator="\r\n")
    w.writerow(("artikelnr","name","ean","kategorie","einheit","bestand","min_bestand","ek_preis","vk_preis","pos_sichtbar","reserviert","verfuegbar","bestandszeilen","artikel_id","revision"))
    for row in result["items"]:
        d=row["data"]
        w.writerow([_literal(d.get(k,"")) for k in ("artikelnr","name","ean","warengruppe","einheit")]+[_numeric(row["on_hand"])]
                   +[_numeric(d.get(k)) for k in ("min_bestand","ek_preis","vk_preis")]
                   +["" if "pos_sichtbar" not in d else "Ja" if d["pos_sichtbar"] else "Nein",_numeric(row["reserved"]),_numeric(row["available"]),row["stock_rows"],row["id"],row["revision"]])
    return stream.getvalue().encode("utf-8-sig")


class InventoryBulk:
    def __init__(self,client,session):self.client,self.session=client,session
    def export(self,refs):
        if not allowed(self.client,self.session):raise ServerError("Artikelauswahl nicht freigegeben.",403)
        refs=canonical_selection(refs)
        response=self.client._request("POST","/inventory/bulk-export",session=self.session,payload={"items":[{"id":i,"revision":r} for i,r in refs]})
        try:return _checked(response,self.session,refs)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Artikelauswahl nicht eindeutig bestätigt.") from None

    @staticmethod
    def command(refs,field,value,key):
        refs=canonical_selection(refs)
        if type(key) is not str or str(UUID(key))!=key or UUID(key).version!=4:raise ValueError("Invalid operation")
        if field=="kategorie":
            if type(value) is not str or len(value)>500 or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Ungültige Kategorie")
            value=value.strip()
            value.encode("utf-8")
        elif field=="pos_sichtbar":
            if type(value) is not bool:raise ValueError("Ungültige Kassensichtbarkeit")
        elif field=="min_bestand":
            if type(value) is not str or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?",value) or not 0<=Decimal(value)<=1000000:raise ValueError("Ungültiger Mindestbestand")
            value=format(Decimal(value),".2f")
        else:raise ValueError("Ungültige Massenaktion")
        return {"operation_id":key,"items":[{"id":i,"revision":r} for i,r in refs],"field":field,"value":value,"confirmed":True}

    def commit(self,command):
        refs=tuple((r["id"],r["revision"]) for r in command["items"])
        if self.command(refs,command["field"],command["value"],command["operation_id"])!=command:raise ValueError("Ungültiger Auftrag")
        if not allowed(self.client,self.session,command["field"]):raise ServerError("Massenaktion nicht freigegeben.",403)
        value=self.client._request("POST","/inventory/bulk-master",session=self.session,payload=command,headers={"Idempotency-Key":command["operation_id"]})
        expected={"tenant_id":self.session.tenant_id,"company_id":self.session.company_id,"actor_id":self.session.user["id"],
                  "operation_id":command["operation_id"],"field":command["field"],"value":command["value"],
                  "items":[{"id":i,"previous_revision":r,"revision":r+1} for i,r in refs]}
        if value!=expected or type(value.get("value")) is not type(expected["value"]) or any(type(row.get(k)) is not int for row in value["items"] for k in ("revision","previous_revision")):
            raise ServerError("Massenaktion nicht eindeutig bestätigt. Nur denselben Auftrag erneut senden.",uncertain=True)
        return value
