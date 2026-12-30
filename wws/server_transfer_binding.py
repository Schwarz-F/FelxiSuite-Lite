"""Original UmlagerungDialog bound to the exact central stock transaction."""
from decimal import Decimal
from uuid import uuid4
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QDialog,QHBoxLayout,QLabel,QMessageBox,QPushButton,QTreeWidgetItem
from services.server_inventory_transfer import InventoryTransfer,allowed


def can_open(host):
    app=host.app;source=host._server_inventory_source
    return bool(source and getattr(app,"_shared_ui",False) and app._shared_write_preview and app._resource=='inventory' and host.t_bestand.isVisible()
                and not app._busy and not app._modal_depth and app._pending_write is None and app._inventory_pending is None and app._inventory_dialog is None
                and allowed(app.client,app.session) and len([s for s in source.sites() if s['active']])>=2)


def _fmt(value):return format(value,'.3f').replace('.',',')


def open_dialog(host):
    if not can_open(host):return False
    app=host.app;session=app.session;generation=app._generation
    from wws.dialoge import UmlagerungDialog
    binding=TransferBinding(host);dialog=UmlagerungDialog(host,server_binding=binding)
    app._inventory_dialog=dialog;app._modal_depth+=1;app._update_controls();binding.controls()
    try:dialog.exec()
    finally:
        app._inventory_dialog=None;app._modal_depth-=1
        binding.force_close();dialog.deleteLater()
    if app.session is session and generation==app._generation:
        app._update_controls();app._drain_live_refresh()
        if binding.changed or binding.invalid:app._shared_refresh()
        if binding.changed:app.status.setText('Umlagerung bestätigt. Lagerbestand und Journal aktualisieren.')
    return True


class TransferBinding:
    def __init__(self,host):
        self.host=host;self.app=host.app;self.session=self.app.session;self.generation=self.app._generation
        self.source=host._server_inventory_source;self.service=InventoryTransfer(self.app.client,self.session)
        self.sites={s['id']:s for s in self.source.sites() if s['active']};self.catalog={p['id']:p for p in self.source.products()}
        self.balances={(r['site_id'],r['product_id']):r for r in self.source.balances()}
        self.totals={}
        for (_,pid),row in self.balances.items():self.totals[pid]=self.totals.get(pid,Decimal(0))+row['on_hand']
        self.dialog=None;self.busy=False;self.pending=None;self.invalid=False;self.changed=False;self.closing=False

    def active(self):
        return bool(self.dialog and not self.closing and self.app._inventory_dialog is self.dialog and self.app.session is self.session and self.app._generation==self.generation
                    and self.app._resource=='inventory' and self.source is self.host._server_inventory_source and self.app._shared_write_preview and allowed(self.app.client,self.session))

    def attach(self,dlg):
        self.dialog=dlg;dlg.unconfirmed=False;dlg.liste.setHeaderLabels(['Artikel','Gesamtbestand','Verfügbar am Quellort','Artikelnr'])
        dlg.menge.setDecimals(3);dlg.menge.setMaximum(10**9)
        with QSignalBlocker(dlg.von),QSignalBlocker(dlg.nach):
            for site in self.sites.values():dlg.von.addItem(site['name'],site['id']);dlg.nach.addItem(site['name'],site['id'])
            index=dlg.von.findData(self.host.bestand_loc.currentData())
            if index>=0:dlg.von.setCurrentIndex(index)
            if dlg.nach.count()>1:dlg.nach.setCurrentIndex(0 if dlg.von.currentIndex()!=0 else 1)
        dlg.nach.currentIndexChanged.connect(self.controls);dlg.menge.valueChanged.connect(self.controls)
        self.status=QLabel();self.status.setWordWrap(True);self.status.setTextFormat(Qt.PlainText);dlg.layout().addWidget(self.status)
        footer=QHBoxLayout();self.retry=QPushButton('Denselben Vorgang erneut prüfen');self.retry.clicked.connect(self.retry_pending);footer.addWidget(self.retry)
        self.reconcile=QPushButton('Manuellen Abgleich bestätigen');self.reconcile.clicked.connect(self.reconciled);footer.addWidget(self.reconcile);footer.addStretch();dlg.layout().addLayout(footer)
        self.filter()

    def product(self):
        if self.dialog is None:return None
        selected=self.dialog.liste.selectedItems()
        return self.catalog.get(selected[0].data(0,Qt.UserRole)) if len(selected)==1 else None

    def balance(self,site,product):
        row=self.balances.get((site,product))
        return (row['on_hand'],row['reserved'],row['available']) if row else (Decimal(0),Decimal(0),Decimal(0))

    def filter(self):
        if self.dialog is None or self.closing:return
        dlg=self.dialog;previous=self.product();source=dlg.von.currentData();query=dlg.suche.text().strip().casefold()
        with QSignalBlocker(dlg.liste):
            dlg.liste.clear()
            for product in sorted(self.catalog.values(),key=lambda p:(p['name'].casefold(),p['id'])):
                ident=product['id']
                if query not in (product['name']+' '+product['number']).casefold() or ident not in self.totals:continue
                total=self.totals[ident];available=self.balance(source,ident)[2]
                item=QTreeWidgetItem([product['name'],_fmt(total),_fmt(available),product['number']]);item.setData(0,Qt.UserRole,ident);dlg.liste.addTopLevelItem(item)
                if previous and previous['id']==ident:dlg.liste.setCurrentItem(item)
        self.controls()

    def controls(self,*_):
        if self.dialog is None or self.closing:return
        dlg=self.dialog;product=self.product();source=dlg.von.currentData();dest=dlg.nach.currentData()
        permitted=self.active() and not self.busy and not self.invalid and self.pending is None and not self.app._inventory_reconcile_required
        available=self.balance(source,product['id'])[2] if product else Decimal(0)
        dlg.lbl_vorh.setText('Verfügbar: '+_fmt(available) if product else '')
        for w in (dlg.von,dlg.nach,dlg.suche,dlg.liste,dlg.menge):w.setEnabled(bool(permitted))
        dlg.b_umbuchen.setEnabled(bool(permitted and product and source in self.sites and dest in self.sites and source!=dest and 0<Decimal(str(dlg.menge.value()))<=available))
        dlg.b_schliessen.setEnabled(not self.busy);self.retry.setVisible(self.pending is not None);self.retry.setEnabled(self.active() and self.pending is not None and not self.busy)
        self.reconcile.setVisible(self.app._inventory_reconcile_required);self.reconcile.setEnabled(self.active() and not self.busy and self.app._inventory_reconcile_required)
        if self.app._inventory_reconcile_required:self.status.setText('Frühere Buchung unbestätigt. Zuerst Lagerjournal manuell prüfen und Abgleich bestätigen.')

    def question(self,title,text):
        box=QMessageBox(QMessageBox.Question,title,text,QMessageBox.Yes|QMessageBox.No,self.dialog);box.setTextFormat(Qt.PlainText);box.setDefaultButton(QMessageBox.No)
        return box.exec()==QMessageBox.Yes

    def prepare(self):
        if not self.active() or not self.dialog.b_umbuchen.isEnabled():return
        product=self.product();dlg=self.dialog;source=dlg.von.currentData();dest=dlg.nach.currentData();quantity=format(Decimal(str(dlg.menge.value())),'.3f')
        self.busy=True;self.controls();self.status.setText('Aktuelle Lagerrevisionen werden geprüft.')
        def done(context):
            if not self.active():return
            self.busy=False
            if context['product_revision']!=product['revision'] or any((self.balance(context[key]['site_id'],product['id'])[:2])!=(Decimal(context[key]['on_hand']),Decimal(context[key]['reserved'])) for key in ('source','destination')):
                self.invalid=True;self.status.setText('Bestand oder Artikel wurde inzwischen geändert. Dialog schließen und neu öffnen.');self.controls();return
            operation=str(uuid4())
            try:self.service.payload(context,quantity,operation)
            except (ValueError,TypeError,KeyError) as error:self.invalid=True;self.status.setText(str(error));self.controls();return
            self.busy=True;self.controls()
            text=f"{_fmt(Decimal(quantity))} × {context['product_name']} ({context['product_number']})\nVon: {context['source']['name']} (verfügbar {_fmt(Decimal(context['source']['available']))})\nNach: {context['destination']['name']} (Bestand {_fmt(Decimal(context['destination']['on_hand']))})\n\nZentralen Bestand verbindlich umbuchen?"
            confirmed=self.question('Umlagerung bestätigen',text)
            if not self.active():return
            self.busy=False
            if not confirmed:self.controls();return
            self.pending=(context,quantity,operation);self.send_pending()
        def failed(error):
            if not self.active():return
            self.busy=False;self.invalid=True;self.status.setText(str(error)+' – Dialog schließen und Bestand aktualisieren.');self.controls()
        self.app._submit(lambda:self.service.prepare(product['id'],source,dest),done,on_error=failed,foreground=False)

    def send_pending(self):
        if not self.active() or self.busy or self.pending is None:return
        context,quantity,operation=self.pending;self.busy=True;self.dialog.unconfirmed=True;self.controls();self.status.setText('Umlagerung wird serverseitig bestätigt.')
        def done(_):
            if not self.active():return
            self.busy=False;self.pending=None;self.dialog.unconfirmed=False;self.changed=True;self.force_close()
        def failed(error):
            if not self.active():return
            self.busy=False
            if getattr(error,'uncertain',False):self.status.setText('Buchung unbestätigt. Nur denselben Vorgang erneut prüfen.')
            else:self.pending=None;self.dialog.unconfirmed=False;self.invalid=True;self.status.setText(str(error)+' – Dialog schließen und Bestand aktualisieren.')
            self.controls()
        self.app._submit(lambda:self.service.commit(context,quantity,operation),done,on_error=failed,foreground=False)

    def retry_pending(self):
        if not self.retry.isEnabled():return
        if self.question('Offene Umlagerung prüfen','Denselben Vorgang mit unveränderter Vorgangs-ID erneut anfragen?') and self.active():self.send_pending()

    def reconciled(self):
        if not self.reconcile.isEnabled():return
        if self.question('Abgleich bestätigen','Wurde die unbestätigte Lagerbuchung anhand des zentralen Lagerjournals manuell geklärt? Erst dann neue Buchungen freigeben.') and self.active():
            self.app._inventory_reconcile_required=False;self.status.setText('Manueller Abgleich bestätigt.');self.controls()

    def reject(self):
        if self.closing:return
        if self.busy:return
        if self.pending is not None:
            if not self.question('Buchung unbestätigt','Eine Umlagerung ist unbestätigt. Trotzdem schließen und neuen Vorgang bis zum manuellen Abgleich sperren?'):return
            if self.active():self.app._inventory_reconcile_required=True
        self.force_close()

    def force_close(self):
        if self.dialog is None or self.closing:return
        self.closing=True;self.pending=None;self.sites={};self.catalog={};self.balances={};self.totals={};dlg=self.dialog
        for box in dlg.findChildren(QMessageBox):box.reject()
        for w in (dlg.von,dlg.nach,dlg.liste,dlg.suche):
            with QSignalBlocker(w):w.clear()
        with QSignalBlocker(dlg.menge):dlg.menge.setValue(0)
        self.status.clear();dlg.lbl_vorh.clear();dlg.unconfirmed=False
        QDialog.reject(dlg)
