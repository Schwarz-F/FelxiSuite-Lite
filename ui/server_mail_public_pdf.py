"""Original Aerion attachment action: explicit private link or public PDF.

Exact server-verified bytes, original VorgangAuswahlDialog, no local files,
external fetch, direct mail send or document issuance.
"""
from uuid import uuid4
from PySide6.QtCore import Qt,QBuffer,QByteArray,QIODevice,QSignalBlocker
from PySide6.QtWidgets import QDialog,QMessageBox,QVBoxLayout,QHBoxLayout,QLabel,QPushButton
from services.server_mail_public_pdf import MailPublicPDF,allowed
from services.server_mail_associations import valid_id
from services.server_client import ServerError


def _account(tab,row):
    entry=tab._entries.get(row["account"]) if row else None
    return dict(entry.account) if entry else None


def _current(tab):
    if (not tab._source.active() or not tab.app._shared_write_preview or tab.app._busy or tab.app._modal_depth or tab._list_active or tab._read_active or tab._seen_active
            or getattr(tab,"_server_association_busy",False) or tab._server_attachment_busy or not tab.isVisible()):return None
    row=tab._row();bound=tab._source.bound
    if not row or row.get("_server_history_page") or row.get("folder")!="INBOX" or not tab._message or tab._server_displayed_key!=tab._row_key(row):return None
    selected=tab._selected_rows()
    if len(selected)!=1 or tab._row_key(selected[0])!=tab._row_key(row):return None
    account=_account(tab,row)
    if tab.app.session is not bound.session or not allowed(bound.client,bound.session,write=True):return None
    try:service=MailPublicPDF(bound.client,bound.session,row,account)
    except (ValueError,TypeError,KeyError,ServerError):return None
    return row,account,bound,service


def can_attach(tab):
    current=_current(tab)
    if not current:return False
    pending=getattr(tab,"_server_public_pending",None)
    return not pending or pending["bound"] is current[2] and pending["key"]==tab._row_key(current[0]) and pending["account"]==current[1]


def _orders(bound):
    client,session=bound.client,bound.session
    records,truncated=client.list(session,"order-drafts")
    if truncated:raise ServerError("Zu viele Auftragsentwürfe für vollständigen Picker.")
    rows=[];seen=set()
    for row in records:
        if type(row) is not dict or set(row)!={"id","revision","data"} or type(row["data"]) is not dict or row["data"].get("status")!="draft":raise ServerError("Ungültiger Auftragsentwurf.")
        ident,revision=row["id"],row["revision"]
        if not valid_id(ident) or ident in seen or type(revision) is not int or not 1<=revision<2**63:raise ServerError("Ungültige Auftragsentwurfsauswahl.")
        seen.add(ident);data=row["data"];name=data["customer_snapshot"]["name"]
        if type(name) is not str or not name.strip():raise ServerError("Ungültiger Auftragsentwurf.")
        rows.append({"id":ident,"typ":"Auftragsentwurf","name":name,"nummer":"","status":"Entwurf","_revision":revision})
    return rows


class PublicMailPDFDialog(QDialog):
    def __init__(self,parent,content,target):
        super().__init__(parent);self.setWindowTitle("Öffentliche E-Mail-Anlage - PDF prüfen")
        from ui.sizing import fit_to_screen
        from ui.native_pdf_view import native_pdf_view
        lay=QVBoxLayout(self)
        self.heading=QLabel("Auftragsentwurf: "+target["name"]+" | Revision "+str(target["_revision"]))
        self.heading.setWordWrap(True);self.heading.setTextFormat(Qt.PlainText);lay.addWidget(self.heading)
        self.note=QLabel("Der geprüfte Mailtext wird als tatsächliche PDF-Datei in die Anlagenliste übernommen; diese Datei ist für eine spätere Weitergabe bestimmt. Links sind sichtbar entfernt; BCC, Bilder, HTML und MIME-Dateien sind nicht enthalten. Dieser Pilot versendet nichts und stellt keine Dokumente aus.")
        self.note.setWordWrap(True);lay.addWidget(self.note)
        self.document,self.view=native_pdf_view(self);lay.addWidget(self.view,1)
        self.buffer=QBuffer(self);self.buffer.setData(QByteArray(content))
        self._closed=False
        if not self.buffer.open(QIODevice.ReadOnly):
            self.clear_preview();raise ValueError("PDF-Vorschau konnte nicht geladen werden.")
        status=self.document.load(self.buffer);ok=getattr(self.document.Error,"None_",None)
        if (status is not None and ok is not None and status!=ok) or self.document.pageCount()<1:
            self.clear_preview();raise ValueError("PDF-Vorschau konnte nicht geladen werden.")
        row=QHBoxLayout();row.addStretch()
        self.cancel=QPushButton("Abbrechen");self.cancel.setProperty("class","secondary");self.cancel.setDefault(True);self.cancel.clicked.connect(self.reject);row.addWidget(self.cancel)
        self.confirm=QPushButton("Als öffentliche PDF-Anlage hinzufügen");self.confirm.setAutoDefault(False);self.confirm.clicked.connect(self.accept);row.addWidget(self.confirm)
        lay.addLayout(row);fit_to_screen(self,900,740,min_w=500,min_h=420)

    def clear_preview(self):
        if self._closed:return
        self._closed=True;self.document.close();self.buffer.close();self.buffer.setData(QByteArray());self.heading.clear();self.note.clear()


def clear(tab):
    dialog=getattr(tab,"_server_public_dialog",None)
    tab._server_public_dialog=None;tab._server_public_pending=None
    if dialog is not None:
        if isinstance(dialog,PublicMailPDFDialog):dialog.clear_preview()
        if hasattr(dialog,"_vorgaenge"):
            dialog._vorgaenge=[];dialog.selected=None
            with QSignalBlocker(dialog.tree):dialog.tree.clear()
            dialog.e_search.clear()
        dialog.reject()


def attach(tab):
    current=_current(tab)
    if not current or not can_attach(tab):return False
    row,account,bound,service=current;key=tab._row_key(row)
    generation=tab._generation;serial=tab._read_serial
    def valid():
        return bool(tab._source.active() and tab.app._shared_write_preview and tab.app.session is bound.session and tab._source.bound is bound and tab._generation==generation and tab._read_serial==serial
                    and tab.isVisible() and len(tab._selected_rows())==1 and tab._row_key(tab._selected_rows()[0])==key and tab._row_key(tab._row())==key and tab._server_displayed_key==key and _account(tab,tab._row())==account
                    and allowed(bound.client,bound.session,write=True))
    def settle():
        if tab._source.active() and tab._source.bound is bound and tab._generation==generation:
            tab._server_association_busy=False;tab._buttons();tab.app._drain_live_refresh()
    def modal(dlg):
        tab._server_public_dialog=dlg;tab.app._modal_depth+=1;tab.app._update_controls()
        try:return dlg.exec()
        finally:
            tab._server_public_dialog=None;tab.app._modal_depth-=1;tab.app._update_controls()
    def failed(error):
        if valid():tab.status.setText(str(error))
        settle()
    def commit(pending):
        if not valid():settle();return
        tab._server_public_pending=pending
        tab.status.setText("Bestätigte öffentliche PDF-Anlage wird zentral hinzugefügt.")
        def saved(result):
            if tab._source.active() and tab._source.bound is bound and generation==tab._generation:
                tab._server_public_pending=None
                if valid():tab.status.setText("Öffentliche PDF-Anlage gespeichert (Entwurfsrevision "+str(result["revision"])+"). Nichts versendet.")
                tab.app._pending_refresh.add("order-drafts")
            settle()
        def write_failed(error):
            if tab._source.active() and tab._source.bound is bound and generation==tab._generation:
                if not getattr(error,"uncertain",False):tab._server_public_pending=None
                if valid():tab.status.setText("Speicherung nicht eindeutig bestätigt. Dieselbe Nachricht auswählen und Als Anhang erneut aufrufen." if getattr(error,"uncertain",False) else str(error))
            settle()
        tab.app._submit(lambda:service.attach(pending["preview"],pending["target"]["id"],pending["target"]["_revision"],pending["attachment"],pending["operation"],confirmed_public=True),saved,on_error=write_failed,foreground=False)

    pending=getattr(tab,"_server_public_pending",None)
    if pending:
        tab._server_association_busy=True;tab._buttons()
        dlg=QMessageBox(tab);dlg.setWindowTitle("Unbestätigte Anlage");dlg.setText("Dieselbe bereits bestätigte PDF-Anlage mit identischer Vorgangs-ID erneut überprüfen?")
        dlg.setStandardButtons(QMessageBox.Yes|QMessageBox.No);dlg.setDefaultButton(QMessageBox.No)
        try:approved=modal(dlg)==QMessageBox.Yes
        finally:dlg.deleteLater()
        if approved and valid():commit(pending);return True
        settle();return False
    from ui.server_mail_association_binding import can_link,assign
    private=can_link(tab)
    tab._server_association_busy=True;tab._buttons()
    dlg=QMessageBox(tab);dlg.setWindowTitle("Sichtbarkeit der E-Mail-Anlage");dlg.setTextFormat(Qt.PlainText)
    dlg.setText("Wie soll die Nachricht zugeordnet werden?")
    dlg.setInformativeText("Intern: private Zuordnung zum Kunden oder Vorgang; keine öffentliche Datei. Öffentlich: geprüfter Mailtext als PDF im Auftragsentwurf. Die Originalanhänge selbst werden nicht kopiert.")
    intern=dlg.addButton("Intern (private Zuordnung)",QMessageBox.AcceptRole);intern.setEnabled(private)
    public=dlg.addButton("Öffentlich (PDF)",QMessageBox.ActionRole)
    cancel=dlg.addButton("Abbrechen",QMessageBox.RejectRole);dlg.setDefaultButton(intern if private else cancel)
    try:modal(dlg);choice=dlg.clickedButton()
    finally:dlg.deleteLater()
    if not valid():settle();return False
    if choice is intern and private:
        settle();return assign(tab)
    if choice is not public:settle();return False
    tab.status.setText("Verfügbare Auftragsentwürfe werden geladen.")
    def picked(rows):
        if not valid():settle();return
        if not rows:tab.status.setText("Keine unbestätigten zentralen Auftragsentwürfe verfügbar.");settle();return
        from ui.auswahl_dialoge import VorgangAuswahlDialog
        dlg=VorgangAuswahlDialog(rows,titel="Öffentliche E-Mail-Anlage - Auftragsentwurf auswählen",parent=tab)
        try:
            accepted=modal(dlg)==QDialog.Accepted
            selected=dlg.selected if accepted else None
            target=next((r for r in rows if selected and r["id"]==selected["id"]),None)
        finally:
            dlg._vorgaenge=[];dlg.selected=None
            with QSignalBlocker(dlg.tree):dlg.tree.clear()
            dlg.e_search.clear();dlg.deleteLater()
        if not target or not valid():settle();return
        tab.status.setText("Geprüfte Mail-PDF-Vorschau wird vorbereitet.")
        def previewed(preview):
            if not valid():settle();return
            try:dialog=PublicMailPDFDialog(tab,service.preview_bytes(preview),target)
            except (ValueError,TypeError,KeyError,RuntimeError) as exc:failed(exc);return
            try:accepted=modal(dialog)==QDialog.Accepted
            finally:dialog.clear_preview();dialog.deleteLater()
            if not accepted or not valid():settle();return
            commit({"bound":bound,"key":key,"account":account,"preview":preview,"target":target,"attachment":str(uuid4()),"operation":str(uuid4())})
        tab.app._submit(service.preview,previewed,on_error=failed,foreground=False)
    tab.app._submit(lambda:_orders(bound),picked,on_error=failed,foreground=False)
    return True
