"""Scoped read-only POS preparation catalog; no persistence or checkout API."""
from uuid import UUID
from core.cash_cart_prepare import MAX_CATALOG,checked_card
from services.server_client import ServerError


def allowed(client,session):
    if not session or session.expired or not session.company_id or 'cash_cart_prepare' not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    members=[m for m in session.memberships if (m.get('tenant_id'),m.get('company_id'))==scope]
    required={'cash_cart_prepare.read','resource.read','order_draft.write'}
    return len(members)==1 and members[0].get('role') in ('owner','admin','editor') and ('*' in session.permissions or required<=set(session.permissions))


class CashCartCatalog:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Kassenvorbereitung nicht freigegeben.')
        self.client,self.session=client,session

    def read(self):
        if not allowed(self.client,self.session):raise ServerError('Kassenvorbereitung nicht freigegeben.',403)
        raw=self.client._request('GET','/cash-cart/catalog',session=self.session)
        try:
            if type(raw) is not dict or set(raw)!={'tenant_id','company_id','actor_id','items','excluded'} or (raw['tenant_id'],raw['company_id'],raw['actor_id'])!=(self.session.tenant_id,self.session.company_id,self.session.user['id']):raise ValueError
            items=raw['items'];excluded=raw['excluded']
            if type(items) is not list or type(excluded) is not int or not 0<=excluded<=MAX_CATALOG or len(items)+excluded>MAX_CATALOG:raise ValueError
            checked=[checked_card(p) for p in items]
            if len({p['id'] for p in checked})!=len(checked) or [p['id'] for p in checked]!=sorted(p['id'] for p in checked):raise ValueError
            return checked,excluded
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Kassenartikel nicht vollständig oder eindeutig bestätigt.') from None
