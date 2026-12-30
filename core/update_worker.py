"""Standalone updater with a visible progress window and rollback."""
import contextlib
import hashlib
import json, os, shutil, subprocess, sys, time
from pathlib import Path

if __package__:
    from . import update_sicherung as sicherung, update_retirement as retirement, update_paths
    from .profilsperre import profilsperre
    from .update_signatur import manifest_verifizieren
else:
    import update_sicherung as sicherung
    import update_retirement as retirement
    import update_paths
    from profilsperre import profilsperre
    from update_signatur import manifest_verifizieren

PENDING = ".felxi-update-pending.json"


class _RollbackErfolgt(RuntimeError):
    pass


def alive(pid):
    if pid <= 0:
        return False
    if os.name=='nt':
        import ctypes
        k=ctypes.windll.kernel32; k.OpenProcess.restype=ctypes.c_void_p
        h=k.OpenProcess(0x100000,False,pid)
        if not h: return False
        try: return k.WaitForSingleObject(ctypes.c_void_p(h),0)==258
        finally: k.CloseHandle(ctypes.c_void_p(h))
    try: os.kill(pid,0); return True
    except ProcessLookupError: return False

@contextlib.contextmanager
def installationssperre(root):
    with (root / ".felxi-update.lock").open("a+b") as sperre:
        sperre.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(sperre.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Für diese Installation läuft bereits ein Update") from None
        yield


def _archiv_bereinigen(plan):
    if not plan.get("archive") or not plan.get("downloads"):
        return
    archiv = Path(plan["archive"])
    if archiv.parent.resolve() != Path(plan["downloads"]) or archiv.is_symlink() or not archiv.is_file():
        return
    with archiv.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    if digest.hexdigest() == plan["archive_hash"]:
        archiv.unlink()


def _plan_laden(work):
    return json.loads((work / "plan.json").read_text(encoding="utf-8"))


def _unterbrechung(root):
    return root / PENDING


@contextlib.contextmanager
def _profile_exklusiv(pfade):
    with contextlib.ExitStack() as stack:
        for profil in sorted({Path(pfad).resolve() for pfad in pfade}):
            stack.enter_context(profilsperre(profil, exklusiv=True))
        yield


def _alte_version_starten(root, plan):
    programm = str(root / "main.py")
    profil = plan.get("active_data_dir")
    if profil:
        # Auch vor 0.3.0 gab es setze_datenverzeichnis, aber noch kein
        # Startargument für einen normalen Start mit abweichendem Profil.
        bootstrap = (
            "import runpy, sys; from core.storage import setze_datenverzeichnis; "
            "skript, profil = sys.argv[1:]; setze_datenverzeichnis(profil); "
            "sys.argv = [skript, '--datenprofil', profil]; runpy.run_path(skript, run_name='__main__')"
        )
        return subprocess.Popen([plan["python"], "-c", bootstrap, programm, profil], cwd=root)
    return subprocess.Popen([plan["python"], programm], cwd=root)


def recover(work, report=lambda *a: None):
    work = Path(work).resolve()
    plan = _plan_laden(work)
    root = Path(plan["root"]).resolve()
    with installationssperre(root):
        pending = _unterbrechung(root)
        state = json.loads(pending.read_text(encoding="utf-8")) if pending.is_file() else {}
        if state.get("work") != str(work):
            raise RuntimeError("Dieser Arbeitsordner gehört zu keinem unterbrochenen Update.")
        if state.get("app_pid") and alive(state["app_pid"]):
            raise RuntimeError("Bitte den noch laufenden FelxiSuite-Prozess vor der Wiederherstellung schließen.")
        bestand = json.loads((work / "rollback.json").read_text(encoding="utf-8"))
        with _profile_exklusiv(p["pfad"] for p in bestand["profile"]):
            sicherung.wiederherstellen(work, root, bestand, report)
            pending.unlink()
    if plan.get("active_data_dir") and plan.get("python"):
        _alte_version_starten(root, plan)


def main(work, report=lambda *a: None):
    work = Path(work).resolve()
    plan = _plan_laden(work)
    manifest = json.loads((work / "signed-manifest.json").read_text(encoding="utf-8"))
    manifest_verifizieren(manifest)
    if (manifest["version"] != plan["version"] or manifest["files"] != plan["file_hashes"]
            or list(manifest["files"]) != plan["files"] or manifest.get("notes", "") != plan.get("notes", "")
            or manifest.get("retired", {}) != plan.get("retired", {})):
        raise ValueError("Installationsplan stimmt nicht mit dem signierten Manifest überein.")
    retirement.validate(manifest.get("retired", {}), manifest["files"], allowed=update_paths.allowed)
    update_paths.validate(manifest, lambda name: sicherung.sichere_datei(work / "payload", name).read_bytes())
    root = Path(plan["root"]).resolve()
    with installationssperre(root):
        pending = _unterbrechung(root)
        if pending.exists():
            raise RuntimeError(f"Eine frühere Updateinstallation erfordert Wiederherstellung: {pending}")
        return _installieren(work, plan, root, pending, report)


def _installieren(work, plan, root, pending, report):
    report("Warte auf Programmende", 0, 0, "")
    for _ in range(120):
        if not alive(plan["pid"]):
            break
        time.sleep(1)
    else:
        raise RuntimeError("Programm wurde nicht beendet")
    try:
        with _profile_exklusiv(plan.get("data_dirs", ())):
            return _umstellen(work, plan, root, pending, report)
    except _RollbackErfolgt as exc:
        if plan.get("active_data_dir") or (root / "main.py").is_file():
            try:
                _alte_version_starten(root, plan)
            except OSError as startfehler:
                raise RuntimeError(f"{exc}. Wiederhergestellt, Neustart fehlgeschlagen: {startfehler}") from startfehler
        raise exc.__cause__ from None


def _umstellen(work, plan, root, pending, report):
    files = plan["files"]
    total = len(files)
    for name in files:
        update_paths.protect_destination(root, name, plan.get("data_dirs", ()))
        quellpfad = sicherung.sichere_datei(work / "payload", name)
        digest = plan.get("file_hashes", {}).get(name)
        if digest:
            with quellpfad.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Update-Nutzdaten wurden verändert: {name}")
    if shutil.disk_usage(root).free < sum((work / "payload" / name).stat().st_size for name in files):
        raise RuntimeError("Zu wenig Speicherplatz für die Installation")
    plan = dict(plan)
    plan["retire_selected"] = retirement.select(root, plan.get("retired", {}),
                                                plan.get("data_dirs", ()), report)
    bestand = sicherung.erstellen(work, root, plan, report)
    sicherung.atomar_schreiben(pending, json.dumps({"work": str(work)}).encode("utf-8"))

    p = None
    try:
        for i, name in enumerate(files, 1):
            ziel = sicherung.sichere_datei(root, name)
            sicherung.atomar_kopieren(work / "payload" / name, ziel)
            if os.name != "nt" and update_paths.executable(name):
                ziel.chmod(ziel.stat().st_mode | 0o100)
            report("Programmdateien installieren", i, total, name)
        for name, digest in plan["retire_selected"].items():
            ziel = retirement.candidate(root, name, plan.get("data_dirs", ()))
            # The backup and the still-installed file must both match the
            # authenticated known historical fingerprint directly before unlink.
            if (ziel is None or retirement.digest(ziel) != digest
                    or retirement.digest(work / "backup" / name) != digest):
                report("Abweichende Altdatei beibehalten", 0, 0, name)
                continue
            ziel.unlink()
            report("Veraltete Programmdatei entfernt", 0, 0, name)
        marker = work / "started"
        env = dict(os.environ, FELXI_UPDATE_HEALTH=str(marker))
        if plan.get("active_data_dir"):
            env["FELXI_UPDATE_DATA_DIR"] = plan["active_data_dir"]
        argumente = [plan["python"], str(root / "main.py")]
        if "core/profilsperre.py" in files and "main.py" in files:
            report("Hauptfenster ohne Anmeldung prüfen", 0, 0, "")
            p = _update_starten(argumente + ["--felxi-update-hauptfenster"], root, env, work, pending)
            if p.wait(timeout=90) != 0:
                raise RuntimeError("Startprüfung des Hauptfensters fehlgeschlagen")
        report("Neustart und Startprüfung", 0, 0, "")
        p = _update_starten(argumente, root, env, work, pending)
        for _ in range(120):
            if marker.exists():
                break
            if p.poll() is not None:
                raise RuntimeError("Neustart fehlgeschlagen")
            time.sleep(1)
        else:
            raise RuntimeError("Startprüfung fehlgeschlagen")
        pending.unlink()
    except Exception as fehler:
        try:
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=15)
            sicherung.wiederherstellen(work, root, bestand, report)
            pending.unlink()
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"{fehler}\n{exc}\nSicherung: {work}") from exc
        raise _RollbackErfolgt(str(fehler)) from fehler

    try:
        from PySide6.QtCore import QSettings
        notes_path = Path(plan.get("active_data_dir") or root) / "update_notes.ini"
        prefs = QSettings(str(notes_path), QSettings.Format.IniFormat)
        entries = prefs.value("pending_patch_notes", [], type=list)
        entry = plan["version"] + ": " + plan.get("notes", "")
        if plan.get("notes") and entry not in entries:
            entries.append(entry)
        prefs.setValue("pending_patch_notes", entries)
        prefs.sync()
        if prefs.status() != QSettings.Status.NoError:
            raise OSError("Patch Notes konnten nicht gespeichert werden")
        _archiv_bereinigen(plan)
    except Exception as exc:
        report("Installation abgeschlossen. Nachbereitung fehlgeschlagen.", 1, 1, str(exc))
        return False
    report("Installation erfolgreich", 1, 1, "")
    return True


def _update_starten(argumente, root, env, work, pending):
    sicherung.atomar_schreiben(pending, json.dumps({"work": str(work)}).encode("utf-8"))
    p = subprocess.Popen(argumente, cwd=root, env=env)
    try:
        sicherung.atomar_schreiben(pending, json.dumps({
            "work": str(work), "app_pid": getattr(p, "pid", None),
        }).encode("utf-8"))
    except OSError:
        p.kill()
        p.wait(timeout=15)
        raise
    return p


def gui(work):
    from PySide6.QtCore import QThread, Signal, Qt, QTimer
    from PySide6.QtWidgets import QApplication,QDialog,QVBoxLayout,QLabel,QProgressBar,QPushButton,QPlainTextEdit,QCheckBox
    app=QApplication(sys.argv[:1]); dialog=QDialog(); dialog.setWindowTitle('FelxiSuite – Updateinstallation'); dialog.resize(520,240); dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint,False)
    layout=QVBoxLayout(dialog); label=QLabel('Update wird vorbereitet …'); layout.addWidget(label); bar=QProgressBar(); bar.setRange(0,0); layout.addWidget(bar); detail=QLabel(); detail.setWordWrap(True); layout.addWidget(detail); log=QPlainTextEdit(); log.setReadOnly(True); log.hide(); layout.addWidget(log); toggle=QCheckBox('Technisches Protokoll'); toggle.toggled.connect(log.setVisible); layout.addWidget(toggle); close=QPushButton('Schließen'); close.setEnabled(False); close.clicked.connect(dialog.accept); layout.addWidget(close)
    class Worker(QThread):
        progress=Signal(str,int,int,str); failure=Signal(str); success=Signal(); warning=Signal(str)
        def run(self):
            try:
                aufgeraeumt = main(work, self.progress.emit)
                if not aufgeraeumt:
                    self.warning.emit(f"Nachbereitung offen. Protokoll und Sicherung: {work}")
                    return
                try:
                    shutil.rmtree(work)
                except OSError as exc:
                    self.warning.emit(f"Temporäres Updateverzeichnis: {exc}")
                    return
                self.success.emit()
            except Exception as e: (work/'error.txt').write_text(str(e)); self.failure.emit(str(e))
    worker=Worker()
    def update(stage,i,n,name):
        label.setText(stage); bar.setRange(0,n); bar.setValue(i); detail.setText(f'{i} / {n} · {name}' if n else name); log.appendPlainText(stage+' · '+detail.text())
    def failed(e):
        label.setText('Update fehlgeschlagen'); detail.setText(e); bar.setRange(0,1); bar.setValue(0); close.setEnabled(True)
    def warning(e):
        label.setText("Update installiert")
        detail.setText(e)
        close.setEnabled(True)
    worker.warning.connect(warning)
    worker.progress.connect(update); worker.failure.connect(failed); worker.success.connect(lambda:(close.setEnabled(True),QTimer.singleShot(2500,dialog.accept)))
    dialog.show(); worker.start(); dialog.exec(); worker.wait()

if __name__=='__main__':
    if sys.argv[1] == "--recover":
        recover(Path(sys.argv[2]))
        raise SystemExit(0)
    work=Path(sys.argv[1])
    try: gui(work)
    except Exception as e: (work/'error.txt').write_text(str(e))
