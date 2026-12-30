"""Original native ShortcutsPanel, bound only to company-scoped server settings."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QInputDialog,QMessageBox,QPushButton
from core.cash_shortcut_profiles import checked_config,name_key
from pos.shortcuts import ShortcutsPanel,AKTIONEN,DEFAULT_SHORTCUTS
from services.server_cash_shortcut_profiles import CashShortcutProfilesClient,allowed
from ui.kv_ribbon import KV_SEITEN,_profil_menue,_profil_waehlen
PAGE=KV_SEITEN["Shortcuts"]

class ServerShortcutsPanel(ShortcutsPanel):
    zustand_geaendert=Signal()
    def __init__(self,app):
        self.registry=None;self._serial=0;self._busy=False;self._pending=None;self._row=None;self._selected=""
        self._stale=False;self._updating=False
        super().__init__(app)
        self.b_neu,self.b_save,self.b_delete=self._band_eigene_elemente[2:]
        self.b_refresh=QPushButton("Aktualisieren");self.b_refresh.clicked.connect(self.refresh)
        self.layout().itemAt(0).layout().insertWidget(len(self._band_eigene_elemente),self.b_refresh)
        from pos.server_cash_shortcut_dispatch import SUPPORTED
        for i,(action,_) in enumerate(AKTIONEN):
            editor=self.table.cellWidget(i,1);editor.keySequenceChanged.connect(self._controls)
            if action not in SUPPORTED:
                hint="Belegung gespeichert, operative Aktion in der zentralen Kassenvorbereitung noch nicht freigegeben."
                editor.setToolTip(hint);self.table.item(i,0).setToolTip(hint);editor.setAccessibleDescription(hint)
        self.clear_scope()
    def active(self):
        r=self.registry
        return bool(r and self.app.session is r.session and allowed(r.client,r.session))
    def _darf_profile(self):
        return bool(self.active() and self.app._shared_write_preview and allowed(self.registry.client,self.registry.session,True))
    def _visible_context(self):
        tabs=getattr(self.app,"tabs",None)
        return bool(tabs and tabs.currentIndex()==tabs.indexOf(getattr(self.app,"kassenverwaltung_tab",None)) and tabs.currentIndex()>=0)
    def _ready(self):
        return bool(self.active() and self._visible_context() and self._row is not None and not self._busy and not self.app._busy and not self.app._modal_depth)
    def _editable(self):
        return self._ready() and self._darf_profile() and not self._pending and not self._stale
    def _values(self):
        return {key:self.table.cellWidget(i,1).keySequence().toString(QKeySequence.PortableText) for i,(key,_) in enumerate(AKTIONEN)}
    def dirty(self):
        return bool(self._row and self._selected and self._values()!=self._row["data"]["profiles"][self._selected])
    def blocking(self):return bool(self._pending or self.dirty())
    def can_create(self):return self._editable() and not self.dirty()
    def can_choose(self):return self._ready() and not self._pending and not self._stale
    def can_delete(self):return self.can_create() and self._selected not in ("","Standard")
    def can_refresh(self):
        return bool(self.active() and self._visible_context() and not self._busy and not self.app._busy and not self._pending and not self.app._modal_depth)
    def speicherbar(self):
        if self._pending:return self._ready() and self._darf_profile()
        if not self._editable() or not self._selected:return False
        return self.dirty() or self._row["data"]["active"]!=self._selected
    def _controls(self,*_):
        if self._updating or not hasattr(self,"b_refresh"):return
        for i in range(len(AKTIONEN)):self.table.cellWidget(i,1).setEnabled(bool(self._editable() and self._selected))
        self.combo.setEnabled(self.can_choose());self.b_neu.setEnabled(self.can_create());self.b_delete.setEnabled(self.can_delete())
        self.b_save.setEnabled(self.speicherbar());self.b_save.setText("Erneut übertragen" if self._pending else "Speichern && aktivieren")
        self.b_refresh.setEnabled(self.can_refresh());self.sync_native_actions();self.zustand_geaendert.emit()
    def sync_native_actions(self):
        if not hasattr(self,"b_refresh"):return
        covered=lambda key:self.app.server_ribbon_covers(PAGE,"kv."+key)
        for w in self._band_eigene_elemente[:2]:w.setVisible(not covered("shortcut_waehlen"))
        for w,key in ((self.b_neu,"shortcut_neu"),(self.b_save,"shortcut_speichern"),(self.b_delete,"shortcut_loeschen"),(self.b_refresh,"shortcuts_refresh")):w.setVisible(not covered(key))
    def _matches(self,r,serial):return self.registry is r and self._serial==serial and self.active()
    def clear_scope(self):
        self._serial+=1;self.registry=None;self._busy=False;self._pending=None;self._stale=False;self._apply(None);self.setEnabled(False)
    def bind(self,client,session):
        self.clear_scope()
        if allowed(client,session):self.registry=CashShortcutProfilesClient(client,session);self.setEnabled(True)
        self._controls()
    def _apply(self,row,selected=None):
        self._row=deepcopy(row);self._updating=True
        try:
            profiles=row["data"]["profiles"] if row else {}
            self.combo.blockSignals(True);self.combo.clear();self.combo.addItems(sorted(profiles,key=name_key))
            self._selected=selected if selected in profiles else row["data"]["active"] if row else ""
            self.combo.setCurrentText(self._selected);self.combo.blockSignals(False)
            for i,(key,_) in enumerate(AKTIONEN):self.table.cellWidget(i,1).setKeySequence(QKeySequence.fromString(profiles.get(self._selected,{}).get(key,""),QKeySequence.PortableText))
            self.combo.setToolTip("Aktives Kassenprofil: "+row["data"]["active"] if row else "")
        finally:self._updating=False
        self._controls()
    def _load_profil(self,name):
        if self._updating or name==self._selected:return
        r=self.registry;serial=self._serial
        if not self.can_choose() or (self.dirty() and QMessageBox.question(self,"Shortcuts","Ungespeicherte Änderung verwerfen?")!=QMessageBox.Yes) or not self._matches(r,serial):
            self.combo.blockSignals(True);self.combo.setCurrentText(self._selected);self.combo.blockSignals(False);return
        self._apply(self._row,name)
    def refresh(self):
        if not self.can_refresh():return
        r=self.registry;serial=self._serial
        if self.dirty() and QMessageBox.question(self,"Shortcuts","Ungespeicherte Änderung verwerfen und aktualisieren?")!=QMessageBox.Yes:return
        if not self._matches(r,serial):return
        self._busy=True;self._controls()
        def done(row):
            if self._matches(r,serial):
                self._busy=False;self._stale=False;self._apply(row,self._selected)
        def failed(error):
            if self._matches(r,serial):
                self._busy=False;self._stale=True;self._apply(None);self.app.status.setText(str(error))
        self.app._submit(r.read,done,on_error=failed,foreground=False)
    def _choose(self):
        if self.can_choose():_profil_waehlen(self)
    def _choose_menu(self,menu):
        r=self.registry;serial=self._serial;_profil_menue(menu,self,lambda:self._matches(r,serial) and self.can_choose())
    def _neu(self):
        if not self.can_create():return
        r=self.registry;serial=self._serial
        name,ok=QInputDialog.getText(self,"Neues Profil","Name:")
        if not ok or not self._matches(r,serial) or not self.can_create():return
        name=name.strip();data=deepcopy(self._row["data"])
        try:
            if any(name_key(x)==name_key(name) for x in data["profiles"]):raise ValueError
            data["profiles"][name]=dict(DEFAULT_SHORTCUTS);self._write(data,name)
        except ValueError:QMessageBox.warning(self,"Shortcuts","Ungültiger oder bereits vergebener Profilname.")
    def _speichern(self):
        if not self.speicherbar():return
        if self._pending:return self._submit_pending()
        data=deepcopy(self._row["data"]);data["profiles"][self._selected]=self._values();data["active"]=self._selected
        try:self._write(data,self._selected)
        except ValueError:QMessageBox.warning(self,"Shortcuts","Ungültige oder mehrdeutige Tastenkombination.")
    def _loeschen(self):
        if not self.can_delete():return
        r=self.registry;serial=self._serial;name=self._selected
        if QMessageBox.question(self,"Löschen",f"Profil '{name}' löschen?")!=QMessageBox.Yes:return
        if not self._matches(r,serial) or not self.can_delete() or name!=self._selected:return
        data=deepcopy(self._row["data"]);del data["profiles"][name]
        if data["active"]==name:data["active"]="Standard"
        self._write(data,data["active"])
    def _write(self,data,selected):
        if not self._editable():return
        self._pending=(self._row["revision"],checked_config(data),str(uuid4()),selected);self._submit_pending()
    def _submit_pending(self):
        if not self._ready() or not self._darf_profile() or not self._pending:return
        r=self.registry;serial=self._serial;p=self._pending
        self._busy=True;self._controls()
        def done(row):
            if not self._matches(r,serial) or self._pending is not p:return
            self._busy=False;self._pending=None;self._stale=False;self._apply(row,p[3]);self.app.status.setText("Kassen-Shortcuts zentral gespeichert.")
        def failed(error):
            if not self._matches(r,serial) or self._pending is not p:return
            self._busy=False
            if not getattr(error,"uncertain",False):
                self._pending=None;self._stale=getattr(error,"status",None) in (404,409,412)
            self.app.status.setText(str(error));self._controls()
        self.app._submit(lambda:r.save(*p[:3]),done,on_error=failed,foreground=True)

def ribbon_bindings(panel):
    from ui.ribbon import _default_config
    specs=[dict(s) for s in _default_config()[PAGE]]
    methods={"shortcut_neu":(panel._neu,panel.can_create),"shortcut_speichern":(panel._speichern,panel.speicherbar),"shortcut_loeschen":(panel._loeschen,panel.can_delete),"shortcut_waehlen":(panel._choose,panel.can_choose),"shortcuts_refresh":(panel.refresh,panel.can_refresh)}
    actions={}
    for s in specs:
        m,g=methods[s["key"].removeprefix("kv.")]
        if s["key"]=="kv.shortcuts_refresh":s.pop("hidden",None)
        def call(_checked=False,m=m,g=g):
            if g():return m()
        actions[s["key"]]=call;actions[s["enabled_key"]]=g
    actions["kv.shortcut_waehlen.menue"]=panel._choose_menu
    return PAGE,specs,actions
