"""Original Aerion ribbon + original VorgangAuswahlDialog for private links."""
from uuid import uuid4
from PySide6.QtWidgets import QDialog
from PySide6.QtCore import QSignalBlocker
from services.server_mail_associations import MailAssociation,allowed,target_ok
from services.server_client import ServerError


def _account(tab,row):
    entry=tab._entries.get(row['account']) if row else None
    return dict(entry.account) if entry else None


def can_link(tab):
    if not tab._source.active() or tab.app._busy or tab._list_active or tab._read_active or tab._seen_active or getattr(tab,'_server_association_busy',False):return False
    row=tab._row();bound=tab._source.bound
    if not row or row.get('_server_history_page') or row.get('folder')!='INBOX' or not tab._message or tab._server_displayed_key!=tab._row_key(row):return False
    if not allowed(bound.client,bound.session,write=True):return False
    try:MailAssociation(bound.client,bound.session,row,_account(tab,row));return True
    except (ValueError,TypeError,KeyError,ServerError):return False


def _catalog(bound,travel=False):
    c,s=bound.client,bound.session;rows=[];seen=set()
    def add(kind,row,name,number,typ,status):
        target={'kind':kind,'id':row['id'],'revision':row['revision']}
        if not target_ok(target) or not isinstance(name,str) or not isinstance(number,str):raise ServerError('Ungültiger zentraler Zuordnungsdatensatz.')
        key=kind+':'+target['id']
        if key in seen:raise ServerError('Mehrdeutige zentrale Zuordnungsidentität.')
        seen.add(key);rows.append({'id':key,'typ':typ,'name':name,'nummer':number,'status':status,'_private_target':target})
    if s.allowed('customers','read'):
        customers,more=c.list(s,'customers')
        if more:raise ServerError('Zu viele Kunden für vollständige Zuordnung.')
        for row in customers:
            data=row['data']
            if data.get('archiviert') is not True:add('customers',row,data['name'],data['kundennr'],'Kunde','Aktiv')
    if s.allowed('order-drafts','read'):
        orders,more=c.order_overview(s) if c.internal_order_read_allowed(s) else c.list(s,'order-drafts')
        if more:raise ServerError('Zu viele Vorgänge für vollständige Zuordnung.')
        for row in orders:
            data=row['data'];status=data.get('status')
            if status=='draft':add('order-drafts',row,data['customer_snapshot']['name'],'','Auftragsentwurf','Entwurf')
            elif status=='confirmed_internal' and c.internal_order_read_allowed(s):add('confirmed-orders',row,data['customer_snapshot']['name'],data['number'],'Bestellung','Intern bestätigt')
    if travel:
        from ui.server_travel_mail_response import catalog
        rows.extend(catalog(bound))
    return rows


def _clear_dialog(dialog):
    if dialog is None:return
    dialog._vorgaenge=[];dialog.selected=None
    with QSignalBlocker(dialog.tree):dialog.tree.clear()
    dialog.e_search.clear();dialog.reject()


def clear(tab):
    dialog=getattr(tab,'_server_association_dialog',None)
    tab._server_association_dialog=None;tab._server_association_busy=False;tab._server_travel_clarification_pending=None
    _clear_dialog(dialog)
    response=getattr(tab,'_server_travel_response_dialog',None)
    if response is not None:response.clear_preview()


def assign(tab):
    if not can_link(tab):return False
    row=dict(tab._row());account=_account(tab,row);bound=tab._source.bound;key=tab._row_key(row)
    generation=tab._generation;serial=tab._read_serial
    link=MailAssociation(bound.client,bound.session,row,account)
    from services.server_travel_mail_response import TravelMailResponse,allowed as proposal_allowed
    projection=getattr(tab,'_server_travel_projection',None);proposal_service=None
    def single_selected():
        selected=tab._selected_rows()
        return len(selected)==1 and tab._row_key(selected[0])==key
    if projection is not None and single_selected() and proposal_allowed(bound.client,bound.session):
        try:proposal_service=TravelMailResponse(bound.client,bound.session,row,account,projection)
        except (ValueError,TypeError,KeyError,ServerError):pass

    tab._server_association_busy=True;tab._buttons();tab.status.setText('Private interne Zuordnung wird geladen.')
    def valid():
        return (tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab._read_serial==serial
                and tab._row_key(tab._row())==key and tab._server_displayed_key==key and _account(tab,tab._row())==account and allowed(bound.client,bound.session,write=True))
    def settle():
        if tab._source.active() and tab._source.bound is bound and tab._generation==generation:
            tab._server_association_busy=False;tab._buttons()
    def failed(error):
        if valid():tab.status.setText(str(error))
        settle()
    def saved(result):
        if valid():
            tab.status.setText('Private interne Zuordnung gespeichert.' if result['target'] else 'Private interne Zuordnung aufgehoben.')
            tab.links.setText('Private interne Zuordnung' if result['target'] else '')
            tab.link_open.hide();tab.link_panel.setVisible(bool(result['target']))
        settle()
    def loaded(result):
        if not valid():settle();return
        current,rows=result;target=current['target'];current_id=target['kind']+':'+target['id'] if target else None
        if not rows and not current_id:tab.status.setText('Keine zentralen Kunden oder Vorgänge verfügbar.');settle();return
        from ui.auswahl_dialoge import VorgangAuswahlDialog
        dlg=VorgangAuswahlDialog(rows,titel='Private interne E-Mail-Zuordnung – '+bound.firma,aktuell=current_id,parent=tab)
        tab._server_association_dialog=dlg;tab.app._modal_depth+=1;tab.app._update_controls()
        try:
            accepted=dlg.exec()==QDialog.Accepted
            selected=dlg.selected if accepted else None
            picked_row=next((r for r in rows if selected and r['id']==selected['id']),None)
            picked=picked_row.get('_private_target') if picked_row else None
            proposal_target=picked_row.get('_proposal_target') if picked_row else None
            if selected and picked is None and proposal_target is None:accepted=False
        finally:
            tab._server_association_dialog=None;tab.app._modal_depth-=1;_clear_dialog(dlg);dlg.deleteLater();tab.app._update_controls()
        if not accepted or not valid():settle();return
        if proposal_target is not None:
            if proposal_service is None or not single_selected() or not proposal_allowed(bound.client,bound.session):settle();return
            from ui.server_travel_mail_response import choose
            classification=choose(tab)
            if classification is None or not valid() or not single_selected():settle();return
            def proposed(result):
                if valid() and single_selected() and proposal_allowed(bound.client,bound.session):
                    tab.status.setText('Reiserückmeldung: nur Prüfvorschlag, nicht gespeichert. Keine Annahme bestätigt, kein Versand.')
                    from ui.server_travel_mail_response import run_clarification
                    from services.server_travel_clarifications import allowed as clarification_allowed
                    if clarification_allowed(bound.client,bound.session,write=True):
                        run_clarification(tab,proposal_service,result,lambda:valid() and single_selected(),settle,failed);return
                settle()
            tab.app._submit(lambda:proposal_service.prepare(proposal_target,classification),proposed,on_error=failed,foreground=False)
            return
        if picked==target:settle();return
        operation=str(uuid4());tab.status.setText('Private interne Zuordnung wird gespeichert.')
        tab.app._submit(lambda:link.save(current['revision'],picked,operation),saved,on_error=failed,foreground=False)
    tab.app._submit(lambda:(link.read(),_catalog(bound,proposal_service is not None)),loaded,on_error=failed,foreground=False)
    return True
