"""Manual travel response proposal from already-open private INBOX and exact draft."""
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict
from core.travel_mail_response import proposal_request,proposal,digest,mail_projection
from server.auth import AuthContext,require_context
from server.central_inbox import _provider,_key,_scope_view
from server.mail_associations import _authorization
from server.travel_drafts import _auth as travel_auth,_get as travel_get,_dto as travel_dto
from server.travel_contract_drafts import _auth as contract_auth,_get as contract_get,_dto as contract_dto
router=APIRouter(prefix='/api/v1',tags=['read-only manual travel mail response proposal'])

class Command(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    data:dict

def _target(conn,ctx,request,ref):
    cfg=request.app.state.db.config
    ident=UUID(ref['id'])
    if ref['kind']=='travel-drafts':
        travel_auth(conn,ctx,request)
        row=travel_get(conn,ctx,ident)
        if not row:raise HTTPException(404,'Travel planning unavailable')
        if row['revision']!=ref['revision']:raise HTTPException(412,'Travel planning revision changed')
        return travel_dto(ctx,row),ref
    if not cfg.contract_drafts_pilot:raise HTTPException(404,'Travel contract unavailable')
    contract_auth(conn,ctx,request)
    row=contract_get(conn,ctx,ident)
    if not row:raise HTTPException(404,'Travel contract unavailable')
    if row['revision']!=ref['revision']:raise HTTPException(412,'Travel contract revision changed')
    target=contract_dto(ctx,row)
    source={'kind':'travel-drafts',**target['data']['source_travel']}
    # A frozen contract from an old planning revision may be viewed but this
    # workflow must not silently classify the response against a newer plan.
    plan=travel_get(conn,ctx,UUID(source['id']))
    if not plan or plan['revision']!=source['revision']:raise HTTPException(412,'Linked travel planning revision changed; explicit review required')
    if travel_dto(ctx,plan)['data']!=target['data']['plan_snapshot']:raise HTTPException(409,'Linked travel planning snapshot inconsistent')
    return target,source

def _display(conn,ctx,request,sender,command,uid):
    _authorization(conn,ctx,request,sender,command['sender_revision'],command['validity'],uid)
    provider=_provider(conn,ctx,request,sender,command['sender_revision']);cache=request.app.state.inbox_cache;key=_key(ctx,provider)
    try:
        # Exact projection rendered by this actor; no provider RPC or attachment read.
        displayed=mail_projection(cache.get_body(key,command['validity'],uid))
        if (displayed['uid'],displayed['validity'])!=(uid,command['validity']) or digest(displayed)!=command['display_sha256']:raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'Opened mail content changed; reopen current INBOX message') from None
    return displayed

@router.post('/mail-inbox/{ident}/message/{uid}/travel-response-proposal')
def prepare(ident:UUID,uid:int,payload:Command,request:Request,ctx:AuthContext=Depends(require_context)):
    cfg=request.app.state.db.config
    if not (cfg.mail_associations_pilot and cfg.central_inbox_pilot and cfg.travel_drafts_pilot):raise HTTPException(404,'Travel response proposal unavailable')
    try:command=proposal_request(payload.data)
    except (ValueError,TypeError,KeyError):raise HTTPException(422,'Invalid manual travel response proposal') from None
    with request.app.state.db.connection() as conn:
        # Same scope snapshot for target and sender; no business writes.
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        before=_display(conn,ctx,request,ident,command,uid)
        target,source=_target(conn,ctx,request,command['target'])
        if before!=_display(conn,ctx,request,ident,command,uid):raise HTTPException(409,'Mail content changed')
        try:result=proposal(_scope_view(ctx),str(ident),uid,command,digest(target),source)
        except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid proposal evidence') from None
        return JSONResponse(result,headers={'Cache-Control':'no-store'})
