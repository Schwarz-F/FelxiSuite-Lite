"""Validierter, rein lesender Lagerjournal-Snapshot einer Serversitzung."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from application.inventory_data_source import _id,_quantity

ACTIONS={'receipt':'Wareneingang','reserve':'Reservierung','release':'Reservierung aufgehoben',
         'issue':'Warenausgang','transfer_out':'Umlagerung (Ausgang)','transfer_in':'Umlagerung (Eingang)','count_in':'Inventur (Zugang)','count_out':'Inventur (Abgang)'}
ROW_KEYS={'operation_id','entry_no','site_id','product_id','actor_id','action','site_name','product_number','product_name','product_revision','actor_name','occurred_at','local_time','qty','on_hand_before','on_hand_after','reserved_before','reserved_after'}


class ServerInventoryJournalDataSource:
    read_only=True
    LIMIT=500

    def __init__(self):
        self._generation=0
        self.clear()

    def clear(self):
        self._generation+=1;self._scope=None;self._query={};self._revision=0
        self._items=[];self._loaded=False;self._truncated=False

    @property
    def authorized(self):return self._scope is not None

    @property
    def loaded(self):return self._loaded

    @property
    def truncated(self):return self._truncated

    def begin(self,session):
        self.clear()
        if not session or not session.company_id or 'inventory.read' not in session.permissions:
            raise PermissionError('Lagerjournal nicht freigegeben.')
        scope=(_id(session.tenant_id),_id(session.company_id))
        if sum((m.get('tenant_id'),m.get('company_id'))==scope for m in session.memberships)!=1:
            raise ValueError('Unternehmenskontext nicht eindeutig.')
        self._scope=scope
        return self._generation,scope

    def set_query(self,query):
        if self._query!=query:
            self._query=deepcopy(query);self._revision+=1
            self._items=[];self._loaded=False;self._truncated=False
        return self._revision

    def request(self):return self._revision,deepcopy(self._query)

    def items(self):return deepcopy(self._items)

    def receive(self,ticket,revision,payload):
        if self._scope is None or ticket!=(self._generation,self._scope) or revision!=self._revision:
            return False
        if (type(payload) is not dict or set(payload)!={'tenant_id','company_id','items','truncated','limit'}
            or (payload['tenant_id'],payload['company_id'])!=self._scope or payload['limit']!=self.LIMIT
            or type(payload['limit']) is not int or type(payload['truncated']) is not bool
            or type(payload['items']) is not list or len(payload['items'])>self.LIMIT
            or (payload['truncated'] and len(payload['items'])!=self.LIMIT)):
            raise ValueError('Lagerjournal-Antwort unvollständig oder fremder Unternehmenskontext.')
        out=[];seen=set();previous=None
        for row in payload['items']:
            if type(row) is not dict or set(row)!=ROW_KEYS:raise ValueError('Ungültiger Journaleintrag.')
            record=dict(row)
            for k in ('operation_id','site_id','product_id','actor_id'):record[k]=_id(row[k])
            key=record['operation_id'],row['entry_no']
            if type(row['entry_no']) is not int or row['entry_no'] not in (1,2) or key in seen or type(row['action']) is not str or row['action'] not in ACTIONS:
                raise ValueError('Doppelter oder ungültiger Journalschlüssel.')
            seen.add(key)
            if type(row['product_revision']) is not int or row['product_revision']<1:raise ValueError('Ungültige Artikelrevision.')
            for k,lim in [('site_name',160),('product_number',160),('product_name',500),('actor_name',200)]:
                if type(row[k]) is not str or not row[k].strip() or len(row[k])>lim or any(ord(c)<32 for c in row[k]):
                    raise ValueError('Ungültige Bezeichnung im Lagerjournal.')
            try:
                stamp=datetime.fromisoformat(row['occurred_at'])
                datetime.strptime(row['local_time'],'%d.%m.%Y %H:%M:%S')
            except (TypeError,ValueError):raise ValueError('Ungültige Journalzeit.') from None
            if stamp.tzinfo is None or stamp.utcoffset() is None:raise ValueError('Journalzeit ohne Zeitzone.')
            ordering=(stamp,UUID(record['operation_id']).int,row['entry_no'])
            if previous is not None and ordering>=previous:raise ValueError('Lagerjournal nicht eindeutig sortiert.')
            previous=ordering
            qty,before,after,rb,ra=(_quantity(row[k]) for k in ('qty','on_hand_before','on_hand_after','reserved_before','reserved_after'))
            if not qty or rb>before or ra>after:raise ValueError('Inkonsistente Journalwerte.')
            # Exact historical deltas; reservations affect available stock, not on hand.
            action=row['action'];delta=after-before;reserved_delta=ra-rb
            if ((action in ('receipt','transfer_in','count_in') and (delta!=qty or reserved_delta!=0))
                or (action in ('transfer_out','count_out') and (delta!=-qty or reserved_delta!=0))
                or (action=='reserve' and (delta!=0 or reserved_delta!=qty))
                or (action=='release' and (delta!=0 or reserved_delta!=-qty))
                or (action=='issue' and (delta!=-qty or reserved_delta not in (0,-qty)))):
                raise ValueError('Journalbewegung stimmt nicht mit Bestandsänderung überein.')
            record['timestamp']=stamp;record['signed_quantity']=reserved_delta if action in ('reserve','release') else delta
            out.append(record)
        self._items=out;self._loaded=True;self._truncated=payload['truncated']
        return True
