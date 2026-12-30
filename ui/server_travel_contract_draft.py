"""Original Aufträge action and native read-only travel-plan details."""
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox,QLabel
from services.server_travel_contract_drafts import TravelContractDraftsClient,allowed


def can_open(win,*,write=False):
    source=win._shared_sources.get("order-drafts")
    return bool(source and source.loaded and source.allow_travel_contracts and win._resource=="order-drafts" and not win._busy and not win._modal_depth
                and win._pending_write is None and win._shared_saved_number is None and win.tabs.currentWidget() is win.server_order_documents_page()
                and (not write or win._shared_write_preview) and allowed(win.client,win.session,write=write))


def can_create(win):
    return can_open(win,write=True) and win._active_order_view().server_travel_selection() is not None


def start_link(win):
    if not can_create(win):return
    selected=win._active_order_view().server_travel_selection();session=win.session;generation=win._generation
    def valid():
        return generation==win._generation and session is win.session and can_create(win) and win._active_order_view().server_travel_selection()==selected
    def received(state):
        if not valid():return
        if state["existing_id"]:
            # The exact existing link may have been created by another client
            # after this view last loaded. Refresh before selecting by UUID.
            win._shared_saved_number=("order-drafts",state["existing_id"])
            win._load_rows();return
        if not state["ready"]:
            msg="Für den Reisevertragsentwurf fehlen:\n\n"+"\n".join("• "+m for m in state["missing"])+"\n\nBitte zuerst die Reiseplanung ergänzen und speichern."
            win._modal_depth+=1;win._update_controls()
            try:QMessageBox.information(win,"Reisevertrag aus Reiseplanung",msg)
            finally:win._modal_depth-=1;win._update_controls();win._drain_live_refresh()
            return
        selection=state["selection"]
        text=(f"Planungsrevision: {selected['revision']}\nHoteloption {selection['hotel_number']}: {selection['hotel_name']}\n"
              f"Rechnerische Gesamtsumme: {selection['estimated_total']}\n\n"
              "Es wird ausschließlich ein unverbindlicher Vertragsentwurf aus dem gespeicherten Planungsstand vorbereitet. Keine Buchung, Zahlung oder verbindliche Ausgabe.")
        dialog=QMessageBox(QMessageBox.Icon.Question,"Reisevertrag aus Reiseplanung",text,QMessageBox.Yes|QMessageBox.No,win)
        dialog.setTextFormat(Qt.PlainText);dialog.setDefaultButton(QMessageBox.No);dialog.button(QMessageBox.Yes).setText("Entwurf vorbereiten");dialog.button(QMessageBox.No).setText("Abbrechen")
        other=dialog.addButton("Anderer Auftrag",QMessageBox.ActionRole)
        win._order_confirm_dialog=dialog;win._modal_depth+=1;win._update_controls()
        try:
            accepted=dialog.exec()==QMessageBox.Yes;alternate=dialog.clickedButton() is other
        finally:win._order_confirm_dialog=None;win._modal_depth-=1;dialog.setText("");dialog.deleteLater()
        if not valid():win._update_controls();return
        if alternate:win._shared_create_regular_order();return
        if not accepted:win._update_controls();win._drain_live_refresh();return
        win._pending_write={"resource":"travel-contract-draft","ident":str(uuid4()),"source":state["source_travel"],"plan_sha256":state["plan_sha256"],"key":str(uuid4()),"in_flight":False}
        win._send_pending()
    win._submit(lambda:TravelContractDraftsClient(win.client,session).readiness(selected),received)


def open_linked(win):
    if not can_open(win):return
    selected=win._active_order_view().server_travel_contract_selection()
    if selected is None:return
    generation=win._generation;session=win.session
    def current():
        return generation==win._generation and session is win.session and can_open(win) and win._active_order_view().server_travel_contract_selection()==selected
    def received(row):
        if not current():return
        data=row["data"];source=data["source_travel"]
        if row["id"]!=selected["id"] or row["revision"]!=selected["revision"] or (source["id"],source["revision"])!=(selected["parent_id"],selected["parent_revision"]):return
        from ui.server_travel_draft import TravelContext
        from ui.dokument_editor import DokumentEditor
        try:
            frozen={"tenant_id":row["tenant_id"],"company_id":row["company_id"],"id":source["id"],"revision":source["revision"],"data":data["plan_snapshot"]}
            ctx=TravelContext(win.client,session,frozen,None,None,editable=False)
            dialog=DokumentEditor(win,"Bestellung",parent=win,data_context="server",server_travel=ctx)
            dialog.setWindowTitle("Reisevertrag - unverbindlicher Entwurf")
            label=QLabel(f"Planungsrevision {source['revision']} | {data['selected_scenario']['hotel_name']} | Schätzung {data['selected_scenario']['estimated_total']} | Erfasst von: {data['issuer']}")
            label.setWordWrap(True);label.setTextFormat(Qt.PlainText);dialog.layout().insertWidget(0,label)
        except (ValueError,TypeError,KeyError,PermissionError) as exc:win.status.setText(str(exc));return
        win._draft_editor=dialog;win._modal_depth+=1;win._update_controls()
        try:dialog.exec()
        finally:win._draft_editor=None;win._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
        win._update_controls();win._drain_live_refresh()
    win._submit(lambda:TravelContractDraftsClient(win.client,session).read(selected["id"]),received)
