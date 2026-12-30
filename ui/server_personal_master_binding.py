"""Bind only verified company employee records into the original PersonalTab."""
from uuid import uuid4
from copy import deepcopy
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QTreeWidgetItem,QTabWidget,QDialog,QMessageBox
from services import server_personal_master as service


class PersonalMasterBinding:
    def __init__(self,owner):
        self.owner=owner;self.app=owner.app;self.session=None;self.client=None;self.rows=[];self.pending=None;self.loading=False;self.selected=None;self.modal=None;self.epoch=0;self.rendering=False

    def active(self):return self.session is not None and self.app.session is self.session and service.allowed(self.client,self.session)
    def writable(self):return self.active() and self.app._shared_write_preview
    def blocking(self):return self.pending is not None or self.loading or bool(getattr(self.owner,"ma_edit_mode",None) and self.owner.ma_edit_mode.is_dirty())
    def can_create(self):return self.writable() and not self.pending and not self.loading and not self.app._busy and not self.blocking()
    def can_save(self):return self.writable() and not self.loading and not self.app._busy and bool((self.pending and not self.pending.get("running")) or (self.pending is None and self.selected and self.owner.ma_inline_dialog))
    def bind(self,client,session):
        self.clear();self.client=client;self.session=session if service.allowed(client,session) else None
        self.controls()
    def clear(self):
        self.epoch+=1;self.session=None;self.rows=[];self.pending=None;self.loading=False
        if self.modal:self.modal.reject();self.modal=None
        if hasattr(self.owner,"ma_tree"):
            with QSignalBlocker(self.owner.ma_tree):self.owner.ma_tree.clear()
            self.clear_detail();self.owner.ma_search.clear();self.owner.ma_filter_abt.clear();self.owner.lbl_ma_count.clear();self.controls()
    def company(self):
        return next((m["company_name"] for m in self.session.memberships if (m["tenant_id"],m["company_id"])==(self.session.tenant_id,self.session.company_id)),"") if self.active() else ""
    def controls(self):
        o=self.owner
        if not hasattr(o,"b_ma_neu"):return
        o.b_ma_neu.setEnabled(self.can_create());o.b_ma_edit.setEnabled(self.active() and self.selected is not None and self.pending is None);o.b_del.setEnabled(False);o.ma_bottom_delete.setEnabled(False)
        o.b_ma_deak.setEnabled(self.can_create() and self.selected is not None);o.ma_bottom_save.setEnabled(self.can_save());o.ma_tree.setEnabled(self.active() and not self.loading and self.pending is None)
        o.ma_detail_host.setEnabled(self.active() and not self.loading and self.pending is None)
        o.ma_detail_tabs.setEnabled(self.pending is None)
        if self.pending and not self.pending.get("running"):o.ma_detail_host.setEnabled(True);o.ma_detail_tabs.setEnabled(False);o.ma_bottom_save.setEnabled(True)
        fn=getattr(self.app,"_ribbon_buttons_aktualisieren",None)
        if callable(fn):fn()
    def clear_detail(self):
        o=self.owner;self.selected=None
        if not hasattr(o,"ma_edit_mode"):return
        o.ma_edit_mode.reset(bearbeitbar=False)
        if o.ma_inline_dialog is not None:
            dlg=o.ma_inline_dialog;o.ma_inline_dialog=None
            o.ma_detail_layout.removeWidget(o.ma_detail_tabs);o.ma_detail_tabs.setParent(None);o.ma_detail_tabs.deleteLater();dlg.deleteLater()
            o.ma_detail_tabs=QTabWidget(o.ma_detail_host);o.ma_detail_layout.insertWidget(0,o.ma_detail_tabs,1)
        o.ma_detail_manager.set_detail_requested(False);o.ma_detail_host.hide()
    def reload(self):
        if not self.active() or self.loading or self.pending or self.app._busy:return False
        if self.owner.ma_edit_mode.is_dirty():
            if QMessageBox.question(self.owner,"Mitarbeiterstamm","Ungespeicherte Änderung verwerfen und aktuellen Serverstand laden?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return False
        if not self.active() or self.pending:return False
        session=self.session;epoch=self.epoch;self.loading=True;self.controls()
        def done(rows):
            if self.epoch!=epoch or self.session is not session or not self.active():return
            self.rows=deepcopy(rows);self.loading=False;self.render(force=True)
        def failed(error):
            if self.epoch==epoch:self.loading=False;self.app.status.setText(str(error));self.controls()
        self.app._submit(lambda:service.load(self.client,session),done,foreground=False,on_error=failed);return True
    def render(self,*,force=False):
        o=self.owner
        if not hasattr(o,"ma_tree") or self.rendering:return False
        if not force and o.ma_edit_mode.is_dirty():return False
        self.rendering=True
        try:
            old=self.selected["id"] if self.selected else None;self.clear_detail()
            rows=self.rows if self.active() else [];departments=sorted({r["data"]["abteilung"] for r in rows if r["data"]["abteilung"]})
            with QSignalBlocker(o.ma_filter_abt):
                current=o.ma_filter_abt.currentText();o.ma_filter_abt.clear();o.ma_filter_abt.addItems(["Alle",*departments]);o.ma_filter_abt.setCurrentText(current if current in departments else "Alle")
            q=o.ma_search.text().strip().casefold();status=o.ma_filter_status.currentText();department=o.ma_filter_abt.currentText();count=0
            with QSignalBlocker(o.ma_tree):
                o.ma_tree.clear()
                for r in rows:
                    d=r["data"];name=" ".join(filter(None,(d["vorname"],d["nachname"])))
                    if q not in (name+" "+r["persnr"]+" "+d["email"]).casefold() or (status=="Aktiv" and not d["aktiv"]) or (status=="Inaktiv" and d["aktiv"]) or (department not in ("","Alle") and department!=d["abteilung"]):continue
                    item=QTreeWidgetItem([r["persnr"],name,d["abteilung"],"","","","","aktiv" if d["aktiv"] else "inaktiv","",""])
                    item.setData(0,Qt.UserRole,r["id"]);o.ma_tree.addTopLevelItem(item);count+=1
                    if r["id"]==old:o.ma_tree.setCurrentItem(item)
            o.lbl_ma_count.setText(f"{count} Mitarbeiter" if self.active() else "")
        finally:self.rendering=False
        self.select();self.controls();return True
    def select(self):
        o=self.owner
        if self.rendering or not hasattr(o,"ma_edit_mode"):return False
        items=o.ma_tree.selectedItems();ident=items[0].data(0,Qt.UserRole) if len(items)==1 else None
        if self.selected and o.ma_edit_mode.is_dirty():
            with QSignalBlocker(o.ma_tree):
                for i in range(o.ma_tree.topLevelItemCount()):
                    item=o.ma_tree.topLevelItem(i)
                    if item.data(0,Qt.UserRole)==self.selected["id"]:o.ma_tree.setCurrentItem(item);break
            return False
        self.clear_detail()
        row=next((x for x in self.rows if x["id"]==ident),None) if self.active() else None
        if row is None:self.controls();return False
        from ui.personal_dialoge import MitarbeiterFormDialog
        dlg=MitarbeiterFormDialog(o,deepcopy(row),server_company=self.company());o.ma_inline_dialog=dlg;self.selected=row
        o.ma_detail_layout.removeWidget(o.ma_detail_tabs);o.ma_detail_tabs.setParent(None);o.ma_detail_tabs.deleteLater()
        o.ma_detail_tabs=dlg.editor_tabs;dlg.layout().removeWidget(o.ma_detail_tabs);o.ma_detail_tabs.setParent(o.ma_detail_host);o.ma_detail_layout.insertWidget(0,o.ma_detail_tabs,1)
        o.ma_edit_mode.in_tab_leiste(o.ma_detail_tabs);o.ma_edit_mode.reset(bearbeitbar=self.writable());o.ma_detail_host.show();o.ma_detail_manager.set_detail_requested(True);self.controls();return True
    def open_detail(self):
        if self.selected and self.active():return self.owner.ma_detail_manager.oeffnen()
        return False
    def create(self):
        if not self.can_create():return False
        from ui.personal_dialoge import MitarbeiterFormDialog
        o=self.owner;session=self.session;epoch=self.epoch;dlg=MitarbeiterFormDialog(o,server_company=self.company());self.modal=dlg;self.app._modal_depth+=1
        try:
            accepted=dlg.exec()==QDialog.Accepted;data=dlg.ergebnis() if accepted else None
        finally:self.modal=None;self.app._modal_depth-=1;dlg.deleteLater()
        if accepted and self.epoch==epoch and self.session is session and self.active():return self.write(str(uuid4()),0,data)
        return False
    def toggle(self):
        if not self.selected or not self.can_create():return False
        row=self.selected;status=not row["data"]["aktiv"]
        if QMessageBox.question(self.owner,"Mitarbeiterstatus","Mitarbeiterstatus ändern? Kein Konto oder Lohnvorgang wird verändert.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes or row is not self.selected:return False
        return self.write(row["id"],row["revision"],{**row["data"],"aktiv":status})
    def save_inline(self):
        if not self.can_save():return False
        if self.pending:return self.send()
        dlg=self.owner.ma_inline_dialog;row=self.selected
        try:data=dlg.ergebnis()
        except (ValueError,UnicodeError) as exc:self.app.status.setText(str(exc));return False
        if data==row["data"]:return False
        return self.write(row["id"],row["revision"],data)
    def write(self,ident,revision,data):
        if not self.writable() or self.pending:return False
        self.pending={"ident":ident,"revision":revision,"data":data,"key":str(uuid4()),"running":False};return self.send()
    def send(self):
        if not self.writable() or not self.pending or self.pending["running"]:return False
        p=self.pending;session=self.session;epoch=self.epoch;p["running"]=True;self.controls()
        def done(row):
            if self.epoch!=epoch or self.session is not session or self.pending is not p:return
            self.pending=None;self.rows=[r for r in self.rows if r["id"]!=row["id"]]+[row];self.selected=row;self.render(force=True);self.app.status.setText("Mitarbeiterstamm gespeichert.")
        def failed(error):
            if self.epoch!=epoch or self.pending is not p:return
            p["running"]=False
            if not getattr(error,"uncertain",True):self.pending=None
            self.app.status.setText(str(error));self.controls()
        self.app._submit(lambda:service.save(self.client,session,p["ident"],p["revision"],p["data"],p["key"]),done,foreground=False,on_error=failed);return False
