"""Pure integer-cent state machine for the closed central cash lifecycle candidate.

No checkout, payment, document, tax, TSE or fiscal statement. Opening/deposit/
withdrawal/closing is modeled only as an explicitly isolated technical test.
"""
from core.cash_float_profiles import VALUES,MAX_COUNT
import unicodedata
from uuid import UUID

MAX_CENTS=10**11


def count_cents(counts):
    if type(counts) is not dict or any(type(k) is not str or k not in VALUES or type(v) is not int or not 1<=v<=MAX_COUNT for k,v in counts.items()):
        raise ValueError("Invalid denomination count")
    return sum(VALUES[k]*v for k,v in counts.items())


def _cents(v):
    if type(v) is not int or not 0<=v<=MAX_CENTS:raise ValueError("Invalid exact cent amount")
    return v


def checked_command(data):
    if type(data) is not dict or set(data)!={"kind","amount_cents","count","reason","card_only"} or data["kind"] not in ("opening","deposit","withdrawal","closing"):raise ValueError("Invalid cash lifecycle command")
    kind=data["kind"];amount=_cents(data["amount_cents"]);count=data["count"];reason=data["reason"];card_only=data["card_only"]
    if type(reason) is not str or reason.strip()!=reason or len(reason)>500 or any(unicodedata.category(c).startswith("C") or unicodedata.category(c) in ("Zl","Zp") for c in reason):raise ValueError("Invalid reason")
    if type(card_only) is not bool:raise ValueError("Invalid payment mode")
    if count is not None and count_cents(count)!=amount:raise ValueError("Denomination total differs from amount")
    if kind in ("opening","closing") and count is None:raise ValueError("Opening/closing requires an explicit count")
    if kind in ("deposit","withdrawal") and (amount==0 or not reason or card_only):raise ValueError("Cash movement requires positive amount and reason")
    if card_only and amount:raise ValueError("Card-only count must be zero")
    return {"kind":kind,"amount_cents":amount,"count":dict(count) if count is not None else None,"reason":reason,"card_only":card_only}


def step(previous,command,shift_id):
    value=checked_command(command);kind=value["kind"];amount=value["amount_cents"]
    if previous is not None:
        if type(previous) is not dict or set(previous)!={"open","card_only","balance_cents","shift_id"} or type(previous["open"]) is not bool or type(previous["card_only"]) is not bool:raise ValueError("Invalid previous state")
        _cents(previous["balance_cents"])
        if previous["open"]:
            if str(UUID(previous["shift_id"]))!=previous["shift_id"]:raise ValueError("Invalid previous shift")
        elif previous["balance_cents"] or previous["card_only"] or previous["shift_id"] is not None:raise ValueError("Invalid closed state")
    if kind=="opening":
        if previous and previous["open"]:raise ValueError("Cash shift already open")
        if type(shift_id) is not str or str(UUID(shift_id))!=shift_id or UUID(shift_id).version!=4:raise ValueError("Invalid new shift identity")
        return {"open":True,"card_only":value["card_only"],"balance_cents":amount,"shift_id":shift_id},{"delta_cents":amount,"expected_cents":None,"counted_cents":amount,"difference_cents":None}
    if previous is None or not previous["open"] or previous["shift_id"]!=shift_id or previous["card_only"]!=value["card_only"]:raise ValueError("Cash shift changed or not open")
    before=previous["balance_cents"]
    if kind=="closing":
        diff=amount-before
        if diff and not value["reason"]:raise ValueError("Closing difference needs a reason")
        if previous["card_only"] and (before or amount):raise ValueError("Card-only shift must close with zero cash")
        return {"open":False,"card_only":False,"balance_cents":0,"shift_id":None},{"delta_cents":0,"expected_cents":before,"counted_cents":amount,"difference_cents":diff}
    if previous["card_only"]:raise ValueError("Cash movement in card-only shift")
    delta=amount if kind=="deposit" else -amount;after=_cents(before+delta)
    return {**previous,"balance_cents":after},{"delta_cents":delta,"expected_cents":None,"counted_cents":None,"difference_cents":None}
