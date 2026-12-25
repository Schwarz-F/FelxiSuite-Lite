"""Authoritative scoped record counts; deliberately no fictional finance metrics."""
from fastapi import APIRouter,Depends,Request
from server.auth import AuthContext,require_context,capabilities
from server.resources import _authorize,_scope

router=APIRouter(prefix="/api/v1",tags=["dashboard"])

@router.get("/dashboard-summary")
def summary(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="dashboard")
        role=conn.execute("SELECT role FROM memberships WHERE tenant_id=%s AND company_id=%s AND user_id=%s",(*_scope(ctx),ctx.user_id)).fetchone()
        permissions=capabilities(role["role"]) if role else frozenset()
        counts={}
        if "*" in permissions or "resource.read" in permissions:
            counts.update(customers=0,products=0,suppliers=0)
            rows=conn.execute("SELECT kind,count(*) AS records FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind IN ('customers','products','suppliers') GROUP BY kind",_scope(ctx)).fetchall()
            for row in rows:counts[row["kind"]]=row["records"]
        if "*" in permissions or "order_draft.read" in permissions:
            counts["order_drafts"]=conn.execute("SELECT count(*) AS records FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND NOT locked_by_confirmation",_scope(ctx)).fetchone()["records"]
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"counts":counts}
