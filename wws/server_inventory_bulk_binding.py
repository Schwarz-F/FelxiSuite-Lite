"""Original WWS mass-action menu, scoped central read and atomic master updates."""
from PySide6.QtCore import Qt,QSaveFile,QIODevice
from PySide6.QtWidgets import QFileDialog,QInputDialog,QMessageBox
from uuid import uuid4
from services.server_client import ServerError
from services.server_inventory_bulk import InventoryBulk,allowed,canonical_selection,export_bytes


def _scope(host):
    app=host.app
    return (getattr(app,"session",None),app._generation)


def pending(host):
    app=host.app;record=getattr(host,"_server_bulk_pending",None)
    if record and (record["session"] is not app.session or record["generation"]!=app._generation):
        host._server_bulk_pending=None;record=None
    busy_scope=getattr(host,"_server_bulk_busy_scope",None)
    if busy_scope and (busy_scope[0] is not app.session or busy_scope[1]!=app._generation):
        host._server_bulk_busy=False;host._server_bulk_busy_scope=None
    return record


def permitted(host,field="csv"):
    app=host.app;record=pending(host)
    if getattr(host,"_server_bulk_busy",False) or getattr(app,"_resource",None)!="inventory":return False
    if field=="retry":
        return bool(record and allowed(app.client,app.session,record["command"]["field"]))
    if record and field!="csv":return False
    return allowed(getattr(app,"client",None),getattr(app,"session",None),field)


def selection(host):
    catalog={r["id"]:r["revision"] for r in host._server_inventory_source.products()}
    refs={}
    for item in host.t_bestand.selectedItems():
        ident=item.data(0,Qt.UserRole);rev=item.data(0,Qt.UserRole+1)
        if type(ident) is not str or type(rev) is not int or catalog.get(ident)!=rev or ident in refs and refs[ident]!=rev:return ()
        refs[ident]=rev
    try:return canonical_selection(tuple(refs.items())) if refs else ()
    except (ValueError,TypeError):return ()


def sync(host):
    refs=selection(host)
    host.lbl_bestandsauswahl.setText(f"{len(refs)} Artikel ausgewählt")
    host.lbl_bestandsauswahl.setVisible(bool(refs))
    record=pending(host)
    for field,action in host._bestandsaktionen.items():
        if field=="retry":
            action.setVisible(bool(record))
            action.setEnabled(permitted(host,field))
        else:action.setEnabled(bool(refs) and permitted(host,field))
    app=host.app;visible=allowed(getattr(app,"client",None),getattr(app,"session",None))
    host.b_bestandsauswahl.setVisible(bool(visible))
    host.b_bestandsauswahl.setEnabled(any(action.isEnabled() for action in host._bestandsaktionen.values()))
    host.b_bestandsauswahl.setToolTip("Mehrere Artikel markieren; Auswahl exportieren oder freigegebene Stammdaten gemeinsam ändern.")


def execute(host,field):
    if field!="csv":return _write(host,field)
    app=host.app;refs=selection(host)
    if not refs or not permitted(host,field) or getattr(app,"_modal_depth",0):return False
    session=app.session;generation=app._generation;source=host._server_inventory_source;source_generation=source._generation
    def current():
        return (app.session is session and app._generation==generation and app._resource=="inventory" and host._server_inventory_source is source
                and source._generation==source_generation and selection(host)==refs and allowed(app.client,session))
    def note(message):
        if app.session is session and app._generation==generation:app.status.setText(message)
    app._modal_depth+=1
    try:path,_=QFileDialog.getSaveFileName(host,"Artikelauswahl exportieren – Gesamtbestand aller Lagerorte","artikelauswahl.csv","CSV (*.csv)")
    finally:app._modal_depth-=1
    if not path or not current():app._drain_live_refresh();return False
    if not path.lower().endswith(".csv"):note("Bitte einen Dateinamen mit .csv wählen.");app._drain_live_refresh();return False
    host._server_bulk_busy_scope=(session,generation);host._server_bulk_busy=True;sync(host);note("Artikelauswahl wird zentral geprüft …")
    def finish():
        if app.session is session and app._generation==generation:
            host._server_bulk_busy=False;host._server_bulk_busy_scope=None;sync(host);app._drain_live_refresh()
    def done(result):
        try:
            if not current():note("Auswahl geändert. Keine CSV gespeichert.");return
            device=QSaveFile(path);device.setDirectWriteFallback(False)
            try:
                data=export_bytes(result)
                if not device.open(QIODevice.WriteOnly) or device.write(data)!=len(data) or not device.commit():raise OSError
            except (OSError,ValueError,TypeError,KeyError):
                device.cancelWriting();note("CSV nicht gespeichert. Vorhandene Datei bleibt unverändert.")
            else:note(f"{len(refs)} Artikel exportiert (Gesamtbestand aller Lagerorte).")
        finally:finish()
    def fail(_error):
        try:note("Artikelauswahl nicht bestätigt. Keine CSV gespeichert; bitte aktualisieren.")
        finally:finish()
    app._submit(lambda:InventoryBulk(app.client,session).export(refs),done,on_error=fail,foreground=False)
    return True


_LABELS={"kategorie":"Kategorie","pos_sichtbar":"Kassensichtbarkeit","min_bestand":"Mindestbestand"}


def _company(session):
    for member in session.memberships:
        if member.get("company_id")==session.company_id and member.get("tenant_id")==session.tenant_id:
            return f'{member.get("tenant_name","Mandant")} / {member.get("company_name","Unternehmen")}'
    return session.company_id


def _describe(record):
    command=record["command"];field=command["field"];value=command["value"]
    if field=="pos_sichtbar":value="Anzeigen" if value else "Ausblenden"
    elif field=="kategorie" and not value:value="(entfernen)"
    return f'{record["company"]}\n{len(command["items"])} Artikel: {_LABELS[field]} = {value}\nBestandsmengen bleiben unverändert.'


def _modal(app,call):
    app._modal_depth+=1
    try:return call()
    finally:app._modal_depth-=1


def _confirm(host,title,text,buttons,default):
    box=QMessageBox(QMessageBox.Question,title,text,buttons,host)
    box.setTextFormat(Qt.PlainText);box.setDefaultButton(default)
    return box.exec()


def _write(host,field):
    app=host.app
    if getattr(app,"_modal_depth",0) or not permitted(host,field):return False
    session,generation=_scope(host);source=host._server_inventory_source
    def scope_ok():
        return (app.session is session and app._generation==generation and app._resource=="inventory"
                and host._server_inventory_source is source and not session.expired)
    def finish_cancel():
        pending(host)
        app._drain_live_refresh();return False
    if field=="retry":
        record=pending(host)
        if not record:return False
        accepted=_modal(app,lambda:_confirm(host,"Offene Massenaktion erneut senden",
            _describe(record)+"\n\nDie erste Übertragung wurde nicht bestätigt. Diese erneute Übertragung kann die ursprüngliche Änderung erstmals ausführen, falls sie noch nicht angekommen ist. Wenn sie bereits übernommen wurde, wird derselbe Auftrag nicht nochmals ausgeführt. Erneut senden?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No))
        if accepted!=QMessageBox.Yes or not scope_ok() or pending(host) is not record or not permitted(host,"retry"):return finish_cancel()
        return _commit(host,record)
    refs=selection(host);source_generation=source._generation
    if not refs or field not in _LABELS:return False
    def current():return scope_ok() and source._generation==source_generation and selection(host)==refs and permitted(host,field)
    n=len(refs)
    if field=="kategorie":value,ok=_modal(app,lambda:QInputDialog.getText(host,"Kategorie setzen",f"Neue Kategorie für {n} Artikel (leer = entfernen):"))
    elif field=="pos_sichtbar":
        value,ok=_modal(app,lambda:QInputDialog.getItem(host,"Kassensichtbarkeit setzen",f"{n} Artikel an der Kasse:",["Anzeigen","Ausblenden"],editable=False));value=value=="Anzeigen"
    else:
        value,ok=_modal(app,lambda:QInputDialog.getDouble(host,"Mindestbestand setzen",f"Neue Warnschwelle für {n} Artikel (Bestandsmengen bleiben unverändert):",0.0,0.0,1_000_000.0,2));value=format(value,".2f")
    if not ok or not current():return finish_cancel()
    try:command=InventoryBulk.command(refs,field,value,str(uuid4()))
    except (ValueError,TypeError):
        app.status.setText("Ungültige Massenaktion.");return finish_cancel()
    record={"session":session,"generation":generation,"command":command,"company":_company(session)}
    accepted=_modal(app,lambda:_confirm(host,"Massenaktion bestätigen",_describe(record)+"\n\nÄnderung für alle ausgewählten Artikel übernehmen?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No))
    if accepted!=QMessageBox.Yes or not current():return finish_cancel()
    host._server_bulk_pending=record
    return _commit(host,record)


def _commit(host,record):
    app=host.app;session=record["session"];generation=record["generation"];command=record["command"];client=app.client
    def current():return app.session is session and app._generation==generation
    host._server_bulk_busy_scope=(session,generation);host._server_bulk_busy=True;sync(host)
    app.status.setText("Massenaktion wird zentral übertragen …")
    def finish():
        host._server_bulk_busy=False;host._server_bulk_busy_scope=None;sync(host);app._drain_live_refresh()
    def done(_result):
        if not current():return
        host._server_bulk_pending=None
        app._pending_refresh.update({"products","inventory"})
        app.status.setText(f'{len(command["items"])} Artikel gemeinsam aktualisiert.')
        finish()
    def fail(error):
        if not current():return
        if not isinstance(error,ServerError) or error.uncertain or error.status is None or error.status>=500:
            app.status.setText("Massenaktion nicht bestätigt. Nur denselben Auftrag ausdrücklich erneut senden; keine neue Änderung starten.")
        else:
            host._server_bulk_pending=None;app._pending_refresh.update({"products","inventory"})
            app.status.setText("Massenaktion nicht angenommen. Artikelauswahl aktualisieren.")
        finish()
    app._submit(lambda:InventoryBulk(client,session).commit(command),done,on_error=fail,foreground=False)
    return True
