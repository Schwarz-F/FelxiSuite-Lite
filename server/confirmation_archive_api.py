"""Explicit opt-in archive pilot: immutable numbered confirmation, no external delivery."""
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse,Response
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_etag,_scope,lock_scope
from server.followup_drafts import _auth,_dto,_get_frozen
from server.confirmation_archive import prepare_archive,read_archive
from server.numbering import NumberAllocationConflict
from server.design_render_process import RenderUnavailable,RenderBusy
from server.orders import _event

router=APIRouter(prefix="/api/v1",tags=["confirmation archive pilot"])


class ArchiveCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    binding_revision:int=Field(ge=1,le=9223372036854775807)
    template_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    output_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")


def _metadata(ctx,result):
    return {**{k:v for k,v in result.items() if k!="pdf"},
            "tenant_id":ctx.tenant_id,"company_id":ctx.company_id,
            "status":"archived_internal","external_issuance":False,"stock_effect":False,
            "financial_effect":False}


def _operation(value):
    try:
        ident=UUID(value or "")
        if not ident.int:raise ValueError
        return ident
    except (ValueError,TypeError):raise HTTPException(400,"UUID Idempotency-Key required") from None


@router.post("/followup-drafts/{ident}/confirmation-archive",status_code=201,
             description="Archive exact numbered Bestellbestätigung internally. No stock, payment, mail, or external delivery.")
def archive(ident:UUID,payload:ArchiveCommand,request:Request,if_match:str|None=Header(None),
            idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_etag(if_match);operation=_operation(idempotency_key)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True)
        # Independent permission check: only the current owner/admin wildcard
        # permits this operation. Recheck active membership server-side.
        _authorize(conn,ctx,request,write=True,permission_prefix="confirmation_archive")
        lock_scope(conn,ctx)
        exists=conn.execute("""SELECT 1 FROM confirmation_archive WHERE tenant_id=%s AND company_id=%s AND id=%s""",(*_scope(ctx),ident)).fetchone()
        record=_dto(_get_frozen(conn,ctx,ident))
        if record["revision"]!=revision:raise HTTPException(412,"Follow-up revision mismatch")
        if record["data"]["kind"]!="Bestellbestätigung":raise HTTPException(422,"Confirmation only")
        try:
            result=prepare_archive(conn,ctx,ident,revision=revision,operation_id=operation,**payload.model_dump())
        except RenderBusy:raise HTTPException(503,"Renderer busy") from None
        except RenderUnavailable:raise HTTPException(422,"Exact confirmation cannot be rendered") from None
        except NumberAllocationConflict:raise HTTPException(409,"Number or archive operation conflicts") from None
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Draft, archive or design binding mismatch") from None
        if not exists:
            _event(conn,ctx,UUID(record["data"]["parent_id"]),revision,"followup",followup_id=ident)
        body=_metadata(ctx,result)
    # Never disclose a candidate whose outer commit failed.
    return JSONResponse(body,status_code=201,headers={"Cache-Control":"no-store"})


def _read(ident,request,if_match,ctx):
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        try:result=read_archive(conn,ctx,ident,revision=revision)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Archive integrity or revision mismatch") from None
        if result is None:raise HTTPException(404,"Confirmation archive unavailable")
        return result


@router.get("/followup-drafts/{ident}/confirmation-archive")
def archive_metadata(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    result=_read(ident,request,if_match,ctx)
    return JSONResponse(_metadata(ctx,result),headers={"Cache-Control":"no-store"})


@router.get("/followup-drafts/{ident}/confirmation-archive/pdf",response_class=Response,
            responses={200:{"content":{"application/pdf":{}}}})
def archive_pdf(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    result=_read(ident,request,if_match,ctx)
    return Response(result["pdf"],media_type="application/pdf",headers={
        "Cache-Control":"no-store","ETag":f'"{result["draft_revision"]}"',
        "X-Content-SHA256":result["pdf_sha256"],"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,
        "X-Draft-Id":str(ident),"X-Archive-Number":result["number"],"X-Design-Binding-Revision":str(result["binding_revision"]),
        "Content-Disposition":'inline; filename="Bestellbestaetigung.pdf"'})
