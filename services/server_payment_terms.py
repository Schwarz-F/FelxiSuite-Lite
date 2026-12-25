"""Validierter zentraler Zahlungskonditionen-Client ohne lokale Datenquelle."""
from datetime import datetime
from uuid import UUID
from core.payment_terms import checked_terms
from services.server_client import ServerError


def allowed(client,session,write=False):
    if not session or session.expired or not session.company_id or 'payment_terms_revision' not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    matches=[m for m in session.memberships if (m.get('tenant_id'),m.get('company_id'))==scope]
    permission='payment_terms.write' if write else 'payment_terms.read'
    return len(matches)==1 and (not write or matches[0].get('role') in ('owner','admin')) and (permission in session.permissions or '*' in session.permissions)


class PaymentTermsClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Zahlungskonditionen nicht freigegeben.')
        self.client=client;self.session=session
    def _checked(self,result):
        if (type(result) is not dict or set(result)!={'tenant_id','company_id','revision','updated_at','data'}
            or (result['tenant_id'],result['company_id'])!=(self.session.tenant_id,self.session.company_id)
            or type(result['revision']) is not int or result['revision']<0):raise ValueError('Ungültiger Firmenkontext der Zahlungskonditionen.')
        rev=result['revision'];data=result['data']
        if rev==0:
            if data!={} or result['updated_at'] is not None:raise ValueError('Ungültiger unkonfigurierter Stand.')
        else:
            checked_terms(data)
            if not isinstance(result['updated_at'],str) or datetime.fromisoformat(result['updated_at']).tzinfo is None:raise ValueError('Ungültiger Speicherzeitpunkt.')
        return result
    def read(self):
        if not allowed(self.client,self.session):raise ServerError('Zahlungskonditionen nicht freigegeben.',403)
        result=self.client._request('GET','/payment-terms',session=self.session)
        try:return self._checked(result)
        except (ValueError,TypeError,KeyError):raise ServerError('Serverantwort für Zahlungskonditionen ungültig.') from None
    def save(self,revision,data,key):
        if not allowed(self.client,self.session,write=True):raise ServerError('Zahlungskonditionen nicht zum Bearbeiten freigegeben.',403)
        if type(revision) is not int or not 0<=revision<2**63-1:raise ValueError('Ungültige Zahlungsbedingungen-Revision.')
        checked_terms(data)
        key=str(UUID(key))
        result=self.client._request('PUT','/payment-terms',session=self.session,payload={'data':data},headers={'If-Match':f'"{revision}"','Idempotency-Key':key})
        try:
            result=self._checked(result)
            if result['revision']!=revision+1 or result['data']!=data:raise ValueError
            return result
        except (ValueError,TypeError,KeyError):raise ServerError('Zentrale Speicherung nicht eindeutig bestätigt.',uncertain=True) from None
