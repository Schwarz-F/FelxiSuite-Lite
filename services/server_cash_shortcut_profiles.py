"""Scoped native POS configuration client; no local or transaction fallback."""
from uuid import UUID
from core.cash_shortcut_profiles import checked_config
from services.server_client import ServerError

def allowed(client,session,write=False):
    if not session or session.expired or not session.company_id or "cash_shortcut_profiles" not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
    permission="cash_shortcut_profiles.write" if write else "cash_shortcut_profiles.read"
    return len(matches)==1 and (not write or matches[0].get("role") in ("owner","admin")) and (permission in session.permissions or "*" in session.permissions)

class CashShortcutProfilesClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Kassen-Shortcuts nicht freigegeben.")
        self.client=client;self.session=session
    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","revision","data"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(row["revision"]) is not int or row["revision"]<0:raise ValueError
        checked_config(row["data"]);return row
    def read(self):
        if not allowed(self.client,self.session):raise ServerError("Kassen-Shortcuts nicht freigegeben.",403)
        row=self.client._request("GET","/cash-shortcut-profiles",session=self.session)
        try:return self._checked(row)
        except (ValueError,TypeError,KeyError):raise ServerError("Ungültige zentrale Shortcut-Konfiguration.") from None
    def save(self,revision,data,key):
        if not allowed(self.client,self.session,True):raise ServerError("Kassen-Shortcuts nicht zum Bearbeiten freigegeben.",403)
        data=checked_config(data);key=str(UUID(key))
        if type(revision) is not int or not 0<=revision<2**63-1 or UUID(key).version!=4:raise ValueError
        row=self.client._request("PUT","/cash-shortcut-profiles",session=self.session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            self._checked(row)
            if row["data"]!=data or row["revision"]!=revision+1:raise ValueError
            return row
        except (ValueError,TypeError,KeyError):raise ServerError("Zentrale Shortcut-Speicherung nicht eindeutig bestätigt.",uncertain=True) from None
