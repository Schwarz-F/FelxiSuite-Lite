"""Reine Qt-Oberflächenbausteine des Dokumenteditors.

Die Komponenten erhalten ausschliesslich den bereits initialisierten Editor.
Fachlogik (Speichern, Nummern, Rendern, Zahlungen) bleibt in den
zugehörigen Mixins. Alle Widget-Attribute und Signals bleiben identisch.
"""
from PySide6.QtCore import Qt, QMargins, QSize, QTimer, QSignalBlocker
from PySide6.QtGui import QFont, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QTableWidget, QVBoxLayout, QWidget,
)

from settings import load_settings
from core.auftragstypen import wiederkehrend as _art_wiederkehrend
from core.doktypen import erstellbare_typen

from core.girocode import girocode_aktiv
from ui.positionen_toolbar import positionen_werkzeug


def _kopf_empfaenger_spalten(*formen):
    """Gemeinsame natürliche Beschriftungsbreite, auch für ausgeblendete Zeilen."""
    labels = []
    for form in formen:
        for i in range(form.rowCount()):
            item = form.itemAt(i, QFormLayout.ItemRole.LabelRole)
            label = item.widget() if item is not None else None
            if isinstance(label, QLabel):
                label.ensurePolished()
                labels.append(label)
    breite = max((label.sizeHint().width() for label in labels), default=0)
    for label in labels:
        label.setMinimumWidth(breite)


class _KundennrEdit(QLineEdit):
    """Kundennr-Feld: EINGABE startet die Kundensuche und wird NICHT an
    den Standard-Button des Dialogs (z.B. 'Auftrag erstellen')
    weitergereicht – wie das Namensfeld (editable ComboBox)."""
    def __init__(self, suchen, parent=None):
        super().__init__(parent)
        self._suchen = suchen

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._suchen()
            event.accept()
            return
        super().keyPressEvent(event)


class DokumentEditorUiMixin:
    """Separate Oberfläche für Standardfelder, Aktionen und Vorschau."""

    def _baue_server_entwurf(self, context):
        """Derselbe native Editor, nur die tatsächlich angebundenen Bereiche."""
        from ui.sizing import fit_to_screen
        from ui.kit import fmt_eur
        from PySide6.QtWidgets import QAbstractItemView
        self._server_draft_context = context
        self.data = {}
        invoice=bool(getattr(self,"_is_server_invoice",False))
        creditor=bool(getattr(self,"_is_server_creditor",False))
        extended=invoice and bool(getattr(context,"allow_free_positions",False))
        self._server_invoice_extended=extended
        if invoice and not extended and context.data.get("calculation_version")==2:
            raise PermissionError("Erweiterte Rechnungspositionen nicht freigegeben.")
        self.setWindowTitle(("Eingangsrechnung - Entwurf " if creditor else "Rechnung - Entwurf " if invoice else "Auftragsentwurf ") + ("bearbeiten" if context.revision else "erstellen"))
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)
        data = context.data
        self.gb_e = QGroupBox("Lieferant (Eingangsrechnung)" if creditor else "Empfänger")
        form = QFormLayout(self.gb_e)
        source=data.get("supplier_source",{})
        selected=(source.get("source_kind"),source.get("source_id"),source.get("source_revision")) if creditor else (data.get("customer_id"),data.get("customer_revision"))
        self.customer = self.name_combo = self._server_picker(context.customers,selected,data.get("supplier_snapshot") if creditor else data.get("customer_snapshot"))
        self.customer.setAccessibleName("Lieferant für Eingangsrechnungsentwurf" if creditor else "Kunde für Rechnungsentwurf" if invoice else "Kunde für Auftragsentwurf")
        from services.server_customer_creation import allowed as customer_creation_allowed
        if not creditor and not getattr(context,"pinned_customer",False) and customer_creation_allowed(getattr(self.app,"client",None),context.session):
            from ui.server_document_recipient import ServerDocumentRecipient
            self._server_recipient_creation=ServerDocumentRecipient(self,context,form)
        else:form.addRow("Lieferant" if creditor else "Kunde", self.customer)
        if creditor:
            self._server_recipient_label=QLabel();self._server_recipient_label.setTextFormat(Qt.PlainText);self._server_recipient_label.setWordWrap(True)
            form.addRow("Anschrift:",self._server_recipient_label)
            def update_supplier_address(*_):
                ctx=self._server_draft_context
                info=ctx.supplier_data.get(self.customer.currentData(),{}) if ctx else {}
                lines=info.get("adresse_zeilen") or [info.get("name2"),info.get("adresszusatz"),info.get("strasse")," ".join(filter(None,(info.get("plz"),info.get("ort")))),info.get("land")]
                self._server_recipient_label.setText("\n".join(filter(None,lines)))
            self.customer.currentIndexChanged.connect(update_supplier_address);update_supplier_address()
        self.note = QPlainTextEdit(str((data.get("details") or {}).get("note",data.get("note","")) if invoice else data.get("note", "")))
        self.note.setMaximumHeight(65 if invoice else 90)
        if invoice:
            type_label=QLabel("Rechnung (Entwurf)");form.addRow("Dokumenttyp",type_label)
            self.rechnung_richtung=QComboBox()
            self.rechnung_richtung.addItem("Debitoren · Ausgang","ausgang");self.rechnung_richtung.addItem("Kreditoren · Eingang","eingang")
            self.rechnung_richtung.setCurrentIndex(1 if creditor else 0)
            switchable=bool(getattr(context,"allow_debitor_switch",False) if creditor else getattr(context,"allow_creditor_switch",False))
            self.rechnung_richtung.setEnabled(switchable);form.addRow("Rechnungsrichtung:",self.rechnung_richtung)
            def switch_direction():
                target=self.rechnung_richtung.currentData()
                if target==("eingang" if creditor else "ausgang"):return
                if not switchable or not context.valid_host(self.app):return
                from PySide6.QtWidgets import QMessageBox
                dirty=bool(self.customer.currentData() or self.note.toPlainText().strip())
                dirty=dirty or any((field.auswahl.text() if hasattr(field,"auswahl") else field.text()).strip() for key,field in self._invoice_fields.items() if key!="note")
                for i in range(self.table.rowCount()):
                    cell=self.table.cellWidget(i,0)
                    dirty=dirty or bool(any(w.text().strip() for w in cell.findChildren(QLineEdit)) if cell.property("serverFreePosition") is True else cell.currentData())
                    dirty=dirty or self.table.cellWidget(i,1).text().strip()!="1" or bool(self.table.cellWidget(i,2).currentData())
                    if getattr(self,"_server_invoice_extended",False):
                        dirty=dirty or any(self.table.cellWidget(i,c).text().strip() for c in (3,4)) or bool(self.table.cellWidget(i,5).findChild(QLineEdit,"invoiceLineDiscount").text().strip())
                if dirty and QMessageBox.question(self,"Rechnungsrichtung","Rechnungsrichtung wechseln? Bisherige Eingaben werden nicht übernommen.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                    with QSignalBlocker(self.rechnung_richtung):self.rechnung_richtung.setCurrentIndex(1 if creditor else 0)
                    return
                if context.valid_host(self.app):
                    self.data={"switch_debitor" if creditor else "switch_creditor":True};QDialog.accept(self)
            self.rechnung_richtung.currentIndexChanged.connect(switch_direction)
        else:form.addRow("Notiz", self.note)
        if not invoice and (getattr(context,"allow_contract_switch",False) or getattr(context,"allow_travel_switch",False)) and context.revision is None:
            self.auftragsart=QComboBox();self.auftragsart.addItems(["Bestellung"]+(["Vertrag"] if context.allow_contract_switch else [])+(["Reiseplanung"] if getattr(context,"allow_travel_switch",False) else []));self.auftragsart.setAccessibleName("Auftragsart")
            form.insertRow(0,"Auftragsart:",self.auftragsart)
            def switch_contract():
                target=self.auftragsart.currentText()
                if target not in ("Vertrag","Reiseplanung"):return
                if not context.valid_host(self.app):self.force_close_server_draft();return
                # The ordinary selector may be changed after other fields have
                # already been filled. Do not silently drop such a draft.
                changed=bool(self.customer.currentData() or self.note.toPlainText().strip() or any(self.table.cellWidget(i,0).currentData() for i in range(self.table.rowCount())))
                if changed:
                    from PySide6.QtWidgets import QMessageBox
                    if QMessageBox.question(self,target,f"Zu {target} wechseln? Die bisherigen Auftragsdaten werden nicht übernommen.")!=QMessageBox.Yes:
                        with QSignalBlocker(self.auftragsart):self.auftragsart.setCurrentText("Bestellung")
                        return
                if not context.valid_host(self.app):self.force_close_server_draft();return
                self.data={"switch_contract" if target=="Vertrag" else "switch_travel":True};QDialog.accept(self)
            self.auftragsart.currentTextChanged.connect(switch_contract)
        outer.addWidget(self.gb_e)
        if invoice:self._server_invoice_details_ui(context,outer,editable=True)
        self.gb_p = QGroupBox("Positionen")
        hp = QHBoxLayout(self.gb_p)
        hp.setSpacing(8)
        tools = QVBoxLayout()
        catalog_button=positionen_werkzeug(tools, "+", "Freie Rechnungsposition hinzufügen" if creditor else "Artikel hinzufügen", lambda: self._server_add_line({"position_type":"free"} if creditor else None), cls=None)
        catalog_button.setEnabled(creditor or bool(context.products))
        if extended and not creditor:
            self._server_free_add_button=positionen_werkzeug(tools, "T", "Freie Rechnungsposition hinzufügen", lambda:self._server_add_line({"position_type":"free"}))
            self._server_free_add_button.setAccessibleName("Freie Position hinzufügen")
        positionen_werkzeug(tools, "−", "Markierte Position entfernen", self._server_remove_line)
        tools.addStretch()
        hp.addLayout(tools)
        vp = QVBoxLayout()
        labels=["Artikel / Preis (brutto)", "Menge"]
        if context.allow_line_kind:labels.append("Art")
        if extended:
            labels[0]="Freie Position" if creditor else "Artikel / Freie Position"
            self._server_invoice_input_col=len(labels)
            labels.extend(("Einzelpreis brutto","MwSt (%)","Positionsrabatt"))
        if invoice:
            self._server_invoice_amount_col=len(labels)
            labels.extend(("Brutto vorher","Rabatt gesamt","Brutto"))
        self.table = QTableWidget(0,len(labels))
        self.table.setHorizontalHeaderLabels(labels)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        if extended:
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for column,width in enumerate((250,65,112,112,74,134,106,108,102)):
                if column>0:self.table.horizontalHeader().setSectionResizeMode(column,QHeaderView.Interactive)
                self.table.setColumnWidth(column,width)
        self.table.setMinimumHeight(180)
        vp.addWidget(self.table, 1)
        for line in data.get("lines", []):
            self._server_add_line(line)
        if not self.table.rowCount() and not creditor:
            self._server_add_line({"position_type":"free"} if extended and not context.products else None)
        totals=data.get("totals") or {}
        self.total = QLabel("Gespeicherte Serverberechnung: " + (fmt_eur(totals["gross"])+" brutto" if "gross" in totals else "noch nicht berechnet"))
        self.total.setWordWrap(True)
        self.total.setToolTip("Unverbindliche Berechnung aus den aktuell freigegebenen Artikelrevisionen; verbindlich fuer den Entwurf ist nur die gespeicherte Serverantwort." if invoice and callable(getattr(context,"preview_amounts",None)) else "Die angezeigte Summe ist die zuletzt gespeicherte Serverberechnung, keine Live-Vorschau.")
        vp.addWidget(self.total)
        hp.addLayout(vp, 1)
        outer.addWidget(self.gb_p, 1)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.hide()
        outer.addWidget(self.error)
        footer = QHBoxLayout()
        self.btn_cancel = QPushButton("Abbrechen")
        self.btn_cancel.setProperty("class", "secondary")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("Entwurf speichern")
        self.btn_ok.clicked.connect(self.accept)
        if invoice:
            self._invoice_check_button=QPushButton("Daten prüfen");self._invoice_check_button.setProperty("class","secondary")
            self._invoice_check_button.clicked.connect(self._server_invoice_check);footer.addWidget(self._invoice_check_button)
        footer.addWidget(QLabel("Unverbindlicher Entwurf · keine Dokumentausgabe"),1)
        footer.addWidget(self.btn_cancel)
        footer.addWidget(self.btn_ok)
        outer.addLayout(footer)
        if invoice:
            self.customer.currentIndexChanged.connect(self._server_update_invoice_amounts)
            self._invoice_fields["discount_percent"].textChanged.connect(self._server_update_invoice_amounts)
            self._server_update_invoice_amounts()
        fit_to_screen(self,1240 if invoice else 830,760 if invoice else 620,min_w=500,min_h=450 if invoice else 410)

    def _server_invoice_details_ui(self,context,outer,*,editable):
        from PySide6.QtWidgets import QTabWidget
        from ui.formular_zeitfelder import VertragsDatumEingabe
        from ui.sizing import wrap_in_scroll
        from server.followup_details import COMMON,TYPED,DATE_FIELDS,LABELS
        details=context.data.get("details") or {};creditor=bool(getattr(self,"_is_server_creditor",False))
        if creditor:
            from core.creditor_invoice_fields import ORIGINAL_FIELDS,OPTIONAL_FIELDS,DATE_FIELDS
            from ui.formular_zeitfelder import DatumFeld
            labels={"subject":"Betreff:","note":"Notiz:","originalbelegnummer":"Original-Rechnungsnr.:","originalbelegdatum":"Rechnungsdatum (Original):","eingangsdatum":"Eingangsdatum:","original_faellig":"Fällig am (Original):","kostenkategorie":"Kostenkategorie:","zahlungsreferenz":"Zahlungsreferenz:","discount_percent":"Belegrabatt (%)"}
            limits={**ORIGINAL_FIELDS,**OPTIONAL_FIELDS};pages=(("Dokumentdaten",("subject","note")),("Rechnungsdaten",(*ORIGINAL_FIELDS,"discount_percent")))
        else:labels=LABELS;limits={**COMMON,**TYPED["Rechnung"]};pages=(("Dokumentdaten",("subject","document_date","customer_reference","note")),("Rechnungsdaten",tuple(TYPED["Rechnung"])))
        self._invoice_fields={};self._invoice_tabs=QTabWidget(self);outer.addWidget(self._invoice_tabs)
        for title,keys in pages:
            page=QWidget();form=QFormLayout(page);form.setContentsMargins(8,8,8,8)
            for key in keys:
                field=self.note if key=="note" else (DatumFeld(page) if creditor else VertragsDatumEingabe(page)) if key in DATE_FIELDS else QLineEdit(page)
                if isinstance(field,QLineEdit):field.setMaxLength(limits[key])
                if key=="note":field.setPlainText(details.get(key,context.data.get("note","")))
                else:field.setText(details.get(key,""))
                if creditor and key in DATE_FIELDS:
                    field.auswahl.setReadOnly(not editable);field.kalender.setEnabled(editable)
                else:field.setReadOnly(not editable)
                if isinstance(field,QLineEdit):
                    for action in field.actions():action.setEnabled(editable)
                if key=="discount_percent":field.setPlaceholderText("0,00")
                self._invoice_fields[key]=field;form.addRow(labels[key],field)
            self._invoice_tabs.addTab(wrap_in_scroll(page),title)
        if getattr(context,"allow_deposits",False) and not creditor:
            from ui.anzahlungen import AnzahlungenListe
            self._server_deposit_owner=context.data.get("customer_id") if context.data.get("deposit_proposals") else None
            def allowed():
                return (editable and getattr(self,"_server_draft_context",None) is context
                        and context.valid_host(self.app) and bool(self.customer.currentData()))
            self._server_deposits=AnzahlungenListe(self,lambda:0,allowed,entwurf=True)
            self._server_deposits.set_rows(context.data.get("deposit_proposals",[]))
            def changed(rows):
                if not rows:self._server_deposit_owner=None
                elif self._server_deposit_owner is None and self.customer.currentData():
                    self._server_deposit_owner=self.customer.currentData()[0]
            self._server_deposits.changed.connect(changed)
            self.customer.currentIndexChanged.connect(lambda *_:self._server_deposits._buttons())
            self._invoice_tabs.addTab(self._server_deposits,"Zahlungen")

    @staticmethod
    def _server_date_text(key,value):
        # German manual input and calendar ISO input share the canonical API.
        # Do not silently turn an invalid nonempty date into a missing field.
        from server.followup_details import DATE_FIELDS
        from datetime import datetime
        import re
        if key in DATE_FIELDS and re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}",value.strip()):
            try:return datetime.strptime(value.strip(),"%d.%m.%Y").date().isoformat()
            except ValueError:pass
        return value

    def _server_invoice_details(self,*,preview=False):
        from server.followup_details import normalize_details
        values={}
        for key,field in self._invoice_fields.items():
            if preview and key!="discount_percent":continue
            if key=="note":values[key]=field.toPlainText().strip()
            elif getattr(self,"_is_server_creditor",False) and hasattr(field,"auswahl"):
                raw=QLineEdit.text(field.auswahl).strip()
                values[key]=raw if any(ch.isdigit() for ch in raw) else ""
            else:values[key]=field.text()
            if key=="discount_percent":values[key]=values[key].replace(",",".")
            values[key]=self._server_date_text(key,values[key])
        if getattr(self,"_is_server_creditor",False):
            from core.creditor_invoice_fields import checked_details
            return checked_details(values)
        return normalize_details("Rechnung",values)

    def _server_invoice_check(self):
        from server.followup_details import missing_draft_details,LABELS
        try:
            details=self._server_invoice_details()
            if getattr(self,"_is_server_creditor",False):
                self._server_draft_context.prepare_save(self._server_draft_values())
                missing=[label for k,label in (("originalbelegnummer","Original-Rechnungsnr."),("originalbelegdatum","Original-Rechnungsdatum"),("eingangsdatum","Eingangsdatum")) if not details[k]]
                self.error.setText(("Fehlende Angaben: "+", ".join(missing)+". Entwurf bleibt speicherbar.") if missing else "Entwurfsdaten geprüft. Keine Buchung oder Zahlungsverpflichtung.")
                self.error.show();return
            missing=missing_draft_details("Rechnung",details)
            if not missing:self._server_draft_context.prepare_save(self._server_draft_values())
        except (ValueError,PermissionError) as exc:self.error.setText(str(exc));self.error.show();return
        self.error.setText("Fehlende Angaben: "+", ".join(LABELS[k] for k in missing)+". Entwurf bleibt speicherbar." if missing else "Entwurfsdaten geprüft. Keine Freigabe zur verbindlichen Ausgabe.")
        self.error.show()
        if missing:
            key=missing[0];self._invoice_tabs.setCurrentIndex(0 if key=="document_date" else 1);self._invoice_fields[key].setFocus()

    @staticmethod
    def _server_invoice_total_text(amount):
        from ui.kit import fmt_eur
        totals=amount["totals"]
        discounts=("Positionsrabatte: - "+fmt_eur(amount["line_discount_gross"])+" | Beleg-Rabatt: - "+fmt_eur(amount["invoice_discount_gross"]) if "line_discount_gross" in amount else "Rabatt: - "+fmt_eur(amount["discount_gross"]))
        return "Ausgangsbrutto: "+fmt_eur(amount["original_gross"])+" | "+discounts+" | Brutto: "+fmt_eur(totals["gross"])+"\nNetto: "+fmt_eur(totals["net"])+" | MwSt: "+fmt_eur(totals["vat"])

    def _server_update_invoice_amounts(self,*_):
        from PySide6.QtWidgets import QTableWidgetItem
        from ui.kit import fmt_eur
        context=getattr(self,"_server_draft_context",None)
        if context is None or not hasattr(self,"total") or not hasattr(self,"_server_invoice_amount_col"):return
        calculator=getattr(context,"preview_amounts",None);amount=None;stored=False
        try:
            raw=self._server_draft_values(preview=True)
            if callable(calculator):amount=calculator(raw)
            elif context.revision is not None and context.data.get("totals"):
                # Only show the stored exact per-line amounts when the monetary
                # inputs still equal the stored, revision-validated snapshot.
                from decimal import Decimal
                saved=context.data
                def line_key(line):return (line["product_id"],line["product_revision"],Decimal(line["quantity"]),line.get("art"))
                if (raw["customer_id"],raw["customer_revision"])==(saved["customer_id"],saved["customer_revision"]) and [line_key(line) for line in raw["lines"]]==[line_key(line) for line in saved["lines"]] and Decimal(raw["details"].get("discount_percent","0"))==Decimal(saved["details"].get("discount_percent","0")):
                    amount=saved;stored=True
        except (ValueError,TypeError,KeyError,PermissionError,ArithmeticError):amount=None
        col=self._server_invoice_amount_col
        for i in range(self.table.rowCount()):
            values=["","",""]
            if amount is not None:
                line=amount["lines"][i]
                values=[fmt_eur(line["original_gross"]),"- "+fmt_eur(line["discount_gross"]) if line["discount_gross"]!="0.00" else fmt_eur(line["discount_gross"]),fmt_eur(line["gross"])]
            for j,value in enumerate(values):
                item=QTableWidgetItem(value);item.setFlags(item.flags() & ~Qt.ItemIsEditable);self.table.setItem(i,col+j,item)
        if amount is not None:self.total.setText(("Gespeicherte Serverberechnung: " if stored else "Unverbindliche Berechnung: ")+self._server_invoice_total_text(amount))
        elif not callable(calculator) and context.data.get("totals"):
            self.total.setText("Zuletzt gespeicherte Serverberechnung (nicht aktuelle Eingabe): "+self._server_invoice_total_text(context.data))
        elif not callable(calculator):self.total.setText("Entwurfssummen werden beim Speichern zentral berechnet.")
        else:self.total.setText("Vorschau der Beträge erst bei gültigen Lieferanten-/Positionsangaben, Mengen und Rabatt." if getattr(self,"_is_server_creditor",False) else "Vorschau der Beträge erst bei gültigen Kunden-/Artikelangaben, Mengen und Rabatt.")

    def _baue_server_eigenrechnung_lesen(self,context):
        from PySide6.QtWidgets import QAbstractItemView,QTableWidgetItem
        from ui.sizing import fit_to_screen
        from ui.kit import fmt_eur
        self._server_draft_context=context;self.data={};self.setWindowTitle("Rechnung - Entwurf lesen");self.setModal(True)
        data=context.data;outer=QVBoxLayout(self);outer.setContentsMargins(8,8,8,8)
        self.gb_e=QGroupBox("Empfänger");form=QFormLayout(self.gb_e)
        self._server_company_label=QLabel(data["company_profile_snapshot"]["name"]);self._server_company_label.setTextFormat(Qt.PlainText);form.addRow("Firma",self._server_company_label)
        customer=data["customer_snapshot"]
        self.customer=self.name_combo=QComboBox();self.customer.addItem(customer["kundennr"]+" | "+customer["name"]);self.customer.setEnabled(False);form.addRow("Kunde",self.customer)
        form.addRow("Dokumenttyp",QLabel("Rechnung (Entwurf)"));outer.addWidget(self.gb_e)
        self.note=QPlainTextEdit();self.note.setReadOnly(True);self.note.setMaximumHeight(65)
        self._server_invoice_details_ui(context,outer,editable=False)
        self.gb_p=QGroupBox("Positionen");layout=QVBoxLayout(self.gb_p)
        self.table=QTableWidget(len(data["lines"]),9);self.table.setHorizontalHeaderLabels(["Artikel / Freie Position","Menge","Art","Einzelpreis brutto","MwSt (%)","Positionsrabatt","Brutto vorher","Rabatt gesamt","Brutto"])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch);self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i,line in enumerate(data["lines"]):
            prod=line["product_snapshot"]
            label=(" | ".join(x for x in (prod.get("artikelnr"),prod["name"],prod.get("description") or prod.get("beschreibung"),prod.get("unit") or prod.get("einheit")) if x))
            discount=(line["discount_percent"].replace(".",",")+" %" if "discount_percent" in line else fmt_eur(line["discount_amount"]) if "discount_amount" in line else "")
            values=(label,line["quantity"],line.get("art","Nicht zugeordnet"),str(prod["unit_gross"]).replace(".",",")+" €",str(prod["tax_rate"]).replace(".",","),discount,fmt_eur(line["original_gross"]),"- "+fmt_eur(line["discount_gross"]) if line["discount_gross"]!="0.00" else fmt_eur(line["discount_gross"]),fmt_eur(line["gross"]))
            for j,value in enumerate(values):self.table.setItem(i,j,QTableWidgetItem(value))
        layout.addWidget(self.table,1);self.total=QLabel(self._server_invoice_total_text(data));self.total.setWordWrap(True);layout.addWidget(self.total);outer.addWidget(self.gb_p,1)
        self.error=QLabel("Gespeicherter unverbindlicher Rechnungsentwurf. Keine Ausstellung, Buchung oder Zahlung.");self.error.setWordWrap(True);outer.addWidget(self.error)
        footer=QHBoxLayout();footer.addStretch();close=QPushButton("Schließen");close.setProperty("class","secondary");close.clicked.connect(self.reject);footer.addWidget(close);outer.addLayout(footer)
        fit_to_screen(self,1240,760,min_w=500,min_h=450)

    def _baue_server_bestaetigten_auftrag(self,context):
        """Derselbe native Auftragsdialog, unveränderlicher interner Snapshot."""
        from ui.sizing import fit_to_screen
        from ui.kit import fmt_eur
        from PySide6.QtWidgets import QAbstractItemView,QTableWidgetItem
        self._server_draft_context=context;self.data={}
        self.setWindowTitle("Interner Serverauftrag – nur lesen");self.setModal(True)
        data=context.data
        outer=QVBoxLayout(self);outer.setContentsMargins(8,8,8,8);outer.setSpacing(8)
        self._server_order_number_label=QLabel("Interne Server-Auftragsnummer: "+context.number)
        self._server_order_number_label.setTextFormat(Qt.PlainText);outer.addWidget(self._server_order_number_label)
        self.gb_e=QGroupBox("Empfänger");form=QFormLayout(self.gb_e)
        company=data["company_profile_snapshot"]
        self._server_company_label=QLabel("\n".join([company["name"],*company["adresse_zeilen"]]));self._server_company_label.setTextFormat(Qt.PlainText);self._server_company_label.setWordWrap(True)
        form.addRow("Gespeichertes Firmenprofil",self._server_company_label)
        customer=data["customer_snapshot"]
        self.customer=self.name_combo=QComboBox();self.customer.addItem(customer["kundennr"]+" · "+customer["name"]);self.customer.setEnabled(False)
        form.addRow("Kunde",self.customer)
        self.note=QPlainTextEdit(str(data.get("note","")));self.note.setReadOnly(True);self.note.setMaximumHeight(90);form.addRow("Notiz",self.note)
        outer.addWidget(self.gb_e)
        self.gb_p=QGroupBox("Positionen");layout=QVBoxLayout(self.gb_p)
        self.table=QTableWidget(len(data["lines"]),4)
        self.table.setHorizontalHeaderLabels(["Artikel","Menge","MwSt.","Brutto"])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i,line in enumerate(data["lines"]):
            product=line["product_snapshot"]
            for col,value in enumerate((product.get("artikelnr","")+" · "+product.get("name",""),line["quantity"],product.get("tax_rate","")+" %",fmt_eur(line["gross"]))):
                self.table.setItem(i,col,QTableWidgetItem(value))
        layout.addWidget(self.table,1)
        self.total=QLabel("Gespeicherte Serverberechnung: "+fmt_eur(data["totals"]["gross"])+" brutto")
        layout.addWidget(self.total);outer.addWidget(self.gb_p,1)
        self.error=QLabel("Intern bestätigt · keine Rechnung, Zahlung, Lagerbuchung oder externe Ausstellung")
        self.error.setWordWrap(True);outer.addWidget(self.error)
        footer=QHBoxLayout();footer.addStretch();close=QPushButton("Schließen");close.setProperty("class","secondary");close.clicked.connect(self.reject);footer.addWidget(close);outer.addLayout(footer)
        fit_to_screen(self,830,620,min_w=500,min_h=410)

    def _baue_server_folgebeleg(self,context):
        """Known server document types in the existing native document editor."""
        from ui.sizing import fit_to_screen
        from ui.kit import fmt_eur
        from PySide6.QtWidgets import QAbstractItemView,QTableWidgetItem
        self._server_draft_context=context;self.data={}
        self.setWindowTitle("Neues Dokument – Entwurf" if context.create else "Folgebelegentwurf – bearbeiten" if context.edit else "Folgebelegentwurf – lesen")
        self.setModal(True)
        outer=QVBoxLayout(self);outer.setContentsMargins(8,8,8,8)
        self.gb_e=QGroupBox("Allgemein");form=QFormLayout(self.gb_e)
        self.typ_combo=QComboBox(self)
        for kind in context.options:self.typ_combo.addItem(kind,kind)
        self.typ_combo.setEnabled(context.create)
        if context.create:form.addRow("Dokumenttyp",self.typ_combo)
        else:
            self.typ_combo.hide()
            self._server_type_label=QLabel(self.typ_combo.currentText())
            self._server_type_label.setTextFormat(Qt.PlainText)
            form.addRow("Dokumenttyp",self._server_type_label)
        self._server_order_number_label=QLabel(context.number);self._server_order_number_label.setTextFormat(Qt.PlainText)
        form.addRow("Zugehöriger Auftrag",self._server_order_number_label)
        data=context.data
        self._server_company_label=QLabel(data["company_profile_snapshot"]["name"]);self._server_company_label.setTextFormat(Qt.PlainText)
        form.addRow("Firma",self._server_company_label)
        self.customer=self.name_combo=QComboBox(self);self.customer.addItem(data["customer_snapshot"]["kundennr"]+" | "+data["customer_snapshot"]["name"])
        self.customer.setEnabled(False);self.customer.hide()
        self._server_recipient_label=QLabel(self.customer.currentText());self._server_recipient_label.setTextFormat(Qt.PlainText)
        self._server_recipient_label.setWordWrap(True);form.addRow("Empfänger",self._server_recipient_label)
        self.note=QPlainTextEdit();self.note.setReadOnly(not context.editable);self.note.setMaximumHeight(65)
        outer.addWidget(self.gb_e)
        self._followup_fields={};self._followup_pages={};self._followup_common_fields={};self._followup_type_fields={}
        if context.allow_details:
            from PySide6.QtWidgets import QTabWidget
            from ui.formular_zeitfelder import VertragsDatumEingabe
            from ui.sizing import wrap_in_scroll
            from server.followup_details import COMMON,TYPED,DATE_FIELDS,LABELS
            limits=dict(COMMON)
            for typed in TYPED.values():limits.update(typed)
            self._followup_tabs=QTabWidget(self);outer.addWidget(self._followup_tabs)
            def fields(keys,parent,registry):
                form=QFormLayout(parent);form.setContentsMargins(8,8,8,8)
                for key in keys:
                    if key=="note":field=self.note
                    elif key in DATE_FIELDS:field=VertragsDatumEingabe(parent)
                    else:field=QLineEdit(parent)
                    if isinstance(field,QLineEdit):
                        field.setMaxLength(limits[key])
                    if key=="note":field.setPlainText(context.details.get(key,""))
                    else:field.setText(context.details.get(key,""))
                    field.setReadOnly(not context.editable)
                    if isinstance(field,QLineEdit):
                        for action in field.actions():action.setEnabled(context.editable)
                    if key=="discount_percent":
                        field.setPlaceholderText("0,00")
                        field.setToolTip("Gesamtrabatt auf die eingefrorene Bruttosumme; 0 bis 100 %, maximal zwei Nachkommastellen.")
                    registry[key]=field
                    if key=="delivery_name":
                        address_label=QLabel("Abweichende Lieferadresse")
                        address_label.setProperty("class","title")
                        form.addRow(address_label)
                    if key=="delivery_postcode":continue
                    if key=="delivery_city":
                        place=QWidget(parent);row=QHBoxLayout(place);row.setContentsMargins(0,0,0,0);row.setSpacing(6)
                        postal=registry["delivery_postcode"];postal.setMaximumWidth(110)
                        postal.setPlaceholderText("PLZ");field.setPlaceholderText("Ort")
                        row.addWidget(postal);row.addWidget(field,1);form.addRow("PLZ / Ort",place)
                    else:form.addRow(LABELS[key],field)
                return form
            general=QWidget();fields(("subject","document_date","customer_reference","note"),general,self._followup_common_fields)
            self._followup_tabs.addTab(wrap_in_scroll(general),"Dokumentdaten")
            # Construct separate type-specific pages; only the selected type is visible/serialized.
            for kind,keys in TYPED.items():
                if kind not in context.options:continue
                page=QWidget();registry={};fields(tuple(keys),page,registry)
                self._followup_type_fields[kind]=registry
                self._followup_pages[kind]=wrap_in_scroll(page)
            if context.allow_deposits and "Rechnung" in context.options:
                from ui.anzahlungen import AnzahlungenListe
                def allowed():
                    return context.editable and self._server_draft_context is context and context.valid_host(self.app) and self.typ_combo.currentData()=="Rechnung"
                self._server_deposits=AnzahlungenListe(self,lambda:0,allowed,entwurf=True)
                self._server_deposits.set_rows(context.data.get("deposit_proposals",[]))
        else:self.note.setVisible(False)
        self.gb_p=QGroupBox("Positionen");layout=QVBoxLayout(self.gb_p)
        self.table=QTableWidget(0,3);self.table.setHorizontalHeaderLabels(["Artikel","Menge","Art"])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table,1);outer.addWidget(self.gb_p,1)
        self.total=QLabel();self.total.setWordWrap(True);layout.addWidget(self.total)
        self._followup_default_status="Nur unverbindlicher Entwurf. Keine Ausstellung, Bestandsbuchung oder Zahlung."
        if context.unknown:self._followup_default_status+=" Für Lieferschein/Leistungsnachweis fehlt die Positionsart bei "+str(context.unknown)+" Position(en)."
        self.error=QLabel(self._followup_default_status)
        self.error.setWordWrap(True);outer.addWidget(self.error)
        def reset_check(*_):
            if self._server_draft_context is not None and self.error.text()!=self._followup_default_status:
                self.error.setText(self._followup_default_status)
        all_fields=[*self._followup_common_fields.values(),*(field for registry in self._followup_type_fields.values() for field in registry.values())]
        for field in all_fields:field.textChanged.connect(reset_check)
        def render_positions():
            if self._server_draft_context is None:return
            kind=self.typ_combo.currentData()
            if kind not in context.options:return
            invoice=kind=="Rechnung"
            lines=[data["lines"][i-1] for i in context.options[kind]] if context.create else data["lines"]
            amount=None
            if invoice:
                from server.followup_details import invoice_amounts
                field=self._followup_fields.get("discount_percent")
                raw=(field.text() if field is not None else context.details.get("discount_percent","" )).strip().replace(",",".")
                try:amount=invoice_amounts(data,{"discount_percent":raw});lines=amount["lines"]
                except (ValueError,TypeError,KeyError,ArithmeticError):amount=None
            headers=["Artikel","Menge","Art","Brutto vorher","Rabatt","Brutto"] if invoice else ["Artikel","Menge","Art"]
            if self.table.columnCount()!=len(headers):self.table.setColumnCount(len(headers))
            self.table.setHorizontalHeaderLabels(headers)
            self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
            self.table.setRowCount(len(lines))
            for i,line in enumerate(lines):
                prod=line["product_snapshot"]
                cells=[prod["artikelnr"]+" | "+prod["name"],line["quantity"],line.get("art","Nicht zugeordnet")]
                if invoice:
                    cells += [fmt_eur(line["original_gross"]),"- "+fmt_eur(line["discount_gross"]) if line["discount_gross"]!="0.00" else fmt_eur(line["discount_gross"]),fmt_eur(line["gross"])] if amount else ["","",""]
                for col,value in enumerate(cells):self.table.setItem(i,col,QTableWidgetItem(value))
            if invoice:
                if amount is None:self.total.setText("Rabatt oder Berechnungsdaten ungültig; keine gültige Entwurfssumme.")
                else:
                    totals=amount["totals"]
                    self.total.setText("Ausgangsbrutto: "+fmt_eur(amount["original_gross"])+" | Rabatt: - "+fmt_eur(amount["discount_gross"])+" | Brutto: "+fmt_eur(totals["gross"])+"\nNetto: "+fmt_eur(totals["net"])+" | MwSt: "+fmt_eur(totals["vat"]))
            else:self.total.setText(fmt_eur(data["totals"]["gross"])+" brutto" if kind=="Bestellbestätigung" else "")
        def render():
            if self._server_draft_context is None:return
            kind=self.typ_combo.currentData()
            if context.allow_details:
                self._followup_fields={**self._followup_common_fields,**self._followup_type_fields.get(kind,{})}
                reset_check()
                while self._followup_tabs.count()>1:self._followup_tabs.removeTab(1)
                page=self._followup_pages.get(kind)
                if page is not None:self._followup_tabs.addTab(page,{"Bestellbestätigung":"Termin","Lieferschein":"Lieferdaten","Leistungsnachweis":"Leistungsdaten","Rechnung":"Rechnungsdaten"}[kind])
                if kind=="Rechnung" and hasattr(self,"_server_deposits"):
                    self._followup_tabs.addTab(self._server_deposits,"Zahlungen")
                    self._server_deposits._buttons()
            render_positions()
        invoice_fields=self._followup_type_fields.get("Rechnung",{})
        if "discount_percent" in invoice_fields:
            invoice_fields["discount_percent"].textChanged.connect(render_positions)
        self.typ_combo.currentIndexChanged.connect(render);render()
        footer=QHBoxLayout()
        if context.allow_details:
            self._followup_check_button=QPushButton("Daten prüfen")
            self._followup_check_button.setProperty("class","secondary")
            self._followup_check_button.setToolTip("Fehlende Datums- und Lieferadressangaben prüfen")
            self._followup_check_button.clicked.connect(self._server_followup_check)
            footer.addWidget(self._followup_check_button)
        footer.addStretch()
        close=QPushButton("Abbrechen" if context.editable else "Schließen");close.setProperty("class","secondary");close.clicked.connect(self.reject);footer.addWidget(close)
        if context.editable:
            self.btn_ok=QPushButton("Entwurf speichern");self.btn_ok.clicked.connect(self.accept);footer.addWidget(self.btn_ok)
        outer.addLayout(footer)
        fit_to_screen(self,900,740,min_w=500,min_h=450)

    def _server_followup_check(self):
        from server.followup_details import LABELS, missing_draft_details
        context=self._server_draft_context
        if context is None or not context.valid_host(self.app):return
        kind=self.typ_combo.currentData()
        if kind not in context.options or not context.allow_details:return
        try:
            missing=missing_draft_details(kind,self._server_followup_values(kind))
        except ValueError as exc:
            self.error.setText(str(exc));return
        if missing:
            self.error.setText("Fehlende Angaben für die Vorbereitung: "+", ".join(LABELS[key] for key in missing)+". Der Entwurf bleibt speicherbar.")
            first=missing[0]
            page_index=0 if first=="document_date" else 1
            if self._followup_tabs.count()>page_index:self._followup_tabs.setCurrentIndex(page_index)
            self._followup_fields[first].setFocus()
        else:
            self.error.setText("Datums- und Lieferadressprüfung abgeschlossen. Keine Freigabe zur verbindlichen Ausgabe.")

    def _server_followup_values(self,kind):
        from server.followup_details import COMMON,TYPED,normalize_details
        if not self._server_draft_context.allow_details:return {}
        values={}
        for key in (*COMMON,*TYPED[kind]):
            field=self._followup_fields[key]
            values[key]=field.toPlainText() if key=="note" else field.text()
            if key=="discount_percent":values[key]=values[key].replace(",",".")
            values[key]=self._server_date_text(key,values[key])
        normalized=normalize_details(kind,values)
        if kind=="Rechnung":
            from server.followup_details import invoice_amounts
            invoice_amounts(self._server_draft_context.data,normalized)
        return normalized

    @staticmethod
    def _server_picker(records, selected, snapshot=None):
        from ui.kit import fmt_eur
        box = QComboBox()
        box.addItem("Auswählen", None)
        for reference, label in records.items():
            text = f"{label[0]} · {label[1]}"
            if len(label)>2:
                text += " · " + fmt_eur(label[2])
            box.addItem(text, reference)
            if reference == selected:
                box.setCurrentIndex(box.count()-1)
        if selected[0] and selected not in records:
            # Alte Stände niemals stillschweigend aktualisieren oder als
            # gültige Auswahl speichern. Nutzer überprüft die neuen Daten.
            snapshot = snapshot or {}
            box.setItemText(0, f"{snapshot.get('name','Älterer Stand')} · bitte neu auswählen")
        return box

    def _server_add_line(self, line=None):
        if self.table.rowCount() >= 100:
            return
        line = line or {}
        i = self.table.rowCount()
        self.table.insertRow(i)
        invoice=bool(getattr(self,"_is_server_invoice",False))
        free=invoice and line.get("position_type")=="free"
        if free:
            product=QWidget()
            product.setProperty("serverFreePosition",True)
            stack=QVBoxLayout(product);stack.setContentsMargins(2,2,2,2);stack.setSpacing(2)
            snapshot=line.get("product_snapshot") or {}
            for key,caption in (("name","Bezeichnung"),("description","Bemerkung"),("unit","Einheit")):
                field=QLineEdit(str(line.get(key,snapshot.get(key,snapshot.get({"description":"beschreibung","unit":"einheit"}.get(key,key),"")))));field.setObjectName("invoiceFree_"+key)
                field.setPlaceholderText(caption);field.setAccessibleName(caption)
                field.textChanged.connect(self._server_update_invoice_amounts);stack.addWidget(field)
            self.table.setRowHeight(i,94)
        else:
            product = self._server_picker(self._server_draft_context.products,
                (line.get("product_id"),line.get("product_revision")),line.get("product_snapshot"))
            product.setAccessibleName("Artikel")
        quantity = QLineEdit(str(line.get("quantity","1")))
        quantity.setAccessibleName("Menge")
        self.table.setCellWidget(i,0,product)
        self.table.setCellWidget(i,1,quantity)
        if self._server_draft_context.allow_line_kind:
            art=QComboBox()
            art.addItem("Nicht zugeordnet",None)
            for value in ("Ware","Dienstleistung"):art.addItem(value,value)
            art.setCurrentIndex(max(0,art.findData(line.get("art"))))
            self.table.setCellWidget(i,2,art)
        if getattr(self,"_server_invoice_extended",False):
            column=self._server_invoice_input_col
            price=QLineEdit(str(line.get("unit_gross","")));price.setAccessibleName("Einzelpreis brutto")
            tax=QLineEdit(str(line.get("tax_rate","")));tax.setAccessibleName("MwSt Prozent")
            self.table.setCellWidget(i,column,price);self.table.setCellWidget(i,column+1,tax)
            discount=QWidget();layout=QHBoxLayout(discount);layout.setContentsMargins(1,1,1,1);layout.setSpacing(2)
            value=QLineEdit(str(line.get("discount_amount",line.get("discount_percent",""))))
            value.setObjectName("invoiceLineDiscount");value.setAccessibleName("Positionsrabatt");value.setPlaceholderText("0")
            mode=QComboBox();mode.setObjectName("invoiceLineDiscountMode");mode.setAccessibleName("Rabattart")
            mode.addItem("%","discount_percent");mode.addItem("€","discount_amount")
            mode.setCurrentIndex(1 if "discount_amount" in line else 0);mode.setFixedWidth(54)
            mode.setToolTip("Prozent oder absoluter EUR-Rabatt der gesamten Position")
            layout.addWidget(value,1);layout.addWidget(mode)
            self.table.setCellWidget(i,column+2,discount)
            def placeholders(*_):
                if free:
                    price.setPlaceholderText("Preis");tax.setPlaceholderText("Steuer")
                else:
                    label=self._server_draft_context.products.get(product.currentData(),()) if self._server_draft_context else ()
                    price.setPlaceholderText(str(label[-2]).replace(".",",") if len(label)>3 else "Katalog")
                    tax.setPlaceholderText(str(label[-1]).replace(".",",") if len(label)>3 else "Katalog")
            placeholders()
            if not free:
                price.setToolTip("Leer: Katalogpreis. Eingabe: individueller Brutto-Einzelpreis.")
                tax.setToolTip("Leer: Katalogsteuersatz. Eingabe: individueller Steuersatz.")
                product.currentIndexChanged.connect(placeholders)
                product.currentIndexChanged.connect(self._server_update_invoice_amounts)
            for field in (quantity,price,tax,value):field.textChanged.connect(self._server_update_invoice_amounts)
            mode.currentIndexChanged.connect(self._server_update_invoice_amounts)
            if self._server_draft_context.allow_line_kind:art.currentIndexChanged.connect(self._server_update_invoice_amounts)
            self._server_update_invoice_amounts()
        elif invoice:
            product.currentIndexChanged.connect(self._server_update_invoice_amounts)
            quantity.textChanged.connect(self._server_update_invoice_amounts)
            if self._server_draft_context.allow_line_kind:art.currentIndexChanged.connect(self._server_update_invoice_amounts)
            self._server_update_invoice_amounts()

    def _server_remove_line(self):
        if self.table.currentRow()>=0:
            self.table.removeRow(self.table.currentRow())
            if getattr(self,"_is_server_invoice",False):self._server_update_invoice_amounts()

    def _server_draft_values(self,*,preview=False):
        context=self._server_draft_context;customer=self.customer.currentData()
        recipient=getattr(self,"_server_recipient_creation",None)
        if recipient is not None and recipient.widget.isVisible():
            raise ValueError("Bitte Kundendaten zuerst speichern oder die Bearbeitung abbrechen.")
        if not customer:raise ValueError("Bitte aktuell freigegebenen Lieferanten auswählen." if getattr(self,"_is_server_creditor",False) else "Bitte aktuell freigegebenen Kunden auswählen.")
        lines=[]
        for i in range(self.table.rowCount()):
            widget=self.table.cellWidget(i,0)
            invoice=bool(getattr(self,"_is_server_invoice",False))
            free=invoice and widget.property("serverFreePosition") is True
            if free:
                line={"position_type":"free",**{key:widget.findChild(QLineEdit,"invoiceFree_"+key).text().strip() for key in ("name","description","unit")}}
            else:
                product=widget.currentData()
                if not product:raise ValueError(f"Position {i+1}: aktuellen Artikel auswählen.")
                line={"product_id":product[0],"product_revision":product[1]}
            line["quantity"]=self.table.cellWidget(i,1).text().strip().replace(",",".")
            if getattr(self,"_server_invoice_extended",False):
                column=self._server_invoice_input_col
                for off,key in enumerate(("unit_gross","tax_rate")):
                    value=self.table.cellWidget(i,column+off).text().strip().replace(",",".")
                    if value or free:line[key]=value
                discount=self.table.cellWidget(i,column+2)
                value=discount.findChild(QLineEdit,"invoiceLineDiscount").text().strip().replace(",",".")
                if value:line[discount.findChild(QComboBox,"invoiceLineDiscountMode").currentData()]=value
            if context.allow_line_kind:
                art=self.table.cellWidget(i,2).currentData()
                if art is not None:line["art"]=art
            lines.append(line)
        if getattr(self,"_is_server_creditor",False):
            return {"supplier_source":{"source_kind":customer[0],"source_id":customer[1],"source_revision":customer[2]},"lines":lines,"details":self._server_invoice_details(preview=preview)}
        values={"customer_id":customer[0],"customer_revision":customer[1],"lines":lines,"note":self.note.toPlainText().strip()}
        if getattr(self,"_is_server_invoice",False):
            values["note"]="";values["details"]=self._server_invoice_details(preview=preview)
            if hasattr(self,"_server_deposits"):
                rows=self._server_deposits.rows()
                if rows and self._server_deposit_owner!=customer[0]:raise ValueError("Anzahlungs-Vormerkungen zuerst entfernen, bevor der Kunde gewechselt wird.")
                values["deposit_proposals"]=rows
        return values

    def _server_entwurf_uebernehmen(self):
        context=self._server_draft_context
        if context is None or not context.valid_host(self.app):self.force_close_server_draft();return False
        try:
            values=self._server_draft_values();context.prepare_save(values)
            self.data=values
        except (ValueError,PermissionError) as exc:self.error.setText(str(exc));self.error.show();return False
        return True

    def force_close_server_draft(self):
        """Bei Lock/Ablauf auch Kataloge und bereits eingegebene Daten löschen."""
        if not getattr(self,"_is_server_draft",False) or self._server_draft_context is None:
            return
        if getattr(self,"_is_server_travel",False):
            from ui.server_travel_draft import clear
            clear(self);return
        if getattr(self,"_is_server_contract",False):
            from ui.server_contract_draft import clear
            clear(self);return
        self.data.clear()
        self._server_draft_context = None
        recipient=getattr(self,"_server_recipient_creation",None)
        if recipient is not None:recipient.clear()
        if hasattr(self,"_server_deposits"):
            for field in self._server_deposits.findChildren(QLineEdit):field.clear()
            for box in self._server_deposits.findChildren(QComboBox):box.clear()
            self._server_deposits.set_rows([]);self._server_deposit_owner=None
        if hasattr(self,"_followup_fields") or getattr(self,"_is_server_creditor",False) or hasattr(self,"_server_deposits"):
            for dialog in self.findChildren(QDialog):
                if dialog.isVisible():QDialog.reject(dialog)
        if getattr(self,"_is_server_invoice",False):
            # Cell editors are destroyed asynchronously by Qt. Clear protected
            # row text immediately, before the owning dialog is disposed.
            for field in self.table.findChildren(QLineEdit):
                with QSignalBlocker(field):field.clear()
            for box in self.table.findChildren(QComboBox):
                with QSignalBlocker(box):box.clear()
        self.customer.clear(); self.note.clear(); self.table.setRowCount(0)
        if hasattr(self,"typ_combo"):self.typ_combo.clear()
        fields=[*getattr(self,"_followup_common_fields",{}).values(),*(field for registry in getattr(self,"_followup_type_fields",{}).values() for field in registry.values())]
        for field in [*fields,*getattr(self,"_invoice_fields",{}).values()]:
            if hasattr(field,"clear"):field.clear()
            else:field.setText("")
        self.total.clear(); self.error.clear()
        for name in ("_server_order_number_label","_server_company_label","_server_type_label","_server_recipient_label"):
            label=getattr(self,name,None)
            if label is not None:label.clear()
        if self.isVisible():
            QDialog.reject(self)

    def _kopfgruppen_titel(self, basis):
        kontext = getattr(self, "_vertrags_folge", None) or {}
        gespeicherter_link = (getattr(self, "rec", None) or {}).get("vertragsbezug") or {}
        nummer = kontext.get("anzeige_vertragsnummer") or gespeicherter_link.get("vertragsnummer") or ""
        if nummer:
            return f"{basis} (Vertrag {str(nummer).replace('&', '&&')})"
        if self.bestellnr:
            return f"{basis} (Auftrag {self.bestellnr})"
        return basis

    def _baue_kopf_empfaenger(self, left, rec, auftragsarten, abo_intervalle):
        # ---------------- Kopf ----------------
        # Typ direkt in der Gruppenüberschrift (kein separates Typ-Feld)
        # Fixe Gruppenüberschrift: bei Dokumenten 'Dokument', bei
        # Bestellungen/Aufträgen 'Auftrag' – wechselt NICHT mit der
        # Auftragsart.
        gb_titel = "Auftrag" if self.typ == "Bestellung" else "Dokument"
        self.gb_k = QGroupBox(self._kopfgruppen_titel(gb_titel))
        gb_k = self.gb_k
        fk = QFormLayout(gb_k)
        fk.setHorizontalSpacing(12)

        # ----- Auftragsart (nur bei 'Neuer Auftrag') -----
        self.ausgabe = None
        if self.typ == "Bestellung":
            self.auftragsart = QComboBox()
            # Liste bei jedem Öffnen neu lesen: im Dokumenten-Tab
            # angelegte Auftragsarten sind sofort auswählbar.
            from core.auftragstypen import load_auftragstypen
            konfig_arten = list(load_auftragstypen())
            arten = list(dict.fromkeys(
                (load_settings(include_secrets=False).get("auftragsarten") or auftragsarten)
                + konfig_arten))
            from core.vertragstypen import allgemeine_vertragstypen
            from ui.dokument_auftragsvertrag_mixin import VERTRAG, DIENSTLEISTUNGSVERTRAG, REISEVERTRAG
            vertragsnamen = {VERTRAG, DIENSTLEISTUNGSVERTRAG, REISEVERTRAG,
                             *allgemeine_vertragstypen(nur_aktive=False)}
            gesperrte_namen = {name.casefold() for name in vertragsnamen | {"Reiseplanung", "Reiseauftrag"}}
            arten = [a for a in arten if a.casefold() not in gesperrte_namen]
            altart = (rec or {}).get("auftragsart")
            if altart and altart not in arten:
                # Bestandsaufträge behalten ihren ursprünglichen Typ; er
                # ist für neue Aufträge oder unberechtigte Nutzende kein Bypass.
                arten.append(altart)
            if getattr(self, "_vertragsanlage", False):
                arten.append(VERTRAG)
            self.auftragsart.addItems(arten)
            fk.addRow("Auftragsart:", self.auftragsart)

            # ----- Ausgabe: digital oder Brief (umschlagoptimiert) -----
            # Digital (Standard): PDF/E-Mail — Brief: druckoptimiertes
            # Layout mit Adressfeld je Umschlag (DIN lang/C6-5/C5/C4/
            # ohne Fenster); steuert den Nach-Erstellung-Dialog.
            # Vorbelegung aus der Auftragsart (Dokumente-Tab), sonst
            # global.
            self.ausgabe = self._ausgabe_combo_art()
            self.ausgabe_label = QLabel("Ausgabe:")
            fk.addRow(self.ausgabe_label, self.ausgabe)

            # Art des Auftrags: Product/Dienstleistung/gemischt — steuert
            # den Workflow-Aushang (Lieferschein für Waren,
            # Leistungsnachweis für Dienstleistungen) automatisch.
            self.leistung_art = QComboBox()
            self.leistung_art.addItems(
                ["Automatisch (nach Positionen)", "Produkt",
                 "Dienstleistung", "Gemischt"])
            self.leistung_art.setToolTip(
                "Produkt: nur Waren (Lieferschein); Dienstleistung: nur "
                "Dienstleistungen (Leistungsnachweis); Gemischt: beide "
                "Dokumente. 'Automatisch' rät aus den Positionen.")
            fk.addRow("Inhalt:", self.leistung_art)

            self.lbl_abo = QLabel("Intervall:")
            abo_row = QHBoxLayout()
            self.abo_intervall = QComboBox()
            self.abo_intervall.addItems(abo_intervalle)
            from ui.formular_zeitfelder import DatumEingabe
            self.e_abo_ende = DatumEingabe()
            self.e_abo_ende.setPlaceholderText(
                "Ende TT.MM.JJJJ (leer = unbefristet)")
            abo_row.addWidget(self.abo_intervall)
            abo_row.addWidget(self.e_abo_ende, 1)
            fk.addRow(self.lbl_abo, abo_row)

            # Abweichender Abrechnungstag (z. B. zum 1. statt zum
            # Auftragsdatum); 0 = Auftragsdatum verwenden
            from PySide6.QtWidgets import QSpinBox as _QSpin
            self.lbl_abo_tag = QLabel("Abrechnungstag:")
            abo_tag_row = QHBoxLayout()
            self.e_abo_tag = _QSpin()
            self.e_abo_tag.setRange(0, 31)
            self.e_abo_tag.setSpecialValueText("Auftragsdatum")
            self.e_abo_tag.setFixedWidth(140)
            abo_tag_row.addWidget(self.e_abo_tag)
            abrechnungshilfe = ("Bei „Auftragsdatum“ gilt dessen Kalendertag. "
                               "In kürzeren Monaten wird am Monatsende abgerechnet.")
            for widget in (self.e_abo_tag, self.lbl_abo_tag):
                widget.setToolTip(abrechnungshilfe)
            self.e_abo_tag.setAccessibleDescription(abrechnungshilfe)
            fk.addRow(self.lbl_abo_tag, abo_tag_row)

            def _art_changed(t):
                if getattr(self, "_vertragsseite", None) is not None:
                    if t == VERTRAG:
                        self._vertragsart_gewechselt()
                        return
                    if self._vertragsmodus:
                        self._vertragsmodus_wechseln(False)
                # Intervall/Laufzeit/Abrechnungstag nur bei wiederkehrenden
                # Auftragsarten (Registry, Standard: 'Abonnement')
                if getattr(self, "form_tabs", None) is not None:
                    self._formular_aufbauen()
                self._word_button_aktualisieren()
                vis = _art_wiederkehrend(t)
                if getattr(self, "gb_z", None) is not None:
                    self.gb_z.setVisible(
                        self._aktive_formular_cfg().get("zahlung") != "keine")
                self.lbl_abo.setVisible(vis)
                self.abo_intervall.setVisible(vis)
                self.e_abo_ende.setVisible(vis)
                self.lbl_abo_tag.setVisible(vis)
                self.e_abo_tag.setVisible(vis)
                # Benutzerdefinierte Kopfbereiche pro Auftragsart.
                # Pflichtfelder Auftragsart und Nummer bleiben immer sichtbar.
                kopffelder = self._aktive_formular_cfg().get("auftrag_kopffelder") or {}
                for feld_key, widget in (("ausgabe", self.ausgabe),
                                         ("inhalt", self.leistung_art)):
                    sichtbar = bool(kopffelder.get(feld_key, True))
                    widget.setVisible(sichtbar)
                    beschriftung = fk.labelForField(widget)
                    if beschriftung is not None:
                        beschriftung.setVisible(sichtbar)
                self.lbl_abo.setVisible(vis and kopffelder.get("intervall", True))
                self.abo_intervall.setVisible(vis and kopffelder.get("intervall", True))
                self.e_abo_ende.setVisible(vis and kopffelder.get("intervall", True))
                self.lbl_abo_tag.setVisible(vis and kopffelder.get("abrechnungstag", True))
                self.e_abo_tag.setVisible(vis and kopffelder.get("abrechnungstag", True))
                # Button/Vorschau an die Auftragsart anpassen
                if getattr(self, "btn_ok", None):
                    self.btn_ok.setText(f"{t} erstellen")
                self._word_button_aktualisieren()
                if getattr(self, "_init_done", False):
                    self.setWindowTitle(
                        f"{t} erstellen"
                        + (f" – Auftrag {self.bestellnr}"
                           if self.bestellnr else ""))
                    self._update_preview()
            self.auftragsart.currentTextChanged.connect(_art_changed)
            _art_changed(self.auftragsart.currentText())
        else:
            self.auftragsart = None

        # ----- Dokumenttyp + Ausgabe: Dokumenttyp zuerst, direkt darunter
        # der Ausgabetyp (Digital/Brief) — wie bei Aufträgen (Auftragsart
        # → Ausgabe). Bewusst OHNE editor_felder-Sperre: 'ausgabe' ist
        # eine Render-/Ausgabe-Option und steht in keinen bestehenden
        # editor_felder-Listen — mit Sperre erschiene das Feld bei
        # Bestandstypen nie.
        # self.cfg wurde bereits ganz am Anfang initialisiert.
        # KEIN lokaler Import von doktyp: sonst ist der frühere Zugriff
        # im selben __init__ ein UnboundLocalError.
        self.typ_combo = None
        if self.typ != "Bestellung":
            erlaubt = erstellbare_typen(mit_auftrag=bool(self.bestellnr))
            if getattr(self, "_vertrags_folge", None):
                from services.vertragsfolgen import dokumenttypen
                erlaubt = [typ for typ in erlaubt if typ in dokumenttypen()]
            if self.typ not in erlaubt:
                erlaubt = sorted(erlaubt + [self.typ])
            else:
                erlaubt = list(erlaubt)
            self.typ_combo = QComboBox()
            self.typ_combo.blockSignals(True)
            self.typ_combo.addItems(erlaubt)
            self.typ_combo.setCurrentText(self.typ)
            self.typ_combo.blockSignals(False)
            self.typ_combo.setEnabled(self.rec is None)
            fk.addRow("Dokumenttyp:", self.typ_combo)
        # A single Rechnung type covers receivables and payables. For imported
        # documents the existing import-specific selector is authoritative.
        self.rechnung_richtung = QComboBox(self)
        self.rechnung_richtung.addItem("Debitoren · Ausgang", "ausgang")
        self.rechnung_richtung.addItem("Kreditoren · Eingang", "eingang")
        direction = ((self.rec or {}).get('beleg_richtung') or 'ausgang')
        self.rechnung_richtung.setCurrentIndex(max(0, self.rechnung_richtung.findData(direction)))
        self.rechnung_richtung.setEnabled(self.rec is None and not getattr(self, '_import_modus', False))
        self.rechnung_richtung_label = QLabel("Rechnungsart:")
        fk.addRow(self.rechnung_richtung_label, self.rechnung_richtung)
        self.rechnung_originalnr = QLineEdit(self)
        self.rechnung_originalnr.setPlaceholderText("Rechnungsnummer des Lieferanten")
        self.rechnung_originalnr_label = QLabel("Original-Rechnungsnr.:")
        fk.addRow(self.rechnung_originalnr_label, self.rechnung_originalnr)
        from ui.formular_zeitfelder import DatumFeld
        self.rechnung_originaldatum=DatumFeld(self)
        self.rechnung_eingangsdatum=DatumFeld(self)
        self.rechnung_faelligdatum=DatumFeld(self)
        self.rechnung_kostenkategorie=QLineEdit(self)
        self.rechnung_zahlungsreferenz=QLineEdit(self)
        self._kreditor_felder=[]
        for titel,feld in (("Original-Rechnungsdatum:",self.rechnung_originaldatum),
                            ("Eingangsdatum:",self.rechnung_eingangsdatum),
                            ("Fällig am (Original):",self.rechnung_faelligdatum),
                            ("Kostenkategorie:",self.rechnung_kostenkategorie),
                            ("Zahlungsreferenz:",self.rechnung_zahlungsreferenz)):
            label=QLabel(titel);fk.addRow(label,feld);self._kreditor_felder.append((label,feld))
            (feld.changed if isinstance(feld,DatumFeld) else feld.textChanged).connect(lambda *_: self._update_preview() if getattr(self,"_init_done",False) else None)

        self.rechnung_richtung.currentIndexChanged.connect(self._rechnung_richtung_geaendert)
        self.rechnung_originalnr.textChanged.connect(
            lambda *_: self._update_preview() if getattr(self, '_init_done', False) else None)
        if self.typ != "Bestellung":
            self.ausgabe = self._ausgabe_combo()
            self.ausgabe_label = QLabel("Ausgabe:")
            fk.addRow(self.ausgabe_label, self.ausgabe)
            self.typ_combo.currentTextChanged.connect(self._typ_geaendert)
        krow = QHBoxLayout()
        self.e_nummer = QLineEdit(self._neue_nummer())
        if self.rec and not self.cfg.get("bearbeiten_storno_pflicht", False):
            self.e_nummer.setReadOnly(True)
        krow.addWidget(self.e_nummer, 1)
        self.e_zahlungsziel = QLineEdit(str(self.cfg.get("faellig_tage") or 14))
        self.e_zahlungsziel.setFixedWidth(55)
        self.e_zahlungsziel.setEnabled(self.cfg.get("faellig_tage") is not None
                                       or self.typ == "Bestellung")
        fk.addRow("Nummer:", krow)
        # Freier Betreff: Der dynamische Ausgabeblock positioniert sich
        # unterhalb des Brief-Fensters und verschiebt folgenden Inhalt.
        self.e_betreff = QLineEdit(self)
        self.e_betreff.setPlaceholderText("Automatisch: Dokumenttitel")
        self.e_betreff.setToolTip("Optionaler dynamischer Betreff. Ohne Angabe wird der Dokumenttitel verwendet.")
        self.e_betreff.textChanged.connect(self._update_preview)
        fk.addRow("Betreff:", self.e_betreff)
        self.zahlungsziel_label = QLabel("Zahlungsziel (Tage):")
        fk.addRow(self.zahlungsziel_label, self.e_zahlungsziel)
        from ui.rechnungsangaben import Rechnungsangaben
        self.rechnungsangaben = Rechnungsangaben(self)
        self.rechnungsangaben.hide()
        self.rechnungsangaben.changed.connect(lambda: self._pos_render_table() if getattr(self, "_init_done", False) else None)
        self.rechnungsangaben.changed.connect(self._abo_vorschau)
        self._rechnung_richtung_geaendert()
        left.addWidget(gb_k)

        # ---------------- Empfänger (EIN Block) ----------------
        gesperrt = bool(self.bestellnr and not rec)
        gb_e = QGroupBox("Empfänger"
                         + (" (durch Auftrag vorgegeben)"
                            if gesperrt else ""))
        self.gb_e = gb_e
        self._rechnung_richtung_geaendert()
        fe = QFormLayout(gb_e)
        fe.setHorizontalSpacing(12)
        nrow = QHBoxLayout()
        nrow.setProperty("responsiveAlignedField", True)
        nrow.setSpacing(8)
        self.name_combo = QComboBox()
        self._kunden_name_model = QStandardItemModel(self.name_combo)
        self.name_combo.setModel(self._kunden_name_model)
        self.name_combo.setEditable(True)
        self.name_combo.setInsertPolicy(QComboBox.NoInsert)
        self.name_combo.addItem("")
        # Kundenliste ist oft groß und SQLite-Zugriffe beim Öffnen der
        # Dialogmaske blockieren die GUI. Completer erst bei Eingabe laden.
        self._kunden_namen_geladen = False
        # The editable combo already owns a completer; keep and configure it
        # instead of replacing it while its model is attached.
        self._kunden_completer = self.name_combo.completer()
        comp = self._kunden_completer
        comp.setModel(self._kunden_name_model)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.name_combo.setCompleter(comp)
        comp.activated.connect(self._kunde_laden)
        self.name_combo.activated.connect(
            lambda _i: self._kunde_laden(self.name_combo.currentText()))
        nrow.addWidget(self.name_combo, 1)
        b_kunde = QPushButton("Auswählen …")
        self.b_empfaenger_auswaehlen = b_kunde
        b_kunde.setProperty("class", "secondary")
        b_kunde.setAutoDefault(False)
        b_kunde.clicked.connect(self._kunde_waehlen)
        # Zusammen halten, auch wenn eine schmale Maske die Namenszeile umbricht.
        empfaenger_aktionen = QWidget(gb_e)
        aktionen = QHBoxLayout(empfaenger_aktionen)
        aktionen.setProperty("responsiveFixedRow", True)
        aktionen.setContentsMargins(0, 0, 0, 0)
        aktionen.setSpacing(6)
        aktionen.addWidget(b_kunde)
        from ui.shell import svg_icon

        self.b_kundendaten_speichern = QPushButton()
        self.b_kundendaten_speichern.setProperty("class", "secondary")
        self.b_kundendaten_speichern.setAutoDefault(False)
        self.b_kundendaten_speichern.setFixedSize(32, 30)
        self.b_kundendaten_speichern.setIconSize(QSize(16, 16))
        self.b_kundendaten_speichern.setStyleSheet("padding: 2px;")
        self.b_kundendaten_speichern.setIcon(svg_icon(
            '<circle cx="9" cy="8" r="3"/><path d="M3 19v-2a4 4 0 0 1 4-4h4m3 4 2 2 5-5"/>',
            "#6fbf92", 16))
        self.b_kundendaten_speichern.setToolTip("Kundendaten speichern")
        self.b_kundendaten_speichern.setAccessibleName("Kundendaten speichern")
        session = getattr(self.app, "session", None)
        self.b_kundendaten_speichern.setEnabled(
            not gesperrt and (session is None or session.darf("akt_kunden_bearbeiten")))
        self.b_kundendaten_speichern.clicked.connect(self._kundendaten_speichern)
        aktionen.addWidget(self.b_kundendaten_speichern)
        nrow.addWidget(empfaenger_aktionen)
        fe.addRow("Name:", nrow)
        krow = QHBoxLayout()
        self.e_kundennr = _KundennrEdit(self._kunde_suchen)
        self.e_kundennr.setPlaceholderText(
            "Kundennr eingeben und EINGABE drücken, um zu suchen")
        self.e_kundennr.returnPressed.connect(self._kunde_suchen)
        krow.addWidget(self.e_kundennr, 1)
        fe.addRow("Kundennr:", krow)
        self._empfaenger_nummern_row = krow
        self.t_adresse = QPlainTextEdit()
        self.t_adresse.setFixedHeight(64)
        fe.addRow("Adresse:", self.t_adresse)
        self.e_email = QLineEdit()
        fe.addRow("E-Mail:", self.e_email)
        self.e_telefon = QLineEdit()
        fe.addRow("Telefon:", self.e_telefon)
        _kopf_empfaenger_spalten(fk, fe)
        left.addWidget(gb_e)
        self._perf_phase("Kopf und Empfaenger")

        return gesperrt

    def _baue_standardbereiche(self, left, zahlungsmethoden):
        # ---------------- Positionen ----------------
        gb_p = QGroupBox("Positionen")
        hp = QHBoxLayout(gb_p)
        hp.setContentsMargins(10, 10, 10, 10)
        hp.setSpacing(10)

        tools = QVBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)

        from ui.aerion_layout import mail_icon_button
        def _tool(icon, tip, slot):
            button = mail_icon_button(icon, tip, gb_p, slot)
            button.setFixedSize(28, 28)
            tools.addWidget(button, 0, Qt.AlignHCenter)
            return button

        _tool("plus", "Artikel hinzufügen", self._add_item_dialog)
        _tool("list", "Text-/Leerzeile hinzufügen", self._add_freitext)
        _tool("trash", "Markierte Position entfernen", self._remove_item)
        _tool("up", "Position nach oben", lambda: self._move_item(-1))
        _tool("down", "Position nach unten", lambda: self._move_item(1))
        _tool("edit", "Großer Positions-Editor (Excel-Import/Export)", self._positions_editor)
        self.btn_position_datum = _tool("calendar", "Datum der markierten Position", self._positionsdatum_dialog)
        self.btn_position_datum.setObjectName("positions_datum_button")
        self.btn_position_datum.setStyleSheet(self.btn_position_datum.styleSheet().replace("mailInlineAction","positions_datum_button"))
        self.btn_rabatt = _tool("percent", "Rabatt", self._rabatt_dialog)
        self.btn_anzahlungen = _tool("euro", "Anzahlung hinzufügen / bearbeiten", lambda *_: self._anzahlung_position_bearbeiten())
        self.btn_anzahlungen.setAccessibleName("Anzahlungen")
        self.btn_anzahlungen.setObjectName("anzahlungen_button")
        self.btn_anzahlungen.setStyleSheet(self.btn_anzahlungen.styleSheet().replace("mailInlineAction","anzahlungen_button"))
        tools.addStretch()
        hp.addLayout(tools)

        vp = QVBoxLayout()
        vp.setContentsMargins(0, 0, 0, 0)
        vp.setSpacing(6)
        self._positions_date_mode = "hidden"
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Artikel", "Bemerkung", "Menge", "Preis", "MwSt", "Summe"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.setMinimumHeight(180)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        gb_p.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # ALLE Felder per Doppelklick auf die jeweilige Zelle editierbar –
        # der große Positions-Editor öffnet sich nur noch über ⛶.
        # Freitext und Leerzeilen gehören als editierbare Positionen
        # in diese Tabelle; es gibt kein zusätzliches Textfeld.
        self._pos_setup_table(mit_freitext=True,rabattspalte=True)
        self.table.itemDoubleClicked.connect(self._anzahlung_doppelklick)
        vp.addWidget(self.table, 1)

        prow = QHBoxLayout()
        self.lbl_netto = QLabel("Netto: 0.00 EUR")
        self.lbl_mwst = QLabel("MwSt: 0.00 EUR")
        for w in (self.lbl_netto, self.lbl_mwst):
            w.setStyleSheet("color:#9a9a9a;")
            prow.addWidget(w)
            prow.addSpacing(14)
        prow.addStretch()
        self.lbl_total = QLabel("Gesamt: 0.00 EUR")
        f = QFont(); f.setBold(True); f.setPointSize(12)
        self.lbl_total.setFont(f)
        prow.addWidget(self.lbl_total)
        vp.addLayout(prow)
        hp.addLayout(vp, 1)
        left.addWidget(gb_p, 1)
        self.gb_p = gb_p            # Referenz für _typ_wechsel_ui

        # ---------------- Freitext (eigene Gruppe, unabhängig von der
        # Positionstabelle ein-/ausblendbar) ----------------
        self.gb_t = QGroupBox("Text (erscheint ohne Betrag im Dokument)")
        ft = QVBoxLayout(self.gb_t)
        self.e_freitext = QPlainTextEdit()
        self.e_freitext.setPlaceholderText(
            "Freitext, z. B. Anschreiben – mehrzeilig möglich. Wird ohne "
            "Betrag ins Dokument übernommen.")
        self.e_freitext.setMinimumHeight(56)
        ft.addWidget(self.e_freitext)
        # Bestandskompatibilität: alter Freitext wird beim Laden in eine
        # editierbare Textposition überführt. Kein zweites Eingabefeld mehr.
        self.gb_t.hide()
        # Keine zweite Textgruppe im Layout: alte Dokumente werden beim
        # Laden als reguläre Textpositionen übernommen.

        # ---------------- Summe (nur Gutschein) ----------------
        self.gb_s = QGroupBox("Summe")
        hs = QHBoxLayout(self.gb_s)
        hs.addWidget(QLabel("Gutscheinwert (EUR):"))
        self.e_summe = QLineEdit()
        self.e_summe.setPlaceholderText("z. B. 50,00")
        hs.addWidget(self.e_summe, 1)
        left.addWidget(self.gb_s)
        self.e_summe.textChanged.connect(self._summe_geaendert)

        # ---------------- Rabatt (Headless-Widgets) ----------------
        # Die Rabatt-SEKTION ist aus dem Editor entfernt (der Rabatt
        # lebt jetzt im Positions-Editor/Rabatt-Dialog, Button "%" in
        # der Toolbar). Die Widgets bleiben unsichtbar erhalten — der
        # Rabatt-Dialog arbeitet mit ihnen (_rabatt_anwenden/_config).
        self.gb_r = QGroupBox("Rabatt")
        hr = QHBoxLayout(self.gb_r)
        self.cb_rabatt = QCheckBox("Rabatt gewähren")
        self.e_rabatt_wert = QLineEdit()
        self.e_rabatt_wert.setPlaceholderText("z. B. 5")
        self.e_rabatt_wert.setFixedWidth(80)
        self.rabatt_einheit = QComboBox()
        self.rabatt_einheit.addItems(["%", "EUR"])
        hr.addWidget(self.cb_rabatt)
        hr.addWidget(QLabel("Wert:"))
        hr.addWidget(self.e_rabatt_wert)
        hr.addWidget(self.rabatt_einheit)
        hr.addStretch()
        # NICHT ins Layout: self.gb_r bleibt unsichtbar.
        self.gb_r.setVisible(False)
        self.cb_rabatt.toggled.connect(self._rabatt_sync)
        self.e_rabatt_wert.textChanged.connect(self._rabatt_sync)
        self.rabatt_einheit.currentTextChanged.connect(self._rabatt_sync)

        # ---------------- Bemerkung ----------------
        self.gb_b = QGroupBox("Bemerkung (erscheint auf dem Dokument)")
        vb = QVBoxLayout(self.gb_b)
        self.t_bemerkung = QPlainTextEdit()
        self.t_bemerkung.setMinimumHeight(48)
        self.t_bemerkung.setPlaceholderText(
            "Optionale Bemerkung, z. B. Lieferhinweise, Dankestext ...")
        self.t_bemerkung.textChanged.connect(self._update_preview)
        vb.addWidget(self.t_bemerkung)
        left.addWidget(self.gb_b)

        # PDF-Optionen (Unterschrift/Preise) werden NICHT mehr pro
        # Dokument im Editor gestellt — Einstellung ausschließlich in
        # der Dokumentenverwaltung (Dokumenttypen-Tab).

        # ---------------- Zahlung ----------------
        self.gb_z = QGroupBox("Zahlung (Pflicht)")
        zahlung_spalte = QVBoxLayout(self.gb_z)
        vz = QHBoxLayout()
        zahlung_spalte.addLayout(vz)
        self.method_checks = {}
        for m in zahlungsmethoden:
            cb = QCheckBox(m)
            cb.toggled.connect(self._update_preview)
            cb.toggled.connect(self._zahlungsdetails_aktualisieren)
            self.method_checks[m] = cb
            vz.addWidget(cb)
        vz.addStretch()
        self.zahlungs_details = QWidget(self.gb_z)
        details_form = QFormLayout(self.zahlungs_details)
        details_form.setContentsMargins(0, 5, 0, 0)
        self.zahlungs_konto = QComboBox(self.zahlungs_details)
        self.zahlungs_konto.currentIndexChanged.connect(self._update_preview)
        self.zahlungs_girocode = QCheckBox("Girocode auf dem Beleg ausgeben")
        self.zahlungs_girocode.setChecked(girocode_aktiv())
        self.zahlungs_girocode.toggled.connect(self._update_preview)
        details_form.addRow("Konto:", self.zahlungs_konto)
        details_form.addRow("", self.zahlungs_girocode)
        self.zahlungs_paypal_email = QLineEdit()
        self.zahlungs_paypal_link = QLineEdit()
        self.zahlungs_paypal_link.setPlaceholderText("https://paypal.me/Name")
        self.zahlungs_paypal_qr = QCheckBox("PayPal-QR auf dem Beleg ausgeben")
        default = (self.rec or {}).get("zahlung") or {}
        if self.rec is None:
            try:default=self.app.get_company_data() or {}
            except Exception:default={}
        self.zahlungs_paypal_email.setText(default.get("paypal_email") or "")
        self.zahlungs_paypal_link.setText(default.get("paypal_link") or "")
        self.zahlungs_paypal_qr.setChecked(bool(default.get("paypal_qr_anzeigen")))
        for field in (self.zahlungs_paypal_email,self.zahlungs_paypal_link):field.textChanged.connect(self._update_preview)
        self.zahlungs_paypal_qr.toggled.connect(self._update_preview)
        details_form.addRow("PayPal-E-Mail:",self.zahlungs_paypal_email)
        details_form.addRow("PayPal.Me-Link:",self.zahlungs_paypal_link)
        details_form.addRow("",self.zahlungs_paypal_qr)
        zahlung_spalte.addWidget(self.zahlungs_details)
        from ui.anzahlungen import AnzahlungenListe
        self.anzahlungen_liste = AnzahlungenListe(
            self.gb_z, self._anzahlungen_brutto, lambda: self._anzahlungen_editierbar(), kompakt=True)
        self.anzahlungen_liste.changed.connect(self._anzahlungen_uebernehmen)
        zahlung_spalte.addWidget(self.anzahlungen_liste)
        self._anzahlungen_ui()
        self._zahlungsdetails_konten_laden()
        self._zahlungsdetails_aktualisieren()
        left.addWidget(self.gb_z)
        self.gb_z.setVisible(self.cfg.get("zahlung") != "keine")

        # ---------------- Skonto (nur Rechnung) ----------------
        # Vorbelegung aus den Zahlungsbedingungen (Einstellungen), frisch
        # geladen, damit Änderungen ohne Neustart greifen.
        _zs = load_settings(include_secrets=False)
        _sk_p = float(_zs.get("skonto_prozent", 2) or 0)
        _sk_t = int(_zs.get("skonto_tage", 14) or 14)
        self.gb_sk = QGroupBox("Skonto")
        hsk = QHBoxLayout(self.gb_sk)
        self.cb_skonto = QCheckBox("Skonto anbieten")
        self.cb_skonto.setChecked(bool(_zs.get("skonto_aktiv"))
                                  and _sk_p > 0)
        self.e_skonto_prozent = QLineEdit(f"{_sk_p:g}")
        self.e_skonto_prozent.setFixedWidth(60)
        self.e_skonto_tage = QLineEdit(str(_sk_t))
        self.e_skonto_tage.setFixedWidth(60)
        hsk.addWidget(self.cb_skonto)
        hsk.addWidget(QLabel("Prozent:"))
        hsk.addWidget(self.e_skonto_prozent)
        hsk.addWidget(QLabel("Bei Zahlung innerhalb (Tage):"))
        hsk.addWidget(self.e_skonto_tage)
        hsk.addStretch()
        left.addWidget(self.gb_sk)
        self.gb_sk.setVisible(self.typ == "Rechnung")
        # Skonto-Änderungen sofort in die Vorschau übernehmen
        self.cb_skonto.toggled.connect(self._update_preview)
        self.e_skonto_prozent.textChanged.connect(self._update_preview)
        self.e_skonto_tage.textChanged.connect(self._update_preview)


    def _baue_vorschau_und_aktionen(self, outer, splitter, rec, titel_typ):
        # ---------------- Buttons ----------------
        # Alle Aktionen in einer Zeile: Abbrechen links, alle Arbeits- und
        # Abschlussaktionen rechts. Das bleibt auch für die Reiseplanung
        # kompakt und entspricht der gewünschten Reihenfolge.
        # Das Footer-Raster bleibt auf grossen Monitoren einzeilig und
        # wird unterhalb von 930 logischen Pixeln automatisch zweizeilig.
        # Dadurch bleiben alle Buttons auch bei Windows-DPI-Skalierung
        # erreichbar, ohne die Formularspalte unnoetig breit zu machen.
        brow = QGridLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setHorizontalSpacing(8)
        brow.setVerticalSpacing(5)
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setProperty("class", "secondary")
        b_cancel.setMinimumHeight(32)
        b_cancel.clicked.connect(self.reject)
        b_word = QPushButton("In Word öffnen")
        b_word.setProperty("class", "secondary")
        b_word.setMinimumHeight(32)
        b_word.setToolTip(
            "Aktuellen Stand als Word-Datei (.docx) exportieren und in "
            "Word/LibreOffice öffnen – dort wird final gestaltet; nach dem "
            "Speichern werden die Änderungen automatisch ins Dokument "
            "übernommen und als PDF zurückgewandelt.")
        b_word.clicked.connect(self._in_word_oeffnen)
        # 'In Word öffnen' hängt nur an der Ausgabe-Engine des Typs:
        # reportlab zeichnet das PDF direkt (Button wäre wirkungslos),
        # alle Word-Vorlagen bieten ihn IMMER an — es gibt keine
        # zusätzliche Freigabe-Checkbox mehr.
        self.b_word = b_word
        self.b_reportlab_dokument = QPushButton("Im Dokumenteditor bearbeiten")
        self.b_reportlab_dokument.setProperty("class", "secondary")
        self.b_reportlab_dokument.setMinimumHeight(32)
        self.b_reportlab_dokument.setToolTip(
            "Eigenständigen Dokumenteditor öffnen. Bei einer aktivierten "
            "Designer-Vorlage oder einem unterstützten Word-Layout: "
            "Dokumentbausteine direkt bearbeiten. Bei den "
            "ursprünglichen ReportLab-Systemlayouts: das echte PDF mit "
            "identischem Logo, Steuerblock und Seitenaufbau öffnen; "
            "Text und Bilder lassen sich dort punktuell bearbeiten. "
            "Die globale Vorlage wird nicht verändert.")
        self._reportlab_normaltext = self.b_reportlab_dokument.text()
        self._reportlab_normalhinweis = self.b_reportlab_dokument.toolTip()
        self.b_reportlab_dokument.clicked.connect(self._passenden_dokumenteditor_oeffnen)
        self._word_button_aktualisieren()
        b_ok = QPushButton("Speichern" if rec
                           else f"{titel_typ} erstellen")
        b_ok.setMinimumHeight(32)
        b_ok.setMinimumWidth(180)
        b_ok.clicked.connect(self._speichern_geschuetzt)
        b_ok.setDefault(True)
        # Import gehört zum selben Erstellungsschritt. Der bisherige
        # Importdialog verwendet denselben DokumentEditor für Korrekturen.
        # Für vorhandene Belege keinen versehentlichen Zweitimport anbieten.
        self.btn_import = QPushButton("Dokument importieren")
        self.btn_import.setProperty("class", "secondary")
        self.btn_import.setMinimumHeight(32)
        self.btn_import.setToolTip("PDF, Word oder Bild importieren und die erkannten Daten im Dokumenteditor prüfen")
        self.btn_import.clicked.connect(self._dokument_import_oeffnen)
        self.btn_import.setVisible(rec is None and self.typ != "Bestellung")
        brow.addWidget(b_cancel, 0, 0)
        brow.setColumnStretch(2, 1)
        brow.addWidget(b_word, 0, 3)
        brow.addWidget(self.b_reportlab_dokument, 0, 4)
        brow.addWidget(self.btn_import, 0, 5)
        brow.addWidget(b_ok, 0, 6)
        self.btn_ok = b_ok          # Referenz für den Blickfang-Hinweis
        self._editor_footer = QWidget(self)
        self._editor_footer.setLayout(brow)
        outer.addWidget(self._editor_footer)

        # ---------------- Vorschau (rechts) ----------------
        right_host = QWidget()
        right_host.setObjectName("glasDokumentVorschau")
        right_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        right_host.setMinimumWidth(240)
        right_host.setMinimumHeight(0)
        self._designer_right_host = right_host
        right = QVBoxLayout(right_host)
        right.setContentsMargins(8, 0, 0, 0)
        self.lbl_blickfang = QLabel("")
        self.lbl_blickfang.setStyleSheet(
            "color:#d9a441; font-weight:600; padding:2px 0;")
        self.lbl_blickfang.setWordWrap(True)
        self.lbl_blickfang.hide()
        right.addWidget(self.lbl_blickfang)
        self.lbl_pdf_vorschau = QLabel("PDF-Vorschau (live):")
        right.addWidget(self.lbl_pdf_vorschau)
        from ui.pdf_render import (PdfPreviewWidget, kann_rendern,
                                   raster_vorschau_bevorzugt)
        self._pdf_raster = False
        self.pdf_view = None
        if kann_rendern() and raster_vorschau_bevorzugt():
            self._pdf_raster = True
            self._pdf_doc = PdfPreviewWidget(self, ganze_seite=True)
            self.pdf_view = self._pdf_doc
            right.addWidget(self.pdf_view, 1)
            self.preview = None
        else:
            try:
                from ui.native_pdf_view import native_pdf_view
                self._pdf_doc,self.pdf_view=native_pdf_view(self)
                self._pdf_doc.pageCountChanged.connect(self._vorschau_seitenabstand)
                right.addWidget(self.pdf_view, 1)
                self.preview = None
            except (ImportError, RuntimeError):
                if kann_rendern():
                    self._pdf_raster = True
                    self._pdf_doc = PdfPreviewWidget(self, ganze_seite=True)
                    self.pdf_view = self._pdf_doc
                    right.addWidget(self.pdf_view, 1)
                    self.preview = None
                else:
                    self._pdf_doc = None
                    self.preview = QPlainTextEdit()
                    self.preview.setReadOnly(True)
                    self.preview.setFont(QFont("Consolas", 9))
                    right.addWidget(self.preview, 1)

        # Gleiche Taktungs-/Timerlogik fuer Dokument- und Vorlageneditor.
        from services.vorschau_planung import (einzel_vorschau_timer,
            dokument_intervall_ms)
        from core.doktypen import pdf_engine_fuer
        self._prev_timer = einzel_vorschau_timer(
            self, self._render_pdf_preview,
            dokument_intervall_ms(pdf_engine_fuer(self.typ), erste_anzeige=True))
        self.finished.connect(self._vorschau_bei_dialogende_stoppen)

        # Buttons unter dem Bildschirmrand? -> Hinweis + Blickfang einblenden
        QTimer.singleShot(0, self._pruefe_blickfang)

        self.btn_bon_prev = QPushButton("▸ Bon-Vorschau")
        self.btn_bon_prev.setProperty("class", "secondary")
        self.btn_bon_prev.clicked.connect(self._toggle_bon_preview)
        right.addWidget(self.btn_bon_prev)
        # Druckbild-Vorschau (dieselben Druckdaten wie ein echter Bon),
        # keine separate veraltete ASCII-Textsimulation mehr.
        self.bon_preview = QScrollArea()
        self.bon_preview.setWidgetResizable(True)
        self.bon_preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.bon_preview_image = QLabel()
        self.bon_preview_image.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.bon_preview_image.setStyleSheet(
            "background:#303030; color:palette(text); padding:6px;")
        self.bon_preview.setWidget(self.bon_preview_image)
        self.bon_preview.setVisible(bool(self.cfg.get("bon_only")))
        right.addWidget(self.bon_preview, 1)
        self.pdf_preview_host = (self.pdf_view if getattr(self, "pdf_view", None) is not None
                                 else (self._pdf_doc if getattr(self, "_pdf_doc", None) is not None
                                       else self.preview))
        if self.cfg.get("bon_only"):
            if self.pdf_preview_host is not None:
                self.pdf_preview_host.hide()
            self.btn_bon_prev.setText("Bon-Vorschau")
        splitter.addWidget(right_host)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        self.b_preview_separat = QPushButton('Vorschau')
        self.b_preview_separat.setProperty('class', 'secondary')
        brow.addWidget(self.b_preview_separat, 0, 1)
        self._editor_footer_buttons = (
            b_cancel, self.b_preview_separat, b_word,
            self.b_reportlab_dokument, self.btn_import, b_ok)
        self._editor_footer_layout = brow
        self._editor_footer_compact = None
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._preview_single_panel = ResponsiveSinglePanel(
            splitter, right_host, self.b_preview_separat,
            title=self.windowTitle() + ' – Vorschau', breakpoint=1400)
        self.finished.connect(lambda _result: (
            self._preview_single_panel.dialog.reject()
            if self._preview_single_panel.dialog is not None else None))
        self._editor_footer_labels = [(b_word, b_word.text(), 'Word'),
                                      (self.b_reportlab_dokument,
                                       self.b_reportlab_dokument.text(), 'Dokumenteditor'),
                                      (self.btn_import, self.btn_import.text(), 'Import')]
        from ui.document_editor_layout import fit_editor_preview
        fit_editor_preview(self)
        self._perf_phase("PDF Widgets ohne Rendering")

