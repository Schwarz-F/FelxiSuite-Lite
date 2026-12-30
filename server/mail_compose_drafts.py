"""Actor-owned explicitly saved unsent text drafts, no IMAP/SMTP/provider calls."""
from hashlib import sha256
import ipaddress,json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.sender_accounts import authorize as authorize_sender,_current
from core.mail_compose_draft import draft_data,valid_uuid,MAX_DRAFTS,MAX_OPERATIONS

router=APIRouter(prefix='/api/v1/mail-compose-drafts',tags=['private unsent mail drafts'])
SCOPE='tenant_id=%s AND company_id=%s AND actor_id=%s'


class Command(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    data:dict
    @model_validator(mode='after')
    def checked(self):draft_data(self.data);return self


def _authorization(conn,ctx,request,sender,revision,*,write=False):
    # Trust the ASGI transport scheme set by the approved TLS terminator;
    # never trust a caller-provided X-Forwarded-Proto header here.
    if request.url.scheme!='https':
        try:local=ipaddress.ip_address(request.client.host).is_loopback
        except (ValueError,TypeError,AttributeError):local=False
        if not local:raise HTTPException(403,'Private drafts require TLS')
    if not sender.int or type(revision) is not int or not 1<=revision<2**63:raise HTTPException(422,'Invalid sender binding')
    _authorize(conn,ctx,request,permission_prefix='mail_compose_drafts',write=write)
    authorize_sender(conn,ctx,request)
    if write:lock_scope(conn,ctx)
    row=_current(conn,ctx,sender)
    if not row or not row['active'] or row['revision']!=revision:raise HTTPException(409,'Sender identity unavailable or changed')
    return (*_scope(ctx),ctx.user_id)


def _scope_view(ctx,sender,revision):
    return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'sender_id':str(sender),'sender_revision':revision}


def _dto(row):
    try:
        data=draft_data(row['data'])
        if not valid_uuid(str(row['id'])) or type(row['revision']) is not int or not 1<=row['revision']<2**63:raise ValueError
        return {'id':str(row['id']),'revision':row['revision'],'sender_id':str(row['sender_id']),'sender_revision':row['sender_revision'],'data':data}
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Stored draft invalid') from None


def _reply(view):return JSONResponse(view,headers={'Cache-Control':'no-store'})


def _row(conn,scope,ident,*,lock=False):
    return conn.execute('SELECT id,sender_id,sender_revision,revision,data FROM mail_compose_drafts WHERE '+SCOPE+' AND id=%s'+(' FOR UPDATE' if lock else ''),(*scope,ident)).fetchone()


def _bound(row,sender,revision):
    if not row or (row['sender_id'],row['sender_revision'])!=(sender,revision):raise HTTPException(404,'Private draft unavailable')
    return row


@router.get('/{sender}')
def list_drafts(sender:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request,sender,sender_revision)
        rows=conn.execute('SELECT id,sender_id,sender_revision,revision,data FROM mail_compose_drafts WHERE '+SCOPE+' AND sender_id=%s AND sender_revision=%s ORDER BY updated_at DESC,id LIMIT %s',(*scope,sender,sender_revision,MAX_DRAFTS+1)).fetchall()
        if len(rows)>MAX_DRAFTS:raise HTTPException(409,'Draft limit exceeded')
        return _reply({**_scope_view(ctx,sender,sender_revision),'items':[_dto(row) for row in rows]})


@router.get('/{sender}/delivery-status/list')
def delivery_status_list(sender:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    # The actor-private hash-only ledger remains readable for preserved evidence
    # even with both attachment and send pilots disabled. No payload returned.
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request,sender,sender_revision)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_send')
        rows=conn.execute("""SELECT d.id,d.revision,
          EXISTS(SELECT 1 FROM mail_compose_attachments f WHERE (f.tenant_id,f.company_id,f.actor_id,f.draft_id)=(d.tenant_id,d.company_id,d.actor_id,d.id)) AS has_attachments,
          recent.state FROM mail_compose_drafts d
          LEFT JOIN LATERAL (SELECT COALESCE(r.state,'unknown') AS state FROM mail_compose_send_attempts a LEFT JOIN mail_compose_send_results r USING(tenant_id,company_id,actor_id,operation_id)
              WHERE (a.tenant_id,a.company_id,a.actor_id,a.draft_id)=(d.tenant_id,d.company_id,d.actor_id,d.id) AND a.draft_revision=d.revision ORDER BY a.created_at DESC LIMIT 1) recent ON true
          WHERE (d.tenant_id,d.company_id,d.actor_id)=(%s,%s,%s) AND d.sender_id=%s AND d.sender_revision=%s ORDER BY d.id LIMIT %s""",(*scope,sender,sender_revision,MAX_DRAFTS+1)).fetchall()
        if len(rows)>MAX_DRAFTS:raise HTTPException(409,'Draft limit exceeded')
        return _reply({**_scope_view(ctx,sender,sender_revision),'items':[{'id':str(r['id']),'revision':r['revision'],'state':r['state'],'has_attachments':r['has_attachments']} for r in rows]})


@router.get('/{sender}/{ident}')
def get_draft(sender:UUID,ident:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    if ident.version!=4:raise HTTPException(422,'Invalid private draft identity')
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request,sender,sender_revision)
        row=_bound(_row(conn,scope,ident),sender,sender_revision)
        return _reply({**_scope_view(ctx,sender,sender_revision),'item':_dto(row)})


def _mutate(sender,ident,request,ctx,sender_revision,if_match,idempotency_key,*,data=None,delete=False):
    if ident.version!=4:raise HTTPException(422,'Invalid private draft identity')
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,'Invalid draft revision')
    revision=int(if_match[1:-1])
    if revision>=2**63-1 or delete and revision==0 or not valid_uuid(idempotency_key):raise HTTPException(400,'Invalid operation or revision')
    operation=UUID(idempotency_key)
    fingerprint=sha256(json.dumps([str(sender),sender_revision,str(ident),revision,delete,data],ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request,sender,sender_revision,write=True)
        prior=conn.execute('SELECT draft_id,revision,deleted,request_sha256 FROM mail_compose_commands WHERE '+SCOPE+' AND operation_id=%s',(*scope,operation)).fetchone()
        def receipt(r,deleted):return _reply({**_scope_view(ctx,sender,sender_revision),'id':str(ident),'revision':r,'deleted':deleted})
        if prior:
            if prior['request_sha256']!=fingerprint or prior['draft_id']!=ident:raise HTTPException(409,'Private draft operation conflict')
            return receipt(prior['revision'],prior['deleted'])
        # Even with dispatch disabled, previous unknown/accepted reservations
        # protect the underlying draft against edits and deletion.
        from server.mail_compose_dispatch import blocked
        if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
        count=conn.execute('SELECT count(*) AS n FROM mail_compose_commands WHERE '+SCOPE,scope).fetchone()['n']
        if count>=MAX_OPERATIONS:raise HTTPException(409,'Private draft operation limit reached')
        row=_row(conn,scope,ident,lock=True)
        if row:
            _bound(row,sender,sender_revision)
            if row['revision']!=revision:raise HTTPException(412,'Private draft revision changed')
        elif revision or delete:raise HTTPException(404,'Private draft unavailable')
        else:
            if conn.execute('SELECT 1 FROM mail_compose_commands WHERE '+SCOPE+' AND draft_id=%s LIMIT 1',(*scope,ident)).fetchone():raise HTTPException(409,'Private draft identity retired')
            count=conn.execute('SELECT count(*) AS n FROM mail_compose_drafts WHERE '+SCOPE,scope).fetchone()['n']
            if count>=MAX_DRAFTS:raise HTTPException(409,'Private draft limit reached')
        if delete:
            from server.mail_compose_attachments import has_attachments
            if has_attachments(conn,scope,ident):raise HTTPException(409,'Remove private attachments explicitly before deleting draft')
            conn.execute('DELETE FROM mail_compose_drafts WHERE '+SCOPE+' AND id=%s',(*scope,ident))
        elif row:
            conn.execute('UPDATE mail_compose_drafts SET revision=%s,data=%s,updated_at=clock_timestamp() WHERE '+SCOPE+' AND id=%s',(revision+1,Jsonb(data),*scope,ident))
        else:
            conn.execute('INSERT INTO mail_compose_drafts(tenant_id,company_id,actor_id,id,sender_id,sender_revision,revision,data) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,ident,sender,sender_revision,revision+1,Jsonb(data)))
        conn.execute('INSERT INTO mail_compose_commands(tenant_id,company_id,actor_id,operation_id,draft_id,revision,deleted,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,operation,ident,revision+1,delete,fingerprint))
        return receipt(revision+1,delete)


@router.put('/{sender}/{ident}')
def save_draft(sender:UUID,ident:UUID,payload:Command,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    return _mutate(sender,ident,request,ctx,sender_revision,if_match,idempotency_key,data=draft_data(payload.data))


@router.delete('/{sender}/{ident}')
def delete_draft(sender:UUID,ident:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    return _mutate(sender,ident,request,ctx,sender_revision,if_match,idempotency_key,delete=True)
