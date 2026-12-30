"""Standalone central invoice drafts, deliberately no issue/book/pay endpoint."""
from hashlib import sha256
from uuid import UUID
import json
from fastapi import APIRouter,Body,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse,Response
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_etag,lock_scope
from server.orders import _command,_snapshot,_revision,_uuid,_master,_catalog_decimal,_CUSTOMER_FIELDS,_PRODUCT_FIELDS,_MAX_UNIT
from server.followup_details import normalize_details,invoice_amounts,normalize_invoice_lines,invoice_position_snapshot,extended_invoice_amounts
from server.company_profiles import _get,document_company_data
from server.document_issuer import capture,preserve
from core import invoice_draft_deposits as deposits

router=APIRouter(prefix="/api/v1",tags=["standalone invoice drafts"])

def _auth(conn,ctx,request,*,write=False):
    for permission in ("order_draft","confirmed_order","company_profile"):_authorize(conn,ctx,request,permission_prefix=permission)
    if write:
        _authorize(conn,ctx,request,write=True,permission_prefix="order_draft")
        _authorize(conn,ctx,request,write=True,permission_prefix="confirmed_order")
        _authorize(conn,ctx,request)


def _parse(payload,create):
    if type(payload) is not dict or set(payload)!=({"id","data"} if create else {"data"}):raise HTTPException(422,"Invalid invoice command")
    raw=payload["data"]
    if type(raw) is not dict or not {"details","company_revision"}<=set(raw):raise HTTPException(422,"Invoice metadata required")
    try:details=normalize_details("Rechnung",raw["details"])
    except ValueError as exc:raise HTTPException(422,str(exc)) from None
    cr=_revision(raw["company_revision"])
    raw_command={k:v for k,v in raw.items() if k not in ("details","company_revision",deposits.FIELD)}
    # Old command signatures and immutable legacy snapshots stay replayable.
    legacy_fields={"product_id","product_revision","quantity","art"}
    raw_lines=raw_command.get("lines")
    extended=type(raw_lines) is list and any(type(line) is dict and set(line)-legacy_fields for line in raw_lines)
    if not extended:
        ident,command=_command({**payload,"data":raw_command},create)
        if any(line.get("art") not in ("Ware","Dienstleistung") for line in command["lines"]):raise HTTPException(422,"Explicit position kinds required")
    else:
        if set(raw_command)-{"customer_id","customer_revision","lines","note"} or not {"customer_id","customer_revision","lines"}<=set(raw_command):raise HTTPException(422,"Invalid invoice command")
        try:
            lines=normalize_invoice_lines(raw_lines)
            note=raw_command.get("note","")
            if type(note) is not str or len(note)>8000 or "\x00" in note:raise ValueError("Invalid note")
            note.encode("utf-8")
        except (ValueError,TypeError,ArithmeticError,UnicodeError) as exc:raise HTTPException(422,str(exc)) from None
        ident=_uuid(payload["id"]) if create else None
        command={"customer_id":_uuid(raw_command["customer_id"]),"customer_revision":_revision(raw_command["customer_revision"]),"lines":lines,"note":note.strip(),"calculation_version":2}
    if deposits.FIELD in raw:
        try:command[deposits.FIELD]=deposits.normalize(raw[deposits.FIELD])
        except (ValueError,TypeError,ArithmeticError,UnicodeError) as exc:raise HTTPException(422,str(exc)) from None
    return ident,command,cr,details


def _extended_snapshot(conn,ctx,command):
    from decimal import Decimal
    customer=_master(conn,ctx,"customers",command["customer_id"],command["customer_revision"])
    if customer.get("archiviert"):raise HTTPException(422,"Archived customer unavailable")
    lines=[]
    for raw in command["lines"]:
        catalog=None
        if raw["position_type"]=="catalog":
            product=_master(conn,ctx,"products",raw["product_id"],raw["product_revision"])
            if product.get("aktiv") is False or product.get("steuer_umschaltbar") is True:raise HTTPException(422,"Inactive or variable-tax product is not supported")
            price=_catalog_decimal(product,"vk_preis",_MAX_UNIT);tax=_catalog_decimal(product,"mwst",Decimal(100))
            catalog={k:product[k] for k in _PRODUCT_FIELDS if k in product}
            catalog.update(unit_gross=format(price.normalize(),"f"),tax_rate=format(tax.normalize(),"f"))
        try:lines.append(invoice_position_snapshot(raw,catalog))
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Invalid invoice position") from None
    return {**command,"customer_snapshot":{k:customer[k] for k in _CUSTOMER_FIELDS if k in customer},"lines":lines}


def _row(conn,ctx,ident):
    return conn.execute("SELECT id,revision,data,customer_id FROM invoice_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()


def _dto(row):
    data=row["data"]
    try:
        if data.get("status")!="invoice_draft" or data.get("kind")!="Rechnung" or type(data["company_profile_revision"]) is not int or data["company_profile_revision"]<1 or data["external_issuance"] is not False or data["stock_effect"] is not False or any(k in data for k in ("number","parent_id","parent_number","parent_revision","archive_number")):
            raise ValueError
        if normalize_details("Rechnung",data["details"])!=data["details"]:raise ValueError
        if data["customer_id"]!=str(row["customer_id"]):raise ValueError
        if data.get("calculation_version") not in (None,2):raise ValueError
        checked=extended_invoice_amounts(data,data["details"]) if data.get("calculation_version")==2 else invoice_amounts(data,data["details"])
        if checked!=data:raise ValueError
        deposits.validate_snapshot(data)
    except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Invalid stored invoice draft") from None
    return {"id":str(row["id"]),"revision":row["revision"],"data":data}


def _event(conn,ctx,ident,revision,action):
    conn.execute("INSERT INTO order_draft_cursor(tenant_id,company_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",_scope(ctx))
    cursor=conn.execute("UPDATE order_draft_cursor SET cursor=cursor+1 WHERE tenant_id=%s AND company_id=%s RETURNING cursor",_scope(ctx)).fetchone()["cursor"]
    conn.execute("INSERT INTO invoice_draft_events(tenant_id,company_id,cursor,actor_id,record_id,revision,action) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),cursor,ctx.user_id,ident,revision,action))


def _mutate(request,ctx,ident,revision,command,cr,details,key):
    try:
        operation=UUID(key or "")
        if not operation.int:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUID Idempotency-Key required") from None
    create=revision is None
    if create and UUID(ident).version!=4:raise HTTPException(422,"New invoice draft requires UUIDv4")
    fingerprint=sha256(json.dumps([str(ident),revision,command,cr,details],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT request_hash,response,status FROM invoice_draft_commands WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s",(*_scope(ctx),ctx.user_id,operation)).fetchone()
        if prior:
            if prior["request_hash"]!=fingerprint:raise HTTPException(409,"Operation already used")
            return JSONResponse(prior["response"],status_code=prior["status"],headers={"Cache-Control":"no-store"})
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered identity cannot be used as invoice draft")
        current=_row(conn,ctx,ident)
        if create:
            if current or conn.execute("SELECT 1 FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone() or conn.execute("SELECT 1 FROM followup_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Existing document identity")
        else:
            if not current:raise HTTPException(404,"Invoice draft unavailable")
            if current["revision"]!=revision:raise HTTPException(412,"Invoice draft revision changed")
            _dto(current)
        profile=_get(conn,ctx)
        if profile["revision"]!=cr:raise HTTPException(412,"Company profile revision changed")
        try:company=document_company_data(profile["data"])
        except (ValueError,KeyError,TypeError):raise HTTPException(422,"Valid company profile required") from None
        try:proposals=deposits.for_write(command,current["data"] if current else None,command["customer_id"])
        except (ValueError,TypeError,UnicodeError,ArithmeticError) as exc:raise HTTPException(422,str(exc)) from None
        original_command={k:v for k,v in command.items() if k!=deposits.FIELD}
        expanded=command.get("calculation_version")==2
        data=_extended_snapshot(conn,ctx,original_command) if expanded else _snapshot(conn,ctx,original_command)
        if proposals:data[deposits.FIELD]=proposals
        data.update(status="invoice_draft",kind="Rechnung",company_profile_snapshot=company,company_profile_revision=cr,details=details,external_issuance=False,stock_effect=False)
        if create:data["issuer"]=capture(conn,ctx)
        else:preserve(current["data"],data)
        try:data=extended_invoice_amounts(data,details) if expanded else invoice_amounts(data,details)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Invalid invoice calculation") from None
        if create:
            row=conn.execute("INSERT INTO invoice_drafts(tenant_id,company_id,id,customer_id,revision,data) VALUES(%s,%s,%s,%s,1,%s) RETURNING id,revision,data,customer_id",(*_scope(ctx),ident,command["customer_id"],Jsonb(data))).fetchone()
        else:
            if revision>=9223372036854775807:raise HTTPException(409,"Revision exhausted")
            row=conn.execute("UPDATE invoice_drafts SET customer_id=%s,revision=revision+1,data=%s,updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s AND id=%s AND revision=%s RETURNING id,revision,data,customer_id",(command["customer_id"],Jsonb(data),*_scope(ctx),ident,revision)).fetchone()
            if not row:raise HTTPException(412,"Invoice draft revision changed")
            conn.execute("DELETE FROM invoice_draft_products WHERE tenant_id=%s AND company_id=%s AND invoice_id=%s",(*_scope(ctx),ident))
        for i,line in enumerate(command["lines"],1):
            if line.get("position_type","catalog")=="catalog":conn.execute("INSERT INTO invoice_draft_products(tenant_id,company_id,invoice_id,line_no,product_id) VALUES(%s,%s,%s,%s,%s)",(*_scope(ctx),ident,i,line["product_id"]))
        result=_dto(row);status=201 if create else 200
        _event(conn,ctx,ident,row["revision"],"create" if create else "update")
        conn.execute("INSERT INTO invoice_draft_commands(tenant_id,company_id,actor_id,command_key,request_hash,response,status) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ctx.user_id,operation,fingerprint,Jsonb(result),status))
        return JSONResponse(result,status_code=status,headers={"Cache-Control":"no-store"})


@router.post("/invoice-drafts",status_code=201)
def create(request:Request,payload:dict=Body(...),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    ident,command,cr,details=_parse(payload,True)
    return _mutate(request,ctx,ident,None,command,cr,details,idempotency_key)


@router.put("/invoice-drafts/{ident}")
def edit(ident:UUID,request:Request,payload:dict=Body(...),if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    _,command,cr,details=_parse(payload,False)
    return _mutate(request,ctx,ident,_etag(if_match),command,cr,details,idempotency_key)


@router.get("/invoice-drafts/{ident}")
def get(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        row=_row(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Invoice draft unavailable")
        return JSONResponse(_dto(row),headers={"Cache-Control":"no-store"})


@router.get("/invoice-drafts/{ident}/preflight")
def preflight(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    from server.followup_preflight import preflight_report
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        _auth(conn,ctx,request)
        row=_row(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Invoice draft unavailable")
        record=_dto(row)
        if record["revision"]!=revision:raise HTTPException(412,"Invoice draft revision changed")
        if record["data"].get(deposits.FIELD):raise HTTPException(409,"Unbooked deposit proposals require separate settlement review")
        return preflight_report(conn,ctx,ident,revision,record,design_enabled=request.app.state.db.config.document_design_pilot)


@router.get("/invoice-drafts/{ident}/preview",response_class=Response,responses={200:{"content":{"application/pdf":{}}}})
def preview(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    from server.draft_preview import render_draft_preview,PreviewUnavailable
    from server.document_designs import resolve_binding_snapshot,_binding_rows
    revision=_etag(if_match);central=request.app.state.db.config.document_design_pilot
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_row(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Invoice draft unavailable")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered identity cannot be used as invoice draft")
        record=_dto(row);data=record["data"]
        if revision!=record["revision"]:raise HTTPException(412,"Invoice draft revision changed")
        company=document_company_data(data["company_profile_snapshot"]);cr=data["company_profile_revision"]
        resolved=resolve_binding_snapshot(conn,ctx,"invoice") if central else None
    headers={"X-Preview-Render":"standard","X-Design-Binding-Revision":"0"}
    try:
        if resolved and resolved["binding"]["revision"]:
            from server.design_render_process import render_bound_preview,RenderBusy
            try:pdf=render_bound_preview(data,resolved)
            except RenderBusy:raise HTTPException(503,"Preview renderer busy") from None
            headers={"X-Preview-Render":"central","X-Design-Binding-Revision":str(resolved["binding"]["revision"]),"X-Template-SHA256":resolved["template"]["sha256"],"X-Output-SHA256":resolved["output"]["sha256"]}
        else:pdf=render_draft_preview(company,data,revision,cr,followup={"kind":"Rechnung"})
    except (PreviewUnavailable,ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Complete invoice draft preview cannot be rendered") from None
    except ImportError:raise HTTPException(503,"Preview renderer unavailable") from None
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_row(conn,ctx,ident)
        if row is None or row["revision"]!=revision:raise HTTPException(412,"Invoice draft revision changed while rendering")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered identity cannot be used as invoice draft")
        if central:
            binding=_binding_rows(conn,ctx).get("invoice")
            if (binding["revision"] if binding else 0)!=resolved["binding"]["revision"]:raise HTTPException(412,"Design binding changed while rendering")
    return Response(pdf,media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(cr),"X-Content-SHA256":sha256(pdf).hexdigest(),"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Followup-Kind":"invoice","Content-Disposition":'inline; filename="Rechnungsentwurf.pdf"',**headers})
