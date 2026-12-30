"""Strict client of the actor-private, unsent central compose draft API."""
from core.mail_compose_draft import draft_data,valid_uuid,MAX_DRAFTS
from services.server_client import ServerError,server_url
from services.server_sender_accounts import allowed as sender_allowed,checked_binding


def allowed(client,session,*,write=False):
    return bool(sender_allowed(client,session) and 'central_compose_drafts' in client.features and ('*' in session.permissions or ('mail_compose_drafts.write' if write else 'mail_compose_drafts.read') in session.permissions))


def delivery_status_allowed(client,session):
    return bool(allowed(client,session) and 'central_compose_delivery_status' in client.features and ('*' in session.permissions or 'mail_compose_send.read' in session.permissions))


class ComposeDrafts:
    def __init__(self,client,session,account):
        if not allowed(client,session):raise ServerError('Private zentrale Mailentwürfe nicht verfügbar.',403)
        if type(account) is not dict or not checked_binding({'id':account.get('id'),'revision':account.get('revision')}) or account.get('active') is not True:raise ValueError('Ungültiger Absenderbezug')
        server_url(client.base_url)
        self.client,self.session=client,session
        self.params={'sender_revision':account['revision']};self.path='/mail-compose-drafts/'+account['id']
        self.expected={'tenant_id':session.tenant_id,'company_id':session.company_id,'actor_id':session.user['id'],'sender_id':account['id'],'sender_revision':account['revision']}

    def _checked(self,result,keys):
        if type(result) is not dict or set(result)!=set(self.expected)|keys or any(result[k]!=v or type(result[k]) is not type(v) for k,v in self.expected.items()):raise ValueError('Invalid draft scope')
        return result

    def _item(self,row):
        if (type(row) is not dict or set(row)!={'id','revision','sender_id','sender_revision','data'} or not valid_uuid(row['id']) or type(row['revision']) is not int or not 1<=row['revision']<2**63 or row['sender_id']!=self.expected['sender_id'] or row['sender_revision']!=self.expected['sender_revision'] or type(row['sender_revision']) is not int or draft_data(row['data'])!=row['data']):raise ValueError('Invalid private draft')
        return row

    def _check_access(self,*,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError('Private zentrale Mailentwürfe nicht verfügbar.',403)

    def list(self):
        self._check_access()
        result=self.client._request('GET',self.path,session=self.session,params=self.params)
        try:
            items=self._checked(result,{'items'})['items']
            if type(items) is not list or len(items)>MAX_DRAFTS:raise ValueError
            rows=[self._item(row) for row in items]
            if len({r['id'] for r in rows})!=len(rows):raise ValueError
            return rows
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Private Mailentwürfe nicht eindeutig verifiziert.') from None

    def delivery_states(self):
        self._check_access()
        if not delivery_status_allowed(self.client,self.session):raise ServerError('Versandstatus nicht verfügbar.',403)
        result=self.client._request('GET',self.path+'/delivery-status/list',session=self.session,params=self.params)
        try:
            items=self._checked(result,{'items'})['items']
            if type(items) is not list or len(items)>MAX_DRAFTS:raise ValueError
            rows={}
            for row in items:
                if type(row) is not dict or set(row)!={'id','revision','state','has_attachments'} or not valid_uuid(row['id']) or row['id'] in rows or type(row['revision']) is not int or not 1<=row['revision']<2**63 or row['state'] not in (None,'accepted','unknown','not_sent') or type(row['has_attachments']) is not bool:raise ValueError
                rows[row['id']]=row
            return rows
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Privater Versandstatus nicht eindeutig verifiziert.') from None

    def get(self,ident):
        self._check_access()
        if not valid_uuid(ident):raise ValueError('Ungültige Mailentwurfs-ID')
        result=self.client._request('GET',self.path+'/'+ident,session=self.session,params=self.params)
        try:
            row=self._item(self._checked(result,{'item'})['item'])
            if row['id']!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Privater Mailentwurf nicht eindeutig verifiziert.') from None

    def save(self,ident,revision,data,operation):
        return self._mutate(ident,revision,operation,data=draft_data(data))

    def delete(self,ident,revision,operation):
        return self._mutate(ident,revision,operation,delete=True)

    def _mutate(self,ident,revision,operation,*,data=None,delete=False):
        self._check_access(write=True)
        if not valid_uuid(ident) or not valid_uuid(operation) or type(revision) is not int or not int(delete)<=revision<2**63-1:raise ValueError('Ungültige Mailentwurfsrevision')
        result=self.client._request('DELETE' if delete else 'PUT',self.path+'/'+ident,session=self.session,params=self.params,payload=None if delete else {'data':data},headers={'If-Match':f'"{revision}"','Idempotency-Key':operation})
        try:
            receipt=self._checked(result,{'id','revision','deleted'})
            if receipt['id']!=ident or type(receipt['revision']) is not int or receipt['revision']!=revision+1 or receipt['deleted'] is not delete:raise ValueError
            return {k:receipt[k] for k in ('id','revision','deleted')}
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Mailentwurfsänderung nicht eindeutig bestätigt. Erneut abrufen.',uncertain=True) from None
