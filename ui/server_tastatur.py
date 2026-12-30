"""Scoped keyboard dispatcher for the native ServerWorkspace.

Only known controller methods and registered server ribbon callbacks are
reachable. A binding cannot mint authority or invoke an obsolete local slot.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence,QShortcut
from PySide6.QtWidgets import QApplication,QDialog,QKeySequenceEdit
from application.server_shortcut_preferences import SUPPORTED,NAV
from ui.tastatur import (_aktiver_titel,_tab_springen,_tab_relativ,_fokus_suche,
                         ShortcutOverlay,seite_fuer)


_COMMANDS={
    'auftraege.neue_bestellung':('order-drafts','write','order.neu_aktiv'),
    'auftraege.neues_dokument':('order-drafts','write','order.followup_aktiv'),
    'auftraege.drucken':('order-drafts','read','order.archive_output_aktiv'),
    'auftraege.pdf_export':('order-drafts','read','order.archive_output_aktiv'),
    'auftraege.email':('order-drafts','read','order.archive_mail_aktiv'),
    'kunden.neu':('customers','write','kunden.neu_aktiv'),
    'kunden.speichern':('customers','write','_customer_save'),
    'artikel.neu':('products','write','products.neu_aktiv'),
    'artikel.speichern':('products','write','products.save_aktiv'),
}


class ServerTastaturManager:
    def __init__(self,app,preferences):
        self.app=app;self.preferences=preferences;self._shortcuts=[]
        self._scope_token=None;self._overlay=None

    def _release(self):
        self._scope_token=None
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False);shortcut.activated.disconnect();shortcut.setParent(None);shortcut.deleteLater()
        self._shortcuts.clear()

    def clear(self):
        self._release()
        overlay=self._overlay
        self._overlay=None
        if overlay is not None:
            overlay.close();overlay.setParent(None);overlay.deleteLater()

    def available(self,key):
        app=self.app;s=app.session
        if key not in SUPPORTED or not self.preferences.active or s is None or s is not self.preferences._session or s.expired or app.tabs is None:return False
        if key.startswith('tab.') and key.split('.')[-1].isdigit():
            return int(key.split('.')[-1])<=sum(p.get('visible',True) for p in app.tabs._pages)
        if key=='suche':return any(s.allowed(kind,'read') for kind in ('customers','products','order-drafts'))
        if key in NAV:return True
        kind,permission,_=_COMMANDS[key]
        visibility=getattr(app,'server_general_module_visible',None)
        if callable(visibility) and not visibility(seite_fuer(key)):return False
        if kind not in app._shared_tickets or not s.allowed(kind,permission):return False
        actions=app._server_ribbon_actions
        if key=='kunden.speichern':return not app._shared_sources[kind].read_only
        if key not in actions:return False
        if permission=='write' and app._shared_sources[kind].read_only:return False
        if key=='kunden.neu':return 'customer_auto_number' in app.client.features
        if key=='auftraege.neue_bestellung':return {'customers','products','order-drafts'}<=set(app._shared_tickets) and s.allowed('customers','read') and s.allowed('products','read')
        if key=='auftraege.neues_dokument':return app.client.followup_allowed(s,write=True) or app.client.standalone_invoice_allowed(s,write=True)
        if key in ('auftraege.drucken','auftraege.pdf_export'):return app._shared_archive_output_available()
        if key=='auftraege.email':return app._shared_archive_mail_available()
        return True

    def apply(self):
        self._release()
        if not self.preferences.active:return
        self._scope_token=self.preferences.scope_token
        token=self._scope_token
        mapping={}
        for key,seq in self.preferences.load().items():
            if seq and self.available(key):mapping.setdefault(seq,[]).append(key)
        for seq,keys in mapping.items():
            shortcut=QShortcut(QKeySequence(seq),self.app)
            shortcut.setContext(Qt.WindowShortcut);shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda token=token,keys=tuple(keys):self._fire(token,keys))
            self._shortcuts.append(shortcut)

    def _fire(self,token,keys):
        app=self.app;s=app.session
        if (token is None or token is not self._scope_token or token is not self.preferences.scope_token
                or not self.preferences.active or s is None or s is not self.preferences._session or s.expired or app._login_view or app._closing):return False
        focus=QApplication.focusWidget()
        while focus is not None and focus is not app:
            if isinstance(focus,QKeySequenceEdit):return False
            focus=focus.parentWidget()
        for key in keys:
            if not self.available(key):continue
            if key=='app.logout':app.tabs.logout_requested.emit();return True
            if app._busy or app._modal_depth or app._pending_write is not None:return False
            if key in NAV:
                if key=='suche':_fokus_suche(app)
                elif key=='ansicht.wechseln':return app.server_toggle_shell()
                elif key=='einstellungen':
                    if not app._shared_navigation_allowed():return False
                    i=next((i for i in range(app.tabs.count()) if app.tabs.tabText(i)=='Einstellungen'),-1)
                    if i>=0:app.tabs.setCurrentIndex(i)
                elif key=='hilfe.uebersicht':self._overlay=ShortcutOverlay.toggle(app,preference_provider=self.preferences)
                elif key=='seite.aktualisieren':
                    if app._resource in app._shared_tickets and s.allowed(app._resource,'read'):
                        if app._resource=='inventory-journal':app.request_inventory_journal_refresh()
                        else:app._shared_refresh()
                    else:
                        title=_aktiver_titel(app.tabs)
                        if title=='Dokumente & Vorlagen' and app.dokumente_tab._active():app.dokumente_tab.refresh()
                        elif title=='Administration' and app.administration_panel.can_refresh():app.administration_panel.refresh()
                        elif title=='Kommunikation' and app.mail_history_panel.active():app.mail_history_panel.activate()
                        else:return False
                else:
                    if not app._shared_navigation_allowed():return False
                    if key.split('.')[-1].isdigit():_tab_springen(app,int(key.split('.')[-1]))
                    else:_tab_relativ(app,-1 if key.endswith('vorheriger') else 1)
                return True
            title=_aktiver_titel(app.tabs)
            if not (seite_fuer(key)==title or (seite_fuer(key)=='Aufträge' and title in ('Dokumente','Finanzen'))):continue
            kind,_,guard=_COMMANDS[key]
            # Never switch hidden editors in order to execute a write shortcut.
            if app._resource!=kind:continue
            if guard=='_customer_save':
                if app._shared_can_save_resource('customers'):
                    app._shared_page.save_kunde();return True
            else:
                check=app._server_ribbon_actions.get(guard)
                action=app._server_ribbon_actions.get(key)
                if callable(check) and check() and callable(action):action();return True
        return False
