"""Original Aerion single-message MOVE/Trash binding, no local fallback."""
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog,QMessageBox
from services.server_mail_moves import ServerMailMoves,permitted


def blocked_key(tab,row):return (*tab._row_key(row),row.get("_server_revision"))


def options(tab,row,mode):
    return [f["name"] for f in tab._folders.get(row["account"],[]) if f.get("selectable") is True and f["name"]!=row["folder"] and (mode!="trash" or r"\Trash" in f.get("attributes",[]))]


def can_move(tab,mode="move"):
    if not tab._source.active() or tab.app._busy or tab._list_active or tab._read_active or tab._seen_active or getattr(tab,"_server_move_busy",False):return False
    rows=tab._selected_rows()
    if len(rows)!=1:return False
    row=rows[0];entry=tab._entries.get(row["account"]);bound=tab._source.bound
    return bool(permitted(bound.client,bound.session) and entry and entry.account.get("move_write") is True and entry.account["revision"]==row.get("_server_revision") and row.get("_server_stale") is False and not row.get("_server_history") and not row.get("_server_history_page") and not row.get("_server_compose") and tab._row_key(tab._row())==tab._row_key(row) and blocked_key(tab,row) not in getattr(tab,"_server_move_blocked",{}) and any(f["name"]==row["folder"] and f.get("selectable") is True for f in tab._folders.get(row["account"],[])) and options(tab,row,mode))


def confirm(tab,row,destination,mode):
    box=QMessageBox(tab);box.setIcon(QMessageBox.Question);box.setWindowTitle("Nachricht in Papierkorb" if mode=="trash" else "Nachricht verschieben")
    box.setTextFormat(Qt.PlainText);box.setText(f"Nachricht wirklich verschieben?\n\nVon: {row['from']}\nBetreff: {row['subject']}\nQuelle: {row['folder']}\nZiel: {destination}\n\nDie Nachricht wird nicht endgültig gelöscht.")
    box.setStandardButtons(QMessageBox.Yes|QMessageBox.No);box.setDefaultButton(QMessageBox.No)
    return box.exec()==QMessageBox.Yes


def move(tab,mode="move"):
    if not can_move(tab,mode):return False
    row=dict(tab._selected_rows()[0]);account=dict(tab._entries[row["account"]].account);bound=tab._source.bound;key=tab._row_key(row);generation=tab._generation;stop=tab._stop;folder_ref=dict(tab._folder() or {})
    def scope():return tab._source.active() and tab._source.bound is bound and tab._generation==generation and not stop.is_set()
    def selected():
        rows=tab._selected_rows();entry=tab._entries.get(row["account"])
        return scope() and dict(tab._folder() or {})==folder_ref and len(rows)==1 and tab._row_key(rows[0])==key and tab._row_key(tab._row())==key and rows[0]==row and entry and entry.account==account
    folders=options(tab,row,mode)
    destination,ok=QInputDialog.getItem(tab,"Nachricht verschieben","Zielordner:",folders,0,False)
    if not ok or destination not in folders or not selected() or not can_move(tab,mode):return False
    tab._server_move_busy=True;tab._buttons();tab.status.setText("Ziel und Nachrichtenidentität werden geprüft …")
    service=ServerMailMoves(bound.client,bound.session)
    def settle(status):
        if not scope():return
        tab._server_move_busy=False;tab.status.setText(status);tab._buttons()
        deferred=getattr(tab,"_server_move_deferred_load",None);tab._server_move_deferred_load=None
        if deferred is not None:
            from ui.aerion_server_binding import load
            load(tab,deferred[0],discover=deferred[1])
    def finished(receipt):
        if not scope():return
        state=receipt["state"] if receipt else "unknown"
        if state!="not_moved":
            tab._server_move_blocked[blocked_key(tab,row)]=state
            # Never fabricate a destination row. Drop only the affected folder
            # snapshots in the native view; explicit refresh reads them again.
            affected={row["folder"],destination}
            tab._headers=[r for r in tab._headers if r.get("account")!=row["account"] or r.get("folder") not in affected]
            for f in affected:tab._counts.pop((row["account"],f),None)
            tab._read_serial+=1;tab._read_active=False;tab._server_displayed_key=None;tab._server_detail=None;tab._clear_preview()
            tab._show_headers();tab._update_folder_badges()
        messages={"moved":"Nachricht verschoben. Quell- und Zielordner bei Bedarf aktualisieren.","unknown":"MOVE-Ausgang ungeklärt. Nicht erneut verschieben; Ordner nur lesend aktualisieren.","not_moved":"Nachricht wurde nicht verschoben."}
        settle(messages[state])
    def preflight_ready(preview):
        if not selected():settle("Auswahl wurde geändert. Keine Nachricht verschoben.");return
        if not confirm(tab,row,destination,mode):settle("Verschieben abgebrochen.");return
        if not selected() or destination not in options(tab,row,mode):settle("Auswahl wurde geändert. Keine Nachricht verschoben.");return
        operation=str(uuid4());tab.status.setText("Nachricht wird zentral verschoben …")
        def work():
            if stop.is_set() or not bound.active():return None
            return service.commit(account,row,preview,operation)
        tab.app._submit(work,finished,on_error=lambda error:finished(None),foreground=False)
    tab.app._submit(lambda:service.preflight(account,row,destination,mode),preflight_ready,on_error=lambda error:settle(str(error)),foreground=False)
    return True
