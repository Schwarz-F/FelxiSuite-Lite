"""Explicit private source and separately company-shared clarification, never acceptance."""
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,StrictBool,StrictInt,Field
from psycopg.errors import UniqueViolation
from core.travel_mail_response import proposal_request,proposal,digest,hex_digest,ident as checked_ident,revision as checked_revision
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.central_inbox import _scope_view
from server.travel_mail_response import _display,_target
from server.travel_drafts import _auth as travel_auth,_get as travel_get
from server.travel_contract_drafts import _auth as contract_auth

router=APIRouter(prefix='/api/v1',tags=['explicit travel clarification; no acceptance'])
LIMIT=100
SAFE={'acceptance_confirmed':False,'binding_effect':False,'booking_effect':False,'financial_effect':False,'mail_sent':False}

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True)
class PrivateCreate(Strict):
    id:str
    operation_id:str
    confirmed_private:StrictBool
    data:dict
    proposal_sha256:str
class Share(Strict):
    shared_id:str
    operation_id:str
    proposal_sha256:str
    confirmed_company_share:StrictBool
class Status(Strict):
    operation_id:str
    expected_revision:StrictInt
    status:Literal['open','clarified']
    confirmed_status_change:StrictBool

def _uuid(v):
    if type(v) is not str or str(UUID(v))!=v or UUID(v).version!=4:raise ValueError
    return v

def _op(value,key,confirm):
    try:
        if _uuid(value)!=key or confirm is not True:raise ValueError
        return value
    except (ValueError,TypeError):raise HTTPException(422,'Explicit confirmation and exact operation UUID required') from None

def _private_gate(conn,ctx,request,write=False):
    if not request.app.state.db.config.travel_clarification_pilot:raise HTTPException(404,'Clarification unavailable')
    _authorize(conn,ctx,request,write=write,permission_prefix='travel_clarification_private')
    conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(ctx.user_id,))
    if write:lock_scope(conn,ctx)

def _shared_gate(conn,ctx,request,write=False):
    if not request.app.state.db.config.travel_clarification_pilot:raise HTTPException(404,'Clarification unavailable')
    _authorize(conn,ctx,request,write=write,permission_prefix='travel_clarification_shared')
    travel_auth(conn,ctx,request,write=write)
    if write:
        conn.execute("SELECT set_config('sortware.clarification_actor',%s,true)",(ctx.user_id,))
        lock_scope(conn,ctx)

def _reply(data):return JSONResponse(data,headers={'Cache-Control':'no-store'})

def _target_ref(row):
    return {'kind':row['target_kind'],'id':str(row['target_id']),'revision':row['target_revision']}

def _plan_ref(row):
    return {'kind':'travel-drafts','id':str(row['plan_id']),'revision':row['plan_revision']}

def _command(row):
    return {'folder':row['folder'],'sender_revision':row['sender_revision'],'validity':row['validity'],'display_sha256':row['display_sha256'],'target':_target_ref(row),'classification':row['classification']}

def _proof(conn,ctx,request,sender,uid,command):
    first=_display(conn,ctx,request,UUID(str(sender)),command,uid)
    target,source=_target(conn,ctx,request,command['target'])
    if first!=_display(conn,ctx,request,UUID(str(sender)),command,uid):raise HTTPException(409,'Current mail changed')
    return proposal(_scope_view(ctx),str(sender),uid,command,digest(target),source)

def _source(conn,ctx,ident):
    row=conn.execute('SELECT * FROM travel_clarification_sources WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND id=%s',(*_scope(ctx),ctx.user_id,ident)).fetchone()
    if not row:raise HTTPException(404,'Private clarification inaccessible')
    return row

def _source_proof(row,ctx):
    try:
        p=proposal(_scope_view(ctx),str(row['sender_id']),row['uid'],_command(row),row['target_sha256'],_plan_ref(row))
        if p['proposal_sha256']!=row['proposal_sha256']:raise ValueError
        return p
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Private clarification proof invalid') from None

def _private_dto(row,ctx,shared_id=None,*,current_revision=None):
    p=_source_proof(row,ctx)
    return {**_scope_view(ctx),'proposal':p,'private_id':str(row['id']),'created_at':row['created_at'].isoformat(),'private_record_saved':True,'shared_id':str(shared_id) if shared_id else None,'source_plan_stale':current_revision is not None and current_revision!=row['plan_revision']}

def _shared_dto(row,ctx,current_revision):
    # Deliberately never join private source/shares here. No source identity/hash/classification.
    return {'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'id':str(row['id']),'revision':row['revision'],
      'target':_target_ref(row),'source_travel':_plan_ref(row),'status':row['status'],'changed_by':str(row['actor_id']),'created_at':row['created_at'].isoformat(),
      'source_plan_stale':current_revision!=row['plan_revision'],**SAFE}

def _current_plan(conn,ctx,ident):
    row=travel_get(conn,ctx,UUID(str(ident)))
    if not row:raise HTTPException(404,'Travel planning unavailable')
    return row['revision']

def _shared_visibility(conn,ctx,request,row):
    if row['target_kind']=='travel-contract-drafts':
        if not request.app.state.db.config.contract_drafts_pilot:raise HTTPException(404,'Travel contract unavailable')
        contract_auth(conn,ctx,request)

@router.post('/mail-inbox/{ident}/message/{uid}/travel-clarifications')
def create_private(ident:UUID,uid:int,payload:PrivateCreate,request:Request,key:str=Header(alias='Idempotency-Key'),ctx:AuthContext=Depends(require_context)):
    op=_op(payload.operation_id,key,payload.confirmed_private)
    try:private=_uuid(payload.id);command=proposal_request(payload.data);expected=hex_digest(payload.proposal_sha256)
    except (ValueError,TypeError,KeyError):raise HTTPException(422,'Invalid private clarification proposal') from None
    fingerprint=digest([private,str(ident),uid,command,expected])
    try:
        with request.app.state.db.connection() as conn:
            _private_gate(conn,ctx,request,True)
            _display(conn,ctx,request,ident,command,uid)
            prior=conn.execute('SELECT * FROM travel_clarification_sources WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*_scope(ctx),ctx.user_id,op)).fetchone()
            if prior:
                if prior['request_sha256']!=fingerprint:raise HTTPException(409,'Private operation reused')
                _shared_visibility(conn,ctx,request,prior);travel_auth(conn,ctx,request)
                return _reply(_private_dto(prior,ctx,current_revision=_current_plan(conn,ctx,prior['plan_id'])))
            evidence=_proof(conn,ctx,request,ident,uid,command)
            if evidence['proposal_sha256']!=expected:raise HTTPException(412,'Review exact travel response proposal again')
            target=evidence['target'];source=evidence['source_travel']
            conn.execute("""INSERT INTO travel_clarification_sources(tenant_id,company_id,actor_id,id,sender_id,sender_revision,folder,validity,uid,display_sha256,target_kind,target_id,target_revision,target_sha256,plan_id,plan_revision,classification,proposal_sha256,operation_id,request_sha256)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,private,ident,command['sender_revision'],'INBOX',command['validity'],uid,command['display_sha256'],target['kind'],target['id'],target['revision'],evidence['target_sha256'],source['id'],source['revision'],command['classification'],expected,op,fingerprint))
            return _reply(_private_dto(_source(conn,ctx,private),ctx))
    except UniqueViolation:raise HTTPException(409,'Private clarification already exists for exact response and target') from None

@router.get('/mail-inbox/{ident}/message/{uid}/travel-clarifications')
def list_private(ident:UUID,uid:int,request:Request,sender_revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=2**32-1),display_sha256:str=Query(pattern=r'^[0-9a-f]{64}$'),ctx:AuthContext=Depends(require_context)):
    command={'sender_revision':sender_revision,'validity':validity,'display_sha256':display_sha256}
    with request.app.state.db.connection() as conn:
        _private_gate(conn,ctx,request);_display(conn,ctx,request,ident,command,uid);travel_auth(conn,ctx,request)
        allow_contract=request.app.state.db.config.contract_drafts_pilot
        if allow_contract:contract_auth(conn,ctx,request)
        rows=conn.execute("""SELECT s.*,sh.shared_id FROM travel_clarification_sources s LEFT JOIN travel_clarification_shares sh ON (s.tenant_id,s.company_id,s.actor_id,s.id)=(sh.tenant_id,sh.company_id,sh.actor_id,sh.private_id)
            WHERE s.tenant_id=%s AND s.company_id=%s AND s.actor_id=%s AND s.sender_id=%s AND s.sender_revision=%s AND s.folder='INBOX' AND s.validity=%s AND s.uid=%s AND s.display_sha256=%s AND (s.target_kind='travel-drafts' OR %s) ORDER BY s.created_at DESC,s.id DESC LIMIT %s""",(*_scope(ctx),ctx.user_id,ident,sender_revision,validity,uid,display_sha256,allow_contract,LIMIT+1)).fetchall()
        return _reply({**_scope_view(ctx),'items':[_private_dto(r,ctx,r['shared_id'],current_revision=_current_plan(conn,ctx,r['plan_id'])) for r in rows[:LIMIT]],'truncated':len(rows)>LIMIT,'limit':LIMIT})

@router.post('/travel-clarifications/private/{ident}/share')
def share(ident:UUID,payload:Share,request:Request,key:str=Header(alias='Idempotency-Key'),ctx:AuthContext=Depends(require_context)):
    op=_op(payload.operation_id,key,payload.confirmed_company_share)
    try:private=_uuid(str(ident));shared=_uuid(payload.shared_id);expected=hex_digest(payload.proposal_sha256)
    except (ValueError,TypeError):raise HTTPException(422,'Invalid share identity') from None
    fingerprint=digest([private,shared,expected])
    try:
        with request.app.state.db.connection() as conn:
            _private_gate(conn,ctx,request,True);_shared_gate(conn,ctx,request,True)
            row=_source(conn,ctx,private);_source_proof(row,ctx);_shared_visibility(conn,ctx,request,row)
            if row['proposal_sha256']!=expected:raise HTTPException(412,'Private proposal changed')
            _display(conn,ctx,request,row['sender_id'],_command(row),row['uid'])
            prior=conn.execute('SELECT * FROM travel_clarification_shares WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*_scope(ctx),ctx.user_id,op)).fetchone()
            if prior:
                if prior['request_sha256']!=fingerprint:raise HTTPException(409,'Share operation reused')
                event=conn.execute('SELECT * FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s AND id=%s AND revision=1',(*_scope(ctx),shared)).fetchone()
                if not event:raise HTTPException(409,'Shared record not available')
                return _reply(_shared_dto(event,ctx,_current_plan(conn,ctx,row['plan_id'])))
            evidence=_proof(conn,ctx,request,row['sender_id'],row['uid'],_command(row))
            if evidence['proposal_sha256']!=expected:raise HTTPException(412,'Source changed; review again')
            conn.execute('INSERT INTO travel_clarification_shares(tenant_id,company_id,actor_id,private_id,shared_id,operation_id,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)',(*_scope(ctx),ctx.user_id,private,shared,op,fingerprint))
            public_fingerprint=digest([shared,_target_ref(row),_plan_ref(row),'open',ctx.user_id])
            event=conn.execute("""INSERT INTO travel_clarification_status_events(tenant_id,company_id,id,revision,target_kind,target_id,target_revision,plan_id,plan_revision,status,actor_id,operation_id,request_sha256)
                VALUES(%s,%s,%s,1,%s,%s,%s,%s,%s,'open',%s,%s,%s) RETURNING *""",(*_scope(ctx),shared,row['target_kind'],row['target_id'],row['target_revision'],row['plan_id'],row['plan_revision'],ctx.user_id,op,public_fingerprint)).fetchone()
            return _reply(_shared_dto(event,ctx,row['plan_revision']))
    except UniqueViolation:raise HTTPException(409,'Explicit share already exists') from None

class PlanRef(Strict):
    id:str
    revision:StrictInt

class PlanSummaries(Strict):
    plans:list[PlanRef]=Field(min_length=1,max_length=LIMIT)

@router.post('/travel-clarifications/plan-summaries')
def plan_summaries(payload:PlanSummaries,request:Request,ctx:AuthContext=Depends(require_context)):
    # Read-only POST for bounded identifiers, never private/source joins.
    try:
        plans={checked_ident(p.id):checked_revision(p.revision) for p in payload.plans}
        if len(plans)!=len(payload.plans):raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,'Invalid or repeated plan identity') from None
    with request.app.state.db.connection() as conn:
        _shared_gate(conn,ctx,request)
        allow_contract=request.app.state.db.config.contract_drafts_pilot
        if allow_contract:contract_auth(conn,ctx,request)
        # One statement sees exact current plan revisions and latest events in
        # the same snapshot. Filter open only AFTER selecting latest status.
        rows=conn.execute("""WITH current_plans AS (
            SELECT DISTINCT ON (id) id,revision FROM travel_draft_versions
             WHERE tenant_id=%s AND company_id=%s AND id=ANY(%s::uuid[]) ORDER BY id,revision DESC),
          latest AS (
            SELECT DISTINCT ON (id) id,plan_id,plan_revision,status
              FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s
               AND plan_id=ANY(%s::uuid[]) AND (target_kind='travel-drafts' OR %s)
               ORDER BY id,revision DESC)
          SELECT p.id,p.revision,
            count(l.id) FILTER (WHERE l.status='open' AND l.plan_revision=p.revision) AS matching_open,
            count(l.id) FILTER (WHERE l.status='open' AND l.plan_revision<>p.revision) AS stale_open
          FROM current_plans p LEFT JOIN latest l ON l.plan_id=p.id
          GROUP BY p.id,p.revision ORDER BY p.id""",(*_scope(ctx),list(plans),*_scope(ctx),list(plans),allow_contract)).fetchall()
        current={str(r['id']):r['revision'] for r in rows}
        if set(current)!=set(plans):raise HTTPException(404,'Travel planning unavailable')
        if current!=plans:raise HTTPException(412,'Travel planning revision changed')
        return _reply({'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'items':[
            {'id':str(r['id']),'revision':r['revision'],'matching_open':r['matching_open'],'stale_open':r['stale_open']} for r in rows]})

@router.get('/travel-clarifications/pending')
def pending_notifications(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _shared_gate(conn,ctx,request)
        allow_contract=request.app.state.db.config.contract_drafts_pilot
        if allow_contract:contract_auth(conn,ctx,request)
        # Shared status only: no private sources, source identities or mail
        # operation. Latest event determines whether a case is still open.
        rows=conn.execute("""WITH latest AS (
            SELECT DISTINCT ON (id) id,revision,plan_id,plan_revision,status,created_at
             FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s
               AND (target_kind='travel-drafts' OR %s) ORDER BY id,revision DESC),
          pending AS (
            SELECT * FROM latest WHERE status='open' ORDER BY created_at DESC,id DESC LIMIT %s)
          SELECT p.id,p.revision,p.plan_id,p.plan_revision,v.revision AS current_plan_revision
            FROM pending p LEFT JOIN LATERAL (
                SELECT revision FROM travel_draft_versions WHERE tenant_id=%s AND company_id=%s AND id=p.plan_id
                ORDER BY revision DESC LIMIT 1) v ON true ORDER BY p.created_at DESC,p.id DESC""",(*_scope(ctx),allow_contract,LIMIT+1,*_scope(ctx))).fetchall()
        if any(r['current_plan_revision'] is None or r['current_plan_revision']<r['plan_revision'] for r in rows):raise HTTPException(409,'Pending clarification plan unavailable')
        return _reply({'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'items':[
            {'id':str(r['id']),'revision':r['revision'],'plan_id':str(r['plan_id']),
             'plan_revision':r['plan_revision'],'current_plan_revision':r['current_plan_revision']} for r in rows[:LIMIT]],
             'limit':LIMIT,'truncated':len(rows)>LIMIT})

@router.get('/travel-clarifications/plan/{ident}')
def list_shared(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _shared_gate(conn,ctx,request);current=_current_plan(conn,ctx,ident)
        allow_contract=request.app.state.db.config.contract_drafts_pilot
        if allow_contract:contract_auth(conn,ctx,request)
        rows=conn.execute("""SELECT * FROM (SELECT DISTINCT ON (id) * FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s AND plan_id=%s AND (target_kind='travel-drafts' OR %s)
            ORDER BY id,revision DESC) latest ORDER BY created_at DESC,id DESC LIMIT %s""",(*_scope(ctx),ident,allow_contract,LIMIT+1)).fetchall()
        return _reply({'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'plan_id':str(ident),'current_plan_revision':current,'items':[_shared_dto(r,ctx,current) for r in rows[:LIMIT]],'truncated':len(rows)>LIMIT,'limit':LIMIT})

@router.put('/travel-clarifications/shared/{ident}/status')
def change_status(ident:UUID,payload:Status,request:Request,key:str=Header(alias='Idempotency-Key'),ctx:AuthContext=Depends(require_context)):
    op=_op(payload.operation_id,key,payload.confirmed_status_change)
    try:
        shared=_uuid(str(ident))
        if not 1<=payload.expected_revision<2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,'Invalid clarification revision') from None
    fingerprint=digest([shared,payload.expected_revision,payload.status,ctx.user_id])
    try:
        with request.app.state.db.connection() as conn:
            _shared_gate(conn,ctx,request,True)
            prior=conn.execute('SELECT * FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*_scope(ctx),ctx.user_id,op)).fetchone()
            if prior:
                if prior['request_sha256']!=fingerprint:raise HTTPException(409,'Status operation reused')
                _shared_visibility(conn,ctx,request,prior)
                return _reply(_shared_dto(prior,ctx,_current_plan(conn,ctx,prior['plan_id'])))
            row=conn.execute('SELECT * FROM travel_clarification_status_events WHERE tenant_id=%s AND company_id=%s AND id=%s ORDER BY revision DESC LIMIT 1',(*_scope(ctx),shared)).fetchone()
            if not row:raise HTTPException(404,'Shared clarification unavailable')
            if row['revision']!=payload.expected_revision:raise HTTPException(412,'Clarification revision changed')
            if row['status']==payload.status:raise HTTPException(409,'Status unchanged')
            _target(conn,ctx,request,_target_ref(row))
            current=_current_plan(conn,ctx,row['plan_id'])
            if current!=row['plan_revision']:raise HTTPException(412,'Source planning changed')
            event=conn.execute("""INSERT INTO travel_clarification_status_events(tenant_id,company_id,id,revision,target_kind,target_id,target_revision,plan_id,plan_revision,status,actor_id,operation_id,request_sha256)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",(*_scope(ctx),shared,row['revision']+1,row['target_kind'],row['target_id'],row['target_revision'],row['plan_id'],row['plan_revision'],payload.status,ctx.user_id,op,fingerprint)).fetchone()
            return _reply(_shared_dto(event,ctx,current))
    except UniqueViolation:raise HTTPException(409,'Clarification operation reused') from None
