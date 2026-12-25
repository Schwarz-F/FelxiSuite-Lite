"""Server data binding for the original AerionMailTab widgets (no second UI)."""
from threading import Event
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu
from services.server_mail_workspace import STATES


def clear(tab):
    tab._source.clear();tab._generation+=1;tab.ctx=None
    tab._stop.set();tab._stop=Event();tab._timer.stop();tab._reset_loads()
    tab._loaded=False;tab._entries={};tab._folders.clear();tab._headers=[];tab._sichtbare_headers=[];tab._row_index.clear();tab._pages={};tab._counts.clear();tab._snippets.clear();tab._search_key=None
    tab._actual_folder=None;tab._actual_folder_title="Alle Posteingänge";tab._category_items={}
    tab._server_detail=None;tab._offline=True;tab._all_firms=False
    tab._server_displayed_key=None;tab._server_deferred_selection=False;tab._server_deferred_load=None
    tab.search.clear();tab.search_panel.hide();tab.search_btn.setChecked(False)
    tab.folders.blockSignals(True);tab.folders.clear();tab.folders.blockSignals(False)
    tab.messages.blockSignals(True);tab.messages.clear();tab.messages.blockSignals(False)
    tab.count_label.clear();tab._clear_preview();tab.status.clear();tab._buttons()


def bind(tab,client,session):
    clear(tab);tab._source.bind(client,session)
    if not tab._source.active():return
    bound=tab._source.bound;tab.ctx=session;tab.company_label.setText(bound.firma)
    tab._tree({"all":True} if bound.inbox else {"server_history":True})


def load(tab,network=False):
    if not tab._source.active() or tab._list_active and network:return
    if tab._seen_active:
        tab._server_deferred_load=bool(network)
        return
    bound=tab._source.bound;ref=dict(tab._folder() or ({"all":True} if bound.inbox else {"server_history":True}))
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
        if ref.get("server_history"):tab._headers=[]
        else:tab._headers=[r for r in tab._headers if not r.get("_server_history") and (not target or (r["account"],r["_server_revision"])==(target,ref["server_revision"]))]
        tab._show_headers()
    tab.status.setText("Posteingang wird abgerufen …" if network and not ref.get("server_history") else "Zentraler Mailbestand wird geladen …")
    def valid():return tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab._list_serial==serial and not cancel.is_set()
    def done(data):
        if not valid() or data is None:return
        accounts,rows,status,offline=data
        tab._list_active=False;tab._loaded=True;tab._entries=accounts;tab._offline=offline
        tab._folders={i:[{"name":"INBOX","type":"inbox"}] for i in accounts}
        tab._headers=rows;tab._counts.clear()
        for aid in accounts:
            shown=[r for r in rows if r["account"]==aid]
            if shown:tab._counts[(aid,"INBOX")]=(sum(not r["seen"] for r in shown),False)
        selected=dict(ref);selected.pop("server_revision",None)
        if selected.get("account") and selected["account"] not in accounts:selected={"all":True}
        tab._tree(selected);tab._show_headers();tab.status.setText(status);tab._buttons()
    def failed(error):
        if not valid():return
        tab._list_active=False;tab._loaded=True;tab._headers=[];tab._counts.clear();tab._show_headers();tab.status.setText(str(error));tab._buttons()
    tab.app._submit(lambda:bound.load(ref,network,cancel.is_set),done,on_error=failed,foreground=False)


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
        history=row.get("_server_history")
        tab._message={"body":detail["body"],"html":""}
        tab.subject.setText(detail["subject"] or "(Ohne Betreff)")
        if history:
            tab._server_detail=detail;tab.details.setText(f'Von: {detail["from_address"]}\nAn: {detail["recipient"]}\nBeleg: {detail["archive_number"]}.pdf · {STATES[detail["state"]]}')
            tab.attachments.addItem(detail["archive_number"]+".pdf");tab.attachment_panel.show()
            tab.links.setText("Archivierter Beleg");tab.link_open.setToolTip("Belegvorschau");tab.link_open.setAccessibleName("Belegvorschau");tab.link_panel.show();tab.link_open.show()
        else:
            tab.details.setText(f'Von: {detail["from"]}\nAn: {detail["to"]}\nDatum: {detail["date"]}')
            for name in detail["attachments"]:tab.attachments.addItem(name)
            tab.attachment_panel.setVisible(bool(detail["attachments"]))
        tab._display_body();tab._server_displayed_key=key
        tab.status.setText("Nachricht angezeigt." if bound.can_seen(row,account) else "Zentraler Lesemodus · kein Lesestatus geändert.")
        tab._buttons();mark_displayed(tab,row)
    def failed(error):
        if valid():tab._read_active=False;tab._clear_preview();tab.status.setText(str(error));tab._buttons()
    tab.app._submit(lambda:bound.message(row,account),done,on_error=failed,foreground=False)


def _account(tab,row):
    entry=tab._entries.get(row['account'])
    return dict(entry.account) if entry else None


def can_mark(tab,rows):
    return bool(rows and len(rows)<=50 and tab._source.active() and not tab.app._busy and
                not tab._list_active and not tab._seen_active and not tab._read_active and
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
    menu.addAction("Konten / Ordner aktualisieren",lambda:load(tab,False)).setEnabled(tab._source.active() and not tab._list_active)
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
