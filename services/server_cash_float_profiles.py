"""Native central Wechselgeld profile adapter, no local/financial fallback."""
from uuid import UUID
from core.cash_float_profiles import checked_profile,name_key,total_cents
from services.server_client import ServerError


def allowed(client,session,write=False):
    if not session or session.expired or not session.company_id or "cash_float_profiles" not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
    permission="cash_float_profiles.write" if write else "cash_float_profiles.read"
    return len(matches)==1 and (not write or matches[0].get("role") in ("owner","admin")) and (permission in session.permissions or "*" in session.permissions)


class CashFloatProfilesClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Wechselgeld-Profile nicht freigegeben.")
        self.client=client;self.session=session

    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","id","revision","data","total_cents"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or str(UUID(row["id"]))!=row["id"] or not UUID(row["id"]).int or type(row["revision"]) is not int or row["revision"]<1 or type(row["total_cents"]) is not int:
            raise ValueError("Invalid profile scope or identity")
        if row["data"]!=checked_profile(row["data"]) or row["total_cents"]!=total_cents(row["data"]):raise ValueError("Invalid denomination profile")
        return row

    def list(self,include_archived=False):
        if not allowed(self.client,self.session):raise ServerError("Wechselgeld-Profile nicht freigegeben.",403)
        if type(include_archived) is not bool:raise ValueError("Invalid archived filter")
        result=self.client._request("GET","/cash-float-profiles",session=self.session,params={"include_archived":str(include_archived).lower()})
        try:
            if type(result) is not dict or set(result)!={"tenant_id","company_id","items","truncated"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or result["truncated"] is not False or type(result["items"]) is not list:raise ValueError
            rows=[self._checked(row) for row in result["items"]]
            if len({r["id"] for r in rows})!=len(rows) or len({name_key(r["data"]["name"]) for r in rows})!=len(rows) or (not include_archived and any(r["data"]["status"]!="active" for r in rows)):raise ValueError
            return rows
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverliste der Wechselgeld-Profile unvollständig oder ungültig.") from None

    def read(self,ident):
        if not allowed(self.client,self.session):raise ServerError("Wechselgeld-Profile nicht freigegeben.",403)
        ident=str(UUID(ident))
        result=self.client._request("GET","/cash-float-profiles/"+ident,session=self.session)
        try:
            row=self._checked(result)
            if row["id"]!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverantwort für Wechselgeld-Profil ungültig.") from None

    def save(self,ident,revision,data,key):
        if not allowed(self.client,self.session,write=True):raise ServerError("Wechselgeld-Profile nicht zum Bearbeiten freigegeben.",403)
        ident=str(UUID(ident));key=str(UUID(key));data=checked_profile(data)
        if not UUID(ident).int or not UUID(key).int or type(revision) is not int or not 0<=revision<2**63-1:raise ValueError("Invalid profile revision or operation")
        result=self.client._request("PUT","/cash-float-profiles/"+ident,session=self.session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            row=self._checked(result)
            if row["id"]!=ident or row["revision"]!=revision+1 or row["data"]!=data:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zentrale Speicherung des Wechselgeld-Profils nicht eindeutig bestätigt.",uncertain=True) from None
