"""Explicit confirmation mail delivery with a durable no-replay fence.

Scope lock and reservation commit precede SMTP. A missing result is permanently
uncertain until a separate reviewed reconciliation procedure exists.
"""
from datetime import datetime,timezone
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_etag,_scope,lock_scope
from server.db import set_scope
from server.sender_accounts import SenderBinding,_current
from server.confirmation_mail_drafts import _access,_view

router=APIRouter(prefix="/api/v1",tags=["confirmation mail delivery"])
STATES=("accepted","not_sent","unknown")


class SendCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    mail_revision:int=Field(ge=1,lt=9223372036854775807)
    pdf_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    draft_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    sender:SenderBinding
    confirmed:Literal[True]


def digest(view):
    intent={k:view[k] for k in ("archive_id","archive_revision","pdf_sha256","mail_revision","sender","data")}
    return sha256(json.dumps(intent,ensure_ascii=False,separators=(",",":"),sort_keys=True,allow_nan=False).encode("utf-8")).hexdigest()


def blocked_state(conn,ctx,ident):
    row=conn.execute("""SELECT COALESCE(r.state,'unknown') AS state
        FROM confirmation_mail_attempts a LEFT JOIN confirmation_mail_attempt_results r USING(tenant_id,company_id,operation_id)
        WHERE a.tenant_id=%s AND a.company_id=%s AND a.archive_id=%s AND COALESCE(r.state,'unknown')<>'not_sent'
        ORDER BY a.created_at DESC LIMIT 1""",(*_scope(ctx),ident)).fetchone()
    return row["state"] if row else None


def delivery_view(conn,ctx,ident,view):
    blocked=blocked_state(conn,ctx,ident)
    rows=conn.execute("""SELECT a.operation_id,a.mail_revision,a.created_at,COALESCE(r.state,'unknown') AS state,
        d.from_address,d.recipient,d.subject,d.message_id
        FROM confirmation_mail_attempts a JOIN confirmation_mail_attempt_details d USING(tenant_id,company_id,operation_id,actor_id)
        LEFT JOIN confirmation_mail_attempt_results r USING(tenant_id,company_id,operation_id)
        WHERE a.tenant_id=%s AND a.company_id=%s AND a.archive_id=%s AND a.actor_id=%s
        ORDER BY a.created_at DESC,a.operation_id DESC LIMIT 10""",(*_scope(ctx),ident,ctx.user_id)).fetchall()
    history=[{**r,"operation_id":str(r["operation_id"]),"created_at":r["created_at"].isoformat()} for r in rows]
    sender=view["sender"]
    auth=any(sender=={"id":r["id"],"revision":r["revision"]} and r["authorization"]=="authenticated"
                 for r in view["sender_options"])
    enabled=("*" in ctx.permissions or "archive_mail_send.write" in ctx.permissions) and not blocked and view["mail_revision"]>0 and bool(
        view["data"]["recipient"] and view["data"]["subject"].strip() and sender and auth)
    return {"status":"mail_preparation","send_enabled":enabled,"draft_sha256":digest(view),
            "delivery":{"blocked":blocked,"attempts":history}}


def _receipt(conn,ctx,operation,ident,payload):
    row=conn.execute("""SELECT a.archive_id,a.actor_id,a.mail_revision,d.pdf_sha256,d.draft_sha256,d.sender_id,d.sender_revision,d.message_id,
        COALESCE(r.state,'unknown') AS state
        FROM confirmation_mail_attempts a LEFT JOIN confirmation_mail_attempt_details d USING(tenant_id,company_id,operation_id,actor_id)
        LEFT JOIN confirmation_mail_attempt_results r USING(tenant_id,company_id,operation_id)
        WHERE a.tenant_id=%s AND a.company_id=%s AND a.operation_id=%s""",(*_scope(ctx),operation)).fetchone()
    if row is None:return None
    if (str(row["actor_id"]),str(row["archive_id"]),row["mail_revision"],row["pdf_sha256"],row["draft_sha256"],
        str(row["sender_id"]),row["sender_revision"])!=(ctx.user_id,str(ident),payload.mail_revision,payload.pdf_sha256,payload.draft_sha256,payload.sender.id,payload.sender.revision):
        raise HTTPException(409,"Dispatch operation differs")
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"actor_id":ctx.user_id,
            "archive_id":str(ident),"operation_id":str(operation),"mail_revision":row["mail_revision"],
            "draft_sha256":row["draft_sha256"],"message_id":row["message_id"],"state":row["state"]}


def _mime(view,archive,sender,operation):
    pdf=archive["pdf"]
    if not 10<=len(pdf)<=4*1024*1024 or not pdf.startswith(b"%PDF-") or sha256(pdf).hexdigest()!=archive["pdf_sha256"]:
        raise HTTPException(409,"Archive PDF integrity failed")
    message_id="<sortware."+operation.hex+"@felxisuite.invalid>"
    msg=EmailMessage(policy=policy.SMTP)
    msg["From"]=Address(display_name=sender["label"],addr_spec=sender["address"])
    msg["To"]=Address(addr_spec=view["data"]["recipient"])
    msg["Subject"]=view["data"]["subject"]
    msg["Date"]=format_datetime(datetime.now(timezone.utc))
    msg["Message-ID"]=message_id
    msg.set_content(view["data"]["body"])
    msg.add_attachment(pdf,maintype="application",subtype="pdf",filename=archive["number"]+".pdf")
    raw=msg.as_bytes()
    if len(raw)>6*1024*1024:raise HTTPException(422,"Mail too large")
    return raw,message_id


def _store_result(db,ctx,operation,state):
    # A provider result must be recorded even if the initiating session was
    # revoked meanwhile. Scope is the authenticated, committed reservation.
    with db.connection() as conn:
        set_scope(conn,*_scope(ctx))
        conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(ctx.user_id,))
        conn.execute("""INSERT INTO confirmation_mail_attempt_results(tenant_id,company_id,operation_id,state)
          VALUES(%s,%s,%s,%s)""",(*_scope(ctx),operation,state))


@router.post("/followup-drafts/{ident}/confirmation-archive/mail-draft/send")
def dispatch(ident:UUID,payload:SendCommand,request:Request,if_match:str|None=Header(None),
             idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    from server.mail_providers import smtp_send
    try:
        operation=UUID(idempotency_key or "")
        if not operation.int or str(operation)!=idempotency_key:raise ValueError
    except (ValueError,TypeError,AttributeError):raise HTTPException(400,"UUID Idempotency-Key required") from None
    if payload.confirmed is not True:raise HTTPException(422,"Explicit confirmation required")
    db=request.app.state.db;registry=request.app.state.mail_providers
    provider=None;lease=False;committed=False;state="unknown"
    try:
        with db.connection() as conn:
            archive=_access(conn,ctx,request,ident,_etag(if_match))
            _authorize(conn,ctx,request,write=True,permission_prefix="archive_mail_send")
            lock_scope(conn,ctx)
            existing=_receipt(conn,ctx,operation,ident,payload)
            if existing is not None:return JSONResponse(existing,headers={"Cache-Control":"no-store"})
            view=_view(conn,ctx,ident,archive,registry,dispatch_enabled=True)
            if (view["mail_revision"]!=payload.mail_revision or view["pdf_sha256"]!=payload.pdf_sha256 or
                view["draft_sha256"]!=payload.draft_sha256 or view["sender"]!=payload.sender.model_dump()):
                raise HTTPException(412,"Mail draft changed")
            if not view["send_enabled"]:raise HTTPException(409,"Send not authorized or prior delivery unresolved")
            sender=_current(conn,ctx,UUID(payload.sender.id))
            provider=registry.find(ctx,sender)
            if provider is None or not registry.begin_send(provider):raise HTTPException(409,"Sender no longer authenticated or busy")
            lease=True
            raw,message_id=_mime(view,archive,sender,operation)
            conn.execute("""INSERT INTO confirmation_mail_attempts(tenant_id,company_id,operation_id,archive_id,actor_id,mail_revision)
                VALUES(%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),operation,ident,ctx.user_id,payload.mail_revision))
            conn.execute("""INSERT INTO confirmation_mail_attempt_details(tenant_id,company_id,operation_id,actor_id,sender_id,sender_revision,
                from_address,recipient,subject,body,pdf_sha256,draft_sha256,mime_sha256,message_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*_scope(ctx),operation,ctx.user_id,payload.sender.id,payload.sender.revision,sender["address"],
                 view["data"]["recipient"],view["data"]["subject"],view["data"]["body"],payload.pdf_sha256,payload.draft_sha256,sha256(raw).hexdigest(),message_id))
        committed=True
        # The transaction completed. Never send if the scope or sender changed
        # between reservation and transport. No DB locks across SMTP.
        try:
            with db.connection() as conn:
                _authorize(conn,ctx,request,write=True,permission_prefix="archive_mail_send")
                from server.sender_accounts import authorize as authorize_sender
                authorize_sender(conn,ctx,request)
                if registry.find(ctx,_current(conn,ctx,UUID(payload.sender.id))) is not provider:
                    raise HTTPException(409,"Sender changed")
        except HTTPException:
            state="not_sent";_store_result(db,ctx,operation,state);raise
        try:
            state=smtp_send(provider,view["data"]["recipient"],raw)
            if state not in STATES:state="unknown"
        except Exception:
            state="unknown"
        _store_result(db,ctx,operation,state)
        with db.connection() as conn:
            _authorize(conn,ctx,request,write=True,permission_prefix="archive_mail_send")
            conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(ctx.user_id,))
            result=_receipt(conn,ctx,operation,ident,payload)
            if result is None:raise HTTPException(409,"Dispatch result unavailable")
        return JSONResponse(result,headers={"Cache-Control":"no-store"})
    finally:
        if lease:registry.finish_send(provider,state if committed else "not_sent")

def _history_auth(conn,ctx,request):
    from server.followup_drafts import _auth
    from server.sender_accounts import authorize as authorize_sender
    _auth(conn,ctx,request)
    _authorize(conn,ctx,request,permission_prefix="archive_mail_send")
    authorize_sender(conn,ctx,request)


def _history_row(row):
    return {"operation_id":str(row["operation_id"]),"archive_id":str(row["archive_id"]),
            "archive_revision":row["draft_revision"],"archive_number":row["number"],
            "created_at":row["created_at"].isoformat(),"state":row["state"],"from_address":row["from_address"],
            "recipient":row["recipient"],"subject":row["subject"],"message_id":row["message_id"]}


_HISTORY_FIELDS="""SELECT a.operation_id,a.archive_id,a.created_at,c.draft_revision,c.number,
    COALESCE(r.state,'unknown') AS state,d.from_address,d.recipient,d.subject,d.message_id"""
_HISTORY_FROM=""" FROM confirmation_mail_attempts a JOIN confirmation_mail_attempt_details d
    ON (d.tenant_id,d.company_id,d.operation_id,d.actor_id)=(a.tenant_id,a.company_id,a.operation_id,a.actor_id)
    JOIN confirmation_archive c ON (c.tenant_id,c.company_id,c.id)=(a.tenant_id,a.company_id,a.archive_id)
    JOIN followup_drafts f ON (f.tenant_id,f.company_id,f.id)=(a.tenant_id,a.company_id,a.archive_id)
    LEFT JOIN confirmation_mail_attempt_results r ON (r.tenant_id,r.company_id,r.operation_id)=(a.tenant_id,a.company_id,a.operation_id)
    WHERE a.tenant_id=%s AND a.company_id=%s AND a.actor_id=%s"""


def _history_page(ctx,items):
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"actor_id":ctx.user_id,"items":items}


@router.get("/mail-dispatches")
def history_list(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _history_auth(conn,ctx,request)
        rows=conn.execute(_HISTORY_FIELDS+_HISTORY_FROM+" ORDER BY a.created_at DESC,a.operation_id DESC LIMIT 100",(*_scope(ctx),ctx.user_id)).fetchall()
        result=_history_page(ctx,[_history_row(row) for row in rows])
    return JSONResponse(result,headers={"Cache-Control":"no-store"})


@router.get("/mail-dispatches/{operation}")
def history_detail(operation:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _history_auth(conn,ctx,request)
        row=conn.execute(_HISTORY_FIELDS+",d.body,d.pdf_sha256,c.pdf_sha256 AS archive_sha,f.snapshot"+_HISTORY_FROM+" AND a.operation_id=%s",(*_scope(ctx),ctx.user_id,operation)).fetchone()
        if row is None:raise HTTPException(404,"Dispatch not found")
        if row["pdf_sha256"]!=row["archive_sha"]:raise HTTPException(409,"Archive reference differs")
        item={**_history_row(row),"body":row["body"],"pdf_sha256":row["pdf_sha256"],
              "company_profile_revision":row["snapshot"]["company_profile_revision"],"parent_number":row["snapshot"]["parent_number"]}
    return JSONResponse(_history_page(ctx,[item]),headers={"Cache-Control":"no-store"})
