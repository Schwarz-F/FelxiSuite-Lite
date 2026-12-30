"""Minimal scoped address directory for private unsent compose drafts."""
import ipaddress
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.sender_accounts import authorize as authorize_sender
from server.company_profiles import _get
from core.mail_compose_send import exact_address

router=APIRouter(prefix="/api/v1",tags=["private compose contacts"])
LIMIT=2000

def _entry(kind,row,parent=None):
    raw=row["data"]
    try: address=exact_address(raw.get("email",""))
    except (ValueError,TypeError):return None
    if raw.get("archiviert") is True:return None
    if kind=="suppliers" and str(raw.get("status","Aktiv")).casefold()!="aktiv":return None
    art={"customers":"Kunde","suppliers":"Lieferant","company-profile":"Unternehmen","contact":"Kontakt"}[kind]
    name=raw.get("ansprechpartner") if kind=="suppliers" else raw.get("name")
    org=raw.get("name","") if kind=="suppliers" else parent["data"].get("name","") if parent else ""
    return {"kind":kind,"id":str(row["id"]),"revision":row["revision"],
            "parent_id":str(parent["id"]) if parent else "", "parent_revision":parent["revision"] if parent else 0,
            "supplier_ref":kind in ("customers","company-profile") and raw.get("kann_als_lieferant") is True,
            "art":art,"name":str(name or org or address),"organisation":str(org or ""),"adresse":address}

@router.get("/mail-contact-directory")
def directory(request:Request,ctx:AuthContext=Depends(require_context),kind:Literal["customers","suppliers","company-profile"]|None=None,ident:UUID|None=None,revision:int|None=None):
    if request.url.scheme!="https":
        try:local=ipaddress.ip_address(request.client.host).is_loopback
        except (ValueError,TypeError,AttributeError):local=False
        if not local:raise HTTPException(403,"Private compose directory requires TLS")
    if any(v is not None for v in (kind,ident,revision)) and (kind is None or ident is None or revision is None or not 1<=revision<2**63):
        raise HTTPException(422,"Exact contact identity and revision required")
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="mail_compose_drafts",write=True)
        _authorize(conn,ctx,request)
        authorize_sender(conn,ctx,request)
        lock_scope(conn,ctx)
        def response(items):
            return JSONResponse({"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"actor_id":str(ctx.user_id),
                                 "items":[r for r in items if r is not None]},headers={"Cache-Control":"no-store"})
        if kind is not None:
            if kind=="company-profile" and ident==ctx.company_id:
                company=_get(conn,ctx);row={"id":ident,"revision":company["revision"],"data":company["data"]}
            elif kind in ("customers","suppliers"):
                row=conn.execute("""SELECT id,revision,data FROM resource_records
                    WHERE tenant_id=%s AND company_id=%s AND kind=%s AND id=%s""",(*_scope(ctx),kind,ident)).fetchone()
            else:row=None
            if row is None or row["revision"]!=revision:raise HTTPException(412,"Contact source unavailable or changed")
            item=_entry(kind,row)
            if item is None:raise HTTPException(409,"Contact inactive or missing an exact address")
            return response([item])
        rows=conn.execute("""SELECT kind,id,revision,data FROM resource_records
            WHERE tenant_id=%s AND company_id=%s AND kind IN ('customers','suppliers')
            AND data->'archiviert' IS DISTINCT FROM 'true'::jsonb
            AND (kind!='suppliers' OR lower(coalesce(data->>'status','Aktiv'))='aktiv')
            AND coalesce(data->>'email','')<>'' ORDER BY kind,id LIMIT %s""",(*_scope(ctx),LIMIT+1)).fetchall()
        contacts=conn.execute("""SELECT c.id,c.revision,c.data,p.id AS pid,p.revision AS prev,p.data AS pdata
            FROM customer_contacts c JOIN resource_records p
            ON p.tenant_id=c.tenant_id AND p.company_id=c.company_id AND p.kind='customers' AND p.id=c.customer_id
            WHERE c.tenant_id=%s AND c.company_id=%s AND NOT c.deleted
            AND p.data->'archiviert' IS DISTINCT FROM 'true'::jsonb
            AND coalesce(c.data->>'email','')<>'' ORDER BY c.customer_id,c.id LIMIT %s""",(*_scope(ctx),LIMIT+1)).fetchall()
        if len(rows)+len(contacts)>LIMIT:raise HTTPException(409,"Contact directory limit exceeded")
        items=[_entry(r["kind"],r) for r in rows]
        items.extend(_entry("contact",r,{"id":r["pid"],"revision":r["prev"],"data":r["pdata"]}) for r in contacts)
        company=_get(conn,ctx)
        if company["revision"]:
            items.append(_entry("company-profile",{"id":ctx.company_id,"revision":company["revision"],"data":company["data"]}))
        return response(items)
