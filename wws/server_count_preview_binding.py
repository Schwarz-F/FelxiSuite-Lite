"""Original InventurDialog: explicit native counts and read-only server preview."""
from PySide6.QtCore import Qt,QSignalBlocker,QTimer,QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator,QColor
from PySide6.QtWidgets import QDialog,QLineEdit,QMessageBox,QStyledItemDelegate,QTreeWidgetItem,QAbstractItemView,QPushButton,QHBoxLayout
from uuid import uuid4
from copy import deepcopy
from core.inventory_count_preview import qty
from services.server_inventory_count_preview import InventoryCountPreview,allowed,InventoryCountCommit,commit_allowed

COUNT_COL=5
DIFF_COL=6
STATUS_COL=7


class CountDelegate(QStyledItemDelegate):
    """Only the explicit counted-value cell can be edited; no widget per row."""
    def createEditor(self,parent,option,index):
        if index.column()!=COUNT_COL:return None
        editor=QLineEdit(parent);editor.setPlaceholderText('Ungezählt')
        editor.setValidator(QRegularExpressionValidator(QRegularExpression(r'[0-9]{0,13}(?:[.,][0-9]{0,3})?'),editor))
        return editor


def can_open(host):
    app=host.app;source=host._server_inventory_source
    return bool(source and getattr(app,'_shared_ui',False) and app._resource=='inventory' and host.t_bestand.isVisible()
                and not app._busy and not app._modal_depth and app._inventory_dialog is None and app._pending_write is None
                and app._inventory_pending is None and allowed(app.client,app.session) and any(s['active'] for s in source.sites()))


def open_dialog(host):
    if not can_open(host):return False
    app=host.app;session=app.session;generation=app._generation
    from ww_ribbon_dialoge import InventurDialog
    binding=CountPreviewBinding(host);dialog=InventurDialog(host,server_binding=binding)
    app._inventory_dialog=dialog;app._modal_depth+=1;app._update_controls()
    QTimer.singleShot(0,binding.load)
    try:dialog.exec()
    finally:
        app._inventory_dialog=None;app._modal_depth-=1
        binding.force_close();dialog.deleteLater()
    if app.session is session and generation==app._generation:
        app._update_controls();app._drain_live_refresh()
        if binding.changed or binding.stale:app._shared_refresh()
        if binding.changed:app.status.setText("Inventur bestaetigt: "+binding.reference)
    return True


def _fmt(value):return value.replace('.',',')


class CountPreviewBinding:
    def __init__(self,host):
        self.host=host;self.app=host.app;self.session=self.app.session;self.generation=self.app._generation
        self.source=host._server_inventory_source;self.service=InventoryCountPreview(self.app.client,self.session)
        self.sites={s['id']:s for s in self.source.sites() if s['active']};self.dialog=None;self.context=None;self.items={}
        self.busy=False;self.stale=False;self.closing=False;self.serial=0
        self.checked=None;self.pending=None;self.changed=False;self.reference="";self.book=None
        self.commit_service=InventoryCountCommit(self.app.client,self.session) if self.app._shared_write_preview and commit_allowed(self.app.client,self.session) else None

    def active(self):
        return bool(self.dialog and not self.closing and self.app._inventory_dialog is self.dialog and self.app.session is self.session and self.app._generation==self.generation
                    and self.app._resource=='inventory' and self.source is self.host._server_inventory_source and allowed(self.app.client,self.session))

    def attach(self,dlg):
        self.dialog=dlg;dlg.unconfirmed=False
        dlg.tree.setColumnCount(8);dlg.tree.setHeaderLabels(['Artikel','Art.-Nr.','Soll (Bestand)','Reserviert','Verfügbar','Ist (Zählung)','Differenz','Status'])
        dlg.tree.setItemDelegate(CountDelegate(dlg.tree));dlg.tree.setEditTriggers(QAbstractItemView.DoubleClicked|QAbstractItemView.EditKeyPressed|QAbstractItemView.AnyKeyPressed)
        with QSignalBlocker(dlg.c_ort):
            for site in self.sites.values():dlg.c_ort.addItem(site['name'],site['id'])
            choice=dlg.c_ort.findData(self.host.bestand_loc.currentData())
            if choice>=0:dlg.c_ort.setCurrentIndex(choice)
        dlg.preview_status.setTextFormat(Qt.PlainText);dlg.preview_status.setWordWrap(True)
        dlg.b_count_refresh.clicked.connect(self.load)
        if self.commit_service is not None:
            row=QHBoxLayout();self.book=QPushButton('Differenzen verbindlich buchen');self.book.clicked.connect(self.confirm);row.addWidget(self.book)
            self.retry=QPushButton('Denselben Vorgang erneut pruefen');self.retry.clicked.connect(self.send_pending);row.addWidget(self.retry);row.addStretch();dlg.v.addLayout(row)
        self.controls()

    def counts(self):
        return {ident:node.text(COUNT_COL).strip() for ident,node in self.items.items() if node.text(COUNT_COL).strip()}

    def controls(self):
        if self.dialog is None or self.closing:return
        dlg=self.dialog;ready=self.active() and not self.busy and self.pending is None
        dlg.c_ort.setEnabled(bool(ready));dlg.e_suche.setEnabled(bool(ready));dlg.b_count_refresh.setEnabled(bool(ready));dlg.tree.setEnabled(bool(ready and self.context is not None and not self.stale))
        try:counts=self.counts();all(qty(v)>=0 for v in counts.values())
        except ValueError:counts={}
        dlg.b_count_preview.setEnabled(bool(ready and self.context is not None and not self.stale and counts))
        if self.book is not None:
            self.book.setEnabled(bool(ready and self.commit_active() and self.checked and not self.stale and not self.checked['summary']['reservation_conflicts'] and not self.app._inventory_reconcile_required))
            self.retry.setVisible(self.pending is not None);self.retry.setEnabled(bool(self.commit_active() and self.pending is not None and not self.busy))

    def discard(self):
        return not self.counts() or QMessageBox.question(self.dialog,'Zählwerte verwerfen','Ungespeicherte Zählwerte verwerfen und aktuellen Lagerstand neu laden?',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes

    def load(self,*_):
        if not self.active() or self.busy or self.pending is not None:return
        dlg=self.dialog;site=dlg.c_ort.currentData()
        if site not in self.sites:return
        if self.context is not None and not self.discard():
            if self.active():
                with QSignalBlocker(dlg.c_ort):dlg.c_ort.setCurrentIndex(dlg.c_ort.findData(self.context['site_id']))
            return
        if not self.active():return
        self.serial+=1;serial=self.serial;self.busy=True;self.checked=None;self.stale=False;self.context=None;self.items={}
        with QSignalBlocker(dlg.tree):dlg.tree.clear()
        dlg.preview_status.setText('Aktueller Lagerstand wird geladen.');self.controls()
        def valid():return self.active() and serial==self.serial and dlg.c_ort.currentData()==site
        def done(context):
            if not valid():return
            self.busy=False;self.context=context
            with QSignalBlocker(dlg.tree):
                previous_sort=dlg.tree.isSortingEnabled();dlg.tree.setSortingEnabled(False)
                for row in context['items']:
                    node=QTreeWidgetItem([row['product_name'],row['product_number'],_fmt(row['on_hand']),_fmt(row['reserved']),_fmt(row['available']),'','—','Ungezählt'])
                    node.setFlags(node.flags()|Qt.ItemIsEditable);node.setData(0,Qt.UserRole,row['product_id']);dlg.tree.addTopLevelItem(node);self.items[row['product_id']]=node
                dlg.tree.setSortingEnabled(previous_sort)
            dlg._filter(dlg.e_suche.text());dlg.preview_status.setText(f"{len(self.items)} gespeicherte Bestandszeilen – nur ausdrücklich gezählte Artikel werden geprüft.");self.controls()
        def failed(error):
            if not valid():return
            self.busy=False;dlg.preview_status.setText(str(error));self.controls()
        self.app._submit(lambda:self.service.read(site),done,on_error=failed,foreground=False)

    def edited(self,item,col):
        if col!=COUNT_COL or self.dialog is None or not self.active() or self.busy or self.stale or self.pending is not None:return
        self.checked=None
        with QSignalBlocker(self.dialog.tree):
            for node in self.items.values():
                value=node.text(COUNT_COL).strip();node.setText(DIFF_COL,'—');node.setData(DIFF_COL,Qt.ForegroundRole,None)
                if not value:node.setText(STATUS_COL,'Ungezählt')
                else:
                    try:qty(value);node.setText(STATUS_COL,'Noch nicht geprüft')
                    except ValueError:node.setText(STATUS_COL,'Ungültige Menge')
        self.dialog.preview_status.setText('Zählwerte geändert. Differenzen vorprüfen. Es wird nichts gebucht.');self.controls()

    def preview(self):
        if not self.active() or not self.dialog.b_count_preview.isEnabled():return
        dlg=self.dialog;context=self.context;counts=self.counts();self.checked=None;self.serial+=1;serial=self.serial;self.busy=True;self.controls()
        dlg.preview_status.setText('Bestandsrevisionen werden geprüft; keine Buchung.')
        def valid():return self.active() and self.serial==serial and self.context is context
        def done(result):
            if not valid():return
            self.busy=False
            with QSignalBlocker(dlg.tree):
                for row in result['items']:
                    node=self.items[row['product_id']];node.setText(DIFF_COL,_fmt(row['difference']))
                    conflict=row['reservation_shortfall']!='0.000';node.setText(STATUS_COL,'Reservierung unterschritten: '+_fmt(row['reservation_shortfall']) if conflict else 'Geprüft – nicht gebucht')
                    node.setForeground(DIFF_COL,QColor('#e05c5c' if conflict else '#e0a35c' if row['difference']!='0.000' else '#8a8a8a'))
            self.checked=result;totals=result['summary'];dlg.preview_status.setText(f"Geprüft: {totals['counted_rows']} von aktuell {totals['stock_rows']} Bestandszeilen | ungezählt {totals['uncounted_rows']} | Differenzen {totals['difference_rows']} | Reservierungskonflikte {totals['reservation_conflicts']} – keine Buchung.")
            self.controls()
        def failed(error):
            if not valid():return
            self.busy=False;self.stale=getattr(error,'status',None)==409
            if self.stale:
                with QSignalBlocker(dlg.tree):
                    for node in self.items.values():node.setText(DIFF_COL,'—');node.setText(STATUS_COL,'Stand veraltet' if node.text(COUNT_COL).strip() else 'Ungezählt')
            dlg.preview_status.setText(str(error)+(' – Bestand neu laden und Zählwerte erneut eingeben.' if self.stale else ''));self.controls()
        self.app._submit(lambda:self.service.preview(context,counts),done,on_error=failed,foreground=False)

    def commit_active(self):
        return bool(self.active() and self.commit_service is not None and self.app._shared_write_preview and commit_allowed(self.app.client,self.session))

    def question(self,title,message):
        box=QMessageBox(QMessageBox.Question,title,message,QMessageBox.Yes|QMessageBox.No,self.dialog);box.setTextFormat(Qt.PlainText);box.setDefaultButton(QMessageBox.No)
        return box.exec()==QMessageBox.Yes

    def confirm(self):
        if not self.commit_active() or not self.book.isEnabled():return
        preview=deepcopy(self.checked);operation=str(uuid4());counts=self.counts()
        try:self.commit_service.payload(preview,operation)
        except (ValueError,TypeError,KeyError):self.checked=None;self.controls();return
        totals=preview['summary'];self.busy=True;self.controls()
        accepted=self.question('Inventur verbindlich buchen',f"Lagerort: {preview['site_name']}\n{totals['counted_rows']} ausdruecklich gezaehlte Artikel, davon {totals['difference_rows']} Differenzen. {totals['uncounted_rows']} ungezaehlte Artikel bleiben unveraendert.\n\nGepruefte Zaehlergebnisse jetzt verbindlich im zentralen Lagerjournal erfassen?")
        if not self.commit_active():return
        self.busy=False
        if not accepted or self.checked!=preview or self.counts()!=counts:self.controls();return
        self.pending=(preview,operation);self.send_pending()

    def send_pending(self):
        if not self.commit_active() or self.busy or self.pending is None:return
        preview,operation=self.pending;self.busy=True;self.dialog.unconfirmed=True;self.controls()
        self.dialog.preview_status.setText('Inventur wird verbindlich gebucht. Vorgangs-ID: '+operation)
        def done(result):
            if not self.commit_active():return
            self.busy=False;self.pending=None;self.dialog.unconfirmed=False;self.changed=True;self.reference=result['count_reference'];self.force_close()
        def failed(error):
            if not self.active():return
            self.busy=False
            if getattr(error,'uncertain',False):self.dialog.preview_status.setText('Inventurbuchung unbestaetigt. Nur denselben Vorgang erneut pruefen. Vorgangs-ID: '+operation)
            else:
                self.pending=None;self.dialog.unconfirmed=False;self.checked=None;self.stale=True
                self.dialog.preview_status.setText(str(error)+' - Bestand neu laden und Zaehlwerte erneut eingeben.')
            self.controls()
        self.app._submit(lambda:self.commit_service.commit(preview,operation),done,on_error=failed,foreground=False)

    def reject(self):
        if self.closing or (self.pending is not None and self.busy):return
        if self.pending is not None:
            if QMessageBox.question(self.dialog,'Inventurbuchung unbestaetigt','Trotz offener Inventurbuchung schliessen? Neue Lagerbuchungen bleiben bis zum manuellen Abgleich gesperrt.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            if self.active():self.app._inventory_reconcile_required=True
        self.force_close()

    def force_close(self):
        if self.dialog is None or self.closing:return
        if self.pending is not None and self.dialog.unconfirmed:self.app._inventory_reconcile_required=True
        self.closing=True;self.context=None;self.checked=None;self.pending=None;self.items={};self.sites={};self.serial+=1
        dlg=self.dialog
        for box in dlg.findChildren(QMessageBox):box.reject()
        for w in (dlg.tree,dlg.c_ort,dlg.e_suche):
            with QSignalBlocker(w):w.clear()
        dlg.preview_status.clear();dlg.unconfirmed=False;QDialog.reject(dlg)

def open_history(host):
    """Existing journal's read-only proof picker, with generation/session fencing."""
    from PySide6.QtCore import QSaveFile,QIODevice
    from PySide6.QtWidgets import QVBoxLayout,QLabel,QTreeWidget,QSplitter,QFileDialog
    from services.server_inventory_count_preview import InventoryCountHistory,history_allowed,history_csv
    app=host.app;session=app.session;generation=app._generation
    if not (host._server_journal_source.authorized and app._resource=='inventory-journal' and not app._modal_depth and app._inventory_dialog is None and history_allowed(app.client,session)):return False
    class HistoryDialog(QDialog):
        unconfirmed=False
        def force_close(self):self.reject()
    service=InventoryCountHistory(app.client,session);dlg=HistoryDialog(host)
    dlg.setWindowTitle('Inventurbelege');dlg.resize(1000,620)
    layout=QVBoxLayout(dlg);status=QLabel('Inventurbelege werden geladen ...');status.setTextFormat(Qt.PlainText);status.setWordWrap(True);layout.addWidget(status)
    split=QSplitter(Qt.Vertical);layout.addWidget(split)
    master=QTreeWidget();master.setObjectName('inventoryHistoryMaster');master.setHeaderLabels(['Gebucht am (UTC)','Lagerort (historisch)','Gezählt','Differenzen','Belegreferenz']);split.addWidget(master)
    detail=QTreeWidget();detail.setObjectName('inventoryHistoryDetail');detail.setHeaderLabels(['Artikel (historisch)','Art.-Nr.','Soll','Ist','Reserviert','Differenz','Journalreferenz']);split.addWidget(detail)
    split.setSizes([200,370])
    buttons=QHBoxLayout();layout.addLayout(buttons);buttons.addStretch(1)
    export=QPushButton('CSV exportieren');export.setObjectName('inventoryHistoryExport');export.setEnabled(False);buttons.addWidget(export)
    close=QPushButton('Schließen');close.clicked.connect(dlg.reject);buttons.addWidget(close)
    active=[True];serial=[0];entries={};verified=[None]
    def current():
        return bool(active[0] and app.session is session and app._generation==generation and app._resource=='inventory-journal' and host._server_journal_source.authorized and history_allowed(app.client,session))
    def select():
        serial[0]+=1;n=serial[0];verified[0]=None;export.setEnabled(False);detail.clear();node=master.currentItem()
        if not current():return
        if node is None:status.setText('Inventurbeleg auswählen.');return
        head=entries.get(node.data(0,Qt.UserRole))
        if not head:return
        status.setText('Beleg wird geprüft ...')
        def done(proof):
            if not current() or n!=serial[0]:return
            for row in proof['items']:
                j=row['journal'];node=QTreeWidgetItem([row['product_name'],row['product_number'],row['on_hand'],row['counted'],row['reserved'],row['difference'],j['operation_id'] if j else 'Keine Differenz'])
                detail.addTopLevelItem(node)
            verified[0]=head;export.setEnabled(True)
            status.setText(f"Beleg {head['count_reference']} | {head['summary']['counted_rows']} gezählt, {head['summary']['uncounted_rows']} ungezählt. Historisch, nur lesbar.")
        def fail(error):
            if current() and n==serial[0]:
                with QSignalBlocker(master):master.setCurrentItem(None)
                status.setText('Beleg konnte nicht verifiziert werden.')
        app._submit(lambda:service.proof(head),done,on_error=fail,foreground=False)
    master.currentItemChanged.connect(lambda *_:select())
    def export_selected():
        head=verified[0];n=serial[0];node=master.currentItem()
        if not current() or head is None or node is None or node.data(0,Qt.UserRole)!=head['count_reference']:return
        path,_=QFileDialog.getSaveFileName(dlg,'Inventurbeleg exportieren',f"Inventur-{head['count_reference']}.csv",'CSV (*.csv)')
        if not path or not current() or n!=serial[0] or verified[0] is not head:return
        if not path.lower().endswith('.csv'):
            status.setText('Bitte einen Dateinamen mit .csv wählen.');return
        export.setEnabled(False)
        def save(proof):
            if not current() or n!=serial[0] or verified[0] is not head:return
            device=QSaveFile(path);device.setDirectWriteFallback(False)
            try:
                data=history_csv(proof)
                if not device.open(QIODevice.WriteOnly) or device.write(data)!=len(data) or not device.commit():
                    raise OSError('Export nicht gespeichert')
            except (OSError,ValueError,TypeError,KeyError):
                device.cancelWriting();status.setText('CSV konnte nicht gespeichert werden. Die bisherige Datei bleibt unverändert.')
            else:status.setText(f"Historischer Beleg {head['count_reference']} als CSV gespeichert.")
            if current() and n==serial[0]:export.setEnabled(True)
        def fail(error):
            if current() and n==serial[0]:
                verified[0]=None;detail.clear()
                with QSignalBlocker(master):master.setCurrentItem(None)
                status.setText('Beleg nicht erneut bestätigt. CSV nicht gespeichert.')
        app._submit(lambda:service.proof(head),save,on_error=fail,foreground=False)
    export.clicked.connect(export_selected)
    def loaded(result):
        if not current():return
        with QSignalBlocker(master):
            for head in result['items']:
                ref=head['count_reference'];entries[ref]=head
                node=QTreeWidgetItem([head['created_at'],head['site_name'],str(head['summary']['counted_rows']),str(head['summary']['difference_rows']),ref]);node.setData(0,Qt.UserRole,ref);master.addTopLevelItem(node)
            master.setCurrentItem(None)
        status.setText(f"{len(entries)} gespeicherte Belege"+(' (100 neueste; weitere vorhanden)' if result['truncated'] else ''))
    def failed(error):
        if current():status.setText('Inventurhistorie konnte nicht geladen werden: '+str(error))
    app._inventory_dialog=dlg;app._modal_depth+=1;app._update_controls()
    def load():
        if current():app._submit(service.recent,loaded,on_error=failed,foreground=False)
    QTimer.singleShot(0,load)
    try:dlg.exec()
    finally:
        active[0]=False;verified[0]=None;entries.clear();master.clear();detail.clear();dlg.deleteLater();app._inventory_dialog=None;app._modal_depth-=1
        if app.session is session and app._generation==generation:app._update_controls();app._drain_live_refresh()
    return True
