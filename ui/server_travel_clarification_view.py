"""Company-safe internal clarification status from the original travel row."""
from uuid import uuid4
from copy import deepcopy
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QDialogButtonBox,QLabel,QTableWidget,QTableWidgetItem,
    QVBoxLayout,QHBoxLayout,QPushButton,QAbstractItemView,QHeaderView,QMessageBox)
from services.server_travel_clarifications import SharedTravelClarifications,allowed


class SharedClarificationView(QDialog):
    def __init__(self,parent,result,*,writable):
        super().__init__(parent)
        self.setWindowTitle('Firmeninterne Rückmeldungen / Klärungen')
        self.resize(820,430)
        self.rows=deepcopy(result['items']);self.choice=None
        self.writable=writable
        lay=QVBoxLayout(self)
        self.summary=QLabel(f"Reiseplanung – Revision {result['current_plan_revision']} | "+(
            "Anzeige auf 100 Klärungen begrenzt." if result['truncated'] else
            f"{len(self.rows)} firmeninterne Klärungen"))
        self.summary.setWordWrap(True);lay.addWidget(self.summary)
        self.table=QTableWidget(len(self.rows),5,self)
        self.table.setHorizontalHeaderLabels(['Status','Ziel','Zielrevision','Planrevision','Bearbeitet am'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        for i,row in enumerate(self.rows):
            stale=row['source_plan_stale']
            status=('Offen' if row['status']=='open' else 'Geklärt')+(' – älterer Planstand' if stale else '')
            vals=[status,'Reiseplanung' if row['target']['kind']=='travel-drafts' else 'Reisevertrag',
                  str(row['target']['revision']),str(row['source_travel']['revision']),row['created_at']]
            for j,value in enumerate(vals):
                cell=QTableWidgetItem(value);self.table.setItem(i,j,cell)
        lay.addWidget(self.table)
        self.details=QLabel('');self.details.setTextFormat(Qt.PlainText);self.details.setWordWrap(True);lay.addWidget(self.details)
        self.action=QPushButton('Status ändern');self.action.setEnabled(False);self.action.clicked.connect(self._choose)
        self.table.itemSelectionChanged.connect(self._selection)
        buttons=QDialogButtonBox(QDialogButtonBox.Close);buttons.rejected.connect(self.reject)
        strip=QHBoxLayout();strip.addWidget(self.action);strip.addStretch(1);strip.addWidget(buttons);lay.addLayout(strip)
        self.notice=QLabel('Nur interner Klärungsstatus. Keine Vertragsannahme, Buchung oder Mailversand.')
        self.notice.setWordWrap(True);lay.addWidget(self.notice)
    def _row(self):
        i=self.table.currentRow()
        return self.rows[i] if 0<=i<len(self.rows) and self.table.selectedItems() else None
    def _selection(self):
        row=self._row()
        if row is None:
            self.action.setEnabled(False);self.details.clear();return
        self.details.setText(f"Ziel-ID: {row['target']['id']}\nStatus zuletzt geändert durch: {row['changed_by']}")
        self.action.setText('Als geklärt markieren' if row['status']=='open' else 'Erneut öffnen')
        self.action.setEnabled(self.writable and not row['source_plan_stale'])
    def _choose(self):
        row=self._row()
        if row is None or not self.action.isEnabled() or row['source_plan_stale']:return
        status='clarified' if row['status']=='open' else 'open'
        if QMessageBox.question(self,'Nur internen Status ändern',
                ('Diese Klärung als geklärt markieren?' if status=='clarified' else 'Diese Klärung erneut öffnen?')+
                '\nDies bestätigt keine Vertragsannahme und löst keine Buchung oder E-Mail aus.')!=QMessageBox.Yes:return
        if not self.action.isEnabled() or self._row()!=row:return
        self.choice=(deepcopy(row),status,str(uuid4()));self.accept()
    def force_close_server_draft(self):
        self.choice=None;self.rows.clear();self.table.clearContents();self.details.clear();self.summary.clear();self.action.setEnabled(False);self.reject()


def can_open(win):
    source=win._shared_sources.get('order-drafts')
    return bool(source and source.loaded and source.allow_clarifications and win._resource=='order-drafts'
        and not win._busy and not win._modal_depth and win._pending_write is None and
        win.tabs.currentWidget() is win.server_order_documents_page() and
        allowed(win.client,win.session,shared=True) and win._active_order_view().server_travel_selection())


def open_shared(win):
    if not can_open(win):return
    session,generation=win.session,win._generation
    selected=win._active_order_view().server_travel_selection();source=win._shared_sources['order-drafts']
    service=SharedTravelClarifications(win.client,session)
    def current():
        row=win._active_order_view().server_travel_selection() if win.session is session and win._generation==generation else None
        return bool(row and row['id']==selected['id'] and row['revision']==selected['revision'] and
            source is win._shared_sources.get('order-drafts') and can_open(win))
    def refresh():
        if win.session is session and win._generation==generation and source is win._shared_sources.get('order-drafts'):
            win._load_rows()
    def loaded(result):
        if not current():return
        if result['current_plan_revision']!=selected['revision']:
            win.status.setText('Reiseplanung geändert. Klärungen erneut prüfen.');refresh();return
        dlg=SharedClarificationView(win,result,writable=win._shared_write_preview and allowed(win.client,session,shared=True,write=True))
        win._draft_editor=dlg;win._modal_depth+=1;win._update_controls()
        try:
            choice=deepcopy(dlg.choice) if dlg.exec()==QDialog.Accepted else None
        finally:
            win._draft_editor=None;win._modal_depth-=1;dlg.force_close_server_draft();dlg.deleteLater()
        win._update_controls()
        if not current():return
        if choice and allowed(win.client,session,shared=True,write=True) and win._shared_write_preview:
            row,status,operation=choice
            def done(value):
                if current():
                    from ui.server_travel_clarification_bell import changed
                    changed(win);refresh()
            def failed(error):
                if win.session is session and win._generation==generation:
                    win.status.setText('Status nicht bestätigt. Bitte Serverstand neu prüfen.')
                    source.clear_clarification_summaries();win.uebersicht_tab.refresh();win.beleg_dokumente_tab.refresh()
            # Exact expected revision, no blind retry; reopen list to reconcile
            # actual committed result after an uncertain response.
            win._submit(lambda:service.change(row,status,operation),done,on_error=failed)
        else:win._drain_live_refresh()
    win._submit(lambda:service.list(selected['id']),loaded)
