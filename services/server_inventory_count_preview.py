"""Exact central count preview; read-only, no local fallback or booking path."""
from core.inventory_count_preview import MAX_ROWS,ident,text,checked_stock,command,reconcile,summary,digest,qty
from uuid import UUID,uuid5
from decimal import Decimal
from services.server_client import ServerError


def allowed(client,session):
    return bool(session and not session.expired and 'inventory_count_preview' in client.features and client.inventory_allowed(session,'read'))


class InventoryCountPreview:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Inventurvorschau nicht freigegeben.')
        self.client,self.session=client,session

    def _checked(self,row,site):
        if type(row) is not dict or set(row)!={'tenant_id','company_id','actor_id','site_id','site_name','items'} or (row['tenant_id'],row['company_id'],row['actor_id'],row['site_id'])!=(self.session.tenant_id,self.session.company_id,self.session.user['id'],site):raise ValueError('Invalid count scope')
        text(row['site_name'],160)
        items=row['items']
        if type(items) is not list or len(items)>MAX_ROWS:raise ValueError('Invalid count context')
        ids=[checked_stock(item)['product_id'] for item in items]
        if ids!=sorted(set(ids)):raise ValueError('Duplicate or unordered count context')
        return row

    def read(self,site):
        if not allowed(self.client,self.session):raise ServerError('Inventurvorschau nicht freigegeben.',403)
        site=ident(site);row=self.client._request('GET','/inventory/count-context',session=self.session,params={'site_id':site})
        try:return self._checked(row,site)
        except (ValueError,TypeError,KeyError):raise ServerError('Inventurstand nicht eindeutig bestätigt.') from None

    def preview(self,context,counts):
        if not allowed(self.client,self.session):raise ServerError('Inventurvorschau nicht freigegeben.',403)
        site=ident(context['site_id']);self._checked(context,site);stock={r['product_id']:r for r in context['items']}
        if type(counts) is not dict or not counts or len(counts)>len(stock) or set(counts)-set(stock):raise ValueError('Nur ausdrücklich gezählte Artikel des gewählten Lagerorts prüfen.')
        commands=[command(stock[k],counts[k]) for k in sorted(counts)]
        result=self.client._request('POST','/inventory/count-preview',session=self.session,payload={'site_id':site,'counts':commands})
        try:
            keys={'tenant_id','company_id','actor_id','site_id','site_name','items','summary','preview_only'}
            if type(result) is not dict or set(result)!=keys or result['preview_only'] is not True or any(result[k]!=context[k] for k in ('tenant_id','company_id','actor_id','site_id','site_name')):raise ValueError
            expected=[reconcile(stock[row['product_id']],row['counted']) for row in commands]
            if result['items']!=expected or type(result['summary']) is not dict or any(type(v) is not int for v in result['summary'].values()) or result['summary']!=summary(expected,result['summary']['stock_rows']):raise ValueError
            return result
        except (ValueError,TypeError,KeyError):raise ServerError('Inventurvorschau nicht eindeutig bestätigt.') from None


def commit_allowed(client,session):
    return bool(allowed(client,session) and 'inventory_count_commit' in client.features and client.inventory_allowed(session,'write'))


class InventoryCountCommit(InventoryCountPreview):
    def payload(self,preview,operation):
        if UUID(ident(operation)).version!=4 or type(preview) is not dict or set(preview)!={'tenant_id','company_id','actor_id','site_id','site_name','items','summary','preview_only'} or preview['preview_only'] is not True:raise ValueError('Invalid count confirmation')
        site=ident(preview['site_id']);keys=('tenant_id','company_id','actor_id','site_id','site_name');stock_keys=('product_id','product_revision','product_name','product_number','on_hand','reserved','available','movement_revision')
        rows=[{k:row[k] for k in stock_keys} for row in preview['items']];self._checked({**{k:preview[k] for k in keys},'items':rows},site)
        if not rows or any(row!=reconcile(stock,row['counted']) for row,stock in zip(preview['items'],rows)) or preview['summary']!=summary(preview['items'],preview['summary']['stock_rows']) or preview['summary']['reservation_conflicts']:raise ValueError('Invalid or conflicting count preview')
        return {'site_id':site,'site_name':preview['site_name'],'operation_id':operation,'preview_sha256':digest(preview),'counts':[command(stock,row['counted']) for stock,row in zip(rows,preview['items'])],'confirmed':True}

    def commit(self,preview,operation):
        if not commit_allowed(self.client,self.session):raise ServerError('Inventurbuchung nicht freigegeben.',403)
        payload=self.payload(preview,operation);result=self.client._request('POST','/inventory/count-confirmed',session=self.session,payload=payload,headers={'Idempotency-Key':operation})
        try:
            if type(result) is not dict or set(result)!=set(preview)|{'operation_id','count_reference'} or result['operation_id']!=operation or UUID(ident(result['count_reference'])).version!=4 or result['preview_only'] is not False:raise ValueError
            expected={**preview,'preview_only':False,'operation_id':operation,'count_reference':result['count_reference'],'items':[{**row,'inventory_operation_id':str(uuid5(UUID(operation),row['product_id'])) if Decimal(row['difference']) else None} for row in preview['items']]}
            if result!=expected:raise ValueError
            return result
        except (ValueError,TypeError,KeyError):raise ServerError('Inventurbuchung nicht eindeutig bestaetigt. Nur denselben Vorgang erneut pruefen.',uncertain=True) from None

def history_allowed(client,session):
    return bool(allowed(client,session) and 'inventory_count_history' in client.features)


class InventoryCountHistory:
    """Bounded, scoped read-only history; never local or current-stock reconstruction."""
    def __init__(self,client,session):
        self.client,self.session=client,session
    def _fetch(self,path,params=None):
        if not history_allowed(self.client,self.session):raise ServerError('Inventurhistorie nicht freigegeben.',403)
        value=self.client._request('GET',path,session=self.session,params=params)
        if type(value) is not dict or (value.get('tenant_id'),value.get('company_id'))!=(self.session.tenant_id,self.session.company_id):
            raise ServerError('Fremder oder unvollständiger Inventurbeleg.')
        return value
    @staticmethod
    def _head(row):
        from datetime import datetime
        if type(row) is not dict or set(row)!={'count_reference','operation_id','site_id','site_name','actor_id','created_at','summary'}:raise ValueError
        for k in ('count_reference','operation_id','site_id','actor_id'):ident(row[k])
        text(row['site_name'],160)
        stamp=datetime.fromisoformat(row['created_at'])
        if stamp.tzinfo is None or stamp.utcoffset() is None:raise ValueError
        totals=row['summary']
        if type(totals) is not dict or set(totals)!={'stock_rows','counted_rows','uncounted_rows','difference_rows','reservation_conflicts'} or any(type(v) is not int or v<0 for v in totals.values()):raise ValueError
        if not 1<=totals['counted_rows']<=totals['stock_rows']<=MAX_ROWS or totals['uncounted_rows']!=totals['stock_rows']-totals['counted_rows'] or totals['difference_rows']>totals['counted_rows'] or totals['reservation_conflicts']:raise ValueError
        return stamp,UUID(row['count_reference']).int
    def recent(self):
        value=self._fetch('/inventory/count-history',{'limit':100})
        try:
            if set(value)!={'tenant_id','company_id','items','limit','truncated'} or type(value['limit']) is not int or value['limit']!=100 or type(value['truncated']) is not bool or type(value['items']) is not list or len(value['items'])>100 or (value['truncated'] and len(value['items'])!=100):raise ValueError
            keys=[self._head(row) for row in value['items']]
            if keys!=sorted(set(keys),reverse=True) or len({row['count_reference'] for row in value['items']})!=len(keys):raise ValueError
            return value
        except (ValueError,TypeError,KeyError):raise ServerError('Inventurhistorie nicht eindeutig bestätigt.') from None
    def proof(self,head):
        from datetime import datetime
        self._head(head);value=self._fetch('/inventory/count-history/'+head['count_reference'])
        try:
            if set(value)!=set(head)|{'tenant_id','company_id','items'} or any(value[k]!=head[k] for k in head) or type(value['items']) is not list or not 1<=len(value['items'])<=MAX_ROWS:raise ValueError
            ids=[];rows=[]
            for row in value['items']:
                stock={k:row[k] for k in ('product_id','product_revision','product_name','product_number','on_hand','reserved','available','movement_revision')}
                expected=reconcile(stock,row['counted']);ids.append(row['product_id']);rows.append(expected)
                child=str(uuid5(UUID(head['operation_id']),row['product_id'])) if Decimal(row['difference']) else None
                if row.get('inventory_operation_id')!=child or {k:v for k,v in row.items() if k not in ('inventory_operation_id','journal')}!=expected:raise ValueError
                j=row['journal']
                if child is None:
                    if j is not None:raise ValueError
                else:
                    if type(j) is not dict or set(j)!={'operation_id','entry_no','action','quantity','occurred_at'} or j['operation_id']!=child or type(j['entry_no']) is not int or j['entry_no']!=1 or j['action']!=('count_in' if Decimal(row['difference'])>0 else 'count_out') or qty(j['quantity'],canonical=True)!=abs(Decimal(row['difference'])):raise ValueError
                    stamp=datetime.fromisoformat(j['occurred_at'])
                    if stamp.tzinfo is None or stamp.utcoffset() is None:raise ValueError
            if ids!=sorted(set(ids)) or summary(rows,head['summary']['stock_rows'])!=head['summary']:raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Inventurbeleg nicht eindeutig bestätigt.') from None


def history_csv(proof):
    """CSV of a freshly verified historical proof; no current-stock reconstruction."""
    import csv
    from io import StringIO
    def literal(value):
        # Spreadsheet formula injection is possible even in quoted CSV cells.
        value = str(value)
        return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
    stream=StringIO(newline='')
    writer=csv.writer(stream,delimiter=';',lineterminator='\r\n')
    writer.writerow(['Historischer Inventurbeleg','Gebucht am (UTC)','Lagerort (historisch)','Lagerort-ID','Erfasst von (ID)',
                     'Bestandszeilen','Gezählt','Ungezählt','Differenzen','Artikel (historisch)','Art.-Nr.','Artikel-ID',
                     'Soll','Ist','Reserviert','Differenz','Journalreferenz','Journalzeit (UTC)'])
    totals=proof['summary']
    for row in proof['items']:
        journal=row['journal']
        writer.writerow([proof['count_reference'],proof['created_at'],literal(proof['site_name']),proof['site_id'],proof['actor_id'],
                         totals['stock_rows'],totals['counted_rows'],totals['uncounted_rows'],totals['difference_rows'],
                         literal(row['product_name']),literal(row['product_number']),row['product_id'],
                         *(row[k].replace('.',',') for k in ('on_hand','counted','reserved','difference')),
                         journal['operation_id'] if journal else '',journal['occurred_at'] if journal else ''])
    return stream.getvalue().encode('utf-8-sig')
