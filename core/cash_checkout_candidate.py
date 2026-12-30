"""Closed POS tender preparation: exact cents, no checkout or financial effects.

The caller must supply independently authorized, current central cart/catalog,
technical cash-lifecycle events, scoped customer metadata and synthetic card
references. This pure function cannot authorize/charge a payment, reserve
stock, open/modify a register, issue a document, or enforce cross-request
uniqueness. It prepares a strictly validated proposal, not a financial record.
"""
from datetime import datetime
from hashlib import sha256
import json,re
from uuid import UUID

from core.cash_cart_snapshot import command_from_snapshot,snapshot,MAX_CENTS
from core.cash_lifecycle_candidate import checked_command,step,MAX_CENTS as MAX_BALANCE_CENTS

MAX_TENDERS=100
MAX_REGISTER_EVENTS=10000  # matches the separate closed register chain limit
MAX_CONSUMED_EVIDENCE=10000
MAX_REVISION=2**63-1
ZERO="0"*64
_CART_KEYS={"tenant_id","company_id","actor_id","revision","data","unbooked"}
_REGISTER_KEYS={"tenant_id","company_id","register_id","site_id","events"}
_EVENT_KEYS={"technical_candidate","register_id","site_id","revision","actor_id","operation_id","shift_id","kind","command","state","result","occurred_at","prev_sha256","event_sha256"}
_COMMAND_KEYS={"operation_id","tenant_id","company_id","actor_id","cart_revision","cart_sha256","register_id","site_id","register_revision","register_event_sha256","shift_id","tenders"}
_CUSTOMER_KEYS={"tenant_id","company_id","id","revision","active","on_account_authorized"}
_EVIDENCE_KEYS={"id","tenant_id","company_id","actor_id","register_id","shift_id","charged_cents","technical_candidate"}


def _canonical(value):
    try:return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):raise ValueError("Invalid canonical candidate data") from None


def digest(value):
    return sha256(_canonical(value)).hexdigest()


def _same(a,b):
    # Python equates 1 and True. Canonical JSON comparison does not.
    return _canonical(a)==_canonical(b)


def _keys(value,expected):
    if type(value) is not dict or set(value)!=expected:raise ValueError("Invalid technical candidate fields")


def _id(value,*,v4=False):
    if type(value) is not str:raise ValueError("Invalid technical identity")
    try:parsed=UUID(value)
    except (ValueError,AttributeError):raise ValueError("Invalid technical identity") from None
    if str(parsed)!=value or not parsed.int or (v4 and parsed.version!=4):raise ValueError("Invalid technical identity")
    return value


def _sha(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}",value) is None:raise ValueError("Invalid technical snapshot digest")
    return value


def _int(value,maximum,minimum=0):
    if type(value) is not int or not minimum<=value<=maximum:raise ValueError("Invalid exact integer amount or revision")
    return value


def _cent(value,minimum=0):return _int(value,MAX_CENTS,minimum)


def _scope(value):return (_id(value["tenant_id"]),_id(value["company_id"]))


def _cart(dto,catalog):
    if type(dto) is not dict or set(dto) not in (_CART_KEYS,_CART_KEYS|{"stale_product_ids"}) or dto["unbooked"] is not True:raise ValueError("Unbooked central cart required")
    scope=_scope(dto);actor=_id(dto["actor_id"]);revision=_int(dto["revision"],MAX_REVISION,1)
    if "stale_product_ids" in dto and (type(dto["stale_product_ids"]) is not list or dto["stale_product_ids"]):raise ValueError("Cart catalog is stale")
    command=command_from_snapshot(dto["data"])
    if not command["lines"]:raise ValueError("Cannot prepare an empty cart")
    # Do not silently reprice even if its own stored snapshot is well formed.
    if not _same(snapshot(command,catalog),dto["data"]):raise ValueError("Current catalog differs from saved cart")
    return scope,actor,revision,digest(dto["data"]),_cent(dto["data"]["totals"]["gross_cents"])


def verified_register(register):
    """Replay exact `cash_lifecycle_candidate.step` and immutable event digests.

    This checks internal consistency only. The caller must independently obtain
    the complete current scoped chain from a trusted source; hashes alone are
    not a signature, authorization, or proof of a real till balance.
    """
    _keys(register,_REGISTER_KEYS);scope=_scope(register)
    ident,site=(_id(register["register_id"]),_id(register["site_id"]))
    events=register["events"]
    if type(events) is not list or not 1<=len(events)<=MAX_REGISTER_EVENTS:raise ValueError("Missing or oversized technical register chain")
    state=None;previous=ZERO;operations=set();opened_shifts=set()
    for revision,event in enumerate(events,1):
        _keys(event,_EVENT_KEYS)
        if event["technical_candidate"] is not True or event["register_id"]!=ident or event["site_id"]!=site or _int(event["revision"],MAX_REGISTER_EVENTS,1)!=revision or event["prev_sha256"]!=previous:raise ValueError("Technical register chain changed")
        _id(event["actor_id"]);operation=_id(event["operation_id"]);shift=_id(event["shift_id"],v4=True)
        if operation in operations:raise ValueError("Repeated technical operation")
        operations.add(operation)
        if type(event["occurred_at"]) is not str:raise ValueError("Invalid technical event time")
        try:when=datetime.fromisoformat(event["occurred_at"])
        except ValueError:raise ValueError("Invalid technical event time") from None
        if when.tzinfo is None or when.utcoffset() is None:raise ValueError("Unscoped technical event time")
        command=checked_command(event["command"])
        if not _same(command,event["command"]) or command["kind"]!=event["kind"]:raise ValueError("Invalid technical event command")
        if command["kind"]=="opening":
            if shift in opened_shifts:raise ValueError("Repeated technical shift identity")
            opened_shifts.add(shift)
        state,result=step(state,command,shift)
        payload={k:v for k,v in event.items() if k!="event_sha256"}
        if not _same(state,event["state"]) or not _same(result,event["result"]) or digest(payload)!=_sha(event["event_sha256"]):raise ValueError("Invalid technical register calculation or hash")
        previous=event["event_sha256"]
    if not state or state["open"] is not True:raise ValueError("Technical cash shift is not open")
    _id(state["shift_id"],v4=True);_int(state["balance_cents"],MAX_BALANCE_CENTS)
    if state["card_only"] and state["balance_cents"]:raise ValueError("Card-only technical register contains cash")
    return {"tenant_id":scope[0],"company_id":scope[1],"register_id":ident,"site_id":site,"revision":len(events),"event_sha256":previous,"state":dict(state)}


def _customer(customer,tender,scope):
    _keys(customer,_CUSTOMER_KEYS)
    if _scope(customer)!=scope or customer["active"] is not True or customer["on_account_authorized"] is not True or _id(customer["id"])!=_id(tender["customer_id"]) or _int(customer["revision"],MAX_REVISION,1)!=_int(tender["customer_revision"],MAX_REVISION,1):raise ValueError("Current authorized on-account customer required")


def _evidence(records,consumed,scope,actor,head):
    if type(records) is not list or len(records)>MAX_TENDERS or type(consumed) not in (list,tuple) or len(consumed)>MAX_CONSUMED_EVIDENCE:raise ValueError("Invalid synthetic evidence list")
    used=set()
    for ident in consumed:
        ident=_id(ident,v4=True)
        if ident in used:raise ValueError("Duplicate consumed evidence")
        used.add(ident)
    output={}
    for entry in records:
        _keys(entry,_EVIDENCE_KEYS);ident=_id(entry["id"],v4=True)
        if ident in output or ident in used:raise ValueError("Card evidence is not unique or already used")
        if (_scope(entry)!=scope or _id(entry["actor_id"])!=actor or _id(entry["register_id"])!=head["register_id"] or _id(entry["shift_id"],v4=True)!=head["state"]["shift_id"] or entry["technical_candidate"] is not True):raise ValueError("Card evidence differs from technical scope")
        output[ident]=_cent(entry["charged_cents"],1)
    return output


def prepare_checkout(*,cart,catalog,register,request,customer=None,card_evidence=None,consumed_card_evidence=()):
    """Return an immutable-style proposal; never apply its proposed cash delta.

    Cash received includes sale amount, separately specified tip and returned
    change. Card synthetic evidence covers exactly the sale amount plus tip.
    A native full on-account purchase needs current explicitly authorized
    customer metadata and cannot be mixed into cash/card splits. A nonempty
    zero-price/100%-discount cart needs no tender or tip whatsoever.
    """
    scope,actor,cart_revision,cart_sha,gross=_cart(cart,catalog)
    head=verified_register(register);state=head["state"]
    _keys(request,_COMMAND_KEYS);operation=_id(request["operation_id"],v4=True)
    if _scope(request)!=scope or _scope(head)!=scope or _id(request["actor_id"])!=actor or _int(request["cart_revision"],MAX_REVISION,1)!=cart_revision or _sha(request["cart_sha256"])!=cart_sha or _id(request["register_id"])!=head["register_id"] or _id(request["site_id"])!=head["site_id"] or _int(request["register_revision"],MAX_REGISTER_EVENTS,1)!=head["revision"] or _sha(request["register_event_sha256"])!=head["event_sha256"] or _id(request["shift_id"],v4=True)!=state["shift_id"]:raise ValueError("Technical checkout binding changed")
    tenders=request["tenders"]
    if type(tenders) is not list or len(tenders)>MAX_TENDERS:raise ValueError("Invalid tender plan")
    if bool(tenders)!=bool(gross):raise ValueError("Zero gross requires no tender; positive gross requires tender")
    evidence=_evidence([] if card_evidence is None else card_evidence,consumed_card_evidence,scope,actor,head)
    used_card=set();applied=0;cash_sale=0;cash_tips=0;received=0;change=0;card_sale=0;card_tips=0;card_charge=0;on_account=0;balance=state["balance_cents"]
    accepted=[]
    for tender in tenders:
        if type(tender) is not dict:raise ValueError("Invalid tender")
        kind=tender.get("kind")
        if kind=="cash":
            _keys(tender,{"kind","applied_cents","tip_cents","received_cents","change_cents"})
            amount,tip,given,back=(_cent(tender["applied_cents"],1),_cent(tender["tip_cents"]),_cent(tender["received_cents"],1),_cent(tender["change_cents"]))
            if state["card_only"]:raise ValueError("Cash forbidden in a card-only shift")
            if given!=amount+tip+back or back>balance:raise ValueError("Invalid cash received/change or insufficient proposed change")
            balance=_int(balance+given-back,MAX_BALANCE_CENTS)
            cash_sale=_cent(cash_sale+amount);cash_tips=_cent(cash_tips+tip);received=_cent(received+given);change=_cent(change+back)
        elif kind=="card":
            _keys(tender,{"kind","applied_cents","tip_cents","charged_cents","evidence_id"})
            amount,tip,charged=(_cent(tender["applied_cents"],1),_cent(tender["tip_cents"]),_cent(tender["charged_cents"],1));ident=_id(tender["evidence_id"],v4=True)
            if charged!=amount+tip or ident in used_card or evidence.get(ident)!=charged:raise ValueError("Missing or conflicting synthetic card evidence")
            used_card.add(ident);card_sale=_cent(card_sale+amount);card_tips=_cent(card_tips+tip);card_charge=_cent(card_charge+charged)
        elif kind=="on_account":
            _keys(tender,{"kind","applied_cents","customer_id","customer_revision"});amount=_cent(tender["applied_cents"],1)
            if len(tenders)!=1:raise ValueError("On-account tender is an exclusive full purchase")
            _customer(customer,tender,scope);on_account=amount
        else:raise ValueError("Unknown tender type")
        applied=_cent(applied+amount)
        if applied>gross:raise ValueError("Tender exceeds sale gross")
        accepted.append(dict(tender))
    if applied!=gross or set(evidence)!=used_card or (customer is not None and not on_account):raise ValueError("Incomplete gross or unused customer/card evidence")
    tips=_cent(cash_tips+card_tips);_cent(gross+tips)
    delta=_cent(cash_sale+cash_tips)
    if received-change!=delta or card_charge!=card_sale+card_tips or balance!=state["balance_cents"]+delta:raise ValueError("Inconsistent proposed cash/charge totals")
    proposal={"technical_candidate":True,"unbooked":True,"operation_id":operation,"tenant_id":scope[0],"company_id":scope[1],"actor_id":actor,
              "cart_revision":cart_revision,"cart_sha256":cart_sha,"register_id":head["register_id"],"site_id":head["site_id"],"register_revision":head["revision"],"register_event_sha256":head["event_sha256"],"shift_id":state["shift_id"],"card_only":state["card_only"],"request_sha256":digest(request),"tenders":accepted,
              "totals":{"sale_gross_cents":gross,"cash_applied_cents":cash_sale,"card_applied_cents":card_sale,"on_account_cents":on_account,"cash_received_cents":received,"cash_change_cents":change,"card_charge_cents":card_charge,"cash_tip_cents":cash_tips,"card_tip_cents":card_tips,"tip_cents":tips,"cash_before_cents":state["balance_cents"],"proposed_cash_delta_cents":delta,"proposed_cash_after_cents":balance}}
    return {**proposal,"proposal_sha256":digest(proposal)}


def verify_checkout(stored,**inputs):
    """Recalculate an exact proposal from the same authorized source references."""
    expected=prepare_checkout(**inputs)
    if not _same(stored,expected):raise ValueError("Technical checkout proposal changed")
    return expected
