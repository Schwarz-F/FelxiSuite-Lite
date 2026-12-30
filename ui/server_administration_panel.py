"""Native Administration im Server-Arbeitsbereich, ohne lokale Datenquelle."""
from datetime import datetime
from uuid import uuid4
from PySide6.QtCore import Qt,QTimer,QSignalBlocker
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QGroupBox,QLabel,QLineEdit,QComboBox,
    QTableWidget,QTableWidgetItem,QHeaderView,QPushButton,QMessageBox)
from services.server_administration import AdministrationClient,allowed,INTERVALS
from services.server_client import ServerError
from ui.kit import fmt_datum_zeit

COUNT_LABELS={"customers":"Kunden","products":"Artikel","suppliers":"Lieferanten","order_drafts":"Auftragsentwürfe",
              "members":"Zugeordnete Benutzer","active_sessions":"Aktive Sitzungen","attachments":"Entwurfsanlagen",
              "confirmed_orders":"Interne Bestätigungen","followup_drafts":"Folgebelegentwürfe","inventory_sites":"Aktive Lagerorte","designs":"Zentrale Vorlagen / Briefköpfe","confirmation_archive":"Archivierte Bestellbestätigungen"}
FEATURE_LABELS={"inventory":"Lagerpilot","internal_order":"Interne Auftragsbestätigung","followup_draft":"Folgebelegentwürfe","document_design":"Zentrale Vorlagen","confirmation_archive":"Bestätigungsarchiv"}
COUNT_LABELS.update(archived_customers="Davon archivierte Kunden",invoice_drafts="Eigenständige Rechnungsentwürfe",purchase_drafts="Einkaufsvorgänge",inventory_site_details="Aktive Lagerorte mit Details",cash_float_profiles="Aktive Wechselgeldprofile",purchase_internal_confirmations="Davon intern bestätigte Einkäufe",contract_drafts="Vertragsentwürfe",personal_master="Personalstammdaten",travel_drafts="Reiseplanungsentwürfe")
COUNT_LABELS.update(creditor_invoice_drafts="Eingangsrechnungsentwürfe")
FEATURE_LABELS.update(cash_cart_draft="Privater Kassenentwurf",supplier_references="Lieferantenreferenzen",travel_provider_lists="Reiseanbieterlisten",creditor_invoice_drafts="Eingangsrechnungsentwürfe",creditor_invoice_draft_preview="Kreditorenentwurfs-Vorschau")
FEATURE_LABELS.update(inventory_custom_stock_reports="Zentrale benutzerdefinierte Bestandsreports",inventory_custom_journal_reports="Zentrale benutzerdefinierte Lagerjournalreports")
FEATURE_LABELS.update(membership_role_mutation_rehearsal="Synthetische Rollenwechselprobe")
FEATURE_LABELS.update(central_mail_history_browse="Begrenzte historische IMAP-Lesesicht")
FEATURE_LABELS.update(central_inbox_move="Explizites Mail-Verschieben (UID MOVE)")
FEATURE_LABELS.update(travel_clarification="Reise-Klaerungsregister (bewusst freigegeben)")
FEATURE_LABELS.update(invoice_settlement_rehearsal="Synthetische Rechnungsabgleichsprobe")
FEATURE_LABELS.update(travel_mail_response_proposal="Reise-Mail-Rueckmeldung (nur Pruefvorschlag)")
FEATURE_LABELS.update(cash_lifecycle_rehearsal="Synthetische Kassenlebenszyklusprobe",central_compose_attachment_dispatch="Expliziter Mailanlagen-Versandpilot")
FEATURE_LABELS.update(inventory_count_history="Inventurbeleg-Historie (lesend)",central_compose_attachment_rehearsal="Anlagen-Versandprobe (ohne Versand)",membership_role_preflight="Rollenwechsel-Pruefung (ohne Aenderung)")
FEATURE_LABELS.update(supplier_reference_edit="Verknuepfte Lieferanten bearbeiten",purchase_supplier_sources="Einkauf: Kunden/Firmen als Lieferanten",mail_public_pdf="Oeffentliche Mail-PDF-Anlagen",cash_shortcut_profiles="Kassen-Shortcutprofile",creditor_invoice_original_proofs="Kreditoren-Originalbelege",inventory_transfer_context="Revisionsgesicherte Umlagerung",inventory_count_preview="Ungebuchte Inventurvorschau",purchase_typed_confirmation="Typisierte interne Einkaufsbestaetigung",purchase_receipt_preview="Ungebuchte Wareneingangsvorschau",central_compose_drafts="Private ungesendete Mailentwuerfe",central_compose_send="Expliziter Textmail-Versandpilot",cash_tender_preview="Ungebuchte Zahlartenvorschau",travel_contract_drafts="Reisevertragsentwuerfe aus Planung",travel_contract_invoice_drafts="Rechnungsentwuerfe aus Reisevertrag",purchase_linked_receipt="Verbindlicher Wareneingangspilot",central_compose_send_multi="Textmail an mehrere Empfänger",travel_contract_invoice_draft_preview="Reisevertrags-Rechnungsentwurf: Vorschau",inventory_count_commit="Verbindlicher Inventurabschluss-Pilot",central_compose_attachments="Private Mailentwurfsanhänge",invoice_issuance_rehearsal="Synthetische Rechnungsausstellungsprobe")
FEATURE_LABELS.update(cash_cart_prepare="Kassen-Warenkorbvorbereitung",mail_associations="Private Mail-Verknüpfungen",contract_draft_preview="Vertragsentwurfs-Vorschau",travel_draft_preview="Reiseplanungsentwurfs-Vorschau")
FEATURE_LABELS.update(central_inbox="Zentraler Mailposteingang",central_inbox_seen="Mail-Lesestatus",confirmation_mail_send="Archiv-Mailversand",cash_float_profiles="Zentrale Wechselgeldprofile",contract_drafts="Vertragsentwürfe",personal_master="Personalstammdaten",travel_drafts="Reiseplanungsentwürfe")


def _local_time(value):
    if not value:return "—"
    return fmt_datum_zeit(datetime.fromisoformat(value).astimezone().strftime("%d.%m.%Y %H:%M:%S"),mit_jahr2=False)


class ServerAdministrationPanel(QWidget):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.registry=None;self._serial=0;self._busy=False;self._base=None;self._pending=None
        layout=QVBoxLayout(self);layout.setContentsMargins(3,3,3,3);layout.setSpacing(6)
        stats=QHBoxLayout();stats.setSpacing(6);layout.addLayout(stats,1)
        system=QGroupBox("Serverstatus");form=QFormLayout(system);stats.addWidget(system,1)
        self.labels={}
        for key,title in (("status","Verbindung"),("api","API-Version"),("postgres","PostgreSQL"),("schema","Schema"),("checked","Letzte Prüfung")):
            label=QLabel("—");label.setTextFormat(Qt.PlainText);label.setWordWrap(True);form.addRow(title,label);self.labels[key]=label
        self.features=QTableWidget(0,2);self.features.setHorizontalHeaderLabels(["Serverfunktion","Status"]);self.features.verticalHeader().hide();self.features.setEditTriggers(QTableWidget.NoEditTriggers);self.features.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);form.addRow(self.features)
        self.counts=QTableWidget(0,2);self.counts.setHorizontalHeaderLabels(["Unternehmen","Anzahl"]);self.counts.verticalHeader().hide();self.counts.setEditTriggers(QTableWidget.NoEditTriggers);self.counts.setAlternatingRowColors(True);self.counts.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch);self.counts.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents);stats.addWidget(self.counts,2)
        settings=QGroupBox("Administrationseinstellungen des Unternehmens");f=QFormLayout(settings)
        self.notice=QLineEdit();self.notice.setMaxLength(240);self.notice.setAccessibleName("Betriebshinweis")
        self.interval=QComboBox();self.interval.setAccessibleName("Automatischer Administrationsabruf")
        for i in INTERVALS:self.interval.addItem("Manuell" if i==0 else f"Alle {i} Sekunden",i)
        self.rev=QLabel("—");self.rev.setTextFormat(Qt.PlainText);self.saved_notice=QLabel("");self.saved_notice.setTextFormat(Qt.PlainText);self.saved_notice.setWordWrap(True)
        f.addRow("Aktiver Betriebshinweis",self.saved_notice);f.addRow("Betriebshinweis bearbeiten",self.notice);f.addRow("Automatischer Administrationsabruf",self.interval);f.addRow("Revision / gespeichert",self.rev)
        buttons=QHBoxLayout();buttons.addStretch();self.revert_button=QPushButton("Verwerfen");self.revert_button.setProperty("class","secondary");self.revert_button.clicked.connect(self.discard);buttons.addWidget(self.revert_button);f.addRow(buttons)
        layout.addWidget(settings)
        self.status=QLabel("");self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);layout.addWidget(self.status)
        self.timer=QTimer(self);self.timer.timeout.connect(self._auto_refresh)
        self.notice.textChanged.connect(self._controls);self.interval.currentIndexChanged.connect(self._controls)
        self._controls()

    def active(self):
        r=self.registry
        return bool(r and getattr(self.owner,"_shared_ui",False) and self.owner.session is r.session and allowed(r.client,r.session))

    def dirty(self):return bool(self._base and self.values()!=self._base["data"])
    def values(self):return {"refresh_seconds":self.interval.currentData(),"notice":self.notice.text().strip()}
    def can_refresh(self):return self.active() and not self._busy and not self.owner._busy and not self._pending and not self.dirty()
    def can_save(self):return self.active() and self._base is not None and not self._busy and not self.owner._busy and (bool(self._pending) or self.dirty())
    def blocking(self):return bool(self._pending or self.dirty())

    def _controls(self,*args):
        can_edit=bool(self.active() and self._base and not self._busy and not self._pending)
        self.notice.setEnabled(can_edit);self.interval.setEnabled(can_edit);self.revert_button.setEnabled(can_edit and self.dirty())
        self.owner._ribbon_buttons_aktualisieren()

    def clear_scope(self):
        self.timer.stop();self._serial+=1;self.registry=None;self._base=None;self._pending=None;self._busy=False
        for label in self.labels.values():label.setText("—")
        self.features.setRowCount(0);self.counts.setRowCount(0);self.status.clear();self.rev.setText("—");self.saved_notice.clear()
        with QSignalBlocker(self.notice),QSignalBlocker(self.interval):self.notice.clear();self.interval.setCurrentIndex(0)
        self._controls()

    def bind(self,client,session):
        self.clear_scope()
        if allowed(client,session):self.registry=AdministrationClient(client,session)
        self._controls()

    def _matches(self,registry,serial):return self.registry is registry and self._serial==serial and self.active()
    def _set_timer(self):
        self.timer.stop()
        if self.active() and self.isVisible() and self._base:
            seconds=self._base["data"]["refresh_seconds"]
            if seconds:self.timer.start(seconds*1000)

    def _apply_settings(self,base):
        self._base=base
        with QSignalBlocker(self.notice),QSignalBlocker(self.interval):
            self.notice.setText(base["data"]["notice"]);self.interval.setCurrentIndex(self.interval.findData(base["data"]["refresh_seconds"]))
        self.saved_notice.setText(base["data"]["notice"] or "—")
        self.rev.setText(f'{base["revision"]} / {_local_time(base["updated_at"])}')
        self._set_timer()

    def discard(self):
        if self.active() and self._base and not self._pending and not self._busy:
            self._apply_settings(self._base);self._controls()

    def _auto_refresh(self):
        if self.isVisible() and self.can_refresh():self.refresh()

    def showEvent(self,event):
        super().showEvent(event);self._set_timer()
        if self.can_refresh():QTimer.singleShot(0,self,self.refresh)

    def hideEvent(self,event):self.timer.stop();super().hideEvent(event)

    def refresh(self):
        if not self.can_refresh():return
        r=self.registry;serial=self._serial;self._busy=True;self.status.setText("Serverdaten werden aktualisiert …");self._controls()
        def done(data):
            if not self._matches(r,serial):return
            self._busy=False
            self.labels["status"].setText("Erreichbar");self.labels["api"].setText(str(data["api_version"]));self.labels["postgres"].setText(str(data["postgres_major"]))
            self.labels["schema"].setText(f'{data["schema_version"]} · '+("Aktuell" if data["schema_current"] else "Aktualisierung erforderlich"));self.labels["checked"].setText(_local_time(data["checked_at"]))
            self._rows(self.features,[(FEATURE_LABELS[k],"Aktiviert" if v else "Deaktiviert") for k,v in data["features"].items()])
            self._rows(self.counts,[(COUNT_LABELS[k],format(v,",d").replace(",",".")) for k,v in data["counts"].items()]);self._apply_settings(data["settings"])
            self.status.clear();self._controls()
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False;self.labels["status"].setText("Nicht bestätigt");self.status.setText(str(error));self._controls()
        self.owner._submit(r.overview,done,on_error=failed,foreground=False)

    @staticmethod
    def _rows(table,rows):
        table.setRowCount(len(rows))
        for i,(label,value) in enumerate(rows):
            table.setItem(i,0,QTableWidgetItem(label));item=QTableWidgetItem(value);item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter);table.setItem(i,1,item)

    def save(self):
        if not self.can_save():return
        r=self.registry;serial=self._serial
        if not self._pending:self._pending=(self._base["revision"],self.values(),str(uuid4()))
        payload=self._pending;self._busy=True;self.status.setText("Einstellungen werden gespeichert …");self._controls()
        def done(base):
            if not self._matches(r,serial):return
            self._busy=False;self._pending=None;self._apply_settings(base);self.status.setText("Gespeichert.");self._controls()
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False
            if not getattr(error,"uncertain",False):self._pending=None
            self.status.setText(("Nicht bestätigt. Speichern erneut anklicken, um exakt dieselbe Änderung zu wiederholen." if self._pending else str(error)));self._controls()
        self.owner._submit(lambda:r.save(*payload),done,on_error=failed)
