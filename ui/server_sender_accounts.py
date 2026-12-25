"""Native sender identity management in the central company profile."""
from uuid import uuid4
import json
from PySide6.QtCore import Qt,Signal,QSignalBlocker
from PySide6.QtWidgets import (QApplication,QCheckBox,QComboBox,QDialog,QDialogButtonBox,QFormLayout,QHBoxLayout,
    QHeaderView,QLabel,QLineEdit,QPushButton,QTableWidget,QTableWidgetItem,QVBoxLayout)
from ui.sizing import app_icon,fit_to_screen


class ServerSenderAccountsDialog(QDialog):
    save_requested=Signal(object)
    probe_requested=Signal(object)

    def __init__(self,parent,items,*,tenant_id=None,company_id=None):
        super().__init__(parent)
        self.setWindowTitle("Mailkonten · Unternehmen")
        self.setWindowIcon(app_icon());self._saving=False
        self.rows=list(items);self.ident=None;self.revision=0;self._pending=None
        self.tenant_id=tenant_id;self.company_id=company_id
        layout=QVBoxLayout(self)
        self.table=QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["Name","E-Mail-Adresse","Nutzung","Status"])
        self.table.verticalHeader().hide();self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SingleSelection);self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3,QHeaderView.ResizeToContents)
        layout.addWidget(self.table,1)
        form=QFormLayout();layout.addLayout(form)
        self.label=QLineEdit();self.label.setMaxLength(120);self.address=QLineEdit();self.address.setMaxLength(320)
        self.scope=QComboBox();self.scope.addItem("Nur angemeldeter Benutzer","personal");self.scope.addItem("Alle berechtigten Benutzer der Firma","company")
        self.active=QCheckBox("Für Entwürfe auswählbar");self.active.setChecked(True)
        form.addRow("Bezeichnung",self.label);form.addRow("E-Mail-Adresse",self.address)
        form.addRow("Nutzung",self.scope);form.addRow("",self.active)
        self.info=QLabel("SMTP-Zuordnung durch Serverbetreiber erforderlich. Die Verbindungsprüfung sendet keine E-Mail.")
        self.info.setWordWrap(True);self.info.setTextFormat(Qt.PlainText);layout.addWidget(self.info)
        row=QHBoxLayout();layout.addLayout(row)
        self.new_button=QPushButton("Neu");self.save_button=QPushButton("Speichern")
        self.probe_button=QPushButton("Verbindung prüfen");self.binding_button=QPushButton("Zuordnung kopieren")
        self.close_button=QPushButton("Schließen");row.addWidget(self.new_button);row.addWidget(self.save_button);row.addWidget(self.probe_button);row.addWidget(self.binding_button);row.addStretch();row.addWidget(self.close_button)
        self.new_button.clicked.connect(self.new);self.save_button.clicked.connect(self.save);self.close_button.clicked.connect(self.reject)
        self.table.itemSelectionChanged.connect(self._selection)
        self.probe_button.clicked.connect(self.probe);self.binding_button.clicked.connect(self.copy_binding)
        self.label.textChanged.connect(self._probe_controls);self.address.textChanged.connect(self._probe_controls)
        self.scope.currentIndexChanged.connect(self._probe_controls);self.active.toggled.connect(self._probe_controls)
        self._populate();self.new();fit_to_screen(self,780,520)

    def _populate(self):
        self.rows.sort(key=lambda r:(r["label"].casefold(),r["id"]))
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.rows))
            for i,r in enumerate(self.rows):
                for j,v in enumerate((r["label"],r["address"],"Firma" if r["scope"]=="company" else "Persönlich",
                                      {"not_connected":"Nicht verbunden","configured":"SMTP konfiguriert","authenticated":"SMTP-Anmeldung bestätigt"}[r["authorization"]] if r["active"] else "Deaktiviert")):
                    item=QTableWidgetItem(v);self.table.setItem(i,j,item)
            if self.ident:
                idx=next((i for i,r in enumerate(self.rows) if r["id"]==self.ident),-1)
                if idx>=0:self.table.selectRow(idx)

    def _selection(self):
        if self._saving or self._pending:return
        i=self.table.currentRow()
        if not 0<=i<len(self.rows):return
        r=self.rows[i];self.ident=r["id"];self.revision=r["revision"]
        self.label.setText(r["label"]);self.address.setText(r["address"])
        self.scope.setCurrentIndex(self.scope.findData(r["scope"]));self.scope.setEnabled(False);self.active.setChecked(r["active"]);self._probe_controls()

    def new(self):
        if self._saving or self._pending:return
        with QSignalBlocker(self.table):self.table.clearSelection()
        self.ident=str(uuid4());self.revision=0;self.label.clear();self.address.clear()
        self.scope.setCurrentIndex(0);self.scope.setEnabled(True);self.active.setChecked(True);self.label.setFocus();self._probe_controls()

    def _probe_row(self):
        return next((r for r in self.rows if r["id"]==self.ident and r["revision"]==self.revision),None)

    def _probe_controls(self,*args):
        row=self._probe_row()
        self.binding_button.setEnabled(bool(not self._saving and row and self.tenant_id and self.company_id))
        self.probe_button.setEnabled(bool(not self._saving and not self._pending and row and row["active"]
            and row["authorization"] in ("configured","authenticated") and self.label.text().strip()==row["label"]
            and self.address.text().strip()==row["address"] and self.scope.currentData()==row["scope"] and self.active.isChecked()))

    def copy_binding(self):
        row=self._probe_row()
        if not self.binding_button.isEnabled() or row is None:return
        binding={"tenant_id":self.tenant_id,"company_id":self.company_id,"sender_id":row["id"],"revision":row["revision"],"address":row["address"]}
        QApplication.clipboard().setText(json.dumps(binding,ensure_ascii=False,indent=2))
        self.info.setText("Zuordnung ohne Zugangsdaten kopiert. SMTP-Parameter ergänzt der Serverbetreiber.")

    def probe(self):
        if not self.probe_button.isEnabled():return
        self._set_busy(True);self.info.setText("Verschlüsselte SMTP-Anmeldung wird geprüft …")
        self.probe_requested.emit({"id":self.ident,"revision":self.revision})

    def probed(self,row):
        self.rows=[r for r in self.rows if r["id"]!=row["id"]]+[row]
        self._populate();self._set_busy(False);self._selection()
        self.info.setText("SMTP-Anmeldung bestätigt. Keine E-Mail gesendet. Status gilt fünf Minuten.")

    def probe_failed(self,message):
        row=self._probe_row()
        if row and row["authorization"]=="authenticated":row["authorization"]="configured"
        self._populate();self._set_busy(False);self.info.setText(message)

    def save(self):
        if self._saving:return
        if not self._pending:
            data={"label":self.label.text().strip(),"address":self.address.text().strip(),"scope":self.scope.currentData(),"active":self.active.isChecked()}
            if not data["label"] or not data["address"]:
                self.info.setText("Bitte Bezeichnung und E-Mail-Adresse eingeben.");return
            self._pending={"id":self.ident,"revision":self.revision,"data":data}
        self._set_busy(True);self.info.setText("Absenderidentität wird gespeichert …")
        self.save_requested.emit(self._pending)

    def _set_busy(self,busy):
        self._saving=busy;editable=not busy and self._pending is None
        for widget in (self.table,self.label,self.address,self.active,self.new_button):widget.setEnabled(editable)
        self.scope.setEnabled(editable and self.revision==0)
        self.save_button.setEnabled(not busy);self.close_button.setEnabled(not busy);self._probe_controls()

    def saved(self,row):
        self._pending=None;self.ident=row["id"];self.revision=row["revision"]
        self.rows=[r for r in self.rows if r["id"]!=row["id"]]+[row]
        self._populate();self._set_busy(False);self._selection()
        self.info.setText("Gespeichert. SMTP-Anmeldung muss separat bestätigt werden.")

    def failed(self,message,*,uncertain=False):
        if not uncertain:self._pending=None
        self._set_busy(False);self.info.setText(message+(" Erneut speichern wiederholt exakt dieselbe Änderung." if uncertain else ""))

    def reject(self):
        if not self._saving:super().reject()

    def force_close(self):
        self._saving=False;self._pending=None;self.rows=[];self.table.setRowCount(0);self.label.clear();self.address.clear();self.info.clear()
        super().reject()
