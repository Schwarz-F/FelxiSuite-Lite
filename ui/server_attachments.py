
"""Native Metadaten-/Datei-Auswahl für Anlagen an einem Server-Auftragsentwurf."""
from __future__ import annotations

from pathlib import Path
from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QFileDialog,QHBoxLayout,QHeaderView,QLabel,
    QMessageBox,QPushButton,QTableWidget,QTableWidgetItem,QVBoxLayout)
from services.server_client import (ServerError, prepare_attachment, download_target,
                                    save_verified_attachment)
from ui.sizing import fit_to_screen


def _button(text,secondary=False):
    button=QPushButton(text)
    if secondary:button.setProperty("class","secondary")
    return button


class ServerAttachmentsDialog(QDialog):
    """Only explicit attach/download, with generation-fenced server operations."""
    def __init__(self,workspace,order_id,*,confirmed_revision=None,read_only=False,creditor_selection=None):
        super().__init__(workspace)
        self.workspace=workspace;self.client=workspace.client
        self.session=workspace.session;self.generation=workspace._generation
        self.order_id=order_id
        self.creditor_original=creditor_selection is not None
        if self.creditor_original:
            from services.server_creditor_originals import CreditorOriginalsClient
            self.client=CreditorOriginalsClient(self.client,self.session,creditor_selection)
        self.confirmed_revision=confirmed_revision;self.read_only=bool(read_only or confirmed_revision is not None)
        self.revision=None;self.items=[]
        self._busy=False;self._closing=False;self._pending=None
        self.changed=False;self.unconfirmed=False;self._needs_reload=False
        self.setWindowTitle("Originalbelege - Eingangsrechnung" if self.creditor_original else "Anlagen – interner Auftrag" if confirmed_revision is not None else "Anlagen – Auftragsentwurf")
        layout=QVBoxLayout(self)
        heading=QLabel("Originalbelege der Eingangsrechnung" if self.creditor_original else "Anlagen zum internen Auftrag" if confirmed_revision is not None else "Anlagen zum Auftragsentwurf")
        heading.setProperty("class","title");layout.addWidget(heading)
        note=QLabel("Ausgewählte passive PDF-Originale bis 4 MiB. Nachweise bleiben an der gespeicherten Entwurfsrevision; keine Buchung, kein Öffnen, keine Übernahme in die Entwurfs-PDF." if self.creditor_original else "Eingefrorene, unveränderliche Anlagen. Dateien können gespeichert, aber nicht hinzugefügt oder entfernt werden." if confirmed_revision is not None else "Anlagen können in dieser Sitzung nur gelesen und gespeichert werden." if self.read_only else "Dateien bis 4 MiB werden dem Entwurf zugeordnet. Keine Ausgabe in Rechnungen oder Dokumenten. Dateien werden nicht geöffnet, ausgeführt oder auf Schadsoftware geprüft.")
        note.setWordWrap(True);layout.addWidget(note)
        self.revision_label=QLabel("Entwurfsrevision: –");layout.addWidget(self.revision_label)
        row=QHBoxLayout()
        self.reload=_button("Aktualisieren",True);self.reload.clicked.connect(self.refresh)
        self.attach=_button("Datei hinzufügen");self.attach.clicked.connect(self.choose_upload)
        self.download=_button("Datei speichern …",True);self.download.clicked.connect(self.choose_download)
        self.retry=_button("Offene Anlage erneut übertragen",True);self.retry.clicked.connect(self.retry_upload)
        self.retry.hide()
        self.attach.setVisible(not self.read_only)
        for button in (self.reload,self.attach,self.download):row.addWidget(button)
        row.addStretch();layout.addLayout(row)
        self.table=QTableWidget(0,4 if self.creditor_original else 3);self.table.setHorizontalHeaderLabels(["Dateiname","Größe","Hinzugefügt","Quellrevision"] if self.creditor_original else ["Dateiname","Größe","Hinzugefügt"])
        self.table.setSelectionMode(QTableWidget.SingleSelection);self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers);self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        if self.creditor_original:self.table.horizontalHeader().setSectionResizeMode(3,QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._controls)
        layout.addWidget(self.table,1)
        self.status=QLabel("Anlagen werden geladen …");self.status.setWordWrap(True);self.status.setTextFormat(Qt.PlainText);layout.addWidget(self.status)
        footer=QHBoxLayout();footer.addWidget(self.retry);footer.addStretch();self.close_button=_button("Schließen",True);self.close_button.clicked.connect(self.reject);footer.addWidget(self.close_button);layout.addLayout(footer)
        fit_to_screen(self,830,500,min_w=500,min_h=350)
        self._controls()

    def _active(self):
        return (not self._closing and self.session is not None and self.session is self.workspace.session
                and self.generation==self.workspace._generation and not self.session.expired
                and (self.client.confirmed_attachments_allowed(self.session) if self.confirmed_revision is not None
                     else self.client.attachments_allowed(self.session,"read")))

    def _controls(self):
        ready=self._active() and not self._busy
        self.reload.setEnabled(bool(ready))
        self.attach.setEnabled(bool(ready and not self.read_only and self.revision is not None and not self._needs_reload
                                    and self._pending is None and self.client.attachments_allowed(self.session,"write")))
        self.download.setEnabled(bool(ready and self.table.currentRow()>=0))
        self.retry.setVisible(self._pending is not None)
        self.retry.setEnabled(bool(ready and not self.read_only and self._pending is not None and self.client.attachments_allowed(self.session,"write")))
        self.close_button.setEnabled(not self._busy)

    def _submit(self,fn,done,failed=None):
        if not self._active() or self._busy:return
        self._busy=True;self._controls()
        def ok(result):
            if not self._active():return
            self._busy=False
            try:done(result)
            except ServerError as exc:self.status.setText(str(exc))
            finally:self._controls()
        def error(exc):
            if not self._active():return
            self._busy=False
            if failed:failed(exc)
            else:self.status.setText(str(exc))
            self._controls()
        self.workspace._submit(fn,ok,on_error=error)

    def refresh(self):
        if not self._active() or self._busy:return
        self.status.setText("Anlagen werden geladen …")
        client,session,order=self.client,self.session,self.order_id
        self._submit(lambda:client.list_attachments(session,order,confirmed_revision=self.confirmed_revision)
                     if self.confirmed_revision is not None else client.list_attachments(session,order),self._received)

    def _received(self,result):
        self.revision,self.items=result
        self._needs_reload=False
        self.table.setRowCount(0)
        for meta in self.items:
            row=self.table.rowCount();self.table.insertRow(row)
            try:
                dt=datetime.fromisoformat(meta["attached_at"])
                if dt.tzinfo is not None:dt=dt.astimezone()
                stamp=dt.strftime("%d.%m.%Y %H:%M")
            except ValueError:stamp="–"
            values=(meta["filename"],f'{meta["size"]:,}'.replace(",",".")+" Byte",stamp)
            if self.creditor_original:values+=(str(meta["draft_revision"])+(" (historisch)" if meta["draft_revision"]!=self.revision else ""),)
            for col,value in enumerate(values):
                item=QTableWidgetItem(value)
                if col==0:item.setData(Qt.UserRole,meta["id"]);item.setToolTip(meta["filename"]+"\nSHA-256: "+meta["sha256"])
                self.table.setItem(row,col,item)
        self.revision_label.setText(f"{'Auftragsrevision' if self.confirmed_revision is not None else 'Entwurfsrevision'}: {self.revision}")
        if self._pending:
            original=self._pending[1]
            found=next((x for x in self.items if x["id"]==original.id and x["sha256"]==original.digest
                        and x["size"]==original.size and x["filename"]==original.filename and (not self.creditor_original or x["draft_revision"]==self._pending[0])),None)
            if found:
                # Readback of exact UUID/hash is definitive evidence even if
                # the original response was lost. No further POST necessary.
                self._pending=None;self.unconfirmed=False;self.changed=True
                self.status.setText("Anlage wurde auf dem Server bestätigt.")
            else:self.status.setText("Anlage weiterhin nicht bestätigt. Nur dieselbe Anlage erneut übertragen oder Bestand prüfen.")
        else:self.status.setText(f"{len(self.items)} "+("Anlage" if len(self.items)==1 else "Anlagen")+(" – bestätigt" if self.confirmed_revision is not None else " – nur Entwurf"))

    def choose_upload(self):
        if self.read_only or not self.attach.isEnabled():return
        path,_=QFileDialog.getOpenFileName(self,"PDF-Original auswählen" if self.creditor_original else "Datei zum Entwurf hinzufügen","","PDF-Dateien (*.pdf)" if self.creditor_original else "Alle Dateien (*)")
        if not path or not self._active() or self._busy:return
        revision=self.revision
        self.status.setText("Gewählte Datei wird geprüft …")
        def prepared(value):
            if not self._active():return
            self._pending=(revision,value)
            self._send_pending()
        self._submit(lambda:prepare_attachment(path),prepared)

    def retry_upload(self):
        if not self.retry.isEnabled():return
        if QMessageBox.question(self,"Anlage erneut übertragen",
            "Dieselbe Datei mit derselben Anlagen- und Vorgangs-ID erneut übertragen?",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self._send_pending()

    def _send_pending(self):
        if self.read_only or not self._pending or not self._active() or self._busy:return
        revision,prepared=self._pending
        client,session,order=self.client,self.session,self.order_id
        self.unconfirmed=True
        self.status.setText("Anlage wird an den Server übertragen …")
        def confirmed(result):
            self._pending=None;self.unconfirmed=False;self.changed=True
            self.revision=result[0]
            self.refresh()
        def failed(error):
            if error.uncertain:
                self.status.setText("Anlage nicht bestätigt. Nur die identische Datei kann erneut übertragen werden. Alternativ Bestand aktualisieren.")
                self.unconfirmed=True
            else:
                self._pending=None;self.unconfirmed=False
                self._needs_reload=True
                self.status.setText(str(error)+" Vor einer neuen Anlage bitte aktualisieren.")
        self._submit(lambda:client.upload_attachment(session,order,revision,prepared),confirmed,failed)

    def choose_download(self):
        if not self.download.isEnabled():return
        item=self.table.item(self.table.currentRow(),0)
        if item is None:return
        meta=next((x for x in self.items if x["id"]==item.data(Qt.UserRole)),None)
        if meta is None:return
        path,_=QFileDialog.getSaveFileName(self,"Anlage unter … speichern",str(Path.home()/"Downloads"/meta["filename"]),
                                          "PDF-Dateien (*.pdf)" if self.creditor_original else "Alle Dateien (*)",options=QFileDialog.DontConfirmOverwrite)
        if not path or not self._active() or self._busy:return
        try:expected=download_target(path)
        except ServerError as exc:self.status.setText(str(exc));return
        if expected is not None and QMessageBox.question(self,"Datei ersetzen",
            "Die ausgewählte Datei existiert bereits. Soll sie wirklich ersetzt werden?",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not self._active():return
        client,session,order=self.client,self.session,self.order_id
        self.status.setText("Datei wird geladen und geprüft …")
        def save(data):
            if not self._active():return
            save_verified_attachment(path,data,expected)
            self.status.setText("Datei geprüft und gespeichert. Sie wurde nicht geöffnet.")
        self._submit(lambda:client.download_attachment(session,order,meta,confirmed_revision=self.confirmed_revision)
                     if self.confirmed_revision is not None else client.download_attachment(session,order,meta),save)

    def reject(self):
        if self._closing:
            super().reject();return
        if self._busy:return
        if self.unconfirmed and QMessageBox.question(self,"Unbestätigte Anlage",
            "Eine Anlage wurde nicht bestätigt. Dialog schließen? Vor einer erneuten Anlage zuerst den Serverbestand prüfen.",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self.force_close()

    def force_close(self):
        self._closing=True
        self._pending=None;self.items=[];self.session=None;self.revision=None
        self.table.clearContents();self.table.setRowCount(0)
        self.status.clear();self.revision_label.clear()
        super().reject()

