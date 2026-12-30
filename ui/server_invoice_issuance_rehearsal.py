"""Use the original Ausgabe prüfen action, with explicit synthetic-only confirmation."""
from uuid import uuid4
from PySide6.QtWidgets import QMessageBox
from services.server_invoice_issuance_rehearsal import InvoiceRehearsal,allowed


def run_rehearsal(win,selection,selected,session,generation):
    def current():return generation==win._generation and session is win.session and not session.expired and win._resource=="order-drafts" and selection()==selected and allowed(win.client,session,write=True)
    def received(evidence):
        if not current():return
        n=evidence["numbering"];totals=evidence["totals"]
        text=("Nur synthetischer Ausstellungstest – keine echte Rechnung, Zahlung, Buchung oder Ausgabe.\n\n"
              f"Empfänger: {evidence['recipient_name']} (Revision {evidence['recipient']['revision']})\nFirma: {evidence['company_name']} (Revision {evidence['company_profile_revision']})\nIssuer: {evidence['issuer']}\nEntwurf: Revision {evidence['revision']}\nVorlage: Revision {evidence['binding_revision']}\n"
              f"Netto: {totals['net']} EUR | MwSt.: {totals['vat']} EUR | Brutto: {totals['gross']} EUR\nTestnummernformat: {n['prefix']}-{n['period']}-"+"#"*n['width']+"\n\nTestarchiv unveränderlich erstellen?")
        if evidence["parent"]:text+=f"\nBezugsauftrag: {evidence['parent']['number']} (Revision {evidence['parent']['revision']})"
        win._modal_depth+=1;win._update_controls()
        try:accepted=QMessageBox.question(win,"Rechnung – technischer Ausstellungstest",text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
        finally:win._modal_depth-=1
        if accepted and current() and win._shared_can_preflight():
            win._pending_write={"resource":"invoice-rehearsal","selected":selected,"evidence":evidence,"key":str(uuid4()),"in_flight":False};win._send_pending();return
        win._update_controls();win._drain_live_refresh()
    win.status.setText("Synthetische Ausgabeprüfung läuft.")
    win._submit(lambda:InvoiceRehearsal(win.client,session).readiness(selected),received)
