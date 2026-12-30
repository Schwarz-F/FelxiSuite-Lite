"""Pure, bounded catalog projection for an unbooked central POS preparation.

Only fixed-price/fixed-tax, active POS-visible products. No stock, payments,
price overrides, variable tax, lots, image paths, or guessed values.
"""
from decimal import Decimal,InvalidOperation
from uuid import UUID
import unicodedata

MAX_CATALOG=2000
MAX_LINES=100
MAX_COUNT=1000
MAX_GROSS=Decimal('1000000000.00')
FIELDS={'id','revision','number','name','description','category','price','tax'}


def _text(value,length,*,optional=False,multiline=False):
    if type(value) is not str or len(value)>length or (not optional and not value.strip()):raise ValueError('Invalid product text')
    if any((unicodedata.category(c).startswith('C') or unicodedata.category(c) in ('Zl','Zp')) and not(multiline and c in '\n\t\r') for c in value):raise ValueError('Invalid product text')
    return value


def _identity(ident,revision):
    if type(ident) is not str or str(UUID(ident))!=ident or not UUID(ident).int or type(revision) is not int or not 1<=revision<2**63:raise ValueError('Invalid product identity')


def _decimal(value,digits,maximum):
    try:
        d=Decimal(str(value));q=d.quantize(Decimal(1).scaleb(-digits))
        if not d.is_finite() or not 0<=d<=maximum or q!=d:raise ValueError
        return format(q,'f')
    except (InvalidOperation,ValueError,TypeError):raise ValueError('Invalid fixed product price or tax') from None


def project(ident,revision,data):
    """Return canonical card or None for a product not supported by this pilot."""
    _identity(ident,revision)
    if type(data) is not dict:raise ValueError('Invalid product snapshot')
    if any(key in data and type(data[key]) is not bool for key in ('aktiv','pos_sichtbar','steuer_umschaltbar','chargenpflicht')):return None
    if data.get('aktiv') is False or data.get('pos_sichtbar') is False or data.get('steuer_umschaltbar') is True or data.get('chargenpflicht') is True:return None
    if type(data.get('vk_preis')) not in (int,float) or type(data.get('mwst')) not in (int,float):return None
    try:
        return {'id':ident,'revision':revision,'number':_text(data.get('artikelnr'),160),'name':_text(data.get('name'),500),
                'description':_text(data.get('beschreibung',''),8000,optional=True,multiline=True),
                'category':_text(data.get('warengruppe',''),500,optional=True),
                'price':_decimal(data['vk_preis'],2,Decimal('1000000')),'tax':_decimal(data['mwst'],4,Decimal(100))}
    except ValueError:return None


def checked_card(card):
    if type(card) is not dict or set(card)!=FIELDS:raise ValueError('Invalid cash cart card')
    _identity(card['id'],card['revision'])
    _text(card['number'],160);_text(card['name'],500);_text(card['description'],8000,optional=True,multiline=True);_text(card['category'],500,optional=True)
    if type(card['price']) is not str or type(card['tax']) is not str or card['price']!=_decimal(card['price'],2,Decimal('1000000')) or card['tax']!=_decimal(card['tax'],4,Decimal(100)):raise ValueError('Noncanonical sale amount')
    return dict(card)
