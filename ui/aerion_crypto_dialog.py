"""Native kontobezogene Schlüssel- und Zertifikatsverwaltung."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QComboBox,QTreeWidget,QTreeWidgetItem,QHeaderView,QPushButton,QDialogButtonBox,QFileDialog,QInputDialog,QLineEdit,QMessageBox,QLabel
from ui.sizing import fit_to_screen
from services import aerion_mail as mail
from services import aerion_crypto as crypto

class CryptoKeysDialog(QDialog):
    def __init__(self,parent,ctx,account,scope_access=None):
        super().__init__(parent);self.ctx=ctx;self.account=account;self.app=parent.app;self._scope_access=scope_access
        self.setWindowTitle("Mail-Schlüssel und Zertifikate");fit_to_screen(self,780,480,min_w=570,min_h=350)
        outer=QVBoxLayout(self);outer.addWidget(QLabel(account["address"]))
        row=QHBoxLayout();self.mode=QComboBox();self.mode.addItem("OpenPGP","pgp");self.mode.addItem("S/MIME","smime");self.mode.currentIndexChanged.connect(self._reload);row.addWidget(self.mode)
        for label,slot in (("Eigenen Schlüssel importieren",lambda:self._import(True)),("Öffentlichen Schlüssel importieren",lambda:self._import(False)),("Entfernen",self._remove)):
            b=QPushButton(label);b.clicked.connect(slot);row.addWidget(b)
        outer.addLayout(row)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(["Typ","E-Mail-Adresse","Fingerprint"]);self.tree.header().setSectionResizeMode(2,QHeaderView.Stretch);outer.addWidget(self.tree,1)
        close=QDialogButtonBox(QDialogButtonBox.Close);close.rejected.connect(self.reject);outer.addWidget(close);self._reload()
    def _valid(self):
        try:
            if self._scope_access is not None and self._scope_access():mail.guard_company(self.app,self.ctx,"akt_mail_konten")
            else:mail.guard(self.app,self.ctx,"akt_mail_konten")
            a=mail.get_account(self.ctx,self.account["id"]);return a is not None and a["key"]==self.account["key"]
        except mail.MailError:return False
    def _reload(self,*_):
        if not hasattr(self,"tree"):return
        self.tree.clear()
        try:own,peers=crypto.materials(self.ctx,self.account,self.mode.currentData())
        except mail.MailError:return
        for is_own,r in [(True,own)]+[(False,x) for x in peers]:
            if not r:continue
            item=QTreeWidgetItem(["Eigen" if is_own else "Vertrauenswürdig",r["email"],r["fingerprint"]]);item.setData(0,Qt.UserRole,(is_own,r["email"]));item.setToolTip(2,r["fingerprint"]);self.tree.addTopLevelItem(item)
    def _import(self,own):
        if not self._valid():return
        mode=self.mode.currentData()
        filters="OpenPGP (*.asc *.pgp *.gpg);;Alle Dateien (*)" if mode=="pgp" else ("PKCS#12 (*.p12 *.pfx)" if own else "Zertifikat (*.pem *.cer *.crt *.der);;Alle Dateien (*)")
        filename,_=QFileDialog.getOpenFileName(self,"Schlüsseldatei auswählen","",filters)
        if not filename or not self._valid():return
        email=self.account["address"];password=""
        if own:
            password,ok=QInputDialog.getText(self,"Schlüssel importieren","Dateipasswort (falls erforderlich):",QLineEdit.Password)
            if not ok:return
        else:
            email,ok=QInputDialog.getText(self,"Öffentlichen Schlüssel zuordnen","E-Mail-Adresse des Empfängers:")
            if not ok or not mail.valid_address(email):return
        try:
            p=Path(filename)
            if p.stat().st_size>1024*1024:raise mail.MailError("message_too_large")
            material=crypto.inspect(self.account,mode,p.read_bytes(),own,email,password)
            if not self._valid():return
            text=("Eigenen Schlüssel verschlüsselt lokal speichern? " if own else "Nur bestätigen, wenn dieser Fingerprint unabhängig vom E-Mail-Absender geprüft wurde. Dem öffentlichen Schlüssel vertrauen? ")
            text+="\n\n"+material["email"]+"\n"+material["fingerprint"]
            if QMessageBox.question(self,"Schlüssel bestätigen",text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes or not self._valid():return
            crypto.save_material(self.ctx,self.account,mode,material,own);self._reload()
        except (mail.MailError,OSError) as e:QMessageBox.warning(self,"Schlüssel",str(e))
    def _remove(self):
        item=self.tree.currentItem()
        if not item or not self._valid():return
        own,email=item.data(0,Qt.UserRole)
        if QMessageBox.question(self,"Schlüssel entfernen","Nur die lokale Kopie entfernen? Alte verschlüsselte Nachrichten können ohne privaten Schlüssel unlesbar werden.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes and self._valid():
            crypto.clear_material(self.ctx,self.account,self.mode.currentData(),None if own else email);self._reload()
