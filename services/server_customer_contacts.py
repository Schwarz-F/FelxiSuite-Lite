"""Scoped native contact requests and strict DTO verification."""
from uuid import UUID
from services.server_client import ServerError
from core.customer_contact_fields import normalize,FIELDS


def allowed(client,session,write=False):
    return bool(client and session and not session.expired and "customer_contacts" in client.features and
                session.allowed("customers","read") and (not write or session.allowed("customers","write")))


def _identity(response,session,ident,revision):
    return (response["tenant_id"],response["company_id"],response["customer_id"],response["customer_revision"])==(
        session.tenant_id,session.company_id,ident,revision) and type(response["customer_revision"]) is int


def load(client,session,ident,revision,number):
    if not allowed(client,session):raise ServerError("Ansprechpartner nicht freigegeben.",403)
    response=client._request("GET",f"/customers/{ident}/contacts",session=session,params={"revision":revision})
    try:
        if set(response)!={"tenant_id","company_id","customer_id","customer_revision","items"} or not _identity(response,session,ident,revision):raise ValueError
        if type(response["items"]) is not list or len(response["items"])>250:raise ValueError
        seen=set();rows=[]
        for item in response["items"]:
            if set(item)!={"id","revision","data"} or str(UUID(item["id"]))!=item["id"] or item["id"] in seen or type(item["revision"]) is not int or item["revision"]<1 or normalize(item["data"])!=item["data"]:raise ValueError
            seen.add(item["id"]);rows.append({**item["data"],"id":item["id"],"revision":item["revision"],"firma_kundennr":number})
        return rows
    except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ansprechpartner nicht eindeutig verifiziert.") from None


def mutate(client,session,ident,revision,command):
    if not allowed(client,session,write=True):raise ServerError("Keine Schreibberechtigung.",403)
    cid=command["id"];expected=command["revision"];delete=command["delete"]
    response=client._request("DELETE" if delete else "PUT",f"/customers/{ident}/contacts/{cid}",
        session=session,params={"revision":revision},payload=command["data"],
        headers={"If-Match":f'"{expected}"',"Idempotency-Key":command["operation"]})
    try:
        if set(response)!={"tenant_id","company_id","customer_id","customer_revision","id","revision","deleted"} or not _identity(response,session,ident,revision) or response["id"]!=cid or type(response["revision"]) is not int or response["revision"]!=expected+1 or response["deleted"] is not delete:raise ValueError
        return response
    except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ansprechpartner-Aktion nicht eindeutig bestätigt.") from None
