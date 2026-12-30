"""Verified configuration DTOs for native customer fields."""
from core.customer_property_fields import normalize
from services.server_client import ServerError

def allowed(client,session,write=False):
    return bool(client and session and not session.expired and "customer_properties" in client.features and
                session.allowed("customers","read") and (not write or "*" in session.permissions or "administration.write" in session.permissions))

def verify(session,response):
    try:
        if set(response)!={"tenant_id","company_id","revision","data"} or (response["tenant_id"],response["company_id"])!=(session.tenant_id,session.company_id) or type(response["revision"]) is not int or response["revision"]<0 or normalize(response["data"])!=response["data"]:raise ValueError
        return response
    except (ValueError,TypeError,KeyError):raise ServerError("Zentrale Zusatzfeldkonfiguration nicht verifiziert.") from None

def load(client,session):
    if not allowed(client,session):raise ServerError("Zusatzfelder nicht freigegeben.",403)
    return verify(session,client._request("GET","/customer-property-config",session=session))

def save(client,session,revision,data,key):
    if not allowed(client,session,True):raise ServerError("Keine Konfigurationsberechtigung.",403)
    result=verify(session,client._request("PUT","/customer-property-config",session=session,payload=normalize(data),headers={"If-Match":f'"{revision}"',"Idempotency-Key":key}))
    if result["revision"]!=revision+1:raise ServerError("Konfigurationsrevision nicht bestätigt.")
    return result
