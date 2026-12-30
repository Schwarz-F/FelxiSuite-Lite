"""Explicit customer creation and revision-bound editing in the native recipient group."""
from PySide6.QtCore import QSignalBlocker,QSize
from PySide6.QtWidgets import QFormLayout,QHBoxLayout,QLineEdit,QPushButton,QWidget,QLabel
from services import server_customer_creation as api


class ServerDocumentRecipient:
    def __init__(self,dialog,context,form):
        from ui.shell import svg_icon
        self.dialog=dialog;self.context=context;self.closed=False;self.pending=None;self.busy=False;self.existing=None;self.edit_key=None;self.loading=False
        self.client=dialog.app.client;self.session=context.session
        row=QHBoxLayout();row.setContentsMargins(0,0,0,0);row.addWidget(dialog.customer,1)
        self.new=QPushButton("Neuer Kunde")
        self.new.setProperty("class","secondary");self.new.setAutoDefault(False)
        self.new.setIcon(svg_icon('<path d="M12 5v14M5 12h14"/>',"#6fbf92",16))
        self.new.clicked.connect(self.open)
        row.addWidget(self.new)
        self.edit_button=QPushButton()
        self.edit_button.setFixedSize(32,30);self.edit_button.setIconSize(QSize(16,16))
        self.edit_button.setToolTip("Kundendaten bearbeiten");self.edit_button.setAccessibleName("Kundendaten bearbeiten")
        self.edit_button.setProperty("class","secondary");self.edit_button.setAutoDefault(False)
        self.edit_button.setIcon(svg_icon('<path d="M4 20h4l12-12-4-4L4 16v4m9-13 4 4"/>',"#6fbf92",16))
        self.edit_button.clicked.connect(self.open_existing);row.addWidget(self.edit_button)
        form.addRow("Kunde",row)
        self.widget=QWidget(dialog);fields=QFormLayout(self.widget);fields.setContentsMargins(0,0,0,0)
        self.fields={}
        for key,label in (("name","Name"),("name2","Namenszusatz"),("strasse","Straße, Hausnummer"),("adresszusatz","Adresszusatz"),
                          ("plz","Postleitzahl"),("ort","Ort"),("land","Land"),("email","E-Mail"),("telefon","Telefon")):
            edit=QLineEdit();edit.setMaxLength(500);self.fields[key]=edit
            if key=="name":
                name_row=QHBoxLayout();name_row.addWidget(edit,1)
                self.save_button=QPushButton();self.save_button.setProperty("class","secondary")
                self.save_button.setAutoDefault(False);self.save_button.setFixedSize(32,30);self.save_button.setIconSize(QSize(16,16))
                self.save_button.setIcon(svg_icon('<circle cx="9" cy="8" r="3"/><path d="M3 19v-2a4 4 0 0 1 4-4h4m3 4 2 2 5-5"/>',"#6fbf92",16))
                self.save_button.setToolTip("Kundendaten speichern");self.save_button.setAccessibleName("Kundendaten speichern")
                self.save_button.clicked.connect(self.save);name_row.addWidget(self.save_button)
                fields.addRow(label+":",name_row)
            else:fields.addRow(label+":",edit)
        dialog.b_kundendaten_speichern=self.save_button
        dialog.e_kundennr=QLineEdit();dialog.e_kundennr.setReadOnly(True)
        dialog.e_kundennr.setPlaceholderText("Wird automatisch vergeben")
        fields.addRow("Kundennr:",dialog.e_kundennr)
        self.info=QLabel();self.info.setWordWrap(True);fields.addRow(self.info)
        self.cancel=QPushButton("Zurück zur Kundenauswahl")
        self.cancel.setAutoDefault(False);self.cancel.clicked.connect(self.cancel_entry);fields.addRow("",self.cancel)
        form.addRow(self.widget);self.widget.hide()
        self.new.setEnabled(api.allowed(self.client,self.session))
        dialog.customer.currentIndexChanged.connect(self._selection)
        self._selection()
        dialog.finished.connect(self.clear)

    def valid(self):
        return (not self.closed and self.context is getattr(self.dialog,"_server_draft_context",None)
                and self.context.valid_host(self.dialog.app) and api.allowed(self.client,self.session))

    def _selection(self,*_):
        key=self.dialog.customer.currentData()
        self.edit_button.setEnabled(self.valid() and not self.busy and not self.widget.isVisible() and key in self.context.customers)

    def _begin_entry(self):
        self.dialog.customer.setEnabled(False);self.new.setEnabled(False);self.edit_button.setEnabled(False)
        self.widget.show()
        if hasattr(self.dialog,"btn_ok"):self.dialog.btn_ok.setEnabled(False)
        self.controls()

    def open_existing(self):
        if not self.valid() or self.busy or self.pending or self.widget.isVisible():return False
        key=self.dialog.customer.currentData()
        if key not in self.context.customers:return False
        self.edit_key=key;self.busy=True;self.loading=True
        label=self.context.customers[key];self.dialog.e_kundennr.setText(label[0])
        self._begin_entry();self.info.setText("Kundendaten werden geladen.")
        def received(record):
            if not self.valid():return
            self.busy=False;self.loading=False;self.existing=record
            for field,value in self.fields.items():value.setText(record["data"].get(field,""))
            self.info.clear();self.controls();self.fields["name"].setFocus()
        def failed(err):
            if not self.valid():return
            self.busy=False;self.loading=False;self.existing=None
            self.cancel_entry();self.dialog.error.setText(str(err));self.dialog.error.show()
        client,session=self.client,self.session
        self.dialog.app._submit(lambda:api.load_existing(client,session,key,label),received,on_error=failed,foreground=False)
        return True

    def open(self):
        if not self.valid() or self.busy or self.pending or self.widget.isVisible():return False
        self.existing=None;self.edit_key=None;self.dialog.customer.setCurrentIndex(0)
        self._begin_entry();self.fields["name"].setFocus()
        self.info.setText("")
        return True

    def cancel_entry(self):
        if self.busy or self.pending:return False
        for field in self.fields.values():field.clear()
        self.dialog.e_kundennr.clear();self.info.clear();self.widget.hide()
        self.existing=None;self.edit_key=None
        self.dialog.customer.setEnabled(True);self.new.setEnabled(self.valid())
        if hasattr(self.dialog,"btn_ok"):self.dialog.btn_ok.setEnabled(True)
        self._selection();self.controls()
        return True

    def controls(self):
        for widget in self.fields.values():widget.setEnabled(not self.busy and self.pending is None)
        self.save_button.setEnabled(self.valid() and not self.busy)
        self.cancel.setEnabled(not self.busy and self.pending is None)

    def save(self):
        if not self.valid() or self.busy or not self.widget.isVisible():return False
        if self.pending is None:
            try:
                values={key:field.text() for key,field in self.fields.items()}
                self.pending=api.edit_command(self.existing,values) if self.edit_key else api.command(values)
            except (ValueError,api.ServerError) as exc:self.info.setText(str(exc));return False
        command=self.pending;old_key=self.edit_key;self.busy=True;self.info.setText("Kundendaten werden zentral gespeichert.");self.controls()
        owner=self.dialog.app
        def received(record):
            if not self.valid():return
            try:key,label=self.context.accept_edited_customer(record,old_key) if old_key is not None else self.context.accept_created_customer(record,command["id"])
            except (ValueError,PermissionError) as exc:
                self.busy=False;self.info.setText(str(exc));self.controls();return
            self.pending=None;self.busy=False;self.existing=None;self.edit_key=None
            if old_key is not None:
                for i in range(self.dialog.customer.count()):
                    if self.dialog.customer.itemData(i)==old_key:
                        self.dialog.customer.removeItem(i);break
            self.dialog.customer.addItem(f"{label[0]} · {label[1]}",key)
            self.dialog.customer.setCurrentIndex(self.dialog.customer.count()-1)
            self.dialog.customer.setEnabled(True);self.new.setEnabled(True)
            self.widget.hide()
            for field in self.fields.values():field.clear();field.setEnabled(True)
            self.dialog.e_kundennr.setText(label[0])
            self.dialog.btn_ok.setEnabled(True);self._selection();self.controls()
            # The normal customer tab re-entry reloads central rows.
            if hasattr(owner,"_pending_refresh"):owner._pending_refresh.add("customers")
        def failed(err):
            if not self.valid():return
            self.busy=False
            if getattr(err,"status",None) in (400,401,403,404,409,412,422):
                self.pending=None;self.info.setText(str(err))
                if old_key is not None and getattr(err,"status",None) in (404,409,412):
                    self.info.setText("Kundenstand geändert. Bitte Dokumenteditor erneut öffnen.")
            else:self.info.setText("Übertragung unbestätigt – dieselbe Aktion erneut ausführen.")
            self.controls()
        client,session=self.client,self.session
        owner._submit(lambda:api.edit(client,session,command) if old_key is not None else api.create(client,session,command),received,on_error=failed,foreground=False)
        return True

    def clear(self,*_):
        self.closed=True;self.pending=None;self.busy=False;self.existing=None;self.edit_key=None;self.loading=False
        self.context=None;self.client=None;self.session=None
        for field in self.fields.values():
            with QSignalBlocker(field):field.clear()
        self.dialog.e_kundennr.clear();self.info.clear();self.widget.hide()
