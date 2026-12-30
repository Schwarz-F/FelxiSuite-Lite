"""Native PDF-Leseansicht ausschließlich aus verifizierten Serverbytes."""
from PySide6.QtCore import QBuffer,QByteArray,QIODevice
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton
from services.server_client import DraftPreview,ConfirmedOrderPreview,FollowupDraftPreview,StandaloneInvoicePreview
from services.server_confirmation_archive import ArchivedConfirmationPreview
from services.server_contract_drafts import ContractDraftPreview
from services.server_travel_drafts import TravelDraftPreview
from services.server_creditor_invoice_drafts import CreditorDraftPreview
from services.server_travel_contract_invoices import LinkedInvoicePreview
from services.server_invoice_issuance_rehearsal import RehearsalPreview
from ui.sizing import fit_to_screen
from ui.native_pdf_view import native_pdf_view


class ServerDraftPreviewDialog(QDialog):
    def __init__(self,parent,preview):
        if not isinstance(preview,DraftPreview):raise ValueError("Unbestätigter Vorschaustand")
        super().__init__(parent)
        confirmed=isinstance(preview,ConfirmedOrderPreview)
        followup=isinstance(preview,FollowupDraftPreview)
        archived=isinstance(preview,ArchivedConfirmationPreview)
        invoice=isinstance(preview,StandaloneInvoicePreview)
        contract=isinstance(preview,ContractDraftPreview)
        travel=isinstance(preview,TravelDraftPreview)
        creditor=isinstance(preview,CreditorDraftPreview)
        linked_invoice=isinstance(preview,LinkedInvoicePreview)
        rehearsal=isinstance(preview,RehearsalPreview)
        self.setWindowTitle("Rechnung - nicht zahlbarer Ausstellungstest" if rehearsal else "Archivierte Bestellbestätigung - "+preview.number if archived else preview.kind+" - Entwurfsvorschau" if (followup or invoice or contract or travel or creditor or linked_invoice) else "Interner Auftragsstand - Lesevorschau" if confirmed else "Auftragsentwurf - unverbindliche Vorschau")
        self.setModal(True)
        self._cleared=False
        layout=QVBoxLayout(self);layout.setContentsMargins(8,8,8,8)
        self.summary=QLabel(
            f"{preview.number} | Nur technischer Ausstellungstest | Nicht zur Zahlung" if rehearsal else f"{preview.number} · Intern archiviert · Bezugsauftrag {preview.parent_number}" if archived else f"{preview.kind} · Entwurf · Bezugsauftrag {preview.parent_number}" if followup
            else f"Rechnung | Entwurf zum Reisevertrag | Vertragsrevision {preview.parent_revision} | Revision {preview.draft_revision}" if linked_invoice
            else f"Eingangsrechnung | Unverbindlicher Erfassungsentwurf | Revision {preview.draft_revision}" if creditor
            else f"Reiseplanung | Unverbindlicher Entwurf | Revision {preview.draft_revision}" if travel
            else f"{preview.kind} | Unverbindlicher Vertragsentwurf | Revision {preview.draft_revision}" if contract
            else f"Rechnung | Eigenständiger Entwurf | Revision {preview.draft_revision}" if invoice
            else f"{preview.number} · intern bestätigt · Firmenprofilrevision {preview.company_revision}" if confirmed
            else f"Gespeicherte Entwurfsrevision {preview.draft_revision} · Firmenprofilrevision {preview.company_revision}")
        self.summary.setWordWrap(True);layout.addWidget(self.summary)
        self.document,self.pdf_view=native_pdf_view(self)
        self.document.pageCountChanged.connect(lambda count:self.pdf_view.setPageSpacing(8 if count>1 else 0))
        layout.addWidget(self.pdf_view,1)
        self.buffer=QBuffer(self);self.buffer.setData(QByteArray(preview.content))
        if not self.buffer.open(QIODevice.ReadOnly):
            self.clear_preview();raise ValueError("PDF-Speicher konnte nicht geöffnet werden")
        status=self.document.load(self.buffer)
        ok=getattr(self.document.Error,"None_",None)
        if (status is not None and ok is not None and status!=ok) or self.document.pageCount()<1:
            self.clear_preview();raise ValueError("Verifizierte PDF-Vorschau konnte nicht dargestellt werden")
        footer=QHBoxLayout();footer.addStretch()
        close=QPushButton("Schließen");close.setProperty("class","secondary");close.clicked.connect(self.reject)
        footer.addWidget(close);layout.addLayout(footer)
        fit_to_screen(self,900,740,min_w=500,min_h=420)

    def clear_preview(self):
        if self._cleared:return
        self._cleared=True
        self.document.close()
        self.buffer.close();self.buffer.setData(QByteArray())
        self.summary.clear()

    def reject(self):
        self.clear_preview();super().reject()

    def closeEvent(self,event):
        self.clear_preview();super().closeEvent(event)

    def force_close(self):
        self.reject()
