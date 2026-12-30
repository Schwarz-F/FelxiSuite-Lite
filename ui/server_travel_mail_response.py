"""Original mail association picker: clearly distinct ephemeral travel proposal choices."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QLabel,QComboBox,QDialogButtonBox
from core.travel_mail_response import target_ref
from services.server_travel_mail_response import allowed
from services.server_travel_drafts import TravelDraftsClient
from services.server_travel_contract_drafts import TravelContractDraftsClient,allowed as contract_allowed
from services.server_client import ServerError

CLASS_LABELS=(('customer_message','Kundenpost – nur zur Prüfung'),('clarification_needed','Klärung erforderlich'),('possible_acceptance','Mögliche Annahme – ausdrücklich nicht bestätigt'))

def catalog(bound):
    c,s=bound.client,bound.session
    if not allowed(c,s):return []
    rows=[];seen=set()
    def add(kind,record,typ):
        target=target_ref({'kind':kind,'id':record['id'],'revision':record['revision']})
        data=record['data'];plan=data if kind=='travel-drafts' else data['plan_snapshot']
        name=plan['customer_snapshot']['name']
        if type(name) is not str or not name.strip():raise ServerError('Ungültiger Reisevorgang.')
        key=kind+':'+target['id']
        if key in seen:raise ServerError('Mehrdeutige Reisevorgangsidentität.')
        seen.add(key)
        rows.append({'id':key,'typ':typ,'name':name,'nummer':'Revision '+str(target['revision']),'status':'Prüfvorschlag, nicht gespeichert','_proposal_target':target})
    for row in TravelDraftsClient(c,s).list():add('travel-drafts',row,'Reiseplanung – Rückmeldung prüfen')
    if contract_allowed(c,s):
        for row in TravelContractDraftsClient(c,s).list():add('travel-contract-drafts',row,'Reisevertrag – Rückmeldung prüfen')
    return rows

class ResponseChoice(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.setWindowTitle('Reiserückmeldung – manueller Prüfvorschlag')
        lay=QVBoxLayout(self)
        note=QLabel('Nur eine unverbindliche Zuordnung zur Prüfung vorbereiten. Keine Speicherung, keine Vertragsannahme, keine Buchung und kein Versand. Absenderidentität, exaktes Angebot und dessen Version, Wille sowie vollständige Bedingungen sind manuell zu prüfen.')
        note.setTextFormat(Qt.PlainText);note.setWordWrap(True);lay.addWidget(note)
        self.classification=QComboBox()
        for key,label in CLASS_LABELS:self.classification.addItem(label,key)
        lay.addWidget(self.classification)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);lay.addWidget(buttons)
    def clear_preview(self):
        self.classification.clear();self.reject()

def choose(tab):
    dlg=ResponseChoice(tab);tab._server_travel_response_dialog=dlg;tab.app._modal_depth+=1;tab.app._update_controls()
    try:
        return dlg.classification.currentData() if dlg.exec()==QDialog.Accepted else None
    finally:
        tab._server_travel_response_dialog=None;tab.app._modal_depth-=1;dlg.clear_preview();dlg.deleteLater();tab.app._update_controls()

class ClarificationConfirm(QDialog):
    def __init__(self,parent,kind,proposal):
        super().__init__(parent)
        self.kind=kind
        self.setWindowTitle('Private Reiseklärung anlegen' if kind=='private' else 'Klärung ausdrücklich in Firma anzeigen')
        lay=QVBoxLayout(self)
        target=proposal['target'];plan=proposal['source_travel']
        if kind=='private':
            message='Private Quellenreferenz und Prüfkategorie speichern? Kein Mailtext, Absenderadresse oder Betreff. Sie bleibt nur für Ihren angemeldeten Benutzer lesbar.'
        else:
            message='Nur folgende interne Angaben für berechtigte Mitarbeiter freigeben: Plan-ID und Revision, Ziel-ID und Revision, Status offen sowie Bearbeitungsbenutzer. Die Mailquelle, Kategorie, Nachricht und Anhänge bleiben privat.'
        self.note=QLabel(message+f"\nZiel: {target['id']} / Revision {target['revision']}\nPlan: {plan['id']} / Revision {plan['revision']}\nKeine Annahme, Buchung oder Versand.")
        self.note.setTextFormat(Qt.PlainText);self.note.setWordWrap(True);lay.addWidget(self.note)
        self.buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);self.buttons.accepted.connect(self.accept);self.buttons.rejected.connect(self.reject);lay.addWidget(self.buttons)
    def clear_preview(self):
        self.note.clear();self.reject()

def confirm_clarification(tab,kind,proposal):
    dlg=ClarificationConfirm(tab,kind,proposal);tab._server_travel_response_dialog=dlg;tab.app._modal_depth+=1;tab.app._update_controls()
    try:return dlg.exec()==QDialog.Accepted
    finally:
        tab._server_travel_response_dialog=None;tab.app._modal_depth-=1;dlg.clear_preview();dlg.deleteLater();tab.app._update_controls()

def run_clarification(tab,response,p,valid,settle,failed):
    """Offer two independent confirmations; never persist merely from selection."""
    from uuid import uuid4
    from services.server_travel_clarifications import TravelClarifications,allowed as clarification_allowed
    if not valid() or not clarification_allowed(response.client,response.session,write=True):
        settle();return
    service=TravelClarifications(response)
    key=(response.scope['tenant_id'],response.scope['company_id'],response.scope['actor_id'],response.sender,response.uid,response.params['validity'],response.params['sender_revision'],p['proposal_sha256'])
    old=getattr(tab,'_server_travel_clarification_pending',None)
    if old and old['key']!=key:
        tab.status.setText('Frühere Reiseklärung unklar. Nur dieselbe Mail und derselbe Vorschlag erneut prüfen.');settle();return
    def report(message):
        if valid():tab.status.setText(message)
        settle()
    def retry_failed(error):
        # Keep identical request state only if uncertain; never re-create under
        # a new UUID merely to recover a missing response.
        if not getattr(error,'uncertain',False):tab._server_travel_clarification_pending=None
        failed(error)
    def share_done(result):
        if not valid():settle();return
        tab._server_travel_clarification_pending=None
        from ui.server_travel_clarification_bell import changed
        changed(tab.app)
        report('Firmeninterne Klärung offen. Mailquelle bleibt privat; keine Annahme bestätigt.')
    def ask_share(private):
        if not valid():settle();return
        if private['shared_id']:
            pending=getattr(tab,'_server_travel_clarification_pending',None)
            if pending and pending['kind']=='share' and pending['ids'][0]!=private['shared_id']:
                report('Abweichende vorhandene Firmenfreigabe; kein neuer Vorgang.');return
            tab._server_travel_clarification_pending=None
            report('Private Klärung bereits intern freigegeben. Keine Annahme bestätigt.');return
        if private['source_plan_stale'] or not clarification_allowed(response.client,response.session,shared=True,write=True):
            report('Private Reiseklärung gespeichert; keine Firmenfreigabe.');return
        if not confirm_clarification(tab,'share',p) or not valid():
            report('Private Reiseklärung gespeichert; nicht geteilt.');return
        previous=getattr(tab,'_server_travel_clarification_pending',None)
        if previous and previous['kind']=='share':shared,operation=previous['ids']
        else:shared,operation=str(uuid4()),str(uuid4())
        tab._server_travel_clarification_pending={'key':key,'kind':'share','ids':(shared,operation)}
        tab.app._submit(lambda:service.share(private,shared,operation),share_done,on_error=retry_failed,foreground=False)
    def private_done(private):
        if not valid():settle();return
        tab._server_travel_clarification_pending=None
        ask_share(private)
    def loaded(result):
        if not valid():settle();return
        if result['truncated']:
            report('Private Reiseklärungen begrenzt; keine automatische Neuanlage.');return
        matches=[row for row in result['items'] if row['proposal']['target']==p['target']]
        if matches:
            if len(matches)!=1 or matches[0]['proposal']!=p:
                report('Private Reiseklärung mit abweichender Kategorie oder Revision vorhanden; kein Überschreiben.');return
            pending=getattr(tab,'_server_travel_clarification_pending',None)
            if pending and pending['kind']=='private':
                if pending['ids'][0]!=matches[0]['private_id']:
                    report('Abweichende vorhandene Privatklärung; kein neuer Vorgang.');return
                tab._server_travel_clarification_pending=None
            ask_share(matches[0]);return
        if not confirm_clarification(tab,'private',p) or not valid():settle();return
        previous=getattr(tab,'_server_travel_clarification_pending',None)
        if previous and previous['kind']=='private':ident,operation=previous['ids']
        else:ident,operation=str(uuid4()),str(uuid4())
        tab._server_travel_clarification_pending={'key':key,'kind':'private','ids':(ident,operation)}
        tab.app._submit(lambda:service.create(p,ident,operation),private_done,on_error=retry_failed,foreground=False)
    tab.app._submit(service.list,loaded,on_error=failed,foreground=False)
