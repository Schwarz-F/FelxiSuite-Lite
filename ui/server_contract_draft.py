"""Central ordinary contract drafts in the original native DokumentEditor.

Uses the same contract field widgets, VertragsangabenEditor and
VertragsklauselnEditor. No document number, output, local profile or PDF path.
"""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QComboBox,QDialog,QFormLayout,QGroupBox,QHBoxLayout,QLabel,QLineEdit,QPlainTextEdit,QPushButton,QTabWidget,QVBoxLayout,QWidget
from application.order_draft_data_source import _pick_records
from core.contract_draft_fields import CONTRACT_TYPES,EDITABLE,checked_command,checked_snapshot
from services.server_contract_drafts import ContractDraftsClient,allowed
from services.server_client import ServerError
from ui.vertragsangaben_editor import VertragsangabenEditor
from ui.vertragsklauseln_editor import VertragsklauselnEditor
from integrations.reportlab_designer.vendor import vertrags_demo,vertragsbausteine
from ui.dokument_auftragsvertrag_mixin import vertragsfeld_widget
from ui.sizing import wrap_in_scroll,fit_to_screen


class ContractContext:
    def __init__(self,client,session,record,customers,profile,*,editable):
        if not allowed(client,session,write=editable):raise PermissionError('Vertragsentwürfe nicht freigegeben.')
        self.client,self.session,self.editable=client,session,bool(editable)
        if record and ((record.get('tenant_id'),record.get('company_id'))!=(session.tenant_id,session.company_id) or type(record.get('revision')) is not int or record['revision']<1):
            raise PermissionError('Vertragsentwurf gehört nicht zur aktuellen Firmenrevision.')
        self.ident=record['id'] if record else str(uuid4());self.revision=record['revision'] if record else 0
        self.data=deepcopy(checked_snapshot(record['data'])) if record else {}
        if editable:
            if (not isinstance(profile,dict) or (profile.get('tenant_id'),profile.get('company_id'))!=(session.tenant_id,session.company_id)
                    or type(profile.get('revision')) is not int or profile['revision']<1 or not profile.get('data',{}).get('name')):
                raise ValueError('Firmenprofil nicht eingerichtet oder nicht eindeutig.')
            self.customers=_pick_records(customers);self.company_revision=profile['revision'];self.profile=deepcopy(profile['data'])
            if not self.customers:raise ValueError('Keine aktiven zentralen Kunden verfügbar.')
            self.customer_data={(r['id'],r['revision']):deepcopy(r['data']) for r in customers if (r['id'],r['revision']) in self.customers}
        else:
            ref=(self.data['customer_id'],self.data['customer_revision']);snapshot=self.data['customer_snapshot']
            self.customers={ref:(snapshot['kundennr'],snapshot['name'])};self.customer_data={ref:snapshot}
            self.company_revision=self.data['company_profile_revision'];self.profile=deepcopy(self.data['company_profile_snapshot'])

    def valid_host(self,app):
        return bool(app.session is self.session and app.client is self.client and app._resource=='order-drafts' and app._shared_ui
                    and (not self.editable or app._shared_write_preview) and allowed(self.client,self.session,write=self.editable))

    def command(self,typ,ref,values,recipient,angaben,klauseln):
        if not self.editable or ref not in self.customers:raise ValueError('Bitte einen aktuell freigegebenen Kunden auswählen.')
        if self.revision and typ!=self.data['typ']:raise ValueError('Vertragsart eines gespeicherten Entwurfs bleibt unverändert.')
        source=self.data.get('source_order')
        return checked_command({'typ':typ,'customer_id':ref[0],'customer_revision':ref[1],'company_revision':self.company_revision,
                                'werte':values,'empfaenger':recipient,'angaben':angaben,'klauseln':klauseln,
                                'source_order':{k:source[k] for k in ('id','revision')} if source else None})


def _field_values(editor):
    keys=(*EDITABLE,*(("titel",) if editor._vertragsart.currentData()=='Eigener Vertrag' else ()))
    return {key:editor.vertragsfelder[key].toPlainText() if key=='leistung' else editor.vertragsfelder[key].text() for key in keys}


def build(editor,context):
    editor._server_draft_context=context;editor.data={}
    data=context.data;values=data.get('werte',{})
    editor.setWindowTitle('Vertrag (Entwurf) '+('bearbeiten' if context.editable and context.revision else 'erstellen' if context.editable else 'anzeigen'))
    editor.setModal(True);outer=QVBoxLayout(editor);outer.setContentsMargins(8,8,8,8);outer.setSpacing(8)
    editor._contract_tabs=QTabWidget(editor);outer.addWidget(editor._contract_tabs,1)
    page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(4,4,4,4);layout.setSpacing(6)
    editor.gb_k=QGroupBox('Auftragsdaten');head=QFormLayout(editor.gb_k);layout.addWidget(editor.gb_k)
    editor.auftragsart=QComboBox();editor.auftragsart.addItem('Vertrag');editor.auftragsart.setEnabled(False);head.addRow('Auftragsart:',editor.auftragsart)
    editor._vertragsart=QComboBox();editor._vertragsart.setAccessibleName('Vertragsart')
    for typ in CONTRACT_TYPES:editor._vertragsart.addItem('Dienstleistung' if typ=='Dienstleistungsvertrag' else typ,typ)
    editor._vertragsart.setCurrentIndex(max(0,editor._vertragsart.findData(data.get('typ'))));editor._vertragsart.setEnabled(context.editable and not context.revision)
    head.addRow('Vertragsart:',editor._vertragsart)
    firm=QLabel(context.profile.get('name',''));firm.setTextFormat(Qt.PlainText);firm.setWordWrap(True);head.addRow('Unternehmen:',firm)
    if context.revision and context.company_revision!=data['company_profile_revision']:
        firm.setToolTip(f"Firmenprofilrevision {context.company_revision}; gespeicherte Revision {data['company_profile_revision']}. Beim erneuten Speichern wird der aktuelle Firmenstand verwendet.")
    editor.gb_e=QGroupBox('Empfänger');recipientform=QFormLayout(editor.gb_e);layout.addWidget(editor.gb_e)
    editor.customer=editor.name_combo=editor._server_picker(context.customers,(data.get('customer_id'),data.get('customer_revision')),data.get('customer_snapshot'))
    editor.customer.setAccessibleName('Kunde für Vertragsentwurf');editor.customer.setEnabled(context.editable);recipientform.addRow('Kunde:',editor.customer)
    editor._contract_address=QLabel('');editor._contract_address.setTextFormat(Qt.PlainText);editor._contract_address.setWordWrap(True);recipientform.addRow('Anschrift:',editor._contract_address)
    editor.vertrags_email=QLineEdit(data.get('empfaenger',''));editor.vertrags_email.setMaxLength(320);editor.vertrags_email.setReadOnly(not context.editable);recipientform.addRow('E-Mail:',editor.vertrags_email)
    editor.vertragsfelder={};leistung=QGroupBox('Leistung und Konditionen');form=QFormLayout(leistung);layout.addWidget(leistung)
    for key,label,_,pflicht in vertrags_demo.VERTRAGSFELDER:
        if key not in (*EDITABLE,'titel'):continue
        field=vertragsfeld_widget(key,label,page);editor.vertragsfelder[key]=field
        if key=='leistung':field.setPlainText(values.get(key,''))
        else:field.setText(values.get(key,''))
        field.setReadOnly(not context.editable)
        for action in (field.actions() if isinstance(field,QLineEdit) else []):action.setEnabled(context.editable)
        (head if key=='titel' else form).addRow(label+(' *' if pflicht else '')+':',field)
    previous_email=[data.get('empfaenger','')]
    def refresh_customer(*_):
        c=editor._server_draft_context
        info=c.customer_data.get(editor.customer.currentData(),{}) if c else {}
        lines=[info.get('name2'),info.get('adresszusatz'),info.get('strasse'),' '.join(filter(None,(info.get('plz'),info.get('ort')))),info.get('land')]
        editor._contract_address.setText('\n'.join(filter(None,lines)))
        if c and c.editable:
            proposed=info.get('email','')
            if editor.vertrags_email.text() in ('',previous_email[0]):
                editor.vertrags_email.setText(proposed);previous_email[0]=proposed
    editor.customer.currentIndexChanged.connect(refresh_customer)
    if context.revision:
        # Read/edit the stored recipient exactly; only later explicit customer
        # selections may populate an address.
        with QSignalBlocker(editor.vertrags_email):refresh_customer();editor.vertrags_email.setText(data.get('empfaenger',''))
    else:refresh_customer()
    layout.addStretch();editor._contract_tabs.addTab(wrap_in_scroll(page),'Allgemein')
    editor._vertragsklauseln_editor=VertragsklauselnEditor(bausteine_laden=lambda:vertragsbausteine.BAUSTEINE)
    editor._vertragsklauseln_editor.laden(data.get('klauseln',[]));editor._vertragsklauseln_editor.setEnabled(context.editable)
    editor._contract_tabs.addTab(wrap_in_scroll(editor._vertragsklauseln_editor),'Klauseln')
    editor._vertragsangaben_editor=VertragsangabenEditor(werte=lambda:_field_values(editor),profil=lambda:editor._server_draft_context.profile if editor._server_draft_context else {},vertragstyp=lambda:editor._vertragsart.currentData() or '')
    if context.revision:editor._vertragsangaben_editor.laden(data.get('angaben',{}))
    editor._vertragsangaben_editor.setEnabled(context.editable)
    editor._contract_tabs.addTab(editor._vertragsangaben_editor,'Vertragsangaben')
    def typ_changed(*_):
        head.setRowVisible(editor.vertragsfelder['titel'],editor._vertragsart.currentData()=='Eigener Vertrag')
        editor._vertragsangaben_editor.hinweise_anzeigen()
    editor._vertragsart.currentIndexChanged.connect(typ_changed);typ_changed()
    for field in editor.vertragsfelder.values():field.textChanged.connect(editor._vertragsangaben_editor.hinweise_anzeigen)
    editor.error=QLabel('');editor.error.setTextFormat(Qt.PlainText);editor.error.setWordWrap(True);editor.error.hide();outer.addWidget(editor.error)
    footer=QHBoxLayout();status=QLabel('Unverbindlicher Vertragsentwurf – keine Nummer oder verbindliche Ausgabe');status.setWordWrap(True);footer.addWidget(status,1)
    editor.btn_cancel=QPushButton('Abbrechen' if context.editable else 'Schließen');editor.btn_cancel.setProperty('class','secondary');editor.btn_cancel.clicked.connect(editor.reject);footer.addWidget(editor.btn_cancel)
    editor.btn_ok=QPushButton('Entwurf speichern');editor.btn_ok.setVisible(context.editable);editor.btn_ok.clicked.connect(editor.accept);footer.addWidget(editor.btn_ok);outer.addLayout(footer)
    fit_to_screen(editor,900,740,min_w=500,min_h=430)


def accept(editor):
    c=editor._server_draft_context
    if c is None or not c.valid_host(editor.app):editor.force_close_server_draft();return
    if not c.editable:editor.reject();return
    try:
        editor.data=c.command(editor._vertragsart.currentData(),editor.customer.currentData(),_field_values(editor),editor.vertrags_email.text(),editor._vertragsangaben_editor.daten(),editor._vertragsklauseln_editor.daten())
    except (ValueError,TypeError) as exc:editor.error.setText(str(exc));editor.error.show();return
    QDialog.accept(editor)


def clear(editor):
    editor._server_draft_context=None;editor.data.clear()
    # Clear nested protected data before rejection/deferred destruction.
    for child in editor.findChildren(QDialog):
        if child.isVisible():QDialog.reject(child)
    editor._vertragsklauseln_editor.laden([])
    for widget in editor.findChildren(QLineEdit)+editor.findChildren(QPlainTextEdit)+editor.findChildren(QComboBox)+editor.findChildren(QLabel):
        with QSignalBlocker(widget):widget.clear()
    QDialog.reject(editor)


def can_open(win,*,edit):
    source=win._shared_sources.get('order-drafts')
    return bool(source and source.loaded and source.allow_contracts and win._resource=='order-drafts' and not win._busy and not win._modal_depth
                and win._pending_write is None and win._shared_saved_number is None and win.tabs.currentWidget() is win.server_order_documents_page()
                and (not edit or win._shared_write_preview) and allowed(win.client,win.session,write=edit))


def open_dialog(win,selected=None,*,edit=True):
    if not can_open(win,edit=edit) or selected is None and not edit:return
    session=win.session;generation=win._generation
    def current():
        return generation==win._generation and session is win.session and can_open(win,edit=edit) and (selected is None or win._active_order_view().server_contract_selection()==selected)
    def load():
        record=ContractDraftsClient(win.client,session).read(selected['id']) if selected else None
        if not edit:return record,None,None
        customers,more=win.client.list(session,'customers')
        if more:raise ServerError('Zu viele Kunden für den vollständigen Picker.')
        return record,customers,win.client.company_profile(session)
    def done(result):
        if not current():return
        record,customers,profile=result
        if selected is not None and (not record or record['revision']!=selected['revision'] or record['id']!=selected['id']):win.status.setText('Vertragsentwurf geändert. Bitte aktualisieren.');return
        from ui.dokument_editor import DokumentEditor
        try:
            context=ContractContext(win.client,session,record,customers,profile,editable=edit)
            dialog=DokumentEditor(win,'Bestellung',parent=win,data_context='server',server_contract=context)
        except (ValueError,TypeError,KeyError,PermissionError) as exc:win.status.setText(str(exc));return
        win._draft_editor=dialog;win._modal_depth+=1;win._update_controls()
        try:accepted=dialog.exec()==QDialog.Accepted;values=deepcopy(dialog.data) if accepted else {}
        finally:win._draft_editor=None;win._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
        if not current():return
        if accepted and edit:
            win._pending_write={'resource':'contract-draft','ident':context.ident,'revision':context.revision,'data':values,'key':str(uuid4()),'in_flight':False}
            win._send_pending()
        else:win._update_controls();win._drain_live_refresh()
    win._submit(load,done)
