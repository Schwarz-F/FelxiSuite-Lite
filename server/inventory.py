"""Internal transactional quantity ledger, no HTTP/POS/financial effect.

Call only after an authorized workflow has validated the current company/user
and opened its transaction. Exact nonnegative balances, per-reservation UUID
and immutable journal/command replay. Future callers must commit their own
business record in the SAME enclosing transaction; this helper does not commit.
Warehouse/site creation, stock opening import and adjustment/correction
workflows are intentionally not exposed in the pilot.
"""
from decimal import Decimal
from hashlib import sha256
import json
import re
from uuid import UUID

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_STEP=Decimal("0.001")
_MAX_QTY=Decimal("1000000000")
_MAX_BALANCE=Decimal("1000000000000")
_QTY=re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,3})?\Z")
_ACTIONS={"receipt","reserve","release","transfer","issue"}


class InventoryConflict(ValueError):
    """Invalid or conflicting stock intent; no balance/journal mutation."""


def _uuid(value, field):
    try:
        ident=UUID(str(value))
    except (ValueError,TypeError):
        raise InventoryConflict(f"Invalid {field}") from None
    if ident.int==0:
        raise InventoryConflict(f"Invalid {field}")
    return str(ident)


def _quantity(value):
    if type(value) is str and _QTY.fullmatch(value):
        qty=Decimal(value)
    elif type(value) is Decimal:
        qty=value
    else:
        raise InventoryConflict("Quantity must be an exact decimal, not binary float")
    if not qty.is_finite() or not 0<qty<=_MAX_QTY or qty!=qty.quantize(_STEP):
        raise InventoryConflict("Quantity must be positive, bounded and at most three decimal places")
    return qty.quantize(_STEP)


def _quantity_text(value):
    return format(value,".3f")


def _intent(*,action,site_id,product_id,quantity,reservation_id,to_site_id):
    if type(action) is not str or action not in _ACTIONS:
        raise InventoryConflict("Unsupported inventory command")
    site,product=_uuid(site_id,"site"),_uuid(product_id,"product")
    qty=_quantity(quantity)
    reservation=_uuid(reservation_id,"reservation") if reservation_id is not None else None
    target=_uuid(to_site_id,"destination") if to_site_id is not None else None
    if action=="transfer":
        if target is None or target==site or reservation is not None:
            raise InventoryConflict("Transfer requires a distinct destination and unreserved stock")
    elif target is not None:
        raise InventoryConflict("Destination only allowed for transfer")
    if action in ("reserve","release") and reservation is None:
        raise InventoryConflict("Reservation identity required")
    if action not in ("reserve","release","issue") and reservation is not None:
        raise InventoryConflict("Reservation identity not allowed")
    return {"action":action,"site_id":site,"product_id":product,
            "quantity":_quantity_text(qty),"reservation_id":reservation,"to_site_id":target},qty


def _journal_entry(site,action,before,after,qty):
    stock,reserved=after
    if not Decimal(0)<=reserved<=stock<=_MAX_BALANCE:
        raise InventoryConflict("Stock or reservation limit would be violated")
    return {"site_id":site,"action":action,"quantity":_quantity_text(qty),
            "on_hand_before":_quantity_text(before[0]),"on_hand_after":_quantity_text(stock),
            "reserved_before":_quantity_text(before[1]),"reserved_after":_quantity_text(reserved),
            "available_after":_quantity_text(stock-reserved)}


def _transfer_expectation(value,site,target):
    if type(value) is not dict or set(value)!={'product_revision','source','destination'}:
        raise InventoryConflict('Invalid transfer revision context')
    rev=value['product_revision']
    if type(rev) is not int or not 1<=rev<2**63:raise InventoryConflict('Invalid product revision')
    result={'product_revision':rev}
    for key,ident in (('source',site),('destination',target)):
        row=value[key]
        if type(row) is not dict or set(row)!={'site_id','on_hand','reserved','movement_revision'} or row['site_id']!=ident or type(row['movement_revision']) is not int or not 0<=row['movement_revision']<2**63:
            raise InventoryConflict('Invalid transfer warehouse revision')
        quantities=[]
        for field in ('on_hand','reserved'):
            if type(row[field]) is not str or not re.fullmatch(r'[0-9]{1,13}\.[0-9]{3}',row[field]):raise InventoryConflict('Invalid transfer balance')
            amount=Decimal(row[field])
            if amount>_MAX_BALANCE:raise InventoryConflict('Transfer balance exceeds limit')
            quantities.append(amount)
        if quantities[1]>quantities[0]:raise InventoryConflict('Invalid reserved transfer balance')
        result[key]={'site_id':ident,'on_hand':_quantity_text(quantities[0]),'reserved':_quantity_text(quantities[1]),'movement_revision':row['movement_revision']}
    return result


def transfer_movement_revision(cur,scope,site,product):
    # The existing journal is append-only with a scoped balance index. Count
    # catches ABA (stock returns to same quantity after intervening movements).
    return cur.execute('SELECT count(*) AS revision FROM inventory_journal WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s',(*scope,site,product)).fetchone()['revision']


def _apply(cur,scope,actor,operation,intent,qty):
    tenant,company=scope
    action,site,product,reservation,target=(intent[k] for k in ("action","site_id","product_id","reservation_id","to_site_id"))
    expected=intent.get("expected_transfer")
    fingerprint=sha256(json.dumps(intent,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    # Company-wide idempotency/reservation lock; explicit balance row locks in
    # stable UUID order additionally protect the actual quantities.
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"sortware.inventory:{tenant}:{company}",))
    cur.execute("""SELECT fingerprint,response,actor_id FROM inventory_commands
                 WHERE tenant_id=%s AND company_id=%s AND operation_id=%s""", (*scope,operation))
    prior=cur.fetchone()
    if prior:
        if prior["fingerprint"]!=fingerprint or (expected is not None and str(prior["actor_id"])!=actor):
            raise InventoryConflict("Operation ID already used for a different stock intent")
        return prior["response"]
    cur.execute("""SELECT data,revision FROM resource_records WHERE tenant_id=%s AND company_id=%s
                 AND kind='products' AND id=%s FOR SHARE""",(*scope,product))
    item=cur.fetchone()
    if not item:
        raise InventoryConflict("Product not available in company")
    if expected is not None and item["revision"]!=expected["product_revision"]:
        raise InventoryConflict("Transfer product revision changed; refresh")
    if action=="reserve" and item["data"].get("aktiv") is False:
        raise InventoryConflict("Inactive product cannot be newly reserved")
    ordered=sorted([site,target] if target is not None else [site])
    for current in ordered:
        cur.execute("""SELECT active FROM inventory_sites
                     WHERE tenant_id=%s AND company_id=%s AND id=%s FOR SHARE""",(*scope,current))
        warehouse=cur.fetchone()
        if not warehouse or not warehouse["active"]:
            raise InventoryConflict("Warehouse not available in company")
        cur.execute("""INSERT INTO inventory_balances(tenant_id,company_id,site_id,product_id)
                     VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(*scope,current,product))
    balances={}
    for current in ordered:
        cur.execute("""SELECT on_hand,reserved FROM inventory_balances
                    WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s FOR UPDATE""",
                    (*scope,current,product))
        row=cur.fetchone()
        balances[current]=(row["on_hand"],row["reserved"])
        cur.execute("""SELECT COALESCE(sum(remaining),0) AS total FROM inventory_reservations
                     WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s""",
                     (*scope,current,product))
        if cur.fetchone()["total"]!=row["reserved"]:
            raise InventoryConflict("Reservation ledger and balance disagree")
    if expected is not None:
        for key,current in (('source',site),('destination',target)):
            stock,reserved=balances[current];proof=expected[key]
            if (proof['on_hand'],proof['reserved'],proof['movement_revision'])!=(_quantity_text(stock),_quantity_text(reserved),transfer_movement_revision(cur,scope,current,product)):
                raise InventoryConflict('Transfer balance revision changed; refresh')
    existing=None
    remaining=None
    if reservation is not None:
        cur.execute("""SELECT site_id,product_id,remaining FROM inventory_reservations
                     WHERE tenant_id=%s AND company_id=%s AND id=%s FOR UPDATE""",(*scope,reservation))
        existing=cur.fetchone()
        if action=="reserve":
            if existing is not None:
                raise InventoryConflict("Reservation already exists")
            remaining=qty
        else:
            if (not existing or str(existing["site_id"])!=site or str(existing["product_id"])!=product
                or existing["remaining"]<qty):
                raise InventoryConflict("Reservation missing, mismatched or insufficient")
            remaining=existing["remaining"]-qty
    stock,reserved=balances[site]
    available=stock-reserved
    if action=="receipt":
        updates={site:(stock+qty,reserved)}
    elif action=="reserve":
        if available<qty:
            raise InventoryConflict("Insufficient available stock")
        updates={site:(stock,reserved+qty)}
    elif action=="release":
        updates={site:(stock,reserved-qty)}
    elif action=="issue":
        if reservation is None:
            if available<qty:
                raise InventoryConflict("Insufficient unreserved stock")
            updates={site:(stock-qty,reserved)}
        else:
            updates={site:(stock-qty,reserved-qty)}
    else:
        if available<qty:
            raise InventoryConflict("Insufficient unreserved stock for transfer")
        dest_stock,dest_res=balances[target]
        updates={site:(stock-qty,reserved),target:(dest_stock+qty,dest_res)}
    entries=[_journal_entry(site,"transfer_out" if target else action,balances[site],updates[site],qty)]
    if target:
        entries.append(_journal_entry(target,"transfer_in",balances[target],updates[target],qty))
    response={"operation_id":operation,"product_id":product,"action":action,"reservation_id":reservation,
              "reservation_remaining":_quantity_text(remaining) if remaining is not None else None,
              "entries":entries}
    cur.execute("""INSERT INTO inventory_commands(tenant_id,company_id,operation_id,actor_id,fingerprint,intent,response)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*scope,operation,actor,fingerprint,Jsonb(intent),Jsonb(response)))
    for current in ordered:
        new_stock,new_res=updates[current]
        cur.execute("""UPDATE inventory_balances SET on_hand=%s,reserved=%s
                    WHERE tenant_id=%s AND company_id=%s AND site_id=%s AND product_id=%s""",
                    (new_stock,new_res,*scope,current,product))
    if action=="reserve":
        cur.execute("""INSERT INTO inventory_reservations(tenant_id,company_id,id,site_id,product_id,original_qty,remaining)
                     VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*scope,reservation,site,product,qty,qty))
    elif reservation is not None:
        cur.execute("""UPDATE inventory_reservations SET remaining=%s
                     WHERE tenant_id=%s AND company_id=%s AND id=%s""",(remaining,*scope,reservation))
    for entry_no,entry in enumerate(entries,start=1):
        cur.execute("""INSERT INTO inventory_journal(tenant_id,company_id,operation_id,entry_no,site_id,product_id,
                 action,qty,on_hand_before,on_hand_after,reserved_before,reserved_after)
                 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*scope,operation,entry_no,entry["site_id"],product,
                 entry["action"],qty,Decimal(entry["on_hand_before"]),Decimal(entry["on_hand_after"]),
                 Decimal(entry["reserved_before"]),Decimal(entry["reserved_after"])))
    return response


def apply_inventory(conn,ctx,*,action,operation_id,site_id,product_id,quantity,
                    reservation_id=None,to_site_id=None,expected_transfer=None):
    """Explicit receipt/reserve/release/transfer/issue. No implicit adjustments.

    Requires a live caller transaction; nested savepoint rolls back the WHOLE
    command if validation or a database write fails (outer transaction must
    still commit the associated business operation). Reservation ID is stable
    and cannot be reused even after consumption/release. Replay preserves
    the response snapshot, not an updated live inventory value.
    """
    if conn.info.transaction_status!=TransactionStatus.INTRANS:
        raise RuntimeError("Inventory command requires an active caller transaction")
    scope=(_uuid(ctx.tenant_id,"tenant"),_uuid(ctx.company_id,"company"))
    actor=_uuid(ctx.user_id,"actor")
    operation=_uuid(operation_id,"operation")
    intent,qty=_intent(action=action,site_id=site_id,product_id=product_id,
                       quantity=quantity,reservation_id=reservation_id,to_site_id=to_site_id)
    if expected_transfer is not None:
        if action!="transfer":raise InventoryConflict("Transfer revision context is only valid for transfers")
        intent["expected_transfer"]=_transfer_expectation(expected_transfer,intent["site_id"],intent["to_site_id"])
    with conn.transaction():  # savepoint only; never commits the caller transaction
        with conn.cursor(row_factory=dict_row) as cur:
            return _apply(cur,scope,actor,operation,intent,qty)
