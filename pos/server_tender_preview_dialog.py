"""Native cashier-style hypothetical tender calculation; deliberately no pay/issue."""
from copy import deepcopy
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,
    QComboBox,QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QDialogButtonBox)
from core.cash_tender_preview import calculate,parse_cents,format_cents,MAX_TENDERS

LABELS={"cash":"Bar","card":"Karte","on_account":"Rechnung","split":"Aufteilen"}
def money(cents):return format_cents(cents)+" EUR"

class TenderPreviewDialog(QDialog):
    """Same native payment-row/table pattern as SplitZahlungDialog, no provider."""
    def __init__(self,parent,mode,data,initial,submit,valid):
        super().__init__(parent)
        self.setWindowTitle(LABELS[mode]+" – unverbindliche Zahlvorschau")
        self.setModal(True);self.setMinimumWidth(560)
        self.mode=mode;self.data=deepcopy(data);self.gross=data["totals"]["gross_cents"]
        self.tenders=[];self._submit=submit;self._valid=valid;self._loading=False;self._closed=False
        self.result=deepcopy(initial);self._confirmed=True
        v=QVBoxLayout(self)
        self.lbl_total=QLabel("Warenkorb: "+money(self.gross))
        font=QFont();font.setBold(True);font.setPointSize(16);self.lbl_total.setFont(font);v.addWidget(self.lbl_total)
        totals=data["totals"]
        self.lbl_tax=QLabel("Netto: "+money(totals["net_cents"])+"  |  Steuer: "+money(totals["tax_cents"])+"  |  Rabatt: "+money(totals["position_discount_cents"]+totals["receipt_discount_cents"]))
        v.addWidget(self.lbl_tax)
        groups=[g["tax"].rstrip("0").rstrip(".").replace(".",",")+" %: "+money(g["tax_cents"]) for g in totals["tax_groups"]]
        self.lbl_groups=QLabel("Steuergruppen: "+"  |  ".join(groups));self.lbl_groups.setWordWrap(True);v.addWidget(self.lbl_groups)
        self.lbl_register=QLabel("Kassenbestand / Wechselgeldverfügbarkeit: nicht verfügbar. Keine Zahlung, kein Kunde freigegeben, kein Bon.")
        self.lbl_register.setWordWrap(True);v.addWidget(self.lbl_register)
        row=QHBoxLayout();row.addWidget(QLabel("Methode:"));self.methode=QComboBox()
        for kind in (("cash","card") if mode=="split" else (mode,)):
            self.methode.addItem(LABELS[kind],kind)
        row.addWidget(self.methode);row.addWidget(QLabel("Teilbetrag:"))
        self.e_betrag=QLineEdit(format_cents(self.gross));self.e_betrag.setMaximumWidth(110);row.addWidget(self.e_betrag)
        self.b_rest=QPushButton("Rest");self.b_rest.setProperty("class","secondary");self.b_rest.clicked.connect(self._rest);row.addWidget(self.b_rest)
        v.addLayout(row)
        row2=QHBoxLayout();self.lbl_tip=QLabel("Trinkgeld:");row2.addWidget(self.lbl_tip)
        self.e_tip=QLineEdit("0");self.e_tip.setMaximumWidth(110);row2.addWidget(self.e_tip)
        self.lbl_given=QLabel("Gegeben (hypothetisch):");row2.addWidget(self.lbl_given)
        self.e_given=QLineEdit("");self.e_given.setMaximumWidth(110);row2.addWidget(self.e_given)
        self.b_exact=QPushButton("Passend");self.b_exact.setProperty("class","secondary");self.b_exact.clicked.connect(self._exact);row2.addWidget(self.b_exact)
        self.b_add=QPushButton("In Vorschau übernehmen");self.b_add.clicked.connect(self._add);row2.addWidget(self.b_add)
        v.addLayout(row2)
        self.liste=QTableWidget(0,5);self.liste.setHorizontalHeaderLabels(["Methode","Teilbetrag","Trinkgeld","Gegeben","Rechn. Rückgeld"])
        self.liste.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.liste.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.addWidget(self.liste,1)
        self.lbl_rest=QLabel();font2=QFont();font2.setBold(True);font2.setPointSize(14);self.lbl_rest.setFont(font2);v.addWidget(self.lbl_rest)
        self.lbl_plan=QLabel();self.lbl_plan.setWordWrap(True);v.addWidget(self.lbl_plan)
        self.lbl_status=QLabel();self.lbl_status.setWordWrap(True);v.addWidget(self.lbl_status)
        bottom=QHBoxLayout();self.b_remove=QPushButton("Letzten Betrag entfernen");self.b_remove.setProperty("class","danger");self.b_remove.clicked.connect(self._remove);bottom.addWidget(self.b_remove)
        self.b_check=QPushButton("Zentral berechnen");self.b_check.clicked.connect(self._check);bottom.addWidget(self.b_check);bottom.addStretch()
        close=QDialogButtonBox(QDialogButtonBox.Close);close.rejected.connect(self.reject);bottom.addWidget(close);v.addLayout(bottom)
        self.methode.currentIndexChanged.connect(self._controls)
        self._render()
    def _active(self):return not self._closed and self._valid()
    def _rest(self):
        if not self._active() or self._loading:return
        self.e_betrag.setText(format_cents(self.result["remaining_cents"]))
    def _exact(self):
        if not self._active() or self._loading:return
        try:self.e_given.setText(format_cents(parse_cents(self.e_betrag.text())+parse_cents(self.e_tip.text())))
        except ValueError:self.lbl_status.setText("Bitte gültige Beträge eingeben.")
    def _controls(self,*_):
        active=self._active() and not self._loading;kind=self.methode.currentData()
        can_add=active and self.result["remaining_cents"]>0 and len(self.tenders)<MAX_TENDERS
        self.methode.setEnabled(can_add and self.mode=="split")
        self.e_betrag.setEnabled(can_add);self.b_rest.setEnabled(can_add)
        self.e_tip.setVisible(kind!="on_account");self.lbl_tip.setVisible(kind!="on_account")
        for w in (self.e_given,self.lbl_given,self.b_exact):w.setVisible(kind=="cash")
        self.e_tip.setEnabled(can_add);self.e_given.setEnabled(can_add);self.b_exact.setEnabled(can_add)
        self.b_add.setEnabled(can_add);self.b_remove.setEnabled(active and bool(self.tenders));self.b_check.setEnabled(active)
    def _render(self):
        self.liste.setRowCount(len(self.tenders))
        for i,row in enumerate(self.tenders):
            cash=row["kind"]=="cash";tip=row.get("tip_cents",0)
            values=(LABELS[row["kind"]],money(row["applied_cents"]),money(tip),money(row["received_cents"]) if cash else "–",
                    money(row["received_cents"]-row["applied_cents"]-tip) if cash else "–")
            for j,text in enumerate(values):self.liste.setItem(i,j,QTableWidgetItem(text))
        r=self.result;self.lbl_rest.setText("Noch einzuplanen: "+money(r["remaining_cents"]))
        self.lbl_plan.setText("Rechnerisches Rückgeld: "+money(r["hypothetical_change_cents"])+
            "  |  Kartensumme hypothetisch: "+money(r["hypothetical_card_due_cents"])+
            "  |  Rechnung hypothetisch: "+money(r["hypothetical_on_account_cents"])+
            "  |  Trinkgeld gesamt: "+money(r["tip_cents"]))
        self.lbl_status.setText("Zentral bestätigte Berechnung – unverbindlich, keine Zahlung." if self._confirmed else
            "Rechnerischer Entwurf – noch nicht zentral bestätigt.")
        self._controls()
    def _add(self):
        if not self.b_add.isEnabled() or not self._active() or self._loading:return
        try:
            kind=self.methode.currentData();row={"kind":kind,"applied_cents":parse_cents(self.e_betrag.text())}
            if kind!="on_account":row["tip_cents"]=parse_cents(self.e_tip.text())
            if kind=="cash":row["received_cents"]=parse_cents(self.e_given.text())
            rows=self.tenders+[row];result=calculate(self.data,self.mode,rows)
        except (ValueError,TypeError):
            self.lbl_status.setText("Ungültiger Teilbetrag, gegebener Betrag oder Trinkgeld.");return
        self.tenders=rows;self.result=result;self._confirmed=False;self.e_tip.setText("0");self.e_given.clear()
        self.e_betrag.setText(format_cents(result["remaining_cents"]));self._render()
    def _remove(self):
        if not self._active() or self._loading or not self.tenders:return
        self.tenders.pop();self.result=calculate(self.data,self.mode,self.tenders);self._confirmed=False
        self.e_betrag.setText(format_cents(self.result["remaining_cents"]));self.e_given.clear();self.e_tip.setText("0");self._render()
    def _check(self):
        if not self._active() or self._loading:return
        self._loading=True;self._confirmed=False;rows=deepcopy(self.tenders);self._controls()
        self.lbl_status.setText("Aktueller zentraler Warenkorb wird geprüft …")
        def done(result):
            if not self._active() or self.tenders!=rows:return
            self._loading=False;self.result=result;self._confirmed=True;self._render()
        def failed(error):
            if not self._active():return
            self._loading=False;self._confirmed=False;self._controls()
            self.lbl_status.setText("Nicht zentral bestätigt. "+str(error))
        self._submit(rows,done,failed)
    def clear_scope(self):
        self._closed=True;self.tenders=[];self.data={};self.result={}
        self.liste.setRowCount(0)
        for field in (self.e_betrag,self.e_given,self.e_tip):field.clear()
        for label in (self.lbl_total,self.lbl_tax,self.lbl_groups,self.lbl_rest,self.lbl_plan,self.lbl_status):label.clear()
        self.reject()
