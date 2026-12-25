"""Zentraler Datenanbieter für die gemeinsame Dokument-/Vorlagenoberfläche."""
from copy import deepcopy
from pathlib import Path
import json
from uuid import uuid4
from PySide6.QtCore import Qt,QObject,Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QTableWidget,QTableWidgetItem,
    QHeaderView,QComboBox,QLineEdit,QSpinBox,QDialog,QDialogButtonBox,QFormLayout,QInputDialog,QMessageBox,QFileDialog)
from services.server_document_design import DesignRegistry,allowed
from services.server_client import ServerError
from server.portable_design import starter,validate_design,design_hash,TYPE_CODES,STORY_TYPES,DECORATION_TYPES
from integrations.reportlab_designer.native.session import NativeSession
from integrations.reportlab_designer.native.model import NativeModel
from integrations.reportlab_designer.vendor import sortware_bindings

class ServerDesignSession(NativeSession):
    """The native designer uses the central revision; local library APIs are absent."""
    central_design=True
    def __init__(self,registry,record,active):
        super().__init__(spec=record["spec"])
        self.registry_client,self.active=registry,active
        self.template_id=record["id"];self.revision=record["revision"]
        self.mode=record["kind"];self.scope="outputs" if self.mode=="output" else "templates"
        self.name=record["spec"]["name"];self.pending=None

    def field_context(self):
        preview=sortware_bindings.beispieldaten()
        groups=sortware_bindings.feldkatalog()
        if self.mode=="output":groups=[g for g in groups if g["key"] in ("firma","kunde")]
        return {"groups":groups,"preview":preview,"vertrag":None,"hint":"Fiktive Beispieldaten – zentrale Vorlage"}

    def registry(self):
        data=super().registry()
        data["elements"]=[d for d in data["elements"] if d["type"] in STORY_TYPES]
        data["decorations"]=[d for d in data["decorations"] if d["type"] in DECORATION_TYPES
                             and (d["type"]!="document_header" or self.mode=="output")]
        return data

    def preview_spec(self,spec):
        return super().preview_spec(validate_design(spec,self.mode))

    def save(self,spec):
        if not self.active():raise ServerError("Unternehmenskontext nicht mehr aktiv.",403)
        clean=validate_design(spec,self.mode);fingerprint=design_hash(clean)
        if self.pending and self.pending[0]!=fingerprint:
            raise ServerError("Vorherige Speicherung unbestätigt. Nur exakt dieselbe Fassung erneut speichern.")
        if not self.pending:self.pending=(fingerprint,str(uuid4()))
        try:result=self.registry_client.save(self.template_id,self.revision,self.mode,clean,self.pending[1])
        except ServerError as exc:
            if not exc.uncertain:self.pending=None
            raise
        if not self.active():raise ServerError("Unternehmenskontext gewechselt.",403)
        self.spec=deepcopy(result["spec"]);self.revision=result["revision"];self.name=result["name"];self.pending=None
        return self.spec

    def new_template(self,*args,**kwargs):raise ValueError("Neue Vorlagen in der zentralen Liste anlegen.")
    def select_template(self,*args,**kwargs):raise ValueError("Vorlage in der zentralen Liste auswählen.")


class ServerDocumentDesignProvider(QObject):
    changed=Signal()
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.parent=None
        self.registry=None;self.items=[];self.bindings=[];self.editor=None
        self.pending_assignment=None;self._serial=0;self._request=0

    def _active(self):
        r=self.registry
        return bool(r and self.owner.session is r.session and not r.session.expired and allowed(r.client,r.session))

    def can_write(self):
        return bool(self._active() and self.owner._shared_write_preview and allowed(self.registry.client,self.registry.session,True)
                    and not self.owner._busy and self.owner._pending_write is None)

    def selected(self,ident):
        return next((d for d in self.items if d["id"]==ident),None) if self._active() else None

    def clear_scope(self):
        self._serial+=1;self._request+=1;self.registry=None;self.items=[];self.bindings=[];self.pending_assignment=None
        editor=self.editor;self.editor=None
        if editor is not None:
            editor.force_close_central();editor.deleteLater()
        self.changed.emit()

    def bind(self,client,session):
        self.clear_scope()
        if allowed(client,session):self.registry=DesignRegistry(client,session)

    def refresh(self,*_):
        if not self._active():return
        r=self.registry;serial=self._serial;self._request+=1;request=self._request
        def receive(payload):
            if self.registry is r and serial==self._serial and request==self._request and self._active():
                self.items,self.bindings=payload;self.changed.emit();self.owner.status.setText("Zentrale Vorlagen geladen")
        def failed(err):
            if self.registry is r and serial==self._serial and request==self._request and self._active():
                self.items=[];self.bindings=[];self.changed.emit();self.owner.status.setText(str(err))
        self.owner._submit(r.catalog,receive,foreground=False,on_error=failed)

    def entries(self,kind):
        return [d for d in self.items if d["kind"]==kind] if self._active() else []

    def preview(self,ident,callback,failed):
        selected=self.selected(ident)
        if not selected:return
        r=self.registry;serial=self._serial
        def work():
            from integrations.reportlab_designer.vendor.app.spec import load_spec
            from integrations.reportlab_designer.vendor.app.render import render_pdf
            record=r.get(ident,selected["revision"])
            sess=ServerDesignSession(r,record,lambda:False)
            return render_pdf(load_spec(sess.preview_spec(record["spec"])))
        def valid():return self.registry is r and serial==self._serial and self._active()
        self.owner._submit(work,lambda data:callback(data) if valid() else None,foreground=False,on_error=lambda err:failed(err) if valid() else None)

    def activate(self,ident):
        if not self.can_write() or not self.selected(ident):return
        registry=self.registry
        label,ok=QInputDialog.getItem(self.parent,"Vorlage aktivieren","Dokumenttyp",list(TYPE_CODES.values()),0,False)
        if ok and self.registry is registry and self.can_write():self.assign(next(k for k,v in TYPE_CODES.items() if v==label),ident)

    def new(self,kind="template"):
        if not self.can_write():return
        key=kind
        registry=self.registry
        name,ok=QInputDialog.getText(self.parent,"Neue zentrale Vorlage","Name")
        if not ok or not name.strip():return
        code="confirmation"
        if key=="template":
            title,ok=QInputDialog.getItem(self.parent,"Dokumenttyp","Vorlagenbasis",list(TYPE_CODES.values()),0,False)
            if not ok:return
            code=next(k for k,v in TYPE_CODES.items() if v==title)
        if self.registry is not registry or not self.can_write():return
        try:
            self._open({"id":str(uuid4()),"revision":0,"kind":key,"spec":starter(key,name.strip(),code)})
        except (ValueError,TypeError) as err:QMessageBox.warning(self.parent,"Vorlage",str(err))

    def import_portable(self):
        if not self.can_write():return
        registry=self.registry
        path,_=QFileDialog.getOpenFileName(self.parent,"Portable ReportLab-Vorlage importieren","","ReportLab-Vorlagen (*.json)")
        if not path or self.registry is not registry or not self.can_write():return
        try:
            file=Path(path)
            if file.is_symlink() or not file.is_file() or file.stat().st_size>512*1024:raise ValueError("Nur reguläre JSON-Dateien bis 512 KiB.")
            with file.open("rb") as stream:raw=stream.read(512*1024+1)
            if len(raw)>512*1024:raise ValueError("Vorlage zu groß.")
            def unique(pairs):
                data={}
                for k,v in pairs:
                    if k in data:raise ValueError("Doppelte JSON-Eigenschaft.")
                    data[k]=v
                return data
            spec=json.loads(raw,object_pairs_hook=unique)
            kind="output" if isinstance(spec,dict) and "output_format" in spec else "template"
            self._open({"id":str(uuid4()),"revision":0,"kind":kind,"spec":validate_design(spec,kind)})
        except (ValueError,TypeError,OSError,KeyError,RecursionError) as err:
            QMessageBox.warning(self.parent,"Vorlage nicht importiert",str(err))

    def open_selected(self,ident):
        selected=self.selected(ident)
        if not self.can_write() or selected is None:return
        r=self.registry
        self.owner._submit(lambda:r.get(selected["id"],selected["revision"]),
                           lambda record:self._open(record) if self.registry is r and self._active() else None)

    def _open(self,record):
        if not self.can_write():return
        if self.editor is not None:
            self.editor.raise_();self.editor.activateWindow();return
        from integrations.reportlab_designer.native.window import DesignerWindow
        r=self.registry
        session=ServerDesignSession(r,record,lambda:self.registry is r and self._active() and allowed(r.client,r.session,True))
        model=NativeModel(session);window=DesignerWindow(model,glass_mode="aus")
        self.editor=window
        window.setAttribute(Qt.WA_DeleteOnClose)
        model.saved.connect(self.refresh)
        window.destroyed.connect(lambda *_:setattr(self,"editor",None) if self.editor is window else None)
        window.show()

    def assign(self,code,template_id=None):
        if not self.can_write() or code not in TYPE_CODES:return
        r=self.registry;serial=self._serial
        binding=next((b for b in self.bindings if b["code"]==code),None)
        if binding is None:return
        old=binding["data"] or {};dlg=QDialog(self.parent);dlg.setWindowTitle("Zentrale Dokumenttypzuordnung")
        form=QFormLayout(dlg);template=QComboBox();output=QComboBox()
        for d in self.items:
            combo=template if d["kind"]=="template" else output
            combo.addItem(f'{d["name"]} · Revision {d["revision"]}',(d["id"],d["revision"]))
        for combo,role in ((template,"template"),(output,"output")):
            pair=(old.get(role+"_id"),old.get(role+"_revision"))
            current=combo.findData(pair)
            if current<0 and pair[0] is not None:
                exact=next((x for x in self.items if x["id"]==pair[0]),None)
                if exact:
                    combo.addItem(f'{exact["name"]} · Revision {pair[1]} (zugeordnet)',pair)
                    current=combo.count()-1
            if current>=0:combo.setCurrentIndex(current)
        if template_id:
            forced=next((x for x in self.items if x["id"]==template_id and x["kind"]=="template"),None)
            if forced is None:return
            template.setCurrentIndex(template.findData((forced["id"],forced["revision"])))
        if not template.count() or not output.count():self.owner.status.setText("Je eine Vorlage und ein Briefkopf werden benötigt.");return
        prefix=QLineEdit(old.get("prefix",{"confirmation":"AB","delivery":"LS","service":"LN","invoice":"RE"}[code]))
        width=QSpinBox();width.setRange(3,8);width.setValue(old.get("width",5))
        period=QComboBox();period.addItem("Jahr","year");period.addItem("Monat","month");period.setCurrentIndex(1 if old.get("period")=="month" else 0)
        prefix.setToolTip("Reservierte Nummernkonfiguration; keine verbindliche Belegnummer im Pilot.")
        for label,field in (("Dokumentvorlage",template),("Briefkopf",output),("Nummernpräfix",prefix),("Stellen",width),("Zeitraum",period)):form.addRow(label,field)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);form.addRow(buttons)
        if dlg.exec()!=QDialog.Accepted or self.registry is not r or serial!=self._serial or not self.can_write():return
        tid,tr=template.currentData();oid,orev=output.currentData()
        data={"template_id":tid,"template_revision":tr,"output_id":oid,"output_revision":orev,"prefix":prefix.text().strip().upper(),"width":width.value(),"period":period.currentData()}
        finger=design_hash([code,binding["revision"],data])
        if self.pending_assignment and self.pending_assignment[0]!=finger:self.owner.status.setText("Nicht bestätigte Zuordnung zuerst exakt erneut übertragen.");return
        if not self.pending_assignment:self.pending_assignment=(finger,str(uuid4()))
        op=self.pending_assignment[1]
        def ok(_):
            if self.registry is r:self.pending_assignment=None;self.refresh()
        def bad(err):
            if self.registry is r and not getattr(err,"uncertain",False):self.pending_assignment=None
            self.owner.status.setText(str(err))
        self.owner._submit(lambda:r.assign(code,binding["revision"],data,op),ok,on_error=bad)
