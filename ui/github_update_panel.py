from pathlib import Path
import shutil
import tempfile
from PySide6.QtCore import QThread, Signal, QTimer, QSettings, QUrl, Qt, QByteArray
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QCheckBox,QPlainTextEdit,QFileDialog,QMessageBox,QDialog,QFormLayout,QProgressBar,QDialogButtonBox,QTextBrowser)
from core import github_updates as gh
from core import local_updates as local
from core.secrets_store import get_secret
from core import token_zugriff

class Job(QThread):
    progress=Signal(str,int,int,str)
    result=Signal(object)
    error=Signal(str)
    def __init__(self, fn, parent):
        super().__init__(parent); self.fn=fn
    def run(self):
        try: self.result.emit(self.fn(self.progress.emit))
        except Exception as e: self.error.emit(str(e) if isinstance(e,(ValueError,RuntimeError,KeyError)) else type(e).__name__)

class _UpdateNotes(QTextBrowser):
    """Render signed release text as Markdown without following or loading URLs."""
    def loadResource(self, _type, _name):
        return QByteArray()


class UpdateConfirmationDialog(QDialog):
    """Bound the notes viewport; decision buttons never participate in scrolling."""
    def __init__(self,parent,manifest):
        super().__init__(parent)
        self.setWindowTitle("Softwareupdate")
        self.setObjectName("updateConfirmationDialog")
        outer=QVBoxLayout(self);outer.setContentsMargins(14,14,14,14);outer.setSpacing(10)
        heading=QLabel("FelxiSuite Lite "+str(manifest.get("version") or ""),self)
        heading.setTextFormat(Qt.PlainText);heading.setWordWrap(True)
        heading.setStyleSheet("font-size: 19px; font-weight: 600;")
        outer.addWidget(heading)
        description=QLabel("Verifiziertes Update installieren?",self);description.setWordWrap(True)
        outer.addWidget(description)
        self.notes=_UpdateNotes(self);self.notes.setObjectName("updateReleaseNotes")
        self.notes.setOpenLinks(False);self.notes.setOpenExternalLinks(False)
        self.notes.setLineWrapMode(QTextBrowser.WidgetWidth)
        # Do not let a large release description expand the top-level window.
        self.notes.setMinimumHeight(72)
        self.notes.setMarkdown(str(manifest.get("notes") or "Keine Patch Notes vorhanden."))
        outer.addWidget(self.notes,1)
        cleanup=manifest.get("retired") or {}
        if cleanup:
            hint=QLabel(f"Bis zu {len(cleanup)} bekannte unveränderte Altdateien werden gesichert und entfernt. Datenprofile und bearbeitete Dateien bleiben erhalten.",self)
            hint.setTextFormat(Qt.PlainText);hint.setWordWrap(True);hint.setProperty("uiStatus","secondary")
            outer.addWidget(hint)
        self.buttons=QDialogButtonBox(self)
        self.cancel=self.buttons.addButton("Abbrechen",QDialogButtonBox.RejectRole)
        self.confirm=self.buttons.addButton("Update installieren",QDialogButtonBox.AcceptRole)
        self.cancel.setProperty("class","secondary")
        self.confirm.setObjectName("updateConfirmButton")
        self.cancel.setObjectName("updateCancelButton")
        self.buttons.accepted.connect(self.accept);self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.cancel.setDefault(True);self.cancel.setFocus();self.confirm.setAutoDefault(False)
        from ui.sizing import fit_to_screen
        fit_to_screen(self,680,510,min_w=480,min_h=360)


class UpdatePanel(QWidget):
    def __init__(self, app):
        super().__init__(app); self.app=app; self.release=None; self.job=None
        self.prefs=QSettings('FelxiSuite','Updates'); layout=QVBoxLayout(self); layout.setSpacing(12)
        title=QLabel('Softwareupdates'); title.setStyleSheet('font-size: 20px; font-weight: 600;'); layout.addWidget(title)
        layout.addWidget(QLabel('Installierte Version: '+gh.VERSION))
        from core.build_identity import installed
        from PySide6.QtCore import Qt
        fingerprint=QLabel("Kern-Fingerprint v1: "+(installed() or "Nicht ermittelbar")); fingerprint.setWordWrap(True)
        fingerprint.setTextInteractionFlags(Qt.TextSelectableByMouse); layout.addWidget(fingerprint)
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
            session=getattr(self.app,"session",None)
            dialog=UpdateConfirmationDialog(self,manifest)
            try:accepted=dialog.exec()==QDialog.Accepted
            finally:dialog.deleteLater()
            if not accepted:return
            if getattr(self.app,"session",None) is not session or not self.can_install():
                QMessageBox.warning(self,"Softwareupdate","Berechtigung zur Installation fehlt oder die Sitzung wurde gewechselt.")
                return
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
        return bool(session and not getattr(self.app,"_gesperrt",False) and not getattr(self.app,"_logged_out",False)
                    and session.darf("akt_update_installieren"))
    def write_key(self):
        key = token_zugriff.credential_key('github_write_token', getattr(self.app, 'session', None))
        if not key:
            raise PermissionError('Release-Berechtigung fehlt')
        return key
    def button(self,l,t,f):
        b=QPushButton(t); b.clicked.connect(f); l.addWidget(b); return b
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
        token=token_zugriff.get_token('github_read_token', getattr(self.app, 'session', None)); beta=self.beta.isChecked(); self.run(lambda progress:gh.latest(token,beta),self.found)
    def found(self,r):
        self.release=r; self.fetch_button.setEnabled(bool(r) and self.can_install()); self.status.setText('Update verfügbar: '+r['tag_name'] if r else 'Keine neuere Version gefunden'); self.notes.setPlainText((r.get('body') or '') if r else ''); self.notes.setVisible(bool(r))
        if r: self.app.statusBar().showMessage('FelxiSuite-Update verfügbar: '+r['tag_name'],15000)
    def fetch(self):
        if not self.release or not self.can_install(): return
        path=Path(tempfile.mkdtemp(prefix='felxi-download-'))/'update.zip'
        token=token_zugriff.get_token('github_read_token', getattr(self.app, 'session', None)); r=self.release
        self.run(lambda progress:gh.download(token,r,path,progress),lambda _:self.install(path),True)
    def release_dialog(self):
        if not self.can_publish(): return
        d=QDialog(self); d.setWindowTitle('Releaseverwaltung'); d.resize(520,320); l=QVBoxLayout(d)
        l.addWidget(QLabel('GitHub · '+gh.REPO+' · '+self.app.session.login))
        def upload_source():
            try:
                token = get_secret(self.write_key())
                if not token:
                    raise ValueError('Bitte den persönlichen Schreibtoken unter Einstellungen → Zugangsdaten hinterlegen.')
                if self.job and self.job.isRunning():
                    raise ValueError('Ein GitHub-Vorgang läuft bereits.')
            except Exception as exc:
                QMessageBox.warning(d, 'Quellcode-Upload', str(exc))
                return
            if QMessageBox.question(
                d, 'Quellcode-Upload bestätigen',
                f'Geänderte und neue freigegebene Quelldateien als Commit auf den '
                f'Standardbranch von {gh.REPO} hochladen?\n\n'
                'Der Quellcode ist öffentlich. Es wird kein Release oder Tag erstellt. '
                'Ausschließlich unveränderte, bekannte historische Programmdateien werden entfernt; '
                'fremde oder bearbeitete Dateien bleiben erhalten.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            if self.job and self.job.isRunning():
                QMessageBox.warning(d, 'Quellcode-Upload', 'Ein GitHub-Vorgang läuft bereits.')
                return
            key_password.clear()
            d.accept()

            def done(result):
                anzahl = result['files']
                branch = result['branch']
                if not anzahl:
                    self.status.setText(f'Keine freigegebenen Quellcode-Änderungen für {branch}.')
                    return
                commit = result['commit']
                dateien = '1 Datei' if anzahl == 1 else f'{anzahl} Dateien'
                if result.get("deleted"):
                    self.status.setText(f'{dateien} in {branch} abgeglichen ({result["deleted"]} Altdateien entfernt) · Commit {commit[:7]}')
                else:
                    self.status.setText(f'{dateien} nach {branch} hochgeladen · Commit {commit[:7]}')
                if QMessageBox.question(self, 'GitHub', 'Commit auf GitHub öffnen?') == QMessageBox.StandardButton.Yes:
                    QDesktopServices.openUrl(QUrl(f'https://github.com/{gh.REPO}/commit/{commit}'))

            self.run(lambda progress: gh.push_source_changes(token, progress), done, True)

        from ui.bedienhinweise import als_kurzinfo
        nur_quellcode = self.button(l, 'Nur Quellcode zu GitHub hochladen', upload_source)
        als_kurzinfo(nur_quellcode, 'Öffentlichen Quellcode als Commit übertragen. Kein Release und kein Tag.')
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
                if not token: raise ValueError('Bitte den persönlichen Schreibtoken unter Einstellungen → Zugangsdaten hinterlegen.')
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
