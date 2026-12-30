"""Private central mail links: strict scoped references, never local fallback."""
from uuid import UUID
from services.server_client import ServerError
from services.server_inbox import allowed as inbox_allowed


def allowed(client,session,*,write=False):
    return bool(inbox_allowed(client,session) and 'central_mail_associations' in client.features
        and ('*' in session.permissions or ('mail_association.write' if write else 'mail_association.read') in session.permissions))


def valid_id(v):
    try:return type(v) is str and str(UUID(v))==v and bool(UUID(v).int)
    except (ValueError,TypeError,AttributeError):return False


def target_ok(value):
    return value is None or (type(value) is dict and set(value)=={'kind','id','revision'} and value['kind'] in ('customers','order-drafts','confirmed-orders') and valid_id(value['id']) and type(value['revision']) is int and 0<value['revision']<2**63)


class MailAssociation:
    def __init__(self,client,session,row,account):
        if not allowed(client,session):raise ServerError('Private Mailzuordnungen nicht freigegeben.',403)
        if (type(row) is not dict or type(account) is not dict or row.get('folder')!='INBOX' or not valid_id(row.get('account')) or row['account']!=account.get('id')
                or type(row.get('_server_revision')) is not int or row['_server_revision']!=account.get('revision') or not 1<=row['_server_revision']<2**63
                or any(type(row.get(k)) is not int or not 1<=row[k]<2**32 for k in ('validity','uid'))):raise ValueError('Ungültiger Nachrichtenbezug.')
        self.client,self.session=client,session
        self.params={'sender_revision':row['_server_revision'],'validity':row['validity'],'folder':'INBOX'}
        self.path=f"/mail-inbox/{row['account']}/message/{row['uid']}/association"
        self.expected={'tenant_id':session.tenant_id,'company_id':session.company_id,'actor_id':session.user['id'],'sender_id':row['account'],**self.params,'uid':row['uid'],'private':True}

    def _checked(self,result):
        if (type(result) is not dict or set(result)!=set(self.expected)|{'target','revision'} or any(result[k]!=v or type(result[k]) is not type(v) for k,v in self.expected.items()) or type(result['revision']) is not int or not 0<=result['revision']<2**63 or not target_ok(result['target']) or result['revision']==0 and result['target'] is not None):raise ValueError('Invalid association response')
        return result

    def read(self):
        if not allowed(self.client,self.session):raise ServerError('Private Mailzuordnungen nicht freigegeben.',403)
        result=self.client._request('GET',self.path,session=self.session,params=self.params)
        try:return self._checked(result)
        except (ValueError,TypeError,KeyError):raise ServerError('Mailzuordnung nicht eindeutig bestätigt.') from None

    def save(self,revision,target,operation):
        if not allowed(self.client,self.session,write=True):raise ServerError('Private Mailzuordnungen nicht zum Bearbeiten freigegeben.',403)
        if type(revision) is not int or not 0<=revision<2**63-1 or not valid_id(operation) or not target_ok(target):raise ValueError('Ungültige Mailzuordnung.')
        response=self.client._request('PUT',self.path,session=self.session,payload={**self.params,'target':target},headers={'If-Match':f'"{revision}"','Idempotency-Key':operation})
        try:
            saved=self._checked(response)
            if saved['revision']!=revision+1 or saved['target']!=target:raise ValueError
            return saved
        except (ValueError,TypeError,KeyError):raise ServerError('Mailzuordnung nicht eindeutig bestätigt. Erneut abrufen.',uncertain=True) from None
