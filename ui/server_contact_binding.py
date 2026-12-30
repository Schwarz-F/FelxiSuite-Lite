"""Original native master-data action and compose contact picker."""
from shiboken6 import isValid
from PySide6.QtWidgets import QDialog
from core.mail_compose_send import exact_address
from core.mail_compose_draft import draft_data
from services.server_client import ServerError
from services.server_mail_contacts import allowed,directory

def _selected(panel,kind):
    row=panel._kontakt_datensatz()
    if not row or row.get("archiviert"):return None
    try:addr=exact_address(row.get("email",""))
    except (ValueError,TypeError):return None
    virtual=kind=="suppliers" and bool(row.get("source_kind"))
    if virtual:
        source=row["source_kind"];ident=row.get("source_id");rev=row.get("source_revision")
        if source not in ("customers","company-profile"):return None
    else:
        source=kind;ident=row.get("id")
        if kind=="suppliers" and str(row.get("status","Aktiv")).casefold()!="aktiv":return None
        rev=panel._data_source.revision(row.get("kundennr" if kind=="customers" else "lieferantennr"))
    if not ident or type(rev) is not int or rev<1:return None
    return source,ident,rev,addr,virtual

def can_contact(panel,kind):
    w=panel.app
    if not getattr(w,"_shared_write_preview",False) or getattr(w,"_resource",None)!=kind or w._busy or w._pending_write is not None or w._modal_depth or not panel.isVisible() or w._shared_dirty():return False
    tab=w.kommunikation_tab.mail
    return bool(w.session and kind in w._shared_tickets and w.session.allowed(kind,"read") and tab._source.active()
                and allowed(w.client,w.session) and not getattr(tab,"_server_compose_busy",False) and _selected(panel,kind))

def contact(panel,kind):
    if not can_contact(panel,kind):return False
    w=panel.app;tab=w.kommunikation_tab.mail
    selection=_selected(panel,kind);session=w.session
    def valid():
        return bool(isValid(panel) and w.session is session and w._resource==kind and panel.isVisible()
                    and kind in w._shared_tickets and not w._shared_dirty() and _selected(panel,kind)==selection)
    def recipient(bound):
        source,ident,rev,addr,virtual=selection
        rows=[r for r in directory(bound.client,bound.session,source=(source,ident,rev))
              if (r["kind"],r["id"],r["revision"],r["adresse"])==(source,ident,rev,addr)
              and (not virtual or r["supplier_ref"])]
        if len(rows)!=1:raise ServerError("Kontakt wurde geändert oder ist nicht mehr freigegeben. Bitte aktualisieren.",412)
        return addr
    from ui.server_compose_binding import open_composer
    return open_composer(tab,contact=(valid,recipient))

def pick(composer,field):
    if field not in (composer.to,composer.cc,composer.bcc):return False
    if not composer.active() or not composer._central_contact_picker or composer._busy or composer._pending or composer._conflict or composer._send_frozen:return False
    bound=composer._bound
    fields=(composer.to,composer.cc,composer.bcc);initial=tuple(f.text() for f in fields)
    def active():return bool(isValid(composer) and composer.active() and allowed(bound.client,bound.session))
    def valid():return active() and tuple(f.text() for f in fields)==initial
    def finish(message):
        if active():
            composer._busy=False;composer._update_actions();composer.status.setText(message)
    def fail(_):finish("Kontakte nicht eindeutig verfügbar. Keine Adresse übernommen.")
    def ready(rows):
        if not valid():finish("Empfänger wurden geändert. Keine Adresse übernommen.");return
        if not rows:finish("Keine freigegebenen zentralen Kontakte vorhanden.");return
        from ui.aerion_kontaktpicker import KontaktAuswahlDialog
        dlg=KontaktAuswahlDialog(rows,bound.firma,composer,central=True)
        composer._kontakt_dialog=dlg
        def closed(result):
            if isValid(composer):composer._kontakt_dialog=None
            chosen=list(dlg.selected or []) if result==QDialog.Accepted else []
            dlg.deleteLater()
            if not valid() or not chosen:finish("Keine Adresse übernommen.");return
            # Verify the exact selected records and all revisions after the picker.
            def checked(current):
                if not valid() or any(r not in current for r in chosen):finish("Kontakt geändert. Bitte nochmals auswählen.");return
                try:
                    data={k:composer._addresses(f.text()) for k,f in zip(("to","cc","bcc"),fields)}
                    used={v.casefold() for values in data.values() for v in values}
                    target=("to","cc","bcc")[fields.index(field)]
                    for row in chosen:
                        addr=row["adresse"]
                        if addr.casefold() not in used:data[target].append(addr);used.add(addr.casefold())
                    draft_data({**data,"subject":"","body":""})
                    value=", ".join(data[target])
                    if len(value)>field.maxLength():raise ValueError
                except ValueError:finish("Ungültige, doppelte oder zu viele Empfänger. Keine Adresse übernommen.");return
                field.setText(value);finish("Kontakte übernommen. Entwurf nicht gesendet.")
            composer.app._submit(lambda:directory(bound.client,bound.session),checked,on_error=fail,foreground=False)
        dlg.finished.connect(closed);dlg.open()
    composer._busy=True;composer._update_actions();composer.status.setText("Zentrale Kontakte prüfen.")
    composer.app._submit(lambda:directory(bound.client,bound.session),ready,on_error=fail,foreground=False)
    return True
