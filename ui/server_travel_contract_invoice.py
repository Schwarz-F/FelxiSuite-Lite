"""Original native Rechnung editor for explicitly linked unissued preparations."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QLabel,QMessageBox
from application.order_draft_data_source import ServerInvoiceEditorContext,ServerInvoiceReadContext
from core.travel_contract_invoice_fields import checked_command,checked_snapshot
from core.travel_contract_draft_fields import plan_hash
from services.server_travel_contract_invoices import TravelContractInvoicesClient,allowed
from services.server_client import ServerError


class LinkedInvoiceContext(ServerInvoiceEditorContext):
    pinned_customer=True
    allow_creditor_switch=False
    def __init__(self,client,session,source,record,customers,products):
        if not allowed(client,session,write=True):raise PermissionError("Verknüpfter Rechnungsentwurf nicht freigegeben.")
        self.client=client;contract=source["contract"];data=contract["data"]
        self.source={"id":contract["id"],"revision":contract["revision"]};self.source_sha=plan_hash(data)
        self.pinned_ref=(data["customer_id"],data["customer_revision"])
        matching=[r for r in customers if (r["id"],r["revision"])==self.pinned_ref]
        if len(matching)!=1:raise ValueError("Kunde aus der Reiseplanung ist nicht mehr auf dem geprüften Stand.")
        if record:
            snapshot=checked_snapshot(record["data"])
            if snapshot["source_contract"]!=self.source or snapshot["source_contract_sha256"]!=self.source_sha:raise ValueError("Reisevertragsquelle abweichend.")
            view={**snapshot,"status":"invoice_draft"}
        else:view={}
        super().__init__(session,record["id"] if record else str(uuid4()),record["revision"] if record else None,view,matching,products,company_revision=data["company_profile_revision"],allow_free_positions=True)
        if self.pinned_ref not in self.customers:raise ValueError("Verknüpfter Kunde nicht freigegeben.")

    def valid_host(self,win):
        return super().valid_host(win) and win.client is self.client and win._shared_write_preview and allowed(self.client,self.session,write=True)

    def prepare_save(self,raw,*,make_operation=True):
        if not allowed(self.client,self.session,write=True) or (raw.get("customer_id"),raw.get("customer_revision"))!=self.pinned_ref:raise PermissionError("Kundenquelle des Reisevertrags unveränderlich.")
        pending=super().prepare_save(raw,make_operation=make_operation);ordinary=pending["data"]
        command=checked_command({"source_contract":self.source,"customer_revision":ordinary["customer_revision"],"company_revision":ordinary["company_revision"],"details":ordinary["details"],"lines":ordinary["lines"],"note":ordinary["note"]})
        return {**pending,"resource":"travel-contract-invoice-draft","revision":self.revision or 0,"data":command,"source_contract_sha256":self.source_sha}


class LinkedInvoiceReadContext(ServerInvoiceReadContext):
    def __init__(self,client,session,selected,record):
        if not allowed(client,session):raise PermissionError("Verknüpfte Rechnungsentwürfe nicht freigegeben.")
        self.client=client;snapshot=checked_snapshot(record["data"]);source=snapshot["source_contract"]
        if (source["id"],source["revision"])!=(selected["parent_id"],selected["parent_revision"]):raise ValueError("Verknüpfte Rechnungsquelle abweichend.")
        super().__init__(session,selected,{"id":record["id"],"revision":record["revision"],"data":{**snapshot,"status":"invoice_draft"}})
    def valid_host(self,win):
        return super().valid_host(win) and win.client is self.client and allowed(self.client,self.session)


def can_open(win,*,edit=False):
    source=win._shared_sources.get("order-drafts")
    return bool(source and source.loaded and source.allow_travel_contract_invoices and win._resource=="order-drafts" and not win._busy and not win._modal_depth
                and win._pending_write is None and win._shared_saved_number is None and win.tabs.currentWidget() in (win.uebersicht_tab,win.beleg_dokumente_tab)
                and (not edit or win._shared_write_preview) and allowed(win.client,win.session,write=edit))


def can_create(win):
    return can_open(win,edit=True) and win._active_order_view().server_travel_contract_selection() is not None


def can_edit(win):
    return can_open(win,edit=True) and win._active_order_view().server_travel_contract_invoice_selection() is not None


def open_dialog(win,*,create=False,edit=False):
    if not can_open(win,edit=edit or create):return
    if create and not can_create(win):return
    selected=win._active_order_view().server_travel_contract_selection() if create else win._active_order_view().server_travel_contract_invoice_selection()
    if selected is None:return
    generation=win._generation;session=win.session
    def current():
        return (generation==win._generation and session is win.session and can_open(win,edit=edit or create)
                and (win._active_order_view().server_travel_contract_selection() if create else win._active_order_view().server_travel_contract_invoice_selection())==selected)
    def load():
        service=TravelContractInvoicesClient(win.client,session)
        record=service.read(selected["id"]) if not create else None
        if not create and not edit:return record,None,None,None
        contract_sel=selected if create else {"id":record["data"]["source_contract"]["id"],"revision":record["data"]["source_contract"]["revision"],"status":"travel_contract_draft","kind":"Vertrag","typ":"Reisevertrag"}
        source=service.source(contract_sel)
        if create and source["existing_id"] or not source["ready"]:return record,source,None,None
        customers,more_c=win.client.list(session,"customers")
        products,more_p=win.client.list(session,"products")
        if more_c or more_p:raise ServerError("Zu viele Stammdaten für den vollständigen Picker.")
        return record,source,customers,products
    def received(result):
        if not current():return
        record,source,customers,products=result
        if not create and (record["id"],record["revision"])!=(selected["id"],selected["revision"]):win.status.setText("Rechnungsentwurf geändert. Bitte aktualisieren.");return
        if create and source["existing_id"]:
            win._shared_saved_number=("order-drafts",source["existing_id"]);win._load_rows();return
        if source is not None and not source["ready"]:
            win._modal_depth+=1;win._update_controls()
            try:QMessageBox.information(win,"Rechnung aus Reisevertragsentwurf","Bitte vor der Vorbereitung prüfen:\n"+"\n".join(source["missing"]))
            finally:win._modal_depth-=1;win._update_controls();win._drain_live_refresh()
            return
        from ui.dokument_editor import DokumentEditor
        try:
            ctx=LinkedInvoiceContext(win.client,session,source,record,customers,products) if (create or edit) else LinkedInvoiceReadContext(win.client,session,selected,record)
            dialog=DokumentEditor(win,"Rechnung",parent=win,data_context="server",server_invoice=ctx)
            dialog.setWindowTitle("Rechnung - Entwurf zum Reisevertrag"+(" erstellen" if create else " bearbeiten" if edit else " lesen"))
            if create or edit:
                i=next((i for i in range(dialog.customer.count()) if dialog.customer.itemData(i)==ctx.pinned_ref),-1)
                if i<0:raise ValueError("Verknüpfter Kunde nicht auswählbar.")
                dialog.customer.setCurrentIndex(i);dialog.customer.setEnabled(False)
            label=QLabel("Nichtverbindlicher Vertragsentwurf als Quelle. Reiseplanungspreise sind Schätzungen; Rechnungspositionen und Steuersätze ausdrücklich eingeben. Keine Ausgabe oder Buchung.")
            label.setWordWrap(True);label.setTextFormat(Qt.PlainText);dialog.layout().insertWidget(0,label)
        except (ValueError,TypeError,KeyError,PermissionError) as exc:win.status.setText(str(exc));return
        win._draft_editor=dialog;win._modal_depth+=1;win._update_controls()
        try:accepted=dialog.exec()==QDialog.Accepted;raw=deepcopy(dialog.data) if accepted else {}
        finally:win._draft_editor=None;win._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
        if not current():return
        if accepted and (edit or create):
            try:win._pending_write=ctx.prepare_save(raw)
            except (ValueError,PermissionError) as exc:win.status.setText(str(exc));win._update_controls();return
            win._send_pending()
        else:win._update_controls();win._drain_live_refresh()
    win._submit(load,received)
