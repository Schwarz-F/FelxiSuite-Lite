"""Opt-in internal order pilot: immutable confirmation, no issuance or finance."""
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse, Response
from hashlib import sha256
import re
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_etag
from server.confirmed_orders import confirm_order_draft,_dto

router=APIRouter(prefix="/api/v1",tags=["internal order pilot"])


class ConfirmCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    company_revision:int=Field(ge=1,le=9223372036854775807)


@router.post("/order-drafts/{ident}/confirm",status_code=201,
             description="Internally confirm an exact draft, with frozen company profile and internal number. No issuance/payment/stock effect.")
def confirm(ident:UUID,payload:ConfirmCommand,request:Request,if_match:str|None=Header(None),
            idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if not idempotency_key:raise HTTPException(400,"UUID Idempotency-Key required")
    with request.app.state.db.connection() as conn:
        result=confirm_order_draft(conn,ctx,request,draft_id=ident,expected_revision=_etag(if_match),
                                  operation_id=idempotency_key,company_revision=payload.company_revision)
    return JSONResponse(result,status_code=201,headers={"Cache-Control":"no-store"})


@router.get("/order-overview",description="Read one scoped snapshot of active drafts and internally confirmed orders; no issued documents.")
def overview(request:Request,cursor:UUID|None=Query(None),limit:int=Query(100,ge=1,le=250),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        _authorize(conn,ctx,request,permission_prefix="confirmed_order")
        scope=_scope(ctx)
        # Single statement (MVCC): confirmation cannot produce a duplicate
        # or gap between a separately loaded draft/confirmed listing.
        sql="""SELECT * FROM (
             SELECT d.id,d.revision,d.data,NULL::text AS number,NULL::timestamptz AS confirmed_at
               FROM order_drafts d WHERE d.tenant_id=%s AND d.company_id=%s AND NOT d.locked_by_confirmation
             UNION ALL
             SELECT c.id,c.draft_revision+1,c.snapshot,c.number,c.confirmed_at FROM confirmed_orders c
               WHERE c.tenant_id=%s AND c.company_id=%s AND c.snapshot->>'central_confirmation'='true'
             """
        args=(*scope,*scope)
        if request.app.state.db.config.followup_draft_pilot:
            archive_join=""
            archive_data=""
            if request.app.state.db.config.confirmation_archive_pilot:
                archive_join=" LEFT JOIN confirmation_archive ca USING(tenant_id,company_id,id)"
                archive_data=" || jsonb_build_object('archive_number',ca.number,'archive_revision',ca.draft_revision)"
            sql+=" UNION ALL SELECT f.id,COALESCE(d.revision,1),f.snapshot || jsonb_build_object('document_date',COALESCE(d.details,f.initial_details)->>'document_date','draft_details',COALESCE(d.details,f.initial_details)-'deposit_proposals')"+archive_data+",NULL::text,NULL::timestamptz FROM followup_drafts f LEFT JOIN followup_draft_details d USING(tenant_id,company_id,id)"+archive_join+" WHERE f.tenant_id=%s AND f.company_id=%s"
            args+=scope
            if ctx.permits("company_profile.read"):
                _authorize(conn,ctx,request,permission_prefix="company_profile")
                sql+=" UNION ALL SELECT i.id,i.revision,i.data,NULL::text,NULL::timestamptz FROM invoice_drafts i WHERE i.tenant_id=%s AND i.company_id=%s"
                args+=scope
        sql+=") AS combined"
        if cursor is not None:sql+=" WHERE id>%s";args+=(cursor,)
        rows=conn.execute(sql+" ORDER BY id LIMIT %s",(*args,limit+1)).fetchall()
        items=[]
        for row in rows[:limit]:
            data=row["data"]
            if row["number"] is not None:
                if (data.get("status")!="confirmed_internal" or data.get("kind")!="Bestellung"
                        or data.get("number")!=row["number"] or data.get("central_confirmation") is not True
                        or data.get("external_issuance") is not False or data.get("stock_effect") is not False):
                    raise HTTPException(409,"Invalid stored internal confirmation")
                # Overview exposes only required immutable display attributes.
                data={"status":"confirmed_internal","number":row["number"],"confirmed_at":row["confirmed_at"].isoformat(),
                      "customer_snapshot":{k:data["customer_snapshot"][k] for k in ("name","kundennr")},
                      "totals":{k:data["totals"][k] for k in ("gross","currency")},
                      "company_profile_revision":data["company_profile_revision"],
                      "external_issuance":data["external_issuance"],"stock_effect":data["stock_effect"]}
            elif data.get("status")=="invoice_draft":
                from server.invoice_drafts import _dto as invoice_dto
                checked=invoice_dto({**row,"customer_id":data["customer_id"]})["data"]
                data={k:checked[k] for k in ("status","kind","company_profile_revision","external_issuance","stock_effect")}
                data["document_date"]=checked["details"].get("document_date")
                data["customer_snapshot"]={k:checked["customer_snapshot"][k] for k in ("name","kundennr")}
                data["totals"]={k:checked["totals"][k] for k in ("gross","currency")}
            elif data.get("status")=="followup_draft":
                if data.get("kind")=="Rechnung":
                    from server.followup_details import invoice_amounts
                    try:data=invoice_amounts(data,data["draft_details"])
                    except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Invalid invoice amounts") from None
                data={k:data[k] for k in ("status","kind","parent_id","parent_revision","parent_number","company_profile_revision","external_issuance","stock_effect","totals","document_date")}
                data["customer_snapshot"]={k:row["data"]["customer_snapshot"][k] for k in ("name","kundennr")}
                archive_no=row["data"].get("archive_number")
                if archive_no is not None:
                    if data["kind"]!="Bestellbestätigung" or row["data"].get("archive_revision")!=row["revision"]:
                        raise HTTPException(409,"Invalid archived follow-up overview")
                    data["archive_number"]=archive_no
                if data["totals"] is not None:data["totals"]={k:data["totals"][k] for k in ("gross","currency")}
            items.append({"id":str(row["id"]),"revision":row["revision"],"data":data})
        return {"items":items,"next_cursor":items[-1]["id"] if len(rows)>limit else None}


@router.get("/confirmed-orders/{ident}",description="Read the frozen internal order snapshot; no edit or issuance.")
def confirmed_order(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="confirmed_order")
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        _authorize(conn,ctx,request,permission_prefix="company_profile")
        row=conn.execute("""SELECT id,draft_revision,operation_id,number,snapshot,confirmed_at FROM confirmed_orders
                   WHERE tenant_id=%s AND company_id=%s AND id=%s AND snapshot->>'central_confirmation'='true'""",
                  (*_scope(ctx),ident)).fetchone()
        if not row:raise HTTPException(404,"Confirmed order unavailable")
        return _dto(row)


@router.get("/confirmed-orders/{ident}/preview", response_class=Response,
            responses={200:{"content":{"application/pdf":{}}}},
            description="Read-only PDF from immutable internal confirmation; no official output.")
def confirmed_preview(ident:UUID,request:Request,if_match:str|None=Header(None),
                      ctx:AuthContext=Depends(require_context)):
    from server.company_profiles import document_company_data
    from server.orders import OrderDraftData
    from server.draft_preview import render_draft_preview,PreviewUnavailable
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        for permission in ("confirmed_order","order_draft","company_profile"):
            _authorize(conn,ctx,request,permission_prefix=permission)
        row=conn.execute("""SELECT id,draft_revision,number,snapshot,confirmed_at FROM confirmed_orders
             WHERE tenant_id=%s AND company_id=%s AND id=%s AND snapshot->>'central_confirmation'='true'""",
             (*_scope(ctx),ident)).fetchone()
        if row is None:raise HTTPException(404,"Confirmed order unavailable")
        if revision!=row["draft_revision"]+1:raise HTTPException(412,"Confirmed order revision changed")
        saved=row["snapshot"]
        try:
            if (saved.get("status")!="confirmed_internal" or saved.get("kind")!="Bestellung"
                or saved.get("central_confirmation") is not True or saved.get("number")!=row["number"]
                or saved.get("external_issuance") is not False or saved.get("stock_effect") is not False
                or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6,}",row["number"])):
                raise ValueError("Invalid status")
            cr=saved["company_profile_revision"]
            if type(cr) is not int or cr<1:raise ValueError("Invalid company revision")
            company=document_company_data(saved["company_profile_snapshot"])
            if not company["adresse_zeilen"]:raise ValueError("Missing address")
            data={key:saved[key] for key in ("customer_id","customer_revision","customer_snapshot",
                  "lines","note","totals")}
            # Validate the frozen draft structure, never consult changed master data.
            OrderDraftData.model_validate({**data,"status":"draft"})
            from server.document_issuer import preserve
            preserve(saved,data)
            if not 1<=len(data["lines"])<=100:raise ValueError("Invalid position count")
            confirmed={"number":row["number"],"confirmed_at":row["confirmed_at"].isoformat()}
        except (ValueError,TypeError,KeyError,AttributeError):
            raise HTTPException(409,"Invalid stored confirmation") from None
    try:
        pdf=render_draft_preview(company,data,row["draft_revision"],cr,confirmed=confirmed)
    except (PreviewUnavailable,ValueError,TypeError,KeyError,ArithmeticError):
        raise HTTPException(422,"Complete confirmed preview cannot be rendered") from None
    except ImportError:
        raise HTTPException(503,"Preview renderer unavailable") from None
    return Response(pdf,media_type="application/pdf",headers={
        "Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),
        "X-Company-Profile-Revision":str(cr),"X-Content-SHA256":sha256(pdf).hexdigest(),
        "X-Internal-Order-Number":confirmed["number"],"X-Confirmed-At":confirmed["confirmed_at"],
        "X-Tenant-Id":str(ctx.tenant_id),"X-Company-Id":str(ctx.company_id),
        "Content-Disposition":'inline; filename="Interner-Auftragsstand.pdf"'})


def _confirmed_attachments(conn,ctx,ident,revision):
    from server.attachments import _filename,MAX_DRAFT_FILES,MAX_DRAFT_BYTES,MAX_FILE
    row=conn.execute("""SELECT draft_revision,snapshot FROM confirmed_orders
             WHERE tenant_id=%s AND company_id=%s AND id=%s AND snapshot->>'central_confirmation'='true'""",
             (*_scope(ctx),ident)).fetchone()
    if row is None:raise HTTPException(404,"Confirmed order unavailable")
    if row["draft_revision"]+1!=revision:raise HTTPException(412,"Confirmed order revision changed")
    saved=row["snapshot"]
    records=saved.get("attachments")
    if (saved.get("status")!="confirmed_internal" or saved.get("central_confirmation") is not True
            or saved.get("external_issuance") is not False or type(records) is not list or len(records)>MAX_DRAFT_FILES):
        raise HTTPException(409,"Invalid confirmed attachment snapshot")
    # Use only immutable links and frozen filenames, not an editable draft list.
    linked=conn.execute("""SELECT a.attachment_id AS id,a.sha256,b.size FROM confirmed_order_attachments a
           JOIN draft_attachment_blobs b USING(tenant_id,company_id,sha256)
           WHERE a.tenant_id=%s AND a.company_id=%s AND a.order_id=%s LIMIT %s""",
           (*_scope(ctx),ident,MAX_DRAFT_FILES+1)).fetchall()
    try:
        frozen={}
        for meta in records:
            if (type(meta) is not dict or set(meta)!={"id","filename","sha256","size","attached_at"}
                or str(UUID(meta["id"]))!=meta["id"] or _filename(meta["filename"])!=meta["filename"]
                or not re.fullmatch(r"[a-f0-9]{64}",meta["sha256"])
                or type(meta["size"]) is not int or not 1<=meta["size"]<=MAX_FILE
                or type(meta["attached_at"]) is not str or meta["id"] in frozen):
                raise ValueError
            frozen[meta["id"]]=meta
        if sum(m["size"] for m in frozen.values())>MAX_DRAFT_BYTES:raise ValueError
        if {str(r["id"]):(r["sha256"],r["size"]) for r in linked}!={k:(v["sha256"],v["size"]) for k,v in frozen.items()}:
            raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,HTTPException):
        raise HTTPException(409,"Invalid confirmed attachment link") from None
    return frozen


@router.get("/confirmed-orders/{ident}/attachments",description="Read only frozen internal attachment metadata.")
def confirmed_attachments(ident:UUID,request:Request,if_match:str|None=Header(None),
                          ctx:AuthContext=Depends(require_context)):
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        for permission in ("confirmed_order","order_draft","company_profile"):
            _authorize(conn,ctx,request,permission_prefix=permission)
        links=_confirmed_attachments(conn,ctx,ident,revision)
        return JSONResponse({"order_id":str(ident),"revision":revision,"items":list(links.values()),
                             "tenant_id":ctx.tenant_id,"company_id":ctx.company_id},
                            headers={"Cache-Control":"no-store"})


@router.get("/confirmed-orders/{ident}/attachments/{attachment_id}",response_class=Response,
            responses={200:{"content":{"application/octet-stream":{"schema":{"type":"string","format":"binary"}}}}},
            description="Download exact immutable internal attachment, without rendering or mutation.")
def confirmed_attachment(ident:UUID,attachment_id:UUID,request:Request,if_match:str|None=Header(None),
                         ctx:AuthContext=Depends(require_context)):
    from server.attachments import _disposition
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        for permission in ("confirmed_order","order_draft","company_profile"):
            _authorize(conn,ctx,request,permission_prefix=permission)
        links=_confirmed_attachments(conn,ctx,ident,revision)
        meta=links.get(str(attachment_id))
        if meta is None:raise HTTPException(404,"Attachment not found")
        blob=conn.execute("""SELECT size,content FROM draft_attachment_blobs
                 WHERE tenant_id=%s AND company_id=%s AND sha256=%s""",
                 (*_scope(ctx),meta["sha256"])).fetchone()
        if blob is None:raise HTTPException(409,"Stored attachment missing")
        content=bytes(blob["content"])
        if len(content)!=meta["size"] or blob["size"]!=meta["size"] or sha256(content).hexdigest()!=meta["sha256"]:
            raise HTTPException(503,"Stored attachment integrity verification failed")
        return Response(content,media_type="application/octet-stream",headers={
            "Content-Disposition":_disposition(meta["filename"]),"X-Content-Type-Options":"nosniff",
            "Content-Security-Policy":"default-src 'none'; sandbox","Cache-Control":"no-store",
            "X-Attachment-SHA256":meta["sha256"]})
