"""Explicit public Mail-as-PDF attachment to an existing unissued order draft.

Uses already-open, actor-partitioned inbox cache only. Never fetches mail,
reads local files, changes mailbox state or sends/exports a document. The
ordinary draft attachment transaction stores only the generated PDF bytes.
"""
from base64 import b64encode
from hashlib import sha256
import json,re
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from psycopg.errors import UniqueViolation
from pydantic import BaseModel,ConfigDict,Field,field_validator
from server.auth import AuthContext,require_context
from server.resources import _authorize,_etag,_idempotency,lock_scope
from server.central_inbox import _provider,_key,_scope_view,UINT,_public_reference_hash
from server.attachments import MAX_FILE,_parent,_prior_attachment,_store_locked_attachment,DraftAttachmentResult
from server.mail_public_pdf_render import validate_snapshot,snapshot_sha256,pdf_bytes,PublicMailPDFError

router=APIRouter(prefix="/api/v1",tags=["explicit public mail PDF attachments"])
_DIGEST=re.compile(r"[0-9a-f]{64}\Z")


def _digest(value):return type(value) is str and bool(_DIGEST.fullmatch(value))


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    sender_revision:int=Field(ge=1,lt=2**63)
    validity:int=Field(ge=1,le=UINT)
    folder:Literal["INBOX"]
    public_intent:Literal[True]
    order_id:str
    attachment_id:str
    source_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    pdf_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    pdf_size:int=Field(ge=1,le=MAX_FILE)

    @field_validator("order_id","attachment_id")
    @classmethod
    def _identity(cls,value):
        ident=UUID(value)
        if str(ident)!=value or not ident.int:raise ValueError("Invalid draft attachment identity")
        return value

    @field_validator("public_intent",mode="before")
    @classmethod
    def _confirmation(cls,value):
        if value is not True:raise ValueError("Explicit public attachment confirmation required")
        return value


def _authorization(conn,ctx,request,ident,revision,uid,*,write=False):
    if not ident.int or not 1<=uid<=UINT:raise HTTPException(422,"Invalid message identity")
    _authorize(conn,ctx,request,permission_prefix="mail_public_pdf",write=write)
    _authorize(conn,ctx,request,write=True,permission_prefix="order_draft")
    return _provider(conn,ctx,request,ident,revision)


def _cached_projection(request,ctx,provider,validity,uid):
    cache=request.app.state.inbox_cache;key=_key(ctx,provider)
    headers=cache.get(key);body=cache.get_body(key,validity,uid)
    reference=next((x for x in headers["messages"] if x["uid"]==uid),None)
    if headers["stale"] or headers["validity"]!=validity or not reference or not body or body.get("uid")!=uid or body.get("validity")!=validity:
        raise HTTPException(409,"Open message from current INBOX before public attachment")
    current=body.get("_public_pdf")
    if current is None:raise HTTPException(422,"No complete supported plain-text mail available for public PDF")
    try:
        if type(current) is not dict or set(current)!={"source_sha256","reference_sha256","snapshot_sha256","snapshot"} or not all(_digest(current[k]) for k in ("source_sha256","reference_sha256","snapshot_sha256")) or current["reference_sha256"]!=_public_reference_hash(reference):raise ValueError
        snapshot=validate_snapshot(current["snapshot"])
        if snapshot_sha256(snapshot)!=current["snapshot_sha256"]:raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,"Selected mail content or headers changed; reopen preview") from None
    return {**current,"snapshot":snapshot}


def _render(snapshot):
    try:return pdf_bytes(snapshot)
    except PublicMailPDFError:raise HTTPException(422,"Mail cannot be represented completely as passive PDF") from None


def _filename(digest):return "E-Mail-Anlage-"+digest[:16]+".pdf"


@router.get("/mail-inbox/{ident}/message/{uid}/public-pdf")
def preview(ident:UUID,uid:int,request:Request,sender_revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),folder:Literal["INBOX"]="INBOX",ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        provider=_authorization(conn,ctx,request,ident,sender_revision,uid)
        projection=_cached_projection(request,ctx,provider,validity,uid)
        content=_render(projection["snapshot"]);digest=sha256(content).hexdigest()
        if _authorization(conn,ctx,request,ident,sender_revision,uid) is not provider or _cached_projection(request,ctx,provider,validity,uid)!=projection:
            raise HTTPException(409,"Selected mail changed; reopen preview")
        return JSONResponse({**_scope_view(ctx),"sender_id":str(ident),"sender_revision":sender_revision,"folder":folder,"validity":validity,"uid":uid,
            "source_sha256":projection["source_sha256"],"snapshot_sha256":projection["snapshot_sha256"],"snapshot":projection["snapshot"],
            "filename":_filename(digest),"pdf_sha256":digest,"pdf_size":len(content),"content_base64":b64encode(content).decode("ascii")},headers={"Cache-Control":"no-store"})


@router.post("/mail-inbox/{ident}/message/{uid}/public-pdf/attachment",status_code=201,response_model=DraftAttachmentResult)
def attach(ident:UUID,uid:int,payload:Command,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision,key=_etag(if_match),_idempotency(idempotency_key)
    if not 1<=revision<2**63-1:raise HTTPException(422,"Existing draft revision required")
    order=UUID(payload.order_id)
    # The source identities and exact rendered bytes are part of the ordinary
    # scoped command hash. No private message text or raw MIME is written there.
    fingerprint=sha256(json.dumps(["mail-public-pdf",str(ident),uid,revision,payload.model_dump()],sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    try:
        with request.app.state.db.connection() as conn:
            _authorize(conn,ctx,request,permission_prefix="mail_public_pdf",write=True)
            _authorize(conn,ctx,request,write=True,permission_prefix="order_draft")
            lock_scope(conn,ctx)
            provider=_authorization(conn,ctx,request,ident,payload.sender_revision,uid,write=True)
            current=_parent(conn,ctx,order,write=True)
            # Exact committed replay is safe even if the bounded mail preview
            # expired; current mailbox/target permission still mandatory.
            prior=_prior_attachment(conn,ctx,key,fingerprint)
            if prior is not None:return prior
            if current["locked_by_confirmation"]:raise HTTPException(409,"Draft already internally confirmed")
            if current["revision"]!=revision:raise HTTPException(412,"Draft revision changed")
            projection=_cached_projection(request,ctx,provider,payload.validity,uid)
            if (projection["source_sha256"],projection["snapshot_sha256"])!=(payload.source_sha256,payload.snapshot_sha256):raise HTTPException(412,"Mail PDF preview changed")
            content=_render(projection["snapshot"]);digest=sha256(content).hexdigest()
            if (len(content),digest)!=(payload.pdf_size,payload.pdf_sha256):raise HTTPException(412,"Mail PDF bytes changed")
            # The account and actor-partitioned selection are still current
            # after CPU-bounded rendering. No implicit IMAP/SMTP call is made.
            if _authorization(conn,ctx,request,ident,payload.sender_revision,uid,write=True) is not provider or _cached_projection(request,ctx,provider,payload.validity,uid)!=projection:
                raise HTTPException(409,"Selected mail changed; reopen preview")
            return _store_locked_attachment(conn,ctx,order,current,payload.attachment_id,_filename(digest),content,digest,key,revision,fingerprint)
    except UniqueViolation:raise HTTPException(409,"Attachment or draft command already exists") from None
