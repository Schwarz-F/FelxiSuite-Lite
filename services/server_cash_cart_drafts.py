"""Strict client for a private server-persisted unbooked cart."""
from uuid import UUID
from core.cash_cart_snapshot import command,command_from_snapshot
from services.server_cash_cart_prepare import allowed as prepare_allowed
from services.server_client import ServerError


def allowed(client,session,*,write=False):
    if not prepare_allowed(client,session) or 'cash_cart_draft' not in client.features:return False
    return '*' in session.permissions or ('cash_cart_draft.write' if write else 'cash_cart_draft.read') in session.permissions


class CashCartDraft:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Zentraler Kassenentwurf nicht freigegeben.')
        self.client,self.session=client,session

    def _checked(self,row,*,read=False):
        keys={'tenant_id','company_id','actor_id','revision','data','unbooked'}|({'stale_product_ids'} if read else set())
        if type(row) is not dict or set(row)!=keys or (row['tenant_id'],row['company_id'],row['actor_id'])!=(self.session.tenant_id,self.session.company_id,self.session.user['id']) or row['unbooked'] is not True or type(row['revision']) is not int or not 0<=row['revision']<2**63:raise ValueError('Invalid cart scope')
        raw=command_from_snapshot(row['data'])
        if row['revision']==0 and (raw['lines'] or raw['receipt_discounts']):raise ValueError('Invalid empty cart')
        if read:
            stale=row['stale_product_ids'];products={line['product_id'] for line in raw['lines']}
            if type(stale) is not list or any(type(v) is not str or v not in products for v in stale) or stale!=sorted(set(stale)):raise ValueError('Invalid stale product references')
        return row

    def read(self):
        if not allowed(self.client,self.session):raise ServerError('Zentraler Kassenentwurf nicht freigegeben.',403)
        response=self.client._request('GET','/cash-cart/draft',session=self.session)
        try:return self._checked(response,read=True)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Zentraler Kassenentwurf nicht eindeutig bestätigt.') from None

    def save(self,revision,data,operation):
        if not allowed(self.client,self.session,write=True):raise ServerError('Zentraler Kassenentwurf nicht zum Speichern freigegeben.',403)
        if type(revision) is not int or not 0<=revision<2**63-1 or type(operation) is not str or str(UUID(operation))!=operation or UUID(operation).version!=4:raise ValueError('Ungültiger Kassenentwurf oder Vorgangsschlüssel.')
        data=command(data)
        response=self.client._request('PUT','/cash-cart/draft',session=self.session,payload={'data':data},headers={'If-Match':f'"{revision}"','Idempotency-Key':operation})
        try:
            row=self._checked(response)
            if row['revision']!=revision+1 or command_from_snapshot(row['data'])!=data:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Speicherung des Kassenentwurfs nicht eindeutig bestätigt.',uncertain=True) from None
