"""Einheitliche Anlagenverwaltung für Dokumente und Aufträge."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QFileDialog, QDialog, QFormLayout, QLineEdit, QComboBox,
    QMessageBox, QAbstractItemView)

from services.dokument_anhaenge import vorbereiten, _safe_path, ist_mailanlage


class AnlagenEditor(QWidget):
    def __init__(self, eintraege=None, parent=None, on_change=None,
                 ocr_enabled=False, on_ocr_amount=None):
        super().__init__(parent)
        from services.dokument_anhaenge import nummeriere_anhaenge
        self._eintraege = nummeriere_anhaenge(eintraege)
        self._nur_mail = False
        self._on_change = on_change
        self._ocr_enabled = bool(ocr_enabled)
        self._on_ocr_amount = on_ocr_amount
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 12, 8, 8)
        toolbar = QHBoxLayout()
        self.add_button = QPushButton("+ Anhang / Datei hinzufügen")
        self.add_button.setToolTip(
            "PDFs und Bilder werden beim Export oder Druck als nummerierte Seiten angefügt.")
        self.add_button.clicked.connect(self._hinzufuegen)
        toolbar.addWidget(self.add_button)
        self.mail_button = QPushButton("E-Mail hinzufügen …")
        self.mail_button.setProperty("class", "secondary")
        self.mail_button.setToolTip("E-Mail intern als Original oder ausdrücklich öffentlich als normale PDF-Anlage hinzufügen")
        self.mail_button.clicked.connect(self._mail_hinzufuegen)
        self.mail_button.setEnabled(getattr(parent, "app", None) is not None)
        self._mail_scope = None
        if getattr(parent, "app", None) is not None:
            from services.aerion_mail import scope
            self._mail_scope = scope(parent.app)
        toolbar.addWidget(self.mail_button)
        self.edit_button = QPushButton("Angaben bearbeiten")
        self.edit_button.clicked.connect(self._bearbeiten)
        toolbar.addWidget(self.edit_button)
        self.open_button = QPushButton("Datei öffnen")
        self.open_button.clicked.connect(self._oeffnen)
        toolbar.addWidget(self.open_button)
        self.ocr_button = QPushButton("Betrag erkennen (OCR)…")
        self.ocr_button.setToolTip("PDF-Text oder lokale Texterkennung; Übernahme nur nach Bestätigung")
        self.ocr_button.setVisible(self._ocr_enabled)
        self.ocr_button.clicked.connect(self._ocr_pruefen)
        toolbar.addWidget(self.ocr_button)
        self.remove_button = QPushButton("Entfernen")
        self.remove_button.clicked.connect(self._entfernen)
        toolbar.addWidget(self.remove_button)
        b_up = QPushButton("↑")
        b_up.setToolTip("Beleg im PDF nach vorne verschieben")
        b_up.clicked.connect(lambda: self._verschieben(-1))
        toolbar.addWidget(b_up)
        b_down = QPushButton("↓")
        b_down.setToolTip("Beleg im PDF nach hinten verschieben")
        b_down.clicked.connect(lambda: self._verschieben(1))
        toolbar.addWidget(b_down)
        toolbar.addStretch()
        lay.addLayout(toolbar)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Anlage", "Kostenart", "Beschreibung", "Datei"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(200)
        lay.addWidget(self.table, 1)
        self.info = QLabel()
        lay.addWidget(self.info)
        self._aktualisieren()

    def eintraege(self):
        return [dict(e) for e in self._eintraege]

    def _aktualisieren(self):
        from services.dokument_anhaenge import nummeriere_anhaenge
        self._eintraege = nummeriere_anhaenge(self._eintraege)
        self.table.setRowCount(len(self._eintraege))
        for row, entry in enumerate(self._eintraege):
            for col, value in enumerate((entry.get("belegnr", ""), entry.get("kategorie", ""),
                                         entry.get("bezeichnung", ""),
                                         ("Intern · " if ist_mailanlage(entry) else "Öffentlich · " if entry.get("mail_pdf") else "") + entry.get("name", ""))):
                self.table.setItem(row, col, QTableWidgetItem(str(value)))
        self.info.setText(f"{len(self._eintraege)} Anhang/Anhänge · Reihenfolge wie in der Liste")
        if self._on_change:
            self._on_change()

    def _ausgewaehlt(self):
        r = self.table.currentRow()
        return r if 0 <= r < len(self._eintraege) else None

    def _eingaben(self, start=None):
        start = start or {}
        dlg = QDialog(self)
        dlg.setWindowTitle("Anhang bearbeiten")
        layout = QVBoxLayout(dlg)
        form = QFormLayout()
        nr = QLabel(f"Beleg Nr. {start.get('belegnr') or len(self._eintraege) + 1}")
        kategorie = QComboBox()
        kategorie.addItems(["Keine Zuordnung", "Fahrt", "Übernachtung", "Verpflegung", "Bewirtung", "Sonstige"])
        if start.get("kategorie") in [kategorie.itemText(i) for i in range(kategorie.count())]:
            kategorie.setCurrentText(start["kategorie"])
        beschr = QLineEdit(str(start.get("bezeichnung", "")))
        form.addRow("Anlage:", nr)
        if not ist_mailanlage(start) and not start.get("mail_pdf"):
            form.addRow("Kostenart:", kategorie)
        form.addRow("Beschreibung:", beschr)
        layout.addLayout(form)
        row = QHBoxLayout()
        ok = QPushButton("Übernehmen")
        ok.clicked.connect(dlg.accept)
        cancel = QPushButton("Abbrechen")
        cancel.clicked.connect(dlg.reject)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(ok)
        layout.addLayout(row)
        if dlg.exec() != QDialog.Accepted:
            return None
        return {"kategorie": kategorie.currentText() if kategorie.currentIndex() and not ist_mailanlage(start) and not start.get("mail_pdf") else "",
                "bezeichnung": beschr.text().strip()}

    def _hinzufuegen(self):
        dateifilter = ("E-Mail (*.eml)" if self._nur_mail else
                       "Anlagen (PDF/Bilder/E-Mail) (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.webp *.bmp *.eml)")
        pfade, _ = QFileDialog.getOpenFileNames(self,"Anlagen hinzufügen","",dateifilter)
        if not pfade:
            return
        neu = []
        uebernahmen = []
        for p in pfade:
            try:
                eintrag = vorbereiten(p)
                if self._nur_mail and not ist_mailanlage(eintrag):
                    raise ValueError("Hier sind nur interne E-Mail-Anlagen möglich.")
                if ist_mailanlage(eintrag):
                    import base64
                    from pathlib import Path
                    from ui.mail_anhaenge import waehle_mailanlage
                    grund=self._mail_public_reason()
                    modus=waehle_mailanlage(self,oeffentlich_erlaubt=not grund,grund=grund)
                    if not modus:continue
                    if modus=="oeffentlich":
                        eintrag=self._mail_vormerken(base64.b64encode(Path(p).read_bytes()),Path(p).stem,modus)
                eintrag["belegnr"] = str(len(self._eintraege) + len(neu) + 1)
                if self._ocr_enabled and not ist_mailanlage(eintrag) and not eintrag.get("mail_pdf"):
                    # OCR beginnt unmittelbar nach Dateiauswahl; in derselben
                    # Maske stehen Belegnummer, Betragsvorschläge und Kostenart.
                    from ui.ocr_pruefung import OcrPruefdialog
                    dialog = OcrPruefdialog(
                        p, eintrag.get("kategorie", ""), self,
                        belegnr=eintrag["belegnr"])
                    if dialog.exec() != QDialog.Accepted or dialog.resultat is None:
                        continue
                    ergebnis = dialog.resultat
                    eintrag["kategorie"] = ergebnis["kategorie"]
                    if ergebnis["betrag"]:
                        eintrag["ocr_betrag_geprueft"] = ergebnis["betrag"]
                        eintrag["ocr_quelle"] = ergebnis["quelle"]
                        uebernahmen.append(eintrag)
                else:
                    angaben = self._eingaben(eintrag)
                    if angaben is None:
                        continue
                    eintrag.update(angaben)
                neu.append(eintrag)
            except Exception as exc:
                QMessageBox.warning(
                    self, "Anlage konnte nicht hinzugefügt werden",
                    f"{p}: {exc}")
        if neu:
            self._eintraege.extend(neu)
            self._aktualisieren()
            if self._on_ocr_amount:
                for eintrag in uebernahmen:
                    self._on_ocr_amount(dict(eintrag))

    def _editor_owner(self):
        editor=self.parentWidget()
        while editor and not getattr(editor,"app",None):
            editor=editor.parentWidget()
        return editor

    def _mail_public_reason(self):
        from ui.mail_anhaenge import oeffentlich_grund
        editor=self._editor_owner()
        if self._nur_mail or getattr(editor,"_vertragsmodus",False):
            return "Diese Vertragsakte unterstützt hier nur interne Mailanlagen."
        rec=getattr(editor,"rec",None)
        if rec:return oeffentlich_grund(rec)
        typ=getattr(editor,"typ",None)
        return oeffentlich_grund({"typ":typ}) if typ else ""

    def _mail_vormerken(self,raw,subject,modus):
        import tempfile
        from ui.mail_anhaenge import vorbereitete_mail,vorbereitete_mail_pdf
        if modus not in ("intern","oeffentlich"):raise ValueError("Ungültige Sichtbarkeit der Mailanlage")
        if modus=="oeffentlich" and (grund:=self._mail_public_reason()):raise ValueError(grund)
        if not hasattr(self,"_mail_temp"):
            self._mail_temp=tempfile.TemporaryDirectory(prefix="sortware-mailanlage-")
            self.destroyed.connect(lambda *_, t=self._mail_temp:t.cleanup())
        fn=vorbereitete_mail_pdf if modus=="oeffentlich" else vorbereitete_mail
        return fn(raw,self._mail_temp.name,subject)

    def mail_roh_hinzufuegen(self,raw,subject,modus):
        """Explizit gewählte Mail in regulärer Anlagenliste vormerken, noch nicht speichern."""
        entry=self._mail_vormerken(raw,subject,modus)
        entry["belegnr"]=str(len(self._eintraege)+1)
        self._eintraege.append(entry);self._aktualisieren()
        self.table.selectRow(len(self._eintraege)-1)

    def _mail_hinzufuegen(self):
        from services import aerion_mail as mail
        from ui.mail_anhaenge import mail_auswaehlen,waehle_mailanlage
        editor=self._editor_owner()
        app=getattr(editor,"app",None);scope=self._mail_scope
        if not app or not scope or mail.scope(app)!=scope or not mail.darf(app,"akt_mail_lesen"):
            QMessageBox.warning(self,"E-Mail hinzufügen","Mailzugriff ist für dieses Firmenprofil nicht verfügbar.");return
        if getattr(editor,"_reisevertragsmodus",False):return
        wahl=mail_auswaehlen(app,scope,self)
        if not wahl:return
        if mail.scope(app)!=scope or not mail.darf(app,"akt_mail_lesen"):return
        grund=self._mail_public_reason()
        modus=waehle_mailanlage(self,oeffentlich_erlaubt=not grund,grund=grund)
        if not modus or mail.scope(app)!=scope or not mail.darf(app,"akt_mail_lesen"):return
        try:self.mail_roh_hinzufuegen(wahl[0],wahl[1],modus)
        except (ValueError,OSError) as exc:QMessageBox.warning(self,"E-Mail hinzufügen",str(exc))

    def _bearbeiten(self):
        idx = self._ausgewaehlt()
        if idx is None:
            return
        eingaben = self._eingaben(self._eintraege[idx])
        if eingaben is not None:
            self._eintraege[idx].update(eingaben)
            self._aktualisieren()

    def _entfernen(self):
        idx = self._ausgewaehlt()
        if idx is None:
            return
        # Keine persistierte Datei unmittelbar löschen: ältere Belegstände
        # können weiterhin auf sie verweisen.
        self._eintraege.pop(idx)
        self._aktualisieren()

    def _verschieben(self, richtung):
        idx = self._ausgewaehlt()
        if idx is None or not 0 <= idx + richtung < len(self._eintraege):
            return
        neu = idx + richtung
        self._eintraege[idx], self._eintraege[neu] = self._eintraege[neu], self._eintraege[idx]
        self._aktualisieren()
        self.table.selectRow(neu)

    def _oeffnen(self):
        idx = self._ausgewaehlt()
        if idx is None:
            return
        try:
            entry = self._eintraege[idx]
            pfad = entry.get("quelle") or str(_safe_path(entry))
            if ist_mailanlage(entry):
                from ui.mail_anhaenge import mail_anzeigen
                mail_anzeigen(self,pfad)
            else:
                from ui.dokument_editor import _datei_oeffnen
                _datei_oeffnen(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Datei öffnen", str(exc))

    def _ocr_pruefen(self):
        if not self._ocr_enabled:
            return
        index = self._ausgewaehlt()
        if index is None:
            QMessageBox.information(self, "OCR", "Bitte zuerst einen Anhang auswählen.")
            return
        eintrag = self._eintraege[index]
        if ist_mailanlage(eintrag) or eintrag.get("mail_pdf"):
            QMessageBox.information(self,"OCR","E-Mail-Anlagen werden nicht als Kostenbelege ausgewertet.");return
        try:
            pfad = eintrag.get("quelle") or str(_safe_path(eintrag))
            from ui.ocr_pruefung import OcrPruefdialog
            dlg = OcrPruefdialog(
                pfad, eintrag.get("kategorie", ""), self,
                belegnr=eintrag.get("belegnr", index + 1))
            if dlg.exec() != QDialog.Accepted or dlg.resultat is None:
                return
            eintrag["kategorie"] = dlg.resultat["kategorie"]
            eintrag["ocr_betrag_geprueft"] = dlg.resultat["betrag"]
            eintrag["ocr_quelle"] = dlg.resultat["quelle"]
            self._aktualisieren()
            self.table.selectRow(index)
            if self._on_ocr_amount:
                self._on_ocr_amount(dict(eintrag))
        except Exception as exc:
            QMessageBox.warning(self, "OCR", str(exc))
