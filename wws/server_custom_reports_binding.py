"""Original WWS report editor, scoped registry and modal result/export."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QMessageBox
from core.inventory_custom_reports import definitions
from services.server_inventory_custom_reports import CustomReportsClient,allowed

class Binding:
    def __init__(self,host):
        self.host=host;self.app=host.app;self.client=None;self.serial=0;self.row=None;self.options=None;self.pending=None;self.busy=False;self.dialog=None
    def clear(self):
        self.serial+=1;self.client=None;self.row=None;self.options=None;self.pending=None;self.busy=False
        if self.dialog is not None:self.dialog.reject();self.dialog=None
        self.apply();self.sync()
    def active(self):
        return bool(self.client and self.client.session is self.app.session and allowed(self.client.client,self.client.session))
    def on_page(self):return self.app._resource=="inventory-reports"
    def ready(self):
        return self.active() and self.on_page() and self.row is not None and not self.busy and not self.app._busy and not self.app._modal_depth
    def writable(self):
        return bool(self.active() and self.app._shared_write_preview and allowed(self.client.client,self.client.session,True))
    def can_create(self):return self.ready() and self.writable() and self.pending is None
    def can_read(self):return self.ready() and self.selected() is not None and self.pending is None
    def can_edit(self):return self.can_create() and self.selected() is not None
    def can_retry(self):return self.ready() and self.writable() and self.pending is not None
    def selected(self):
        if self.row is None:return None
        ident=self.host.rep_combo.currentData()
        return next((r for r in self.row["data"] if r["id"]==ident),None)
    def sync(self):
        h=self.host
        visible=bool(self.active())
        cover=lambda key:self.app.server_ribbon_covers("WWS-Reports",key) if hasattr(self.app,"server_ribbon_covers") else False
        h.rep_combo.setEnabled(bool(self.ready() and self.pending is None))
        for button,key,enabled in ((h.b_rep_ausfuehren,"wws.report_anzeigen",self.can_read()),(h.b_rep_neu,"wws.report_neu",self.can_create()),(h.b_rep_edit,"wws.report_bearbeiten",self.can_edit()),(h.b_rep_loeschen,"wws.report_loeschen",self.can_edit())):
            button.setEnabled(bool(enabled));button.setVisible(visible and not cover(key))
        h.b_rep_retry.setEnabled(bool(self.can_retry()));h.b_rep_retry.setVisible(visible and self.pending is not None and not cover("wws.report_retry"))
    def apply(self,selected=None):
        h=self.host;selected=selected or h.rep_combo.currentData()
        h.rep_combo.blockSignals(True)
        try:
            h.rep_combo.clear()
            if self.row and self.row["data"]:
                for report in sorted(self.row["data"],key=lambda r:r["name"].casefold()):h.rep_combo.addItem(report["name"],report["id"])
                idx=h.rep_combo.findData(selected)
                if idx>=0:h.rep_combo.setCurrentIndex(idx)
            else:h.rep_combo.addItem("Keine zentralen Reports" if self.row is not None else "Zentral noch nicht verfuegbar",None)
            h.rep_combo.setToolTip("Zentrale firmenspezifische Reportdefinitionen.")
        finally:h.rep_combo.blockSignals(False)
        self.sync()
    def match(self,client,serial,gen):
        return self.client is client and self.serial==serial and self.app._generation==gen and self.active()
    def refresh(self):
        session=self.app.session
        if not allowed(self.app.client,session):
            if self.client is not None:self.clear()
            return
        if self.client is None or self.client.session is not session:
            self.clear();self.client=CustomReportsClient(self.app.client,session)
        if self.busy or self.pending is not None:return
        r=self.client;serial=self.serial;gen=self.app._generation;self.busy=True;self.sync()
        def done(result):
            if not self.match(r,serial,gen):return
            self.busy=False;self.row,self.options=result;self.apply()
        def error(exc):
            if not self.match(r,serial,gen):return
            self.busy=False;self.row=self.options=None;self.apply();self.app.status.setText(str(exc))
        self.app._submit(lambda:(r.read(),r.choices()),done,on_error=error,foreground=False)
    def modal(self,dialog):
        self.dialog=dialog;self.app._modal_depth+=1;self.app._update_controls()
        try:return dialog.exec()
        finally:
            self.dialog=None;self.app._modal_depth-=1;self.app._update_controls();dialog.deleteLater()
    def edit(self,existing=False):
        if not (self.can_edit() if existing else self.can_create()):return
        from wws.dialoge import ReportDialog
        r=self.client;serial=self.serial;gen=self.app._generation;selected=self.selected() if existing else None
        d=ReportDialog(self.host,definition=selected,server_choices={**deepcopy(self.options),"journal":r.journal},server_definitions=deepcopy(self.row["data"]))
        if self.modal(d)!=QDialog.Accepted or not d.result_def:return
        if not self.match(r,serial,gen) or not (self.can_edit() if existing else self.can_create()) or (existing and self.selected()!=selected):return
        data=deepcopy(self.row["data"]);new=d.result_def
        if existing:data=[new if x["id"]==selected["id"] else x for x in data]
        else:data.append(new)
        self.write(data,new["id"])
    def delete(self):
        if not self.can_edit():return
        r=self.client;serial=self.serial;gen=self.app._generation;d=self.selected()
        box=QMessageBox(QMessageBox.Question,"Report entfernen",f"Zentralen Report '{d['name']}' entfernen?",QMessageBox.Yes|QMessageBox.No,self.host)
        box.setTextFormat(Qt.PlainText);box.setDefaultButton(QMessageBox.No)
        if self.modal(box)!=QMessageBox.Yes or not self.match(r,serial,gen) or not self.can_edit() or self.selected()!=d:return
        self.write([x for x in self.row["data"] if x["id"]!=d["id"]],None)
    def write(self,data,selected):
        if not self.can_create():return
        try:data=definitions(data)
        except ValueError:
            QMessageBox.warning(self.host,"Report","Ungueltige Reportdefinition.");return
        self.pending=(self.row["revision"],data,str(uuid4()),selected);self.send()
    def retry(self):
        if not self.can_retry():return
        r=self.client;serial=self.serial;gen=self.app._generation;pending=self.pending
        msg=QMessageBox(QMessageBox.Question,"Report erneut senden","Dieselbe unbestaetigte Aenderung erneut senden? Falls sie vorher nicht angekommen ist, kann sie jetzt erstmals angewendet werden.",QMessageBox.Yes|QMessageBox.No,self.host)
        msg.setDefaultButton(QMessageBox.No)
        if self.modal(msg)==QMessageBox.Yes and self.match(r,serial,gen) and self.pending is pending and self.can_retry():self.send()
    def send(self):
        if not self.can_retry():return
        r=self.client;serial=self.serial;gen=self.app._generation;p=self.pending
        self.busy=True;self.sync()
        def done(result):
            if not self.match(r,serial,gen) or self.pending is not p:return
            self.busy=False;self.pending=None;self.row=result;self.apply(p[3]);self.app.status.setText("Zentraler Report gespeichert.");self.refresh()
        def error(exc):
            if not self.match(r,serial,gen) or self.pending is not p:return
            self.busy=False
            status=getattr(exc,"status",None)
            if status is not None and status<500 and not getattr(exc,"uncertain",False):
                self.pending=None;self.row=None;self.apply();self.refresh()
            self.sync();self.app.status.setText("Report-Aenderung unbestaetigt; nur denselben Auftrag erneut senden." if self.pending else str(exc))
        self.app._submit(lambda:r.save(*p[:3]),done,on_error=error,foreground=True)
    def execute(self):
        if not self.can_read():return
        r=self.client;serial=self.serial;gen=self.app._generation;d=deepcopy(self.selected());rev=self.row["revision"]
        self.busy=True;self.sync()
        def done(result):
            if not self.match(r,serial,gen):return
            self.busy=False;self.sync()
            if not self.on_page() or self.selected()!=d or self.row["revision"]!=rev:return
            from wws.dialoge import CustomReportDialog
            valid=lambda:self.match(r,serial,gen) and self.on_page()
            def authorize_export():
                if not valid():return False
                try:latest=r.read()
                except Exception:return False
                return valid() and latest["revision"]==rev and any(row==d for row in latest["data"])
            dlg=CustomReportDialog(self.host,d,self.app,server_result=result,server_valid=valid,server_authorize_export=authorize_export)
            self.modal(dlg)
        def error(exc):
            if self.match(r,serial,gen):
                self.busy=False;self.sync();self.app.status.setText(str(exc))
                if getattr(exc,"status",None)==412:self.refresh()
        self.app._submit(lambda:r.execute(rev,d),done,on_error=error,foreground=True)
