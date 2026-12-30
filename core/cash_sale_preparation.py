"""Closed technical sale/receipt validation snapshot; never a fiscal document."""
from copy import deepcopy
from collections import defaultdict
from core.cash_cart_snapshot import command_from_snapshot
from core.cash_checkout_candidate import verify_checkout,digest,_keys,_id,_int,_same,MAX_REVISION
from core.cash_cart_prepare import MAX_LINES,MAX_COUNT

# inventory balances use NUMERIC(16,3), maximum 10^12 whole units.
MAX_STOCK=10**15
PROOF_KEYS={"site_id","product_id","product_revision","on_hand_milliunits","reserved_milliunits","movement_revision"}

def needed_stock(cart_data):
    raw=command_from_snapshot(cart_data)
    if not raw["lines"]:raise ValueError("Empty technical sale")
    needed=defaultdict(int);revisions={}
    for row in raw["lines"]:
        ident=row["product_id"]
        if ident in revisions and revisions[ident]!=row["product_revision"]:raise ValueError("Conflicting product revisions")
        revisions[ident]=row["product_revision"]
        needed[ident]+=row["quantity"]*1000
    return {ident:(revisions[ident],needed[ident]) for ident in sorted(needed)}

def checked_stock(cart_data,site_id,proof):
    """Compare exact tracked balances from a separately trusted scoped source."""
    site=_id(site_id);needed=needed_stock(cart_data)
    if type(proof) is not list or len(proof)!=len(needed) or len(proof)>MAX_LINES:raise ValueError("Complete explicit tracked stock required")
    rows=[];seen=set()
    for entry in proof:
        _keys(entry,PROOF_KEYS);ident=_id(entry["product_id"])
        if ident in seen or ident not in needed or _id(entry["site_id"])!=site:raise ValueError("Invalid technical stock identity")
        seen.add(ident)
        revision,qty=needed[ident]
        if _int(entry["product_revision"],MAX_REVISION,1)!=revision:raise ValueError("Technical stock product revision changed")
        on_hand=_int(entry["on_hand_milliunits"],MAX_STOCK)
        reserved=_int(entry["reserved_milliunits"],MAX_STOCK)
        _int(entry["movement_revision"],MAX_REVISION)
        if on_hand<reserved or qty>on_hand-reserved:raise ValueError("Insufficient unreserved technical stock")
        rows.append({**entry,"proposed_issue_milliunits":qty,"proposed_on_hand_after_milliunits":on_hand-qty})
    if seen!=set(needed):raise ValueError("Incomplete tracked stock")
    return sorted(rows,key=lambda x:x["product_id"])

def prepare_sale(*,operation_id,checkout,stock,**checkout_inputs):
    """Freeze exact cart/tax/discount/tender/stock projection without booking."""
    operation=_id(operation_id,v4=True);proposal=verify_checkout(checkout,**checkout_inputs)
    if operation==proposal["operation_id"]:raise ValueError("Distinct sale preparation identity required")
    cart=checkout_inputs["cart"]["data"]
    stock_rows=checked_stock(cart,proposal["site_id"],stock)
    # This is deliberately not a legal receipt. It contains fully reconciled
    # immutable source amounts, no real document number or fiscal signature.
    receipt={"technical_candidate":True,"unbooked":True,"not_a_fiscal_document":True,
             "currency":"EUR","tenant_id":proposal["tenant_id"],"company_id":proposal["company_id"],
             "actor_id":proposal["actor_id"],"register_id":proposal["register_id"],"site_id":proposal["site_id"],
             "shift_id":proposal["shift_id"],"cart":deepcopy(cart),
             "tenders":deepcopy(proposal["tenders"]),"tender_totals":deepcopy(proposal["totals"])}
    result={"technical_candidate":True,"unbooked":True,"operation_id":operation,
            "checkout_operation_id":proposal["operation_id"],"tenant_id":proposal["tenant_id"],
            "company_id":proposal["company_id"],"actor_id":proposal["actor_id"],
            "cart_revision":proposal["cart_revision"],"cart_sha256":proposal["cart_sha256"],
            "register_id":proposal["register_id"],"register_revision":proposal["register_revision"],
            "register_event_sha256":proposal["register_event_sha256"],"proposal_sha256":proposal["proposal_sha256"],
            "receipt":receipt,"receipt_sha256":digest(receipt),"stock":stock_rows}
    return {**result,"preparation_sha256":digest(result)}

def verify_sale(stored,**inputs):
    result=prepare_sale(**inputs)
    if not _same(stored,result):raise ValueError("Technical sale preparation changed")
    return result
