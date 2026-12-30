"""Read-only aggregation of provider-declared Sent mailboxes, never a delivery log."""
from concurrent.futures import ThreadPoolExecutor
from services.server_client import ServerError
from services.server_inbox import folders_allowed

MAX_ACCOUNTS=16

def _directories(bound,accounts):
    return {d["sender_id"]:d for d in bound.inbox.directories()
            if d["sender_id"] in accounts and d["revision"]==accounts[d["sender_id"]].account["revision"]}

def _fetch(bound,account,folder,network,cancelled):
    if cancelled():return None
    if not network:
        cached=bound.inbox.folder_headers(account,folder)
        if cached["validity"]:return cached
    if cancelled():return None
    return bound.inbox.folder_headers(account,folder,refresh=True)

def load(bound,accounts,network,cancelled,*,discover=False):
    from services.server_mail_workspace import ServerAccount
    if not bound.inbox or not folders_allowed(bound.client,bound.session):raise ServerError("Gesendete IMAP-Ordner nicht freigegeben.",403)
    bound.require()
    if not accounts:return {},[],"Keine freigegebenen IMAP-Konten für Gesendet.",True,{}
    if len(accounts)>MAX_ACCOUNTS:
        return accounts,[],"Zu viele Konten für die Gesendet-Gesamtansicht (max. 16). Bitte einzelne Konten öffnen.",True,bound._folder_map(accounts)
    dirs=_directories(bound,accounts);errors=set()
    # Discovery runs only for explicitly selected Sent aggregate/refresh,
    # and only under the existing actor-partitioned LIST API.
    missing=[e.account for aid,e in accounts.items() if discover or not dirs.get(aid,{}).get("checked_at")]
    def refresh(account):
        if cancelled():return None
        try:bound.inbox.refresh_directory(account);return None
        except ServerError as error:
            if error.status in (401,403):raise
            return account["id"]
    if missing:
        with ThreadPoolExecutor(max_workers=2) as pool:
            errors.update(x for x in pool.map(refresh,missing) if x)
    if cancelled():return None
    dirs=_directories(bound,accounts);folder_map=bound._folder_map(accounts,dirs.values())
    selected={}
    unavailable=set();ambiguous=set()
    for aid,entry in accounts.items():
        if aid in errors:continue
        matches=[f["name"] for f in folder_map[aid] if f["type"]=="sent" and f.get("selectable") is True]
        if len(matches)==1:selected[aid]=(entry.account,matches[0],dirs[aid])
        elif len(matches)>1:ambiguous.add(aid)
        else:unavailable.add(aid)
    def headers(item):
        aid,(account,folder,_)=item
        try:return aid,_fetch(bound,account,folder,network,cancelled),False
        except ServerError as error:
            if error.status in (401,403):raise
            # A failed refresh must not make a stale cache look current.
            return aid,None,True
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(headers,selected.items()))
    if cancelled():return None
    # Fresh account and LIST epochs after asynchronous reads. A changed
    # account or directory invalidates all rows for that account.
    fresh={a["id"]:ServerAccount(a,bound.firma) for a in bound.inbox.accounts()}
    fresh_dirs=_directories(bound,fresh);fresh_map=bound._folder_map(fresh,fresh_dirs.values())
    rows=[];partial=set();changed=set(accounts)^set(fresh)
    for aid,view,failed in results:
        account,folder,epoch=selected[aid]
        if aid not in fresh or fresh[aid].account!=account or fresh_dirs.get(aid)!=epoch:
            changed.add(aid);continue
        if failed or view is None:
            errors.add(aid);continue
        if view["stale"] or not view["validity"] or len(view["messages"])!=view["total"]:partial.add(aid)
        rows.extend(bound._folder_rows(account,folder,view,sent=True))
    bound.require()
    if cancelled():return None
    status=f"{len(rows)} Nachrichten in Gesendet (IMAP)"
    if unavailable:status+=f" · {len(unavailable)} Konten ohne eindeutigen Sent-Ordner"
    if ambiguous:status+=f" · {len(ambiguous)} Konten mit mehreren Sent-Ordnern (einzeln öffnen)"
    if errors:status+=f" · {len(errors)} Abruffehler"
    if partial:status+=f" · {len(partial)} Konten nur teilweise oder veraltet"
    if changed:status+=f" · {len(changed)} Konten/Ordner geändert (aktualisieren)"
    # Deliberately don't add move_write to aggregate entries; all controls
    # which mutate a source mailbox remain disabled in this aggregate.
    return fresh,rows,status,bool(unavailable or ambiguous or errors or partial or changed),fresh_map
