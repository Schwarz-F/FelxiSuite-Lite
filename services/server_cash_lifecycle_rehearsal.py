"""Synthetic cash snapshot client; no operational POS state or side effects."""
from uuid import UUID
from hashlib import sha256
from datetime import datetime
import json
from core.cash_lifecycle_candidate import checked_command,step
from services.server_client import ServerError

LABEL='TESTKASSE - KEINE BUCHUNG'
CLOSED={'open':False,'card_only':False,'balance_cents':0,'shift_id':None}

def allowed(client,session):
    return bool(session and not session.expired and 'cash_lifecycle_rehearsal' in client.features and any(v in session.permissions for v in ('*','cash_lifecycle_rehearsal.write')))

def eligibility(client,session):
    if not allowed(client,session):return False
    try:value=client._request('GET','/cash-lifecycle-rehearsals/eligibility',session=session)
    except ServerError as error:
        if error.status in (403,404):return False
        raise
    expected={'tenant_id':session.tenant_id,'company_id':session.company_id,'actor_id':session.user['id'],'eligible':True,'synthetic_rehearsal':True,'label':LABEL}
    return type(value) is dict and value==expected and value['eligible'] is True and value['synthetic_rehearsal'] is True

def _uuid(v):
    if type(v) is not str or str(UUID(v))!=v or UUID(v).version!=4:raise ValueError
    return v

def _digest(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def _hex(value):
    if type(value) is not str or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):raise ValueError
    return value

class CashLifecycleRehearsal:
    def __init__(self,client,session,register):
        self.client,self.session,self.register=client,session,_uuid(register)
        self.path='/cash-lifecycle-rehearsals/'+self.register
    def _active(self):
        if not allowed(self.client,self.session):raise ServerError('Synthetische Kassenprobe nicht freigegeben.',403)
    def _identity(self,value):
        if type(value) is not dict or value.get('synthetic_rehearsal') is not True or value.get('label')!=LABEL or (value.get('tenant_id'),value.get('company_id'),value.get('register_id'))!=(self.session.tenant_id,self.session.company_id,self.register):raise ValueError
        if type(value['revision']) is not int or not 0<=value['revision']<=1000:raise ValueError
        _hex(value['event_sha256'])
    def _event(self,value):
        self._identity(value)
        if set(value)!={'synthetic_rehearsal','label','tenant_id','company_id','register_id','revision','actor_id','operation_id','shift_id','kind','command','state','result','occurred_at','prev_sha256','event_sha256'} or not value['revision']:raise ValueError
        _uuid(value['actor_id']);_uuid(value['operation_id']);_uuid(value['shift_id']);_hex(value['prev_sha256'])
        if datetime.fromisoformat(value['occurred_at']).utcoffset() is None or value['kind']!=checked_command(value['command'])['kind'] or _digest({k:v for k,v in value.items() if k!='event_sha256'})!=value['event_sha256']:raise ValueError
    def view(self):
        self._active();value=self.client._request('GET',self.path,session=self.session)
        try:
            self._identity(value)
            if set(value)!={'synthetic_rehearsal','label','tenant_id','company_id','register_id','revision','state','event_sha256','last_event'}:raise ValueError
            row=value['last_event']
            if value['revision']==0:
                if row is not None or value['event_sha256']!='0'*64 or value['state']!=CLOSED:raise ValueError
            else:
                self._event(row)
                if (row['revision'],row['state'],row['event_sha256'])!=(value['revision'],value['state'],value['event_sha256']):raise ValueError
                # Validate state structure and balance using the pure state's next-step guard.
                if row['state']['open']:
                    before=row['state'];step(before,{'kind':'closing','amount_cents':0,'count':{},'reason':'Synthetic read check','card_only':before['card_only']},before['shift_id'])
                elif row['state']!=CLOSED:raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Synthetischer Kassenstand nicht eindeutig bestätigt.') from None
    def commit(self,previous,command,operation):
        self._active();self._identity(previous);op=_uuid(operation);command=checked_command(command)
        result=self.client._request('POST',self.path,session=self.session,payload={'operation_id':op,'expected_revision':previous['revision'],'confirmed_rehearsal':True,'command':command},headers={'Idempotency-Key':op})
        try:
            self._event(result)
            if (result['actor_id'],result['operation_id'],result['revision'],result['command'],result['prev_sha256'])!=(self.session.user['id'],op,previous['revision']+1,command,previous['event_sha256']):raise ValueError
            expected=step(previous['state'],command,result['shift_id'])
            if expected!=(result['state'],result['result']):raise ValueError
            return result
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Synthetische Kassenprobe unklar. Nur identischen Vorgang erneut prüfen.',uncertain=True) from None
