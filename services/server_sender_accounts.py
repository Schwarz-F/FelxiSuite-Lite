"""Central sender registry; only validated metadata, no credentials or provider operations."""
from uuid import UUID
from services.server_client import ServerError


def allowed(client,session,*,write=False):
    return bool(session and not session.expired and session.company_id and session.tenant_id
        and session.allowed("company-profile","read") and "central_sender_accounts" in client.features
        and ("*" in session.permissions or ("sender_accounts.write" if write else "sender_accounts.read") in session.permissions))


def valid_id(value):
    try:return type(value) is str and str(UUID(value))==value and UUID(value).int!=0
    except (ValueError,TypeError,AttributeError):return False


def checked_binding(value):
    return value is None or (type(value) is dict and set(value)=={"id","revision"}
            and valid_id(value["id"]) and type(value["revision"]) is int and 1<=value["revision"]<2**63)


def checked_items(items,*,active_only=False):
    if type(items) is not list or len(items)>50:raise ServerError("Ungültige zentrale Absenderliste.")
    ids=set()
    for row in items:
        if (type(row) is not dict or set(row)!={"id","revision","label","address","scope","active","authorization"}
            or not checked_binding({"id":row["id"],"revision":row["revision"]}) or row["id"] in ids
            or row["scope"] not in ("personal","company") or row["authorization"] not in ("not_connected","configured","authenticated")
            or type(row["active"]) is not bool or (active_only and not row["active"])
            or any(type(row[k]) is not str or not 1<=len(row[k])<=n or any(ord(c)<32 or ord(c)==127 for c in row[k])
                   for k,n in (("label",120),("address",320)))):
            raise ServerError("Ungültige zentrale Absenderliste.")
        ids.add(row["id"])
    return items


class SenderAccounts:
    def __init__(self,client,session):self.client,self.session=client,session

    def _checked(self,view):
        if (type(view) is not dict or set(view)!={"tenant_id","company_id","actor_id","items"}
            or (view["tenant_id"],view["company_id"],view["actor_id"])!=(self.session.tenant_id,self.session.company_id,self.session.user["id"])):
            raise ServerError("Absenderkonten gehören nicht eindeutig zum aktiven Kontext.")
        return checked_items(view["items"])

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Absenderkonten nicht freigegeben.",403)
        return self._checked(self.client._request("GET","/mail-sender-accounts",session=self.session))

    def save(self,ident,revision,data):
        if not allowed(self.client,self.session,write=True):raise ServerError("Absenderkonten nicht freigegeben.",403)
        if not valid_id(ident) or type(revision) is not int or not 0<=revision<2**63-1:raise ServerError("Ungültige Absenderidentität.")
        rows=self._checked(self.client._request("PUT","/mail-sender-accounts/"+ident,session=self.session,payload={"revision":revision,"data":data}))
        if len(rows)!=1 or rows[0]["id"]!=ident or rows[0]["revision"]!=revision+1 or any(rows[0].get(k)!=v for k,v in data.items()):
            raise ServerError("Absenderänderung nicht eindeutig bestätigt.",uncertain=True)
        return rows[0]

    def probe(self,ident,revision):
        if not allowed(self.client,self.session,write=True) or "central_smtp_probe" not in self.client.features:
            raise ServerError("SMTP-Prüfung nicht freigegeben.",403)
        if not checked_binding({"id":ident,"revision":revision}):raise ServerError("Ungültige Absenderidentität.")
        rows=self._checked(self.client._request("POST","/mail-sender-accounts/"+ident+"/probe",session=self.session,
            payload={"revision":revision},timeout_seconds=45.0))
        if (len(rows)!=1 or rows[0]["id"]!=ident or rows[0]["revision"]!=revision or
            not rows[0]["active"] or rows[0]["authorization"]!="authenticated"):
            raise ServerError("SMTP-Anmeldung nicht bestätigt.")
        return rows[0]
