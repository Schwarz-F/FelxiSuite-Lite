"""Server-only shared status in the original notification bell. No local profile access."""
from time import monotonic
from copy import deepcopy
from PySide6.QtCore import Qt
from services.server_travel_clarifications import SharedTravelClarifications,allowed


POLL_SECONDS=60
MANUAL_SECONDS=5


class SharedClarificationBell:
    def __init__(self,win):
        self.win=win;self.session=win.session;self.generation=win._generation
        self.service=SharedTravelClarifications(win.client,self.session)
        self.bell=None;self.result=None;self.dismissed=set();self.job=None
        self.last_attempt=None;self.failed=False;self.dirty=False;self.stopped=False
        self._menu_signature=None
    def active(self):
        w=self.win
        return (not self.stopped and w.session is self.session and w._generation==self.generation
            and getattr(w,'_travel_clarification_bell',None) is self and allowed(w.client,self.session,shared=True))
    def bind(self,bell):
        if self.bell is not None and self.bell is not bell:self.bell.server_notifications(None)
        self.bell=bell;self._menu_signature=None
        bell.server_notifications(self if self.active() else None);self.render()
    def stop(self):
        self.stopped=True;self.result=None;self.dismissed.clear();self.job=None
        if self.bell is not None:self.bell.server_notifications(None)
        self.bell=None
    @staticmethod
    def key(row):
        return row['id'],row['revision'],row['current_plan_revision']
    def visible(self):
        if not self.active() or self.result is None:return []
        return [r for r in self.result['items'] if self.key(r) not in self.dismissed]
    def render(self,*,force=False):
        if not self.bell or not self.active():return
        bell=self.bell;panel=bell.antwortbereich;rows=self.visible()
        n=len(rows);more=bool(self.result and self.result['truncated'])
        text=('99+' if n>99 else str(n)) if n else ('…' if more else '')
        tooltip=('Firmeninterne Reiseklärungen nicht verfügbar' if self.failed else
            'Firmeninterne Reiseklärungen werden geladen' if self.result is None else
            f'Firmeninterne Reiseklärungen: {n} sichtbare offene Hinweise'+(' (Liste begrenzt)' if more else ''))
        bell.setText(text);bell.setToolTip(tooltip);bell.setAccessibleName(tooltip)
        if not panel.isVisible() and not force:return
        signature=(tuple(self.key(row) for row in rows),self.failed,self.result is not None,more,self.job is not None)
        if signature==self._menu_signature and not force:return
        self._menu_signature=signature
        panel.clear();panel.hinweis('');panel.modus_anzeigen(False,mit_reisen=True)
        panel.addHeading('Firmeninterne Reiseklärungen')
        for row in rows:
            key=self.key(row)
            stale=row['plan_revision']!=row['current_plan_revision']
            label=('Offen – älterer Planstand '+str(row['plan_revision'])+' / aktuell '+str(row['current_plan_revision'])
                   if stale else 'Offen · Planrevision '+str(row['plan_revision']))
            # No person, mailbox, message, target or private source metadata.
            view,dismiss=panel.addReise({'nummer':'Reiseplanung '+row['plan_id'],'art':label},shared=True)
            view.triggered.connect(lambda _checked=False,k=key,b=bell:self.open(k,b))
            dismiss.triggered.connect(lambda _checked=False,k=key,b=bell:self.dismiss(k,b))
        if self.failed:panel.addAction('Klärungen konnten nicht geladen werden.').setEnabled(False)
        elif self.result is None:panel.addAction('Klärungen werden geladen …').setEnabled(False)
        elif not rows and not more:panel.addAction('Keine sichtbaren offenen Klärungshinweise.').setEnabled(False)
        if more:panel.addAction('Anzeige auf 100 offene Klärungen begrenzt.').setEnabled(False)
        panel.addSeparator();refresh=panel.addAction('Aktualisieren')
        refresh.setEnabled(self.job is None)
        refresh.triggered.connect(lambda _checked=False:self.poll(manual=True))
    def toggle(self,bell):
        if not self.active() or bell is not self.bell:return
        panel=bell.antwortbereich
        if panel.isVisible():panel.hide();return
        if not panel.vorbereiten():
            self.win.status.setText('Fenster verbreitern, um Benachrichtigungen zu öffnen.');return
        self.poll(manual=True)
        self.render(force=True);panel.show();panel.setFocus(Qt.OtherFocusReason)
    def poll(self,*,manual=False,changed=False):
        if not self.active():return
        w=self.win
        if changed:self.dirty=True
        if w._busy or w._modal_depth or self.job is not None:return
        now=monotonic()
        if not self.dirty and self.last_attempt is not None and now-self.last_attempt<(MANUAL_SECONDS if manual else POLL_SECONDS):return
        self.last_attempt=now;self.dirty=False
        def done(result):
            if not self.active():return
            self.job=None;self.failed=False;self.result=deepcopy(result)
            # Do not let dismissal of an older event hide a reopened case or a
            # changed planning revision. Keep keys only for current bounded snapshot.
            self.dismissed.intersection_update(self.key(row) for row in result['items'])
            self.render()
        def failed(error):
            if not self.active():return
            self.job=None;self.result=None;self.failed=True;self.render()
        self.job=w._submit(self.service.pending,done,foreground=False,on_error=failed)
        self.render()
    def dismiss(self,key,bell):
        if not self.active() or bell is not self.bell or not any(self.key(r)==key for r in self.visible()):return
        self.dismissed.add(key);self.render()
        bell.antwortbereich.hinweis('Hinweis ausgeblendet. Die Firmenklärung bleibt unverändert offen.')
    def open(self,key,bell):
        if not self.active() or bell is not self.bell:return
        row=next((r for r in self.visible() if self.key(r)==key),None);w=self.win
        if not row or not w._shared_navigation_allowed() or not w.server_general_module_visible('Aufträge'):return
        plan=row['plan_id'];rev=row['current_plan_revision']
        def select():
            if not self.active() or not w._select_server_order_record(plan,rev):
                if self.active():w.status.setText('Planstand geändert oder nicht in aktueller Liste. Bitte erneut prüfen.');self.poll(changed=True)
                return
            # Explicitly open the existing shared-only plan dialog; resolving
            # requires its separate status confirmation, never this click.
            from ui.server_travel_clarification_view import open_shared
            open_shared(w)
        bell.antwortbereich.hide()
        target=w.server_order_documents_page()
        if w._resource=='order-drafts':
            w.tabs.setCurrentWidget(target)
            if w._busy:return
            w._load_rows(after=select);return
        w._search_navigation_after=('order-drafts',select)
        try:w.tabs.setCurrentWidget(target)
        finally:w._search_navigation_after=None


def changed(win):
    controller=getattr(win,'_travel_clarification_bell',None)
    if controller is not None:controller.poll(changed=True)
