"""Authoritative, unbooked central POS cart calculation, integer cents only.

No checkout, stock, tax receipt, payment, document number or other mutation.
Products are resolved by exact central catalog identity and revision, never by
client-supplied prices or names. Native discount amount semantics are retained.
"""
from collections import defaultdict
import json
from decimal import Decimal,ROUND_HALF_UP
from uuid import UUID
from core.cash_cart_prepare import checked_card,MAX_LINES,MAX_COUNT,MAX_GROSS

MAX_CENTS=int(MAX_GROSS*100)
MAX_RECEIPT_DISCOUNTS=100


def _uuid(value):
    if type(value) is not str:raise ValueError("Invalid cart identity")
    parsed=UUID(value)
    if str(parsed)!=value or not parsed.int or parsed.version!=4:raise ValueError("Invalid cart identity")
    return value


def _product_id(value):
    if type(value) is not str or str(UUID(value))!=value or not UUID(value).int:raise ValueError("Invalid product identity")
    return value


def _int(value,maximum,minimum=0):
    if type(value) is not int or not minimum<=value<=maximum:raise ValueError("Invalid cart amount or quantity")
    return value


def command(raw):
    if type(raw) is not dict or set(raw)!={"lines","receipt_discounts"}:raise ValueError("Invalid cart command")
    rows=raw["lines"];discounts=raw["receipt_discounts"]
    if type(rows) is not list or type(discounts) is not list or len(rows)>MAX_LINES or len(discounts)>MAX_RECEIPT_DISCOUNTS:raise ValueError("Cart limit exceeded")
    out=[];seen=set()
    for row in rows:
        if type(row) is not dict or set(row)!={"id","product_id","product_revision","quantity","discount_cents"}:raise ValueError("Invalid cart position")
        ident=_uuid(row["id"])
        if ident in seen:raise ValueError("Duplicate cart identity")
        seen.add(ident)
        out.append({"id":ident,"product_id":_product_id(row["product_id"]),"product_revision":_int(row["product_revision"],2**63-1,1),"quantity":_int(row["quantity"],MAX_COUNT,1),"discount_cents":_int(row["discount_cents"],MAX_CENTS)})
    rest=[]
    for discount in discounts:
        if type(discount) is not dict or set(discount)!={"id","amount_cents"}:raise ValueError("Invalid receipt discount")
        ident=_uuid(discount["id"])
        if ident in seen:raise ValueError("Duplicate cart identity")
        seen.add(ident);rest.append({"id":ident,"amount_cents":_int(discount["amount_cents"],MAX_CENTS,1)})
    return {"lines":out,"receipt_discounts":rest}


def _allocate(amount,buckets):
    total=sum(buckets.values())
    if not 0<=amount<=total:raise ValueError("Discount exceeds gross")
    if not amount:return {}
    quotient={};remainder={}
    for rate,gross in buckets.items():
        if gross<=0:continue
        quotient[rate],remainder[rate]=divmod(amount*gross,total)
    rest=amount-sum(quotient.values())
    for rate in sorted(remainder,key=lambda rate:(remainder[rate],rate),reverse=True)[:rest]:quotient[rate]+=1
    if sum(quotient.values())!=amount or any(value>buckets[rate] for rate,value in quotient.items()):raise ValueError("Discount distribution failed")
    return {rate:value for rate,value in quotient.items() if value}


def snapshot(raw,catalog):
    data=command(raw)
    if type(catalog) is not dict:raise ValueError("Invalid central catalog")
    buckets=defaultdict(int);positions=[];gross=0;position_discount=0
    for row in data["lines"]:
        product=checked_card(catalog.get(row["product_id"]))
        if (product["id"],product["revision"])!=(row["product_id"],row["product_revision"]):raise ValueError("Central product revision changed")
        unit=int(Decimal(product["price"])*100);rate=Decimal(product["tax"])
        original=unit*row["quantity"];discount=min(row["discount_cents"],original)
        gross+=original;position_discount+=discount
        if gross>MAX_CENTS:raise ValueError("Cart gross exceeds limit")
        buckets[rate]+=original-discount
        positions.append({**row,"product":product,"unit_cents":unit,"original_gross_cents":original,"effective_discount_cents":discount,"after_position_discount_cents":original-discount})
    applied=[];receipt_discount=0
    for row in data["receipt_discounts"]:
        amount=min(row["amount_cents"],sum(buckets.values()));distribution=_allocate(amount,buckets)
        for rate,value in distribution.items():buckets[rate]-=value
        receipt_discount+=amount
        applied.append({**row,"effective_cents":amount,"by_tax":[{"tax":format(rate,".4f"),"amount_cents":distribution[rate]} for rate in sorted(distribution,reverse=True)]})
    groups=[]
    for rate in sorted(buckets,reverse=True):
        amount=buckets[rate];tax=int((Decimal(amount)*rate/(100+rate)).quantize(Decimal(1),rounding=ROUND_HALF_UP))
        groups.append({"tax":format(rate,".4f"),"gross_cents":amount,"net_cents":amount-tax,"tax_cents":tax})
    net=sum(g["net_cents"] for g in groups);tax=sum(g["tax_cents"] for g in groups);total=sum(g["gross_cents"] for g in groups)
    if total!=gross-position_discount-receipt_discount or net+tax!=total or any(g["gross_cents"]<0 for g in groups):raise ValueError("Inconsistent cart totals")
    return {"lines":positions,"receipt_discounts":applied,"totals":{"original_gross_cents":gross,"position_discount_cents":position_discount,"receipt_discount_cents":receipt_discount,"gross_cents":total,"net_cents":net,"tax_cents":tax,"tax_groups":groups}}


def command_from_snapshot(data):
    if type(data) is not dict or set(data)!={"lines","receipt_discounts","totals"} or type(data["lines"]) is not list or type(data["receipt_discounts"]) is not list:raise ValueError("Invalid cart snapshot")
    try:
        raw={"lines":[{k:row[k] for k in ("id","product_id","product_revision","quantity","discount_cents")} for row in data["lines"]],"receipt_discounts":[{k:row[k] for k in ("id","amount_cents")} for row in data["receipt_discounts"]]}
        cards={row["product_id"]:row["product"] for row in data["lines"]}
        if json.dumps(snapshot(raw,cards),sort_keys=True,allow_nan=False)!=json.dumps(data,sort_keys=True,allow_nan=False):raise ValueError
        return command(raw)
    except (ValueError,TypeError,KeyError,AttributeError):raise ValueError("Invalid cart snapshot") from None
