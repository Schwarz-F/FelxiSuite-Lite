"""Bind existing native customer history widgets to the scoped server API."""
from copy import deepcopy
from datetime import datetime,date,timezone
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QTreeWidgetItem,QMessageBox
from services import server_customer_history as api


def available(tab):
    owner=tab.app
    return api.allowed(getattr(owner,'client',None),getattr(owner,'session',None))


def context(tab):
    if not available(tab) or not tab._original_nr:return None
    if not tab.tree.selectedItems() or tab.tree.selectedItems()[0].text(0)!=tab._original_nr:return None
    ticket=tab._data_source.history_selection(tab._original_nr,tab._loaded_version)
    if ticket is None:return None
    owner=tab.app;session=owner.session
    if ticket[1]!=(session.tenant_id,session.company_id):return None
    return tab._data_source,session,getattr(owner,'_generation',0),ticket


def clear(tab):
    tab._history_serial=getattr(tab,'_history_serial',0)+1
    tab._history_context=None;tab._history_pending_context=None;tab._history_rows=[];tab._history_truncated=False
    tab.vorgaenge_tabelle.clear();tab.vorgaenge_tabelle.setToolTip('')
    dialog=getattr(tab,'_history_dialog',None)
    if dialog is not None:
        dialog.reject();tab._history_dialog=None


def records(tab):
    if context(tab)!=getattr(tab,'_history_context',None) or tab._history_context is None:return []
    return deepcopy(tab._history_rows)


def labels(row):
    state=row['status']
    if state=='draft':return ('—','Bestellung','—','Entwurf')
    if state=='confirmed_internal':
        stamp=datetime.fromisoformat(row['confirmed_at']).astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')
        return (row['number'],'Bestellung',stamp,'Intern bestätigt')
    stamp=date.fromisoformat(row['document_date']).strftime('%d.%m.%Y') if row['document_date'] else '—'
    return (row.get('archive_number','—'),row['kind'],stamp,
            'Archiviert (intern)' if row.get('archive_number') else 'Entwurf')


def displayed(row):
    number,kind,date,status=labels(row)
    gross=row.get('gross')
    # The source supplies exact decimal strings; no invented zero amount.
    amount=gross.replace('.',',') if gross else '—'
    return (number,kind,date,amount,status)


def refreshed(tab):
    clear(tab);current=context(tab)
    if current is None:return
    tab._history_pending_context=current
    serial=tab._history_serial;source,session,generation,ticket=current
    client=tab.app.client
    def valid():return serial==tab._history_serial and context(tab)==current
    def start():
        if not valid():return
        def received(result):
            if not valid():return
            rows,truncated=result;tab._history_pending_context=None;tab._history_context=current;tab._history_rows=rows;tab._history_truncated=truncated
            for row in rows:
                item=QTreeWidgetItem(displayed(row));item.setTextAlignment(3,Qt.AlignRight|Qt.AlignVCenter)
                item.setData(0,Qt.UserRole,row['id']);tab.vorgaenge_tabelle.addTopLevelItem(item)
            if truncated:
                tab.vorgaenge_tabelle.setToolTip('Die neuesten 250 zentralen Vorgänge; ältere Vorgänge sind in Aufträge zu finden.')
                tab.app.status.setText('Kundenhistorie auf die neuesten 250 zentralen Vorgänge begrenzt.')
            else:tab.vorgaenge_tabelle.setToolTip('Zentrale Entwürfe und freigegebene interne Vorgänge; keine Zahlungsdaten.')
        def failed(err):
            if valid():tab._history_pending_context=None;tab.vorgaenge_tabelle.clear();tab.vorgaenge_tabelle.setToolTip(str(err));tab.app.status.setText(str(err))
        tab.app._submit(lambda:api.load(client,session,ticket[2],ticket[3]),received,on_error=failed,foreground=False)
    # Rapid row navigation coalesces. An old result never enters the new view.
    QTimer.singleShot(90,tab,start)


def selected(tab,item):
    ident=item.data(0,Qt.UserRole) if item else None
    return next((row for row in records(tab) if row['id']==ident),None)


def preview(tab,item):
    row=selected(tab,item);owner=tab.app
    if not row or owner._busy or owner._modal_depth or owner._pending_write is not None:return
    current=context(tab);session=owner.session
    allowed={'draft':owner.client.draft_preview_allowed,'confirmed_internal':owner.client.confirmed_preview_allowed,
             'followup_draft':owner.client.followup_preview_allowed, 'invoice_draft':owner.client.standalone_invoice_allowed}
    if not allowed.get(row['status'],lambda _:False)(session):owner.status.setText('Zentrale Belegvorschau nicht freigegeben.');return
    owner._request_server_order_preview(row,lambda:context(tab)==current and row in records(tab))


def navigate(tab,item,dialog=None):
    row=selected(tab,item);owner=tab.app
    if not row:return
    if dialog is not None:dialog.accept()
    payload={'kind':'order-drafts','id':row['id'],'revision':row['revision'],'number':row.get('number',''),'order':row}
    owner._shared_search_result('navigate',payload,owner.session,owner._generation)
