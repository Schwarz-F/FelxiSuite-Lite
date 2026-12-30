"""Central Reiseplanung in the native DokumentEditor and original option panels."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QComboBox,QDialog,QFormLayout,QGroupBox,QHBoxLayout,QLabel,QLineEdit,QPlainTextEdit,QPushButton,QTabWidget,QVBoxLayout,QWidget,QCheckBox
from application.order_draft_data_source import _pick_records
from core.travel_draft_fields import GENERAL,HOTEL_FIELDS,HOTEL_OPTIONS,EXTRA_OPTIONS,checked_command,checked_snapshot,MAX_SLOTS
from core.reiseoptionen import hotel_felder,hotel_preisansicht
from core.reisezusatzleistungen import standard_leistungsfelder
from core.reisegesamtpreis import gesamtkalkulation
from ui.reiseoptionen_panel import HoteloptionenPanel
from ui.reisezusatzleistungen_panel import ReisezusatzleistungenPanel
from ui.sizing import wrap_in_scroll,fit_to_screen
from services.server_travel_drafts import TravelDraftsClient,allowed
from services.server_client import ServerError

class TravelContext:
    def __init__(self,client,session,record,customers,profile,*,editable,provider_lists=None):
        if not allowed(client,session,write=editable):raise PermissionError('Reiseplanungsentwürfe nicht freigegeben.')
        self.client,self.session,self.editable=client,session,bool(editable)
        self.provider_cfg={}
        if editable and 'travel_provider_lists' in client.features:
            from services.server_travel_provider_lists import TravelProviderLists
            # Fail closed: no local or bundled substitute after a failed central load.
            checked=TravelProviderLists(client,session)._checked(provider_lists)
            self.provider_cfg={'reise_anbieter_vorschlaege':deepcopy(checked['data'])}

        if record and ((record.get('tenant_id'),record.get('company_id'))!=(session.tenant_id,session.company_id) or type(record.get('revision')) is not int or record['revision']<1):
            raise PermissionError('Reiseplanungsentwurf gehört nicht zur aktuellen Firmenrevision.')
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

    def command(self, ref, values):
        if not self.editable or ref not in self.customers:raise ValueError('Bitte einen aktuell freigegebenen Kunden auswählen.')
        return checked_command({'customer_id':ref[0],'customer_revision':ref[1],'company_revision':self.company_revision,'werte':values})

def values(editor):
    out={}
    for key,w in editor._formular_widgets.items():
        if isinstance(w,QCheckBox):v=w.isChecked()
        elif isinstance(w,QComboBox):v=w.currentText()
        elif isinstance(w,QPlainTextEdit):v=w.toPlainText()
        else:v=w.text()
        out[key]=v
    out['reise.hotel_ids']=editor._hotel_panel.state()
    out['reise.leistungs_ids']=editor._leistungen_panel.state()
    return out


def changed(editor):
    if getattr(editor,'_travel_loading',True) or editor._server_draft_context is None:return
    vals=values(editor)
    editor._hotel_panel.refresh_prices(vals)
    # The server also canonicalizes nights from actual dates. Make the native
    # computed value visible immediately; never leave an old calculated number
    # looking like an explicitly entered manual rate after dates are removed.
    for ident in editor._hotel_panel.ids:
        w=editor._formular_widgets.get(f'hotel{ident}.naechte')
        if not isinstance(w,QLineEdit):continue
        nights,_,_=hotel_preisansicht(vals,ident)
        with QSignalBlocker(w):
            if nights is not None:
                w.setText(str(nights));w._travel_calculated_nights=True
            elif getattr(w,'_travel_calculated_nights',False):
                w.clear();w._travel_calculated_nights=False
            w.setReadOnly(nights is not None or not editor._server_draft_context.editable)
        vals[f'hotel{ident}.naechte']=w.text()
    count=len(editor._hotel_panel.ids)+len(editor._leistungen_panel.ids)
    for panel in (editor._hotel_panel,editor._leistungen_panel):
        panel.add.setEnabled(editor._server_draft_context.editable and count<MAX_SLOTS)
        panel.remove.setEnabled(editor._server_draft_context.editable and bool(panel.ids))
    for key,(form,w) in editor._bedingte_form_rows.items():
        field=next(f for f in editor._formular_felder if f['key']==key)
        condition=field['sichtbar_wenn'];form.setRowVisible(w,vals.get(condition['feld']) in condition['werte'])
    result=gesamtkalkulation(vals)
    editor._travel_total.setText(' | '.join(filter(None,(result['gesamtpreis'],result['grundlage']))))


def build(editor,context):
    editor._server_draft_context=context;editor.data={};editor._travel_loading=True
    editor._formular_widgets={};editor._formular_felder=[];editor._bedingte_form_rows={}
    editor.typ='Bestellung';editor.cfg={}
    data=context.data;stored=data.get('werte',{})
    editor.setWindowTitle('Reiseplanung (Entwurf) '+('bearbeiten' if context.editable and context.revision else 'erstellen' if context.editable else 'anzeigen'))
    editor.setModal(True);outer=QVBoxLayout(editor);outer.setContentsMargins(8,8,8,8);outer.setSpacing(8)
    editor._travel_tabs=QTabWidget(editor);outer.addWidget(editor._travel_tabs,1)
    page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(4,4,4,4)
    head=QGroupBox('Auftragsdaten');form=QFormLayout(head);layout.addWidget(head)
    editor.auftragsart=QComboBox();editor.auftragsart.addItem('Reiseplanung');editor.auftragsart.setEnabled(False);form.addRow('Auftragsart:',editor.auftragsart)
    firm=QLabel(context.profile.get('name',''));firm.setTextFormat(Qt.PlainText);form.addRow('Unternehmen:',firm)
    editor.customer=editor.name_combo=editor._server_picker(context.customers,(data.get('customer_id'),data.get('customer_revision')),data.get('customer_snapshot'))
    editor.customer.setEnabled(context.editable);form.addRow('Kunde:',editor.customer)
    address=QLabel();address.setTextFormat(Qt.PlainText);address.setWordWrap(True);form.addRow('Anschrift:',address)
    def address_changed(*_):
        c=editor._server_draft_context;info=c.customer_data.get(editor.customer.currentData(),{}) if c else {}
        address.setText('\n'.join(filter(None,[info.get('name2'),info.get('adresszusatz'),info.get('strasse'),' '.join(filter(None,[info.get('plz'),info.get('ort')])),info.get('land')])))
    editor.customer.currentIndexChanged.connect(address_changed);address_changed()
    group=QGroupBox('Reisedaten');form=QFormLayout(group);layout.addWidget(group)
    labels={'ziel':'Reiseziel','beginn':'Reisebeginn','ende':'Reiseende','reisende':'Reisende','budget':'Budget','gesamt_hotel_nr':'Hoteloption für Gesamtsumme (Nr.)','gesamtpreis':'Manuelle Gesamtsumme','ablauf':'Ablauf','anreise':'Anreise','empfehlung':'Empfehlung','hinweise':'Hinweise'}
    for key,kind in GENERAL.items():
        field={'key':'reise.'+key,'label':labels[key],'typ':kind};w=editor._formular_feld_widget(field)
        editor._formular_widgets[field['key']]=w;editor._formular_felder.append(field);form.addRow(labels[key]+':',w)
    layout.addStretch();editor._travel_tabs.addTab(wrap_in_scroll(page),'Allgemein')
    hotels=[{'key':'hotel1.'+key,'label':label,'typ':typ,'optionen':','.join(('',*HOTEL_OPTIONS.get(key,())))} for key,label,typ in hotel_felder() if key in HOTEL_FIELDS]
    extras=deepcopy(standard_leistungsfelder())
    for f in extras:
        key=f['key'].split('.')[1]
        if key in EXTRA_OPTIONS:f['optionen']=','.join(EXTRA_OPTIONS[key])
    editor._hotel_panel=HoteloptionenPanel(editor,hotels,stored,allow_empty=bool(context.revision))
    editor._leistungen_panel=ReisezusatzleistungenPanel(editor,extras,stored)
    editor._travel_tabs.addTab(wrap_in_scroll(editor._hotel_panel),'Hoteloptionen')
    editor._travel_tabs.addTab(wrap_in_scroll(editor._leistungen_panel),'Zusatzleistungen')
    for key,w in editor._formular_widgets.items():
        if isinstance(w,QComboBox):
            value=stored.get(key,'');i=w.findText(value)
            if i>=0:w.setCurrentIndex(i)
            elif w.isEditable():w.setEditText(value)
            else:w.setCurrentIndex(-1)
        elif isinstance(w,QCheckBox):w.setChecked(stored.get(key,False))
        elif isinstance(w,QPlainTextEdit):w.setPlainText(stored.get(key,''))
        else:w.setText(stored.get(key,''))
        if not context.editable:w.setEnabled(False)
    for panel in (editor._hotel_panel,editor._leistungen_panel):
        panel.add.setEnabled(context.editable);panel.remove.setEnabled(context.editable and bool(panel.ids));panel.refresh_titles()
    editor._travel_total=QLabel();editor._travel_total.setWordWrap(True);editor._travel_total.setTextFormat(Qt.PlainText);outer.addWidget(editor._travel_total)
    editor.error=QLabel();editor.error.setTextFormat(Qt.PlainText);editor.error.setWordWrap(True);editor.error.hide();outer.addWidget(editor.error)
    footer=QHBoxLayout();status=QLabel('Unverbindliche Planung – keine Buchung, Nummer oder verbindliche Ausgabe');status.setWordWrap(True);footer.addWidget(status,1)
    editor.btn_cancel=QPushButton('Abbrechen' if context.editable else 'Schließen');editor.btn_cancel.setProperty('class','secondary');editor.btn_cancel.clicked.connect(editor.reject);footer.addWidget(editor.btn_cancel)
    editor.btn_ok=QPushButton('Entwurf speichern');editor.btn_ok.setVisible(context.editable);editor.btn_ok.clicked.connect(editor.accept);footer.addWidget(editor.btn_ok);outer.addLayout(footer)
    editor._travel_loading=False;changed(editor);fit_to_screen(editor,900,740,min_w=500,min_h=430)


def accept(editor):
    c=editor._server_draft_context
    if c is None or not c.valid_host(editor.app):editor.force_close_server_draft();return
    if not c.editable:editor.reject();return
    try:editor.data=c.command(editor.customer.currentData(),values(editor))
    except (ValueError,TypeError) as exc:editor.error.setText(str(exc));editor.error.show();return
    QDialog.accept(editor)


def clear(editor):
    editor._server_draft_context=None;editor.data.clear();editor._travel_loading=True
    for child in editor.findChildren(QDialog):
        if child.isVisible():QDialog.reject(child)
    for widget in editor.findChildren(QLineEdit)+editor.findChildren(QPlainTextEdit)+editor.findChildren(QComboBox)+editor.findChildren(QLabel):
        with QSignalBlocker(widget):widget.clear()
    for widget in editor.findChildren(QCheckBox):
        with QSignalBlocker(widget):widget.setChecked(False)
    QDialog.reject(editor)


def can_open(win,*,edit):
    source=win._shared_sources.get('order-drafts')
    return bool(source and source.loaded and source.allow_travel and win._resource=='order-drafts' and not win._busy and not win._modal_depth
                and win._pending_write is None and win._shared_saved_number is None and win.tabs.currentWidget() is win.server_order_documents_page()
                and (not edit or win._shared_write_preview) and allowed(win.client,win.session,write=edit))


def open_dialog(win,selected=None,*,edit=True):
    if not can_open(win,edit=edit) or selected is None and not edit:return
    session=win.session;generation=win._generation
    def current():
        return generation==win._generation and session is win.session and can_open(win,edit=edit) and (selected is None or win._active_order_view().server_travel_selection()==selected)
    def load():
        record=TravelDraftsClient(win.client,session).read(selected['id']) if selected else None
        if not edit:return record,None,None,None
        customers,more=win.client.list(session,'customers')
        if more:raise ServerError('Zu viele Kunden für den vollständigen Picker.')
        lists=None
        if 'travel_provider_lists' in win.client.features:
            from services.server_travel_provider_lists import TravelProviderLists
            lists=TravelProviderLists(win.client,session).read()
        return record,customers,win.client.company_profile(session),lists
    def done(result):
        if not current():return
        record,customers,profile,lists=result
        if selected is not None and (not record or record['revision']!=selected['revision'] or record['id']!=selected['id']):win.status.setText('Reiseplanungsentwurf geändert. Bitte aktualisieren.');return
        from ui.dokument_editor import DokumentEditor
        try:
            context=TravelContext(win.client,session,record,customers,profile,editable=edit,provider_lists=lists)
            dialog=DokumentEditor(win,'Bestellung',parent=win,data_context='server',server_travel=context)
        except (ValueError,TypeError,KeyError,PermissionError) as exc:win.status.setText(str(exc));return
        win._draft_editor=dialog;win._modal_depth+=1;win._update_controls()
        try:accepted=dialog.exec()==QDialog.Accepted;values=deepcopy(dialog.data) if accepted else {}
        finally:win._draft_editor=None;win._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
        if not current():return
        if accepted and edit:
            win._pending_write={'resource':'travel-draft','ident':context.ident,'revision':context.revision,'data':values,'key':str(uuid4()),'in_flight':False}
            win._send_pending()
        else:win._update_controls();win._drain_live_refresh()
    win._submit(load,done)
