"""Nonbinding amount/tax/payment arithmetic; no register or payment evidence."""
from copy import deepcopy
import re
from core.cash_cart_snapshot import command_from_snapshot,MAX_CENTS
from core.cash_checkout_candidate import digest,_int,_sha

MODES={"cash","card","on_account","split"}
MAX_TENDERS=20

def parse_cents(text):
    if type(text) is not str or re.fullmatch(r"[0-9]{1,10}(?:[.,][0-9]{1,2})?",text.strip()) is None:
        raise ValueError("Invalid euro amount")
    whole,_,fraction=text.strip().replace(",",".").partition(".")
    return _int(int(whole)*100+int(fraction.ljust(2,"0") or "0"),MAX_CENTS)

def format_cents(cents):
    _int(cents,MAX_CENTS)
    return f"{cents//100},{cents%100:02d}"

def checked_tenders(mode,tenders):
    if type(mode) is not str or mode not in MODES or type(tenders) is not list or len(tenders)>MAX_TENDERS or (mode!="split" and len(tenders)>1):
        raise ValueError("Invalid hypothetical tender plan")
    result=[]
    for row in tenders:
        if type(row) is not dict:raise ValueError("Invalid hypothetical tender")
        kind=row.get("kind")
        if type(kind) is not str or kind not in ({"cash","card"} if mode=="split" else {mode}):raise ValueError("Invalid hypothetical tender method")
        fields={"kind","applied_cents"}|({"tip_cents","received_cents"} if kind=="cash" else {"tip_cents"} if kind=="card" else set())
        if set(row)!=fields:raise ValueError("Invalid hypothetical tender fields")
        applied=_int(row["applied_cents"],MAX_CENTS,1)
        if kind!="on_account":
            tip=_int(row["tip_cents"],MAX_CENTS)
            _int(applied+tip,MAX_CENTS)
            if kind=="cash" and _int(row["received_cents"],MAX_CENTS,1)<applied+tip:
                raise ValueError("Insufficient hypothetical cash received")
        result.append(dict(row))
    return result

def calculate(data,mode,tenders):
    if not command_from_snapshot(data)["lines"]:raise ValueError("Empty cash cart")
    rows=checked_tenders(mode,tenders);gross=data["totals"]["gross_cents"]
    applied=cash=card=account=tips=given=change=card_due=0
    if not gross and rows:raise ValueError("Zero amount requires no tender")
    for row in rows:
        kind=row["kind"];amount=row["applied_cents"];tip=row.get("tip_cents",0)
        applied+=amount;tips+=tip
        if applied>gross or (mode!="split" and applied!=gross):raise ValueError("Hypothetical tender amount does not match gross")
        if kind=="cash":
            cash+=amount;given+=row["received_cents"];change+=row["received_cents"]-amount-tip
        elif kind=="card":
            card+=amount;card_due+=amount+tip
        else:account+=amount
    for value in (applied,cash,card,account,tips,given,change,card_due,gross+tips):_int(value,MAX_CENTS)
    return {"nonbinding":True,"unbooked":True,"register_available":False,"change_available":None,
            "customer_credit_approved":None,"mode":mode,"cart_sha256":digest(data),
            "cart_totals":deepcopy(data["totals"]),"tenders":rows,
            "planned_cents":applied,"remaining_cents":gross-applied,"hypothetical_cash_applied_cents":cash,
            "hypothetical_card_applied_cents":card,"hypothetical_on_account_cents":account,
            "hypothetical_cash_received_cents":given,"hypothetical_change_cents":change,
            "hypothetical_card_due_cents":card_due,"tip_cents":tips,"gross_plus_tip_cents":gross+tips}
