"""Use the original Ansprechpartner widgets with an asynchronous company API."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from services import server_customer_contacts as api


def available(tab,write=False):
    owner=tab.app
    return api.allowed(getattr(owner,"client",None),getattr(owner,"session",None),write)


def context(tab):
    if not available(tab) or not tab._original_nr or not tab.tree.selectedItems():return None
    if tab.tree.selectedItems()[0].text(0)!=tab._original_nr:return None
    ticket=tab._data_source.history_selection(tab._original_nr,tab._loaded_version)
    if ticket is None:return None
    owner=tab.app;session=owner.session
    if ticket[1]!=(session.tenant_id,session.company_id):return None
    return tab._data_source,session,getattr(owner,"_generation",0),ticket,tab._original_nr


def fields(tab):
    return (tab.kontakt_name,tab.kontakt_position,tab.kontakt_email,tab.kontakt_telefon,tab.kontakt_anrede)


def controls(tab):
    loaded=context(tab)==getattr(tab,"_contact_context",None) and context(tab) is not None
    customer=next((k for k in tab._customers() if k.get("kundennr")==tab._original_nr),{})
    writable=loaded and available(tab,True) and not customer.get("archiviert") and customer.get("kundentyp")=="Geschäft" and not getattr(tab,"_contact_busy",False)
    for widget in fields(tab):
        if hasattr(widget,"setReadOnly"):widget.setReadOnly(not writable)
        widget.setEnabled(bool(writable))
    # A Viewer may still filter and select records, without changing fields.
    tab.kontakt_suche.setReadOnly(False);tab.kontakt_suche.setEnabled(bool(loaded))
    for widget in (tab.b_kontakt_neu,tab.b_kontakt_speichern,tab.b_kontakt_loeschen):widget.setEnabled(bool(writable))
    return writable


def clear(tab):
    tab._contact_serial=getattr(tab,"_contact_serial",0)+1
    tab._contact_context=None;tab._contact_pending=None;tab._contact_rows=[];tab._contact_busy=False;tab._contact_retry=None
    tab.kontakt_liste.clear();tab.kontakt_neu();controls(tab)
    tab.kontakt_suche.clear()


def records(tab):
    if context(tab)!=getattr(tab,"_contact_context",None) or tab._contact_context is None:return []
    return deepcopy(tab._contact_rows)


def load(tab,select_id=None):
    clear(tab)
    current=context(tab)
    if current is None:return
    tab._contact_pending=current;serial=tab._contact_serial
    source,session,generation,ticket,number=current;client=tab.app.client
    def valid():return serial==tab._contact_serial and context(tab)==current
    def start():
        if not valid():return
        def received(rows):
            if not valid():return
            tab._contact_pending=None;tab._contact_context=current;tab._contact_rows=rows
            tab._kontakt_id=select_id;tab._kontakte_anzeigen()
            controls(tab)
        def failed(err):
            if valid():
                tab._contact_pending=None;tab.app.status.setText(str(err));controls(tab)
        tab.app._submit(lambda:api.load(client,session,ticket[2],ticket[3],number),received,on_error=failed,foreground=False)
    QTimer.singleShot(60,tab,start)


def refreshed(tab):
    current=context(tab)
    if current!=getattr(tab,"_contact_context",None) and current!=getattr(tab,"_contact_pending",None):clear(tab)
    if current is not None and tab.detail_tabs.currentIndex()==tab.ansprechpartner_tab_index and current not in (getattr(tab,"_contact_context",None),getattr(tab,"_contact_pending",None)):
        load(tab)


def write(tab,delete=False):
    if not controls(tab):return False
    current=context(tab);source,session,generation,ticket,number=current;client=tab.app.client
    row=next((r for r in records(tab) if r["id"]==tab._kontakt_id),None)
    pending=getattr(tab,"_contact_retry",None)
    if delete and not row:return False
    if delete and not pending and QMessageBox.question(tab,"Kontakt löschen","Diesen Ansprechpartner wirklich entfernen?")!=QMessageBox.Yes:return False
    payload=None if delete else dict(zip(api.FIELDS,[w.currentText().strip() if w is tab.kontakt_anrede else w.text().strip() for w in fields(tab)]))
    try:
        if payload is not None:payload=api.normalize(payload)
    except ValueError:
        QMessageBox.warning(tab,"Kontakt","Bitte gültige Kontaktdaten und einen Namen eingeben.");return False
    command={"id":row["id"] if row else str(uuid4()),"revision":row["revision"] if row else 0,"data":payload,"delete":delete,"operation":str(uuid4())}
    if pending:
        if (row and row["id"]!=pending["id"]) or (pending["revision"],pending["data"],pending["delete"])!=(command["revision"],command["data"],command["delete"]):
            QMessageBox.warning(tab,"Kontakt","Vor einer anderen Änderung die unbestätigte Aktion erneut übertragen oder den Kunden neu öffnen.");return False
        command=pending
    tab._contact_retry=command;tab._contact_busy=True;controls(tab)
    serial=tab._contact_serial
    def valid():return context(tab)==current and serial==tab._contact_serial
    def finished(response):
        if not valid():return
        tab._contact_retry=None
        tab.app.status.setText("Ansprechpartner gelöscht." if delete else "Ansprechpartner gespeichert.")
        load(tab,None if delete else response["id"])
    def failed(err):
        if not valid():return
        tab._contact_busy=False
        if getattr(err,"status",None) in (401,403,404,409,412,422):
            tab._contact_retry=None
            tab.app.status.setText(str(err));load(tab)
        else:
            tab.app.status.setText("Übertragung unbestätigt. Dieselbe Aktion erneut ausführen.")
            controls(tab)
    tab.app._submit(lambda:api.mutate(client,session,ticket[2],ticket[3],command),finished,on_error=failed,foreground=False)
    return True
