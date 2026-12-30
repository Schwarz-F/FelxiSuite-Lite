"""Read-only central count comparison over explicit persisted warehouse rows."""
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from server.inventory_api import _auth,_lock,_uuid,StrictDTO
from core.inventory_count_preview import MAX_ROWS,checked_stock,command,reconcile,summary,fmt,qty,text

router=APIRouter(prefix='/api/v1/inventory',tags=['inventory count preview only'])

class Count(StrictDTO):
    product_id:str
    product_revision:int=Field(ge=1,lt=2**63)
    movement_revision:int=Field(ge=0,lt=2**63)
    on_hand:str=Field(pattern=r'^[0-9]{1,13}\.[0-9]{3}$')
    reserved:str=Field(pattern=r'^[0-9]{1,13}\.[0-9]{3}$')
    counted:str=Field(pattern=r'^[0-9]{1,13}\.[0-9]{3}$')

class Preview(StrictDTO):
    site_id:str
    counts:list[Count]=Field(min_length=1,max_length=MAX_ROWS)


def _snapshot(conn,ctx,request,site):
    _auth(conn,ctx,request);_authorize(conn,ctx,request,permission_prefix='resource');_lock(conn,ctx)
    scope=_scope(ctx)
    warehouse=conn.execute('SELECT name,active FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s',(*scope,site)).fetchone()
    if not warehouse or not warehouse['active']:raise HTTPException(409,'Warehouse unavailable')
    rows=conn.execute("""SELECT b.product_id,b.on_hand,b.reserved,p.revision,p.business_number,p.data->>'name' AS name,
         (SELECT count(*) FROM inventory_journal j WHERE (j.tenant_id,j.company_id,j.site_id,j.product_id)=(b.tenant_id,b.company_id,b.site_id,b.product_id)) AS movement_revision,
         (SELECT COALESCE(sum(r.remaining),0) FROM inventory_reservations r WHERE (r.tenant_id,r.company_id,r.site_id,r.product_id)=(b.tenant_id,b.company_id,b.site_id,b.product_id)) AS reservation_total
         FROM inventory_balances b LEFT JOIN resource_records p ON (p.tenant_id,p.company_id,p.id)=(b.tenant_id,b.company_id,b.product_id) AND p.kind='products'
         WHERE b.tenant_id=%s AND b.company_id=%s AND b.site_id=%s ORDER BY b.product_id LIMIT %s""",(*scope,site,MAX_ROWS+1)).fetchall()
    if len(rows)>MAX_ROWS:raise HTTPException(409,'Inventory count context exceeds bounded preview limit')
    try:
        text(warehouse['name'],160);items=[]
        for row in rows:
            if row['reserved']!=row['reservation_total']:raise ValueError
            items.append(checked_stock({'product_id':str(row['product_id']),'product_revision':row['revision'],'product_name':row['name'],'product_number':row['business_number'],
                'on_hand':fmt(row['on_hand']),'reserved':fmt(row['reserved']),'available':fmt(row['on_hand']-row['reserved']),'movement_revision':row['movement_revision']}))
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid current count context') from None
    return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'site_id':site,'site_name':warehouse['name'],'items':items}


def _reply(data):return JSONResponse(data,headers={'Cache-Control':'no-store'})

@router.get('/count-context')
def context(request:Request,site_id:str,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:return _reply(_snapshot(conn,ctx,request,_uuid(site_id)))


@router.post('/count-preview')
def preview(payload:Preview,request:Request,ctx:AuthContext=Depends(require_context)):
    site=_uuid(payload.site_id);counts=[row.model_dump() for row in payload.counts]
    try:
        identities=[_uuid(r['product_id']) for r in counts]
        if len(set(identities))!=len(identities):raise ValueError
        for row,ident in zip(counts,identities):
            if row['product_id']!=ident or qty(row['reserved'],canonical=True)>qty(row['on_hand'],canonical=True):raise ValueError
            qty(row['counted'],canonical=True)
    except ValueError:raise HTTPException(422,'Invalid or duplicate count') from None
    with request.app.state.db.connection() as conn:
        snapshot=_snapshot(conn,ctx,request,site);rows={r['product_id']:r for r in snapshot['items']};results=[]
        for expected in counts:
            stock=rows.get(expected['product_id'])
            if stock is None or command(stock,expected['counted'])!=expected:raise HTTPException(409,'Warehouse or product revision changed; reload count context')
            results.append(reconcile(stock,expected['counted']))
        return _reply({**snapshot,'items':results,'summary':summary(results,len(rows)),'preview_only':True})
