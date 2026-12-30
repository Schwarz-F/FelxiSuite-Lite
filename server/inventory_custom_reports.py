"""Central current-stock reports. Immutable scoped definitions; read-only execution."""
from decimal import Decimal,localcontext,ROUND_HALF_UP
from datetime import timezone
from hashlib import sha256
import json,re
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from pydantic import BaseModel,ConfigDict,Field,model_validator
from psycopg.types.json import Jsonb
from core.inventory_custom_reports import definitions,uuid4_id,number,MAX_ROWS,NUMERIC,SUM_FIELDS,JOURNAL_PROTOCOL,ACTION_LABELS,NEGATIVE_ACTIONS,sort_value
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope,validate_data
from server.inventory_api import _auth

router=APIRouter(prefix="/api/v1/inventory/custom-reports",tags=["inventory custom reports"])

class RegistryCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    data:list[dict]=Field(max_length=50)
    @model_validator(mode="after")
    def checked(self):
        definitions(self.data)
        return self

def authorize(conn,ctx,request,write=False):
    _auth(conn,ctx,request,write=write)
    _authorize(conn,ctx,request,write=write)

def latest(conn,ctx):
    return conn.execute("SELECT * FROM inventory_custom_report_versions WHERE tenant_id=%s AND company_id=%s ORDER BY revision DESC LIMIT 1",_scope(ctx)).fetchone()

def journal_protocol(value):
    if value is not None and value!=JOURNAL_PROTOCOL:raise HTTPException(422,"Unsupported report source protocol")
    return value==JOURNAL_PROTOCOL

def projection(ctx,row,include_journal=True):
    try:
        rows=definitions(row["data"]) if row else []
        if not include_journal:rows=[r for r in rows if r["quelle"]=="bestand"]
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"revision":row["revision"] if row else 0,"data":rows}
    except (ValueError,TypeError,KeyError):raise HTTPException(409,"Invalid stored report registry") from None

@router.get("")
def get_registry(request:Request,ctx:AuthContext=Depends(require_context),x_sortware_report_sources:str|None=Header(None)):
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request)
        return projection(ctx,latest(conn,ctx),journal_protocol(x_sortware_report_sources))

@router.get("/choices")
def choices(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request)
        sites=conn.execute("SELECT id,name FROM inventory_sites WHERE tenant_id=%s AND company_id=%s ORDER BY lower(name),id LIMIT 501",_scope(ctx)).fetchall()
        categories=conn.execute("SELECT DISTINCT data->>'warengruppe' AS name FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND coalesce(data->>'warengruppe','')<>'' ORDER BY name LIMIT 501",_scope(ctx)).fetchall()
        if len(sites)>500 or len(categories)>500:raise HTTPException(409,"Report choice limit exceeded")
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"sites":[{"id":str(r["id"]),"name":r["name"]} for r in sites],"categories":[r["name"] for r in categories]}

@router.put("")
def save_registry(payload:RegistryCommand,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None),x_sortware_report_sources:str|None=Header(None)):
    include_journal=journal_protocol(x_sortware_report_sources)
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        key=uuid4_id(idempotency_key)
        if revision>=2**63-1:raise ValueError
        data=definitions(payload.data)
        if not include_journal and any(r["quelle"]!="bestand" for r in data):raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,"Invalid report command") from None
    digest=sha256(json.dumps([revision,data,JOURNAL_PROTOCOL] if include_journal else [revision,data],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request,True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM inventory_custom_report_versions WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),key)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["request_sha256"]!=digest:raise HTTPException(409,"Report operation conflict")
            return projection(ctx,prior,include_journal)
        previous=latest(conn,ctx)
        if (previous["revision"] if previous else 0)!=revision:raise HTTPException(412,"Report registry revision changed")
        if not include_journal and previous:
            # Preserve journal definitions hidden from legacy stock-only clients.
            try:data=definitions(data+[r for r in projection(ctx,previous)["data"] if r["quelle"]=="bewegungen"])
            except ValueError:raise HTTPException(409,"Legacy report registry conflicts with hidden definitions") from None
        for site in {r["lagerort"] for r in data if r["lagerort"]!="all"}:
            if not conn.execute("SELECT 1 FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),site)).fetchone():raise HTTPException(422,"Unknown warehouse")
        row=conn.execute("INSERT INTO inventory_custom_report_versions(tenant_id,company_id,revision,data,actor_id,operation_id,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",(*_scope(ctx),revision+1,Jsonb(data),ctx.user_id,key,digest)).fetchone()
        return projection(ctx,row,include_journal)

def decimal_text(value):
    if value is None:return None
    text=format(value,"f")
    number(text)
    return text

def value_row(row):
    d=row["data"]
    if validate_data("products",d)!=d:raise ValueError
    qty=row["qty"]
    ek=Decimal(str(d["ek_preis"])) if "ek_preis" in d else None
    vk=Decimal(str(d["vk_preis"])) if "vk_preis" in d else None
    minimum=Decimal(str(d["min_bestand"])) if "min_bestand" in d else None
    def value(price):
        if qty is None or (price is None and qty!=0):return None
        return decimal_text((qty*(price or Decimal(0))).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
    status="Nicht erfasst" if qty is None else "Leer" if qty==0 else "Unterbestand" if minimum is not None and qty<minimum else "Bestand vorhanden"
    return {"name":d["name"],"artikelnr":d["artikelnr"],"kategorie":d.get("warengruppe",""),"beschreibung":d.get("beschreibung",""),
            "bestand":decimal_text(qty),"min_bestand":decimal_text(minimum),"ek_preis":decimal_text(ek),"vk_preis":decimal_text(vk),
            "lagerwert":value(ek),"verkaufswert":value(vk),"status":status}

@router.get("/{ident}/execute")
def execute(ident:str,request:Request,revision:int,ctx:AuthContext=Depends(require_context),x_sortware_report_sources:str|None=Header(None)):
    include_journal=journal_protocol(x_sortware_report_sources)
    try:uuid4_id(ident)
    except ValueError:raise HTTPException(422,"Invalid report identifier") from None
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request);lock_scope(conn,ctx)
        registry=projection(ctx,latest(conn,ctx),include_journal)
        if registry["revision"]!=revision:raise HTTPException(412,"Report registry revision changed")
        d=next((x for x in registry["data"] if x["id"]==ident),None)
        if d is None:raise HTTPException(404,"Unknown report")
        site=d["lagerort"]
        if site!="all" and not conn.execute("SELECT 1 FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),site)).fetchone():raise HTTPException(409,"Report warehouse no longer available")
        if d["quelle"]=="bewegungen":
            rows=journal_rows(conn,ctx,d)
        else:
            rows=conn.execute("""WITH totals AS (
              SELECT product_id,sum(on_hand) qty FROM inventory_balances
              WHERE tenant_id=%s AND company_id=%s AND (%s='all' OR site_id::text=%s)
              GROUP BY product_id)
              SELECT p.id,p.data,t.qty FROM resource_records p LEFT JOIN totals t ON p.id=t.product_id
              WHERE p.tenant_id=%s AND p.company_id=%s AND p.kind='products'
              AND (%s='' OR p.data->>'warengruppe'=%s)
              AND (%s='' OR strpos(lower(p.data->>'name'),lower(%s))>0)
              ORDER BY p.id LIMIT %s""",(*_scope(ctx),site,site,*_scope(ctx),d["kategorie"],d["kategorie"],d["filter"],d["filter"],MAX_ROWS+1)).fetchall()
        if len(rows)>MAX_ROWS:raise HTTPException(409,"Report row limit exceeded; narrow filters")
        try:
            with localcontext() as precision:
                precision.prec=100
                vals=[journal_row(r) if d["quelle"]=="bewegungen" else value_row(r) for r in rows]
                sort=d["sortierung"]
                vals.sort(key=lambda r:(r[sort] is None,sort_value(sort,r[sort]) if r[sort] is not None else ""))
                sums={k:decimal_text(sum((number(r[k]) for r in vals),Decimal(0))) if vals and all(r[k] is not None for r in vals) else None for k in d["spalten"] if d["summen"] and k in SUM_FIELDS}
                result=[{k:r[k] for k in d["spalten"]} for r in vals]
                if len(json.dumps(result,ensure_ascii=False,separators=(",",":")).encode())>4*1024*1024:raise HTTPException(409,"Report response too large; narrow filters")
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Invalid report data") from None
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"revision":revision,"definition":d,"rows":result,"sums":sums}

def journal_rows(conn,ctx,d):
    period=d["zeitraum"];site=d["lagerort"];query=d["filter"]
    return conn.execute("""WITH params AS (SELECT %s::text AS period, now() AS stamp, (now() AT TIME ZONE 'Europe/Berlin')::date AS today)
        SELECT j.operation_id,j.entry_no,j.action,j.qty,j.occurred_at,p.data->>'name' AS product_name,s.name AS site_name,u.username AS actor_name
        FROM inventory_journal j
        JOIN resource_records p ON (p.tenant_id,p.company_id,p.kind,p.id)=(j.tenant_id,j.company_id,'products',j.product_id)
        JOIN inventory_sites s ON (s.tenant_id,s.company_id,s.id)=(j.tenant_id,j.company_id,j.site_id)
        JOIN inventory_commands c ON (c.tenant_id,c.company_id,c.operation_id)=(j.tenant_id,j.company_id,j.operation_id)
        JOIN server_users u ON u.id=c.actor_id CROSS JOIN params q
        WHERE j.tenant_id=%s AND j.company_id=%s AND (%s='all' OR j.site_id::text=%s)
        AND (%s='' OR strpos(lower(p.data->>'name'),lower(%s))>0)
        AND j.occurred_at<=q.stamp AND (q.period='Gesamt' OR j.occurred_at>=
            (CASE q.period WHEN 'Heute' THEN q.today::timestamp
             WHEN 'Letzte 7 Tage' THEN (q.today-6)::timestamp
             WHEN 'Dieser Monat' THEN date_trunc('month',q.today::timestamp)
             WHEN 'Dieses Jahr' THEN date_trunc('year',q.today::timestamp) END AT TIME ZONE 'Europe/Berlin'))
        ORDER BY j.occurred_at,j.operation_id,j.entry_no LIMIT %s""",(period,*_scope(ctx),site,site,query,query,MAX_ROWS+1)).fetchall()

def journal_row(row):
    action=row["action"];quantity=row["qty"]
    if quantity<=0:raise ValueError
    qty=quantity if action not in NEGATIVE_ACTIONS else -quantity
    text=format(qty,"f");number(text,signed=True)
    time=row["occurred_at"]
    if time.tzinfo is None or time.utcoffset() is None:raise ValueError
    return {"zeit":time.astimezone(timezone.utc).isoformat(timespec="microseconds"),"typ":ACTION_LABELS[action],"artikel":row["product_name"],"lagerort":row["site_name"],"menge":text,"benutzer":row["actor_name"]}
