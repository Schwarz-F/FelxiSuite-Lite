"""Validierter scope- und periodenbezogener Snapshot des zentralen WWS-Reports."""
from copy import deepcopy
import re
from decimal import Decimal,InvalidOperation,localcontext
from datetime import datetime
from uuid import UUID
from application.inventory_data_source import _id,_quantity
from application.inventory_journal_data_source import ACTIONS

PERIODS={'Gesamt':'all','Heute':'today','Letzte 7 Tage':'last7','Dieser Monat':'month','Dieses Jahr':'year'}
COUNTS=('product_count','tracked_count','low_count','movement_count','site_count')


def _decimal(value):
    if type(value) is not str or len(value)>80:raise ValueError('Ungültige Menge im Report.')
    try:d=Decimal(value)
    except InvalidOperation:raise ValueError('Ungültige Menge im Report.') from None
    if not d.is_finite() or abs(d)>10**28:raise ValueError('Reportmenge außerhalb der Grenzen.')
    return d


def _text(value,limit):
    if type(value) is not str or not value.strip() or len(value)>limit or any(ord(c)<32 for c in value):raise ValueError('Ungültige Bezeichnung im Report.')
    return value


class ServerInventoryReportsDataSource:
    read_only=True

    def __init__(self):self._generation=0;self.clear()
    def clear(self):
        self._generation+=1;self._scope=None;self._period='all';self._revision=0;self._snapshot=None;self._valuation_allowed=False
    @property
    def authorized(self):return self._scope is not None
    @property
    def loaded(self):return self._snapshot is not None
    def begin(self,session):
        self.clear()
        if not session or not session.company_id or 'inventory.read' not in session.permissions:raise PermissionError('WWS-Berichte nicht freigegeben.')
        scope=(_id(session.tenant_id),_id(session.company_id))
        if sum((m.get('tenant_id'),m.get('company_id'))==scope for m in session.memberships)!=1:raise ValueError('Unternehmenskontext nicht eindeutig.')
        self._scope=scope;self._valuation_allowed='resource.read' in session.permissions;return self._generation,scope
    def set_period(self,period):
        if period not in PERIODS.values():raise ValueError('Ungültiger Berichtszeitraum.')
        if self._period!=period:self._period=period;self._revision+=1;self._snapshot=None
        return self._revision
    def invalidate(self):
        self._revision+=1;self._snapshot=None
        return self._revision
    def request(self):return self._revision,self._period
    def snapshot(self):return deepcopy(self._snapshot)
    def receive(self,ticket,revision,result):
        if self._scope is None or ticket!=(self._generation,self._scope) or revision!=self._revision:return False
        if (type(result) is not dict or set(result)-{'valuation'}!={'tenant_id','company_id','period','latest','low','sites',*COUNTS}
            or (result['tenant_id'],result['company_id'])!=self._scope or result['period']!=self._period):raise ValueError('Fremder WWS-Bericht.')
        if any(type(result[k]) is not int or result[k]<0 or result[k]>2**63-1 for k in COUNTS):raise ValueError('Ungültige Reportstatistik.')
        if not result['low_count']<=result['tracked_count']<=result['product_count']:raise ValueError('Inkonsistente Bestandsstatistik.')
        for name,count,limit in [('latest','movement_count',15),('low','low_count',500),('sites','site_count',500)]:
            if type(result[name]) is not list or len(result[name])!=min(result[count],limit):raise ValueError('Unvollständige Reporttabelle.')
        seen=set();prior=None
        for row in result['latest']:
            if type(row) is not dict or set(row)!={'operation_id','entry_no','product_id','action','quantity','name','revision','occurred_at','local_time'}:raise ValueError('Ungültige Bewegung.')
            op=_id(row['operation_id']);_id(row['product_id']);_text(row['name'],500)
            if type(row['entry_no']) is not int or row['entry_no'] not in (1,2) or (op,row['entry_no']) in seen or type(row['action']) is not str or row['action'] not in ACTIONS or type(row['revision']) is not int or row['revision']<1:raise ValueError('Ungültige Bewegung.')
            seen.add((op,row['entry_no']))
            if _quantity(row['quantity'])<=0:raise ValueError('Ungültige Bewegungsmenge.')
            try:
                stamp=datetime.fromisoformat(row['occurred_at']);datetime.strptime(row['local_time'],'%d.%m.%Y %H:%M:%S')
            except (TypeError,ValueError):raise ValueError('Ungültige Bewegungszeit.') from None
            if stamp.tzinfo is None or stamp.utcoffset() is None:raise ValueError('Zeitzone fehlt.')
            order=(stamp,UUID(op).int,row['entry_no'])
            if prior is not None and order>=prior:raise ValueError('Bewegungen nicht eindeutig sortiert.')
            prior=order
        seen=set()
        for row in result['low']:
            if type(row) is not dict or set(row)!={'product_id','business_number','revision','name','on_hand','minimum'}:raise ValueError('Ungültiger Unterbestand.')
            pid=_id(row['product_id']);_text(row['business_number'],160);_text(row['name'],500)
            if pid in seen or type(row['revision']) is not int or row['revision']<1:raise ValueError('Artikelbezug nicht eindeutig.')
            seen.add(pid);qty=_decimal(row['on_hand']);minimum=_decimal(row['minimum']) if row['minimum'] is not None else None
            if qty<0 or (qty>0 and (minimum is None or qty>=minimum)):raise ValueError('Kein belegter Unterbestand.')
        seen=set()
        for row in result['sites']:
            if type(row) is not dict or set(row)!={'id','name'}:raise ValueError('Ungültiger Lagerort.')
            sid=_id(row['id']);_text(row['name'],160)
            if sid in seen:raise ValueError('Lagerort nicht eindeutig.')
            seen.add(sid)
        if 'valuation' in result:
            if not self._valuation_allowed:raise ValueError('Lagerwert nicht freigegeben.')
            _check_valuation(result['valuation'],result)
        self._snapshot=deepcopy(result);return True


def _check_valuation(valuation,result):
    if (type(valuation) is not dict or set(valuation)!={'basis','currency','recorded','missing','amount','sites'}
        or valuation['basis']!='current-ek-v1' or valuation['currency']!='EUR'
        or type(valuation['sites']) is not list):raise ValueError('Ungültiger Lagerwert.')
    def check_counts(row,maximum):
        recorded,missing=row['recorded'],row['missing']
        if type(recorded) is not int or type(missing) is not int or not 0<=missing<=recorded<=maximum:
            raise ValueError('Ungültige Preisabdeckung.')
        amount=row['amount']
        if not recorded or missing:
            if amount is not None:raise ValueError('Unvollständiger Lagerwert.')
        elif type(amount) is not str or not re.fullmatch(r'[0-9]{1,40}\.[0-9]{2}',amount):
            raise ValueError('Ungültiger Lagerwert.')
    check_counts(valuation,result['tracked_count'])
    if valuation['recorded']!=result['tracked_count']:raise ValueError('Abweichende Lagerwertbasis.')
    ids=set();expected={r['id'] for r in result['sites']}
    for row in valuation['sites']:
        if type(row) is not dict or set(row)!={'id','recorded','missing','amount'} or type(row['id']) is not str or row['id'] not in expected or row['id'] in ids:
            raise ValueError('Fremder Lagerort im Lagerwert.')
        ids.add(row['id']);check_counts(row,valuation['recorded'])
        if row['missing']>valuation['missing']:raise ValueError('Abweichende Preisabdeckung.')
    if ids!=expected:raise ValueError('Unvollständige Lagerort-Liste.')
    if len(ids)==result['site_count']:
        parts=valuation['sites']
        if not max((r['recorded'] for r in parts),default=0)<=valuation['recorded']<=sum(r['recorded'] for r in parts):
            raise ValueError('Abweichende Lagerwertbasis.')
        if not max((r['missing'] for r in parts),default=0)<=valuation['missing']<=sum(r['missing'] for r in parts):
            raise ValueError('Abweichende Preisabdeckung.')
        if valuation['amount'] is not None:
            # Each location and the overall value are rounded independently once.
            with localcontext() as ctx:
                ctx.prec=100
                total=sum((Decimal(r['amount']) for r in parts if r['amount'] is not None),Decimal(0))
                if abs(total-Decimal(valuation['amount']))>Decimal('0.01')*len(parts):
                    raise ValueError('Inkonsistenter Lagerwert.')

