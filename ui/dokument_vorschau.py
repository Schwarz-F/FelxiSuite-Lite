"""Vorschaudienste des DokumentEditors.

PDF- und Word-Vorschau sowie Bon-/Textvorschau sind als Mixin aus dem
monolithischen Editor ausgelagert. GUI rendert nicht selbst; die
qt-unabhaengigen Dienste und der separate Word-Worker erhalten die
bestehenden Generationszaehler, Ausgabe- und Exportpfade.
"""
import os
from datetime import datetime

from PySide6.QtCore import QTimer, Qt


class DokumentVorschauMixin:
    """Wiederverwendbare Vorschau-Methoden fuer den Belegeditor."""

    def _render_pdf_preview(self):
        if getattr(self, "_reiseplanungs_host", None) is not None:
            self._reiseplanungs_host._reisevertrag_preview()
            return
        if getattr(self, "_vertragsmodus", False):
            if self._reisevertragsmodus:
                self._reisevertrag_preview()
            else:
                self._vertrags_preview()
            return
        if getattr(self, "_embedded_designer", False):
            from ui.embedded_designer import sync_designer
            sync_designer(self)
            return
        """Vorschau über DIESELBE Ausgabe wie Export/Druck/Mail — je
        Dokumenttyp folgt sie der Engine des Typs:

        - 'reportlab': das PDF wird direkt gezeichnet (kein DOCX, keine
          Word-/LibreOffice-Konvertierung),
        - 'Word': dieselbe DOCX wie beim Export; der Dispatcher baut sie
          synchron (schnell, kein Word), die Konvertierung läuft im
          Hintergrund-Thread.

        Beide Wege bleiben strikt getrennt: beim Umschalten des Typs
        wandert kein anderer Beleg ungefragt in die falsche Ausgabe."""
        if (getattr(self, "cfg", None) or {}).get("bon_only"):
            self._update_bon_preview()
            return
        from services.pdf_service import _engine
        engine_record = {"typ": self.typ, "beleg_richtung":"eingang" if self._rechnung_ist_eingang() else "ausgang"}
        if self.typ == "Bestellung" and getattr(self, "auftragsart", None) is not None:
            engine_record["auftragsart"] = self.auftragsart.currentText()
        if _engine(engine_record) == "reportlab":
            self._render_pdf_preview_reportlab()
            return
        # Word-Snapshots vorbereiten, schwere Konvertierung bleibt im Worker.
        from services.word_vorschau_rendering import word_vorschau_vorbereiten
        try:
            pseudo = self._pseudo_record()
            vp = getattr(self, "_word_layout_pfad", None)
            if not vp:
                try:
                    from services.word_import import word_version_pfad
                    vp = word_version_pfad({
                        "typ": self.typ,
                        "rechnungsnummer": self.e_nummer.text().strip()})
                except Exception:
                    vp = None
            if vp and os.path.isfile(vp):
                pseudo["word_layout_pfad"] = vp
            ergebnis = word_vorschau_vorbereiten(
                self.app, pseudo, self._aktive_formular_cfg(),
                vorlagenpfad=vp,
                verzeichnis=getattr(self, "_preview_docx_verzeichnis", None),
                behalten=(getattr(self, '_preview_inflight_docx', None),
                          getattr(self, '_preview_pending_docx', None)))
            self._preview_docx_verzeichnis = ergebnis.verzeichnis
            docx = ergebnis.docx_pfad
        except Exception as exc:
            sb = getattr(self.app, "statusBar", lambda: None)()
            if sb is not None:
                sb.showMessage(f"Vorschau-Fehler: {exc}", 5000)
            return
        # Kein synchroner Word-COM-Reparaturdialog auf dem GUI-Thread.
        # Der bestehende Hintergrundworker übernimmt die Konvertierung.
        if self._vorschau_docx_starten(docx):
            return
        sb = getattr(self.app, "statusBar", lambda: None)()
        if sb is not None:
            sb.showMessage(
                "Vorschau: PDF-Konvertierung nicht verfügbar "
                "(Word/LibreOffice fehlt oder Word-Verbindung defekt — "
                "im Tab 'Dokumente' reparierbar).", 8000)

    def _render_pdf_preview_reportlab(self):
        """Vorschau für reportlab-Typen: DERSELBE Builder wie beim
        Export zeichnet das PDF sofort — ohne DOCX und ohne externe
        Konvertierung, damit hier nie ein Word-Weg mitläuft."""
        from services.vorschau_rendering import (
            BegrenzterByteCache, reportlab_signatur, reportlab_vorschau_pdf)
        pdf = None
        try:
            record = self._pseudo_record()
            cfg = getattr(self, "_aktive_formular_cfg", lambda: {})()
            signature = reportlab_signatur(
                record, cfg, typ=getattr(self, "typ", record.get("typ", "")),
                firma=getattr(self.app, "get_company_data", lambda: {})(),
                fusszeile=getattr(self.app, "get_footer_text", lambda: "")())
            alt = getattr(self, "_tmp_preview_pdf", None)
            if (signature == getattr(self, "_preview_reportlab_signature", None)
                    and alt and os.path.isfile(alt)):
                return
            cache = getattr(self, "_reportlab_preview_cache", None)
            if not isinstance(cache, BegrenzterByteCache):
                cache = self._reportlab_preview_cache = BegrenzterByteCache()
            ergebnis = reportlab_vorschau_pdf(
                self.app, record, signature, cache=cache)
            pdf, raw = ergebnis.pfad, ergebnis.roh_pdf
        except Exception as exc:
            sb = getattr(self.app, "statusBar", lambda: None)()
            if sb is not None:
                sb.showMessage(f"Vorschau-Fehler: {exc}", 4000)
            return
        # Einen Snapshot erst als gueltig vermerken, nachdem er in der
        # Vorschau geladen wurde. Sonst bleibt nach einem QtPdf-Fehler
        # die Signatur als Cache-Treffer bestehen und die Vorschau leer.
        vorher = getattr(self, "_tmp_preview_pdf", None)
        self._preview_anhaenge_fehler=False
        if getattr(self, "_pdf_doc", None) is not None:
            try:
                if getattr(self, '_pdf_raster', False):
                    # macOS: PDF ohne QPdfView/QBuffer unmittelbar aus der
                    # fertigen ReportLab-Datei darstellen.
                    self._pdf_doc.load(self._preview_mit_anhaengen(pdf))
                elif not record.get("anhaenge") and not (
                        hasattr(self, "anhaenge_editor") and self.anhaenge_editor.eintraege()):
                    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
                    # QtPdf reads directly from memory. Keep the device alive
                    # until the document is closed or replaced.
                    self._pdf_doc.close()
                    old_buffer = getattr(self, "_reportlab_preview_buffer", None)
                    buffer = QBuffer(self)
                    buffer.setData(QByteArray(raw))
                    buffer.open(QIODevice.ReadOnly)
                    self._reportlab_preview_buffer = buffer
                    self._pdf_doc.load(buffer)
                    if old_buffer is not None:
                        old_buffer.deleteLater()
                else:
                    self._pdf_doc.load(self._preview_mit_anhaengen(pdf))
            except Exception as exc:
                sb = getattr(self.app, "statusBar", lambda: None)()
                if sb is not None:
                    sb.showMessage(f"Vorschau-Fehler: {exc}", 4000)
                # Fehlgeschlagene Snapshots nicht liegen lassen. Die alte
                # Referenz bleibt fuer einen spaeteren erneuten Versuch da.
                if pdf and pdf != vorher:
                    try:
                        os.unlink(pdf)
                    except OSError:
                        pass
                return
        elif getattr(self, "preview", None) is not None:
            self.preview.setPlainText(
                f"[reportlab-Vorschau: {os.path.basename(pdf)}]")
        self._tmp_preview_pdf = pdf
        self._preview_reportlab_signature = (None if getattr(self,"_preview_anhaenge_fehler",False) else signature)
        # Alte Vorschaudatei nicht anhäufen
        if vorher and vorher != pdf and os.path.isfile(vorher):
            try:
                os.remove(vorher)
            except OSError:
                pass

    def _preview_mit_anhaengen(self, basis_pdf):
        """Mehrseitige Vorschau mit Anlagen; Basis-PDF/Word-Cache unverändert."""
        eintraege = (self.anhaenge_editor.eintraege()
                     if hasattr(self, "anhaenge_editor") else [])
        from services.dokument_anhaenge import pdf_mit_anhaengen, pdf_anlagen
        self._preview_anhaenge_fehler=False
        if not pdf_anlagen(eintraege):
            return basis_pdf
        try:
            neu = pdf_mit_anhaengen(basis_pdf, eintraege)
        except Exception as exc:
            self._preview_anhaenge_fehler=True
            bar = getattr(self.app, "statusBar", lambda: None)()
            if bar is not None:
                bar.showMessage(f"Anlagenvorschau unvollständig: {exc}", 8000)
            return basis_pdf
        alt = getattr(self, "_preview_anhang_pdf", None)
        self._preview_anhang_pdf = neu
        # Nach Laden darf der vorherige PDF-Preview-Snapshot weg.
        if alt and alt != neu:
            try:
                os.unlink(alt)
            except OSError:
                pass
        return neu

    # -------------------------------------- Vorschau über Word-Vorlage
    _docx_prev_gen = 0          # Generationen-Zähler (nur neueste laden)
    _docx_prev_lauf = None      # (thread, worker) des aktiven Laufs

    def _vorschau_docx_starten(self, docx):
        """Die gegebene (vom Dispatcher gebaute) DOCX im Hintergrund
        nach PDF konvertieren und in die Vorschau laden. Rückgabe
        False, wenn kein Konverter verfügbar ist."""
        if getattr(self, "_vertragsmodus", False):
            return False
        import tempfile
        from services.docx2pdf import konvertierer_art, _cache_pfad
        # Auch ohne Word oder LibreOffice darf die PDF-Vorschau auf macOS
        # nicht leer bleiben. Nur für die Ansicht gibt es in diesem Fall
        # eine angenäherte ReportLab-DOCX-Konvertierung.
        _keine_office_engine = not bool(konvertierer_art())
        # Keine temporäre Datei anlegen, bevor der Cache geprüft wurde.
        # Früher blieben bei jedem Cache-Hit leere .pdf-Dateien zurück.
        # Cache-Treffer? Dann ohne Word sofort anzeigen (die PDF-Datei
        # muss danach erhalten bleiben — also kopieren statt verschieben).
        cache = _cache_pfad(docx)
        if cache and os.path.exists(cache):
            try:
                # Ein früherer, noch laufender Auftrag darf den Treffer
                # später nicht mit einer veralteten Vorschau überschreiben.
                self._docx_prev_gen += 1
                self._preview_pending_docx = None
                self._pdf_doc.load(self._preview_mit_anhaengen(cache))
                self._tmp_preview_pdf = None
                return True
            except Exception:
                pass                                  # Konvertierung nehmen
        # Es darf je Dokumenteditor nur EINE schwere Word/LibreOffice-
        # Konvertierung gleichzeitig laufen. Zwischenstände verwerfen:
        # Nach deren Ende wird ausschließlich die neueste DOCX gestartet.
        # Besonders auf macOS verhindert das LibreOffice-Prozessstapel
        # durch einzelne Tastendrücke.
        if getattr(self, "_preview_inflight_docx", None):
            self._preview_pending_docx = docx
            self._docx_prev_gen += 1
            return True
        fd, pdf = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        self._docx_prev_gen += 1
        gen = self._docx_prev_gen
        self._preview_inflight_docx = docx

        # Alter Lauf darf weiterlaufen, sein Ergebnis wird ignoriert
        # (Generations-Check); Referenzen halten gegen GC.
        from PySide6.QtCore import QThread
        from ui.word_vorschau_worker import WordVorschauWorker

        try:
            from PySide6.QtWidgets import QApplication
            # Ein Dialog kann geschlossen werden, während Word noch rechnet.
            # Der Thread gehört deshalb zur langlebigen QApplication.
            owner = QApplication.instance()
            thread = QThread(owner)
            if not hasattr(owner, "_sortware_preview_threads"):
                owner._sortware_preview_threads = {}
            worker = WordVorschauWorker(
                docx, pdf, office_verfuegbar=not _keine_office_engine)
            owner._sortware_preview_threads[thread] = worker
            worker.moveToThread(thread)
            thread.started.connect(worker.run)

            def _empfang(ok):
                try:
                    from shiboken6 import isValid
                    if not isValid(self) or not self.isVisible():
                        return
                    if gen == self._docx_prev_gen and ok:
                        self._pdf_doc.load(self._preview_mit_anhaengen(pdf))
                        self._tmp_preview_pdf = pdf
                        if getattr(worker, '_angenahert', False):
                            sb = getattr(self.app, 'statusBar', lambda: None)()
                            if sb is not None:
                                sb.showMessage(
                                    'Word-Vorschau angenähert dargestellt; ' 
                                    'für originalgetreue PDF-Ausgabe Word oder LibreOffice verwenden.',
                                    8000)
                    elif gen == self._docx_prev_gen and not ok:
                        sb = getattr(self.app, "statusBar",
                                     lambda: None)()
                        if sb is not None:
                            sb.showMessage(
                                "Vorschau der Word-Vorlage fehl-"
                                "geschlagen — Standard-Layout angezeigt.",
                                6000)
                finally:
                    # Alte oder fehlgeschlagene Vorschauen nicht liegen lassen.
                    # Bei erfolgreichem Laden bleibt die PDF-Datei erhalten.
                    if not ok or gen != self._docx_prev_gen:
                        try:
                            os.unlink(pdf)
                        except OSError:
                            pass

            # Thread unabhängig von _empfang (GUI-Dialog) zuverlässig beenden.
            worker.fertig.connect(thread.quit)
            worker.fertig.connect(_empfang)
            thread.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(
                lambda t=thread, o=owner: o._sortware_preview_threads.pop(t, None))

            def _aufgeraeumt(t=thread):
                if getattr(self, "_preview_inflight_docx", None) == docx:
                    self._preview_inflight_docx = None
                # Referenz lösen, bevor deleteLater das C++-Objekt
                # zerstört (spätere isRunning()-Abfragen sonst Crash).
                if self._docx_prev_lauf and self._docx_prev_lauf[0] is t:
                    self._docx_prev_lauf = None
                pending = getattr(self, "_preview_pending_docx", None)
                self._preview_pending_docx = None
                if pending:
                    try:
                        from shiboken6 import isValid
                        if isValid(self) and self.isVisible():
                            QTimer.singleShot(
                                0, lambda d=pending: self._vorschau_docx_starten(d))
                    except RuntimeError:
                        pass  # Dialog inzwischen geschlossen

            thread.finished.connect(_aufgeraeumt)
            self._docx_prev_lauf = (thread, worker)
            try:
                thread.start(QThread.Priority.LowPriority)
            except TypeError:
                thread.start()
            return True
        except Exception:
            self._preview_inflight_docx = None
            try:
                os.unlink(pdf)
            except OSError:
                pass
            return False

    def _update_text_preview(self):
        try:
            firma = self.app.get_company_data()
            empfaenger = self._empfaenger()
            zeilen = [firma.get("name", ""),
                      *firma.get("adresse_zeilen", []), "",
                      empfaenger.get("name", ""),
                      *empfaenger.get("adresse_zeilen", []), "",
                      self.typ.upper(),
                      f"Nummer: {self.e_nummer.text().strip()}",
                      f"Datum: {datetime.now():%d.%m.%Y}", ""]
            for item in self.items:
                zeilen.append(f"{item.get('menge', 1)} × "
                              f"{item.get('name', '')}  "
                              f"{float(item.get('preis', 0) or 0):.2f} EUR")
                if item.get("beschreibung"):
                    zeilen.append(str(item["beschreibung"]))
            bemerkung = self.t_bemerkung.toPlainText().strip()
            if bemerkung:
                zeilen.extend(["", bemerkung])
            footer = self.app.get_footer_text()
            if footer:
                zeilen.extend(["", footer])
            self.preview.setPlainText("\n".join(str(z) for z in zeilen))
        except Exception as exc:
            self.preview.setPlainText(f"(Vorschau-Fehler: {exc})")

    def _toggle_bon_preview(self):
        if not (self.cfg or {}).get("bon_druck", True):
            return
        show = not self.bon_preview.isVisible()
        self.bon_preview.setVisible(show)
        self.btn_bon_prev.setText(("▾ " if show else "▸ ") + "Bon-Vorschau")
        if show:
            self._update_bon_preview()

    def _update_bon_preview(self):
        if not self.bon_preview.isVisible():
            return
        try:
            from PySide6.QtGui import QPixmap
            from services.vorschau_rendering import (BegrenzterByteCache,
                                                    bon_png_fuer_record)
            cache = getattr(self, '_bon_vorschau_cache', None)
            if cache is None:
                cache = self._bon_vorschau_cache = BegrenzterByteCache(
                    max_eintraege=3, max_bytes=8_000_000)
            rec = self._pseudo_record()
            png = bon_png_fuer_record(
                rec, company_override=self.app.get_company_data(), cache=cache)
            bild = QPixmap()
            if not bild.loadFromData(png, "PNG"):
                raise ValueError("Druckbild konnte nicht gerendert werden")
            breite = max(180, self.bon_preview.viewport().width() - 24)
            if bild.width() > breite:
                bild = bild.scaledToWidth(breite, Qt.SmoothTransformation)
            self.bon_preview_image.setPixmap(bild)
        except Exception as exc:
            self.bon_preview_image.setPixmap(QPixmap())
            self.bon_preview_image.setText(f"Bon-Druckbild nicht verfügbar: {exc}")

    def _vorschau_bei_dialogende_stoppen(self, _ergebnis):
        """Timer, Nachfolgeauftraege und lokale Vorschaudateien freigeben.

        Aktive Word-Worker duerfen kontrolliert fertiglaufen; ihre
        Generation wird ungueltig, sodass sie kein geschlossenes Fenster
        aktualisieren. Nur temporaere Dateien der Vorschau entfernen.
        """
        for name in ('_prev_timer', '_reportlab_dokument_timer', '_embedded_designer_timer'):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        if getattr(self, "_embedded_designer", False):
            process = getattr(self, "_reportlab_editor_prozess", None)
            if process is not None and process.poll() is None:
                process.terminate()
        self._preview_pending_docx = None
        self._reportlab_preview_cache = None
        bon_cache = getattr(self, '_bon_vorschau_cache', None)
        if bon_cache is not None:
            bon_cache.clear()
        self._docx_prev_gen += 1
        pdf_doc = getattr(self, '_pdf_doc', None)
        if pdf_doc is not None:
            try:
                pdf_doc.close()
            except (RuntimeError, AttributeError):
                pass
        for name in ('_tmp_preview_pdf', '_preview_anhang_pdf'):
            pfad = getattr(self, name, None)
            if pfad:
                try:
                    os.unlink(pfad)
                except OSError:
                    pass
                setattr(self, name, None)

    def _reiseplanungs_stand(self):
        from copy import deepcopy
        return deepcopy((self._formular_werte(), self._formular_datensaetze(), self._empfaenger(),
                         self._items_final(), self._zahlung(), self.anhaenge_editor.eintraege(),
                         self.e_nummer.text(), self.e_betreff.text(), self.t_bemerkung.toPlainText()))

    def _update_preview(self):
        planungs_host = getattr(self, "_reiseplanungs_host", None)
        if planungs_host is not None:
            self._dirty = self._reiseplanungs_stand() != self._reiseplanungs_formstand
            if planungs_host._reisevertragsmodus:
                planungs_host._prev_timer.start(300)
            return
        if getattr(self, "_vertragsmodus", False):
            return
        if (getattr(self, "cfg", None) or {}).get("bon_only"):
            self._update_bon_preview()
            return
        # Während __init__ können frühe Signale feuern, bevor der
        # Timer existiert -> absichern
        if getattr(self, "_pdf_doc", None) is not None \
                and getattr(self, "_prev_timer", None) is not None:
            cfg = self._aktive_formular_cfg()
            from services.vorschau_planung import dokument_intervall_ms
            self._prev_timer.start(dokument_intervall_ms(
                cfg.get("pdf_engine"),
                eingebettet=bool(getattr(self, "_embedded_designer", False))))
        elif getattr(self, "preview", None) is not None:
            self._update_text_preview()
        self._update_bon_preview()

