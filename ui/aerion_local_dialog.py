"""Native lokale Kontakt- und Textvorlagenverwaltung."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QSplitter,QListWidget,
    QLineEdit,QPlainTextEdit,QDialogButtonBox,QPushButton,QMessageBox,QTabWidget,QTreeWidget,QTreeWidgetItem,QHeaderView)
from services import aerion_local as local
from services import aerion_mail as mail
from ui.sizing import fit_to_screen
from ui.aerion_composer import icon_button

class LocalRecordsDialog(QDialog):
    def __init__(self,parent,scope,kind):
        super().__init__(parent)
        self.kind=kind;self.rows=[dict(r) for r in local.records(scope,kind)];self.index=-1
        self.setWindowTitle("Adressbuch" if kind=="contacts" else "Textvorlagen")
        fit_to_screen(self,720,450,min_w=500,min_h=320)
        outer=QVBoxLayout(self);split=QSplitter(Qt.Horizontal)
        if kind=="contacts":
            tabs=QTabWidget();tabs.addTab(split,"Lokale Kontakte");outer.addWidget(tabs,1)
            remote=QTreeWidget();remote.setHeaderLabels(["Name","E-Mail","Notiz"]);remote.header().setSectionResizeMode(0,QHeaderView.Stretch)
            for r in local.get(scope,"dav_data","contacts") or []:remote.addTopLevelItem(QTreeWidgetItem([r["name"],r["detail"],r["body"]]))
            tabs.addTab(remote,"CardDAV (lesend)")
        else:outer.addWidget(split,1)
        from PySide6.QtWidgets import QWidget
        left=QWidget();ll=QVBoxLayout(left);ll.setContentsMargins(0,0,0,0)
        self.list=QListWidget();ll.addWidget(self.list,1)
        row=QHBoxLayout();row.addWidget(icon_button("plus","Neu",self,self._new));row.addWidget(icon_button("trash","Entfernen",self,self._remove));row.addStretch();ll.addLayout(row)
        split.addWidget(left)
        right=QWidget();form=QFormLayout(right)
        self.name=QLineEdit();self.name.setMaxLength(200);self.detail=QLineEdit();self.detail.setMaxLength(320 if kind=="contacts" else 998)
        self.body=QPlainTextEdit();form.addRow("Name:",self.name);form.addRow("E-Mail:" if kind=="contacts" else "Betreff:",self.detail);form.addRow("Notiz:" if kind=="contacts" else "Text:",self.body)
        split.addWidget(right);split.setSizes([200,500])
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);outer.addWidget(buttons)
        self.list.currentRowChanged.connect(self._select);self._reload(0 if self.rows else -1)
    def _store(self):
        if self.index>=0:
            self.rows[self.index]=dict(name=self.name.text().strip(),detail=self.detail.text().strip(),body=self.body.toPlainText()[:20000])
    def _reload(self,i):
        self.list.blockSignals(True);self.list.clear()
        for r in self.rows:self.list.addItem(r.get("name") or "(Neu)")
        self.list.setCurrentRow(i);self.list.blockSignals(False);self.index=-1;self._select(i)
    def _select(self,i):
        prev=self.index;self._store()
        if prev>=0 and prev<len(self.rows):self.list.item(prev).setText(self.rows[prev].get("name") or "(Neu)")
        self.index=i;r=self.rows[i] if 0<=i<len(self.rows) else {}
        self.name.setText(r.get("name",""));self.detail.setText(r.get("detail",""));self.body.setPlainText(r.get("body",""))
        for w in (self.name,self.detail,self.body):w.setEnabled(i>=0)
    def _new(self):
        self._store();self.rows.append(dict(name="",detail="",body=""));self._reload(len(self.rows)-1);self.name.setFocus()
    def _remove(self):
        if self.index<0:return
        self.rows.pop(self.index);self._reload(min(self.index,len(self.rows)-1))
    def accept(self):
        self._store()
        if any(not r["name"] or (self.kind=="contacts" and not mail.valid_address(r["detail"])) for r in self.rows):
            QMessageBox.warning(self,"Eingaben prüfen","Bitte Namen und gültige E-Mail-Adressen bzw. Vorlagennamen angeben.");return
        super().accept()
