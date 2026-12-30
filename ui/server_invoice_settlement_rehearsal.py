"""Standard payment ribbon callbacks, available solely for nonpayable TESTINV."""
from decimal import Decimal
from uuid import uuid4
from PySide6.QtWidgets import QInputDialog,QMessageBox
from services.server_invoice_settlement_rehearsal import SettlementRehearsal,allowed
import re


def selected(win):
    source=win._shared_sources.get("order-drafts")
    if not (win._shared_ui and win._shared_write_preview and win._resource=="order-drafts" and source and source.loaded and source.rehearsal_scope):return None
    view=win._active_order_view()
    row=view.server_invoice_selection() or view.server_followup_selection()
    return row if allowed(win.client,win.session,row) else None


def can_open(win):
    return selected(win) is not None and not win._busy and not win._modal_depth and win._pending_write is None and win._shared_saved_number is None


def money(cents):return f"{Decimal(cents)/100:.2f} EUR"


def ask_amount(win,title,text,max_cents):
    value,ok=QInputDialog.getText(win,title,text)
    if not ok:return None
    raw=value.strip().replace(",",".")
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?",raw):return None
    cents=int(Decimal(raw)*100)
    return cents if 1<=cents<=max_cents else None


def run(win,mode):
    if mode not in ("full","partial","reverse") or not can_open(win):return
    row=selected(win);session=win.session;generation=win._generation
    adapter=SettlementRehearsal(win.client,session)
    def current():return generation==win._generation and session is win.session and not session.expired and selected(win)==row
    def received(proof):
        if not current():return
        state=proof["state"];title="TESTINV - nur technischer Ausgleich"
        overview=f"{row['rehearsal_number']}\nNicht zahlbarer Test. Keine echte Zahlung, Rückerstattung, Quittung oder Buchung.\n\nTestbetrag: {money(state['total_cents'])}\nTestausgleich: {money(state['paid_cents'])}\nTestrest: {money(state['remaining_cents'])}\n"
        win._modal_depth+=1;win._update_controls()
        amount=None;reverse=None;kind="payment";confirm=False
        try:
            if mode=="full":
                amount=state["remaining_cents"] or None
            elif mode=="partial" and state["remaining_cents"]>0:
                amount=ask_amount(win,title,overview+"Weiterer fiktiver Testbetrag in EUR:",state["remaining_cents"])
            elif mode=="reverse":
                kind="reversal";options=adapter.reversals(row,proof)
                if options:
                    labels=[f"{money(n)} rücknehmbar | {op}" for op,n in options]
                    text,ok=QInputDialog.getItem(win,title,overview+"Testzahlung zur Rücknahme auswählen:",labels,0,False)
                    if ok and text in labels:
                        reverse,max_cents=options[labels.index(text)]
                        amount=ask_amount(win,title,overview+"Fiktiver Rücknahmebetrag in EUR:",max_cents)
            if amount is not None and current():
                confirm=QMessageBox.question(win,title,overview+f"Nur {'Testausgleich' if kind=='payment' else 'Testrücknahme'} über {money(amount)} speichern?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
        finally:win._modal_depth-=1
        if confirm and current() and can_open(win):
            win._pending_write={"resource":"invoice-settlement-rehearsal","selected":row,"proof":proof,"command":{"kind":kind,"amount_cents":amount,"evidence_id":str(uuid4()),"reversal_of":reverse},"key":str(uuid4()),"in_flight":False}
            win._send_pending();return
        if current():win.status.setText("Nur Testausgleich: kein neuer Vorgang gespeichert.")
        win._update_controls();win._drain_live_refresh()
    win.status.setText("Technischer TESTINV-Ausgleich wird geprüft.")
    win._submit(lambda:adapter.load(row),received)
