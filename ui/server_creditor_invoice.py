"""Typed incoming-invoice context for original native document editor."""
from copy import deepcopy
from uuid import UUID,uuid4
from PySide6.QtWidgets import QDialog
from core.creditor_invoice_fields import checked_command,checked_snapshot
from services.server_creditor_invoice_drafts import CreditorInvoiceDraftsClient,allowed
from services.server_client import ServerError


class CreditorContext:
    allow_line_kind=True
    allow_free_positions=True
    products={}
    def __init__(self,client,session,record,suppliers,profile,*,references=(),editable,allow_debitor_switch=False):
        if not allowed(client,session,write=editable):raise PermissionError("Eingangsrechnungsentwurf nicht freigegeben.")
        self.client,self.session,self.editable=client,session,editable
        self.ident=record["id"] if record else str(uuid4());self.revision=record["revision"] if record else None
        self.data=deepcopy(checked_snapshot(record["data"])) if record else {}
        self.allow_debitor_switch=bool(allow_debitor_switch and editable and record is None)
        self.customers={};self.supplier_data={}
        if editable:
            if not isinstance(profile,dict) or (profile.get("tenant_id"),profile.get("company_id"))!=(session.tenant_id,session.company_id) or type(profile.get("revision")) is not int or profile["revision"]<1 or not profile.get("data",{}).get("name"):
                raise ValueError("Firmenprofil nicht eingerichtet.")
            self.company_revision=profile["revision"]
            for row in suppliers:
                if set(row)!={"id","revision","data","deleted"} or row["deleted"] is not False or type(row["revision"]) is not int or row["revision"]<1:raise ValueError("Ungültige Lieferantenauswahl.")
                ident=str(UUID(row["id"]));d=row["data"]
                if not isinstance(d,dict) or type(d.get("status","Aktiv")) is not str or d.get("status","Aktiv").casefold()!="aktiv":continue
                if not all(type(d.get(k)) is str and d[k].strip() for k in ("lieferantennr","name")):continue
                ref=("suppliers",ident,row["revision"])
                if ref in self.customers:raise ValueError("Uneindeutiger Lieferant.")
                self.customers[ref]=(d["lieferantennr"],d["name"]);self.supplier_data[ref]=deepcopy(d)
            for d in references:
                kind=d["source_kind"];ident=d["source_id"];revision=d["source_revision"]
                if kind not in ("customers","company-profile") or (kind,ident,revision) in self.customers:raise ValueError("Uneindeutige Referenz.")
                ref=(kind,ident,revision);self.customers[ref]=("Kundenreferenz" if kind=="customers" else "Firmenreferenz",d["name"]);self.supplier_data[ref]=deepcopy(d)
        else:
            source=self.data["supplier_source"];ref=(source["source_kind"],source["source_id"],source["source_revision"])
            d=self.data["supplier_snapshot"];self.customers[ref]=(d.get("lieferantennr") or ("Kundenreferenz" if ref[0]=="customers" else "Firmenreferenz"),d["name"]);self.supplier_data[ref]=deepcopy(d)
            self.company_revision=self.data["company_profile_revision"]

    def valid_host(self,win):
        return bool(win.client is self.client and win.session is self.session and win._resource=="order-drafts" and win._shared_ui
                    and (not self.editable or win._shared_write_preview) and allowed(self.client,self.session,write=self.editable))

    def command(self,raw):
        ref=raw["supplier_source"]
        key=(ref["source_kind"],ref["source_id"],ref["source_revision"])
        if key not in self.customers:raise ValueError("Bitte aktuellen Lieferanten auswählen.")
        return checked_command({"beleg_richtung":"eingang","supplier_source":ref,"company_revision":self.company_revision,"details":raw["details"],"lines":raw["lines"]})

    def prepare_save(self,raw,**_):
        if not self.editable or not allowed(self.client,self.session,write=True):raise PermissionError("Eingangsrechnungsentwurf nicht zum Speichern freigegeben.")
        return {"resource":"creditor-invoice-draft","ident":self.ident,"revision":self.revision or 0,"data":self.command(raw),"key":str(uuid4()),"in_flight":False}

    def preview_amounts(self,raw):
        command=self.command(raw)
        if not command["lines"]:return None
        from server.followup_details import extended_invoice_amounts,invoice_position_snapshot
        return extended_invoice_amounts({"lines":[invoice_position_snapshot(line) for line in command["lines"]]}, {"discount_percent":command["details"]["discount_percent"]} if "discount_percent" in command["details"] else {})


def can_open(win,*,edit):
    source=win._shared_sources.get("order-drafts")
    return bool(source and source.loaded and source.allow_creditor and win._resource=="order-drafts" and not win._busy and not win._modal_depth
                and win._pending_write is None and win._shared_saved_number is None and win.tabs.currentWidget() in (win.uebersicht_tab,win.beleg_dokumente_tab)
                and (not edit or win._shared_write_preview) and allowed(win.client,win.session,write=edit))


def open_dialog(win,selected=None,*,edit=True):
    if not can_open(win,edit=edit) or selected is None and not edit:return
    session=win.session;generation=win._generation
    def current():
        return generation==win._generation and session is win.session and can_open(win,edit=edit) and (selected is None or win._active_order_view().server_creditor_selection()==selected)
    def load():
        record=CreditorInvoiceDraftsClient(win.client,session).read(selected["id"]) if selected else None
        if not edit:return record,None,None,[]
        suppliers,more=win.client.list(session,"suppliers")
        if more:raise ServerError("Zu viele Lieferanten für vollständigen Picker.")
        references=[]
        if "creditor_invoice_virtual_sources" in win.client.features and "supplier_references" in win.client.features:
            from services.server_supplier_references import fetch,checked_registry
            references,truncated=checked_registry(fetch(win.client,session),(session.tenant_id,session.company_id))
            if truncated:raise ServerError("Zu viele Lieferantenreferenzen für vollständigen Picker.")
        return record,suppliers,win.client.company_profile(session),references
    def done(result):
        if not current():return
        record,suppliers,profile,references=result
        if selected and (not record or record["id"]!=selected["id"] or record["revision"]!=selected["revision"]):
            win.status.setText("Eingangsrechnungsentwurf geändert. Bitte aktualisieren.");return
        from ui.dokument_editor import DokumentEditor
        try:
            ctx=CreditorContext(win.client,session,record,suppliers,profile,references=references,editable=edit,allow_debitor_switch=win._shared_can_standalone_invoice())
            dialog=DokumentEditor(win,"Rechnung",parent=win,data_context="server",server_creditor=ctx)
        except (ValueError,TypeError,KeyError,PermissionError) as exc:win.status.setText(str(exc));return
        win._draft_editor=dialog;win._modal_depth+=1;win._update_controls()
        try:accepted=dialog.exec()==QDialog.Accepted;raw=deepcopy(dialog.data) if accepted else {}
        finally:win._draft_editor=None;win._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
        if not current():return
        if accepted and edit:
            if raw=={"switch_debitor":True}:
                if win._shared_can_standalone_invoice():win._shared_standalone_invoice_dialog(None,edit=True)
                return
            try:win._pending_write=ctx.prepare_save(raw)
            except (ValueError,PermissionError) as exc:win.status.setText(str(exc));win._update_controls();return
            win._send_pending()
        else:win._update_controls();win._drain_live_refresh()
    win._submit(load,done)
