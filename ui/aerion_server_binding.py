"""Server data binding for the original AerionMailTab widgets (no second UI)."""
from threading import Event
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu
from services.server_mail_workspace import STATES


def clear(tab):
    tab._source.clear();tab._generation+=1;tab.ctx=None
    from ui.server_mail_association_binding import clear as clear_association
    clear_association(tab)
    from ui.server_mail_public_pdf import clear as clear_public_pdf
    clear_public_pdf(tab)
    from ui.server_compose_binding import clear as clear_compose
    clear_compose(tab)
    tab._stop.set();tab._stop=Event();tab._timer.stop();tab._reset_loads()
    tab._server_history_view=None
    tab._loaded=False;tab._entries={};tab._folders.clear();tab._headers=[];tab._sichtbare_headers=[];tab._row_index.clear();tab._pages={};tab._counts.clear();tab._snippets.clear();tab._search_key=None
    tab._actual_folder=None;tab._actual_folder_title="Alle Posteingänge";tab._category_items={}
    tab._server_move_busy=False;tab._server_move_blocked={};tab._server_move_deferred_load=None
    tab._server_detail=None;tab._server_attachment_refs=[];tab._server_attachment_busy=False;tab._offline=True;tab._all_firms=False
    tab._server_displayed_key=None;tab._server_deferred_selection=False;tab._server_deferred_load=None
    tab.search.clear();tab.search_panel.hide();tab.search_btn.setChecked(False)
    tab.folders.blockSignals(True);tab.folders.clear();tab.folders.blockSignals(False)
    tab.messages.blockSignals(True);tab.messages.clear();tab.messages.blockSignals(False)
    tab.count_label.clear();tab._clear_preview();tab.status.clear();tab._buttons()


def bind(tab,client,session):
    clear(tab);tab._source.bind(client,session)
    if not tab._source.active():return
    bound=tab._source.bound;tab.ctx=session;tab.company_label.setText(bound.firma)
    tab._tree({"all":True} if bound.inbox else {"server_history":True} if bound.history else {"server_compose":True})


def load(tab,network=False,*,discover=False):
    if not tab._source.active() or tab._list_active and network:return
    if getattr(tab,"_server_move_busy",False):
        tab._server_move_deferred_load=(bool(network),bool(discover))
        return
    if tab._seen_active:
        tab._server_deferred_load=bool(network)
        return
    tab._server_history_view=None
    bound=tab._source.bound;ref=dict(tab._folder() or ({"all":True} if bound.inbox else {"server_history":True} if bound.history else {"server_compose":True}))
    if ref.get("account"):
        entry=tab._entries.get(ref["account"])
        if not entry:return
        ref["server_revision"]=entry.account["revision"]
    tab._list_serial+=1;serial=tab._list_serial;generation=tab._generation
    tab._list_stop.set();tab._list_stop=Event();cancel=tab._list_stop
    tab._list_active=True;tab._read_serial+=1;tab._read_active=False;tab._server_displayed_key=None
    tab._server_detail=None;tab._clear_preview();tab._buttons()
    # Existing rows may be filtered instantly only within the exact scoped
    # aggregate. Never reuse them as a different account revision.
    if not network:
        target=ref.get("account")
        if ref.get("server_history") or ref.get("server_compose") or ref.get("server_sent"):tab._headers=[]
        else:tab._headers=[r for r in tab._headers if not r.get("_server_history") and (not target or (r["account"],r["_server_revision"])==(target,ref["server_revision"])) and r["folder"]==ref.get("folder","INBOX")]
        tab._show_headers()
    tab.status.setText("Private Serverentwürfe werden geladen …" if ref.get("server_compose") else "Gesendete IMAP-Ordner werden geladen." if ref.get("server_sent") else "Posteingang wird abgerufen …" if network and not ref.get("server_history") else "Zentraler Mailbestand wird geladen …")
    def valid():return tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab._list_serial==serial and not cancel.is_set()
    def done(data):
        if not valid() or data is None:return
        accounts,rows,status,offline,folder_map=data
        tab._list_active=False;tab._loaded=True;tab._entries=accounts;tab._offline=offline
        tab._folders=folder_map
        tab._headers=rows;tab._counts.clear()
        for aid in accounts:
            shown=[r for r in rows if r["account"]==aid]
            for folder in {r["folder"] for r in shown}:
                tab._counts[(aid,folder)]=(sum(not r["seen"] for r in shown if r["folder"]==folder),False)
        selected=dict(ref);selected.pop("server_revision",None)
        if selected.get("account") and (selected["account"] not in accounts or selected.get("folder") and not any(f["name"]==selected["folder"] for f in folder_map.get(selected["account"],[]))):selected={"all":True}
        tab._tree(selected);tab._show_headers();tab.status.setText(status);tab._buttons()
    def failed(error):
        if not valid():return
        tab._list_active=False;tab._loaded=True;tab._headers=[];tab._counts.clear();tab._show_headers();tab.status.setText(str(error));tab._buttons()
    tab.app._submit(lambda:bound.load(ref,network,cancel.is_set,discover=discover),done,on_error=failed,foreground=False)


def select(tab):
    tab._read_serial+=1;serial=tab._read_serial;tab._server_detail=None;tab._clear_preview()
    tab._server_displayed_key=None
    if tab._seen_active:
        tab._server_deferred_selection=True;tab._buttons();return
    row=tab._row()
    if not row or not tab._source.active():tab._read_active=False;tab._buttons();return
    bound=tab._source.bound;generation=tab._generation;key=tab._row_key(row)
    entry=tab._entries.get(row["account"]);account=dict(entry.account) if entry else None
    tab._read_active=True;tab.preview_stack.setCurrentIndex(1);tab.subject.setText(row["subject"] or "(Ohne Betreff)")
    tab.details.setText(row["from"]);tab.status.setText("Nachricht wird gelesen …");tab._buttons()
    def valid():return tab._source.active() and tab._source.bound is bound and generation==tab._generation and serial==tab._read_serial and tab._row_key(tab._row())==key
    def done(detail):
        if not valid():return
        tab._read_active=False
        if row.get("_server_compose"):
            data=detail["data"];tab._message={"body":data["body"],"html":""}
            tab.subject.setText(data["subject"] or "(Ohne Betreff)")
            tab.details.setText("Von: "+row["from"]+"\nAn: "+", ".join(data["to"])+"\nCc: "+", ".join(data["cc"])+"\nBcc: "+", ".join(data["bcc"]))
            tab._display_body();tab._server_displayed_key=key;tab.status.setText("Privater Serverentwurf - nicht gesendet.");tab._buttons();return
        history=row.get("_server_history")
        tab._message={"body":detail["body"],"html":""}
        tab.subject.setText(detail["subject"] or "(Ohne Betreff)")
        if history:
            tab._server_detail=detail;tab.details.setText(f'Von: {detail["from_address"]}\nAn: {detail["recipient"]}\nBeleg: {detail["archive_number"]}.pdf · {STATES[detail["state"]]}')
            tab.attachments.addItem(detail["archive_number"]+".pdf");tab.attachment_panel.show()
            tab.links.setText("Archivierter Beleg");tab.link_open.setToolTip("Belegvorschau");tab.link_open.setAccessibleName("Belegvorschau");tab.link_panel.show();tab.link_open.show()
        else:
            tab.details.setText(f'Von: {detail["from"]}\nAn: {detail["to"]}\nDatum: {detail["date"]}')
            if row.get('folder')=='INBOX' and not row.get('_server_history_page') and 'travel_mail_response_proposal' in bound.client.features:
                from core.travel_mail_response import mail_projection
                try:tab._server_travel_projection=mail_projection(detail)
                except (ValueError,TypeError,KeyError):tab._server_travel_projection=None
            tab._server_attachment_refs=detail.get("attachment_refs",[])
            for name in detail["attachments"]:tab.attachments.addItem(name)
            tab.attachment_panel.setVisible(bool(detail["attachments"]))
        tab._display_body();tab._server_displayed_key=key
        if row.get("_server_sent"):
            # Exact UID/UIDVALIDITY detail provides the actual To header.
            # Only update the matching in-memory row, no extra fetch or export.
            for current in tab._headers:
                if tab._row_key(current)==key and current.get("_server_revision")==row.get("_server_revision"):
                    current["to"]=detail["to"];current["_server_recipient_checked"]=True
            tab._show_headers(behalten=True)
        tab.status.setText("Nachricht angezeigt." if bound.can_seen(row,account) else "Zentraler Lesemodus · kein Lesestatus geändert.")
        tab._buttons();mark_displayed(tab,row)
    def failed(error):
        if valid():tab._read_active=False;tab._clear_preview();tab.status.setText(str(error));tab._buttons()
    tab.app._submit(lambda:bound.message(row,account),done,on_error=failed,foreground=False)


def can_download(tab):
    if not tab._source.active() or tab.app._busy or tab._list_active or tab._read_active or tab._seen_active or getattr(tab,"_server_attachment_busy",False):return False
    row=tab._row();index=tab.attachments.currentRow();refs=getattr(tab,"_server_attachment_refs",[])
    return bool(row and tab._server_displayed_key==tab._row_key(row) and 0<=index<len(refs) and refs[index] is not None
                and tab._source.bound.can_download(row,_account(tab,row)))


def download(tab):
    if not can_download(tab):return False
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtCore import QSaveFile,QIODevice
    from services.server_client import attachment_basename,ServerError,download_target,save_verified_attachment
    from pathlib import PureWindowsPath,Path
    row=dict(tab._row());account=_account(tab,row);bound=tab._source.bound
    index=tab.attachments.currentRow();ref=dict(tab._server_attachment_refs[index]);key=tab._row_key(row)
    generation=tab._generation;serial=tab._read_serial
    def valid():
        return (tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab._read_serial==serial
                and tab._row_key(tab._row())==key and tab._server_displayed_key==key and tab.attachments.currentRow()==index
                and index<len(tab._server_attachment_refs) and tab._server_attachment_refs[index]==ref
                and _account(tab,tab._row())==account and tab._row().get("_server_browse_id")==row.get("_server_browse_id")
                and bound.can_download(tab._row(),account))
    try:name=attachment_basename(PureWindowsPath(ref["name"]).name)
    except (ValueError,ServerError):name="Anlage.bin"
    filename,_=QFileDialog.getSaveFileName(tab,"Anhang speichern",name)
    if not filename or not valid():return False
    historical=bool(row.get("_server_history_page"))
    if historical:
        # Keep the exact, user-selected target and parent identity, not a
        # server-supplied path. Existing-file approval is the native dialog.
        try:
            chosen=Path(filename).absolute();parent=chosen.parent.resolve(strict=True);target=parent/chosen.name
            pstat=parent.stat();parent_identity=(pstat.st_dev,pstat.st_ino)
            expected_target=download_target(target)
        except (OSError,ValueError,ServerError) as error:
            tab.status.setText("Gewähltes Anlageziel nicht sicher prüfbar.");return False
    tab._server_attachment_busy=True;tab._buttons();tab.status.setText("Anhang wird zentral abgerufen.")
    def settle():
        if tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab._read_serial==serial:
            tab._server_attachment_busy=False;tab._buttons()
    def done(data):
        if not valid():settle();return
        if historical:
            # Fresh server authorization after receiving verified bytes, before
            # any temporary file is even created. No external operation here.
            tab.status.setText("Historische Anlage vor Dateispeicherung prüfen.")
            def authorized(result):
                if not valid():settle();return
                try:
                    current=parent.stat()
                    if result is not True or (current.st_dev,current.st_ino)!=parent_identity or not valid():raise ServerError("Anlageziel oder Freigabe wurde geändert.")
                    save_verified_attachment(target,data.content,expected_target)
                    tab.status.setText("Anhang gespeichert.")
                except (OSError,ServerError):tab.status.setText("Anhang nicht sicher gespeichert; vorhandenes Ziel bleibt unverändert.")
                settle()
            tab.app._submit(lambda:bound.authorize_history_download(row,account,ref,data),authorized,on_error=failed,foreground=False)
            return
        tab._server_attachment_busy=False
        # Explicit user-selected destination only, atomic write; never open.
        sink=QSaveFile(filename);sink.setDirectWriteFallback(False)
        if not sink.open(QIODevice.WriteOnly) or sink.write(data)!=len(data) or not valid():
            sink.cancelWriting();tab.status.setText("Anhang konnte nicht sicher gespeichert werden.")
        elif not sink.commit():tab.status.setText("Anhang konnte nicht gespeichert werden.")
        else:tab.status.setText("Anhang gespeichert.")
        tab._buttons()
    def failed(error):
        if valid():tab.status.setText(str(error))
        settle()
    tab.app._submit(lambda:bound.download(row,account,ref),done,on_error=failed,foreground=False)
    return True


def _account(tab,row):
    entry=tab._entries.get(row['account'])
    return dict(entry.account) if entry else None


def can_mark(tab,rows):
    return bool(rows and len(rows)<=50 and tab._source.active() and not tab.app._busy and
                not tab._list_active and not tab._seen_active and not tab._read_active and not getattr(tab,"_server_move_busy",False) and
                all(tab._source.bound.can_seen(row,_account(tab,row)) and not row.get('_flags_unknown') for row in rows))


def mark_displayed(tab,row):
    # Never mark merely because a header arrived, a body fetch failed, or a
    # previous successful preview callback belongs to an old selection.
    if (row and not row.get('seen') and tab.isVisible() and tab._message is not None
        and getattr(tab,'_server_displayed_key',None)==tab._row_key(row)==tab._row_key(tab._row())
        and can_mark(tab,[row])):
        mutate_seen(tab,[row],True)


def toggle_seen(tab):
    rows=tab._selected_rows()
    if can_mark(tab,rows):mutate_seen(tab,rows,not all(r['seen'] for r in rows))


def mutate_seen(tab,rows,seen):
    if not can_mark(tab,rows):return
    bound=tab._source.bound;generation=tab._generation;stop=tab._stop
    captured=[(dict(row),_account(tab,row)) for row in rows]
    tab._seen_active=True;tab._buttons();tab.status.setText('Lesestatus wird aktualisiert …')
    def valid():return tab._source.active() and tab._source.bound is bound and tab._generation==generation and not stop.is_set()
    def work():
        completed=[];failed=[]
        for row,account in captured:
            if stop.is_set() or not bound.active():break
            try:bound.mark_seen(row,account,seen);completed.append(row)
            except Exception:failed.append(row);break  # uncertainty: no retry or further mutations
        return completed,failed
    def settle():
        tab._seen_active=False;tab._buttons()
        deferred=tab._server_deferred_load;tab._server_deferred_load=None
        selected=tab._server_deferred_selection;tab._server_deferred_selection=False
        if deferred is not None:load(tab,deferred)
        elif selected:select(tab)
    def done(data):
        if not valid():return
        completed,failed=data
        keys={(tab._row_key(r),r['_server_revision']) for r in completed}
        affected={r['account'] for r in completed}
        for row in tab._headers:
            if (tab._row_key(row),row.get('_server_revision')) in keys:row['seen']=seen
        for aid in affected:
            rows=[r for r in tab._headers if r['account']==aid and not r.get('_server_history')]
            if rows:tab._counts[(aid,'INBOX')]=(sum(not r['seen'] for r in rows),False)
        tab._update_folder_badges();tab._show_headers(behalten=True)
        if failed:
            tab.status.setText('Lesestatus nicht eindeutig bestätigt. Bitte Posteingang aktualisieren.')
            # No stale rows left actionable after an uncertain worker result.
            tab._server_deferred_load=False
        else:tab.status.setText(f'{len(completed)} Nachricht(en) aktualisiert.')
        settle()
    def failed(error):
        if valid():tab.status.setText('Lesestatus nicht bestätigt. Bitte aktualisieren.');tab._server_deferred_load=False;settle()
    tab.app._submit(work,done,on_error=failed,foreground=False)


def preview(tab):
    detail=tab._server_detail
    if not detail or not tab._source.active() or tab.app._busy:return
    bound=tab._source.bound;serial=tab._read_serial;generation=tab._generation
    def valid():return tab._source.active() and tab._source.bound is bound and generation==tab._generation and serial==tab._read_serial and tab._server_detail is detail
    def done(result):
        if not valid():return
        from ui.server_draft_preview import ServerDraftPreviewDialog
        dialog=ServerDraftPreviewDialog(tab.app,result)
        tab.app._draft_preview_dialog=dialog;tab.app._modal_depth+=1;tab.app._update_controls()
        try:dialog.exec()
        finally:
            tab.app._draft_preview_dialog=None;tab.app._modal_depth-=1;dialog.deleteLater();tab.app._update_controls()
    tab.app._submit(lambda:bound.preview(detail),done,on_error=lambda error:tab.status.setText(str(error)) if valid() else None)


def accounts_menu(tab):
    menu=QMenu(tab)
    menu.addAction("Konten / Ordner aktualisieren",lambda:load(tab,False,discover=True)).setEnabled(tab._source.active() and not tab._list_active and not tab._seen_active)
    if tab._source.active() and tab._source.bound.history:menu.addAction("Versandverlauf",lambda:tab._select_ref({"server_history":True}))
    menu.addSeparator();menu.addAction("Mailkonten im Firmenprofil (Server)").setEnabled(False)
    menu.addAction("Offline und Abrufintervall (zentraler Cache)").setEnabled(False)
    menu.exec(tab.account_btn.mapToGlobal(tab.account_btn.rect().bottomLeft()))


def filter_menu(tab):
    menu=QMenu(tab)
    for i in range(tab.filter.count()):
        action=menu.addAction(tab.filter.itemText(i),lambda _=False,i=i:tab.filter.setCurrentIndex(i));action.setCheckable(True);action.setChecked(i==tab.filter.currentIndex());action.setEnabled(tab.filter.itemData(i) in ("all","unread"))
    menu.addSeparator()
    for widget in (tab.threads,tab.all_folders):menu.addAction(widget.text()).setEnabled(False)
    menu.exec(tab.filter_btn.mapToGlobal(tab.filter_btn.rect().bottomLeft()))
