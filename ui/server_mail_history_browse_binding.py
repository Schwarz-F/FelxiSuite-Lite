"""Existing Older-Mail button and search entry for single-folder historical reads."""
from threading import Event
from services.server_mail_history_browse import HistoryBrowse,allowed,query_valid
from services.server_client import ServerError

def target(tab):
    if not tab._source.active():return None
    b=tab._source.bound;ref=tab._folder() or {};aid=ref.get("account")
    if not b.inbox or not allowed(b.client,b.session) or not aid or ref.get("server_sent"):return None
    entry=tab._entries.get(aid);folder=ref.get("folder") or "INBOX"
    if not entry or folder!="INBOX" and not any(f["name"]==folder and f.get("selectable") for f in tab._folders.get(aid,[])):return None
    return b,dict(entry.account),folder

def available(tab):
    return bool(target(tab))

def can_more(tab):
    t=target(tab);state=getattr(tab,"_server_history_view",None)
    return bool(t and not tab.app._busy and not tab._list_active and not tab._seen_active and not tab._read_active
                and not getattr(tab,"_server_move_busy",False) and (not state or state["last"]["has_more"]))

def search(tab):
    t=target(tab);query=tab.search.text().strip();state=getattr(tab,"_server_history_view",None)
    if t and query:return run(tab,query,older=False)
    if state and state["last"]["query"] and not query:
        from ui.aerion_server_binding import load
        return load(tab,False)
    tab._show_headers(behalten=True)

def more(tab):
    if not can_more(tab):return False
    state=getattr(tab,"_server_history_view",None)
    return run(tab,state["last"]["query"] if state else "",older=True)

def run(tab,query,*,older):
    t=target(tab)
    if not t or tab.app._busy or tab._list_active or tab._read_active or tab._seen_active or getattr(tab,"_server_move_busy",False):return False
    if not query_valid(query):
        tab.status.setText("Suchtext maximal 200 UTF-8-Bytes, keine Steuerzeichen.");return False
    b,account,folder=t;generation=tab._generation
    old=getattr(tab,"_server_history_view",None) if older else None
    if old and (old["account"],old["folder"])!=(account,folder):return False
    if old and not old["last"]["has_more"]:return False
    service=HistoryBrowse(b.client,b.session,account,folder)
    tab._list_serial+=1;serial=tab._list_serial
    tab._list_stop.set();tab._list_stop=Event();cancel=tab._list_stop
    tab._list_active=True;tab._read_serial+=1;tab._read_active=False;tab._server_displayed_key=None;tab._clear_preview()
    tab._buttons();tab.status.setText("Begrenzte IMAP-Suche läuft." if query else "Ältere Nachrichten werden lesend geladen.")
    def valid():return tab._source.active() and tab._source.bound is b and tab._generation==generation and tab._list_serial==serial and not cancel.is_set() and target(tab)==t
    def work():
        if cancel.is_set():return None
        if old:return [service.more(old["last"])],None
        first=service.start(query)
        if older and first["has_more"] and not cancel.is_set():
            try:return [first,service.more(first)],None
            except ServerError as error:
                if error.status in (401,403,409):raise
                return [first],"Weitere Seite nicht bestätigt; erneut versuchen."
        return [first],None
    def fail(error):
        if not valid():return
        tab._list_active=False
        if not old or getattr(error,"status",None)==409:
            tab._server_history_view=None;tab._headers=[];tab._offline=True;tab._show_headers()
        tab.status.setText("Historischer Abruf nicht bestätigt. "+str(error));tab._buttons()
    def done(data):
        if not valid() or data is None:return
        pages,error=data
        rows=list(tab._headers) if old else []
        ids={r["uid"] for r in rows}
        sent=any(f["name"]==folder and f["type"]=="sent" for f in tab._folders.get(account["id"],[]))
        last=old["last"] if old else None
        for p in pages:
            if last and (p["browse_id"],p["validity"],p["page"])!=(last["browse_id"],last["validity"],last["page"]+1):fail(ServerError("Historischer Seitenkonflikt.",409));return
            if any(r["uid"] in ids for r in p["messages"]):fail(ServerError("Doppelte historische UID.",409));return
            rows.extend([{**r,"account":account["id"],"folder":folder,"validity":p["validity"],"firma":b.firma,"to":"","flagged":False,"attach":False,
                          "_server_revision":account["revision"],"_server_stale":True,"_server_sent":sent,"_server_history_page":True,"_server_browse_id":p["browse_id"],"_server_history_query":query} for r in p["messages"]])
            ids.update(r["uid"] for r in p["messages"]);last=p
        tab._list_active=False;tab._server_history_view={"account":account,"folder":folder,"last":last}
        tab._headers=rows;tab._counts.clear();tab._offline=bool(last["has_more"] or last["limit_reached"]);tab._show_headers();tab._update_folder_badges()
        status=f"{len(rows)} Nachrichten · historische Lesesicht, Seite {last['page']}"
        if query:status+=" · Provider-Suche (Betreff/Von/An)"
        if last["has_more"]:status+=" · weitere UID-Bereiche möglich"
        if last["limit_reached"]:status+=" · Abrufgrenze erreicht, Teilresultat"
        if error:status+=" · "+error
        tab.status.setText(status);tab._buttons()
    tab.app._submit(work,done,on_error=fail,foreground=False);return True
