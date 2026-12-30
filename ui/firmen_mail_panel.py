"""Mailkonten im ausgewählten Firmenprofil; keine implizite Kontenfreigabe."""
from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QTreeWidget,QTreeWidgetItem,
    QHeaderView,QComboBox,QLabel,QMessageBox,QFrame)
from services import aerion_mail as mail
from services import aerion_local as local
from ui.aerion_composer import run_job
from ui.aerion_layout import mail_icon_button

class FirmenMailPanel(QFrame):
    def __init__(self,app,parent=None):
        super().__init__(parent);self.setFrameShape(QFrame.NoFrame);self.app=app;self.company="";self.ctx=None;self._generation=0;self._busy=False;self._dialog=None
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(6)
        row=QHBoxLayout();row.addWidget(QLabel("E-Mail-Konten"));row.addStretch()
        self.add=mail_icon_button("plus","Mailkonto hinzufügen",self,lambda *_:self._edit())
        self.edit=mail_icon_button("edit","Mailkonto bearbeiten",self,lambda *_:self._edit(self._selected()))
        self.test=mail_icon_button("refresh","Verbindung testen",self,self._test)
        self.remove=mail_icon_button("trash","Mailkonto entfernen",self,self._remove)
        for b in (self.add,self.edit,self.test,self.remove):row.addWidget(b)
        outer.addLayout(row)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(["Konto","E-Mail-Adresse","Anmeldung"])
        self.tree.setRootIsDecorated(False);self.tree.header().setSectionResizeMode(0,QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1,QHeaderView.Stretch);self.tree.header().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda *_:self._buttons())
        self.tree.itemDoubleClicked.connect(lambda *_:self._edit(self._selected()))
        outer.addWidget(self.tree,1)
        box=QFrame();form=QFormLayout(box);form.setContentsMargins(0,6,0,0)
        self.route=QComboBox()
        for label,key in (("Outlook / bisheriger Mailclient","outlook"),("Aerion in Sortware","aerion"),("Outlook bevorzugt, Aerion als Fallback","outlook_aerion")):self.route.addItem(label,key)
        self.receive=QComboBox();self.receive.setToolTip("Zentrales Antwortkonto für Reiseangebote und fachliche Rückmeldungen; keine zweite IMAP-Anmeldung.")
        self.sender=QComboBox();self.save_route=mail_icon_button("save","Standard-Mailweg speichern",self,self._save_route)
        form.addRow("Beleg-E-Mail:",self.route)
        sr=QHBoxLayout();sr.addWidget(self.sender,1);sr.addWidget(self.save_route)
        form.addRow("Standard-Absender:",sr)
        form.addRow("Reise-Antwortkonto:",self.receive)
        self.receive.activated.connect(self._save_receive)
        self.route.activated.connect(self._save_route)
        self.sender.activated.connect(self._save_route)
        outer.addWidget(box)
        self.status=QLabel("");self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);outer.addWidget(self.status)
        self._buttons()

    def set_company(self,company):
        name=str(company or "")
        scope=mail.scope_for_company(self.app,name)
        if scope!=self.ctx:
            self._generation+=1;self._busy=False
        if scope==self.ctx and name==self.company:
            self._buttons();return
        self.company=name;self.ctx=scope;self.refresh()

    def invalidate(self):
        self._generation+=1;self._busy=False;self.ctx=None
        if self._dialog is not None:self._dialog.reject()
        self.tree.clear();self.sender.clear();self.receive.clear();self.status.clear();self._buttons()

    def _can(self):
        if self._busy or self.ctx is None:return False
        try:mail.guard_company(self.app,self.ctx,"akt_mail_konten");return True
        except mail.MailError:return False

    def _selected(self):
        row=self.tree.currentItem()
        return mail.get_account(self.ctx,row.data(0,Qt.UserRole)) if row and self.ctx else None

    def _buttons(self):
        allowed=self._can()
        self.add.setEnabled(allowed)
        for b in (self.edit,self.test,self.remove):b.setEnabled(allowed and self._selected() is not None)
        self.route.setEnabled(allowed);self.sender.setEnabled(allowed);self.receive.setEnabled(allowed);self.save_route.setEnabled(allowed)
        self.tree.setEnabled(allowed)

    def refresh(self):
        self.tree.blockSignals(True);self.tree.clear();self.sender.clear();self.receive.clear();self.receive.addItem("Nicht eingerichtet",None)
        if not self.ctx or not mail.darf(self.app,"akt_mail_konten"):
            self.status.setText("Firmenprofil zuerst speichern." if not self.company else "Mailkonten für diese Sitzung nicht freigegeben.")
        else:
            for a in mail.accounts(self.ctx):
                auth="OAuth2" if a["auth"]=="oauth2" else "Passwort / App-Passwort"
                item=QTreeWidgetItem([a["name"] or a["address"],a["address"],auth]);item.setData(0,Qt.UserRole,a["id"]);self.tree.addTopLevelItem(item)
                self.sender.addItem(a["address"],a["id"])
                self.receive.addItem(a["address"],a["id"])
            backend,ident=mail.preference(self.ctx);self.route.setCurrentIndex(max(0,self.route.findData(backend)));self.sender.setCurrentIndex(max(0,self.sender.findData(ident)))
            self.receive.setCurrentIndex(max(0,self.receive.findData(mail.receive_preference(self.ctx))))
            self.status.setText("" if self.tree.topLevelItemCount() else "Noch kein Konto für dieses Firmenprofil eingerichtet.")
        self.tree.blockSignals(False);self._buttons()

    def _run(self,work,done,label):
        if not self._can():return
        ctx=self.ctx;generation=self._generation;self._busy=True;self._buttons();self.status.setText(label)
        def complete(result,error):
            if generation!=self._generation or ctx!=self.ctx:return
            self._busy=False
            if not self._can():self.invalidate();return
            if error:self.status.setText(str(error))
            else:done(result)
            self._buttons()
        run_job(self,work,complete)

    def _changed(self):
        self.refresh()
        tab=getattr(self.app,"kommunikation_tab",None)
        view=getattr(tab,"mail",None)
        if view is not None:
            method=getattr(view,"accounts_changed",None)
            if callable(method):method()
            else:view.refresh()

    def _edit(self,a=None):
        if not self._can():return
        ctx=self.ctx
        from ui.aerion_mail_tab import AccountDialog
        d=AccountDialog(self,a)
        if not a:
            from core.storage import load_profiles
            profile=next((p for p in load_profiles() if p.get("profil_name")==ctx.firma),{})
            d.fields["name"].setText(ctx.firma)
            d.fields["address"].setText(str(profile.get("email") or ""))
        self._dialog=d
        try:accepted=d.exec()
        finally:self._dialog=None
        if not accepted or self.ctx!=ctx or not self._can():return
        values=d.values();pw=d.password.text();d.password.clear()
        old_id=a["id"] if a else None
        def done(account):
            self._changed();self.status.setText("Mailkonto gespeichert.")
        if values.get("oauth_provider"):
            from services import aerion_oauth as oauth
            try:new=mail.normalized_account(ctx,values,old_id);oauth.validate(new)
            except mail.MailError as e:self.status.setText(str(e));return
            def authorized(state):
                if not self._can() or self.ctx!=ctx:return
                try:done(oauth.save(ctx,values,old_id,state))
                except mail.MailError as e:self.status.setText(str(e))
            self._run(lambda:oauth.authorize(new,pw),authorized,"Anmeldung im Browser abschließen …")
        else:self._run(lambda:mail.save_account(ctx,values,pw,old_id),done,"Mailkonto wird gespeichert …")

    def _remove(self,*_):
        a=self._selected();ctx=self.ctx
        if not a or not self._can():return
        if QMessageBox.question(self,"Mailkonto entfernen",f'{a["address"]} aus {ctx.firma} entfernen? Servernachrichten bleiben erhalten.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if self.ctx!=ctx or not self._can():return
        def work():mail.remove_account(ctx,a["id"]);local.clear(ctx,a["key"])
        self._run(work,lambda _:self._changed(),"Verbindung wird entfernt …")

    def _test(self,*_):
        a=self._selected();ctx=self.ctx
        if a:self._run(lambda:mail.call(ctx,a["id"],"test"),lambda _:self.status.setText("IMAP- und SMTP-Anmeldung erfolgreich."),"Verbindung wird geprüft …")

    def _save_route(self,*_):
        if not self._can():return
        try:
            mail.set_preference(self.ctx,self.route.currentData(),self.sender.currentData())
            self.status.setText("Standard-Mailweg gespeichert.")
        except mail.MailError as e:self.status.setText(str(e))

    def _save_receive(self,*_):
        if not self._can():return
        try:
            mail.bind_receive_preference(self.app,self.ctx,self.receive.currentData())
            self.status.setText("Reise-Antwortkonto gespeichert.")
        except mail.MailError as e:
            self.receive.setCurrentIndex(max(0,self.receive.findData(mail.receive_preference(self.ctx))))
            self.status.setText(str(e))


class ServerFirmenMailPanel(FirmenMailPanel):
    """Original company mail panel with a scoped sender-registry provider only."""
    def __init__(self,app,parent=None):
        self._rows={}
        super().__init__(app,parent)
        self.tree.setHeaderLabels(["Konto","E-Mail-Adresse","Status"])
        self.route.clear();self.route.addItem("Nicht zentral konfigurierbar",None)
        for control in (self.route,self.sender,self.receive,self.save_route):
            control.setToolTip("Standard-Mailwege und Reise-Antwortkonto sind zentral noch nicht angebunden.")
        self.test.setToolTip("Verbindung im Kontodialog prüfen")
        self.remove.setToolTip("Konten im Bearbeiten-Dialog deaktivieren; keine Löschung")
        self._buttons()

    def _session(self):
        from services.server_sender_accounts import allowed
        app=self.app;session=getattr(app,"session",None);client=getattr(app,"client",None)
        if client is None or getattr(app,"_resource",None)!="company-profile" or not allowed(client,session):return None
        return session

    def _can(self):
        return bool(not self._busy and self.ctx is not None and self._session() is self.ctx
                    and getattr(self.app,"_shared_can_sender_accounts",lambda:False)())

    def _selected(self):
        row=self.tree.currentItem()
        return self._rows.get(row.data(0,Qt.UserRole)) if row else None

    def _buttons(self):
        allowed=self._can(); selected=self._selected()
        self.add.setEnabled(allowed);self.edit.setEnabled(allowed and selected is not None)
        self.test.setEnabled(allowed and bool(selected and selected["active"] and selected["authorization"] in ("configured","authenticated")))
        self.remove.setEnabled(False)
        for control in (self.route,self.sender,self.receive,self.save_route):control.setEnabled(False)
        self.tree.setEnabled(self.ctx is not None and self._session() is self.ctx and not self._busy)

    def invalidate(self):
        self._generation+=1;self._busy=False;self.ctx=None;self._rows={};self.company=""
        self.tree.clear();self.sender.clear();self.receive.clear();self.status.clear();self._buttons()

    def set_company(self,company):
        session=self._session()
        if session is None:self.invalidate();self.status.setText("Zentrale Mailkonten nicht freigegeben.");return
        if self.ctx is not session or self.company!=str(company or ""):
            self.invalidate();self.ctx=session;self.company=str(company or "")
        self.refresh()

    def refresh(self):
        from services.server_sender_accounts import SenderAccounts
        session=self._session()
        if session is None or self.ctx is not session:
            self.invalidate();return
        self._generation+=1;generation=self._generation;self._busy=True
        selected=self._selected();identity=selected["id"] if selected else None
        self._rows={};self.tree.clear();self.status.setText("Zentrale Mailkonten werden geladen …");self._buttons()
        registry=SenderAccounts(self.app.client,session)
        def current():return generation==self._generation and self.ctx is session and self._session() is session
        def loaded(rows):
            if not current():return
            self._busy=False;self._rows={r["id"]:r for r in rows}
            flags={"not_connected":"Nicht verbunden","configured":"SMTP konfiguriert","authenticated":"SMTP-Anmeldung bestätigt"}
            self.tree.blockSignals(True)
            try:
                for r in rows:
                    state=flags[r["authorization"]] if r["active"] else "Deaktiviert"
                    scope="Firma" if r["scope"]=="company" else "Persönlich"
                    item=QTreeWidgetItem([r["label"],r["address"],state+" / "+scope]);item.setData(0,Qt.UserRole,r["id"])
                    item.setToolTip(0,scope)
                    self.tree.addTopLevelItem(item)
                    if r["id"]==identity:self.tree.setCurrentItem(item)
            finally:self.tree.blockSignals(False)
            self.status.setText("" if rows else "Noch keine zentralen Mailkonten eingerichtet.");self._buttons()
        def failed(error):
            if current():self._busy=False;self.status.setText(str(error));self._buttons()
        self.app._submit(registry.list,loaded,foreground=False,on_error=failed)

    def _edit(self,a=None):
        if not self._can():return
        selection=None if a is None else (a["id"],a["revision"])
        self.app._shared_open_sender_accounts(selection=selection)

    def _test(self,*_):
        a=self._selected()
        if self.test.isEnabled() and a:self._edit(a)

    def _remove(self,*_):return
    def _save_route(self,*_):return
    def _save_receive(self,*_):return
