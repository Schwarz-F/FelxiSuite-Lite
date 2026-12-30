"""Read-only central fixed-price catalog for the native unbooked POS cart."""
from fastapi import APIRouter,Depends,HTTPException,Request
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from core.cash_cart_prepare import MAX_CATALOG,project

router=APIRouter(prefix='/api/v1/cash-cart',tags=['cash cart preparation (read only)'])

@router.get('/catalog')
def catalog(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix='cash_cart_prepare')
        _authorize(conn,ctx,request,permission_prefix='resource')
        _authorize(conn,ctx,request,write=True,permission_prefix='order_draft')
        rows=conn.execute("SELECT id,revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' ORDER BY id LIMIT %s",(*_scope(ctx),MAX_CATALOG+1)).fetchall()
        if len(rows)>MAX_CATALOG:raise HTTPException(409,'Too many products for complete cash cart catalog')
        try:items=[p for r in rows if (p:=project(str(r['id']),r['revision'],r['data'])) is not None]
        except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid product catalog snapshot') from None
        return {'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'actor_id':ctx.user_id,'items':items,'excluded':len(rows)-len(items)}
