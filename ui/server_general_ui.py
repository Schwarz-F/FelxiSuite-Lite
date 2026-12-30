"""ServerWorkspace's original Allgemein panel callbacks (presentation only)."""
from application.server_general_preferences import MODULES


def server_general_available_modules(self):
    s=self.session
    if s is None or s.expired:return set()
    result=set()
    if 'order-drafts' in self._shared_tickets:result.add('rechnungen')
    if set(self._shared_tickets)&{'products','suppliers','inventory'}:result.add('warenwirtschaft')
    kv=getattr(self,'kassenverwaltung_tab',None)
    kasse=getattr(self,'kasse_tab',None)
    if (kv is not None and (kv.profile_panel.active() or kv._server_shortcuts.active())) or (kasse is not None and kasse.active()):result.add('kasse')
    personal=getattr(self,'personal_tab',None)
    if personal is not None and personal._personal_binding.active():result.add('personal')
    if self.mail_history_panel.active():result.add('kommunikation')
    if self.dokumente_tab._active():result.add('dokumentvorlagen')
    return result


def server_general_module_visible(self,title):
    if title=='Dokumente':
        return self.server_order_view_split() and server_general_module_visible(self,'Aufträge')
    if title=='Finanzen':
        return self.server_order_view_split() and server_general_module_visible(self,'Aufträge')
    if title in ('Kasse','Kassenverwaltung'):
        p=getattr(self,'_general_preferences',None)
        kv=getattr(self,'kassenverwaltung_tab',None)
        panel=getattr(self,'kasse_tab',None) if title=='Kasse' else getattr(kv,'profile_panel',None)
        active=bool(panel and panel.active()) or bool(title=='Kassenverwaltung' and kv and kv._server_shortcuts.active())
        return bool(p is not None and p.bound_to(self.session) and active and p.load().get('kasse',True))
    key=next((k for k,t in MODULES.items() if t==title),None)
    if key is None:return True
    p=getattr(self,'_general_preferences',None)
    if p is None or not p.bound_to(self.session):return False
    return key in self.server_general_available_modules() and p.load().get(key,True)


def server_general_apply_visibility(self):
    p=getattr(self,'_general_preferences',None)
    if p is None or not p.bound_to(self.session):return False
    for key,title in MODULES.items():
        i=next((i for i in range(self.tabs.count()) if self.tabs.tabText(i)==title),-1)
        if i>=0:self.tabs.setTabVisible(i,self.server_general_module_visible(title))
    kasse=getattr(self,'kasse_tab',None)
    if kasse is not None:self.tabs.setTabVisible(self.tabs.indexOf(kasse),self.server_general_module_visible('Kasse'))
    self.server_apply_order_views()
    if not self._shared_binding:
        self.tastatur_manager.apply();self.tastatur.refresh()
        self.tabs.zustand_aktualisieren()
    return True


def server_general_reset_view(self):
    p=getattr(self,'_general_preferences',None)
    if p is None or not p.bound_to(self.session) or not self._shared_navigation_allowed():return False
    from ui.sizing import fit_to_screen
    glass=getattr(self,'fensterglas',None)
    if not self.isMaximized() and not self.isFullScreen() and not (glass and glass.arbeitsflaeche_aktiv()):
        fit_to_screen(self,1080,690,min_w=650,min_h=430)
    previous=self._shared_binding;self._shared_binding=True
    try:
        shell=self.tabs
        for i,page in enumerate(shell._pages):
            sub=page.get('sub')
            if not sub:continue
            target=next((idx for idx,it in enumerate(sub['items']) if it.get('allowed',True)),None)
            if target is None:continue
            item=sub['items'][target];sub['current']=target
            if shell.currentIndex()==i:shell._show_subpage(page,item['widget'],item['title'])
            else:sub['stack'].setCurrentWidget(item['widget'])
    finally:self._shared_binding=previous
    self.status.setText('Arbeitsplatzdarstellung zurückgesetzt.')
    return True
