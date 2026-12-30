"""Transfer the existing authenticated native workspace between original shells.

No local settings/profile source. Original controller widgets and all native
subpage/scroll widgets remain the very same instances across a switch.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu,QWidget
from shiboken6 import isValid
from ui.workspace_shell import create_workspace_shell


def _wire(win,shell):
    shell.act_profil.setEnabled(False);shell.act_passwort.setEnabled(False)
    shell.ticket_bell.server_notifications(None)
    shell.menu_tickets.menuAction().setVisible(False);shell.menu_tickets.setEnabled(False)
    shell.act_support_ticket.setEnabled(False)
    shell.act_einstellungen.setEnabled(any(p['title']=='Einstellungen' and p.get('visible',True) for p in shell._pages))
    shell.logout_requested.connect(lambda:win._clear('Abgemeldet.'),Qt.QueuedConnection)
    shell.sperren_requested.connect(lambda:win._clear('Gesperrt. Erneut anmelden.'),Qt.QueuedConnection)
    shell.company_pick.currentIndexChanged.connect(win._shared_company_changed)
    shell.global_search.connect(win._shared_search)
    shell.before_tab_change=win._shared_before_tab
    shell.before_subpage_target=win._shared_before_subpage
    shell.currentChanged.connect(win._shared_main_changed)
    shell.subpage_changed.connect(win._shared_sub_changed)
    shell.band_visible_changed.connect(win._sync_shared_native_commands)


def _mute(shell):
    # Old queued toolbar/menu events must not run after the replacement.
    for menu in shell.findChildren(QMenu):menu.hide()
    clear=getattr(shell,'clear_scoped_commands',None)
    if callable(clear):clear()
    for signal in (shell.currentChanged,shell.subpage_changed,shell.band_visible_changed,shell.logout_requested,
                   shell.sperren_requested,shell.company_pick.currentIndexChanged,shell.global_search):
        try:signal.disconnect()
        except RuntimeError:pass
    shell.hide();shell.setEnabled(False)


def server_switch_shell(win,mode):
    p=getattr(win,'_general_preferences',None)
    if mode not in ('sidebar','ribbon') or p is None or not p.bound_to(win.session) or not win._shared_navigation_allowed():return False
    if mode==win._ansicht_modus:return True
    old=win.tabs;old_mode=win._ansicht_modus
    if old is None:return False
    snapshots=[]
    for page in old._pages:
        sub=page.get('sub')
        controller=page.get('orig') if page.get('orig') is not None else page.get('widget')
        widgets=[page.get('widget'),controller]+([it.get('widget') for it in sub['items']] if sub else [])
        if any(not isinstance(widget,QWidget) or not isValid(widget) for widget in widgets):
            win.status.setText('Ansicht enthält ein nicht mehr gültiges Fensterobjekt.');return False
        snapshots.append((page,tuple(sub['items']) if sub else (),sub['current'] if sub else -1))
    current=old.currentIndex();current_title=old.tabText(current)
    previous=win._shared_binding;win._shared_binding=True
    glass=win.fensterglas;was_full=bool(glass and glass.arbeitsflaeche_aktiv())
    new=None;attached=False;swapped=False
    updates=win.updatesEnabled()
    if updates:win.setUpdatesEnabled(False)
    try:
        options=win._ribbon_preferences.load()
        new=create_workspace_shell(mode,presentation_preferences=(options['ribbon_automatik'],options['ribbon_darstellung']),persist_presentation=False)
        # Remain a hidden child of precisely the same native top-level
        # window before adopting any live Qt page. Cross-HWND reparenting
        # of a native preview/widget can otherwise crash on Windows.
        new.setParent(old.parentWidget());new.hide()
        # No local ticket/profile lookup can be triggered while reparenting.
        new.ticket_bell.server_notifications(None)
        if glass is not None:glass.deactivate()
        old.hide()
        for page,items,index in snapshots:
            controller=page.get('orig') if page.get('orig') is not None else page['widget']
            if not items:old.stack.removeWidget(controller)
            i=new.addTab(controller,page['title'])
            if page.get('label')!=page['title']:new.setTabLabel(i,page.get('label') or page['title'])
            if items:
                for it in items:page['sub']['stack'].removeWidget(it['widget'])
                new.defineSubPages(i,[(it['widget'],it['title']) for it in items],start=index)
                new.set_subpage_availability(page['title'],[it['title'] for it in items if it.get('allowed',True)])
            new.setTabVisible(i,page.get('visible',True))
        with_signals=new.company_pick.blockSignals(True)
        try:
            for i in range(old.company_pick.count()):new.company_pick.addItem(old.company_pick.itemText(i),old.company_pick.itemData(i))
            new.company_pick.setCurrentIndex(old.company_pick.currentIndex())
        finally:new.company_pick.blockSignals(with_signals)
        new.set_user(win.session.user.get('display_name') or win.session.user.get('username') or '', 'Server')
        new.search_edit.setText(old.search_edit.text())
        win._workspace_layout.removeWidget(old);win._workspace_layout.insertWidget(0,new,1);attached=True
        win.tabs=new;swapped=True
        _wire(win,new)
        win._apply_ribbon_config()
        target=next((i for i,page in enumerate(new._pages) if page['title']==current_title and page.get('visible',True)),None)
        if target is None:target=next((i for i,page in enumerate(new._pages) if page.get('visible',True)),None)
        if target is not None:new.setCurrentIndex(target)
        win._ansicht_modus=mode
        bell=getattr(win,'_travel_clarification_bell',None)
        if bell is not None:bell.bind(new.ticket_bell)
        new.show()
        win.tastatur_manager.apply();win.tastatur.refresh()
        win._apply_scoped_glass()
        if was_full and glass is not None and glass.arbeitsflaeche_verfuegbar():glass.arbeitsflaeche_umschalten()
        _mute(old);old.deleteLater()
        return True
    except (RuntimeError,ValueError,TypeError,AttributeError) as exc:
        # A partial transfer must not strand controllers or delete their
        # native widgets. Reparent each original item into its previous stack.
        win._ansicht_modus=old_mode
        if glass is not None:glass.deactivate()
        if swapped:win.tabs=old
        bell=getattr(win,'_travel_clarification_bell',None)
        if bell is not None:bell.bind(old.ticket_bell)
        if attached:win._workspace_layout.removeWidget(new);win._workspace_layout.insertWidget(0,old,1)
        for i,(page,items,index) in enumerate(snapshots):
            if items:
                sub=page['sub']
                for j,it in enumerate(items):sub['stack'].insertWidget(j,it['widget'])
                sub['current']=index;sub['stack'].setCurrentIndex(index)
            if old.stack.indexOf(page['widget'])!=i:
                old.stack.removeWidget(page['widget']);old.stack.insertWidget(i,page['widget'])
        old._current=current;old.stack.setCurrentIndex(current);old.show()
        if new is not None:_mute(new);new.deleteLater()
        if glass is not None:win._apply_scoped_glass()
        if was_full and glass is not None and glass.arbeitsflaeche_verfuegbar():glass.arbeitsflaeche_umschalten()
        win.status.setText(f"Ansicht konnte nicht gewechselt werden ({type(exc).__name__}): {exc}")
        return False
    finally:
        win._shared_binding=previous
        if updates:win.setUpdatesEnabled(True)


def server_toggle_shell(win):
    p=getattr(win,'_general_preferences',None)
    if p is None or not p.bound_to(win.session) or not win._shared_navigation_allowed():return False
    previous=p.mode;mode='sidebar' if win._ansicht_modus=='ribbon' else 'ribbon'
    try:p.save({},mode=mode)
    except (ValueError,RuntimeError,PermissionError) as exc:
        win.status.setText(str(exc));return False
    if not win.server_switch_shell(mode):
        try:p.save({},mode=previous)
        except (ValueError,RuntimeError,PermissionError):pass
        return False
    win.allgemein.refresh_preferences()
    return True
