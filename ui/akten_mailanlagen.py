"""Ein universeller Zugriff auf Original-Mailanlagen gespeicherter Vorgänge."""
import tempfile
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QTreeWidget,QTreeWidgetItem,QDialogButtonBox,QPushButton,QMessageBox
from services import akten_mailanlagen as dienst, aerion_mail as mail
from services.dokument_anhaenge import _safe_path
from ui.sizing import fit_to_screen

class AktenMailanlagenDialog(QDialog):
    def __init__(self,app,scope,art,ident,parent=None):
        super().__init__(parent or app)
        self.app,self.ctx,self.art,self.ident=app,scope,art,ident
        self.setWindowTitle("Interne Mailanlagen – "+scope.firma)
        lay=QVBoxLayout(self)
        row=QHBoxLayout()
        self.add=QPushButton("E-Mail hinzufügen …");self.add.clicked.connect(self._add)
        self.open=QPushButton("Original öffnen");self.open.clicked.connect(self._open)
        row.addWidget(self.add);row.addWidget(self.open);row.addStretch();lay.addLayout(row)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(["Beschreibung","Datei","Hinzugefügt","Bearbeiter"])
        self.tree.setRootIsDecorated(False);self.tree.itemSelectionChanged.connect(self._buttons)
        self.tree.itemDoubleClicked.connect(lambda *_:self._open());lay.addWidget(self.tree,1)
        close=QDialogButtonBox(QDialogButtonBox.Close);close.rejected.connect(self.reject);lay.addWidget(close)
        self.refresh();fit_to_screen(self,780,490)
        self._privacy_timer=QTimer(self);self._privacy_timer.setInterval(500);self._privacy_timer.timeout.connect(self._privacy_check)
        self.finished.connect(self._stop_privacy)

    def showEvent(self,event):
        super().showEvent(event);self.refresh();self._privacy_timer.start()

    def hideEvent(self,event):
        self._stop_privacy();super().hideEvent(event)

    def _stop_privacy(self,*_):
        self._privacy_timer.stop();self.tree.clear()

    def _privacy_check(self):
        if not self.isVisible():self._stop_privacy();return
        # Kein vollständiges Laden aller Belege auf jedem Timer-Tick.
        # Vor Öffnen, Hinzufügen und Refresh wird das konkrete Ziel erneut geprüft.
        if not dienst.berechtigt(self.app,self.ctx,self.art):self._stop_privacy();self.reject()

    def _active(self):
        return dienst.ziel(self.app,self.ctx,self.art,self.ident) is not None

    def _buttons(self):
        self.open.setEnabled(self._active() and bool(self.tree.selectedItems()))
        self.add.setEnabled(dienst.berechtigt(self.app,self.ctx,self.art,schreiben=True) and self._active())

    def refresh(self):
        self.tree.clear()
        if self._active():
            for e in dienst.anlagen(self.app,self.ctx,self.art,self.ident):
                item=QTreeWidgetItem([str(e.get(k,"")) for k in ("bezeichnung","name","zeit","bearbeiter")])
                item.setData(0,Qt.UserRole,e);self.tree.addTopLevelItem(item)
        self._buttons()

    def _open(self):
        if not self._active() or not self.tree.selectedItems():return
        e=self.tree.selectedItems()[0].data(0,Qt.UserRole)
        if e not in dienst.anlagen(self.app,self.ctx,self.art,self.ident):return
        try:
            from ui.mail_anhaenge import mail_anzeigen
            mail_anzeigen(self,str(_safe_path(e)),active=self._active)
        except (ValueError,OSError) as exc:QMessageBox.warning(self,"Mailanlage",str(exc))

    def _add(self):
        if not dienst.berechtigt(self.app,self.ctx,self.art,schreiben=True) or not self._active():return
        from ui.mail_anhaenge import mail_auswaehlen,vorbereitete_mail,waehle_mailanlage,oeffentlich_grund,oeffentlich_editor
        wahl=mail_auswaehlen(self.app,self.ctx,self)
        if not wahl:return
        if not self._active() or not dienst.berechtigt(self.app,self.ctx,self.art,schreiben=True):return
        try:
            ziel=dienst.ziel(self.app,self.ctx,self.art,self.ident,schreiben=True)
            grund=(oeffentlich_grund(ziel) if self.art=="beleg" else "Vertragsakten unterstützen hier nur interne Mailanlagen.")
            modus=waehle_mailanlage(self,oeffentlich_erlaubt=not grund,grund=grund)
            def active():return self._active() and dienst.berechtigt(self.app,self.ctx,self.art,schreiben=True)
            if not modus or not active():return
            if modus=="oeffentlich":
                if not grund:oeffentlich_editor(self.app,self.ctx,ziel,wahl[0],wahl[1],self,active=active)
                return
            with tempfile.TemporaryDirectory(prefix="sortware-mailakte-") as temp:
                entry=vorbereitete_mail(wahl[0],temp,wahl[1])
                dienst.anhaengen(self.app,self.ctx,self.art,self.ident,entry)
        except (ValueError,RuntimeError,OSError) as exc:QMessageBox.warning(self,"Mailanlage",str(exc));return
        self.refresh()

def oeffnen(app,art,ident,parent=None):
    ctx=mail.scope(app)
    if dienst.ziel(app,ctx,art,ident) is None:return False
    dlg=AktenMailanlagenDialog(app,ctx,art,ident,parent)
    try:dlg.exec()
    finally:dlg.deleteLater()
    return True
