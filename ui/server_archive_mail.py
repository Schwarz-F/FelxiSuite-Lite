"""Native private archive-mail composer with explicit server-delivery confirmation."""
from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import QComboBox,QDialog,QDialogButtonBox,QFormLayout,QLabel,QLineEdit,QPlainTextEdit,QVBoxLayout,QMessageBox,QTableWidget,QTableWidgetItem,QHeaderView
from ui.sizing import app_icon,fit_to_screen


class ServerArchiveMailDialog(QDialog):
    save_requested=Signal(object)
    send_requested=Signal()

    def __init__(self,parent,view):
        super().__init__(parent)
        self.setWindowTitle("E-Mail-Entwurf · "+view["archive_number"])
        self.setWindowIcon(app_icon())
        self.resize(680,480)
        self._saving=False;self._view=view;self._uncertain=False
        layout=QVBoxLayout(self)
        form=QFormLayout();layout.addLayout(form)
        self.recipient=QLineEdit(view["data"]["recipient"]);self.recipient.setMaxLength(320)
        self.subject=QLineEdit(view["data"]["subject"]);self.subject.setMaxLength(240)
        self.sender=QComboBox()
        self.sender.addItem("Kein Absender festgelegt",None)
        for option in view.get("sender_options",[]):
            status={"not_connected":"nicht verbunden","configured":"SMTP konfiguriert","authenticated":"SMTP-Anmeldung bestätigt"}.get(option.get("authorization"),"nicht verbunden")
            self.sender.addItem(f'{option["label"]} <{option["address"]}> · {status}',{"id":option["id"],"revision":option["revision"]})
        if view.get("sender"):
            index=self.sender.findData(view["sender"])
            if index<0:
                self.sender.addItem("Bisherige Absenderrevision nicht mehr verfügbar",{"stale":True})
                index=self.sender.count()-1
            self.sender.setCurrentIndex(index)
        form.addRow("Von",self.sender)
        form.addRow("An",self.recipient);form.addRow("Betreff",self.subject)
        self.attachment=QLabel(view["archive_number"]+".pdf · Archivfassung")
        self.attachment.setTextFormat(Qt.PlainText);form.addRow("Anlage",self.attachment)
        self.body=QPlainTextEdit(view["data"]["body"]);layout.addWidget(self.body,1)
        self.history=QTableWidget(0,4)
        self.history.setHorizontalHeaderLabels(["Zeitpunkt","Empfänger","Betreff","Status"])
        self.history.verticalHeader().hide();self.history.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.history.setMaximumHeight(150)
        if "delivery" in view:layout.addWidget(self.history)
        else:self.history.hide()
        self.note=QLabel("Persönlicher Serverentwurf · Keine Nachricht wird automatisch versendet.")
        self.note.setWordWrap(True);self.note.setTextFormat(Qt.PlainText);layout.addWidget(self.note)
        self.buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        self.save_button=self.buttons.button(QDialogButtonBox.Save);self.save_button.setText("Entwurf speichern")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self._save);self.buttons.rejected.connect(self.reject)
        self.send_button=self.buttons.addButton("Senden",QDialogButtonBox.ActionRole)
        self.send_button.clicked.connect(self._send)
        self.send_button.setVisible("delivery" in view)
        layout.addWidget(self.buttons)
        self.sender.currentIndexChanged.connect(self._controls);self.recipient.textChanged.connect(self._controls)
        self.subject.textChanged.connect(self._controls);self.body.textChanged.connect(self._controls)
        self._show_history();self._controls()
        fit_to_screen(self,680,480)

    def values(self):
        return {"recipient":self.recipient.text().strip(),"subject":self.subject.text(),"body":self.body.toPlainText()}

    def _show_history(self):
        history=self._view.get("delivery",{}).get("attempts",[])
        labels={"accepted":"SMTP angenommen","not_sent":"Nicht gesendet","unknown":"Unbekannt · nicht erneut senden"}
        self.history.setRowCount(len(history))
        for i,row in enumerate(history):
            for j,text in enumerate((row["created_at"],row["recipient"],row["subject"],labels[row["state"]])):
                self.history.setItem(i,j,QTableWidgetItem(text))
        blocked=self._view.get("delivery",{}).get("blocked")
        if blocked:self.note.setText("Für diesen Beleg wurde bereits eine Mail angenommen." if blocked=="accepted" else "Versandstatus unbekannt. Kein weiterer Versand möglich.")

    def _controls(self,*args):
        blocked=bool(self._view.get("delivery",{}).get("blocked")) or self._uncertain
        editable=not self._saving and not blocked
        for widget in (self.sender,self.recipient,self.subject,self.body,self.save_button):widget.setEnabled(editable)
        self.send_button.setEnabled(editable and self._view.get("send_enabled",False) and self.values()==self._view["data"] and self.sender.currentData()==self._view.get("sender"))

    def _send(self):
        if not self.send_button.isEnabled():return
        sender=next((r for r in self._view["sender_options"] if self._view["sender"]=={"id":r["id"],"revision":r["revision"]}),None)
        if sender is None:return
        text=("Archivierte Bestellbestätigung jetzt versenden?\n\nVon: "+sender["address"]+
              "\nAn: "+self._view["data"]["recipient"]+"\nBetreff: "+self._view["data"]["subject"]+
              "\nAnlage: "+self._view["archive_number"]+".pdf")
        confirm=QMessageBox(self);confirm.setWindowTitle("E-Mail verbindlich versenden")
        confirm.setTextFormat(Qt.PlainText);confirm.setText(text)
        confirm.setStandardButtons(QMessageBox.Yes|QMessageBox.No);confirm.setDefaultButton(QMessageBox.No)
        if confirm.exec()!=QMessageBox.Yes:return
        if not self.send_button.isEnabled():return
        self.set_saving(True);self.note.setText("Versand wird einmalig ausgeführt …");self.send_requested.emit()

    def saved(self,view):
        self._view=view;self.set_saving(False);self._show_history()
        if not view.get("delivery",{}).get("blocked"):self.note.setText("Entwurf gespeichert. Senden ist nur mit bestätigter SMTP-Anmeldung möglich.")
        self._controls()

    def sent(self,result):
        self.set_saving(False)
        self._uncertain=result["state"]!="not_sent"
        self.note.setText({"accepted":"SMTP hat die Nachricht angenommen. Keine Zustellbestätigung.",
                           "not_sent":"Nicht gesendet. Absenderanmeldung erneut prüfen.",
                           "unknown":"Versandstatus unbekannt. Nicht erneut senden."}[result["state"]])
        self._view["send_enabled"]=False;self._controls()

    def send_failed(self,message,uncertain):
        self._uncertain=bool(uncertain)
        self._view["send_enabled"]=False
        self.set_saving(False);self.note.setText(message+(" Bitte schließen und Versandhistorie erneut prüfen." if uncertain else ""))
        self._controls()

    def _save(self):
        if self._saving or not self.save_button.isEnabled():return
        value=self.values()
        if len(value["body"])>20000:
            self.note.setText("Der Nachrichtentext ist zu lang (maximal 20.000 Zeichen).");return
        sender=self.sender.currentData()
        if sender=={"stale":True}:
            self.note.setText("Bitte einen aktuellen Absender oder keinen Absender auswählen.");return
        self.set_saving(True);self.save_requested.emit({"data":value,"sender":sender})

    def set_saving(self,saving):
        self._saving=saving
        for widget in (self.sender,self.recipient,self.subject,self.body,self.buttons):widget.setEnabled(not saving)
        if saving:self.note.setText("Entwurf wird zentral gespeichert …")
        self._controls()

    def fail(self,message):
        self.set_saving(False);self.note.setText(message)

    def reject(self):
        if not self._saving:super().reject()

    def force_close(self):
        self._saving=False
        self.sender.clear();self.recipient.clear();self.subject.clear();self.body.clear();self.attachment.clear();self.note.clear();self.history.setRowCount(0)
        super().reject()
