"""Read-only central mailbox discovery, prospective route not registered by create_app.

Uses the existing explicitly configured revision-bound IMAP provider, authorization
and operation limiter. No selection, mailbox creation/mutation, message reads,
persistent cache, mailbox-name input or external access in tests.
"""
from datetime import datetime,timezone
import unicodedata
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from server.auth import AuthContext,require_context
from server.central_inbox import _provider,_scope_view,_key,RefreshCommand
from server import mail_providers

router=APIRouter(prefix="/api/v1",tags=["central mailbox discovery read-only"])
FOLDER_LIMIT=200
FOLDER_NAME_LIMIT=512
ATTRIBUTES=frozenset(r"\Noselect \NonExistent \Noinferiors \HasChildren \HasNoChildren \Marked \Unmarked \Subscribed \Remote \All \Archive \Drafts \Flagged \Junk \Sent \Trash \Important".split())
UNSELECTABLE=frozenset((r"\Noselect",r"\NonExistent",r"\Remote"))


def _valid_text(value):
    return type(value) is str and all(c!="\ufffd" and unicodedata.category(c) not in ("Cc","Cf","Cs","Zl","Zp") for c in value)


def parse_folders(result):
    """Reject invalid, ambiguous, incomplete or unbounded metadata, no partial result."""
    try:
        if type(result) is not dict or set(result)!={"ok","folders"} or result["ok"] is not True:raise ValueError
        data=result["folders"]
        if type(data) is not dict or set(data)!={"items"}:raise ValueError
        items=data["items"]
        if type(items) is not list or len(items)>FOLDER_LIMIT:raise ValueError
        seen=set();rows=[]
        for row in items:
            if type(row) is not dict or set(row)!={"name","delimiter","selectable","attributes"}:raise ValueError
            name=row["name"];delim=row["delimiter"];attrs=row["attributes"]
            if not _valid_text(name) or not name.strip() or len(name.encode("utf-8"))>FOLDER_NAME_LIMIT or name in seen:raise ValueError
            if name.isascii() and name.lower()=="inbox" and name!="INBOX":raise ValueError
            if delim is not None and (not _valid_text(delim) or len(delim)!=1 or delim=="\0"):raise ValueError
            if type(attrs) is not list or any(type(a) is not str or a not in ATTRIBUTES for a in attrs) or attrs!=sorted(set(attrs)):raise ValueError
            if {r"\HasChildren",r"\HasNoChildren"}<=set(attrs) or {r"\Marked",r"\Unmarked"}<=set(attrs):raise ValueError
            if type(row["selectable"]) is not bool or row["selectable"]!=(not bool(UNSELECTABLE.intersection(attrs))):raise ValueError
            seen.add(name);rows.append({"name":name,"delimiter":delim,"selectable":row["selectable"],"attributes":list(attrs)})
        return sorted(rows,key=lambda x:(x["name"]!="INBOX",x["name"]))
    except (ValueError,TypeError,KeyError,UnicodeError):raise HTTPException(502,"Invalid IMAP folder response") from None


def discover(provider):
    if not mail_providers._network_allowed(provider):raise HTTPException(503,"External IMAP disabled in test profile")
    if mail_providers._rpc({"protocol":1,"op":"imap_folders_capability"})!={"ok":True,"code":"imap_folders_readonly"}:
        raise HTTPException(503,"Read-only Aerion folder discovery unavailable")
    result=mail_providers._rpc({"protocol":1,"op":"imap_folders","host":provider.host,"port":provider.port,"security":provider.security,"username":provider.username,"password":provider.password})
    if type(result) is dict and result.get("code")=="folder_limit":raise HTTPException(413,"IMAP folder list exceeds pilot limit")
    if type(result) is not dict or result.get("ok") is not True:raise HTTPException(502,"IMAP folder discovery not confirmed")
    return parse_folders(result)


@router.post("/mail-inbox/{ident}/folders/refresh")
def refresh_folders(ident:UUID,payload:RefreshCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    # Explicit read action only (no implicit frontend network probes). Re-use
    # the existing provider-wide slot/cooldown, including concurrent INBOX.
    with request.app.state.db.connection() as conn:
        provider=_provider(conn,ctx,request,ident,payload.revision)
    cache=request.app.state.inbox_cache
    directory=getattr(request.app.state,"folder_directory",None)
    if directory is not None and not directory.allow_refresh(provider.key):raise HTTPException(429,"IMAP folder discovery busy")
    if not cache.begin(provider,refresh=directory is None):raise HTTPException(429,"IMAP read busy")
    try:
        items=discover(provider)
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,payload.revision) is not provider:raise HTTPException(409,"Inbox identity changed")
        checked=datetime.now(timezone.utc).isoformat()
        directory=getattr(request.app.state,"folder_directory",None)
        if directory is not None:directory.store(_key(ctx,provider),items,checked)
        return JSONResponse({**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"items":items,"checked_at":checked},headers={"Cache-Control":"no-store"})
    finally:cache.end(provider)
