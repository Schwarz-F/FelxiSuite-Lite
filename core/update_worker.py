"""Standalone updater with a visible progress window and rollback."""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

def alive(pid):
    if os.name=='nt':
        import ctypes
        k=ctypes.windll.kernel32; k.OpenProcess.restype=ctypes.c_void_p
        h=k.OpenProcess(0x100000,False,pid)
        if not h: return False
        try: return k.WaitForSingleObject(ctypes.c_void_p(h),0)==258
        finally: k.CloseHandle(ctypes.c_void_p(h))
    try: os.kill(pid,0); return True
    except ProcessLookupError: return False

def main(work, report=lambda *a:None):
    plan=json.loads((work/'plan.json').read_text()); root=Path(plan['root']); backup=work/'backup'; changed=[]; files=plan['files']; total=len(files)
    report('Warte auf Programmende',0,0,'')
    for _ in range(120):
        if not alive(plan['pid']): break
        time.sleep(1)
    else: raise RuntimeError('Programm wurde nicht beendet')
    try:
        for i,name in enumerate(files,1):
            dest=root/name
            if not dest.resolve().is_relative_to(root.resolve()): raise ValueError('Pfad außerhalb der Installation')
            if dest.exists():
                b=backup/name; b.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(dest,b)
            report('Datensicherung',i,total,name)
        for i,name in enumerate(files,1):
            dest=root/name; dest.parent.mkdir(parents=True,exist_ok=True); changed.append(name)
            tmp=dest.with_name(dest.name+'.update-tmp'); shutil.copy2(work/'payload'/name,tmp); os.replace(tmp,dest)
            report('Programmdateien installieren',i,total,name)
        marker=work/'started'; env=dict(os.environ,FELXI_UPDATE_HEALTH=str(marker))
        report('Neustart und Startprüfung',0,0,'')
        p=subprocess.Popen([plan['python'],str(root/'main.py')],cwd=root,env=env)
        for _ in range(90):
            if marker.exists():
                try:
                    from PySide6.QtCore import QSettings
                    prefs=QSettings('FelxiSuite','Updates')
                    entries=prefs.value('pending_patch_notes',[],type=list)
                    entry=plan['version']+': '+plan.get('notes','')
                    if plan.get('notes') and entry not in entries: entries.append(entry)
                    prefs.setValue('pending_patch_notes',entries); prefs.sync()
                except Exception: pass
                report('Installation erfolgreich',1,1,''); return
            if p.poll() is not None: raise RuntimeError('Neustart fehlgeschlagen')
            time.sleep(1)
        p.terminate(); p.wait(timeout=15); raise RuntimeError('Startprüfung fehlgeschlagen')
    except Exception:
        for i,name in enumerate(reversed(changed),1):
            dest=root/name; b=backup/name
            if b.exists(): shutil.copy2(b,dest)
            else: dest.unlink(missing_ok=True)
            report('Vorherige Version wiederherstellen',i,len(changed),name)
        subprocess.Popen([plan['python'],str(root/'main.py')],cwd=root)
        raise

def gui(work):
    from PySide6.QtCore import QThread, Signal, Qt, QTimer
    from PySide6.QtWidgets import QApplication,QDialog,QVBoxLayout,QLabel,QProgressBar,QPushButton,QPlainTextEdit,QCheckBox
    app=QApplication(sys.argv[:1]); dialog=QDialog(); dialog.setWindowTitle('FelxiSuite – Updateinstallation'); dialog.resize(520,240); dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint,False)
    layout=QVBoxLayout(dialog); label=QLabel('Update wird vorbereitet …'); layout.addWidget(label); bar=QProgressBar(); bar.setRange(0,0); layout.addWidget(bar); detail=QLabel(); detail.setWordWrap(True); layout.addWidget(detail); log=QPlainTextEdit(); log.setReadOnly(True); log.hide(); layout.addWidget(log); toggle=QCheckBox('Technisches Protokoll'); toggle.toggled.connect(log.setVisible); layout.addWidget(toggle); close=QPushButton('Schließen'); close.setEnabled(False); close.clicked.connect(dialog.accept); layout.addWidget(close)
    class Worker(QThread):
        progress=Signal(str,int,int,str); failure=Signal(str); success=Signal()
        def run(self):
            try: main(work,self.progress.emit); self.success.emit()
            except Exception as e: (work/'error.txt').write_text(str(e)); self.failure.emit(str(e))
    worker=Worker()
    def update(stage,i,n,name):
        label.setText(stage); bar.setRange(0,n); bar.setValue(i); detail.setText(f'{i} / {n} · {name}' if n else name); log.appendPlainText(stage+' · '+detail.text())
    def failed(e):
        label.setText('Update fehlgeschlagen'); detail.setText(e); bar.setRange(0,1); bar.setValue(0); close.setEnabled(True)
    worker.progress.connect(update); worker.failure.connect(failed); worker.success.connect(lambda:(close.setEnabled(True),QTimer.singleShot(2500,dialog.accept)))
    dialog.show(); worker.start(); dialog.exec(); worker.wait()

if __name__=='__main__':
    work=Path(sys.argv[1])
    try: gui(work)
    except Exception as e: (work/'error.txt').write_text(str(e))
