"""Original Lagerorte form bound to the exact selected central record."""
from PySide6.QtCore import Qt,QSignalBlocker
from services import server_inventory_site_details as service
from uuid import uuid4


def selected(owner):
    items=owner.t_locs.selectedItems()
    if len(items)!=1:return None
    ident=items[0].data(0,Qt.UserRole)
    source=owner._server_inventory_source
    rows=[row for row in source.sites() if row["id"]==ident]
    return rows[0] if len(rows)==1 else None


def context(owner):
    app=owner.app;site=selected(owner)
    if not (site and getattr(app,"session",None) and getattr(app,"_resource",None)=="inventory" and owner._page_lagerorte.isVisible() and service.allowed(app.client,app.session)):return None
    return app._generation,app.session,site["id"]


def widgets(owner):
    return {k:getattr(owner,"ld_"+k) for k in service.FIELDS}


def values(owner):
    return {k:(w.currentText() if k=="typ" else w.toPlainText() if k=="notizen" else w.text()) for k,w in widgets(owner).items()}


def clear(owner):
    owner._server_site_serial=getattr(owner,"_server_site_serial",0)+1
    owner._server_site_record=None;owner._server_site_context=None
    owner.lagerort_detail_manager.set_detail_requested(False)
    owner.lagerort_edit_mode.reset(bearbeitbar=False)
    for k,w in widgets(owner).items():
        with QSignalBlocker(w):
            if k=="typ":w.setCurrentIndex(0)
            else:w.clear()
    owner.ld_name.clear();owner.ld_aktiv.setChecked(False);owner.ld_verkauf.setChecked(False);owner.ld_bestand.clear()
    owner.b_loc_save_bottom.setEnabled(False);owner.b_loc_del_bottom.setEnabled(False)


def render(owner,ctx,record):
    if context(owner)!=ctx:return False
    site=selected(owner);owner._server_site_record=record;owner._server_site_context=ctx
    owner.ld_name.setText(site["name"]);owner.ld_aktiv.setChecked(site["active"])
    owner.ld_verkauf.setChecked(False);owner.ld_bestand.setText("Nicht angebunden")
    for k,w in widgets(owner).items():
        with QSignalBlocker(w):
            if k=="typ":w.setCurrentText(record["data"][k])
            elif k=="notizen":w.setPlainText(record["data"][k])
            else:w.setText(record["data"][k])
    owner.lagerort_edit_mode.reset(bearbeitbar=service.allowed(owner.app.client,owner.app.session,"write") and owner.app._shared_write_preview)
    owner.ld_name.setReadOnly(True);owner.ld_aktiv.setEnabled(False);owner.ld_verkauf.setEnabled(False)
    owner.b_loc_del_bottom.setEnabled(False);owner.b_loc_save_bottom.setEnabled(owner.lagerort_edit_mode.editing)
    owner.lagerort_detail_manager.set_detail_requested(True)
    owner.app._ribbon_buttons_aktualisieren();return True


def load(owner):
    clear(owner);ctx=context(owner)
    if ctx is None:return False
    app=owner.app;_,session,ident=ctx;serial=owner._server_site_serial
    app._submit(lambda:service.load(app.client,session,ident),lambda result:render(owner,ctx,result) if serial==owner._server_site_serial else None,foreground=False,
                on_error=lambda error:app.status.setText(str(error)) if context(owner)==ctx else None)
    return True


def can_save(owner):
    app=owner.app;ctx=context(owner)
    return bool(ctx and ctx==getattr(owner,"_server_site_context",None) and getattr(owner,"_server_site_record",None)
                and app._shared_write_preview and service.allowed(app.client,app.session,"write") and not app._busy and app._pending_write is None
                and owner.lagerort_edit_mode.editing)


def save(owner):
    if not can_save(owner):return False
    app=owner.app;record=owner._server_site_record
    try:data=service.normalize(values(owner))
    except (ValueError,UnicodeError) as exc:app.status.setText(str(exc));return False
    if data==record["data"]:return False
    app._pending_write={"resource":"inventory-site-details","ident":record["site_id"],"data":data,"revision":record["revision"],"key":str(uuid4()),"in_flight":False}
    app._send_pending();return False
