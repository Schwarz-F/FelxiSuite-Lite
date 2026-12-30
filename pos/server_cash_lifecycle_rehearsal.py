"""Original POS count dialog for an explicitly synthetic rehearsal-only gear path."""
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPushButton,QCheckBox,QInputDialog,QMessageBox
from core.cash_lifecycle_candidate import count_cents,checked_command,step
from services.server_cash_lifecycle_rehearsal import CashLifecycleRehearsal,allowed,LABEL

class CashLifecycleRehearsalDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.host=parent;self.app=parent.app;self.session=self.app.session;self.generation=self.app._generation
        self.service=None;self.snapshot=None;self.pending=None;self.busy=False;self.closed=False;self.counter=None
        self.setWindowTitle('TESTKASSE - KEINE BUCHUNG');self.resize(610,290)
        lay=QVBoxLayout(self)
        self.status=QLabel('Synthetische Kassenprobe. Testregister laden; keine echte Kasse, Zahlung oder TSE.');self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);lay.addWidget(self.status)
        row=QHBoxLayout();row.addWidget(QLabel('Testregister (UUID):'));self.register=QLineEdit();self.register.setMaxLength(36);row.addWidget(self.register);self.new=QPushButton('+');self.new.setToolTip('Neue synthetische Register-ID erzeugen');self.new.clicked.connect(lambda:self.register.setText(str(uuid4())));row.addWidget(self.new);self.load=QPushButton('Laden');self.load.clicked.connect(self.read);row.addWidget(self.load);lay.addLayout(row)
        self.card=QCheckBox('Card-only simulieren (kein Terminal)');lay.addWidget(self.card)
        row=QHBoxLayout();self.actions={}
        for kind,name in (('opening','Öffnen (TEST)'),('deposit','Einlage (TEST)'),('withdrawal','Entnahme (TEST)'),('closing','Abschluss (TEST)')):
            b=QPushButton(name);b.clicked.connect(lambda _checked=False,k=kind:self.choose(k));self.actions[kind]=b;row.addWidget(b)
        lay.addLayout(row)
        self.retry=QPushButton('Identischen Testvorgang erneut prüfen');self.retry.clicked.connect(self.send);lay.addWidget(self.retry)
        self.exit=QPushButton('Schließen');self.exit.clicked.connect(self.reject);lay.addWidget(self.exit)
        self.register.textChanged.connect(self.invalidate);self.controls()
    def active(self):
        return bool(not self.closed and self.host._rehearsal_dialog is self and self.app.session is self.session and self.generation==self.app._generation and self.host._rehearsal_scope and allowed(self.app.client,self.session))
    def controls(self):
        state=self.snapshot['state'] if self.snapshot else None
        ready=bool(self.active() and not self.busy and self.pending is None)
        self.register.setEnabled(ready);self.new.setEnabled(ready);self.load.setEnabled(ready)
        self.card.setEnabled(ready and bool(state and not state['open']))
        for kind,b in self.actions.items():b.setEnabled(ready and bool(state and (not state['open'] if kind=='opening' else state['open'] and (kind=='closing' or not state['card_only']))))
        self.retry.setEnabled(self.active() and not self.busy and self.pending is not None)
        self.exit.setEnabled(not self.busy)
    def invalidate(self):
        self.snapshot=None;self.service=None;self.controls()
    def read(self):
        if not self.active() or self.busy or self.pending:return
        try:self.service=CashLifecycleRehearsal(self.app.client,self.session,self.register.text())
        except (ValueError,TypeError):self.status.setText('Gültige explizite Testregister-UUID erforderlich.');return
        service=self.service;self.snapshot=None;self.busy=True;self.controls()
        def done(value):
            if not self.active() or self.service is not service:return
            self.snapshot=value;self.busy=False;self.show_state();self.controls()
        def fail(error):
            if self.active() and self.service is service:self.busy=False;self.status.setText('Teststand nicht verfügbar: '+str(error));self.controls()
        self.app._submit(service.view,done,on_error=fail,foreground=False)
    def show_state(self):
        state=self.snapshot['state'];self.status.setText(f"{LABEL} | Revision {self.snapshot['revision']} | "+('Offen' if state['open'] else 'Geschlossen')+f" | Simulierter Sollwert {state['balance_cents']} Cent")
    def choose(self,kind):
        if self.busy or self.pending or not self.active() or self.snapshot is None or not self.actions[kind].isEnabled():return
        state=self.snapshot['state'];card=self.card.isChecked() if kind=='opening' else state['card_only']
        from pos.dialoge import ZaehlDialog
        count={}
        if not card:
            d=ZaehlDialog('TESTKASSE - '+kind+' (keine Buchung)',self,mit_profilen=False,card_only_option=False)
            self.counter=d
            try:
                if d.exec()!=QDialog.Accepted or not self.active():return
                count=dict(d.zaehlung)
            finally:self.counter=None;d.deleteLater()
        try:amount=count_cents(count)
        except (ValueError,TypeError):self.status.setText('Ungültige Teststückelung.');return
        reason=''
        if kind in ('deposit','withdrawal') or (kind=='closing' and amount!=state['balance_cents']):
            reason,ok=QInputDialog.getText(self,'TESTKASSE','Synthetischer Grund:')
            if not ok or not self.active():return
        try:
            cmd=checked_command({'kind':kind,'amount_cents':amount,'count':count,'reason':reason.strip(),'card_only':card})
            step(state,cmd,str(uuid4()) if kind=='opening' else state['shift_id'])
        except (ValueError,TypeError):self.status.setText('Ungültiger Testvorgang (Stückelung, Grund oder Sollwert).');return
        if QMessageBox.question(self,'TESTKASSE - KEINE BUCHUNG',f'Nur synthetische Probe: {kind}, {amount} Cent? Es entsteht keine echte Buchung.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes or not self.active():return
        self.pending=(self.snapshot,cmd,str(uuid4()));self.send()
    def send(self):
        if not self.active() or not self.pending or self.busy:return
        service=self.service;pending=self.pending;self.busy=True;self.controls()
        def done(event):
            if not self.active() or self.service is not service or self.pending is not pending:return
            # Reuse the verified previous context and exact newly verified event.
            self.snapshot={k:event[k] for k in ('synthetic_rehearsal','label','tenant_id','company_id','register_id','revision','state','event_sha256')}
            self.snapshot['last_event']=event;self.pending=None;self.busy=False;self.show_state();self.controls()
        def fail(error):
            if not self.active() or self.pending is not pending:return
            self.busy=False
            if not getattr(error,'uncertain',False):self.pending=None;self.snapshot=None
            self.status.setText('Testvorgang nicht bestätigt: '+str(error));self.controls()
        self.app._submit(lambda:service.commit(*pending),done,on_error=fail,foreground=False)
    def clear_scope(self):
        self.closed=True;self.snapshot=None;self.pending=None;self.service=None
        if self.counter is not None:self.counter.reject()
        self.register.clear();self.status.clear();super().reject()

def open_dialog(host):
    if not (host._can_change() and host._rehearsal_scope and allowed(host.app.client,host.app.session) and host._rehearsal_dialog is None):return
    dialog=CashLifecycleRehearsalDialog(host);host._rehearsal_dialog=dialog;host.app._modal_depth+=1;dialog.controls()
    host._update_controls()
    try:dialog.exec()
    finally:
        dialog.closed=True;dialog.snapshot=None;dialog.pending=None;host._rehearsal_dialog=None;host.app._modal_depth-=1;dialog.deleteLater();host._update_controls()
