"""Pure exact per-product count difference; no adjustment or stock authority."""
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID
import re

MAX_ROWS=2000
MAX_QTY=Decimal('1000000000000')


def ident(value):
    if type(value) is not str or str(UUID(value))!=value or not UUID(value).int:raise ValueError('Invalid count identity')
    return value


def qty(value,*,canonical=False):
    pattern=r'[0-9]{1,13}\.[0-9]{3}' if canonical else r'[0-9]{1,13}(?:[.,][0-9]{1,3})?'
    if type(value) is not str or not re.fullmatch(pattern,value):raise ValueError('Positive or zero quantity with at most three decimals required')
    d=Decimal(value.replace(',','.'))
    if not 0<=d<=MAX_QTY:raise ValueError('Count quantity exceeds limit')
    return d


def text(value,max_length):
    if type(value) is not str or not value.strip() or len(value)>max_length or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('Invalid count label')
    return value


def digest(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def fmt(value):return format(value,'.3f')


def checked_stock(row):
    if type(row) is not dict or set(row)!={'product_id','product_revision','product_name','product_number','on_hand','reserved','available','movement_revision'}:raise ValueError('Invalid stock row')
    ident(row['product_id']);text(row['product_name'],500);text(row['product_number'],160)
    if type(row['product_revision']) is not int or not 1<=row['product_revision']<2**63 or type(row['movement_revision']) is not int or not 0<=row['movement_revision']<2**63:raise ValueError('Invalid stock revision')
    stock,reserved,available=(qty(row[k],canonical=True) for k in ('on_hand','reserved','available'))
    if stock-reserved!=available:raise ValueError('Invalid stock balance')
    return row


def command(row,counted):
    row=checked_stock(row)
    return {**{k:row[k] for k in ('product_id','product_revision','movement_revision','on_hand','reserved')},'counted':fmt(qty(counted))}


def reconcile(stock,counted):
    row=checked_stock(stock);value=qty(counted,canonical=True)
    return {**row,'counted':fmt(value),'difference':fmt(value-qty(row['on_hand'],canonical=True)),
            'reservation_shortfall':fmt(max(Decimal(0),qty(row['reserved'],canonical=True)-value))}


def summary(rows,total):
    if type(total) is not int or not 0<=len(rows)<=total<=MAX_ROWS:raise ValueError('Invalid count summary')
    return {'stock_rows':total,'counted_rows':len(rows),'uncounted_rows':total-len(rows),
            'difference_rows':sum(Decimal(r['difference'])!=0 for r in rows),
            'reservation_conflicts':sum(Decimal(r['reservation_shortfall'])>0 for r in rows)}
