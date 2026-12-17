from pathlib import Path
import hashlib
import shutil
import tempfile
from PySide6.QtCore import QThread, Signal, QTimer, QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QCheckBox,QPlainTextEdit,QFileDialog,QMessageBox,QDialog,QFormLayout,QProgressBar)
from core import github_updates as gh
from core import local_updates as local
from core.secrets_store import get_secret,set_secret

class Job(QThread):
    progress=Signal(str,int,int,str)
    result=Signal(object)
    error=Signal(str)
    def __init__(self, fn, parent):
        super().__init__(parent); self.fn=fn
    def run(self):
        try: self.result.emit(self.fn(self.progress.emit))
        except Exception as e: self.error.emit(str(e) if isinstance(e,(ValueError,RuntimeError,KeyError)) else type(e).__name__)

class UpdatePanel(QWidget):
    def __init__(self, app):
        super().__init__(app); self.app=app; self.release=None; self.job=None
        self.prefs=QSettings('FelxiSuite','Updates'); layout=QVBoxLayout(self); layout.setSpacing(12)
        title=QLabel('Softwareupdates'); title.setStyleSheet('font-size: 20px; font-weight: 600;'); layout.addWidget(title)
        layout.addWidget(QLabel('Installierte Version: '+gh.VERSION))
        self.status=QLabel('Bereit'); self.status.setWordWrap(True); layout.addWidget(self.status)
        row=QHBoxLayout(); layout.addLayout(row)
        self.button(row,'Nach Updates suchen',self.check)
        self.local_button=self.button(row,'Lokales Update installieren',self.install_local); self.local_button.hide(); self.local_patch=None; self.offered=None
        self.fetch_button=self.button(row,'Update installieren',self.fetch); self.fetch_button.setEnabled(False); row.addStretch()
        self.notes=QPlainTextEdit(); self.notes.setReadOnly(True); self.notes.setMaximumHeight(140); self.notes.hide(); layout.addWidget(self.notes)
        self.auto=QCheckBox('Automatisch nach Updates suchen'); self.auto.setChecked(self.prefs.value('auto',True,type=bool)); layout.addWidget(self.auto)
        self.beta=QCheckBox('Beta-Versionen berücksichtigen'); self.beta.setChecked(self.prefs.value('beta',False,type=bool)); layout.addWidget(self.beta)
        self.auto.toggled.connect(lambda v:self.prefs.setValue('auto',v)); self.beta.toggled.connect(lambda v:self.prefs.setValue('beta',v))
        row=QHBoxLayout(); layout.addLayout(row)
        self.button(row,'GitHub-Releases öffnen',lambda:QDesktopServices.openUrl(QUrl('https://github.com/'+gh.REPO+'/releases')))
        self.button(row,'Privaten Lesezugriff einrichten',self.read_settings)
        if self.can_publish(): self.button(row,'Releaseverwaltung …',self.release_dialog)
        row.addStretch(); layout.addStretch()
        self.timer=QTimer(self); self.timer.timeout.connect(self.background); self.timer.start(3600000); QTimer.singleShot(5000,self.background)
        self.local_timer=QTimer(self); self.local_timer.timeout.connect(self.scan_local); self.local_timer.start(15000); QTimer.singleShot(3000,self.scan_local)
    def scan_local(self):
        if not self.can_install(): return
        self.local_patch=local.discover(); self.local_button.setVisible(bool(self.local_patch))
        if self.local_patch:
            m,path=self.local_patch
            if self.offered!=str(path):
                self.offered=str(path)
                self.install_local()
    def install_local(self):
        if not self.can_install() or not self.local_patch: return
        self.install(self.local_patch[1])
    def install(self,path):
        if not self.can_install():
            QMessageBox.warning(self, "Softwareupdate", "Berechtigung zur Installation fehlt.")
            return
        try:
            manifest=local.inspect(path)
            if QMessageBox.question(self, "Patch Notes", str(manifest.get("notes") or "Keine Patch Notes vorhanden.")+"\n\nInstallation starten?") != QMessageBox.StandardButton.Yes: return
            work=local.prepare(path, erwartet=manifest)
        except Exception as e: QMessageBox.warning(self,'Update',str(e)); return
        if self.app.close():
            local.launch(work)
        else:
            shutil.rmtree(work)

    def can_publish(self):
        session=getattr(self.app,'session',None)
        return bool(session and session.darf('akt_github_release'))
    def can_install(self):
        session = getattr(self.app, "session", None)
        return bool(session and session.darf("akt_update_installieren"))
    def write_key(self):
        if not self.can_publish(): raise PermissionError('Release-Berechtigung fehlt')
        session=self.app.session
        return 'github_write_'+hashlib.sha256((session.quelle+':'+session.login.casefold()).encode()).hexdigest()
    def button(self,l,t,f):
        b=QPushButton(t); b.clicked.connect(f); l.addWidget(b); return b
    def token_dialog(self,key,title):
        d=QDialog(self); d.setWindowTitle(title); l=QVBoxLayout(d)
        l.addWidget(QLabel('Token im lokalen System-Schlüsselbund speichern.'))
        field=QLineEdit(); field.setEchoMode(QLineEdit.EchoMode.Password); field.setPlaceholderText('Neuer GitHub-Token'); l.addWidget(field)
        def save():
            try:
                if key.startswith('github_write_') and key!=self.write_key(): raise PermissionError('Keine Berechtigung')
                if not field.text().strip(): raise ValueError('Token eingeben')
                set_secret(key,field.text().strip()); d.accept()
            except Exception as e: QMessageBox.warning(d,'Token',str(e))
        self.button(l,'Speichern',save); d.exec()
    def read_settings(self): self.token_dialog('github_read_token','Optionaler GitHub-Lesezugriff')
    def run(self,fn,done,visible=False):
        if self.job and self.job.isRunning(): return
        self.status.setText('GitHub-Vorgang läuft …'); self.job=Job(fn,self)
        if visible:
            dialog=QDialog(self); dialog.setWindowTitle('FelxiSuite – Fortschritt'); dialog.resize(520,260)
            dialog.setWindowFlag(__import__('PySide6.QtCore',fromlist=['Qt']).Qt.WindowType.WindowCloseButtonHint,False)
            layout=QVBoxLayout(dialog); label=QLabel('Wird vorbereitet …'); layout.addWidget(label)
            bar=QProgressBar(); bar.setRange(0,0); layout.addWidget(bar)
            detail=QLabel(); detail.setWordWrap(True); layout.addWidget(detail)
            log=QPlainTextEdit(); log.setReadOnly(True); log.hide(); layout.addWidget(log)
            toggle=QCheckBox('Technisches Protokoll'); toggle.toggled.connect(log.setVisible); layout.addWidget(toggle)
            def update(stage,current,total,name):
                label.setText(stage); bar.setRange(0,total if total>0 else 0); bar.setValue(current); detail.setText(f'{current} / {total} · {name}' if total else name); log.appendPlainText(stage+' · '+detail.text())
            self.job.progress.connect(update); self.job.result.connect(lambda _:dialog.accept()); self.job.error.connect(lambda e:(dialog.accept(),QMessageBox.warning(self,'Vorgang fehlgeschlagen',e))); dialog.show()
        self.job.result.connect(done); self.job.error.connect(self.status.setText); self.job.start()
    def background(self):
        if self.auto.isChecked(): self.check()
    def check(self):
        token=get_secret('github_read_token'); beta=self.beta.isChecked(); self.run(lambda progress:gh.latest(token,beta),self.found)
    def found(self,r):
        self.release=r; self.fetch_button.setEnabled(bool(r) and self.can_install()); self.status.setText('Update verfügbar: '+r['tag_name'] if r else 'Keine neuere Version gefunden'); self.notes.setPlainText((r.get('body') or '') if r else ''); self.notes.setVisible(bool(r))
        if r: self.app.statusBar().showMessage('FelxiSuite-Update verfügbar: '+r['tag_name'],15000)
    def fetch(self):
        if not self.release or not self.can_install(): return
        path=Path(tempfile.mkdtemp(prefix='felxi-download-'))/'update.zip'
        token=get_secret('github_read_token'); r=self.release
        self.run(lambda progress:gh.download(token,r,path,progress),lambda _:self.install(path),True)
    def release_dialog(self):
        if not self.can_publish(): return
        d=QDialog(self); d.setWindowTitle('Releaseverwaltung'); d.resize(520,320); l=QVBoxLayout(d)
        l.addWidget(QLabel('GitHub · '+gh.REPO+' · '+self.app.session.login))
        self.button(l,'Persönlichen Schreibtoken einrichten',lambda:self.token_dialog(self.write_key(),'Persönlicher Schreibtoken'))
        form=QFormLayout(); l.addLayout(form); tag=QLineEdit(gh.VERSION); form.addRow('Version',tag)
        key_path = None
        key_row = QHBoxLayout()
        key_status = QLabel('Hinterlegter Schlüssel oder Umgebung')
        key_row.addWidget(key_status, 1)
        key_password = QLineEdit()
        key_password.setEchoMode(QLineEdit.EchoMode.Password)
        key_password.setPlaceholderText('Nur für verschlüsselte PEM-Dateien')
        key_password.setEnabled(False)

        def select_signing_key():
            nonlocal key_path
            selected, _ = QFileDialog.getOpenFileName(d, 'Privaten Ed25519-Signierschlüssel auswählen',
                                                      '', 'PEM-Schlüssel (*.pem);;Alle Dateien (*)')
            if selected:
                key_path = Path(selected)
                key_status.setText(key_path.name)
                key_password.clear()
                key_password.setEnabled(True)

        self.button(key_row, 'PEM auswählen …', select_signing_key)
        form.addRow('Release-Signierschlüssel', key_row)
        form.addRow('Schlüsselpasswort', key_password)
        notes=QPlainTextEdit(); notes.setPlaceholderText('Änderungsprotokoll'); notes.setPlainText(gh.pending_notes()); l.addWidget(notes)
        draft=QCheckBox('Nur als Entwurf speichern'); l.addWidget(draft)
        def submit():
            try:
                token=get_secret(self.write_key()); v=tag.text().strip(); gh.version(v)
                if not token: raise ValueError('Bitte persönlichen Schreibtoken einrichten.')
                if self.job and self.job.isRunning(): raise ValueError('Ein GitHub-Vorgang läuft bereits.')
                from core.update_signatur import signierschluessel_laden
                signing_key = signierschluessel_laden(key_path, passwort=key_password.text() or None)
            except Exception as e: QMessageBox.warning(d,'Release',str(e)); return
            is_draft=draft.isChecked(); text=notes.toPlainText()
            if QMessageBox.question(d,'Release bestätigen',f'{v} '+('als Entwurf speichern?' if is_draft else 'öffentlich veröffentlichen? Bei privatem Repository bleibt der Zugriff beschränkt.'))!=QMessageBox.StandardButton.Yes: return
            key_password.clear()
            d.accept()
            def work(progress):
                with tempfile.TemporaryDirectory() as tmp:
                    return gh.publish(token, v, text, Path(tmp)/'release.zip', is_draft, progress,
                                      signierschluessel=signing_key)
            def done(r):
                if not r['draft']: gh.mark_notes_published()
                self.status.setText(('Entwurf gespeichert: ' if r['draft'] else 'Release veröffentlicht: ')+r['tag_name'])
                if QMessageBox.question(self,'GitHub','Release auf GitHub öffnen?')==QMessageBox.StandardButton.Yes: QDesktopServices.openUrl(QUrl(r['html_url']))
            self.run(work,done,True)
        self.button(l,'Release hochladen',submit); d.exec()
