"""Private editable mail preparation for an exact internal confirmation.

Draft routes never submit mail. Delivery is an independently enabled, explicitly confirmed route.
"""
from email.headerregistry import Address
from email.errors import HeaderParseError
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_etag,lock_scope
from server.followup_drafts import _auth
from server.confirmation_archive import read_archive
from server.sender_accounts import SenderBinding,authorize as authorize_sender,visible as visible_senders,check_binding

router=APIRouter(prefix="/api/v1",tags=["confirmation mail preparation"])


class MailText(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    recipient:str=Field(max_length=320)
    subject:str=Field(max_length=240)
    body:str=Field(max_length=20000)

    @field_validator("recipient")
    @classmethod
    def address(cls,value):
        value=value.strip()
        if not value:return ""
        try:
            if any(c.isspace() or ord(c)<32 or ord(c)==127 for c in value):raise ValueError
            addr=Address(addr_spec=value)
            if not addr.username or not addr.domain or addr.addr_spec!=value:raise ValueError
        except (ValueError, HeaderParseError):raise ValueError("Exactly one plain email address required") from None
        return value

    @field_validator("subject","body")
    @classmethod
    def plain(cls,value,info):
        value.encode("utf-8",errors="strict")
        if any((ord(c)<32 and not (info.field_name=="body" and c in "\n\t")) or ord(c)==127 for c in value):
            raise ValueError("Invalid control characters")
        return value


class MailDraftCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    mail_revision:int=Field(ge=0,lt=9223372036854775807)
    pdf_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    data:MailText
    sender:SenderBinding|None=None


def _access(conn,ctx,request,ident,revision):
    _auth(conn,ctx,request)
    _authorize(conn,ctx,request,permission_prefix="resource")
    _authorize(conn,ctx,request,write=True,permission_prefix="archive_mail_draft")
    authorize_sender(conn,ctx,request)
    try:archive=read_archive(conn,ctx,ident,revision=revision)
    except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Archive integrity or revision mismatch") from None
    if archive is None:raise HTTPException(404,"Confirmation archive unavailable")
    return archive


def _initial_recipient(conn,ctx,ident):
    # The historical confirmation snapshot deliberately contains no address
    # for mail delivery. Suggest only the current central customer record
    # when its identity AND revision are still exactly the frozen parent.
    parent=conn.execute("""SELECT p.snapshot FROM followup_drafts f JOIN confirmed_orders p
        ON (p.tenant_id,p.company_id,p.id)=(f.tenant_id,f.company_id,f.parent_id)
        WHERE f.tenant_id=%s AND f.company_id=%s AND f.id=%s""",(*_scope(ctx),ident)).fetchone()
    if not parent:return ""
    data=parent["snapshot"]
    try:customer=UUID(data["customer_id"])
    except (ValueError,TypeError,KeyError):return ""
    row=conn.execute("""SELECT revision,data FROM resource_records
        WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND id=%s""",(*_scope(ctx),customer)).fetchone()
    if not row or row["revision"]!=data.get("customer_revision") or row["data"].get("archiviert"):return ""
    if any(row["data"].get(k)!=v for k,v in data.get("customer_snapshot",{}).items()):return ""
    try:return MailText.address(row["data"].get("email",""))
    except (ValueError,TypeError,AttributeError):return ""


def _view(conn,ctx,ident,archive,providers=None,*,dispatch_enabled=False):
    row=conn.execute("""SELECT revision,recipient,subject,body,sender_id,sender_revision FROM confirmation_mail_drafts
        WHERE tenant_id=%s AND company_id=%s AND archive_id=%s AND actor_id=%s""",(*_scope(ctx),ident,ctx.user_id)).fetchone()
    data=({"recipient":row["recipient"],"subject":row["subject"],"body":row["body"]} if row else
          {"recipient":_initial_recipient(conn,ctx,ident),"subject":"Bestellbestätigung "+archive["number"],"body":"Guten Tag,\n\nim Anhang finden Sie die Bestellbestätigung.\n\nMit freundlichen Grüßen"})
    try: data=MailText.model_validate(data).model_dump()
    except ValueError:raise HTTPException(409,"Invalid saved mail draft") from None
    view={"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"actor_id":ctx.user_id,
            "archive_id":str(ident),"archive_revision":archive["draft_revision"],"archive_number":archive["number"],
            "pdf_sha256":archive["pdf_sha256"],"mail_revision":row["revision"] if row else 0,
            "data":data,"status":"draft_only","send_enabled":False,
            "sender":({"id":str(row["sender_id"]),"revision":row["sender_revision"]} if row and row["sender_id"] else None),
            "sender_options":visible_senders(conn,ctx,active_only=True,providers=providers)}
    if dispatch_enabled:
        from server.confirmation_mail_dispatch import delivery_view
        view.update(delivery_view(conn,ctx,ident,view))
    return view


@router.get("/followup-drafts/{ident}/confirmation-archive/mail-draft")
def get_draft(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        archive=_access(conn,ctx,request,ident,_etag(if_match))
        result=_view(conn,ctx,ident,archive,request.app.state.mail_providers,dispatch_enabled=request.app.state.db.config.confirmation_mail_send_pilot)
    return JSONResponse(result,headers={"Cache-Control":"no-store"})


@router.put("/followup-drafts/{ident}/confirmation-archive/mail-draft")
def put_draft(ident:UUID,payload:MailDraftCommand,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        archive=_access(conn,ctx,request,ident,_etag(if_match))
        if archive["pdf_sha256"]!=payload.pdf_sha256:raise HTTPException(409,"Attachment differs from archive")
        lock_scope(conn,ctx)
        current=_view(conn,ctx,ident,archive,request.app.state.mail_providers,dispatch_enabled=request.app.state.db.config.confirmation_mail_send_pilot)
        if current.get("delivery",{}).get("blocked"):raise HTTPException(409,"Mail delivery already accepted or uncertain")
        data=payload.data.model_dump()
        sender=check_binding(conn,ctx,payload.sender)
        # Exact uncertain retry returns current state; never overwrite another
        # user's newer edit. No operation creates or sends a message.
        if current["mail_revision"]!=payload.mail_revision:
            if current["mail_revision"]==payload.mail_revision+1 and current["data"]==data and current["sender"]==sender:
                return JSONResponse(current,headers={"Cache-Control":"no-store"})
            raise HTTPException(412,"Mail draft revision changed")
        if payload.mail_revision==0:
            conn.execute("""INSERT INTO confirmation_mail_drafts(tenant_id,company_id,archive_id,actor_id,revision,recipient,subject,body,sender_id,sender_revision)
                VALUES(%s,%s,%s,%s,1,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,ctx.user_id,data["recipient"],data["subject"],data["body"],sender["id"] if sender else None,sender["revision"] if sender else None))
        else:
            conn.execute("""UPDATE confirmation_mail_drafts SET revision=revision+1,recipient=%s,subject=%s,body=%s,sender_id=%s,sender_revision=%s,updated_at=clock_timestamp()
                WHERE tenant_id=%s AND company_id=%s AND archive_id=%s AND actor_id=%s""",
                (data["recipient"],data["subject"],data["body"],sender["id"] if sender else None,sender["revision"] if sender else None,*_scope(ctx),ident,ctx.user_id))
        result=_view(conn,ctx,ident,archive,request.app.state.mail_providers,dispatch_enabled=request.app.state.db.config.confirmation_mail_send_pilot)
    return JSONResponse(result,headers={"Cache-Control":"no-store"})
