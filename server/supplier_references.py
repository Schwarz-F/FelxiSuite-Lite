"""Typed reference registry. Never fabricate a supplier UUID from an origin."""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request
from server.auth import AuthContext, require_context
from server.resources import _authorize, _scope, _record, validate_data
from server.company_profiles import _get, CompanyData

router = APIRouter(prefix="/api/v1", tags=["supplier references"])
SOURCE_FIELDS = {"name":"name","strasse":"strasse","plz":"plz","ort":"ort","land":"land",
                 "telefon":"telefon","email":"email","ansprechpartner":"ansprechpartner","ustid":"ust_id",
                 "name2":"name2","adresszusatz":"adresszusatz"}


def _reference(kind, ident, revision, raw):
    if type(revision) is not int or revision < 1:
        raise HTTPException(409,"Invalid supplier source revision")
    if kind == "suppliers":
        data = validate_data(kind,raw)
        if str(data.get("status","")).casefold() == "archiviert": return None
    else:
        if raw.get("kann_als_lieferant") is not True or raw.get("archiviert") is True: return None
        if kind == "customers":
            raw=validate_data(kind,raw,allow_customer_properties=True)
            data = {target:raw[source] for source,target in SOURCE_FIELDS.items() if source in raw}
        elif kind == "company-profile":
            raw=CompanyData.model_validate(raw).model_dump(exclude_unset=True)
            # Preserve multiline legal address rather than guessing schema parts.
            data = {"name":raw["name"],"adresse_zeilen":raw["adresse_zeilen"],
                    "ansprechpartner":raw["kontakt"],"telefon":raw["telefon"],"email":raw["email"],
                    "ust_id":raw["ustid"]}
        else: return None
    return {"source_kind":kind,"source_id":str(UUID(str(ident))),"source_revision":revision,"data":data}


def resolve_reference(conn,ctx,source_kind,source_id,source_revision):
    """Call under authorized company scope (and lock_scope for a command)."""
    try: ident=UUID(str(source_id))
    except (ValueError,TypeError):raise HTTPException(422,"Invalid source identity") from None
    if type(source_revision) is not int or source_revision < 1:
        raise HTTPException(422,"Invalid source revision")
    if source_kind in ("suppliers","customers"):
        row=_record(conn,ctx,source_kind,ident)
        if not row:raise HTTPException(404,"Supplier source not found")
        revision, raw=row["revision"],row["data"]
    elif source_kind=="company-profile" and str(ident)==str(ctx.company_id):
        if "company_profile.read" not in ctx.permissions and "*" not in ctx.permissions:
            raise HTTPException(403,"Permission denied")
        row=_get(conn,ctx);revision,raw=row["revision"],row["data"]
        if not revision:raise HTTPException(404,"Supplier source not found")
    else:raise HTTPException(404,"Supplier source not found")
    if revision!=source_revision:raise HTTPException(412,"Supplier source revision changed")
    result=_reference(source_kind,ident,revision,raw)
    if result is None:raise HTTPException(404,"Supplier source not active")
    return result


@router.get("/supplier-references")
def list_references(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request)
        # Limit the registry to references. Direct suppliers remain in their
        # own canonical listing, and cannot accidentally accept these IDs.
        rows=conn.execute("""SELECT id,revision,data FROM resource_records
            WHERE tenant_id=%s AND company_id=%s AND kind='customers'
            AND data->'kann_als_lieferant'='true'::jsonb
            AND data->'archiviert' IS DISTINCT FROM 'true'::jsonb
            ORDER BY id LIMIT 2001""",_scope(ctx)).fetchall()
        items=[_reference("customers",r["id"],r["revision"],r["data"]) for r in rows[:2000]]
        if "company_profile.read" in ctx.permissions or "*" in ctx.permissions:
            _authorize(conn,ctx,request,permission_prefix="company_profile")
            record=_get(conn,ctx)
            if record["revision"]:
                company=_reference("company-profile",ctx.company_id,record["revision"],record["data"])
                if company:items.append(company)
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"items":items,
                "truncated":len(rows)>2000}


@router.get("/supplier-references/{source_kind}/{source_id}")
def get_reference(source_kind:Literal["suppliers","customers","company-profile"],source_id:UUID,
                  revision:int,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request)
        if source_kind=="company-profile":
            _authorize(conn,ctx,request,permission_prefix="company_profile")
        return resolve_reference(conn,ctx,source_kind,source_id,revision)

# Source edits are patches, never replacement supplier records. The command
# tables already protect idempotency per scope and authenticated actor.
from hashlib import sha256
import json
from fastapi import Header
from pydantic import BaseModel, ConfigDict
from psycopg.types.json import Jsonb
from server.resources import _etag,_idempotency,lock_scope,append_event

COMPANY_EDIT_FIELDS={"name":"name","ansprechpartner":"kontakt","telefon":"telefon","email":"email","ust_id":"ustid"}
CUSTOMER_EDIT_FIELDS={target:source for source,target in SOURCE_FIELDS.items()}


class ReferenceCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    changes:dict[str,str]
    revoke:bool


@router.put("/supplier-references/{source_kind}/{source_id}")
def edit_reference(source_kind:Literal["customers","company-profile"],source_id:UUID,
                   payload:ReferenceCommand,request:Request,ctx:AuthContext=Depends(require_context),
                   if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    revision=_etag(if_match)
    key=_idempotency(idempotency_key)
    fields=CUSTOMER_EDIT_FIELDS if source_kind=="customers" else COMPANY_EDIT_FIELDS
    if (revision>=9223372036854775807 or set(payload.changes)-fields.keys()
        or payload.revoke==bool(payload.changes)):
        raise HTTPException(422,"Unsupported reference change")
    try:
        for value in payload.changes.values():
            if len(value)>500 or "\x00" in value:raise ValueError
            value.encode("utf-8",errors="strict")
    except (ValueError,UnicodeError):raise HTTPException(422,"Invalid source text") from None
    digest=sha256(json.dumps(["supplier-reference",source_kind,str(source_id),revision,payload.model_dump()],
                             ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,write=True)
        if source_kind=="company-profile":
            _authorize(conn,ctx,request,write=True,permission_prefix="company_profile")
            if str(source_id)!=str(ctx.company_id):raise HTTPException(404,"Supplier source not found")
        lock_scope(conn,ctx)
        # SQL identifiers selected solely from this static branch.
        table="resource_commands" if source_kind=="customers" else "company_profile_commands"
        prior=conn.execute(f"""SELECT request_hash,response FROM {table}
            WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s""",
            (*_scope(ctx),ctx.user_id,key)).fetchone()
        if prior:
            if prior["request_hash"]!=digest:raise HTTPException(409,"Operation already used")
            return prior["response"]
        resolve_reference(conn,ctx,source_kind,source_id,revision)
        if source_kind=="customers":
            row=_record(conn,ctx,"customers",source_id,lock=True)
        else:
            row=_get(conn,ctx)
        if row["revision"]!=revision:raise HTTPException(412,"Supplier source revision changed")
        raw=dict(row["data"])
        for target,value in payload.changes.items():
            raw[fields[target]]=value
        if payload.revoke:raw["kann_als_lieferant"]=False
        try:
            if source_kind=="customers":raw=validate_data("customers",raw,allow_customer_properties=True)
            else:raw=CompanyData.model_validate(raw).model_dump(exclude_unset=True)
        except (ValueError,TypeError):
            raise HTTPException(422,"Invalid original master data") from None
        if source_kind=="customers":
            conn.execute("""UPDATE resource_records SET data=%s,revision=revision+1,updated_at=clock_timestamp()
                WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND id=%s""",
                (Jsonb(raw),*_scope(ctx),source_id))
            append_event(conn,ctx,"customers",source_id,revision+1,"update")
        else:
            conn.execute("""UPDATE company_profiles SET data=%s,revision=revision+1,updated_at=clock_timestamp()
                WHERE tenant_id=%s AND company_id=%s""",(Jsonb(raw),*_scope(ctx)))
        projected=_reference(source_kind,source_id,revision+1,raw)
        result={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),
                "source_kind":source_kind,"source_id":str(source_id),"source_revision":revision+1,
                "active":not payload.revoke,"data":projected["data"] if projected else {}}
        if source_kind=="customers":
            conn.execute("""INSERT INTO resource_commands(tenant_id,company_id,actor_id,command_key,request_hash,response,status)
                VALUES(%s,%s,%s,%s,%s,%s,200)""",(*_scope(ctx),ctx.user_id,key,digest,Jsonb(result)))
        else:
            conn.execute("""INSERT INTO company_profile_commands(tenant_id,company_id,actor_id,command_key,request_hash,response)
                VALUES(%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,key,digest,Jsonb(result)))
        return result
