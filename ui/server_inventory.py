"""Native, ausdrücklich freigeschaltete Server-Lagerpilot-Verwaltung."""
from __future__ import annotations

from decimal import Decimal
from uuid import uuid4
import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from services.server_client import ServerError
from ui.sizing import fit_to_screen


def _fmt_quantity(value):
    # The common fmt_menge uses a float/general format (six significant
    # digits), which is unsuitable for exact quantities confirmed in this pilot.
    text=format(Decimal(value),"f")
    if "." in text:text=text.rstrip("0").rstrip(".")
    return text.replace(".",",")

def _button(text,secondary=False):
    button=QPushButton(text)
    if secondary:button.setProperty("class","secondary")
    return button

class ServerInventoryDialog(QDialog):
    """Getrennte Lagerliste; keine lokale WWS, Kasse oder Ausgabe."""
    def __init__(self,workspace):
        super().__init__(workspace)
        self.workspace=workspace;self.client=workspace.client
        self.session=workspace.session;self.generation=workspace._generation
        self.sites=[];self.products=[];self.balances=[]
        self._busy=False;self._closing=False;self._pending=workspace._inventory_pending
        self.unconfirmed=self._pending is not None;self._loaded_ok=False;self._catalog_complete=False
        self.setWindowTitle("Lagerverwaltung · Serverpilot")
        layout=QVBoxLayout(self)
        heading=QLabel("Zentrale Lagerbestände");heading.setProperty("class","title");layout.addWidget(heading)
        note=QLabel("Pilotbuchungen ändern den Bestand der gewählten Serverfirma. Keine Kasse, Rechnung oder lokale WWS.")
        note.setWordWrap(True);layout.addWidget(note)
        member=next((m for m in self.session.memberships if (m.get("tenant_id"),m.get("company_id"))==(self.session.tenant_id,self.session.company_id)),{})
        self.company_label=QLabel("Unternehmen: "+str(member.get("company_name") or "Aktive Serverfirma"))
        self.company_label.setTextFormat(Qt.PlainText);self.company_label.setWordWrap(True);layout.addWidget(self.company_label)
        row=QHBoxLayout()
        self.reload=_button("Aktualisieren",True);self.reload.clicked.connect(self.refresh);row.addWidget(self.reload)
        self.site_name=QLineEdit();self.site_name.setPlaceholderText("Neuer Lagerort");self.site_name.setAccessibleName("Lagerort")
        row.addWidget(self.site_name,1)
        self.create_site=_button("Lagerort anlegen");self.create_site.clicked.connect(self._create_site);row.addWidget(self.create_site)
        layout.addLayout(row)
        self.table=QTableWidget(0,5);self.table.setHorizontalHeaderLabels(["Lagerort","Artikel","Bestand","Reserviert","Verfügbar"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows);self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch)
        for i in range(2,5):self.table.horizontalHeader().setSectionResizeMode(i,QHeaderView.ResizeToContents)
        layout.addWidget(self.table,1)
        form=QFormLayout()
        self.action=QComboBox();self.action.addItem("Wareneingang","receipt");self.action.addItem("Umlagerung","transfer")
        self.action.currentIndexChanged.connect(self._controls)
        self.source=QComboBox();self.destination=QComboBox();self.product=QComboBox()
        self.qty=QLineEdit();self.qty.setPlaceholderText("z. B. 2,500")
        form.addRow("Aktion",self.action);form.addRow("Lagerort",self.source)
        form.addRow("Ziellager",self.destination);form.addRow("Artikel",self.product);form.addRow("Menge",self.qty)
        layout.addLayout(form)
        self.status=QLabel("Lagerdaten werden geladen …");self.status.setWordWrap(True);self.status.setTextFormat(Qt.PlainText);layout.addWidget(self.status)
        footer=QHBoxLayout();self.retry=_button("Offene Buchung erneut prüfen",True);self.retry.clicked.connect(self._retry)
        self.reconcile=_button("Manueller Abgleich bestätigt",True);self.reconcile.clicked.connect(self._reconcile)
        self.apply=_button("Buchung bestätigen");self.apply.clicked.connect(self._prepare_command)
        self.close_button=_button("Schließen",True);self.close_button.clicked.connect(self.reject)
        footer.addWidget(self.retry);footer.addWidget(self.reconcile);footer.addStretch();footer.addWidget(self.apply);footer.addWidget(self.close_button);layout.addLayout(footer)
        fit_to_screen(self,850,650,min_w=500,min_h=430);self._controls()

    def _active(self):
        return (not self._closing and self.session is not None and self.session is self.workspace.session
                and self.generation==self.workspace._generation and not self.session.expired
                and self.client.inventory_allowed(self.session,"read"))

    def _controls(self):
        ready=self._active() and not self._busy
        permitted=ready and self.client.inventory_allowed(self.session,"write")
        write=permitted and self._pending is None and self._loaded_ok and not self.workspace._inventory_reconcile_required
        self.reload.setEnabled(bool(ready));self.create_site.setEnabled(bool(write))
        self.apply.setEnabled(bool(write and self._catalog_complete and self.source.count() and self.product.count()))
        self.destination.setEnabled(bool(write and self.action.currentData()=="transfer"))
        for widget in (self.action,self.source,self.product,self.qty,self.site_name):widget.setEnabled(bool(write))
        self.retry.setVisible(self._pending is not None);self.retry.setEnabled(bool(permitted and self._pending))
        self.reconcile.setVisible(self.workspace._inventory_reconcile_required)
        self.reconcile.setEnabled(bool(permitted and self._loaded_ok and self._pending is None and self.workspace._inventory_reconcile_required))
        self.close_button.setEnabled(not self._busy)

    def _submit(self,fn,done,failed=None):
        if not self._active() or self._busy or self.workspace._busy:return
        self._busy=True;self._controls()
        def ok(result):
            if not self._active():return
            self._busy=False
            try:done(result)
            except (ServerError, KeyError, TypeError, ValueError, ArithmeticError):
                self._loaded_ok=False;self.status.setText("Server-Lagerdaten konnten nicht verarbeitet werden. Erneut aktualisieren.")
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
        self._loaded_ok=False
        client,session=self.client,self.session
        self.status.setText("Lagerdaten werden aktualisiert …")
        self._submit(lambda:(client.inventory_list(session,"sites"),client.list(session,"products"),
                            client.inventory_list(session,"balances")),self._loaded)

    def _loaded(self,result):
        self.sites, catalog, self.balances=result
        self.products, limited=catalog
        self._catalog_complete=not limited
        # Preserve current picker identities across refresh, not row indices.
        for combo,rows,label in ((self.source,self.sites,lambda r:r["name"]),
                                (self.destination,self.sites,lambda r:r["name"]),
                                (self.product,self.products,lambda r:str(r["data"].get("artikelnr",""))+" · "+str(r["data"].get("name","")))):
            old=combo.currentData();combo.clear()
            for item in rows:
                if item.get("active") is False or item.get("data",{}).get("aktiv") is False:continue
                combo.addItem(label(item),item["id"])
            index=combo.findData(old)
            if index>=0:combo.setCurrentIndex(index)
        site_names={x["id"]:x["name"] for x in self.sites}
        product_names={x["id"]:str(x["data"].get("artikelnr",""))+" · "+str(x["data"].get("name","")) for x in self.products}
        self.table.setRowCount(0)
        for balance in self.balances:
            row=self.table.rowCount();self.table.insertRow(row)
            values=(site_names.get(balance["site_id"],"Lagerort nicht angezeigt"),
                    product_names.get(balance["product_id"],"Artikel nicht angezeigt"),
                    *(_fmt_quantity(balance[key]) for key in ("on_hand","reserved","available")))
            for i,value in enumerate(values):
                item=QTableWidgetItem(str(value))
                if i>=2:item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                self.table.setItem(row,i,item)
        self._loaded_ok=True
        if self._pending:self.status.setText("Buchung unbestätigt. Nur denselben Vorgang erneut prüfen.")
        elif self.workspace._inventory_reconcile_required:self.status.setText("Eine frühere Lagerbuchung wurde vor Sperre/Abmeldung nicht bestätigt. Bitte manuell klären und Abgleich bestätigen, bevor erneut gebucht wird.")
        elif limited:self.status.setText("Artikelliste begrenzt. Lagerbuchungen bleiben deaktiviert.")
        else:self.status.setText("Bestände aktualisiert.")

    def _create_site(self):
        if not self.create_site.isEnabled():return
        name=self.site_name.text().strip()
        if not name or len(name)>160 or any(ord(c)<32 or ord(c)==127 for c in name):self.status.setText("Bitte einen Lagerortnamen eingeben.");return
        if QMessageBox.question(self,"Lagerort anlegen",f"Lagerort „{name}“ in der aktuellen Serverfirma anlegen?",
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not self._active() or self._busy or not self.create_site.isEnabled():return
        self._pending=("site",{"id":str(uuid4()),"name":name});self._send_pending()

    def _prepare_command(self):
        if not self.apply.isEnabled():return
        qty=self.qty.text().strip().replace(",",".");action=self.action.currentData()
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,3})?",qty) or not 0<Decimal(qty)<=10**9:
            self.status.setText("Positive Menge mit maximal drei Nachkommastellen erforderlich.");return
        source=self.source.currentData();product=self.product.currentData();dest=self.destination.currentData()
        if not source or not product or (action=="transfer" and (not dest or dest==source)):
            self.status.setText("Bitte gültige Lagerorte und Artikel auswählen.");return
        data={"operation_id":str(uuid4()),"action":action,"site_id":source,"product_id":product,"quantity":qty}
        target=""
        if action=="transfer":data["to_site_id"]=dest;target=" nach "+self.destination.currentText()
        text=f"{self.action.currentText()}: {_fmt_quantity(qty)} · {self.product.currentText()} · {self.source.currentText()}{target}. Buchung in der aktuellen Serverfirma durchführen?"
        if QMessageBox.question(self,"Zentrale Lagerbuchung",text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not self._active() or self._busy or not self.apply.isEnabled():return
        self._pending=("command",data);self._send_pending()

    def _reconcile(self):
        if not self.reconcile.isEnabled():return
        if QMessageBox.question(self,"Offene Lagerbuchung klären",
            "Wurde die unbestätigte Lagerbuchung manuell geklärt? Erst dann neue Buchungen freigeben. Ein Abgleich allein führt keine Buchung durch.",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not self._active() or self._busy or not self.reconcile.isEnabled():return
        self.workspace._inventory_reconcile_required=False
        self.status.setText("Manueller Abgleich bestätigt.");self._controls()

    def _retry(self):
        if not self.retry.isEnabled():return
        if QMessageBox.question(self,"Offene Buchung prüfen","Denselben Vorgang mit unveränderter Vorgangs-ID erneut anfragen?",
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self._send_pending()

    def _send_pending(self):
        if not self._pending or not self._active() or self._busy or self.workspace._busy or not self.client.inventory_allowed(self.session,"write"):return
        kind,data=self._pending;client,session=self.client,self.session
        self.unconfirmed=True;self.status.setText("Serverbuchung wird bestätigt …")
        fn=(lambda:client.inventory_create_site(session,data)) if kind=="site" else (lambda:client.inventory_command(session,data))
        def confirmed(result):
            self._pending=None;self.unconfirmed=False;self.site_name.clear();self.qty.clear();self.refresh()
        def failed(exc):
            if exc.uncertain:self.status.setText("Buchung unbestätigt. Nur denselben Vorgang erneut prüfen, nicht neu buchen.")
            else:
                self._pending=None;self.unconfirmed=False;self._loaded_ok=False
                self.status.setText(str(exc)+" Vor einer neuen Buchung bitte aktualisieren.")
        self._submit(fn,confirmed,failed)

    def force_close(self):
        self._closing=True;self.session=None;self._pending=None;self.sites=[];self.products=[];self.balances=[]
        self.table.setRowCount(0);self.source.clear();self.destination.clear();self.product.clear()
        self.site_name.clear();self.qty.clear();self.status.clear();self.company_label.clear()
        for box in self.findChildren(QMessageBox):box.reject()
        super().reject()

    def reject(self):
        if self._closing:super().reject();return
        if self._busy:return
        if self._pending is not None:
            if QMessageBox.question(self,"Buchung unbestätigt","Eine Buchung ist unbestätigt. Vor einer neuen Buchung den Serverbestand überprüfen. Trotzdem schließen?",
                                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            if self._active():self.workspace._inventory_pending=self._pending
        self.force_close()

    def closeEvent(self,event):
        if self._closing:event.accept();return
        self.reject()
        if self._closing:event.accept()
        else:event.ignore()
