"""Strictly validated read-only native tender preview against saved private cart."""
from core.cash_checkout_candidate import digest,_same
from core.cash_tender_preview import calculate
from core.cash_cart_snapshot import command_from_snapshot
from services.server_cash_cart_drafts import allowed as cart_allowed
from services.server_client import ServerError

def allowed(client,session):
    return cart_allowed(client,session) and "cash_tender_preview" in client.features

class CashTenderPreview:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Kassen-Zahlvorschau nicht freigegeben.")
        self.client,self.session=client,session
    def calculate(self,revision,data,mode,tenders):
        if not allowed(self.client,self.session):raise ServerError("Kassen-Zahlvorschau nicht freigegeben.",403)
        if type(revision) is not int or not 1<=revision<2**63:raise ValueError("Persisted cart revision required")
        expected=calculate(data,mode,tenders)
        response=self.client._request("POST","/cash-cart/tender-preview",session=self.session,payload={"revision":revision,"cart_sha256":digest(data),"mode":mode,"tenders":tenders})
        try:
            if type(response) is not dict or set(response)!={"tenant_id","company_id","actor_id","revision","data","unbooked","preview"} or (
                response["tenant_id"],response["company_id"],response["actor_id"])!=(self.session.tenant_id,self.session.company_id,self.session.user["id"]) or response["unbooked"] is not True or type(response["revision"]) is not int or response["revision"]!=revision:
                raise ValueError
            command_from_snapshot(response["data"])
            if not _same(response["data"],data) or not _same(response["preview"],expected):raise ValueError
            return response["preview"]
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zahlvorschau nicht eindeutig bestätigt.") from None
