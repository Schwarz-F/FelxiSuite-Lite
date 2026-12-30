"""Controller for the original incoming-purchase dialogs."""
from services import server_purchase_drafts as service
from PySide6.QtWidgets import QDialog


def available(owner,write=False):
    app=owner.app
    return bool((not write or getattr(app,"_shared_write_preview",False)) and hasattr(app,"client") and not app._busy and app._pending_write is None and not app._modal_depth and service.allowed(app.client,app.session,"write" if write else "read"))


def open_dialog(owner,overview=False):
    if not available(owner,not overview):return False
    app=owner.app;session=app.session;generation=app._generation
    def current():return app.session is session and app._generation==generation and not session.expired and service.allowed(app.client,session)
    def loaded(result):
        if not current():return
        from ww_ribbon_dialoge import BestellungDialog,BestelluebersichtDialog
        catalog,drafts=result
        provider=Provider(app,session,generation,catalog,drafts)
        dialog=BestelluebersichtDialog(owner,server=provider) if overview else BestellungDialog(owner,server=provider)
        owner._server_purchase_dialog=dialog;app._modal_depth+=1;app._update_controls()
        try:dialog.exec()
        finally:
            owner._server_purchase_dialog=None;app._modal_depth-=1;dialog.deleteLater();app._update_controls()
    app._submit(lambda:service.load(app.client,session),loaded);return True


class Provider:
    def __init__(self,app,session,generation,catalog,drafts):
        self.app=app;self.session=session;self.generation=generation;self.catalog=catalog;self.drafts=drafts
    def current(self):return self.app.session is self.session and self.app._generation==self.generation and not self.session.expired
    def write(self):return self.current() and self.app._shared_write_preview and service.allowed(self.app.client,self.session,"write")
    def save(self,dialog,command):
        if not self.write():return dialog.force_close()
        def done(result):
            if not self.current():return dialog.force_close()
            self.drafts[:]=[row for row in self.drafts if row["id"]!=result["id"]]+[result]
            dialog.server_saved(result)
        def failed(error):
            if self.current():dialog.server_failed(error)
        self.app._submit(lambda:service.save(self.app.client,self.session,*command),done,foreground=False,on_error=failed)

    def can_confirm(self,record=None):return self.write() and service.can_confirm(self.app.client,self.session,record)

    def receipt_initialization_available(self,record=None):
        return self.write() and (service.linked_receipt_available(self.app.client,self.session,"write") if record is None else service.receipt_initialization_allowed(self.app.client,self.session,record))

    def confirm(self,dialog,record,key,initialize_receipt=False):
        if not self.can_confirm(record):return dialog.force_close()
        def done(result):
            if not self.current():return dialog.force_close()
            self.drafts[:]=[row for row in self.drafts if row["id"]!=result["id"]]+[result]
            dialog.server_confirmed(result)
        def failed(error):
            if self.current():dialog.server_confirm_failed(error)
        self.app._submit(lambda:service.confirm(self.app.client,self.session,record,key,initialize_receipt=initialize_receipt),done,foreground=False,on_error=failed)

    def can_receipt_preview(self,record=None):
        return self.current() and service.receipt_allowed(self.app.client,self.session,record)

    def receipt_context(self,dialog,record):
        if not self.can_receipt_preview(record):return dialog.server_receipt_failed("Lieferabgleich nicht freigegeben.")
        def done(context):
            if self.current():dialog.server_receipt_ready(record,context)
        def failed(error):
            if self.current():dialog.server_receipt_failed(error)
        def load():
            if service.linked_receipt_available(self.app.client,self.session) and "supplier_source" in record["data"]:
                from services.server_client import ServerError
                try:return service.receipt_ledger(self.app.client,self.session,record)
                except ServerError as error:
                    # Historical/uninitialized purchases may still be inspected,
                    # but must never become implicitly eligible for stock booking.
                    if error.status!=409:raise
            return service.receipt_context(self.app.client,self.session,record)
        self.app._submit(load,done,foreground=False,on_error=failed)

    def receipt_preview(self,dialog,record,context,site_id,quantities):
        if not self.can_receipt_preview(record):return dialog.force_close()
        def done(result):
            if self.current():dialog.server_preview_ready(result)
        def failed(error):
            if self.current():dialog.server_preview_failed(error)
        self.app._submit(lambda:service.receipt_preview(self.app.client,self.session,record,context,site_id,quantities),
                         done,foreground=False,on_error=failed)

    def can_book_receipt(self,context):
        return bool(self.write() and context.get("receipt_initialized") is True
                    and service.linked_receipt_available(self.app.client,self.session,"write"))

    def book_receipt(self,dialog,record,context,site_id,quantities,delivery_reference,operation):
        if not self.can_book_receipt(context):return dialog.force_close()
        def done(result):
            if self.current():dialog.server_receipt_booked(result)
        def failed(error):
            if self.current():dialog.server_receipt_book_failed(error)
        self.app._submit(lambda:service.book_linked_receipt(self.app.client,self.session,record,context,site_id,quantities,delivery_reference,operation),
                         done,foreground=False,on_error=failed)
