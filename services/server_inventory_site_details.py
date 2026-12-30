"""Validated central administrative warehouse metadata; no stock operations."""
from uuid import UUID
from services.server_client import ServerError

FIELDS={"typ":40,"adresse":500,"plz":40,"ort":160,"land":160,"telefon":100,"email":254,"notizen":4000}


def allowed(client,session,action="read"):
    return bool(session and not session.expired and "inventory_site_details" in client.features and client.inventory_allowed(session,action))


def normalize(data):
    if type(data) is not dict or set(data)!=set(FIELDS):raise ValueError("Ungültige Lagerortdetails.")
    for key,value in data.items():
        if type(value) is not str or len(value)>FIELDS[key] or any((ord(c)<32 and not (key=="notizen" and c in "\n\t")) or ord(c)==127 for c in value):raise ValueError("Ungültige Lagerortdetails.")
        value.encode("utf-8")
    if data["typ"] not in ("","Lager","Filiale","Verkauf"):raise ValueError("Ungültiger Lagerorttyp.")
    return {k:v.strip() for k,v in data.items()}


def _validate(session,ident,result):
    if (type(result) is not dict or set(result)!={"tenant_id","company_id","site_id","revision","data"} or
        (result["tenant_id"],result["company_id"],result["site_id"])!=(session.tenant_id,session.company_id,ident) or
        type(result["revision"]) is not int or result["revision"]<0 or normalize(result["data"])!=result["data"]):raise ValueError("Lagerortdetails nicht eindeutig bestätigt.")
    return result


def load(client,session,ident):
    if not allowed(client,session):raise ServerError("Lagerortdetails nicht freigegeben.",403)
    ident=str(UUID(ident));return _validate(session,ident,client._request("GET",f"/inventory/sites/{ident}/details",session=session))


def save(client,session,ident,revision,data,key):
    if not allowed(client,session,"write"):raise ServerError("Lagerortdetails nicht freigegeben.",403)
    ident=str(UUID(ident));key=str(UUID(key));data=normalize(data)
    result=client._request("PUT",f"/inventory/sites/{ident}/details",session=session,payload={"operation_id":key,"revision":revision,"data":data,"confirmed":True},headers={"Idempotency-Key":key})
    try:
        result=_validate(session,ident,result)
        if result["data"]!=data or result["revision"]!=revision+1:raise ValueError
    except (ValueError,TypeError):raise ServerError("Lagerortdetails nicht eindeutig bestätigt.",uncertain=True) from None
    return result
