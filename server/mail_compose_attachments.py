"""Private opaque compose-draft attachments. No rendering, sending or local paths."""
from base64 import b64decode,b64encode
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from server.resources import _authorize
from server.attachments import _filename,_disposition
from server.mail_compose_drafts import _authorization,_bound,_scope_view,_reply,SCOPE
from server.mail_compose_dispatch import blocked
from core.mail_compose_draft import valid_uuid,MAX_OPERATIONS

router=APIRouter(prefix='/api/v1/mail-compose-drafts',tags=['private compose attachments'])
MAX_FILE=2*1024*1024
MAX_B64=4*((MAX_FILE+2)//3)
MAX_FILES=10
MAX_DRAFT_BYTES=10*1024*1024
MAX_ACTOR_BYTES=30*1024*1024


class Upload(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    filename:str=Field(min_length=1,max_length=180)
    size:int=Field(ge=1,le=MAX_FILE)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    content_base64:str=Field(min_length=4,max_length=MAX_B64)


def _payload(payload):
    if not valid_uuid(payload.id):raise HTTPException(422,'Invalid attachment identity')
    filename=_filename(payload.filename)
    if filename!=payload.filename:raise HTTPException(422,'Attachment filename must be canonical NFC')
    if len(payload.content_base64)!=4*((payload.size+2)//3):raise HTTPException(422,'Attachment length mismatch')
    try:content=b64decode(payload.content_base64,validate=True)
    except (ValueError,TypeError):raise HTTPException(422,'Invalid attachment encoding') from None
    if not 1<=len(content)<=MAX_FILE or len(content)!=payload.size or b64encode(content).decode('ascii')!=payload.content_base64 or sha256(content).hexdigest()!=payload.sha256:raise HTTPException(422,'Attachment integrity mismatch')
    return UUID(payload.id),filename,content,payload.sha256


def has_attachments(conn,scope,ident):
    return bool(conn.execute('SELECT 1 FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s LIMIT 1',(*scope,ident)).fetchone())


def _access(conn,ctx,request,sender,sender_revision,*,write=False):
    scope=_authorization(conn,ctx,request,sender,sender_revision,write=write)
    _authorize(conn,ctx,request,permission_prefix='mail_compose_attachment',write=write)
    return scope


def _parent(conn,scope,sender,sender_revision,ident,revision,*,write=False):
    row=conn.execute('SELECT id,sender_id,sender_revision,revision FROM mail_compose_drafts WHERE '+SCOPE+' AND id=%s'+(' FOR UPDATE' if write else ' FOR SHARE'),(*scope,ident)).fetchone()
    row=_bound(row,sender,sender_revision)
    if row['revision']!=revision:raise HTTPException(412,'Private draft revision changed')
    return row


def _meta(row):
    ident=str(row['id']);filename=row['filename'];digest=row['sha256'];size=row['size']
    if not valid_uuid(ident) or _filename(filename)!=filename or type(size) is not int or not 1<=size<=MAX_FILE or type(digest) is not str or not re.fullmatch(r'[0-9a-f]{64}',digest):raise HTTPException(503,'Stored attachment metadata invalid')
    return {'id':ident,'filename':filename,'size':size,'sha256':digest,'attached_at':row['attached_at'].isoformat()}


def _valid_identity(ident):
    if ident.version!=4:raise HTTPException(422,'Invalid private draft identity')


@router.get('/{sender}/{ident}/attachments')
def list_attachments(sender:UUID,ident:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    _valid_identity(ident)
    with request.app.state.db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision)
        _parent(conn,scope,sender,sender_revision,ident,revision)
        rows=conn.execute('SELECT id,filename,size,sha256,attached_at FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s ORDER BY attached_at,id LIMIT %s',(*scope,ident,MAX_FILES+1)).fetchall()
        if len(rows)>MAX_FILES or sum(r['size'] for r in rows)>MAX_DRAFT_BYTES:raise HTTPException(409,'Attachment limit exceeded')
        return _reply({**_scope_view(ctx,sender,sender_revision),'id':str(ident),'revision':revision,'items':[_meta(row) for row in rows]})


@router.get('/{sender}/{ident}/attachments/{attachment}')
def download(sender:UUID,ident:UUID,attachment:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    _valid_identity(ident);_valid_identity(attachment)
    with request.app.state.db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision)
        _parent(conn,scope,sender,sender_revision,ident,revision)
        row=conn.execute('SELECT id,filename,size,sha256,attached_at,content FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s AND id=%s',(*scope,ident,attachment)).fetchone()
        if row is None:raise HTTPException(404,'Private attachment unavailable')
        meta=_meta(row);content=bytes(row['content'])
        if len(content)!=meta['size'] or sha256(content).hexdigest()!=meta['sha256']:raise HTTPException(503,'Stored attachment integrity mismatch')
        return Response(content,media_type='application/octet-stream',headers={'Cache-Control':'no-store','Content-Disposition':_disposition(meta['filename']),'X-Attachment-SHA256':meta['sha256']})


def _mutate(sender,ident,attachment,request,ctx,sender_revision,if_match,idempotency_key,*,filename=None,content=None,digest=None,remove=False):
    _valid_identity(ident);_valid_identity(attachment)
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match):raise HTTPException(400,'Invalid draft revision')
    revision=int(if_match[1:-1]);action='remove' if remove else 'attach'
    if not 1<=revision<2**63-1 or not valid_uuid(idempotency_key):raise HTTPException(400,'Invalid attachment operation')
    operation=UUID(idempotency_key)
    fingerprint=sha256(json.dumps(['compose-attachment',str(sender),sender_revision,str(ident),str(attachment),revision,action,filename,len(content) if content is not None else None,digest],ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision,write=True)
        def receipt(r):return _reply({**_scope_view(ctx,sender,sender_revision),'id':str(ident),'revision':r,'attachment_id':str(attachment),'action':action})
        # Shared command ID namespace with old text operations. Exact replay
        # does not retain binary or filename, and can never recreate a file.
        previous=conn.execute('SELECT draft_id,revision,deleted,request_sha256 FROM mail_compose_commands WHERE '+SCOPE+' AND operation_id=%s',(*scope,operation)).fetchone()
        if previous:
            op=conn.execute('SELECT draft_id,attachment_id,action FROM mail_compose_attachment_ops WHERE '+SCOPE+' AND operation_id=%s',(*scope,operation)).fetchone()
            if not op or previous['request_sha256']!=fingerprint or previous['deleted'] or previous['draft_id']!=ident or (op['draft_id'],op['attachment_id'],op['action'])!=(ident,attachment,action):raise HTTPException(409,'Private attachment operation conflict')
            return receipt(previous['revision'])
        if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
        _parent(conn,scope,sender,sender_revision,ident,revision,write=True)
        if conn.execute('SELECT count(*) AS n FROM mail_compose_commands WHERE '+SCOPE,scope).fetchone()['n']>=MAX_OPERATIONS:raise HTTPException(409,'Private operation limit reached')
        if remove:
            current=conn.execute('SELECT 1 FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s AND id=%s',(*scope,ident,attachment)).fetchone()
            if not current:raise HTTPException(404,'Private attachment unavailable')
            conn.execute('DELETE FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s AND id=%s',(*scope,ident,attachment))
        else:
            if conn.execute('SELECT 1 FROM mail_compose_attachment_ops WHERE '+SCOPE+' AND draft_id=%s AND attachment_id=%s LIMIT 1',(*scope,ident,attachment)).fetchone():raise HTTPException(409,'Private attachment identity retired or used')
            usage=conn.execute('SELECT count(*) FILTER(WHERE draft_id=%s) AS files,coalesce(sum(size) FILTER(WHERE draft_id=%s),0) AS draft_bytes,coalesce(sum(size),0) AS actor_bytes FROM mail_compose_attachments WHERE '+SCOPE,(ident,ident,*scope)).fetchone()
            size=len(content)
            if usage['files']>=MAX_FILES or usage['draft_bytes']+size>MAX_DRAFT_BYTES or usage['actor_bytes']+size>MAX_ACTOR_BYTES:raise HTTPException(409,'Private attachment quota reached')
            conn.execute('INSERT INTO mail_compose_attachments(tenant_id,company_id,actor_id,draft_id,id,filename,size,sha256,content) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,ident,attachment,filename,size,digest,content))
        new_revision=revision+1
        conn.execute('UPDATE mail_compose_drafts SET revision=%s,updated_at=clock_timestamp() WHERE '+SCOPE+' AND id=%s',(new_revision,*scope,ident))
        conn.execute('INSERT INTO mail_compose_commands(tenant_id,company_id,actor_id,operation_id,draft_id,revision,deleted,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,false,%s)',(*scope,operation,ident,new_revision,fingerprint))
        conn.execute('INSERT INTO mail_compose_attachment_ops(tenant_id,company_id,actor_id,operation_id,draft_id,attachment_id,action) VALUES(%s,%s,%s,%s,%s,%s,%s)',(*scope,operation,ident,attachment,action))
        return receipt(new_revision)


@router.post('/{sender}/{ident}/attachments')
def attach(sender:UUID,ident:UUID,payload:Upload,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    attachment,filename,content,digest=_payload(payload)
    return _mutate(sender,ident,attachment,request,ctx,sender_revision,if_match,idempotency_key,filename=filename,content=content,digest=digest)


@router.delete('/{sender}/{ident}/attachments/{attachment}')
def remove(sender:UUID,ident:UUID,attachment:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    return _mutate(sender,ident,attachment,request,ctx,sender_revision,if_match,idempotency_key,remove=True)


class RehearsalSelection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    selected:list[str]=Field(min_length=1,max_length=MAX_FILES)


class RehearsalCommand(RehearsalSelection):
    intent_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    confirmation_token:str=Field(pattern=r'^[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}$')
    confirmed:bool


def _attachment_snapshot(conn,ctx,scope,sender,sender_revision,ident,revision,selected,operation,config):
    from server.mail_compose_drafts import _row
    from server.sender_accounts import _current
    from core.mail_compose_send import send_intent,attachment_rehearsal
    row=_bound(_row(conn,scope,ident,lock=True),sender,sender_revision)
    if row['revision']!=revision:raise HTTPException(412,'Private draft revision changed')
    account=_current(conn,ctx,sender)
    if not account or not account['active'] or account['revision']!=sender_revision:raise HTTPException(409,'Sender changed')
    records=conn.execute('SELECT id,filename,size,sha256,attached_at,content FROM mail_compose_attachments WHERE '+SCOPE+' AND draft_id=%s ORDER BY attached_at,id LIMIT %s',(*scope,ident,MAX_FILES+1)).fetchall()
    rows=[]
    for record in records:
        meta=_meta(record);rows.append({k:meta[k] for k in ('id','filename','size','sha256')}|{'content':bytes(record['content'])})
    try:
        intent=send_intent(_scope_view(ctx,sender,sender_revision),str(ident),revision,account['address'],account['label'],row['data'],allow_multi=config.mail_compose_send_multi_pilot)
        raw,message_id,manifest,digest=attachment_rehearsal(intent,rows,selected,operation)
    except (ValueError,TypeError,KeyError):raise HTTPException(422,'Attachment rehearsal integrity, selection or size invalid') from None
    return intent,account,raw,message_id,manifest,digest


def _rehearsal(sender,ident,payload,request,ctx,sender_revision,revision,*,confirm=False):
    from uuid import uuid4
    from core.mail_compose_send import proof,proof_valid
    db=request.app.state.db
    if not db.config.mail_compose_attachment_rehearsal_pilot:raise HTTPException(404,'Attachment rehearsal unavailable')
    _valid_identity(ident)
    with db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision,write=True)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=True)
        if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
        intent,account,raw,_,manifest,digest=_attachment_snapshot(conn,ctx,scope,sender,sender_revision,ident,revision,payload.selected,str(uuid4()),db.config)
        if confirm:
            if payload.confirmed is not True:raise HTTPException(422,'Explicit rehearsal confirmation required')
            if digest!=payload.intent_sha256:raise HTTPException(412,'Draft or attachment selection changed')
            if not proof_valid(request.app.state.compose_send_secret,digest,payload.confirmation_token):raise HTTPException(409,'Rehearsal proof invalid or expired')
            # No transport, persistence, attempt or deletion. Repeat is harmless.
            return _reply({'id':str(ident),'revision':revision,'intent_sha256':digest,'mime_sha256':sha256(raw).hexdigest(),'mime_size':len(raw),'state':'rehearsed_not_sent'})
        return _reply({**intent,'attachments':manifest,'intent_sha256':digest,'confirmation_token':proof(request.app.state.compose_send_secret,digest),'state':'preview_only_not_sent','mime_size':len(raw)})


@router.post('/{sender}/{ident}/attachment-send-preflight')
def attachment_preflight(sender:UUID,ident:UUID,payload:RehearsalSelection,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    return _rehearsal(sender,ident,payload,request,ctx,sender_revision,revision)


@router.post('/{sender}/{ident}/attachment-send-rehearsal')
def attachment_confirm(sender:UUID,ident:UUID,payload:RehearsalCommand,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    return _rehearsal(sender,ident,payload,request,ctx,sender_revision,revision,confirm=True)


# Live attachment transport remains a distinct default-off API. The proof
# from the passive rehearsal cannot authorize a dispatch.
def _dispatch_digest(digest):return sha256(('private-attachment-dispatch-v1:'+digest).encode('ascii')).hexdigest()


def _selection_token_hash(payload):
    if any(not valid_uuid(x) for x in payload.selected) or len(set(payload.selected))!=len(payload.selected):raise HTTPException(422,'Invalid attachment selection')
    # Bind exact selected order even for idempotent replay after a not_sent
    # draft has subsequently changed. No token or plaintext stored in ledger.
    return sha256(json.dumps(['attachment-dispatch-v1',payload.confirmation_token,payload.selected],separators=(',',':')).encode()).hexdigest()


@router.post('/{sender}/{ident}/attachment-dispatch-preflight')
def attachment_dispatch_preflight(sender:UUID,ident:UUID,payload:RehearsalSelection,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    from uuid import uuid4
    from core.mail_compose_send import proof
    db=request.app.state.db
    if not db.config.mail_compose_attachment_dispatch_pilot:raise HTTPException(404,'Attachment dispatch unavailable')
    _valid_identity(ident)
    with db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision,write=True)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=True)
        if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
        intent,account,raw,_,manifest,rehearsal_digest=_attachment_snapshot(conn,ctx,scope,sender,sender_revision,ident,revision,payload.selected,str(uuid4()),db.config)
        digest=_dispatch_digest(rehearsal_digest)
        status=request.app.state.mail_providers.status(ctx,account)
        return _reply({**intent,'attachments':manifest,'intent_sha256':digest,'confirmation_token':proof(request.app.state.compose_send_secret,digest) if status=='authenticated' else None,'send_ready':status=='authenticated','provider_status':status,'mime_size':len(raw),'state':'dispatch_preview'})


def _store_attachment_result(db,ctx,scope,operation,state):
    from server.db import set_scope
    from server.resources import _scope,lock_scope
    # Receipt survives session revocation and disabling of future operations;
    # unlike text-only acceptance, the draft + opaque attachments remain in
    # place as retained actor-private evidence for accepted or unknown states.
    with db.connection() as conn:
        set_scope(conn,*_scope(ctx));conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(str(ctx.user_id),));lock_scope(conn,ctx)
        conn.execute('INSERT INTO mail_compose_send_results(tenant_id,company_id,actor_id,operation_id,state) VALUES(%s,%s,%s,%s,%s)',(*scope,operation,state))


@router.post('/{sender}/{ident}/attachment-dispatch')
def attachment_dispatch(sender:UUID,ident:UUID,payload:RehearsalCommand,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    from server.mail_compose_dispatch import _receipt,MAX_ATTEMPTS,MAX_PER_MINUTE
    from server.mail_providers import smtp_send_attachments
    from core.mail_compose_send import proof_valid,STATES
    db=request.app.state.db
    if not db.config.mail_compose_attachment_dispatch_pilot:raise HTTPException(404,'Attachment dispatch unavailable')
    _valid_identity(ident)
    if payload.confirmed is not True:raise HTTPException(422,'Explicit attachment dispatch confirmation required')
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or not valid_uuid(idempotency_key):raise HTTPException(400,'Invalid dispatch operation')
    revision=int(if_match[1:-1]);operation=UUID(idempotency_key)
    if not 1<=revision<2**63:raise HTTPException(400,'Invalid dispatch revision')
    token_hash=_selection_token_hash(payload)
    registry=request.app.state.mail_providers;provider=None;lease=False;committed=False;state='unknown'
    try:
        with db.connection() as conn:
            scope=_access(conn,ctx,request,sender,sender_revision,write=True)
            _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=True)
            existing=_receipt(conn,scope,ctx,sender,sender_revision,ident,operation,revision=revision,digest=payload.intent_sha256,token_hash=token_hash)
            if existing is not None:return _reply({**existing,'evidence_locked':existing['state']!='not_sent'})
            if not proof_valid(request.app.state.compose_send_secret,payload.intent_sha256,payload.confirmation_token):raise HTTPException(409,'Attachment confirmation expired or invalid')
            if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
            if conn.execute('SELECT 1 FROM mail_compose_send_attempts WHERE '+SCOPE+' AND confirmation_sha256=%s',(*scope,token_hash)).fetchone():raise HTTPException(409,'Confirmation already used')
            rate=conn.execute("SELECT count(*) AS total,count(*) FILTER(WHERE created_at>clock_timestamp()-interval '1 minute') AS recent FROM mail_compose_send_attempts WHERE "+SCOPE,scope).fetchone()
            if rate['total']>=MAX_ATTEMPTS or rate['recent']>=MAX_PER_MINUTE:raise HTTPException(429,'Private draft send limit reached')
            intent,account,raw,message_id,manifest,rehearsal_digest=_attachment_snapshot(conn,ctx,scope,sender,sender_revision,ident,revision,payload.selected,str(operation),db.config)
            if _dispatch_digest(rehearsal_digest)!=payload.intent_sha256:raise HTTPException(412,'Draft or attachment selection changed')
            provider=registry.find(ctx,account)
            if provider is None or not registry.begin_send(provider):raise HTTPException(409,'Sender not authenticated or busy')
            lease=True
            conn.execute('INSERT INTO mail_compose_send_attempts(tenant_id,company_id,actor_id,operation_id,draft_id,draft_revision,sender_id,sender_revision,intent_sha256,confirmation_sha256,mime_sha256,message_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,operation,ident,revision,sender,sender_revision,payload.intent_sha256,token_hash,sha256(raw).hexdigest(),message_id))
        committed=True
        # Re-authorize after reservation and ensure exact source state is
        # unchanged; no DB transaction spans an external transport invocation.
        try:
            with db.connection() as conn:
                current_scope=_access(conn,ctx,request,sender,sender_revision,write=True)
                _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=True)
                current,account,_,_,current_manifest,current_digest=_attachment_snapshot(conn,ctx,current_scope,sender,sender_revision,ident,revision,payload.selected,str(operation),db.config)
                if current_scope!=scope or current!=intent or current_manifest!=manifest or _dispatch_digest(current_digest)!=payload.intent_sha256 or registry.find(ctx,account) is not provider:raise HTTPException(409,'Sender or attachment draft changed')
        except HTTPException:
            state='not_sent';_store_attachment_result(db,ctx,scope,operation,state);raise
        try:
            data=intent['data'];state=smtp_send_attachments(provider,data['to'],data['cc'],data['bcc'],raw,manifest)
            if state not in STATES:state='unknown'
        except Exception:state='unknown'
        _store_attachment_result(db,ctx,scope,operation,state)
        try:
            with db.connection() as conn:
                scope=_access(conn,ctx,request,sender,sender_revision)
                _authorize(conn,ctx,request,permission_prefix='mail_compose_send')
                result=_receipt(conn,scope,ctx,sender,sender_revision,ident,operation,revision=revision,digest=payload.intent_sha256,token_hash=token_hash)
                if result is None:raise HTTPException(409,'Delivery receipt unavailable')
        except HTTPException:raise HTTPException(503,'Delivery receipt unavailable; verify status before retry') from None
        return _reply({**result,'evidence_locked':state!='not_sent'})
    finally:
        if lease:registry.finish_send(provider,state if committed else 'not_sent')


@router.get('/{sender}/{ident}/attachment-delivery-status')
def attachment_delivery_status(sender:UUID,ident:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    # Read retained state with the original attachments permission even after
    # dispatch is turned off. No local or other actor's drafts are visible.
    from server.mail_compose_dispatch import JOIN
    _valid_identity(ident)
    with request.app.state.db.connection() as conn:
        scope=_access(conn,ctx,request,sender,sender_revision)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_send')
        _parent(conn,scope,sender,sender_revision,ident,revision)
        row=conn.execute("SELECT a.operation_id,a.message_id,a.intent_sha256,COALESCE(r.state,'unknown') AS state"+JOIN+" AND a.draft_id=%s AND a.draft_revision=%s ORDER BY a.created_at DESC LIMIT 1",(*scope,ident,revision)).fetchone()
        return _reply({**_scope_view(ctx,sender,sender_revision),'id':str(ident),'revision':revision,'state':row['state'] if row else None,'operation_id':str(row['operation_id']) if row else None,'message_id':row['message_id'] if row else None,'intent_sha256':row['intent_sha256'] if row else None,'evidence_locked':bool(row and row['state']!='not_sent')})
