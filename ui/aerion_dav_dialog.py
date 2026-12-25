"""Native DAV-Verbindung und Kalenderübersicht (bewusst lesender Abruf)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QLineEdit,QLabel,QDialogButtonBox,QPushButton,QTreeWidget,QTreeWidgetItem,QHeaderView,QPlainTextEdit,QFileDialog,QMessageBox,QCheckBox
from ui.sizing import fit_to_screen
from services import aerion_mail as mail
from services import aerion_local as local
from services import aerion_dav as dav

class DavSettings(QDialog):
    def __init__(self,parent,ctx,kind):
        super().__init__(parent);self.setWindowTitle("CardDAV-Adressbuch" if kind=="contacts" else "CalDAV-Kalender")
        current=local.get(ctx,"dav_config",kind) or {}
        form=QFormLayout(self);self.url=QLineEdit(current.get("url",""));self.user=QLineEdit(current.get("user",""))
        self.password=QLineEdit();self.password.setEchoMode(QLineEdit.Password);self.password.setPlaceholderText("Leer: gespeichertes Passwort behalten")
        form.addRow("HTTPS-Collection-URL:",self.url);form.addRow("Benutzer:",self.user);form.addRow("Passwort / App-Passwort:",self.password)
        self.remember=QCheckBox("Verbindung verschlüsselt speichern");self.remember.setChecked(bool(current));form.addRow(self.remember)
        self._existing=current
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.button(QDialogButtonBox.Ok).setText("Abrufen");buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);form.addRow(buttons)
        fit_to_screen(self,600,300,min_w=480,min_h=250)
    def values(self):
        url=self.url.text().strip();user=self.user.text().strip()
        same=url==self._existing.get("url") and user==self._existing.get("user")
        return {"url":url,"user":user,"password":self.password.text() or (self._existing.get("password","") if same else "")}

class CalendarDialog(QDialog):
    def __init__(self,parent,ctx):
        super().__init__(parent);self.ctx=ctx;self.app=parent.app;self.setWindowTitle("Kalender");fit_to_screen(self,850,560,min_w=580,min_h=380)
        self.rows=list(local.get(ctx,"dav_data","calendar") or [])+list(local.get(ctx,"calendar_local","events") or [])
        outer=QVBoxLayout(self);row=QHBoxLayout();self.add=QPushButton("ICS-Datei importieren");self.add.clicked.connect(self._import);row.addWidget(self.add);row.addStretch();outer.addLayout(row)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(["Beginn","Ende","Termin","Ort"]);self.tree.header().setSectionResizeMode(2,QHeaderView.Stretch);outer.addWidget(self.tree,1)
        self.preview=QPlainTextEdit();self.preview.setReadOnly(True);outer.addWidget(self.preview,1)
        self.tree.currentItemChanged.connect(lambda item,*_:self.preview.setPlainText(item.data(0,Qt.UserRole).get("body","") if item else ""))
        close=QDialogButtonBox(QDialogButtonBox.Close);close.rejected.connect(self.reject);outer.addWidget(close);self._reload()
    def _reload(self):
        self.tree.clear()
        for r in sorted(self.rows,key=lambda x:x["start"]):
            item=QTreeWidgetItem([r["start"],r["end"],r["name"]+(" (Serie)" if r.get("recurring") else ""),r["location"]]);item.setData(0,Qt.UserRole,r);self.tree.addTopLevelItem(item)
    def _import(self):
        from pathlib import Path
        path,_=QFileDialog.getOpenFileName(self,"Kalenderdatei öffnen","","iCalendar (*.ics)")
        if not path:return
        try:mail.guard(self.app,self.ctx,"akt_mail_lesen")
        except mail.MailError:return
        try:
            p=Path(path)
            if p.stat().st_size>dav.MAX:raise ValueError()
            rows=dav.events([p.read_text(encoding="utf-8-sig")])
            if not rows:raise ValueError()
            if QMessageBox.question(self,"Termine lokal übernehmen",f"{len(rows)} Termin(e) lokal speichern? Keine Einladung oder Rückmeldung wird verschickt.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            mail.guard(self.app,self.ctx,"akt_mail_lesen")
            old=local.get(self.ctx,"calendar_local","events") or []
            unique={(r["start"],r["name"],r["location"]):r for r in old+rows}
            local.put(self.ctx,"calendar_local","events",list(unique.values()));self.rows=list(local.get(self.ctx,"dav_data","calendar") or [])+list(unique.values());self._reload()
        except Exception:QMessageBox.warning(self,"Kalender","Die Kalenderdatei konnte nicht übernommen werden.")
