"""Original-E-Mail intern ablegen oder ausdrücklich als Dokument-PDF-Anlage vormerken."""
import base64
import tempfile
import threading
from pathlib import Path
from email import policy
from email.parser import BytesParser
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QLineEdit, QTreeWidget, QTreeWidgetItem, QPushButton, QDialogButtonBox,
    QMessageBox, QFileDialog, QPlainTextEdit)
from services import aerion_mail as mail, aerion_local as local
from services.dokument_anhaenge import MAX_BYTES, vorbereiten, persistieren, nummeriere_anhaenge
from ui.aerion_composer import run_job
from ui.sizing import fit_to_screen


def original_bytes(raw):
    if not isinstance(raw, (str, bytes)) or len(raw) > (MAX_BYTES * 4 // 3 + 8):
        raise ValueError("E-Mail fehlt oder ist größer als 50 MB.")
    data = base64.b64decode(raw, validate=True)
    if not data or len(data) > MAX_BYTES:
        raise ValueError("E-Mail fehlt oder ist größer als 50 MB.")
    return data


def vorbereitete_mail(raw, directory, subject):
    data = original_bytes(raw)
    import uuid
    path = Path(directory) / (uuid.uuid4().hex + ".eml")
    path.write_bytes(data)
    entry = vorbereiten(path, bezeichnung="E-Mail: " + str(subject or "Ohne Betreff")[:200])
    entry["name"] = "Nachricht.eml"
    return entry


def vorbereitete_mail_pdf(raw,directory,subject):
    from services.mailanlage_pdf import pdf_bytes
    import uuid
    path=Path(directory)/(uuid.uuid4().hex+".pdf")
    try: data=pdf_bytes(original_bytes(raw))
    except (ValueError,OSError):raise
    except Exception as exc:raise ValueError("Die E-Mail konnte nicht vollständig als PDF erstellt werden. Bitte intern als Originalanlage speichern.") from exc
    path.write_bytes(data)
    entry=vorbereiten(path,bezeichnung="E-Mail: "+str(subject or "Ohne Betreff")[:200])
    entry.update(name="E-Mail.pdf",mail_pdf=True)
    return entry


def waehle_mailanlage(parent, *, oeffentlich_erlaubt=True, grund="", ziel=""):
    """Intern ist Default; öffentlich erfordert eine zweite ausdrückliche Bestätigung."""
    dlg=QMessageBox(parent);dlg.setWindowTitle("Sichtbarkeit der E-Mail-Anlage")
    dlg.setIcon(QMessageBox.Question);dlg.setTextFormat(Qt.PlainText)
    dlg.setText("Wie soll die E-Mail hinzugefügt werden?"+("\nVorgang: "+str(ziel) if ziel else ""))
    dlg.setInformativeText("Intern: Originalmail mit allen MIME-Dateien, nur für berechtigte Anwender.\n"
        "Öffentlich: sichtbarer Mailtext, Absender/Empfänger, Betreff, Datum und Liste der MIME-Dateien als normale PDF-Anlage im Dokument. Dateianhänge selbst werden nicht in dieses PDF übernommen."
        +("\n\nÖffentlich nicht verfügbar: "+grund if not oeffentlich_erlaubt and grund else ""))
    intern=dlg.addButton("Intern (Original-EML)",QMessageBox.AcceptRole)
    public=dlg.addButton("Öffentlich (PDF)",QMessageBox.ActionRole);public.setEnabled(oeffentlich_erlaubt)
    dlg.addButton("Abbrechen",QMessageBox.RejectRole);dlg.setDefaultButton(intern);dlg.exec()
    if dlg.clickedButton() is intern:return "intern"
    if dlg.clickedButton() is not public or not oeffentlich_erlaubt:return None
    if QMessageBox.question(parent,"Öffentliche E-Mail-Anlage",
        "Der Mailinhalt und die aufgeführten Kopf-/Anhangsdaten werden Teil des offiziellen PDF-Dokuments und können an dessen Empfänger weitergegeben werden. Bitte prüfe die Vorschau vor dem Speichern.\n\nAls öffentliche PDF-Anlage hinzufügen?",
        QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:return "oeffentlich"
    return None


def oeffentlich_grund(record):
    from core.doktypen import doktyp
    from core.firmen_snapshot import beleg_firma_aenderbar
    if not record:return "Der Vorgang ist nicht verfügbar."
    if record.get("_vertrag_id") or record.get("_mailakte_art") in ("dienst","reise"):
        return "Vertragsakten haben hier keinen öffentlichen PDF-Anlagenworkflow."
    typ=record.get("typ","");cfg=doktyp(typ)
    if (not beleg_firma_aenderbar(record) or record.get("kasse") or record.get("tse")
            or typ in ("Storno","Abbruch") or record.get("status") in ("storniert","abgebrochen")
            or cfg.get("bon_only") or cfg.get("art")=="vertrag" or not cfg.get("aktiv",True)):
        return "Dieser Beleg ist geschützt oder nicht für die normale Dokumentbearbeitung freigegeben."
    if not cfg.get("formular_anhaenge_aktiv",True):return "Der Dokumenttyp hat keine öffentlichen Anlagen."
    return ""


def oeffentlich_editor(app,scope,selected,raw,subject,parent,*,active):
    """Nutzt unverändert den normalen Beleg-Bearbeiten-/Speichern-Weg inklusive Warnungen."""
    from services import akten_mailanlagen
    from ui.vorschau_dialog import beleg_bearbeiten
    ident=str(selected.get("_mailakte_id") or selected.get("id") or "")
    def aktuell():
        if not active() or not _right(app):return None
        record=akten_mailanlagen.ziel(app,scope,"beleg",ident,schreiben=True)
        kandidaten=[r for r in getattr(app,"belege_records",[]) if str(r.get("id"))==ident]
        if len(kandidaten)!=1 or kandidaten[0]!=record:return None
        return record
    rec=aktuell()
    if rec is None or oeffentlich_grund(rec):raise ValueError("Öffentliche Anlage ist für diesen Vorgang nicht mehr verfügbar.")
    if rec!={k:v for k,v in selected.items() if not k.startswith("_mailakte_")}:
        raise ValueError("Der Vorgang wurde inzwischen geändert. Bitte erneut auswählen.")
    def vorbereiten_editor(editor):
        if aktuell()!=rec or not active():return False
        anlagen=editor.anhaenge_editor
        index=editor.form_tabs.indexOf(anlagen)
        if index<0 or not editor.form_tabs.isTabVisible(index) or getattr(anlagen,"_nur_mail",False):
            raise ValueError("Dieser Dokumenttyp besitzt keine öffentlichen Anlagen.")
        anlagen.mail_roh_hinzufuegen(raw,subject,"oeffentlich")
        editor.form_tabs.setCurrentIndex(index)
        return True
    return beleg_bearbeiten(app,rec,parent,editor_vorbereiten=vorbereiten_editor)


def mail_anzeigen(parent, path, *, active=None):
    if active is not None and not active():return
    source=Path(path)
    if not 0<source.stat().st_size<=MAX_BYTES:raise ValueError("E-Mail ist leer oder größer als 50 MB.")
    data = source.read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError("E-Mail ist größer als 50 MB.")
    message = BytesParser(policy=policy.default).parsebytes(data)
    class MailAnsichtDialog(QDialog):
        def hideEvent(self,event):
            if hasattr(self,"stop_view"):self.stop_view()
            super().hideEvent(event)
    dlg = MailAnsichtDialog(parent); dlg.setWindowTitle("Interne E-Mail-Anlage")
    lay = QVBoxLayout(dlg)
    text = QPlainTextEdit(); text.setReadOnly(True)
    body = message.get_body(preferencelist=("plain",)) if message.is_multipart() else message
    content = ""
    if body is not None and body.get_content_type() == "text/plain":
        content = str(body.get_content())[:200000]
    names = [str(p.get_filename() or "Anhang") for p in message.iter_attachments()]
    text.setPlainText("\n".join(f"{h}: {message.get(h, '')}" for h in ("From", "To", "Date", "Subject"))
                      + "\n\n" + (content or "Keine Klartextansicht. Originaldatei kann exportiert werden.")
                      + "\n\nAnhänge: " + ", ".join(names))
    lay.addWidget(text)
    buttons = QDialogButtonBox(QDialogButtonBox.Close); buttons.rejected.connect(dlg.reject)
    b = buttons.addButton("Original speichern …", QDialogButtonBox.ActionRole)
    def speichern():
        out,_ = QFileDialog.getSaveFileName(dlg,"Original-E-Mail speichern","Nachricht.eml","E-Mail (*.eml)")
        if out and (active is None or active()):
            try: Path(out).write_bytes(data)
            except OSError as exc: QMessageBox.warning(dlg,"E-Mail speichern",str(exc))
    b.clicked.connect(speichern); lay.addWidget(buttons)
    timer=None
    if active is not None:
        timer=QTimer(dlg);timer.setInterval(500)
        def pruefen():
            if not dlg.isVisible():stop_view();return
            if not active():dlg.reject()
        timer.timeout.connect(pruefen);timer.start()
    def stop_view(*_):
        if timer is not None:timer.stop()
        text.clear()
    dlg.stop_view=stop_view;dlg.finished.connect(stop_view)
    fit_to_screen(dlg, 680, 500)
    try:dlg.exec()
    finally:stop_view();dlg.deleteLater()


class MailAuswahl(QDialog):
    """Explizite Abfrage eines Kontos/Ordners der aktiven Firma; kein Bulk-Export."""
    def __init__(self, app, scope, parent):
        super().__init__(parent); self.app=app; self.scope=scope; self.resultat=None; self.serial=0; self._take_serial=0
        self._stop=threading.Event()
        self._privacy_timer=QTimer(self); self._privacy_timer.setInterval(500)
        self._privacy_timer.timeout.connect(self._privacy_check)
        self.finished.connect(self._finish)
        self.setWindowTitle("E-Mail als interne Anlage – " + scope.firma)
        lay=QVBoxLayout(self); row=QHBoxLayout(); self.account=QComboBox(); self.folder=QComboBox()
        self._account_keys={}
        for a in mail.accounts(scope):
            self._account_keys[a["id"]]=a["key"];self.account.addItem(a.get("address", ""), a["id"])
        self.folder.addItem("Posteingang", "INBOX")
        self.search=QLineEdit(); self.search.setPlaceholderText("Betreff / Absender suchen")
        row.addWidget(self.account); row.addWidget(self.folder); row.addWidget(self.search,1)
        refresh=QPushButton("Abrufen"); row.addWidget(refresh); lay.addLayout(row)
        self.tree=QTreeWidget(); self.tree.setHeaderLabels(["Datum", "Von", "Betreff"]); self.tree.setRootIsDecorated(False); lay.addWidget(self.tree,1)
        self.status=QLabel("Konto und Ordner wählen. Die Sichtbarkeit der Anlage wird separat bestätigt."); self.status.setWordWrap(True); lay.addWidget(self.status)
        box=QDialogButtonBox(QDialogButtonBox.Cancel); self.ok=box.addButton("Mail hinzufügen", QDialogButtonBox.AcceptRole); self.ok.setEnabled(False); lay.addWidget(box)
        box.rejected.connect(self.reject); box.accepted.connect(self._take)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        refresh.clicked.connect(self._list); self.search.returnPressed.connect(self._list)
        self.account.currentIndexChanged.connect(self._folders); self.folder.currentIndexChanged.connect(self._clear)
        fit_to_screen(self, 820, 540)
    def showEvent(self,event):
        super().showEvent(event)
        if not self._stop.is_set():
            self._privacy_timer.start();QTimer.singleShot(0,self,self._folders)
    def hideEvent(self,event):
        self._finish();super().hideEvent(event)
    def _finish(self,*_):
        self._stop.set();self._privacy_timer.stop();self.tree.clear()
    def _active(self):
        return not self._stop.is_set() and self.isVisible() and mail.scope(self.app)==self.scope and mail.darf(self.app,"akt_mail_lesen")
    def _privacy_check(self):
        if not self.isVisible():self._finish();return
        if not self._active():
            self.resultat=None; self.reject()
    def _matching(self,account,key):
        row=mail.get_account(self.scope,account)
        return bool(row and key and row["key"]==key)
    def _job(self,serial,account,key,cached,online,done,*,take=None):
        def active():
            return (not self._stop.is_set() and serial==self.serial
                    and (take is None or take==self._take_serial) and self._matching(account,key))
        def work():
            if not active():raise mail.MailError("scope","Mailauswahl oder Konto wurde geändert.")
            try:result=cached()
            except mail.MailError:result=None
            if not active():raise mail.MailError("scope","Mailauswahl oder Konto wurde geändert.")
            if result is not None:return result,True
            value=online(active)
            if not active():raise mail.MailError("scope","Mailauswahl oder Konto wurde geändert.")
            return value
        run_job(self,work,done)
    def _selection_changed(self,*_):
        self._take_serial+=1
        self.ok.setEnabled(bool(self.tree.selectedItems()))
    def _clear(self,*_):
        self.serial+=1;self._take_serial+=1;self.tree.clear(); self.ok.setEnabled(False)
    def _folders(self,*_):
        self._clear(); a=self.account.currentData(); self.folder.blockSignals(True); self.folder.clear(); self.folder.addItem("Posteingang","INBOX"); self.folder.blockSignals(False)
        if not a or not self._active():return
        key=self._account_keys.get(a)
        if not self._matching(a,key):self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");return
        serial=self.serial
        def done(result,error):
            if not self._active() or self.serial!=serial:return
            if not self._matching(a,key):self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");return
            if error:self.status.setText(str(error));return
            self.folder.blockSignals(True)
            for f in result[0]:
                if f.get("name", "").upper()!="INBOX" and "\\Noselect" not in f.get("attributes",[]): self.folder.addItem(f["name"],f["name"])
            self.folder.blockSignals(False)
        self._job(serial,a,key,lambda:local.cached_folders(self.scope,a,expected_key=key),
                  lambda active:local.folders(self.scope,a,call=mail.call,active=active,expected_key=key),done)
    def _list(self,*_):
        self._clear(); a=self.account.currentData(); f=self.folder.currentData(); query=self.search.text().strip(); serial=self.serial
        if not self._active() or not a or not f:return
        key=self._account_keys.get(a)
        if not self._matching(a,key):self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");return
        self.status.setText("Nachrichten werden geladen …")
        def done(result,error):
            if not self._active() or serial!=self.serial:return
            if not self._matching(a,key):self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");return
            if error:self.status.setText(str(error));return
            page=result[0]
            for m in page["messages"]:
                item=QTreeWidgetItem([str(m.get(k,"")) for k in ("date","from","subject")]); item.setData(0,Qt.UserRole,(a,key,f,page["validity"],m["uid"],m.get("subject",""))); self.tree.addTopLevelItem(item)
            self.status.setText("Neueste Treffer. Bei weiteren Nachrichten Suche eingrenzen.")
        self._job(serial,a,key,lambda:local.cached_page(self.scope,a,f,query,0,expected_key=key),
                  lambda active:local.list_page(self.scope,a,f,query,0,call=mail.call,active=active,expected_key=key),done)
    def _take(self):
        items=self.tree.selectedItems()
        if len(items)!=1 or not self._active():return
        selected=items[0].data(0,Qt.UserRole)
        a,key,f,v,u,subject=selected;serial=self.serial
        if not self._matching(a,key):
            self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");self.ok.setEnabled(False);return
        self._take_serial+=1;take=self._take_serial;self.ok.setEnabled(False)
        def done(result,error):
            current=self.tree.selectedItems()
            if (not self._active() or serial!=self.serial or take!=self._take_serial
                    or len(current)!=1 or current[0].data(0,Qt.UserRole)!=selected):return
            if not self._matching(a,key):self.status.setText("Mailkonto wurde geändert. Dialog erneut öffnen.");return
            if error:self.status.setText(str(error));self.ok.setEnabled(True);return
            try:original_bytes(result[0]["raw"])
            except (ValueError,KeyError) as exc:self.status.setText(str(exc));self.ok.setEnabled(True);return
            self.resultat=(result[0]["raw"],subject); self.accept()
        self._job(serial,a,key,lambda:local.cached_read(self.scope,a,f,v,u,expected_key=key),
                  lambda active:local.read(self.scope,a,f,v,u,call=mail.call,active=active,expected_key=key),done,take=take)


def mail_auswaehlen(app,scope,parent):
    """Resultat vor Freigabe des Dialogs kopieren; keine versteckten Timer/MIME-Daten behalten."""
    dlg=MailAuswahl(app,scope,parent)
    try:
        return dlg.resultat if dlg.exec()==QDialog.Accepted and dlg.resultat else None
    finally:
        if hasattr(dlg,"resultat"):dlg.resultat=None
        if callable(getattr(dlg,"deleteLater",None)):dlg.deleteLater()


def can_attach(tab):
    row=tab._row(); scope=tab.ctx
    if not row or not tab._message or not tab._reference or not tab._message.get("raw") or row.get("_fach_only") or tab._is_draft():return False
    entry=tab._entry(row.get("account"))
    return bool(scope and entry and entry.scope==scope==mail.scope(tab.app)
                and tab._row_key(row)==tab._row_key(tab._reference)
                and all(tab._can(r) for r in ("akt_mail_lesen","akt_kommunikation_zuordnen"))
                and (_right(tab.app) or _contract_right(tab.app)))


def _right(app):
    session=getattr(app,"session",None)
    return session is None or all(session.darf(r) for r in ("tab_uebersicht","akt_auftraege_neu"))


def _contract_right(app):
    session=getattr(app,"session",None)
    return session is None or all(session.darf(r) for r in ("tab_uebersicht","tab_vertraege","akt_vertraege_entwurf"))


def _profile(scope):
    from core.storage import load_profiles
    return next((p for p in load_profiles() if p.get("profil_name")==scope.firma),None)


def _records(app, scope):
    from core.storage import load_profiles, load_belege
    from core.firmen_snapshot import beleg_profilname, firmenprofil_index
    from core.doktypen import doktyp
    index=firmenprofil_index(load_profiles())
    records=[b for b in load_belege() if _right(app) and b.get("id") and (b.get("entwurf") or b.get("status")=="entwurf")
            and not b.get("kasse") and not b.get("tse") and beleg_profilname(b,index)==scope.firma
            and doktyp(b.get("typ", "")).get("formular_anhaenge_aktiv",True)]
    if _contract_right(app) and (profil:=_profile(scope)):
        from services import vertragsakte
        for ident,akte in vertragsakte.akten(profil).items():
            entwurf=akte.get("entwurf") or {}
            if entwurf and not entwurf.get("nachtrag"):
                records.append({"id":"vertragsakte:"+ident,"_vertrag_id":ident,"_stand":akte["stand"],
                                "typ":akte.get("typ","Vertrag"),"rechnungsnummer":akte.get("nummer",""),
                                "name":(entwurf.get("werte") or {}).get("auftraggeber",""),
                                "datum":entwurf.get("erstellt_utc") or ((akte.get("verlauf") or [{}])[-1].get("zeit","")),"status":"entwurf"})
    from services import akten_mailanlagen
    direct_beleg={str(r["id"]) for r in records if not r.get("_vertrag_id")}
    direct_vertrag={r["_vertrag_id"] for r in records if r.get("_vertrag_id")}
    for r in akten_mailanlagen.ziele(app,scope):
        if r["_mailakte_art"]=="beleg" and r["_mailakte_id"] in direct_beleg:continue
        if r["_mailakte_art"]=="dienst" and r["_mailakte_id"] in direct_vertrag:continue
        records.append(r)
    return records


def attach_selected(tab):
    if not can_attach(tab):return
    from ui.auswahl_dialoge import VorgangAuswahlDialog
    from core.storage import load_belege, save_belege, transaction
    app=tab.app; scope=tab.ctx; rowkey=tab._row_key(tab._row()); raw=tab._message["raw"]; subject=tab._message.get("subject", "")
    try:
        records=_records(app,scope)
        if not records:tab.status.setText("Keine berechtigten Vorgänge für diese Firma.");return
        dlg=VorgangAuswahlDialog(records,titel="E-Mail als interne Anlage hinzufügen – "+scope.firma,parent=tab)
        if dlg.exec()!=QDialog.Accepted or not dlg.selected:return
        selected=dlg.selected
        grund=oeffentlich_grund(selected) or ("Bearbeitungsrecht fehlt." if not _right(app) else "")
        modus=waehle_mailanlage(tab,oeffentlich_erlaubt=not grund,grund=grund,ziel=selected.get("rechnungsnummer",""))
        def active():return can_attach(tab) and tab.ctx==scope and tab._row_key(tab._row())==rowkey and tab._message["raw"]==raw
        if not modus or not active():return
        if modus=="oeffentlich":
            if grund:return
            if oeffentlich_editor(app,scope,selected,raw,subject,tab,active=active):
                tab.status.setText("Dokumenteditor geschlossen. Die öffentliche Mailanlage wird nur beim Speichern übernommen.")
            return
        if QMessageBox.question(tab,"Interne E-Mail-Anlage",f"Originalmail einschließlich MIME-Anhängen an {selected.get('rechnungsnummer','')} anhängen? Die Datei ist intern für berechtigte Anwender dieser Firma sichtbar und wird nicht automatisch versendet.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not active():return
        with transaction(), tempfile.TemporaryDirectory(prefix="sortware-mailanlage-") as temp:
            current=next((r for r in _records(app,scope) if r.get("id")==selected.get("id")),None)
            if current!=selected:raise ValueError("Der Vorgang wurde inzwischen geändert. Bitte erneut auswählen.")
            entry=vorbereitete_mail(raw,temp,subject)
            if current.get("_mailakte_art"):
                from services import akten_mailanlagen
                akten_mailanlagen.anhaengen(app,scope,current["_mailakte_art"],current["_mailakte_id"],entry)
                all_records=None
            elif current.get("_vertrag_id"):
                from services import vertragsakte
                if not _contract_right(app):raise ValueError("Vertragsbearbeitung nicht erlaubt.")
                profil=_profile(scope)
                if not profil:raise ValueError("Unternehmen nicht verfügbar.")
                session=getattr(app,"session",None)
                vertragsakte.interne_mailanlage_ablegen(profil,current["_vertrag_id"],current["_stand"],entry,getattr(session,"login","lokal"))
                all_records=None
            else:
                all_records=load_belege(); idx=next(i for i,r in enumerate(all_records) if r.get("id")==current["id"])
                new=dict(current,anhaenge=persistieren(nummeriere_anhaenge([*(current.get("anhaenge") or []),entry]),current["id"]))
                all_records[idx]=new; save_belege(all_records)
        if all_records is not None and hasattr(app,"belege_records"):app.belege_records[:]=all_records
        if callable(getattr(app,"refresh_belege_view",None)):app.refresh_belege_view()
        tab.status.setText("Original-E-Mail als interne Anlage gespeichert.")
    except (ValueError,RuntimeError,OSError,KeyError,StopIteration) as exc:tab.status.setText(str(exc))
