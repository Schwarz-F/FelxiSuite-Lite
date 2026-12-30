"""Strict client-side validation for the native customer-history data source."""
from uuid import UUID
from application.order_draft_data_source import ServerOrderDraftDataSource
from services.server_client import ServerError


def allowed(client,session):
    return bool(client and session and not session.expired and 'customer_order_history' in client.features
                and session.allowed('customers','read') and session.allowed('order-drafts','read'))


def load(client,session,ident,revision):
    if not allowed(client,session):raise ServerError('Kundenvorgänge nicht freigegeben.',403)
    try:
        ident=str(UUID(ident))
        if type(revision) is not int or not 1<=revision<2**63:raise ValueError
    except (ValueError,TypeError,AttributeError):raise ServerError('Kundenidentität nicht eindeutig.') from None
    response=client._request('GET',f'/customers/{ident}/history',session=session,params={'revision':revision})
    try:
        if (type(response) is not dict or set(response)!={'tenant_id','company_id','customer_id','customer_revision','items','truncated'} or
            (response['tenant_id'],response['company_id'],response['customer_id'],response['customer_revision'])!=(session.tenant_id,session.company_id,ident,revision)
            or type(response['customer_revision']) is not int or type(response['items']) is not list or len(response['items'])>250):raise ValueError
        source=ServerOrderDraftDataSource();ticket=source.begin(session)
        if client.internal_order_read_allowed(session):
            source.enable_confirmed_read(session)
            if client.followup_allowed(session):
                source.enable_followup_read(session)
                if "invoice_drafts" in client.features:source.enable_invoice_read(session)
                if "standalone_invoice_drafts" in client.features:source.enable_standalone_invoice_read(session)
            from services.server_confirmation_archive import allowed as archive_allowed
            if archive_allowed(client,session):source.enable_archive_read(session)
        for row in response['items']:
            data=row['data'];keys={'status','customer_snapshot','totals'}
            if data['status']=='confirmed_internal':keys|={'number','confirmed_at','company_profile_revision','external_issuance','stock_effect'}
            elif data['status']=='invoice_draft':keys|={'kind','company_profile_revision','external_issuance','stock_effect','document_date'}
            elif data['status']=='followup_draft':
                keys|={'kind','parent_id','parent_revision','parent_number','company_profile_revision','external_issuance','stock_effect','document_date'}
                if 'archive_number' in data:keys.add('archive_number')
            if set(data)!=keys or set(data['customer_snapshot'])!={'name','kundennr'} or (data['totals'] is not None and set(data['totals'])!={'gross','currency'}):raise ValueError
        source.receive(ticket,(response['items'],response['truncated']))
        return source.rows(),source.truncated
    except (ValueError,TypeError,KeyError,AttributeError,PermissionError):raise ServerError('Kundenvorgänge nicht eindeutig verifiziert.') from None
