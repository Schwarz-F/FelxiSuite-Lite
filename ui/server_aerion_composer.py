"""Native Aerion composer: private central draft and optional explicit dispatch."""
from copy import deepcopy
from uuid import uuid4
import re
from PySide6.QtCore import QSignalBlocker,Qt
from PySide6.QtWidgets import QDialog,QMessageBox,QVBoxLayout,QPlainTextEdit,QDialogButtonBox,QFileDialog,QListWidgetItem
from services.server_client import ServerError,download_target,save_verified_attachment
from services.server_compose_attachments import ComposeAttachments,allowed as attachment_allowed,prepare_compose_attachment,MAX_FILES,MAX_DRAFT_BYTES
from services.server_compose_send import ComposeSend,ComposeAttachmentSend,attachment_dispatch_allowed,allowed as send_allowed
from core.mail_compose_send import exact_address
from core.mail_compose_draft import draft_data
from ui.aerion_composer import AerionComposer
from ui.server_compose_binding import allowed,draft_service,_account_match,refresh


class ServerAerionComposer(AerionComposer):
    _server_compose=True
    def __init__(self,tab,bound,generation,entries,chosen,record,*,initial_to=None):
        self._tab,self._bound,self._generation=tab,bound,generation
        self._server_accounts=[dict(x) for x in entries];self._record=deepcopy(record)
        self._draft_id=record["id"] if record else str(uuid4());self._revision=record["revision"] if record else 0
        self._pending=None;self._conflict=False;self._ready=False;self._prompt=None;self._delivery_state=record.get("_delivery_state") if record else None;self._send_frozen=self._delivery_state in ("accepted","unknown")
        self._central_files=[];self._attachments_checked=False
        from services.server_mail_contacts import allowed as contacts_allowed
        self._central_contact_picker=contacts_allowed(bound.client,bound.session)
        data=record["data"] if record else {"to":[],"cc":[],"bcc":[],"subject":"","body":""}
        self._baseline=deepcopy(data)
        super().__init__(tab.app,bound,chosen,parent=tab.app,to=initial_to if initial_to is not None and record is None else ", ".join(data["to"]),cc=", ".join(data["cc"]),bcc=", ".join(data["bcc"]),subject=data["subject"],body=data["body"],draft_mode=bool(record),lock_identity=bool(record),security_lock=True,server_accounts=entries)
        self._ready=True;self.setWindowTitle("Privater Serverentwurf · "+bound.firma)
        self.body.textChanged.connect(self._update_actions)
        self.status.setText("Privater Entwurf. Erst speichern; danach private Anlagen möglich. Textversand nur ohne Anlagen." if self._can_read_attachments() else "Privater Textentwurf. Erst speichern, dann Versand prüfen." if self._can_dispatch() else "Nur privater Textentwurf. Kein Versand, keine Anlagen, kein HTML.")
        if self._delivery_state in ("accepted","unknown"):self._show_delivery_state()
        self.files.itemDoubleClicked.connect(self._download_attachment)
        self.files.setToolTip("Doppelklick: ausgewählte Datei sicher speichern, nicht öffnen.")
        self._attachments_checked=not self._attachment_feature() or not self._revision
        self._update_actions()
        if self._can_read_attachments() and self._revision:self._load_attachments()

    def active(self):
        b=self._bound;t=self._tab
        return bool(not self._invalid and t._source.active() and t._source.bound is b and t._generation==self._generation and self.app.session is b.session
                    and self.app._shared_write_preview and allowed(b.client,b.session,write=True))

    def _valid(self):
        if not self.active() or self._busy or self._conflict or self._send_frozen or self._pending:return None
        return self.identity.currentData() if _account_match(self._server_accounts,self.identity.currentData()) else None

    def _update_actions(self,*_):
        if not hasattr(self,"save") or not hasattr(self,"server_delete"):return
        active=self.active()
        ready=active and not self._busy and self._pending is None and not self._conflict and not self._send_frozen
        selected=bool(_account_match(self._server_accounts,self.identity.currentData()))
        dispatch=ready and self._saved_dispatch_data() is not None
        check=self._can_dispatch() and not self._busy and self._pending and self._pending["kind"]=="send"
        self.send.setEnabled(bool(dispatch or check))
        self.send.setText("Versandstatus prüfen" if check else "Senden")
        self.send.setToolTip("Nur Status prüfen; keine Wiederholung." if check else ("Gespeicherten Textentwurf mit An/Cc/Bcc-Empfängern bestätigen und senden." if self._multi_dispatch() else "Gespeicherten Textentwurf mit einem An-Empfänger bestätigen und senden.") if self._can_dispatch() else "Zentraler Versand nicht freigegeben.")
        if self._central_files and self._can_attachment_dispatch() and not check:self.send.setToolTip("Gespeicherten Entwurf und alle geprüften privaten Anlagen ausdrücklich zum Versand bestätigen.")
        if hasattr(self,"_send_shortcut"):self._send_shortcut.setEnabled(bool(dispatch))
        self.save.setEnabled(bool((ready and selected) or (active and not self._busy and self._pending and self._pending["kind"]=="save")))
        self.save.setText("Speicherung erneut prüfen" if self._pending and self._pending["kind"]=="save" else "Entwurf speichern")
        self.server_delete.setVisible(bool(self._revision));self.server_delete.setEnabled(bool((ready and self._revision and self._attachments_checked and not self._central_files) or (active and not self._busy and self._pending and self._pending["kind"]=="delete")))
        self.server_delete.setText("Löschung erneut prüfen" if self._pending and self._pending["kind"]=="delete" else "Entwurf löschen")
        for field in (self.to,self.cc,self.bcc,self.subject,self.body,self.cc_toggle,self.bcc_toggle):field.setEnabled(ready)
        for action in self._kontakt_aktionen:action.setEnabled(ready and self._central_contact_picker)
        self.identity.setEnabled(ready and not self._revision)
        for widget in (self.reply_to,self.reply_toggle,self.security_toggle,self.security,self.rich,self.font_size,self.template,*self._format_tools):widget.setEnabled(False)
        if hasattr(self,"add"):
            attach_ready=ready and self._revision and self._attachments_checked and self._can_write_attachments()
            retry_add=self._can_write_attachments() and not self._busy and self._pending and self._pending["kind"]=="attach"
            retry_remove=self._can_write_attachments() and not self._busy and self._pending and self._pending["kind"]=="remove_attachment"
            self.add.setEnabled(bool(retry_add or (attach_ready and len(self._central_files)<MAX_FILES and sum(x["size"] for x in self._central_files)<MAX_DRAFT_BYTES)))
            self.add.setText("Anlage erneut prüfen" if retry_add else "Datei anhängen")
            self.add.setToolTip("Erst Entwurf speichern. Anlage bleibt privat; kein Versand.")
            self.remove.setVisible(bool(self._central_files or retry_remove));self.remove.setEnabled(bool(retry_remove or (attach_ready and self._selected_attachment())))
            self.remove.setToolTip("Entfernung erneut prüfen" if retry_remove else "Ausgewählte private Anlage entfernen")
            self.files.setEnabled(bool(active and not self._busy and self._pending is None and self._attachments_checked and self._can_read_attachments()))
        self.cancel.setEnabled(not self._busy and (self._pending is None or self._pending["kind"]=="send"))

    def _kontakt_auswahl(self,field):
        from ui.server_contact_binding import pick
        return pick(self,field)

    def _addresses(self,text):
        if not text.strip():return []
        values=[x.strip() for x in re.split("[,;]",text)]
        return values

    def _data(self):
        data={name:self._addresses(getattr(self,name).text()) for name in ("to","cc","bcc")}
        data.update(subject=self.subject.text(),body=self.body.toPlainText().replace("\r\n","\n").replace("\r","\n"))
        if sum(len(data[k]) for k in ("to","cc","bcc"))>50 or len(data["subject"])>500 or len(data["body"])>30000:raise ValueError("Maximal 50 Adressen, 500 Zeichen Betreff und 30000 Zeichen Mailtext.")
        return draft_data(data)

    def _can_dispatch(self):
        return self.active() and send_allowed(self._bound.client,self._bound.session,write=True)

    def _can_attachment_dispatch(self):
        return self.active() and attachment_dispatch_allowed(self._bound.client,self._bound.session,write=True)

    def _show_delivery_state(self):
        if self._delivery_state=="accepted":
            self.setWindowTitle("SMTP angenommen · "+self._bound.firma)
            self.status.setText("SMTP-Server hat die Nachricht angenommen. Zustellung nicht bestätigt. Private Anlagen bleiben als unveränderlicher Beleg erhalten.")
        elif self._delivery_state=="unknown":
            self.setWindowTitle("Versandstatus ungeklärt · "+self._bound.firma)
            self.status.setText("Versandstatus ungeklärt. Entwurf und private Anlagen bleiben gesperrt. Nicht erneut senden.")

    def _multi_dispatch(self):
        return self._can_dispatch() and "central_compose_send_multi" in self._bound.client.features

    def _saved_dispatch_data(self):
        if not self._can_dispatch() or not self._revision or not self._record or not self._attachments_checked or (self._central_files and not self._can_attachment_dispatch()):return None
        try:
            data=self._data()
            if data!=self._baseline or not data["subject"].strip():return None
            if self._multi_dispatch():
                if not any(data[key] for key in ("to","cc","bcc")):return None
            elif len(data["to"])!=1 or data["cc"] or data["bcc"]:return None
            for key in ("to","cc","bcc"):
                for recipient in data[key]:exact_address(recipient)
            return data
        except ValueError:return None

    def _confirm_dispatch(self,preview):
        dlg=QDialog(self);dlg.setWindowTitle("Mailversand ausdrücklich bestätigen")
        layout=QVBoxLayout(dlg);view=QPlainTextEdit();view.setReadOnly(True)
        data=preview["data"]
        recipients="\n".join(f"{label}: {', '.join(data[key]) or '–'}" for key,label in (("to","An"),("cc","Cc"),("bcc","Bcc (Blindkopie; nicht im sichtbaren Mailkopf)")))
        files=""
        if preview.get("attachments"):
            files="\n\nAnlagen (alle ausgewählt, exakt geprüft):\n"+"\n".join(f'{item["filename"]} ({item["size"]} Bytes)' for item in preview["attachments"])
        view.setPlainText(f'Von: {preview["from_label"]} <{preview["from_address"]}>\n{recipients}\nBetreff: {data["subject"]}\n\n{data["body"]}'+files)
        layout.addWidget(view)
        buttons=QDialogButtonBox(QDialogButtonBox.Yes|QDialogButtonBox.No)
        buttons.button(QDialogButtonBox.Yes).setText("Jetzt senden")
        buttons.button(QDialogButtonBox.No).setText("Abbrechen")
        buttons.button(QDialogButtonBox.No).setDefault(True)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);layout.addWidget(buttons)
        dlg.resize(620,440);self._prompt=dlg
        try:return dlg.exec()==QDialog.Accepted
        finally:self._prompt=None;dlg.deleteLater()

    def _send(self):
        if self._pending:
            if self._pending["kind"]=="send":self._dispatch_status()
            return
        ref=self._valid();data=self._saved_dispatch_data()
        if not ref or data is None:return
        account=_account_match(self._server_accounts,ref)
        files=deepcopy(self._central_files);has_files=bool(files)
        service=(ComposeAttachmentSend if has_files else ComposeSend)(self._bound.client,self._bound.session,account)
        ident,revision=self._draft_id,self._revision
        self._busy=True;self._update_actions();self.status.setText("Zentralen Versand prüfen – noch nicht gesendet.")
        def valid():
            return self.active() and self._can_dispatch() and (self._draft_id,self._revision)==(ident,revision) and self.identity.currentData()==ref and self._saved_dispatch_data()==data and self._central_files==files
        def failed(error):
            if not self.active():return
            self._busy=False
            if getattr(error,"status",None) in (409,412):self._conflict=True
            self.status.setText("Versand nicht vorbereitet: "+str(error));self._update_actions()
        def checked(preview):
            if not self.active():return
            if not valid() or preview["data"]!=data or preview["from_address"]!=account["address"] or preview["from_label"]!=account["label"]:
                failed(ServerError("Absender/Entwurf nicht eindeutig bestätigt.",412));return
            if not preview["send_ready"]:
                self._busy=False
                if preview.get("blocked") is not None:
                    self._send_frozen=True
                    self.status.setText("Vorheriger Versand bereits angenommen oder ungeklärt. Entwurf gesperrt; nicht erneut senden.")
                else:self.status.setText("Mailkonto zuerst separat authentifizieren. Nichts gesendet.")
                self._update_actions();return
            if not self._confirm_dispatch(preview) or not valid():
                if self.active():self._busy=False;self.status.setText("Versand abgebrochen. Nichts gesendet.");self._update_actions()
                return
            self._pending={"kind":"send","account":account,"preview":deepcopy(preview),"key":str(uuid4()),"attachments":has_files}
            self._dispatch(service)
        self.app._submit(lambda:service.preflight(ident,revision,files) if has_files else service.preflight(ident,revision),checked,on_error=failed,foreground=False)

    def _dispatch(self,service=None,*,status_only=False):
        if not self.active() or not self._pending or self._pending["kind"]!="send":return
        pending=self._pending;preview=pending["preview"];op=pending["key"]
        service=service or (ComposeAttachmentSend if pending.get("attachments") else ComposeSend)(self._bound.client,self._bound.session,pending["account"])
        self._busy=True;self._update_actions();self.status.setText("Versandstatus wird geprüft." if status_only else "Bestätigte Nachricht wird versendet.")
        def work():
            if status_only:
                receipt=service.receipt(preview["id"],op)
                if receipt["revision"]!=preview["revision"] or receipt["intent_sha256"]!=preview["intent_sha256"]:
                    raise ServerError("Versandstatus nicht eindeutig bestätigt.",uncertain=True)
                return receipt
            return service.send(preview,op,confirmed=True)
        def done(receipt):
            if not self.active() or self._pending is not pending:return
            self._busy=False;self._pending=None
            if receipt["state"]=="accepted":
                self._send_frozen=True;self._baseline=deepcopy(preview["data"])
                self.status.setText("SMTP-Server hat die Nachricht angenommen. Zustellung nicht bestätigt.")
                if pending.get("attachments"):
                    self._delivery_state="accepted";self._show_delivery_state()
                refresh(self._tab,self._bound)
            elif receipt["state"]=="not_sent":
                self._send_frozen=False;self._delivery_state="not_sent";self.status.setText("Nicht gesendet. Vor erneutem Versuch Mailkonto separat authentifizieren und neu bestätigen.")
            else:
                self._send_frozen=True;self._pending=pending
                if pending.get("attachments"):self._delivery_state="unknown";self._show_delivery_state()
                self.status.setText("Versandstatus ungeklärt. Entwurf bleibt gesperrt. Nicht erneut senden.")
            self._update_actions()
        def failed(error):
            if not self.active() or self._pending is not pending:return
            self._busy=False
            # Any failed POST is conservatively ambiguous until exact receipt.
            # No new operation or second POST is offered.
            self.status.setText("Versandstatus nicht eindeutig bestätigt. Nur Status prüfen; nicht erneut senden.")
            self._update_actions()
        self.app._submit(work,done,on_error=failed,foreground=False)

    def _dispatch_status(self):
        if not self._busy and self._pending and self._pending["kind"]=="send" and self._can_dispatch():self._dispatch(status_only=True)
    def _prepare(self,*_):return False
    def _insert_template(self,*_):return False
    def _insert_link(self,*_):return False
    def _format(self,*_):return False
    def _format_size(self,*_):return False
    def _align(self,*_):return False
    def _list_format(self,*_):return False
    def _kontakte(self):return []
    def _attachment_feature(self):
        return "central_compose_attachments" in self._bound.client.features

    def _can_read_attachments(self):
        return self.active() and attachment_allowed(self._bound.client,self._bound.session)

    def _can_write_attachments(self):
        return self._can_read_attachments() and attachment_allowed(self._bound.client,self._bound.session,write=True)

    def _selected_attachment(self):
        item=self.files.currentItem()
        return next((row for row in self._central_files if item and row["id"]==item.data(Qt.UserRole)),None)

    def _files(self):
        # Original composer list, but strictly metadata; never cache/download file bodies.
        if not hasattr(self,"files") or not hasattr(self,"attachment_count"):return
        with QSignalBlocker(self.files):
            self.files.clear()
            for row in self._central_files:
                item=QListWidgetItem(f'{row["filename"]} · {(row["size"]+1023)//1024} KB')
                item.setData(Qt.UserRole,row["id"]);item.setToolTip("Doppelklick zum Speichern")
                self.files.addItem(item)
        self.files.setVisible(bool(self._central_files))
        self.files.setFixedHeight(min(82,max(32,len(self._central_files)*27+6)))
        self.attachment_count.setText(f"{len(self._central_files)} private Anlage(n)" if self._central_files else "")
        self._update_actions()

    def _load_attachments(self):
        if not self._can_read_attachments() or not self._revision or self._busy or self._pending or not _account_match(self._server_accounts,self.identity.currentData()):return
        service=ComposeAttachments(self._bound.client,self._bound.session,_account_match(self._server_accounts,self.identity.currentData()))
        ident,revision=self._draft_id,self._revision
        self._busy=True;self._attachments_checked=False;self._update_actions()
        def valid():return self.active() and self._can_read_attachments() and (self._draft_id,self._revision)==(ident,revision)
        def done(items):
            if not valid():return
            self._busy=False;self._attachments_checked=True;self._central_files=deepcopy(items)
            self.status.setText("Private Anlagen geladen. Textversand nur ohne Anlagen." if items else "Privater Entwurf. Keine Anlagen.")
            if self._delivery_state in ("accepted","unknown"):self._show_delivery_state()
            elif items and self._can_attachment_dispatch():self.status.setText("Private Anlagen geladen. Gespeicherten Entwurf und alle Anlagen ausdrücklich zum Versand bestätigen.")
            self._files()
        def failed(error):
            if not self.active():return
            self._busy=False;self._attachments_checked=False
            if getattr(error,"status",None) in (409,412):self._conflict=True
            self.status.setText("Anlagen nicht eindeutig geladen. Entwurf neu öffnen.");self._update_actions()
        self.app._submit(lambda:service.list(ident,revision),done,on_error=failed,foreground=False)

    def _choose_file(self,title,*,save_name=None):
        dialog=QFileDialog(self,title)
        dialog.setOption(QFileDialog.DontUseNativeDialog,True)
        dialog.setFileMode(QFileDialog.ExistingFile if save_name is None else QFileDialog.AnyFile)
        if save_name is not None:
            dialog.setAcceptMode(QFileDialog.AcceptSave);dialog.setOption(QFileDialog.DontConfirmOverwrite,True);dialog.selectFile(save_name)
        self._prompt=dialog
        try:
            if dialog.exec()!=QDialog.Accepted:return None
            paths=dialog.selectedFiles();return paths[0] if len(paths)==1 else None
        finally:self._prompt=None;dialog.deleteLater()

    def _add(self,*_):
        if self._pending:
            if self._pending["kind"]=="attach":self._retry()
            return
        ref=self._valid()
        if not ref or not self._revision or not self._attachments_checked or not self._can_write_attachments():return
        if len(self._central_files)>=MAX_FILES or sum(x["size"] for x in self._central_files)>=MAX_DRAFT_BYTES:return
        revision=self._revision
        path=self._choose_file("Private Datei anhängen")
        if not path or self._valid()!=ref or revision!=self._revision or not self._can_write_attachments():return
        try:prepared=prepare_compose_attachment(path)
        except (ValueError,ServerError) as error:self.status.setText(str(error));return
        if not self._can_write_attachments() or self._valid()!=ref:return
        self._pending={"kind":"attach","account":_account_match(self._server_accounts,ref),"id":self._draft_id,"revision":revision,"prepared":prepared}
        self._transmit_attachment()

    def _remove(self,*_):
        if self._pending:
            if self._pending["kind"]=="remove_attachment":self._retry()
            return
        ref=self._valid();row=self._selected_attachment()
        if not ref or not row or not self._attachments_checked or not self._can_write_attachments():return
        revision=self._revision
        if not self._ask("Private Anlage entfernen",f'Datei "{row["filename"]}" wirklich aus dem privaten Entwurf entfernen?'):return
        if not self._can_write_attachments() or self._valid()!=ref or self._revision!=revision or self._selected_attachment()!=row:return
        self._pending={"kind":"remove_attachment","account":_account_match(self._server_accounts,ref),"id":self._draft_id,"revision":revision,"attachment_id":row["id"],"key":str(uuid4())}
        self._transmit_attachment()

    def _transmit_attachment(self):
        if not self._can_write_attachments() or self._busy or not self._pending:return
        pending=self._pending;service=ComposeAttachments(self._bound.client,self._bound.session,pending["account"]);baseline=deepcopy(self._baseline)
        self._busy=True;self._update_actions();self.status.setText("Private Anlage wird zentral aktualisiert. Kein Versand.")
        def work():
            result=service.attach(pending["id"],pending["revision"],pending["prepared"]) if pending["kind"]=="attach" else service.remove(pending["id"],pending["revision"],pending["attachment_id"],pending["key"],confirmed=True)
            try:
                record=service.drafts.get(pending["id"]);items=service.list(pending["id"],result["revision"])
                present=next((x for x in items if x["id"]==result["attachment_id"]),None)
                if record["revision"]!=result["revision"] or record["data"]!=baseline:raise ValueError
                if pending["kind"]=="attach":
                    p=pending["prepared"]
                    if not present or (present["filename"],present["size"],present["sha256"])!=(p.filename,p.size,p.digest):raise ValueError
                elif present is not None:raise ValueError
                return record,items
            except Exception as exc:raise ServerError("Anlage nicht eindeutig bestätigt. Identischen Vorgang erneut prüfen.",uncertain=True) from exc
        def done(result):
            if not self.active() or self._pending is not pending:return
            record,items=result;self._pending=None;self._busy=False;self._record=deepcopy(record);self._revision=record["revision"];self._attachments_checked=True;self._central_files=deepcopy(items)
            self.status.setText("Private Anlagen aktualisiert. Kein Versand.");self._files();refresh(self._tab,self._bound)
        def failed(error):
            if not self.active() or self._pending is not pending:return
            self._busy=False
            if not getattr(error,"uncertain",False):
                self._pending=None
                if getattr(error,"status",None) in (409,412):self._conflict=True;self._attachments_checked=False
            self.status.setText("Anlagenänderung ungeklärt. Identischen Vorgang erneut prüfen." if getattr(error,"uncertain",False) else str(error));self._update_actions()
        self.app._submit(work,done,on_error=failed,foreground=False)

    def _read_ref(self):
        if not self.active() or self._busy or self._pending:return None
        return self.identity.currentData() if _account_match(self._server_accounts,self.identity.currentData()) else None

    def _download_attachment(self,*_):
        ref=self._read_ref();row=self._selected_attachment()
        if not ref or not row or not self._attachments_checked or not self._can_read_attachments():return
        revision=self._revision
        path=self._choose_file("Private Anlage speichern",save_name=row["filename"])
        if not path or self._read_ref()!=ref or self._revision!=revision or self._selected_attachment()!=row:return
        try:target=download_target(path)
        except ServerError as error:self.status.setText(str(error));return
        if target is not None and not self._ask("Datei ersetzen","Vorhandene gewählte Zieldatei wirklich ersetzen?"):return
        if self._read_ref()!=ref or self._revision!=revision or self._selected_attachment()!=row or not self._can_read_attachments():return
        service=ComposeAttachments(self._bound.client,self._bound.session,_account_match(self._server_accounts,ref))
        ident=self._draft_id
        self._busy=True;self._update_actions();self.status.setText("Private Datei wird geprüft.")
        def valid():return self.active() and self._can_read_attachments() and (self._draft_id,self._revision)==(ident,revision)
        def done(content):
            if not valid():return
            self._busy=False
            try:save_verified_attachment(path,content,target);self.status.setText("Geprüfte private Datei gespeichert.")
            except ServerError as error:self.status.setText(str(error))
            self._update_actions()
        def failed(error):
            if not self.active():return
            self._busy=False;self.status.setText(str(error));self._update_actions()
        self.app._submit(lambda:service.download(ident,revision,row),done,on_error=failed,foreground=False)

    def _add_paths(self,*_):return False
    def _rich_changed(self,on):
        if hasattr(self,"body"):self.body.setAcceptRichText(False)
    def dragEnterEvent(self,event):event.ignore()
    def dropEvent(self,event):event.ignore()

    def _save(self):
        if self._pending:
            if self._pending["kind"]=="save":self._retry()
            return
        ref=self._valid()
        if not ref:return
        try:data=self._data()
        except ValueError as exc:self.status.setText(str(exc));return
        account=_account_match(self._server_accounts,ref)
        if self._revision and self._record and data==self._baseline:self.status.setText("Unveränderter privater Entwurf - nichts versendet.");return
        self._pending={"kind":"save","account":account,"id":self._draft_id,"revision":self._revision,"data":data,"key":str(uuid4())};self._transmit()

    def _ask(self,title,text):
        dlg=QMessageBox(self);dlg.setWindowTitle(title);dlg.setTextFormat(Qt.PlainText);dlg.setText(text);dlg.setStandardButtons(QMessageBox.Yes|QMessageBox.No);dlg.setDefaultButton(QMessageBox.No)
        self._prompt=dlg
        try:return dlg.exec()==QMessageBox.Yes
        finally:self._prompt=None;dlg.deleteLater()

    def _delete_saved(self,*_):
        if self._pending:
            if self._pending["kind"]=="delete":self._retry()
            return
        ref=self._valid()
        if not self._revision or not ref or not self._attachments_checked or self._central_files:return
        if not self._ask("Privaten Entwurf löschen","Diesen gespeicherten privaten Entwurf wirklich löschen? Nicht gespeicherte Änderungen gehen verloren.") or self._valid()!=ref:return
        self._pending={"kind":"delete","account":_account_match(self._server_accounts,ref),"id":self._draft_id,"revision":self._revision,"key":str(uuid4())};self._transmit()

    def _retry(self):
        if not self.active() or self._busy or not self._pending:return
        if self._ask("Unbestätigter Vorgang","Dieselbe Änderung mit identischer Vorgangs-ID erneut überprüfen?") and self.active():
            if self._pending and self._pending["kind"] in ("attach","remove_attachment"):self._transmit_attachment()
            else:self._transmit()

    def _transmit(self):
        if not self.active() or self._busy or not self._pending:return
        pending=self._pending;b=self._bound;service=draft_service(b,pending["account"])
        self._busy=True;self._update_actions();self.status.setText("Privater Entwurf wird zentral aktualisiert. Kein Versand.")
        def work():
            if pending["kind"]=="delete":
                return service.delete(pending["id"],pending["revision"],pending["key"]),None
            receipt=service.save(pending["id"],pending["revision"],pending["data"],pending["key"])
            try:
                record=service.get(pending["id"])
                if record["revision"]!=receipt["revision"] or record["data"]!=pending["data"]:raise ValueError("Entwurfsstand nicht eindeutig bestätigt.")
                return receipt,record
            except Exception as exc:raise ServerError("Speicherung nicht eindeutig bestätigt. Identischen Vorgang erneut prüfen.",uncertain=True) from exc
        def done(result):
            if not self.active() or self._pending is not pending:return
            receipt,record=result;self._pending=None;self._busy=False
            if pending["kind"]=="delete":
                self._revision=0;self._baseline={};self.status.setText("Privater Entwurf gelöscht. Nichts versendet.")
                refresh(self._tab,b);self.invalidate();return
            self._record=deepcopy(record);self._revision=record["revision"];self._baseline=deepcopy(record["data"]);self.status.setText("Privater Serverentwurf gespeichert. Nichts versendet.")
            self._attachments_checked=not self._attachment_feature()
            self._update_actions();refresh(self._tab,b)
            if self._can_read_attachments():self._load_attachments()
        def failed(error):
            if not self.active() or self._pending is not pending:return
            self._busy=False
            if not getattr(error,"uncertain",False):
                self._pending=None
                if getattr(error,"status",None) in (409,412):self._conflict=True
            self.status.setText("Vorgang nicht eindeutig bestätigt. Identischen Vorgang erneut prüfen." if getattr(error,"uncertain",False) else str(error))
            self._update_actions()
        self.app._submit(work,done,on_error=failed,foreground=False)

    def reject(self):
        if self._invalid:QDialog.reject(self);return
        if self._busy:return
        if self._pending:
            if self._pending["kind"]!="send":return
            if self._ask("Ungeklärter Versand","Statusprüfung schließen? Die Nachricht nicht erneut senden. Der Server behält seinen Versandstatus."):self.invalidate()
            return
        try:dirty=self._data()!=self._baseline
        except ValueError:dirty=True
        if dirty and not self._ask("Entwurf schließen","Ungespeicherte Eingaben verwerfen?"):return
        self.invalidate()

    def closeEvent(self,event):
        if self._invalid:super().closeEvent(event);return
        event.ignore();self.reject()

    def suspend(self):self.invalidate()
    def invalidate(self):
        if self._invalid:return
        self._invalid=True;self._scope_cancel.set();
        if self._prompt is not None:self._prompt.reject()
        if self._kontakt_dialog is not None:self._kontakt_dialog.reject()
        self._pending=None;self._record=None;self._baseline={};self._server_accounts=[];self._central_files=[];self._attachments_checked=False
        self.files.clear();self.attachment_count.clear()
        for field in (self.to,self.cc,self.bcc,self.reply_to,self.subject,self.body,self.identity):
            with QSignalBlocker(field):field.clear()
        self.status.clear();QDialog.reject(self)
