"""Read-only central private cart tender calculator; no checkout authority."""
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from core.cash_checkout_candidate import digest,_sha
from core.cash_cart_snapshot import command_from_snapshot,snapshot
from core.cash_tender_preview import checked_tenders,calculate
from server.auth import AuthContext,require_context
from server.cash_cart_drafts import _authorization,_latest,_dto,_catalog
from server.resources import _scope

router=APIRouter(prefix="/api/v1/cash-cart",tags=["unbooked tender calculation only"])

class PreviewCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int
    cart_sha256:str
    mode:str
    tenders:list
    @model_validator(mode="after")
    def checked(self):
        if not 1<=self.revision<2**63:raise ValueError("Persisted nonempty cart revision required")
        _sha(self.cart_sha256);checked_tenders(self.mode,self.tenders);return self

@router.post("/tender-preview")
def preview(payload:PreviewCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request)
        # Shared lock on the already-existing cart/company cursor. No cursor
        # INSERT, order changes, cart mutation or closed candidate access.
        if not conn.execute("SELECT cursor FROM resource_scope_cursor WHERE tenant_id=%s AND company_id=%s FOR SHARE",_scope(ctx)).fetchone():
            raise HTTPException(409,"No persisted cart context")
        dto=_dto(ctx,_latest(conn,scope))
        if dto["revision"]!=payload.revision or digest(dto["data"])!=payload.cart_sha256:
            raise HTTPException(412,"Cart revision or content changed")
        raw=command_from_snapshot(dto["data"]);catalog=_catalog(conn,ctx,{line["product_id"] for line in raw["lines"]})
        try:
            if digest(snapshot(raw,catalog))!=payload.cart_sha256:raise ValueError
        except (ValueError,TypeError,KeyError):raise HTTPException(409,"Cart product unavailable or revision changed") from None
        try:result=calculate(dto["data"],payload.mode,payload.tenders)
        except (ValueError,TypeError,KeyError):raise HTTPException(422,"Invalid hypothetical tender calculation") from None
        return JSONResponse({**dto,"preview":result},headers={"Cache-Control":"no-store"})
