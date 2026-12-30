"""Revision-fenced native transfer; existing transactional quantity ledger."""
from decimal import Decimal
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from server.inventory_api import _auth,_lock,_uuid,_idempotency,StrictDTO,Confirmation,CommandResult
from server.inventory import apply_inventory,InventoryConflict,transfer_movement_revision,_quantity_text

router=APIRouter(prefix='/api/v1/inventory',tags=['checked inventory transfers'])

class BalanceExpectation(StrictDTO):
    site_id:str
    on_hand:str=Field(pattern=r'^[0-9]{1,13}\.[0-9]{3}$')
    reserved:str=Field(pattern=r'^[0-9]{1,13}\.[0-9]{3}$')
    movement_revision:int=Field(ge=0,lt=2**63)

class TransferExpectation(StrictDTO):
    product_revision:int=Field(ge=1,lt=2**63)
    source:BalanceExpectation
    destination:BalanceExpectation

class Transfer(Confirmation):
    operation_id:str
    site_id:str
    to_site_id:str
    product_id:str
    quantity:str=Field(pattern=r'^[0-9]{1,10}(?:\.[0-9]{1,3})?$')
    expected:TransferExpectation


def _view_site(conn,scope,site,product):
    row=conn.execute('SELECT name,active FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s FOR SHARE',(*scope,site)).fetchone()
    if not row or not row['active']:raise HTTPException(409,'Warehouse unavailable')
    bal=conn.execute('SELECT on_hand,reserved FROM inventory_balances WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s',(*scope,site,product)).fetchone()
    stock,reserved=(bal['on_hand'],bal['reserved']) if bal else (Decimal(0),Decimal(0))
    count=transfer_movement_revision(conn,scope,site,product)
    return {'site_id':site,'name':row['name'],'on_hand':_quantity_text(stock),'reserved':_quantity_text(reserved),'available':_quantity_text(stock-reserved),'movement_revision':count}

@router.get('/transfer-context')
def context(request:Request,site_id:str,to_site_id:str,product_id:str,ctx:AuthContext=Depends(require_context)):
    source,dest,product=map(_uuid,(site_id,to_site_id,product_id))
    if source==dest:raise HTTPException(422,'Distinct destination required')
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);_authorize(conn,ctx,request,permission_prefix='resource');_lock(conn,ctx)
        scope=_scope(ctx)
        row=conn.execute("SELECT revision,business_number,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND id=%s FOR SHARE",(*scope,product)).fetchone()
        if not row:raise HTTPException(409,'Product unavailable')
        locations={site:_view_site(conn,scope,site,product) for site in sorted([source,dest])}
        return JSONResponse({'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'product_id':product,'product_revision':row['revision'],
                             'product_name':row['data']['name'],'product_number':row['business_number'],'source':locations[source],'destination':locations[dest]},headers={'Cache-Control':'no-store'})

@router.post('/transfer-confirmed',response_model=CommandResult)
def transfer(payload:Transfer,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str=Header(alias='Idempotency-Key')):
    ident=_idempotency(idempotency_key,payload.operation_id)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);_authorize(conn,ctx,request,permission_prefix='resource')
        try:return apply_inventory(conn,ctx,action='transfer',operation_id=ident,site_id=payload.site_id,to_site_id=payload.to_site_id,product_id=payload.product_id,quantity=payload.quantity,expected_transfer=payload.expected.model_dump())
        except InventoryConflict as exc:raise HTTPException(409,str(exc)) from None
