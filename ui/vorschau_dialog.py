"""Vorschau-Dialog: öffnet sich beim Doppelklick auf ein Dokument in der
Übersicht. Zeigt das gerenderte PDF, bietet Bearbeiten (öffnet den
DokumentEditor), Drucken, PDF-Export."""
import os
import tempfile

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QWidget,
                               QMessageBox)

from ui.sizing import fit_to_screen
from ui.pdf_render import render_seiten
from ui.preview_scaling import PreviewScaleCache, pdf_seiten_im_speicher_erlaubt


class VorschauDialog(QDialog):
    def __init__(self, app, rec, parent=None, *, festes_pdf=None, pdf_aktionen=None, titel=None):
        """A fixed PDF uses the same viewer without order-specific rendering/actions."""
        super().__init__(parent)
        self.app = app
        self.rec = rec
        self.bearbeiten_gewuenscht = False
        from core.beleg_vorschau_optionen import vorschau_optionen
        self._festes_pdf = festes_pdf
        self._pdf_aktionen = pdf_aktionen or {}
        self._ansichten = ({"standard": "pdf", "pdf": True, "bon": False}
                           if festes_pdf is not None else vorschau_optionen(rec))
        self._modus = self._ansichten["standard"]
        self._pdf_originale = []
        self._scale_cache = PreviewScaleCache(max_entries=6)
        self._gemerkte_pdf_seiten = None
        from services.vorschau_rendering import BegrenzterByteCache
        self._bon_vorschau_cache = BegrenzterByteCache(
            max_eintraege=3, max_bytes=8_000_000)
        self._letzte_pdf_breite = None
        self._letzte_bon_breite = None
        self.setWindowTitle(titel or f"{rec.get('typ', '')} "
                            f"{rec.get('rechnungsnummer', '')} – Vorschau")
        fit_to_screen(self, 760, 860, min_w=620, min_h=520)
        self.setModal(True)
        lay = QVBoxLayout(self)

        brow = QHBoxLayout()
        b_edit = QPushButton("Bearbeiten")
        self._b_edit = b_edit
        b_edit.clicked.connect(self._bearbeiten)
        if festes_pdf is not None and not self._pdf_aktionen.get("bearbeiten"):
            b_edit.setEnabled(False)
            b_edit.setToolTip("Archivierte Mahnungen sind nicht bearbeitbar." if rec.get("typ") == "Mahnung"
                              else "Nur ein bearbeitbarer Vertragsentwurf kann hier geändert werden.")
        if rec.get("status") in ("storniert", "abgebrochen") \
                or rec.get("typ") in ("Storno", "Abbruch"):
            b_edit.setEnabled(False)
            b_edit.setToolTip("Stornierte/abgebrochene Belege sind "
                              "nicht bearbeitbar.")
        from core.sammelrechnung import ist_sammelbeleg
        if ist_sammelbeleg(rec):
            b_edit.setEnabled(False);b_edit.setToolTip("Sammelbeleg – bitte Originalbelege bearbeiten.")
        if rec.get("rueckzahlung_fuer_id"):
            b_edit.setEnabled(False);b_edit.setToolTip("Rückzahlung in der Zahlungsverwaltung bearbeiten.")
        b_print = QPushButton("Drucken")
        b_print.setProperty("class", "secondary")
        b_print.clicked.connect(self._aktuelle_ansicht_drucken)
        self._b_print = b_print
        b_bon = QPushButton("Bon drucken")
        b_bon.setProperty("class", "secondary")
        b_bon.clicked.connect(lambda: app.print_bon_for_record(self.rec))
        self._b_bon = b_bon
        b_pdf = QPushButton("PDF exportieren")
        b_pdf.setProperty("class", "secondary")
        self._b_pdf = b_pdf
        if festes_pdf is not None:
            b_print.setEnabled(bool(self._pdf_aktionen.get("drucken")))
            b_pdf.setEnabled(bool(self._pdf_aktionen.get("exportieren")))
            b_pdf.clicked.connect(lambda: self._pdf_aktionen.get("exportieren", lambda: None)())
        else:
            from core.doktypen import doktyp
            if rec.get("bon_only") or doktyp(rec.get("typ", "")).get("bon_only"):
                b_pdf.hide()
            b_pdf.clicked.connect(lambda: app.export_record_pdf(self.rec))
        for b in (b_edit, b_print, b_bon, b_pdf):
            brow.addWidget(b)
        if rec.get("id") and festes_pdf is None:
            from services import aerion_mail as mail,akten_mailanlagen
            if akten_mailanlagen.ziel(app,mail.scope(app),"beleg",rec["id"]) is not None:
                from ui.aerion_layout import mail_icon_button
                from ui.akten_mailanlagen import oeffnen
                brow.addWidget(mail_icon_button("paperclip","Interne Mailanlagen",self,
                    lambda:oeffnen(app,"beleg",rec["id"],self)))
        quelle = rec.get("import_quelle") or {}
        if quelle.get("datei"):
            from pathlib import Path
            from core.storage import data_dir
            root = Path(data_dir()).resolve()
            original = (root / quelle["datei"]).resolve()
            if original.is_relative_to(root / "importe") and original.is_file():
                b_original = QPushButton("Import-Original öffnen")
                b_original.clicked.connect(lambda: app._open_file(str(original)))
                brow.addWidget(b_original)
        brow.addStretch()
        # Ansicht rechts oben, standardmäßig nach der Typkonfiguration.
        self._modus_buttons = {}
        if self._ansichten["pdf"] and self._ansichten["bon"]:
            for caption, modus in (("PDF", "pdf"), ("Bon", "bon")):
                button = QPushButton(caption)
                button.setCheckable(True)
                button.setChecked(self._modus == modus)
                button.clicked.connect(lambda _checked=False, m=modus: self._ansicht_wechseln(m))
                brow.addWidget(button)
                self._modus_buttons[modus] = button
        # NEU: Fertigstellen rechts oben (nur bei Entwurf-Bestellungen)
        nr = rec.get("rechnungsnummer") if rec.get("typ") == "Bestellung" \
            else rec.get("bestellnr")
        best = next((r for r in app.belege_records
                     if r.get("typ") == "Bestellung"
                     and r.get("rechnungsnummer") == nr), None) \
            if nr else None
        if best is not None and best.get("entwurf"):
            b_fertig = QPushButton("Fertigstellen")
            b_fertig.clicked.connect(self._fertigstellen)
            self._best = best
            brow.addWidget(b_fertig)
        self._b_feste_ausgabe = None
        if festes_pdf is not None and self._pdf_aktionen.get("ausgabe"):
            self._b_feste_ausgabe = QPushButton("Geprüfte PDF-Fassung ausgeben")
            self._b_feste_ausgabe.setAutoDefault(False)
            self._b_feste_ausgabe.clicked.connect(self.accept)
            brow.addWidget(self._b_feste_ausgabe)
        b_close = QPushButton("Abbrechen" if self._b_feste_ausgabe else "Schließen")
        b_close.setProperty("class", "danger")
        b_close.clicked.connect(self.reject if self._b_feste_ausgabe else self.accept)
        if self._b_feste_ausgabe:
            b_close.setDefault(True)
        brow.addWidget(b_close)
        lay.addLayout(brow)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        host = QWidget()
        self.pages = QVBoxLayout(host)
        self.pages.setContentsMargins(8, 8, 8, 8)
        self.pages.setSpacing(12)
        self.pages.setAlignment(Qt.AlignHCenter)
        self.scroll.setWidget(host)
        lay.addWidget(self.scroll, 1)
        pager = QHBoxLayout()
        self._vorher = QPushButton("◀ Vorherige Seite")
        self._vorher.clicked.connect(lambda: self._seite_waehlen(self._page_num - 1))
        self._seiten_info = QLabel("Seite 0 von 0")
        self._naechste = QPushButton("Nächste Seite ▶")
        self._naechste.clicked.connect(lambda: self._seite_waehlen(self._page_num + 1))
        pager.addStretch()
        pager.addWidget(self._vorher)
        pager.addWidget(self._seiten_info)
        pager.addWidget(self._naechste)
        pager.addStretch()
        lay.addLayout(pager)
        self._page_num = 0
        self._page_widgets = []
        self._render()

    def _aktuelle_ansicht_drucken(self):
        if self._festes_pdf is not None:
            return self._pdf_aktionen.get("drucken", lambda: None)()
        if self._modus == "bon":
            return self.app.print_bon_for_record(self.rec)
        # Die allgemeine print_record-Weiche routet POS-Quittungen an
        # den Bon-Drucker. Hier ist explizit die PDF-Ausgabe gemeint.
        from core.pos_quittung import ist_pos_bon
        if ist_pos_bon(self.rec):
            pdf = self.app.pdf_service.build_temp_pdf(self.rec)
            return self.app.druck_service._print_pdf_native(pdf)
        return self.app.print_record(self.rec)

    def _ansicht_wechseln(self, modus):
        if modus == self._modus or not self._ansichten.get(modus):
            return
        self._modus = modus
        for key, button in self._modus_buttons.items():
            button.setChecked(key == modus)
        self._render()

    def _ansicht_leeren(self):
        # Die Dialoginstanz bleibt bestehen, beim Umschalten dürfen keine
        # Pixmaps/Labels der vorherigen Ausgabe in der Ansicht verbleiben.
        self._page_widgets.clear()
        self._pdf_originale.clear()
        self._scale_cache.clear()
        self._letzte_pdf_breite = None
        self._letzte_bon_breite = None
        # Nur eigens erzeugte Temp-Dateien entfernen, keine PDF-Cachefiles.
        old_file = getattr(self, "_tmp", None)
        if old_file and getattr(self, "_tmp_eigen", False):
            try:
                os.unlink(old_file)
            except OSError:
                pass
        self._tmp = None
        self._tmp_eigen = False
        self._bon_original = None
        self._bon_label = None
        while self.pages.count():
            item = self.pages.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._page_num = 0

    def _pdf_vorschau_anpassen(self):
        if not self._pdf_originale:
            return
        breite = max(120, self.scroll.viewport().width() - 30)
        if breite == self._letzte_pdf_breite:
            return
        self._letzte_pdf_breite = breite
        for original, widget in zip(self._pdf_originale, self._page_widgets):
            pix = self._scale_cache.scaled(
                original, breite, Qt.TransformationMode.SmoothTransformation)
            widget.setPixmap(pix)
            widget.setFixedSize(pix.width()+2, pix.height()+2)

    def _fertigstellen(self):
        tab = getattr(self.app, "uebersicht_tab", None)
        if tab is not None:
            tab.bestellung_fertig_for(self._best)
        self.accept()

    def _render(self):
        self._ansicht_leeren()
        self._b_print.setText("Bon drucken" if self._modus == "bon" else "PDF drucken")
        self._b_bon.setVisible(self._modus != "bon" and self._ansichten.get("bon", False))
        if self._festes_pdf is not None:
            pics, fehler = render_seiten(self._festes_pdf, breite=680)
            if fehler or not pics:
                self.pages.addWidget(QLabel(fehler or "Keine PDF-Seiten verfügbar."))
                self._seite_waehlen(0)
                if self._b_feste_ausgabe:
                    self._b_feste_ausgabe.setEnabled(False)
                return
            self._pdf_bilder_anzeigen(pics)
            self.scroll.viewport().installEventFilter(self)
            return
        if self._modus == "bon":
            from services.vorschau_rendering import bon_png_fuer_record
            try:
                png = bon_png_fuer_record(
                    self.rec, cache=self._bon_vorschau_cache)
                pm = QPixmap()
                if not pm.loadFromData(png, "PNG"):
                    raise ValueError("Der Bondruck konnte nicht gerendert werden.")
                # Display at 1:1 paper aspect ratio, only scale down when the
                # viewport is narrower; never stretch to the whole dialog.
                self._bon_original = pm
                self._bon_label = QLabel()
                self._bon_label.setAlignment(Qt.AlignCenter)
                self._bon_label.setStyleSheet("background:#303030; color:white; padding:4px;")
                self.pages.addWidget(self._bon_label, 0, Qt.AlignHCenter)
                self._page_widgets.append(self._bon_label)
                self._bon_vorschau_anpassen()
                self.scroll.viewport().installEventFilter(self)
                self._seite_waehlen(0)
            except Exception as exc:
                fehler = QLabel(f"Bon-Druckbild nicht verfügbar: {exc}")
                fehler.setStyleSheet("background:#303030;color:white;padding:12px;")
                self.pages.addWidget(fehler)
                self._seite_waehlen(0)
            return
        # Der Wechsel PDF -> Bon -> PDF ist eine reine Ansichtsaktion.
        # Bereits gerasterte kleine PDFs nicht erneut exportieren/konvertieren.
        if self._gemerkte_pdf_seiten is not None:
            self._pdf_bilder_anzeigen(self._gemerkte_pdf_seiten)
            return
        fd, tmp = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        try:
            from services.vorschau_rendering import gespeichertes_pdf_fuer_vorschau
            ergebnis = gespeichertes_pdf_fuer_vorschau(self.app, self.rec, tmp)
        except Exception as exc:
            self.pages.addWidget(QLabel(f"PDF-Fehler: {exc}"))
            return
        self._pdf_anzeigen(ergebnis.pfad, temp=ergebnis.temporaer)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            if getattr(self, '_bon_original', None) is not None:
                self._bon_vorschau_anpassen()
            else:
                self._pdf_vorschau_anpassen()
        return super().eventFilter(obj, event)

    def _bon_vorschau_anpassen(self):
        pm = getattr(self, '_bon_original', None)
        if pm is None or pm.isNull():
            return
        breite = max(100, self.scroll.viewport().width() - 48)
        if breite == self._letzte_bon_breite:
            return
        self._letzte_bon_breite = breite
        shown = self._scale_cache.scaled(pm, breite, Qt.FastTransformation)
        self._bon_label.setPixmap(shown)
        self._bon_label.setFixedSize(shown.width()+8, shown.height()+8)

    def _pdf_anzeigen(self, pfad, *, temp=False):
        """PDF-Datei seitenweise in den Dialog rendern."""
        pics, fehler = render_seiten(pfad, breite=680)
        if fehler:
            # Eine fehlgeschlagene Vorschau darf keine temporären PDFs
            # ansammeln. Cache- und Originaldateien bleiben unangetastet.
            if temp:
                try:
                    os.unlink(pfad)
                except OSError:
                    pass
            self.pages.addWidget(QLabel(fehler))
            return
        if pdf_seiten_im_speicher_erlaubt(pics):
            self._gemerkte_pdf_seiten = tuple(pics)
        self._pdf_bilder_anzeigen(pics)
        self._tmp = pfad
        self._tmp_eigen = temp

    def _pdf_bilder_anzeigen(self, bilder):
        """Gemeinsamer Aufbau fuer frische und erneut verwendete PDF-Seiten."""
        for qpm in bilder:
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("background: white; border: 1px solid #3c3c3c;")
            self.pages.addWidget(lbl, 0, Qt.AlignHCenter)
            self._page_widgets.append(lbl)
            self._pdf_originale.append(qpm)
        self._pdf_vorschau_anpassen()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self, self._pdf_vorschau_anpassen)
        self._seite_waehlen(0)

    def _seite_waehlen(self, n):
        count = len(self._page_widgets)
        self._page_num = min(max(0, n), max(count - 1, 0))
        self._seiten_info.setText(f"Seite {self._page_num + 1} von {count}" if count else "Keine Seiten")
        self._vorher.setEnabled(self._page_num > 0)
        self._naechste.setEnabled(self._page_num < count - 1)
        if count:
            self.scroll.ensureWidgetVisible(self._page_widgets[self._page_num], 0, 0)

    def done(self, result):
        self.scroll.viewport().removeEventFilter(self)
        self._gemerkte_pdf_seiten = None
        self._bon_vorschau_cache.clear()
        self._ansicht_leeren()
        super().done(result)

    def _bearbeiten(self):
        if self._festes_pdf is not None:
            if self._pdf_aktionen.get("bearbeiten"):
                self.bearbeiten_gewuenscht = True
                self.reject()
            return

        def vor_editor():
            self.bearbeiten_gewuenscht = True
            self.accept()

        beleg_bearbeiten(self.app, self.rec, self.parent(), vor_editor=vor_editor)


def beleg_bearbeiten(app, record, parent, *, vor_editor=None, editor_vorbereiten=None):
    from core.doktypen import doktyp
    from core.sammelrechnung import ist_sammelbeleg
    if record.get("rueckzahlung_fuer_id"):
        QMessageBox.information(parent, "Rückzahlung", "Interne Rückzahlungsbelege bitte in der Zahlungsverwaltung bearbeiten.")
        return False
    if ist_sammelbeleg(record):
        QMessageBox.information(parent,"Sammelbeleg","Sammelbelege sind keine eigenständig bearbeitbaren Rechnungen. Bitte die Originalbelege verwenden.")
        return False
    typ = record.get("typ", "")
    cfg = doktyp(typ)
    bestellnr = record.get("bestellnr")
    auftragsentwurf = bool(bestellnr and any(
        beleg.get("typ") == "Bestellung" and beleg.get("rechnungsnummer") == bestellnr
        and beleg.get("entwurf")
        for beleg in getattr(app, "belege_records", ())
    ))
    entwurf = bool(record.get("entwurf") or record.get("status") == "entwurf" or auftragsentwurf)
    folgen = []
    if not entwurf:
        if typ != "Rechnung" and cfg.get("bearbeiten_storno_pflicht"):
            folgen.append("Beim Speichern wird das Original storniert und ein Beleg mit neuer Nummer erstellt.")
        if typ == "Rechnung" or cfg.get("aenderungsdokument_erstellen"):
            folgen.append("Beim Speichern wird zusätzlich ein Änderungsdokument erstellt.")
    if folgen and QMessageBox.question(
            parent, "Bearbeiten", "\n".join(folgen) + "\nFortfahren?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return False
    if vor_editor:
        vor_editor()
    from ui.dokument_editor import DokumentEditor
    editor = DokumentEditor(app, record.get("typ"), rec=record, parent=parent)
    if editor_vorbereiten is not None:
        try: bereit = editor_vorbereiten(editor)
        except Exception:
            editor.deleteLater()
            raise
        if not bereit:
            editor.deleteLater()
            return False
    editor.exec()
    return True
