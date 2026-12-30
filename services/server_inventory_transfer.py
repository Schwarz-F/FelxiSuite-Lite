"""Exact scoped precondition and verified response for native Umlagerung."""
from decimal import Decimal
from uuid import UUID
import re
from services.server_client import ServerError


def allowed(client,session):
    return bool(session and not session.expired and 'inventory_transfer_context' in client.features and client.inventory_allowed(session,'write') and client.inventory_allowed(session,'read'))


def _id(value):
    if type(value) is not str or str(UUID(value))!=value or not UUID(value).int:raise ValueError('Invalid transfer identity')
    return value


def _qty(value):
    if type(value) is not str or not re.fullmatch(r'[0-9]{1,13}\.[0-9]{3}',value):raise ValueError('Invalid stock quantity')
    amount=Decimal(value)
    if amount>10**12:raise ValueError('Invalid stock quantity')
    return amount


def _label(value,limit):
    if type(value) is not str or not value.strip() or len(value)>limit or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('Invalid transfer label')
    return value


class InventoryTransfer:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError('Umlagerung nicht freigegeben.')
        self.client,self.session=client,session

    def _checked(self,row,product,source,dest):
        if (type(row) is not dict or set(row)!={'tenant_id','company_id','actor_id','product_id','product_revision','product_name','product_number','source','destination'}
                or (row['tenant_id'],row['company_id'],row['actor_id'],row['product_id'])!=(self.session.tenant_id,self.session.company_id,self.session.user['id'],product)
                or type(row['product_revision']) is not int or not 1<=row['product_revision']<2**63):raise ValueError('Invalid transfer scope')
        _label(row['product_name'],500);_label(row['product_number'],160)
        for k,site in (('source',source),('destination',dest)):
            record=row[k]
            if type(record) is not dict or set(record)!={'site_id','name','on_hand','reserved','available','movement_revision'} or record['site_id']!=site or type(record['movement_revision']) is not int or not 0<=record['movement_revision']<2**63:raise ValueError('Invalid warehouse snapshot')
            _label(record['name'],160)
            if _qty(record['on_hand'])-_qty(record['reserved'])!=_qty(record['available']):raise ValueError('Invalid stock snapshot')
        return row

    def prepare(self,product,source,destination):
        if not allowed(self.client,self.session):raise ServerError('Umlagerung nicht freigegeben.',403)
        product,source,destination=map(_id,(product,source,destination))
        if source==destination:raise ValueError('Quell- und Ziellager müssen verschieden sein.')
        result=self.client._request('GET','/inventory/transfer-context',session=self.session,params={'product_id':product,'site_id':source,'to_site_id':destination})
        try:return self._checked(result,product,source,destination)
        except (ValueError,TypeError,KeyError):raise ServerError('Lagerdaten nicht eindeutig bestätigt.') from None

    def payload(self,context,quantity,operation):
        product=_id(context['product_id']);source=_id(context['source']['site_id']);dest=_id(context['destination']['site_id']);self._checked(context,product,source,dest)
        if type(quantity) is not str or not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,3})?',quantity) or source==dest or UUID(_id(operation)).version!=4:raise ValueError('Ungültige Umlagerung.')
        amount=Decimal(quantity)
        if not 0<amount<=Decimal(context['source']['available']) or amount>10**9 or Decimal(context['destination']['on_hand'])+amount>10**12:raise ValueError('Nicht ausreichend verfügbarer Bestand.')
        expected={'product_revision':context['product_revision']}
        for key in ('source','destination'):expected[key]={k:context[key][k] for k in ('site_id','on_hand','reserved','movement_revision')}
        return {'operation_id':operation,'site_id':source,'to_site_id':dest,'product_id':product,'quantity':format(amount,'.3f'),'expected':expected,'confirmed':True}

    def commit(self,context,quantity,operation):
        if not allowed(self.client,self.session):raise ServerError('Umlagerung nicht freigegeben.',403)
        payload=self.payload(context,quantity,operation);amount=Decimal(payload['quantity'])
        result=self.client._request('POST','/inventory/transfer-confirmed',session=self.session,payload=payload,headers={'Idempotency-Key':operation})
        try:
            if type(result) is not dict or set(result)!={'operation_id','product_id','action','reservation_id','reservation_remaining','entries'} or (result['operation_id'],result['product_id'],result['action'],result['reservation_id'],result['reservation_remaining'])!=(operation,payload['product_id'],'transfer',None,None) or type(result['entries']) is not list or len(result['entries'])!=2:raise ValueError
            for i,(key,action,sign) in enumerate((('source','transfer_out',-1),('destination','transfer_in',1))):
                proof=context[key];expected={'site_id':proof['site_id'],'action':action,'quantity':format(amount,'.3f'),'on_hand_before':proof['on_hand'],'on_hand_after':format(Decimal(proof['on_hand'])+sign*amount,'.3f'),'reserved_before':proof['reserved'],'reserved_after':proof['reserved'],'available_after':format(Decimal(proof['available'])+sign*amount,'.3f')}
                if result['entries'][i]!=expected:raise ValueError
            return result
        except (ValueError,TypeError,KeyError):raise ServerError('Umlagerung nicht eindeutig bestätigt. Nur denselben Vorgang erneut prüfen.',uncertain=True) from None
