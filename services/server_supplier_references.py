"""Read-only native register projection for a typed supplier origin."""
from uuid import UUID
from copy import deepcopy
from services.server_client import ServerError

FIELDS={"name","strasse","plz","ort","land","telefon","email","ansprechpartner","ust_id","name2","adresszusatz"}

def fetch(client,session):
    if "supplier_references" not in client.features or not session.allowed("suppliers","read"):
        raise ServerError("Supplier references not available",403)
    return client._request("GET","/supplier-references",session=session)


def checked_registry(payload,scope):
    if type(payload) is not dict or set(payload)!={"tenant_id","company_id","items","truncated"}:
        raise ValueError("Invalid supplier reference registry")
    if (payload["tenant_id"],payload["company_id"])!=scope or type(payload["truncated"]) is not bool:
        raise ValueError("Invalid supplier registry scope")
    if type(payload["items"]) is not list or len(payload["items"])>2001:
        raise ValueError("Invalid registry size")
    refs=[];seen=set()
    for entry in payload["items"]:
        if type(entry) is not dict or set(entry)!={"source_kind","source_id","source_revision","data"}:
            raise ValueError("Invalid supplier origin")
        kind=entry["source_kind"];ident=str(UUID(entry["source_id"]))
        rev=entry["source_revision"];data=entry["data"]
        if kind not in ("customers","company-profile") or (kind=="company-profile" and ident!=scope[1]) or (kind,ident) in seen:
            raise ValueError("Invalid supplier source")
        if type(rev) is not int or rev<1 or type(data) is not dict:
            raise ValueError("Invalid reference revision")
        allowed=FIELDS|({"adresse_zeilen"} if kind=="company-profile" else set())
        if set(data)-allowed or type(data.get("name")) is not str or not data["name"].strip():
            raise ValueError("Invalid reference fields")
        row={}
        for key,value in data.items():
            if key=="adresse_zeilen":
                if type(value) is not list or len(value)>20 or any(type(v) is not str or len(v)>500 for v in value):
                    raise ValueError("Invalid company address")
                from core.kunden_adresse import adressfelder
                projected=adressfelder(value,{})
                row.update({k:projected.get(k,"") for k in ("name2","strasse","adresszusatz","plz","ort","land")})
            elif type(value) is not str or len(value)>500 or "\x00" in value:
                raise ValueError("Invalid reference text")
            else:row[key]=value
        seen.add((kind,ident))
        label="Kundenreferenz" if kind=="customers" else "Firmenreferenz"
        refs.append({**row,"id":kind+":"+ident,"quelle_bereich":"kunden" if kind=="customers" else "firmen",
                     "quelle_id":ident,"source_kind":kind,"source_id":ident,"source_revision":rev,
                     "lieferantennr":label,"status":"Referenz (Stammdaten)"})
    return refs,payload["truncated"]

CUSTOMER_EDIT_FIELDS=FIELDS
COMPANY_EDIT_FIELDS={"name","ansprechpartner","telefon","email","ust_id"}

def edit_fields(kind):
    if kind=="customers":return frozenset(CUSTOMER_EDIT_FIELDS)
    if kind=="company-profile":return frozenset(COMPANY_EDIT_FIELDS)
    return frozenset()


def save(client,session,pending):
    kind=pending["source_kind"];ident=str(UUID(pending["ident"]));revision=pending["revision"]
    if ("supplier_reference_edit" not in client.features or not session.allowed("suppliers","write")
            or not session.allowed(kind,"write") or not edit_fields(kind)):
        raise ServerError("Keine Berechtigung fuer diese Lieferantenreferenz.",403)
    result=client._request("PUT","/supplier-references/"+kind+"/"+ident,session=session,
                           payload=pending["data"],headers={"If-Match":f'"{revision}"',"Idempotency-Key":pending["key"]})
    active=not pending["data"]["revoke"]
    if (type(result) is not dict or set(result)!={"tenant_id","company_id","source_kind","source_id","source_revision","active","data"}
            or result["tenant_id"]!=session.tenant_id or result["company_id"]!=session.company_id
            or result["source_kind"]!=kind or result["source_id"]!=ident or type(result["source_revision"]) is not int
            or result["source_revision"]!=revision+1 or result["active"] is not active or type(result["data"]) is not dict):
        raise ServerError("Referenzaenderung nicht bestaetigt.",uncertain=True)
    if active:
        try:checked_registry({"tenant_id":session.tenant_id,"company_id":session.company_id,"items":[{k:result[k] for k in ("source_kind","source_id","source_revision","data")}],"truncated":False},(session.tenant_id,session.company_id))
        except (ValueError,TypeError,KeyError):raise ServerError("Referenzaenderung nicht bestaetigt.",uncertain=True) from None
        if any(result["data"].get(k)!=v.strip() for k,v in pending["data"]["changes"].items()):
            raise ServerError("Referenzaenderung nicht bestaetigt.",uncertain=True)
    elif result["data"]:
        raise ServerError("Freigabeentzug nicht bestaetigt.",uncertain=True)
    return result
