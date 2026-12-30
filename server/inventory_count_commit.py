"""Explicit count reconciliation, separate from generic stock actions."""
from decimal import Decimal
from uuid import UUID,uuid4,uuid5
from fastapi import APIRouter,Depends,Header,HTTPException,Request,Query
from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation
from pydantic import Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from server.inventory_api import _auth,_lock,Confirmation
from server.inventory_count_preview import Count,_snapshot,_reply
from core.inventory_count_preview import MAX_ROWS,command,reconcile,summary,qty,ident,text,digest,fmt

router=APIRouter(prefix='/api/v1/inventory',tags=['inventory count commit'])

class CountCommit(Confirmation):
    site_id:str
    site_name:str=Field(min_length=1,max_length=160)
    operation_id:str
    preview_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    counts:list[Count]=Field(min_length=1,max_length=MAX_ROWS)



def _write_change(conn,scope,actor,site,operation,reference,row):
    difference=Decimal(row['difference']);before=qty(row['on_hand'],canonical=True);after=qty(row['counted'],canonical=True);reserved=qty(row['reserved'],canonical=True)
    if not difference:return None
    action='count_in' if difference>0 else 'count_out'
    amount=abs(difference);child=str(uuid5(UUID(operation),row['product_id']))
    intent={'action':action,'count_operation_id':operation,'count_reference':reference,'site_id':site,'product_id':row['product_id'],'expected':command(row_for_stock(row),row['counted'])}
    response={'operation_id':child,'product_id':row['product_id'],'action':action,'count_reference':reference,'entries':[{'site_id':site,'action':action,'quantity':format(amount,'.3f'),'on_hand_before':row['on_hand'],'on_hand_after':row['counted'],'reserved_before':row['reserved'],'reserved_after':row['reserved'],'available_after':format(after-reserved,'.3f')}]}
    conn.execute('INSERT INTO inventory_commands(tenant_id,company_id,operation_id,actor_id,fingerprint,intent,response) VALUES(%s,%s,%s,%s,%s,%s,%s)',(*scope,child,actor,digest(intent),Jsonb(intent),Jsonb(response)))
    updated=conn.execute('UPDATE inventory_balances SET on_hand=%s WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s AND on_hand=%s AND reserved=%s',(after,*scope,site,row['product_id'],before,reserved))
    if updated.rowcount!=1:raise HTTPException(409,'Stock changed before count booking')
    conn.execute("""INSERT INTO inventory_journal(tenant_id,company_id,operation_id,entry_no,site_id,product_id,action,qty,on_hand_before,on_hand_after,reserved_before,reserved_after)
      VALUES(%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s)""",(*scope,child,site,row['product_id'],action,amount,before,after,reserved,reserved))
    return child


def row_for_stock(row):return {k:row[k] for k in ('product_id','product_revision','product_name','product_number','on_hand','reserved','available','movement_revision')}

@router.post('/count-confirmed')
def commit(payload:CountCommit,request:Request,idempotency_key:str=Header(alias='Idempotency-Key'),ctx:AuthContext=Depends(require_context)):
    try:
        site=ident(payload.site_id);operation=ident(payload.operation_id)
        if UUID(operation).version!=4 or operation!=idempotency_key:raise ValueError
        text(payload.site_name,160);counts=[row.model_dump() for row in payload.counts]
        ids=[ident(row['product_id']) for row in counts]
        if ids!=sorted(set(ids)):raise ValueError
        for row in counts:
            if qty(row['reserved'],canonical=True)>qty(row['on_hand'],canonical=True):raise ValueError
            qty(row['counted'],canonical=True)
    except (ValueError,TypeError):raise HTTPException(422,'Invalid or duplicate count operation') from None
    fingerprint=digest(payload.model_dump());scope=_scope(ctx);actor=str(ctx.user_id)
    try:
        with request.app.state.db.connection() as conn:
            _auth(conn,ctx,request,write=True);_authorize(conn,ctx,request,permission_prefix='resource');_lock(conn,ctx)
            prior=conn.execute('SELECT actor_id,fingerprint,response FROM inventory_count_receipts WHERE tenant_id=%s AND company_id=%s AND operation_id=%s',(*scope,operation)).fetchone()
            if prior:
                if str(prior['actor_id'])!=actor or prior['fingerprint']!=fingerprint:raise HTTPException(409,'Count operation already used')
                return _reply(prior['response'])
            if conn.execute('SELECT 1 FROM inventory_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s',(*scope,operation)).fetchone():raise HTTPException(409,'Inventory operation already used')
            # Current names, active site and product revisions cannot change between proof and write.
            conn.execute('SELECT id FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s FOR SHARE',(*scope,site))
            conn.execute("SELECT id FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND id=ANY(%s::uuid[]) ORDER BY id FOR SHARE",(*scope,ids))
            conn.execute('SELECT product_id FROM inventory_balances WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=ANY(%s::uuid[]) ORDER BY product_id FOR UPDATE',(*scope,site,ids))
            snapshot=_snapshot(conn,ctx,request,site);rows={r['product_id']:r for r in snapshot['items']};results=[]
            if snapshot['site_name']!=payload.site_name:raise HTTPException(409,'Warehouse changed; reload count context')
            for expected in counts:
                stock=rows.get(expected['product_id'])
                if stock is None or command(stock,expected['counted'])!=expected:raise HTTPException(409,'Warehouse or product revision changed; reload count context')
                row=reconcile(stock,expected['counted'])
                if Decimal(row['reservation_shortfall'])>0:raise HTTPException(409,'Count below active reservations; resolve separately')
                results.append(row)
            totals=summary(results,len(rows));preview={**snapshot,'items':results,'summary':totals,'preview_only':True}
            if digest(preview)!=payload.preview_sha256:raise HTTPException(409,'Preview differs; review count again')
            reference=str(uuid4());entries=[]
            for row in results:
                child=_write_change(conn,scope,actor,site,operation,reference,row)
                entries.append({**row,'inventory_operation_id':child})
            result={**preview,'preview_only':False,'operation_id':operation,'count_reference':reference,'items':entries}
            conn.execute('INSERT INTO inventory_count_receipts(tenant_id,company_id,operation_id,actor_id,site_id,count_reference,fingerprint,response) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,operation,actor,site,reference,fingerprint,Jsonb(result)))
            for row in entries:
                child=row['inventory_operation_id']
                conn.execute("""INSERT INTO inventory_count_positions(tenant_id,company_id,operation_id,product_id,product_revision,movement_revision,previous_quantity,counted_quantity,reserved_quantity,inventory_operation_id,inventory_entry_no)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*scope,operation,row['product_id'],row['product_revision'],row['movement_revision'],qty(row['on_hand'],canonical=True),qty(row['counted'],canonical=True),qty(row['reserved'],canonical=True),child,1 if child else None))
            return _reply(result)
    except UniqueViolation:raise HTTPException(409,'Inventory count identity already used') from None

# Read-only historical evidence; same opt-in router/grants, no write role escalation.
def _proof_header(row,scope):
    saved=row['response']; ref=str(row['count_reference']); op=str(row['operation_id'])
    if (type(saved) is not dict or saved.get('preview_only') is not False
        or saved.get('count_reference')!=ref or saved.get('operation_id')!=op
        or saved.get('site_id')!=str(row['site_id']) or saved.get('actor_id')!=str(row['actor_id'])
        or (saved.get('tenant_id'),saved.get('company_id'))!=scope):
        raise HTTPException(409,'Stored count proof identity inconsistent')
    totals=saved.get('summary')
    if type(totals) is not dict or set(totals)!={'stock_rows','counted_rows','uncounted_rows','difference_rows','reservation_conflicts'} or any(type(v) is not int or v<0 for v in totals.values()):raise ValueError
    if not 1<=totals['counted_rows']<=totals['stock_rows']<=MAX_ROWS or totals['uncounted_rows']!=totals['stock_rows']-totals['counted_rows'] or totals['difference_rows']>totals['counted_rows'] or totals['reservation_conflicts']:raise ValueError
    return {'count_reference':ref,'operation_id':op,'site_id':str(row['site_id']),
            'site_name':text(saved['site_name'],160),'actor_id':str(row['actor_id']),
            'created_at':row['created_at'].isoformat(),'summary':saved['summary']}

@router.get('/count-history')
def count_history(request:Request,limit:int=Query(100,ge=1,le=100),ctx:AuthContext=Depends(require_context)):
    scope=_scope(ctx)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);_authorize(conn,ctx,request,permission_prefix='resource')
        rows=conn.execute("""SELECT count_reference,operation_id,site_id,actor_id,created_at,
            response- 'items' AS response FROM inventory_count_receipts
            WHERE tenant_id=%s AND company_id=%s ORDER BY created_at DESC,count_reference DESC LIMIT %s""",(*scope,limit+1)).fetchall()
        try: return _reply({'tenant_id':scope[0],'company_id':scope[1],'items':[_proof_header(r,scope) for r in rows[:limit]],'limit':limit,'truncated':len(rows)>limit})
        except (ValueError,TypeError,KeyError):raise HTTPException(409,'Stored count proof inconsistent') from None

@router.get('/count-history/{reference}')
def count_proof(reference:str,request:Request,ctx:AuthContext=Depends(require_context)):
    try:ident(reference)
    except (ValueError,TypeError):raise HTTPException(422,'Invalid count proof reference') from None
    scope=_scope(ctx)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);_authorize(conn,ctx,request,permission_prefix='resource')
        row=conn.execute("""SELECT count_reference,operation_id,site_id,actor_id,created_at,response
            FROM inventory_count_receipts WHERE tenant_id=%s AND company_id=%s AND count_reference=%s""",(*scope,reference)).fetchone()
        if not row:raise HTTPException(404,'Count proof not available')
        positions=conn.execute("""SELECT p.*,j.action,j.qty,j.on_hand_before,j.on_hand_after,j.reserved_before,j.reserved_after,
          j.occurred_at,j.site_id AS journal_site,j.product_id AS journal_product
          FROM inventory_count_positions p LEFT JOIN inventory_journal j
          ON (p.tenant_id,p.company_id,p.inventory_operation_id,p.inventory_entry_no)=(j.tenant_id,j.company_id,j.operation_id,j.entry_no)
          WHERE p.tenant_id=%s AND p.company_id=%s AND p.operation_id=%s ORDER BY p.product_id LIMIT %s""",(*scope,row['operation_id'],MAX_ROWS+1)).fetchall()
        try:
            head=_proof_header(row,scope);saved=row['response'];items=saved['items']
            if (saved['tenant_id'],saved['company_id'])!=scope or not 1<=len(items)==len(positions)<=MAX_ROWS:raise ValueError
            result=[]
            for item,p in zip(items,positions):
                stock=row_for_stock(item)
                if reconcile(stock,item['counted'])!={k:v for k,v in item.items() if k!='inventory_operation_id'}:raise ValueError
                child= str(p['inventory_operation_id']) if p['inventory_operation_id'] else None
                if (item['product_id'],item['product_revision'],item['movement_revision'],item['on_hand'],item['counted'],item['reserved'],item['inventory_operation_id'])!=(str(p['product_id']),p['product_revision'],p['movement_revision'],fmt(p['previous_quantity']),fmt(p['counted_quantity']),fmt(p['reserved_quantity']),child):raise ValueError
                delta=Decimal(item['difference']);journal=None
                if delta:
                    if (child!=str(uuid5(UUID(head['operation_id']),item['product_id'])) or p['inventory_entry_no']!=1
                        or str(p['journal_site'])!=head['site_id'] or str(p['journal_product'])!=item['product_id']
                        or p['action']!=('count_in' if delta>0 else 'count_out') or p['qty']!=abs(delta)
                        or (p['on_hand_before'],p['on_hand_after'],p['reserved_before'],p['reserved_after'])!=(p['previous_quantity'],p['counted_quantity'],p['reserved_quantity'],p['reserved_quantity'])):raise ValueError
                    journal={'operation_id':child,'entry_no':1,'action':p['action'],'quantity':fmt(p['qty']),'occurred_at':p['occurred_at'].isoformat()}
                elif child is not None or p['inventory_entry_no'] is not None:raise ValueError
                result.append({**item,'journal':journal})
            if len({r['product_id'] for r in result})!=len(result) or head['summary']!=summary(items,head['summary']['stock_rows']) or head['summary']['reservation_conflicts']:raise ValueError
            return _reply({'tenant_id':scope[0],'company_id':scope[1],**head,'items':result})
        except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'Stored count proof inconsistent') from None
