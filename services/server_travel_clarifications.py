"""Explicit travel clarification client, actor-private source and safe company status."""
from uuid import UUID
from datetime import datetime
from core.travel_mail_response import proposal,proposal_request,target_ref,revision,ident
from services.server_travel_mail_response import allowed as proposal_allowed
from services.server_client import ServerError

SAFE={'acceptance_confirmed':False,'binding_effect':False,'booking_effect':False,'financial_effect':False,'mail_sent':False}
LIMIT=100

def allowed(client,session,*,shared=False,write=False):
    if not session or session.expired or 'travel_clarifications' not in client.features:return False
    mode='write' if write else 'read'
    key='travel_clarification_'+('shared' if shared else 'private')+'.'+mode
    return ('*' in session.permissions or key in session.permissions) and (shared or proposal_allowed(client,session))

def _uuid(v):
    if type(v) is not str or str(UUID(v))!=v or UUID(v).version!=4:raise ValueError
    return v

def _date(v):
    if type(v) is not str or datetime.fromisoformat(v).utcoffset() is None:raise ValueError

def _shared_checked(value,scope):
    keys={'tenant_id','company_id','id','revision','target','source_travel','status','changed_by','created_at','source_plan_stale'}|set(SAFE)
    if type(value) is not dict or set(value)!=keys or any(value[k]!=v for k,v in scope.items()) or any(value[k] is not v for k,v in SAFE.items()):raise ValueError
    _uuid(value['id']);revision(value['revision']);ident(value['changed_by']);_date(value['created_at'])
    target=target_ref(value['target']);source=target_ref(value['source_travel'])
    if source['kind']!='travel-drafts' or (target['kind']=='travel-drafts' and target!=source) or value['status'] not in ('open','clarified') or type(value['source_plan_stale']) is not bool:raise ValueError
    return value

class TravelClarifications:
    def __init__(self,response):
        self.response=response;self.client=response.client;self.session=response.session
        self.path=response.path.removesuffix('/travel-response-proposal')+'/travel-clarifications'
        self.scope={k:response.scope[k] for k in ('tenant_id','company_id')}
    def _active(self,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError('Private Reiseklärung nicht freigegeben.',403)
    def _private_checked(self,row):
        r=self.response
        if type(row) is not dict or set(row)!=set(r.scope)|{'proposal','private_id','created_at','private_record_saved','shared_id','source_plan_stale'} or any(row[k]!=v for k,v in r.scope.items()) or row['private_record_saved'] is not True or type(row['source_plan_stale']) is not bool:raise ValueError
        _uuid(row['private_id']);_date(row['created_at'])
        if row['shared_id'] is not None:_uuid(row['shared_id'])
        p=row['proposal'];cmd={**r.params,'display_sha256':r.display_sha256,'target':p['target'],'classification':p['classification']}
        if p!=proposal(r.scope,r.sender,r.uid,cmd,p['target_sha256'],p['source_travel']):raise ValueError
        return row
    def list(self):
        self._active();r=self.response
        params={k:r.params[k] for k in ('sender_revision','validity')};params['display_sha256']=r.display_sha256
        value=self.client._request('GET',self.path,session=self.session,params=params)
        try:
            if type(value) is not dict or set(value)!=set(r.scope)|{'items','truncated','limit'} or any(value[k]!=v for k,v in r.scope.items()) or value['limit']!=LIMIT or type(value['limit']) is not int or type(value['truncated']) is not bool or type(value['items']) is not list or len(value['items'])>LIMIT or (value['truncated'] and len(value['items'])!=LIMIT):raise ValueError
            rows=[self._private_checked(x) for x in value['items']]
            if len({r['private_id'] for r in rows})!=len(rows):raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Private Reiseklärungsliste nicht verifiziert.') from None
    def create(self,p,private_id,operation):
        self._active(True);_uuid(private_id);_uuid(operation);r=self.response
        cmd=proposal_request({**r.params,'display_sha256':r.display_sha256,'target':p['target'],'classification':p['classification']})
        if p!=proposal(r.scope,r.sender,r.uid,cmd,p['target_sha256'],p['source_travel']):raise ValueError('Fremder Prüfvorschlag')
        value=self.client._request('POST',self.path,session=self.session,payload={'id':private_id,'operation_id':operation,'data':cmd,'proposal_sha256':p['proposal_sha256'],'confirmed_private':True},headers={'Idempotency-Key':operation})
        try:
            row=self._private_checked(value)
            if row['private_id']!=private_id or row['proposal']!=p or row['shared_id'] is not None:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Private Reiseklärung unklar. Nur identischen Vorgang erneut prüfen.',uncertain=True) from None
    def share(self,private,shared_id,operation):
        self._active(True)
        if not allowed(self.client,self.session,shared=True,write=True):raise ServerError('Firmeninterne Freigabe nicht erlaubt.',403)
        self._private_checked(private);_uuid(shared_id);_uuid(operation)
        if private['shared_id'] or private['source_plan_stale']:raise ValueError('Private Quelle nicht erneut freigeben.')
        p=private['proposal']
        value=self.client._request('POST','/travel-clarifications/private/'+private['private_id']+'/share',session=self.session,payload={'shared_id':shared_id,'operation_id':operation,'proposal_sha256':p['proposal_sha256'],'confirmed_company_share':True},headers={'Idempotency-Key':operation})
        try:
            row=_shared_checked(value,self.scope)
            if (row['id'],row['revision'],row['target'],row['source_travel'],row['status'],row['changed_by'])!=(shared_id,1,p['target'],p['source_travel'],'open',self.session.user['id']):raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Firmeninterne Klärung unklar. Nur identische Freigabe erneut prüfen.',uncertain=True) from None

class SharedTravelClarifications:
    def __init__(self,client,session):self.client,self.session=client,session;self.scope={'tenant_id':session.tenant_id,'company_id':session.company_id}
    def pending(self):
        if not allowed(self.client,self.session,shared=True):raise ServerError('Firmenklärungen nicht freigegeben.',403)
        value=self.client._request('GET','/travel-clarifications/pending',session=self.session)
        try:
            if type(value) is not dict or set(value)!=set(self.scope)|{'items','limit','truncated'} or any(value[k]!=v for k,v in self.scope.items()) or type(value['limit']) is not int or value['limit']!=LIMIT or type(value['truncated']) is not bool or type(value['items']) is not list or len(value['items'])>LIMIT or (value['truncated'] and len(value['items'])!=LIMIT):raise ValueError
            seen=set()
            for row in value['items']:
                if type(row) is not dict or set(row)!={'id','revision','plan_id','plan_revision','current_plan_revision'} or _uuid(row['id']) in seen:raise ValueError
                seen.add(row['id']);ident(row['plan_id'])
                for k in ('revision','plan_revision','current_plan_revision'):revision(row[k])
                if row['plan_revision']>row['current_plan_revision']:raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Reiseklärungshinweise nicht verifiziert.') from None

    def summaries(self,plans):
        if not allowed(self.client,self.session,shared=True):raise ServerError('Firmenklärungen nicht freigegeben.',403)
        if type(plans) is not list or len(plans)>2000:raise ValueError('Ungültige Planungsliste')
        expected={}
        for p in plans:
            if type(p) is not dict or set(p)!={'id','revision'} or ident(p['id']) in expected:raise ValueError('Ungültige Planungsliste')
            expected[p['id']]=revision(p['revision'])
        result={}
        for start in range(0,len(plans),LIMIT):
            part=plans[start:start+LIMIT]
            value=self.client._request('POST','/travel-clarifications/plan-summaries',session=self.session,payload={'plans':part})
            try:
                if type(value) is not dict or set(value)!=set(self.scope)|{'items'} or any(value[k]!=v for k,v in self.scope.items()) or type(value['items']) is not list or len(value['items'])!=len(part):raise ValueError
                wanted={p['id']:p['revision'] for p in part}; actual={}
                for row in value['items']:
                    if type(row) is not dict or set(row)!={'id','revision','matching_open','stale_open'} or ident(row['id']) in actual:raise ValueError
                    actual[row['id']]=revision(row['revision'])
                    if any(type(row[k]) is not int or not 0<=row[k]<2**63 for k in ('matching_open','stale_open')):raise ValueError
                if actual!=wanted:raise ValueError
                result.update({r['id']:r for r in value['items']})
            except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Firmenklärungsübersicht nicht verifiziert.') from None
        return result

    def list(self,plan_id):
        if not allowed(self.client,self.session,shared=True):raise ServerError('Firmenklärungen nicht freigegeben.',403)
        ident(plan_id)
        value=self.client._request('GET','/travel-clarifications/plan/'+plan_id,session=self.session)
        try:
            if type(value) is not dict or set(value)!=set(self.scope)|{'plan_id','current_plan_revision','items','truncated','limit'} or any(value[k]!=v for k,v in self.scope.items()) or value['plan_id']!=plan_id or type(value['limit']) is not int or value['limit']!=LIMIT or type(value['truncated']) is not bool or type(value['items']) is not list or len(value['items'])>LIMIT or (value['truncated'] and len(value['items'])!=LIMIT):raise ValueError
            revision(value['current_plan_revision'])
            rows=[_shared_checked(r,self.scope) for r in value['items']]
            if len({r['id'] for r in rows})!=len(rows) or any(r['source_travel']['id']!=plan_id or r['source_plan_stale']!=(r['source_travel']['revision']!=value['current_plan_revision']) for r in rows):raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Firmenklärungen nicht verifiziert.') from None
    def change(self,previous,status,operation):
        if not allowed(self.client,self.session,shared=True,write=True):raise ServerError('Firmenklärungsstatus nicht freigegeben.',403)
        _shared_checked(previous,self.scope);_uuid(operation)
        if status not in ('open','clarified') or previous['status']==status or previous['source_plan_stale']:raise ValueError('Status oder Planrevision ungültig.')
        value=self.client._request('PUT','/travel-clarifications/shared/'+previous['id']+'/status',session=self.session,payload={'operation_id':operation,'expected_revision':previous['revision'],'status':status,'confirmed_status_change':True},headers={'Idempotency-Key':operation})
        try:
            row=_shared_checked(value,self.scope)
            if (row['id'],row['revision'],row['target'],row['source_travel'],row['status'],row['changed_by'])!=(previous['id'],previous['revision']+1,previous['target'],previous['source_travel'],status,self.session.user['id']):raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Klärungsstatus unklar. Nur identischen Vorgang erneut prüfen.',uncertain=True) from None
