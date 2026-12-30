"""Scoped central provider-list source for native editors; never local fallback."""
from uuid import UUID
from core.travel_provider_lists import normalize
from services.server_client import ServerError


def allowed(client,session,*,write=False):
    if not session or session.expired or not session.company_id or 'travel_provider_lists' not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    roles=[m for m in session.memberships if (m.get('tenant_id'),m.get('company_id'))==scope]
    required={'travel_provider_lists.write' if write else 'travel_provider_lists.read','travel_drafts.read','company_profile.read','order_draft.read'}
    if write:required.add('administration.write')
    return len(roles)==1 and roles[0].get('role') in (('owner','admin') if write else ('owner','admin','editor')) and ('*' in session.permissions or required<=set(session.permissions))


class TravelProviderLists:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Anbieterlisten nicht freigegeben.')
        self.client,self.session=client,session

    def _checked(self,row):
        if (type(row) is not dict or set(row)!={'tenant_id','company_id','revision','data'} or (row['tenant_id'],row['company_id'])!=(self.session.tenant_id,self.session.company_id)
                or type(row['revision']) is not int or not 0<=row['revision']<2**63 or normalize(row['data'])!=row['data'] or row['revision']==0 and row['data']):raise ValueError('Invalid provider list response')
        return row

    def read(self):
        if not allowed(self.client,self.session):raise ServerError('Anbieterlisten nicht freigegeben.',403)
        response=self.client._request('GET','/travel-provider-lists',session=self.session)
        try:return self._checked(response)
        except (ValueError,TypeError,KeyError):raise ServerError('Anbieterlisten nicht eindeutig bestätigt.') from None

    def save(self,revision,data,operation):
        if not allowed(self.client,self.session,write=True):raise ServerError('Anbieterlisten nicht zum Bearbeiten freigegeben.',403)
        if type(revision) is not int or not 0<=revision<2**63-1 or type(operation) is not str or str(UUID(operation))!=operation or UUID(operation).version!=4:raise ValueError('Ungültiger Listenvorgang.')
        data=normalize(data)
        response=self.client._request('PUT','/travel-provider-lists',session=self.session,payload={'data':data},headers={'If-Match':f'"{revision}"','Idempotency-Key':operation})
        try:
            row=self._checked(response)
            if row['revision']!=revision+1 or row['data']!=data:raise ValueError
            return row
        except (ValueError,TypeError,KeyError):raise ServerError('Speicherung der Anbieterlisten nicht eindeutig bestätigt.',uncertain=True) from None
