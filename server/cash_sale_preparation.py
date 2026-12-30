"""Closed administrative transaction; only a technical receipt/stock snapshot."""
from uuid import UUID
from decimal import Decimal
from psycopg.pq import TransactionStatus
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from core.cash_checkout_candidate import _keys,_COMMAND_KEYS,_scope as _scope_strings,_id,_int,digest,_same,MAX_REVISION,MAX_REGISTER_EVENTS
from core.cash_sale_preparation import prepare_sale,verify_sale,needed_stock,PROOF_KEYS,MAX_STOCK
from server.cash_checkout_candidate import (_scoped_cart,_register,_catalog,_customer,_used_evidence,
    _evidence_ids,_check_evidence,MAX_TENDERS)
from server.cash_lifecycle_candidate import _auth as _register_auth,_chain as _register_chain
from server.resources import _scope,lock_scope
from server.inventory import transfer_movement_revision


def _milliunits(value):
    if not isinstance(value,Decimal) or not value.is_finite():raise ValueError("Invalid central stock quantity")
    scaled=value*1000
    if scaled!=scaled.to_integral_value():raise ValueError("Inexact central stock quantity")
    return _int(int(scaled),MAX_STOCK)

def _stock(conn,ctx,cart,site):
    scope=_scope(ctx)
    # Same lock as actual inventory commands, then read the exact explicitly
    # tracked balance without creating rows or reserving any quantity.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"sortware.inventory:{scope[0]}:{scope[1]}",))
    proof=[]
    for ident,(revision,_) in needed_stock(cart["data"]).items():
        product=conn.execute("SELECT revision FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND id=%s FOR SHARE",(*scope,UUID(ident))).fetchone()
        if not product or product["revision"]!=revision:raise ValueError("Current stock product revision changed")
        row=conn.execute("SELECT on_hand,reserved FROM inventory_balances WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s FOR SHARE",(*scope,UUID(site),UUID(ident))).fetchone()
        if not row:raise ValueError("Explicit tracked stock at exact register site unavailable")
        reserved=conn.execute("SELECT COALESCE(sum(remaining),0) AS total FROM inventory_reservations WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s",(*scope,UUID(site),UUID(ident))).fetchone()["total"]
        if reserved!=row["reserved"]:raise ValueError("Reservation ledger and balance disagree")
        proof.append({"site_id":site,"product_id":ident,"product_revision":revision,
            "on_hand_milliunits":_milliunits(row["on_hand"]),"reserved_milliunits":_milliunits(row["reserved"]),
            "movement_revision":transfer_movement_revision(conn,scope,UUID(site),UUID(ident))})
    return proof

def prepare_sale_candidate(conn,ctx,*,operation_id,request,card_evidence=None,customer_approval=None):
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")
    operation=UUID(_id(operation_id,v4=True));_keys(request,_COMMAND_KEYS)
    scope=tuple(map(str,_scope(ctx)))
    if _scope_strings(request)!=scope or _id(request["actor_id"])!=str(ctx.user_id):raise PermissionError("Scoped technical sale actor required")
    checkout_id=UUID(_id(request["operation_id"],v4=True));register_id=UUID(_id(request["register_id"]))
    if operation==checkout_id:raise ValueError("Distinct preparation identity required")
    cart_revision=_int(request["cart_revision"],MAX_REVISION,1);register_revision=_int(request["register_revision"],MAX_REGISTER_EVENTS,1)
    if type(request["tenders"]) is not list or len(request["tenders"])>MAX_TENDERS:raise ValueError("Invalid tender plan")
    evidence=[] if card_evidence is None else card_evidence;ids=_evidence_ids(evidence)
    fingerprint=digest({"request":request,"card_evidence":evidence,"customer_approval":customer_approval})
    site=_register_auth(conn,ctx,register_id)
    conn.execute("SELECT set_config('sortware.cash_cart_actor',%s,true),set_config('sortware.cash_checkout_actor',%s,true)",(str(ctx.user_id),str(ctx.user_id)))
    try:
        with conn.transaction():
            lock_scope(conn,ctx)
            rows,_,_=_register_chain(conn,ctx,register_id,site)
            entry=conn.execute("SELECT * FROM cash_checkout_candidates WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),checkout_id)).fetchone()
            if not entry or str(entry["actor_id"])!=str(ctx.user_id) or entry["request_sha256"]!=fingerprint or entry["cart_revision"]!=cart_revision or entry["register_revision"]!=register_revision or str(entry["register_id"])!=str(register_id):raise ValueError("Exact prior technical checkout required")
            proposal=entry["payload"]
            if (entry["proposal_sha256"],entry["cart_sha256"],entry["register_event_sha256"])!=(proposal.get("proposal_sha256"),proposal.get("cart_sha256"),proposal.get("register_event_sha256")):raise ValueError("Stored technical checkout changed")
            _check_evidence(conn,ctx,proposal)
            prior=conn.execute("SELECT * FROM cash_sale_preparations WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
            historical=prior is not None
            if historical:
                if str(prior["actor_id"])!=str(ctx.user_id) or str(prior["checkout_operation_id"])!=str(checkout_id) or prior["request_sha256"]!=fingerprint or prior["proposal_sha256"]!=proposal["proposal_sha256"] or len(rows)<register_revision:raise ValueError("Technical sale operation reused")
                stored=prior["payload"]
                if (prior["preparation_sha256"],prior["receipt_sha256"])!=(stored.get("preparation_sha256"),stored.get("receipt_sha256")):raise ValueError("Stored technical sale bindings changed")
                cart=_scoped_cart(conn,ctx,cart_revision)
                # Reconstruct the frozen independently checked source stock,
                # not newly changed quantities. Replay is not another sale.
                stock=[{k:row[k] for k in PROOF_KEYS} for row in stored["stock"]]
            else:
                if conn.execute("SELECT 1 FROM cash_sale_preparations WHERE tenant_id=%s AND company_id=%s AND checkout_operation_id=%s",(*_scope(ctx),checkout_id)).fetchone():raise ValueError("Technical checkout already prepared")
                cart=_scoped_cart(conn,ctx)
                if len(rows)!=register_revision or cart["revision"]!=cart_revision:raise ValueError("Technical sale source revision changed")
                stock=_stock(conn,ctx,cart,site)
            args=dict(operation_id=str(operation),checkout=proposal,stock=stock,cart=cart,
                catalog=_catalog(conn,ctx,cart,historical=historical),register=_register(ctx,register_id,site,rows[:register_revision]),
                request=request,customer=_customer(conn,ctx,request,customer_approval,historical=historical),
                card_evidence=evidence,consumed_card_evidence=_used_evidence(conn,ctx,ids,checkout_id))
            if historical:return verify_sale(stored,**args)
            result=prepare_sale(**args)
            conn.execute("""INSERT INTO cash_sale_preparations(tenant_id,company_id,actor_id,operation_id,checkout_operation_id,proposal_sha256,request_sha256,receipt_sha256,preparation_sha256,payload)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,operation,checkout_id,result["proposal_sha256"],fingerprint,result["receipt_sha256"],result["preparation_sha256"],Jsonb(result)))
            return result
    except UniqueViolation:raise ValueError("Technical sale conflict") from None
