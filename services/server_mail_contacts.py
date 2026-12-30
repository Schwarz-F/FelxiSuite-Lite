"""Strict client for the minimal, temporary central compose contact directory."""
from uuid import UUID
from core.mail_compose_send import exact_address
from services.server_client import ServerError
from services.server_compose_drafts import allowed as compose_allowed

def allowed(client,session):
    return bool(client and session and "central_compose_contact_directory" in client.features
                and compose_allowed(client,session,write=True) and ("*" in session.permissions or "resource.read" in session.permissions))

def _uuid(value):return type(value) is str and str(UUID(value))==value and UUID(value).int!=0

def directory(client,session,*,source=None):
    if not allowed(client,session):raise ServerError("Zentrale Kontakte nicht freigegeben.",403)
    params=None
    if source is not None:
        kind,ident,revision=source
        if kind not in ("customers","suppliers","company-profile") or not _uuid(ident) or type(revision) is not int or not 1<=revision<2**63:raise ValueError("Invalid contact source")
        params={"kind":kind,"ident":ident,"revision":revision}
    result=client._request("GET","/mail-contact-directory",session=session,params=params)
    try:
        if set(result)!={"tenant_id","company_id","actor_id","items"} or (result["tenant_id"],result["company_id"],result["actor_id"])!=(session.tenant_id,session.company_id,session.user["id"]):raise ValueError
        items=result["items"]
        if type(items) is not list or len(items)>2001:raise ValueError
        seen=set()
        for row in items:
            if type(row) is not dict or set(row)!={"kind","id","revision","parent_id","parent_revision","supplier_ref","art","name","organisation","adresse"}:raise ValueError
            kind=row["kind"];key=(kind,row["id"],row["parent_id"])
            if key in seen or not _uuid(row["id"]) or type(row["revision"]) is not int or not 1<=row["revision"]<2**63:raise ValueError
            if row["art"]!={"customers":"Kunde","suppliers":"Lieferant","company-profile":"Unternehmen","contact":"Kontakt"}[kind]:raise ValueError
            if kind=="contact":
                if not _uuid(row["parent_id"]) or type(row["parent_revision"]) is not int or not 1<=row["parent_revision"]<2**63:raise ValueError
            elif row["parent_id"]!="" or type(row["parent_revision"]) is not int or row["parent_revision"]!=0:raise ValueError
            if kind=="company-profile" and row["id"]!=session.company_id:raise ValueError
            if type(row["supplier_ref"]) is not bool or row["supplier_ref"] and kind not in ("customers","company-profile"):raise ValueError
            if any(type(row[k]) is not str or len(row[k])>500 or any(ord(c)<32 for c in row[k]) for k in ("name","organisation")) or exact_address(row["adresse"])!=row["adresse"]:raise ValueError
            seen.add(key)
        if source is not None and (len(items)!=1 or tuple(items[0][k] for k in ("kind","id","revision"))!=source):raise ValueError
        return items
    except (KeyError,ValueError,TypeError,AttributeError):raise ServerError("Zentrales Adressverzeichnis nicht eindeutig verifiziert.") from None
