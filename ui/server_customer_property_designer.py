"""Provider for the ORIGINAL Einstellungen > Daten designer; no local profile."""
from copy import deepcopy
from uuid import uuid4
from core.customer_property_fields import empty,normalize
from services import server_customer_properties as api


class ServerCustomerPropertyDesigner:
    def __init__(self,owner):
        self.owner=owner;self.panel=None
        self.client=None;self.session=None;self.base=None;self.pending=None;self.busy=False;self.serial=0

    def attach(self,panel):self.panel=panel

    def active(self):
        return bool(self.session is getattr(self.owner,"session",None) and api.allowed(self.client,self.session))

    def writable(self):
        return self.active() and api.allowed(self.client,self.session,True)

    def can_edit(self):
        return bool(self.writable() and self.base is not None and not self.busy and self.pending is None)

    def can_save(self):
        return bool(self.writable() and self.base is not None and not self.busy and (self.pending is not None or self.panel._dirty))

    def blocking(self):
        return bool(self.active() and (self.pending is not None or self.panel._dirty))

    def section(self,target):
        return deepcopy((self.base["data"] if self.base else empty())[target])

    def proposed(self,target,cfg):
        data=deepcopy(self.base["data"] if self.base else empty())
        # UI-only metadata belongs to the existing generic panel, not the
        # central property model. Do not accept changed layout metadata.
        if set(cfg)-{"tabs","felder","tab_modus","tab_sichtbar_wenn"} or cfg.get("tab_modus") or cfg.get("tab_sichtbar_wenn"):
            raise ValueError("Nicht freigegebene Layout- oder Filterdefinition.")
        data[target]={key:cfg[key] for key in ("tabs","felder")}
        return normalize(data)

    def _valid(self,serial,session):
        return self.serial==serial and self.session is session and self.active()

    def controls(self):
        if self.panel is not None:self.panel._server_controls()
        if getattr(self.owner,"tabs",None) is not None:
            refresh=getattr(self.owner.tabs,"zustand_aktualisieren",None)
            if callable(refresh):refresh()
        update=getattr(self.owner,"_update_controls",None)
        if callable(update):update()

    def clear(self):
        self.serial+=1;self.client=None;self.session=None;self.base=None;self.pending=None;self.busy=False
        if self.panel is not None:
            dialog=getattr(self.panel._single_panel,"dialog",None)
            if dialog is not None:dialog.reject()
            self.panel._server_reload(reset_target=True)

    def bind(self,client,session):
        self.clear()
        if api.allowed(client,session):self.client=client;self.session=session
        self.controls()

    def refresh(self,*,discard=False):
        if not self.active() or self.busy:return False
        if not discard and (self.panel._dirty or self.pending):return False
        if discard:self.pending=None
        self.busy=True;self.serial+=1;serial=self.serial;session=self.session;client=self.client
        self.panel._status_setzen("Zentrale Zusatzfelder werden geladen …");self.controls()
        def completed(data):
            if not self._valid(serial,session):return
            self.base=data;self.busy=False;self.pending=None
            self.panel._server_reload()
        def failed(err):
            if not self._valid(serial,session):return
            # A failed refresh must not permit editing an unverifiable stale
            # configuration, nor leak any fields into another company.
            self.base=None;self.busy=False;self.pending=None;self.panel._server_reload()
            self.panel._status_setzen(str(err));self.controls()
        self.owner._submit(lambda:api.load(client,session),completed,on_error=failed,foreground=False)
        return True

    def save(self,target,cfg):
        if not self.can_save():return False
        if self.pending is None:
            data=self.proposed(target,cfg)
            if data==self.base["data"]:
                self.panel._server_reload();return True
            self.pending={"data":data,"revision":self.base["revision"],"operation":str(uuid4())}
        command=self.pending;self.busy=True;serial=self.serial;session=self.session;client=self.client
        self.panel._status_setzen("Zentrale Definition wird gespeichert …");self.controls()
        def completed(data):
            if not self._valid(serial,session):return
            self.base=data;self.pending=None;self.busy=False
            self.panel._server_reload()
            # Customer tab re-entry fetches both rows and exact new config.
            pending=getattr(self.owner,"_pending_refresh",None)
            if pending is not None:pending.add("customers")
        def failed(err):
            if not self._valid(serial,session):return
            self.busy=False
            if getattr(err,"status",None) in (401,403,404,409,412,422):
                self.pending=None
                if getattr(err,"status",None) in (401,403,404,412):self.base=None
                self.panel._status_setzen(str(err)+" – bitte zurücksetzen und neu laden.")
            else:
                # Retry the exact immutable command, never issue a second
                # change on an ambiguous transport failure.
                self.panel._status_setzen("Übertragung unbestätigt – Speichern erneut ausführen.")
            self.controls()
        self.owner._submit(lambda:api.save(client,session,command["revision"],command["data"],command["operation"]),completed,on_error=failed,foreground=False)
        return False
