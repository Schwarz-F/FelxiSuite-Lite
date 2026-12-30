"""Strict client of the separate explicit one-recipient compose-send pilot."""
from core.mail_compose_send import intent_sha,DIGEST,TOKEN,STATES
from core.mail_compose_draft import valid_uuid
from services.server_compose_drafts import allowed as draft_allowed,ComposeDrafts
from services.server_client import ServerError


def allowed(client,session,*,write=False):
    return bool(draft_allowed(client,session,write=write) and 'central_compose_send' in client.features and ('*' in session.permissions or ('mail_compose_send.write' if write else 'mail_compose_send.read') in session.permissions))


class ComposeSend:
    def __init__(self,client,session,account):
        if not allowed(client,session):raise ServerError('Zentraler Mailversand nicht freigegeben.',403)
        self.drafts=ComposeDrafts(client,session,account);self.client,self.session=client,session
        self.expected=self.drafts.expected;self.params=self.drafts.params;self.path=self.drafts.path

    def _access(self,*,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError('Zentraler Mailversand nicht freigegeben.',403)

    def _preflight(self,view):
        try:
            self.drafts._checked(view,{'id','revision','from_address','from_label','data','intent_sha256','confirmation_token','send_ready','blocked','provider_status'})
            intent={k:v for k,v in view.items() if k not in ('intent_sha256','confirmation_token','send_ready','blocked','provider_status')}
            data=intent['data']
            if 'central_compose_send_multi' not in self.client.features and (len(data['to'])!=1 or data['cc'] or data['bcc']):raise ValueError
            if intent_sha(intent)!=view['intent_sha256'] or type(view['send_ready']) is not bool or view['blocked'] not in (None,'accepted','unknown') or view['provider_status'] not in ('not_connected','configured','authenticated'):raise ValueError
            ready=view['blocked'] is None and view['provider_status']=='authenticated'
            if view['send_ready']!=ready:raise ValueError
            if ready:
                if type(view['confirmation_token']) is not str or not TOKEN.fullmatch(view['confirmation_token']):raise ValueError
            elif view['confirmation_token'] is not None:raise ValueError
            return view
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Versandvorschau nicht eindeutig bestätigt.') from None

    def preflight(self,ident,revision):
        self._access(write=True)
        if not valid_uuid(ident) or type(revision) is not int or not 1<=revision<2**63:raise ValueError('Ungültiger Mailentwurf')
        view=self._preflight(self.client._request('GET',self.path+'/'+ident+'/send-preflight',session=self.session,params={**self.params,'revision':revision}))
        if (view['id'],view['revision'])!=(ident,revision):raise ServerError('Versandentwurf nicht eindeutig bestätigt.')
        return view

    def _receipt(self,result,ident,operation,*,revision=None,digest=None):
        self.drafts._checked(result,{'id','revision','operation_id','intent_sha256','message_id','state'})
        if (result['id'],result['operation_id'])!=(ident,operation) or type(result['revision']) is not int or not 1<=result['revision']<2**63 or revision is not None and result['revision']!=revision or type(result['intent_sha256']) is not str or not DIGEST.fullmatch(result['intent_sha256']) or digest is not None and result['intent_sha256']!=digest or result['state'] not in STATES or result['message_id']!='<sortware.'+operation.replace('-','')+'@felxisuite.invalid>':raise ValueError('Invalid dispatch receipt')
        return result

    def send(self,preview,operation,*,confirmed=False):
        self._access(write=True)
        if confirmed is not True:raise ValueError('Versand ausdrücklich bestätigen')
        if not valid_uuid(operation):raise ValueError('Ungültige Versandoperation')
        view=self._preflight(preview)
        if not view['send_ready']:raise ServerError('Versand nicht vorbereitet oder vorheriger Versand ungeklärt.',409)
        payload={'intent_sha256':view['intent_sha256'],'confirmation_token':view['confirmation_token'],'confirmed':True}
        result=self.client._request('POST',self.path+'/'+view['id']+'/send',session=self.session,params=self.params,payload=payload,headers={'If-Match':f'"{view["revision"]}"','Idempotency-Key':operation},timeout_seconds=75.0)
        try:return self._receipt(result,view['id'],operation,revision=view['revision'],digest=view['intent_sha256'])
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Versandstatus nicht eindeutig bestätigt. Keine Wiederholung ohne Statusprüfung.',uncertain=True) from None

    def receipt(self,ident,operation):
        self._access()
        if not valid_uuid(ident) or not valid_uuid(operation):raise ValueError('Ungültige Versandoperation')
        result=self.client._request('GET',self.path+'/'+ident+'/send/'+operation,session=self.session,params=self.params)
        try:return self._receipt(result,ident,operation)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Versandstatus nicht eindeutig bestätigt.',uncertain=True) from None


def attachment_dispatch_allowed(client,session,*,write=False):
    from services.server_compose_attachments import allowed as files_allowed
    return bool(allowed(client,session,write=write) and files_allowed(client,session,write=write) and 'central_compose_attachment_dispatch' in client.features)


class ComposeAttachmentSend(ComposeSend):
    """Strict separate attachment dispatch; never falls back to text."""
    def _access(self,*,write=False):
        if not attachment_dispatch_allowed(self.client,self.session,write=write):raise ServerError('Zentraler Anlagenversand nicht freigegeben.',403)

    def _preflight(self,view):
        from core.mail_compose_send import attachment_dispatch_intent_sha,ATTACHMENT_MIME_LIMIT
        from services.server_client import attachment_basename
        try:
            fields={'id','revision','from_address','from_label','data','attachments','intent_sha256','confirmation_token','send_ready','provider_status','state','mime_size'}
            self.drafts._checked(view,fields)
            intent={k:v for k,v in view.items() if k not in ('attachments','intent_sha256','confirmation_token','send_ready','provider_status','state','mime_size')}
            data=intent['data']
            if 'central_compose_send_multi' not in self.client.features and (len(data['to'])!=1 or data['cc'] or data['bcc']):raise ValueError
            manifest=view['attachments']
            if attachment_dispatch_intent_sha(intent,manifest)!=view['intent_sha256'] or any(attachment_basename(m['filename'])!=m['filename'] for m in manifest):raise ValueError
            if view['state']!='dispatch_preview' or type(view['mime_size']) is not int or not 1<=view['mime_size']<=ATTACHMENT_MIME_LIMIT or type(view['send_ready']) is not bool or view['provider_status'] not in ('not_connected','configured','authenticated') or view['send_ready']!=(view['provider_status']=='authenticated'):raise ValueError
            if view['send_ready']:
                if type(view['confirmation_token']) is not str or not TOKEN.fullmatch(view['confirmation_token']):raise ValueError
            elif view['confirmation_token'] is not None:raise ValueError
            return view
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Anlagen-Versandvorschau nicht eindeutig bestätigt.') from None

    def preflight(self,ident,revision,items):
        self._access(write=True)
        from services.server_compose_attachments import ComposeAttachments
        if not valid_uuid(ident) or type(revision) is not int or not 1<=revision<2**63:raise ValueError('Ungültiger Mailentwurf')
        expected=[{k:row[k] for k in ('id','filename','size','sha256')} for row in items]
        view=self._preflight(self.client._request('POST',self.path+'/'+ident+'/attachment-dispatch-preflight',session=self.session,params={**self.params,'revision':revision},payload={'selected':[m['id'] for m in expected]}))
        if (view['id'],view['revision'])!=(ident,revision) or view['attachments']!=expected:raise ServerError('Dateiliste oder Entwurf nicht eindeutig bestätigt.',412)
        return view

    def send(self,preview,operation,*,confirmed=False):
        self._access(write=True)
        if confirmed is not True or not valid_uuid(operation):raise ValueError('Anlagenversand ausdrücklich bestätigen')
        view=self._preflight(preview)
        if not view['send_ready']:raise ServerError('Anlagenversand nicht vorbereitet.',409)
        payload={'intent_sha256':view['intent_sha256'],'confirmation_token':view['confirmation_token'],'confirmed':True,'selected':[m['id'] for m in view['attachments']]}
        result=self.client._request('POST',self.path+'/'+view['id']+'/attachment-dispatch',session=self.session,params=self.params,payload=payload,headers={'If-Match':f'"{view["revision"]}"','Idempotency-Key':operation},timeout_seconds=75.0)
        try:
            if type(result.get('evidence_locked')) is not bool or result['evidence_locked']!=(result['state']!='not_sent'):raise ValueError
            return self._receipt({k:v for k,v in result.items() if k!='evidence_locked'},view['id'],operation,revision=view['revision'],digest=view['intent_sha256'])
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Anlagenversandstatus nicht eindeutig bestätigt. Keine Wiederholung ohne Statusprüfung.',uncertain=True) from None
