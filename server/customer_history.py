"""Firmengebundene Kundenvorgänge: lesender Pilot, ohne Zahlungen oder Buchungen."""
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query,Request
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from server.orders import _master

router=APIRouter(prefix='/api/v1',tags=['customer history'])
LIMIT=250

@router.get('/customers/{ident}/history')
def history(ident:UUID,request:Request,revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    cfg=request.app.state.db.config
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request)
        _authorize(conn,ctx,request,permission_prefix='order_draft')
        _master(conn,ctx,'customers',ident,revision)
        scope=(*_scope(ctx),ident)
        confirmed=cfg.internal_order_pilot and ctx.permits('confirmed_order.read')
        if confirmed:_authorize(conn,ctx,request,permission_prefix='confirmed_order')
        sql="""SELECT * FROM (
            SELECT d.id,d.revision,d.data,'draft' AS kind,NULL::text AS number,
                   NULL::timestamptz AS confirmed_at,d.updated_at AS sort_at,
                   NULL::text AS parent_customer,NULL::text AS document_date,NULL::text AS archive_number,NULL::bigint AS archive_revision
            FROM order_drafts d WHERE d.tenant_id=%s AND d.company_id=%s AND d.customer_id=%s AND NOT d.locked_by_confirmation"""
        args=scope
        if confirmed:
            sql+=""" UNION ALL SELECT c.id,c.draft_revision+1,c.snapshot,'confirmed_internal',c.number,c.confirmed_at,c.confirmed_at,
                       c.snapshot->>'customer_id',NULL::text,NULL::text,NULL::bigint
                FROM confirmed_orders c JOIN order_drafts d USING(tenant_id,company_id,id)
                WHERE c.tenant_id=%s AND c.company_id=%s AND d.customer_id=%s AND d.locked_by_confirmation
                AND c.snapshot->>'central_confirmation'='true'"""
            args+=scope
            if cfg.followup_draft_pilot and ctx.permits('company_profile.read'):
                _authorize(conn,ctx,request,permission_prefix='company_profile')
                archive_join='';archive_cols='NULL::text,NULL::bigint'
                if cfg.confirmation_archive_pilot:
                    archive_join=' LEFT JOIN confirmation_archive ca ON ca.tenant_id=f.tenant_id AND ca.company_id=f.company_id AND ca.id=f.id'
                    archive_cols='ca.number,ca.draft_revision'
                sql+=""" UNION ALL SELECT f.id,COALESCE(fd.revision,1),f.snapshot || jsonb_build_object('draft_details',COALESCE(fd.details,f.initial_details)-'deposit_proposals'),'followup_draft',NULL::text,NULL::timestamptz,f.created_at,
                           c.snapshot->>'customer_id',COALESCE(fd.details,f.initial_details)->>'document_date',"""+archive_cols+"""
                    FROM followup_drafts f JOIN confirmed_orders c ON c.tenant_id=f.tenant_id AND c.company_id=f.company_id AND c.id=f.parent_id
                    JOIN order_drafts d ON c.tenant_id=d.tenant_id AND c.company_id=d.company_id AND c.id=d.id
                    LEFT JOIN followup_draft_details fd ON fd.tenant_id=f.tenant_id AND fd.company_id=f.company_id AND fd.id=f.id"""+archive_join+"""
                    WHERE f.tenant_id=%s AND f.company_id=%s AND d.customer_id=%s AND d.locked_by_confirmation
                    AND c.snapshot->>'central_confirmation'='true'"""
                args+=scope
                sql+=""" UNION ALL SELECT i.id,i.revision,i.data,'invoice_draft',NULL::text,NULL::timestamptz,i.updated_at,
                    i.customer_id::text,i.data->'details'->>'document_date',NULL::text,NULL::bigint
                    FROM invoice_drafts i WHERE i.tenant_id=%s AND i.company_id=%s AND i.customer_id=%s"""
                args+=scope
        records=conn.execute(sql+') AS customer_records ORDER BY sort_at DESC,id LIMIT %s',(*args,LIMIT+1)).fetchall()
        rows=[];seen=set()
        for row in records[:LIMIT]:
            try:
                data=row['data'];status=row['kind'];rid=str(row['id'])
                if rid in seen or data['status']!=status:raise ValueError
                if status=="followup_draft" and data.get("kind")=="Rechnung":
                    from server.followup_details import invoice_amounts
                    data=invoice_amounts(data,data["draft_details"])
                seen.add(rid)
                if status=='draft':
                    if data['customer_id']!=str(ident):raise ValueError
                elif row['parent_customer']!=str(ident) or data['external_issuance'] is not False or data['stock_effect'] is not False:
                    raise ValueError
                display={'status':status,'customer_snapshot':{k:data['customer_snapshot'][k] for k in ('name','kundennr')},
                         'totals':None if data['totals'] is None else {k:data['totals'][k] for k in ('gross','currency')}}
                if status=='confirmed_internal':
                    if data['number']!=row['number'] or data['kind']!='Bestellung' or data['central_confirmation'] is not True:raise ValueError
                    display.update(number=row['number'],confirmed_at=row['confirmed_at'].isoformat(),company_profile_revision=data['company_profile_revision'],external_issuance=False,stock_effect=False)
                elif status=='invoice_draft':
                    from server.invoice_drafts import _dto as invoice_dto
                    invoice_dto({**row,"customer_id":row["parent_customer"]})
                    display.update({k:data[k] for k in ('kind','company_profile_revision','external_issuance','stock_effect')})
                    display['document_date']=row['document_date']
                elif status=='followup_draft':
                    display.update({k:data[k] for k in ('kind','parent_id','parent_revision','parent_number','company_profile_revision','external_issuance','stock_effect')})
                    display['document_date']=row['document_date']
                    if row['archive_number'] is not None:
                        if display['kind']!='Bestellbestätigung' or row['archive_revision']!=row['revision']:raise ValueError
                        display['archive_number']=row['archive_number']
                rows.append({'id':rid,'revision':row['revision'],'data':display})
            except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise HTTPException(409,'Customer history identity not verified') from None
        return {'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'customer_id':str(ident),'customer_revision':revision,
                'items':rows,'truncated':len(records)>LIMIT}
