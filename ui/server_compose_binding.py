"""Original modeless Aerion composer for actor-private central text drafts."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QDialog,QMessageBox
from shiboken6 import isValid
from services.server_client import ServerError
from services.server_sender_accounts import SenderAccounts


def allowed(client,session,*,write=False):
    if not client or "central_compose_drafts" not in client.features:return False
    from services.server_compose_drafts import allowed as permitted
    return permitted(client,session,write=write)


def accounts(bound):
    if not allowed(bound.client,bound.session):raise ServerError("Private Serverentwürfe nicht freigegeben.",403)
    return [dict(a) for a in SenderAccounts(bound.client,bound.session).list() if a["active"]]


def draft_service(bound,account):
    from services.server_compose_drafts import ComposeDrafts
    return ComposeDrafts(bound.client,bound.session,account)


def _account_match(rows,ref):
    return next((a for a in rows if (a["id"],a["revision"])==ref),None)


def list_rows(bound,cancelled):
    rows=[];seen=set()
    for account in accounts(bound):
        if cancelled():return None
        from services.server_compose_drafts import delivery_status_allowed
        service=draft_service(bound,account);records=service.list()
        states=service.delivery_states() if delivery_status_allowed(bound.client,bound.session) else None
        for record in records:
            delivery=states.get(record["id"]) if states is not None else None
            if states is not None and (delivery is None or delivery["revision"]!=record["revision"]):raise ServerError("Entwurfsstand beim Laden geändert. Bitte Liste aktualisieren.",412)
            delivery_state=delivery["state"] if delivery else None
            prefix="[Angenommen] " if delivery_state=="accepted" else "[Ungeklärt] " if delivery_state=="unknown" else ""
            if record["id"] in seen:raise ServerError("Mehrdeutige Entwurfsidentität.")
            seen.add(record["id"]);data=record["data"]
            rows.append({"account":account["id"],"folder":"@server-compose","validity":0,"uid":record["id"],"firma":bound.firma,
                         "subject":prefix+data["subject"],"date":record.get("updated_at",""),"seen":True,"flagged":False,"attach":bool(delivery and delivery["has_attachments"]),"_delivery_state":delivery_state,
                         "from":account["address"],"to":", ".join(data["to"]),"_server_compose":True,"_server_revision":account["revision"],"_draft_revision":record["revision"]})
            if len(rows)>20:raise ServerError("Zu viele private zentrale Entwürfe.")
    return rows


def detail(bound,row):
    account=_account_match(accounts(bound),(row["account"],row["_server_revision"]))
    if not account:raise ServerError("Absenderrevision nicht mehr freigegeben.",409)
    record=draft_service(bound,account).get(row["uid"])
    if record["revision"]!=row["_draft_revision"]:raise ServerError("Entwurf geändert. Bitte Liste aktualisieren.",412)
    return record


def can_new(tab):
    return bool(tab._source.active() and tab.app._shared_write_preview and tab.app.session is tab._source.bound.session and tab.isVisible()
                and not tab.app._busy and not tab._list_active and not getattr(tab,"_server_compose_busy",False)
                and allowed(tab._source.bound.client,tab._source.bound.session,write=True))


def can_edit(tab):
    row=tab._row()
    return bool(can_new(tab) and row and row.get("_server_compose") and len(tab._selected_rows())==1)


def clear(tab):
    composer=getattr(tab,"_composer",None)
    if composer is not None and isValid(composer) and getattr(composer,"_server_compose",False):
        composer.invalidate()
    tab._server_compose_busy=False


def refresh(tab,bound):
    if tab._source.active() and tab._source.bound is bound:
        if (tab._folder() or {}).get("server_compose"):
            from ui.aerion_server_binding import load
            load(tab,False)
        else:tab._buttons()


def open_composer(tab,*,edit=False,contact=None):
    if contact is not None:
        if edit or not contact[0]() or not tab._source.active() or not tab.app._shared_write_preview or tab.app._busy or getattr(tab,"_server_compose_busy",False):return False
    elif not (can_edit(tab) if edit else can_new(tab)):return False
    prior=tab._composer
    if prior is not None and isValid(prior) and prior.isVisible():prior.raise_();return False
    bound=tab._source.bound;generation=tab._generation;row=dict(tab._row()) if edit else None
    def valid():return bool(tab._source.active() and tab._source.bound is bound and tab._generation==generation and tab.app.session is bound.session
                            and tab.app._shared_write_preview and allowed(bound.client,bound.session,write=True) and (row is None or tab._row_key(tab._row())==tab._row_key(row)) and (contact is None or contact[0]()))
    chosen=(row["account"],row["_server_revision"]) if row else None
    if not edit and contact is None:
        ref=tab._folder() or {};entry=tab._entries.get(ref.get("account"))
        if entry:chosen=(entry.account["id"],entry.account["revision"])
    tab._server_compose_busy=True;tab._buttons()
    def work():
        entries=accounts(bound);record=None
        if row:
            account=_account_match(entries,chosen)
            if account is None:raise ServerError("Absenderrevision nicht mehr freigegeben.",409)
            service=draft_service(bound,account);record=service.get(row["uid"])
            from services.server_compose_drafts import delivery_status_allowed
            if delivery_status_allowed(bound.client,bound.session):
                state=service.delivery_states().get(record["id"])
                if state is None or state["revision"]!=record["revision"]:raise ServerError("Entwurfsstand beim Öffnen geändert. Bitte Liste aktualisieren.",412)
                record={**record,"_delivery_state":state["state"]}
            if record["revision"]!=row["_draft_revision"]:raise ServerError("Entwurf geändert. Bitte Liste aktualisieren.",412)
        return entries,record,contact[1](bound) if contact is not None else None
    def failed(error):
        if valid():(tab.app.status if contact is not None else tab.status).setText(str(error))
        if tab._source.active() and tab._source.bound is bound:tab._server_compose_busy=False;tab._buttons()
    def done(result):
        if tab._source.active() and tab._source.bound is bound:tab._server_compose_busy=False;tab._buttons()
        if not valid():return
        entries,record,initial_to=result
        if not entries:(tab.app.status if contact is not None else tab.status).setText("Keine aktiven zentralen Absenderkonten verfügbar.");return
        from ui.server_aerion_composer import ServerAerionComposer
        dialog=ServerAerionComposer(tab,bound,generation,entries,chosen,record,initial_to=initial_to)
        tab._composer=dialog;dialog.setModal(False)
        def closed(*_):
            if tab._composer is dialog:tab._composer=None
            dialog.deleteLater();tab._buttons()
        dialog.finished.connect(closed);dialog.show();dialog.raise_()
    tab.app._submit(work,done,on_error=failed,foreground=False)
    return True
