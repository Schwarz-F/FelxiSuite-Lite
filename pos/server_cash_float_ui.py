"""Central profile definitions using the original native Kassenverwaltung panel.

No local POS or financial functions are called; a denomination total is only
metadata of the selected configuration, never a cash balance.
"""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog,QMessageBox,QPushButton
from core.cash_float_profiles import DENOMINATIONS,MAX_COUNT,checked_profile,name_key
from pos.verwaltung import ProfilePanel,STUECKELUNG
from services.server_cash_float_profiles import CashFloatProfilesClient,allowed
from ui.kv_ribbon import KV_SEITEN,_profil_menue

PAGE=KV_SEITEN['Wechselgeld-Profile']


class ServerProfilePanel(ProfilePanel):
    def __init__(self,app):
        self.registry=None;self._serial=0;self._busy=False;self._pending=None
        self._rows={};self._selected=None;self._loaded=False;self._stale=False
        super().__init__(app)
        assert tuple(label for label,_ in STUECKELUNG)==tuple(label for label,_ in DENOMINATIONS)
        self.lbl.setToolTip('Summe der Wechselgeld-Vorlage; kein Kassenbestand.')
        self.b_refresh=QPushButton('Aktualisieren');self.b_refresh.clicked.connect(self.refresh)
        self.layout().itemAt(0).layout().insertWidget(len(self._band_eigene_elemente),self.b_refresh)
        self.clear_scope()

    def active(self):
        r=self.registry
        return bool(r and self.app.session is r.session and allowed(r.client,r.session))

    def _may_write(self):
        return bool(self.active() and self.app._shared_write_preview and allowed(self.registry.client,self.registry.session,write=True))

    def _visible_context(self):
        tabs=getattr(self.app,"tabs",None)
        return bool(tabs and tabs.currentIndex()>=0 and tabs.currentIndex()==tabs.indexOf(getattr(self.app,"kassenverwaltung_tab",None)))

    def _ready(self):
        return bool(self._visible_context() and self.active() and self._loaded and not self._busy and not self.app._busy and not self.app._modal_depth)

    def _editable(self):
        return bool(self._ready() and self._may_write() and not self._pending and not self._stale)

    def _current(self):return self._rows.get(self._selected)

    def _counts(self):
        out={}
        for (label,_),value in zip(DENOMINATIONS,self._werte()):
            value=value or '0'
            if not value.isascii() or not value.isdecimal() or len(value)>len(str(MAX_COUNT)) or int(value)>MAX_COUNT:
                raise ValueError(f'Bitte ganze Stueckzahlen von 0 bis {MAX_COUNT} eingeben.')
            if int(value):out[label]=int(value)
        return out

    def dirty(self):return bool(self._current() and self._werte()!=self._geladen)
    def blocking(self):return bool(self._pending or self.dirty())
    def can_create(self):return self._editable() and not self.dirty()
    def can_choose(self):return self._ready() and not self._pending and not self._stale and bool(self._rows)
    def can_delete(self):return bool(self.can_create() and self._current())
    def can_refresh(self):return bool(self._visible_context() and self.active() and not self._busy and not self.app._busy and not self._pending and not self.app._modal_depth)
    def speicherbar(self):
        if self._pending:return bool(self._ready() and self._may_write())
        if not self._editable() or not self.dirty():return False
        try:self._counts();return True
        except ValueError:return False

    def _calc(self,*_):
        if self._updating:return
        if self._current() is None:self.lbl.setText('Summe: —')
        else:
            try:
                counts=self._counts();total=sum(cents*counts.get(label,0) for label,cents in DENOMINATIONS)
                euros,remainder=divmod(total,100)
                self.lbl.setText(f'Summe: {euros:,}'.replace(',','.')+f',{remainder:02d} €')
            except ValueError:self.lbl.setText('Summe: ungültig')
        self._controls()

    def _controls(self):
        if not hasattr(self,'b_refresh'):return
        editable=bool(self._editable() and self._current())
        self._updating=True
        try:
            for i in range(len(STUECKELUNG)):
                item=self.table.item(i,1)
                item.setFlags(item.flags()|Qt.ItemIsEditable if editable else item.flags()&~Qt.ItemIsEditable)
        finally:self._updating=False
        self.combo.setEnabled(self.can_choose());self.b_neu.setEnabled(self.can_create())
        self.b_speichern.setEnabled(self.speicherbar());self.b_speichern.setText('Erneut übertragen' if self._pending else 'Speichern')
        self.b_loeschen.setEnabled(self.can_delete());self.b_refresh.setEnabled(self.can_refresh())
        self.sync_native_actions();self.zustand_geaendert.emit()

    def sync_native_actions(self):
        if not hasattr(self,'b_refresh'):return
        covered=lambda key:self.app.server_ribbon_covers(PAGE,'kv.'+key)
        for w in self._band_eigene_elemente[:2]:w.setVisible(not covered('profil_waehlen'))
        self.b_neu.setVisible(not covered('profil_neu'));self.b_speichern.setVisible(not covered('profil_speichern'))
        self.b_loeschen.setVisible(not covered('profil_loeschen'))
        # Original refresh command is also the explicit recovery/discard path
        # if a customized ribbon omits it.
        self.b_refresh.setVisible(not covered('profil_refresh'))

    def clear_scope(self):
        self._serial+=1;self.registry=None;self._busy=False;self._pending=None;self._stale=False
        self._loaded=False;self._rows={};self._apply_rows([],None);self.setEnabled(False)

    def bind(self,client,session):
        self.clear_scope()
        if allowed(client,session):self.registry=CashFloatProfilesClient(client,session);self.setEnabled(True)
        self._controls()

    def _matches(self,r,serial):return self.registry is r and self._serial==serial and self.active()

    def _apply_rows(self,rows,selected):
        self._rows={r['id']:deepcopy(r) for r in rows if r['data']['status']=='active'}
        self.combo.blockSignals(True)
        try:
            self.combo.clear()
            for r in sorted(self._rows.values(),key=lambda r:name_key(r['data']['name'])):
                self.combo.addItem(r['data']['name'],r['id'])
            index=self.combo.findData(selected) if selected else -1
            self.combo.setCurrentIndex(index if index>=0 else (0 if self.combo.count() else -1))
            self._selected=self.combo.currentData()
        finally:self.combo.blockSignals(False)
        self._render_current()

    def _render_current(self):
        row=self._current();counts=row['data']['counts'] if row else {}
        self._updating=True
        try:
            for i,(label,_) in enumerate(STUECKELUNG):self.table.item(i,1).setText(str(counts.get(label,0)))
            self._geladen=self._werte()
        finally:self._updating=False
        self._calc()

    def _load(self,name):
        if self._updating:return
        target=self.combo.currentData()
        if target==self._selected:return
        r=self.registry;serial=self._serial
        if not self.can_choose() or (self.dirty() and QMessageBox.question(self,'Wechselgeld','Ungespeicherte Änderung verwerfen?')!=QMessageBox.Yes) or not self._matches(r,serial) or not self.can_choose():
            self.combo.blockSignals(True);self.combo.setCurrentIndex(self.combo.findData(self._selected));self.combo.blockSignals(False);return
        self._selected=target;self._stale=False;self._render_current()

    def refresh(self):
        if not self.can_refresh():return
        r=self.registry;serial=self._serial;selected=self._selected
        if self.dirty() and QMessageBox.question(self,'Wechselgeld','Ungespeicherte Änderung verwerfen und Profile neu abrufen?')!=QMessageBox.Yes:return
        if not self._matches(r,serial) or not self.can_refresh():return
        self._busy=True;self._loaded=False;self._controls()
        self.app.status.setText('Wechselgeld-Profile werden geladen …')
        def done(rows):
            if not self._matches(r,serial):return
            self._busy=False;self._loaded=True;self._stale=False;self._apply_rows(rows,selected)
            self.app.status.setText(f'{len(rows)} zentrale Wechselgeld-Profile (nur Vorlagen)')
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False;self._loaded=False;self._stale=True;self._apply_rows([],None)
            self.app.status.setText(str(error))
        self.app._submit(r.list,done,on_error=failed,foreground=False)

    def _choose(self):
        if not self.can_choose():return
        r=self.registry;serial=self._serial
        options={self.combo.itemText(i):self.combo.itemData(i) for i in range(self.combo.count())}
        name,ok=QInputDialog.getItem(self,'Profil wählen','Profil:',list(options),max(0,self.combo.currentIndex()),False)
        if ok and self._matches(r,serial) and self.can_choose() and name in options:
            index=self.combo.findData(options[name])
            if index>=0 and self.combo.itemText(index)==name:self.combo.setCurrentIndex(index)

    def _choose_menu(self,menu):
        r=self.registry;serial=self._serial
        _profil_menue(menu,self,lambda:self._matches(r,serial) and self.can_choose())

    def _neu(self):
        if not self.can_create():return
        r=self.registry;serial=self._serial
        name,ok=QInputDialog.getText(self,'Neues Profil','Name:')
        if not ok or not self._matches(r,serial) or not self.can_create():return
        data={'name':name.strip(),'currency':'EUR','status':'active','counts':{}}
        try:
            checked_profile(data)
            if any(name_key(x['data']['name'])==name_key(data['name']) for x in self._rows.values()):raise ValueError
        except ValueError:return QMessageBox.warning(self,'Neues Profil','Ungültiger oder bereits vergebener Profilname.')
        self._write(str(uuid4()),0,data)

    def _speichern(self):
        if not self.speicherbar():return
        if self._pending:return self._submit_pending()
        row=self._current();self._write(row['id'],row['revision'],{**row['data'],'counts':self._counts()})

    def _loeschen(self):
        if not self.can_delete():return
        row=deepcopy(self._current());r=self.registry;serial=self._serial
        if QMessageBox.question(self,'Löschen',f"Profil '{row['data']['name']}' löschen (archivieren)?")!=QMessageBox.Yes:return
        if not self._matches(r,serial) or not self.can_delete() or self._current()!=row:return
        self._write(row['id'],row['revision'],{**row['data'],'status':'archived'})

    def _write(self,ident,revision,data):
        if not self._editable() or self._pending:return
        self._pending=(ident,revision,checked_profile(data),str(uuid4()));self._submit_pending()

    def _submit_pending(self):
        if not self._ready() or not self._may_write() or self._pending is None:return
        r=self.registry;serial=self._serial;pending=self._pending
        self._busy=True;self._controls();self.app.status.setText('Profil wird zentral gespeichert …')
        def done(row):
            if not self._matches(r,serial) or self._pending is not pending:return
            self._pending=None;self._busy=False;self._stale=False
            rows={**self._rows,row['id']:row};self._apply_rows(rows.values(),row['id'])
            self.app.status.setText('Wechselgeld-Profil archiviert.' if row['data']['status']=='archived' else 'Wechselgeld-Profil gespeichert.')
        def failed(error):
            if not self._matches(r,serial) or self._pending is not pending:return
            self._busy=False
            if getattr(error,'uncertain',False):
                self.app.status.setText('Speicherung nicht bestätigt. Nur dieselbe Änderung kann erneut übertragen werden.')
            else:
                self._pending=None;self._stale=getattr(error,'status',None) in (404,409,412)
                self.app.status.setText(str(error)+(' Bitte aktualisieren.' if self._stale else ''))
            self._controls()
        self.app._submit(lambda:r.save(*pending),done,on_error=failed,foreground=True)


def ribbon_bindings(panel):
    """Use exactly the existing compact native registry, including chooser menu."""
    from ui.ribbon import _default_config
    specs=[dict(spec) for spec in _default_config()[PAGE]]
    methods={'profil_neu':(panel._neu,panel.can_create),'profil_speichern':(panel._speichern,panel.speicherbar),
             'profil_loeschen':(panel._loeschen,panel.can_delete),'profil_waehlen':(panel._choose,panel.can_choose),
             'profil_refresh':(panel.refresh,panel.can_refresh)}
    actions={}
    for spec in specs:
        method,guard=methods[spec['key'].removeprefix('kv.')]
        # Refresh is needed to discard revision-stale edits; original action.
        if spec['key']=='kv.profil_refresh':spec.pop('hidden',None)
        def invoke(_checked=False,m=method,g=guard):
            if g():return m()
        actions[spec['key']]=invoke;actions[spec['enabled_key']]=guard
    actions['kv.profil_waehlen.menue']=panel._choose_menu
    return PAGE,specs,actions
