"""Company-scoped append-only native document designs and exact type assignments."""
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.portable_design import validate_design,design_hash,TYPE_CODES,BASE_TYPE_CODES,type_codes
import re

router=APIRouter(prefix="/api/v1",tags=["document design registry"])

# Explicit protocol negotiation: v0.3.3 release clients accept only four
# binding types and the original portable layout subset.
DESIGN_CAP_HEADER="X-Sortware-Design-Registry"
DESIGN_CAP_VERSION="extended-v1"


def _extended(request):
    value=request.headers.get(DESIGN_CAP_HEADER)
    if value is not None and value!=DESIGN_CAP_VERSION:raise HTTPException(400,"Unsupported design registry protocol")
    return value==DESIGN_CAP_VERSION


def _codes(request):
    if not _extended(request):return BASE_TYPE_CODES
    cfg=request.app.state.db.config
    return type_codes(cfg.contract_drafts_pilot,cfg.travel_drafts_pilot,cfg.creditor_invoice_drafts_pilot)


def _legacy_compatible(spec):
    # This corresponds to the actual portable validator in signed v0.3.3:
    # no extended root markers, headings/signatures or table commands.
    if type(spec) is not dict or set(spec)-{"version","name","meta","page","build","fonts","styles","decorations","story","output_format"}:return False
    try:
        for nodes in [spec.get("story",[]),*spec.get("decorations",{}).values()]:
            for node in nodes:
                if node["type"] in ("heading","signature_block") or node.get("props",{}).get("commands",[])!=[]:return False
        return True
    except (TypeError,KeyError,AttributeError):return False


def _ensure_client_layout(spec,extended):
    if not extended and not _legacy_compatible(spec):raise HTTPException(409,"This layout requires an updated design registry client")


class DesignCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    kind:Literal["template","output"]
    spec:dict

class BindingCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    template_id:str
    template_revision:int
    output_id:str
    output_revision:int
    prefix:str
    width:int
    period:Literal["year","month"]

def _auth(conn,ctx,request,write=False):
    _authorize(conn,ctx,request,permission_prefix="company_profile",write=write)
    _authorize(conn,ctx,request,permission_prefix="order_draft")

def _expected(value,key):
    if value is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(?:0|[1-9][0-9]{0,3})"',value):raise HTTPException(400,"Invalid revision")
    try:
        op=UUID(key or "")
        if not op.int:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUID Idempotency-Key required") from None
    return int(value[1:-1]),op

def _scope_dto(ctx):
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id}

def _design(row,ctx,include=False):
    result={**_scope_dto(ctx),"id":str(row["id"]),"revision":row["revision"],"kind":row["kind"],"name":row["name"],"sha256":str(row["sha256"]).strip()}
    if include:
        try:spec=validate_design(row["spec"],row["kind"])
        except (ValueError,TypeError,KeyError):raise HTTPException(409,"Stored design invalid") from None
        if spec["name"]!=row["name"] or design_hash(spec)!=result["sha256"]:raise HTTPException(409,"Stored design digest mismatch")
        result["spec"]=spec
    return result

def _get(conn,ctx,ident,revision=None):
    query="""SELECT id,revision,kind,name,spec,sha256 FROM document_design_versions
             WHERE tenant_id=%s AND company_id=%s AND id=%s"""
    args=(*_scope(ctx),ident)
    if revision is not None:query+=" AND revision=%s";args+=(revision,)
    row=conn.execute(query+" ORDER BY revision DESC LIMIT 1",args).fetchone()
    return row

def _prior(conn,ctx,op,digest):
    row=conn.execute("""SELECT actor_id,fingerprint,response FROM document_design_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s""",(*_scope(ctx),op)).fetchone()
    if row:
        if str(row["actor_id"])!=ctx.user_id or row["fingerprint"]!=digest:raise HTTPException(409,"Idempotency operation conflict")
        return row["response"]
    return None

def _record(conn,ctx,op,digest,response):
    conn.execute("""INSERT INTO document_design_commands(tenant_id,company_id,operation_id,actor_id,fingerprint,response)
                   VALUES(%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),op,ctx.user_id,digest,Jsonb(response)))

@router.get("/document-designs")
def list_designs(request:Request,ctx:AuthContext=Depends(require_context)):
    extended=_extended(request)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        rows=conn.execute("""SELECT DISTINCT ON (id) id,revision,kind,name,spec,sha256 FROM document_design_versions
                   WHERE tenant_id=%s AND company_id=%s ORDER BY id,revision DESC LIMIT 101""",_scope(ctx)).fetchall()
        if len(rows)>100:raise HTTPException(409,"Registry limit exceeded")
        return {**_scope_dto(ctx),"items":[_design(r,ctx) for r in rows if extended or _legacy_compatible(r["spec"])]}

@router.get("/document-designs/{ident}")
def get_design(ident:UUID,request:Request,revision:int|None=Query(None,ge=1,le=1000),ctx:AuthContext=Depends(require_context)):
    extended=_extended(request)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        row=_get(conn,ctx,ident,revision)
        if not row:raise HTTPException(404,"Design unavailable")
        _ensure_client_layout(row["spec"],extended)
        return JSONResponse(_design(row,ctx,True),headers={"Cache-Control":"no-store"})

@router.put("/document-designs/{ident}")
def save_design(ident:UUID,payload:DesignCommand,request:Request,if_match:str|None=Header(None),
                idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    extended=_extended(request)
    rev,op=_expected(if_match,idempotency_key)
    try:spec=validate_design(payload.spec,payload.kind)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):raise HTTPException(422,"Layout enthält nicht unterstützte oder unsichere Eigenschaften.") from None
    _ensure_client_layout(spec,extended)
    contenthash=design_hash(spec)
    digest=design_hash(["design",str(ident),rev,payload.kind,contenthash])
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,True);lock_scope(conn,ctx)
        prior=_prior(conn,ctx,op,digest)
        if prior:
            row=_get(conn,ctx,ident,prior["revision"])
            if not row:raise HTTPException(409,"Stored revision unavailable")
            _ensure_client_layout(row["spec"],extended)
            return _design(row,ctx,True)
        current=_get(conn,ctx,ident)
        if current:_ensure_client_layout(current["spec"],extended)
        if (current["revision"] if current else 0)!=rev:raise HTTPException(412,"Design revision changed")
        if current and current["kind"]!=payload.kind:raise HTTPException(409,"Design kind cannot change")
        if current and str(current["sha256"]).strip()==contenthash:
            result=_design(current,ctx,True)
        else:
            if rev>=1000:raise HTTPException(409,"Design revision limit reached")
            if not current and conn.execute("SELECT COUNT(DISTINCT id) AS n FROM document_design_versions WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()["n"]>=100:
                raise HTTPException(409,"Registry limit reached")
            usage=conn.execute("SELECT COALESCE(SUM(octet_length(spec::text)),0) AS n FROM document_design_versions WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()["n"]
            if usage+len(str(spec).encode("utf-8"))>32*1024*1024:raise HTTPException(409,"Design storage limit reached")
            row=conn.execute("""INSERT INTO document_design_versions(tenant_id,company_id,id,revision,kind,name,spec,sha256,actor_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,revision,kind,name,spec,sha256""",
                (*_scope(ctx),ident,rev+1,payload.kind,spec["name"],Jsonb(spec),contenthash,ctx.user_id)).fetchone()
            result=_design(row,ctx,True)
        _record(conn,ctx,op,digest,{"revision":result["revision"]})
        return result

def _binding(row,code,ctx):
    return {**_scope_dto(ctx),"code":code,"revision":row["revision"] if row else 0,
            "data":{k:str(row[k]) if k.endswith("_id") else row[k] for k in ("template_id","template_revision","output_id","output_revision","prefix","width","period")} if row else None}

def _binding_rows(conn,ctx):
    return {r["code"]:r for r in conn.execute("""SELECT DISTINCT ON (code) code,revision,template_id,template_revision,output_id,output_revision,prefix,width,period
             FROM document_type_design_versions WHERE tenant_id=%s AND company_id=%s ORDER BY code,revision DESC""",_scope(ctx)).fetchall()}

@router.get("/document-type-designs")
def list_bindings(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);rows=_binding_rows(conn,ctx)
        return {**_scope_dto(ctx),"items":[_binding(rows.get(code),code,ctx) for code in _codes(request)]}

@router.put("/document-type-designs/{code}")
def save_binding(code:str,payload:BindingCommand,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    extended=_extended(request)
    rev,op=_expected(if_match,idempotency_key)
    if code not in _codes(request):raise HTTPException(404,"Document type unavailable")
    try:
        data=payload.model_dump()
        for field in ("template_id","output_id"):data[field]=str(UUID(data[field]))
        if not (1<=data["template_revision"]<=1000 and 1<=data["output_revision"]<=1000
                and 3<=data["width"]<=8 and re.fullmatch(r"[A-Z][A-Z0-9_-]{0,15}",data["prefix"])
                and data["prefix"]!="BEST"):raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,"Invalid binding or numbering format") from None
    digest=design_hash(["binding",code,rev,data])
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,True);lock_scope(conn,ctx)
        prior=_prior(conn,ctx,op,digest)
        if prior:
            for field in ("template","output"):
                design=_get(conn,ctx,data[field+"_id"],data[field+"_revision"])
                if not design:raise HTTPException(409,"Referenced design unavailable")
                _ensure_client_layout(design["spec"],extended)
            return prior
        rows=_binding_rows(conn,ctx);current=rows.get(code)
        if current and not extended:
            for field in ("template","output"):
                existing=_get(conn,ctx,current[field+"_id"],current[field+"_revision"])
                if not existing:raise HTTPException(409,"Referenced design unavailable")
                _ensure_client_layout(existing["spec"],extended)
        if (current["revision"] if current else 0)!=rev:raise HTTPException(412,"Binding revision changed")
        for field,kind in (("template","template"),("output","output")):
            design=_get(conn,ctx,data[field+"_id"],data[field+"_revision"])
            if not design or design["kind"]!=kind:raise HTTPException(404,"Design revision unavailable")
            _ensure_client_layout(design["spec"],extended)
            verified=_design(design,ctx,True)
            if field=="template" and (verified["spec"].get("_sortware_reiseplanung_template")==1)!=(code=="travel_planning"):raise HTTPException(422,"Native travel design requires exact travel type")
            if field=="template" and (verified["spec"].get("_sortware_creditor_invoice_template")==1)!=(code=="creditor_invoice"):raise HTTPException(422,"Native creditor design requires exact creditor type")
        if any(other!=code and val["prefix"]==data["prefix"] for other,val in rows.items()):
            raise HTTPException(409,"Prefix already assigned to another type")
        if current and _binding(current,code,ctx)["data"]==data:result=_binding(current,code,ctx)
        else:
            if rev>=1000:raise HTTPException(409,"Binding revision exhausted")
            row=conn.execute("""INSERT INTO document_type_design_versions(tenant_id,company_id,code,revision,template_id,template_revision,output_id,output_revision,prefix,width,period,actor_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING code,revision,template_id,template_revision,output_id,output_revision,prefix,width,period""",
                (*_scope(ctx),code,rev+1,*(data[k] for k in ("template_id","template_revision","output_id","output_revision","prefix","width","period")),ctx.user_id)).fetchone()
            result=_binding(row,code,ctx)
        _record(conn,ctx,op,digest,result)
        return result

def resolve_binding_snapshot(conn,ctx,code):
    """Use the caller's authorized transaction and return exact immutable versions."""
    if code not in TYPE_CODES:raise HTTPException(404,"Document type unavailable")
    row=_binding_rows(conn,ctx).get(code)
    out={**_scope_dto(ctx),"binding":_binding(row,code,ctx),"template":None,"output":None}
    if row:
        for role in ("template","output"):
            design=_get(conn,ctx,row[role+"_id"],row[role+"_revision"])
            if not design or design["kind"]!=role:raise HTTPException(409,"Referenced design unavailable")
            out[role]=_design(design,ctx,True)
            if role=="template" and (out[role]["spec"].get("_sortware_reiseplanung_template")==1)!=(code=="travel_planning"):raise HTTPException(409,"Native travel design type mismatch")
            if role=="template" and (out[role]["spec"].get("_sortware_creditor_invoice_template")==1)!=(code=="creditor_invoice"):raise HTTPException(409,"Native creditor design type mismatch")
    return out


@router.get("/document-type-designs/{code}/resolved")
def resolved_binding(code:str,request:Request,ctx:AuthContext=Depends(require_context)):
    if code not in _codes(request):raise HTTPException(404,"Document type unavailable")
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        out=resolve_binding_snapshot(conn,ctx,code)
        for role in ("template","output"):
            if out[role] is not None:_ensure_client_layout(out[role]["spec"],_extended(request))
        return JSONResponse(out,headers={"Cache-Control":"no-store"})
