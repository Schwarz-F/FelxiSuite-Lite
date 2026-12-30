"""Authoritative scoped record counts; deliberately no fictional finance metrics."""
from fastapi import APIRouter,Depends,Request,HTTPException
from server.auth import AuthContext,require_context,capabilities
from server.resources import _authorize,_scope

router=APIRouter(prefix="/api/v1",tags=["dashboard"])

@router.get("/dashboard-summary")
def summary(request:Request,recent:bool=False,stock_warnings:bool=False,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="dashboard")
        role=conn.execute("SELECT role FROM memberships WHERE tenant_id=%s AND company_id=%s AND user_id=%s",(*_scope(ctx),ctx.user_id)).fetchone()
        permissions=capabilities(role["role"]) if role else frozenset()
        counts={}
        if "*" in permissions or "resource.read" in permissions:
            counts.update(customers=0,products=0,suppliers=0)
            rows=conn.execute("SELECT kind,count(*) AS records FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind IN ('customers','products','suppliers') GROUP BY kind",_scope(ctx)).fetchall()
            for row in rows:counts[row["kind"]]=row["records"]
            # Authoritative creation events, not mutable profile dates. Calendar
            # days in German business timezone; imports count as server creation.
            counts["customers_created_7d"]=conn.execute("""SELECT count(DISTINCT record_id) AS records FROM resource_events
                WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND action='create'
                AND occurred_at >= ((now() AT TIME ZONE 'Europe/Berlin')::date - 6)::timestamp AT TIME ZONE 'Europe/Berlin'
                AND occurred_at <= now()""",_scope(ctx)).fetchone()["records"]
        if "*" in permissions or "order_draft.read" in permissions:
            counts["order_drafts"]=conn.execute("SELECT count(*) AS records FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND NOT locked_by_confirmation",_scope(ctx)).fetchone()["records"]
        result={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"counts":counts}
        if recent and "order_drafts" in counts:
            result["recent_orders"]=_recent_orders(conn,ctx,request,permissions)
        if stock_warnings:
            if not request.app.state.db.config.inventory_pilot:
                raise HTTPException(403,"Inventory warnings unavailable")
            from server.inventory_api import _auth
            _auth(conn,ctx,request)
            _authorize(conn,ctx,request)
            result["stock_warnings"]=_stock_warnings(conn,ctx)
        return result


def _stock_warnings(conn,ctx):
    # Match the local warning threshold (<= minimum), not the separate WWS
    # low-stock report. Unknown inventory is never treated as zero.
    result=conn.execute("""
      WITH scope AS (SELECT %s::uuid AS tenant,%s::uuid AS company),
      eligible AS (SELECT p.id,regexp_replace(p.data->>'name','[[:cntrl:]]',' ','g') AS name,
         CASE WHEN jsonb_typeof(p.data->'min_bestand')='number'
              THEN (p.data->>'min_bestand')::numeric END AS minimum
         FROM resource_records p,scope x WHERE p.tenant_id=x.tenant
         AND p.company_id=x.company AND p.kind='products'),
      stock AS (SELECT b.product_id,sum(b.on_hand) AS on_hand
         FROM inventory_balances b,scope x WHERE b.tenant_id=x.tenant
         AND b.company_id=x.company GROUP BY b.product_id),
      warnings AS (SELECT e.id,e.name,s.on_hand,e.minimum FROM eligible e
         JOIN stock s ON s.product_id=e.id WHERE e.minimum>=0 AND s.on_hand<=e.minimum),
      top AS (SELECT id,name,on_hand::text,minimum::text FROM warnings ORDER BY id LIMIT 8)
      SELECT (SELECT count(*) FROM warnings) AS total,
             COALESCE((SELECT jsonb_agg(to_jsonb(top) ORDER BY id) FROM top),'[]'::jsonb) AS items
    """,_scope(ctx)).fetchone()
    return {"total":result["total"],"items":result["items"]}


def _recent_orders(conn,ctx,request,permissions):
    """Three most recently updated actual server documents, one scoped MVCC query.

    This is not a financial report and deliberately omits lines, notes, addresses
    and full snapshots. Order by actual server timestamp, not random UUID.
    """
    cfg=request.app.state.db.config;scope=_scope(ctx)
    sql="""SELECT * FROM (
        SELECT d.id,d.revision,d.data,NULL::text AS number,NULL::timestamptz AS confirmed_at,d.updated_at AS changed_at
        FROM order_drafts d WHERE d.tenant_id=%s AND d.company_id=%s AND NOT d.locked_by_confirmation"""
    args=scope
    confirmed=cfg.internal_order_pilot and ("*" in permissions or "confirmed_order.read" in permissions)
    if confirmed:
        sql+=""" UNION ALL SELECT c.id,c.draft_revision+1,c.snapshot,c.number,c.confirmed_at,c.confirmed_at
            FROM confirmed_orders c WHERE c.tenant_id=%s AND c.company_id=%s AND c.snapshot->>'central_confirmation'='true'"""
        args+=scope
    if confirmed and cfg.followup_draft_pilot and ("*" in permissions or "company_profile.read" in permissions):
        data="f.snapshot || jsonb_build_object('document_date',COALESCE(d.details,f.initial_details)->>'document_date','draft_details',COALESCE(d.details,f.initial_details)-'deposit_proposals')"
        changed="GREATEST(f.created_at,COALESCE(d.updated_at,f.created_at))"
        joins=" LEFT JOIN followup_draft_details d USING(tenant_id,company_id,id)"
        if cfg.confirmation_archive_pilot:
            joins+=" LEFT JOIN confirmation_archive ca USING(tenant_id,company_id,id)"
            data+=" || jsonb_build_object('archive_number',ca.number,'archive_revision',ca.draft_revision)"
            changed="GREATEST("+changed+",COALESCE(ca.archived_at,f.created_at))"
        sql+=" UNION ALL SELECT f.id,COALESCE(d.revision,1),"+data+",NULL::text,NULL::timestamptz,"+changed+" FROM followup_drafts f"+joins+" WHERE f.tenant_id=%s AND f.company_id=%s"
        args+=scope
        sql+=" UNION ALL SELECT i.id,i.revision,i.data,NULL::text,NULL::timestamptz,i.updated_at FROM invoice_drafts i WHERE i.tenant_id=%s AND i.company_id=%s"
        args+=scope
    rows=conn.execute(sql+") combined ORDER BY changed_at DESC,id DESC LIMIT 3",args).fetchall()
    result=[]
    for row in rows:
        snap=row["data"]
        try:
            status=snap["status"]
            if status=="followup_draft" and snap.get("kind")=="Rechnung":
                from server.followup_details import invoice_amounts
                snap=invoice_amounts(snap,snap["draft_details"])
            data={"status":status,"customer_snapshot":{k:snap["customer_snapshot"][k] for k in ("name","kundennr")},
                  "totals":{k:snap["totals"][k] for k in ("gross","currency")} if snap["totals"] is not None else None}
            if status=="confirmed_internal":
                if snap["central_confirmation"] is not True or snap["number"]!=row["number"] or snap["kind"]!="Bestellung" or snap["external_issuance"] is not False or snap["stock_effect"] is not False:raise ValueError
                data.update(number=row["number"],confirmed_at=row["confirmed_at"].isoformat(),company_profile_revision=snap["company_profile_revision"],external_issuance=False,stock_effect=False)
            elif status=="invoice_draft":
                from server.invoice_drafts import _dto as invoice_dto
                invoice_dto({**row,"customer_id":snap["customer_id"]})
                data.update({k:snap[k] for k in ("kind","company_profile_revision","external_issuance","stock_effect")})
                data["document_date"]=snap["details"].get("document_date")
            elif status=="followup_draft":
                data.update({k:snap[k] for k in ("kind","parent_id","parent_revision","parent_number","company_profile_revision","external_issuance","stock_effect","document_date")})
                if snap.get("archive_number") is not None:
                    if snap["kind"]!="Bestellbestätigung" or snap["archive_revision"]!=row["revision"]:raise ValueError
                    data["archive_number"]=snap["archive_number"]
            elif status!="draft":raise ValueError
            result.append({"id":str(row["id"]),"revision":row["revision"],"data":data,"changed_at":row["changed_at"].isoformat()})
        except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
            raise HTTPException(409,"Invalid stored dashboard document") from None
    return result
