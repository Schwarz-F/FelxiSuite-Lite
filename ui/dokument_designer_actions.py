"""Designer-Integration des Dokumenteditors: Sitzungen, Revisionen, Aktionen.

Die eigentliche Druck-/PDF-Erzeugung bleibt beim Dispatcher; blosses
Oeffnen einer Designervorlage aendert keinen ausgestellten Beleg.
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox


class DokumentDesignerMixin:
    def _im_reportlab_dokument_editor(self):
        """Befüllte Belegkopie aus ALLEN aktuellen Formularwerten erstellen.

        Der Live-PDF-Datensatz und die Word-Ausgabe beziehen ihre Werte aus
        _pseudo_record(). Diese Methode darf weder Platzhalter-Demodaten
        noch einen vor dem Formularaufruf erzeugten Datensatz verwenden.
        """
        from services.pdf_service import _engine
        if _engine(self._pseudo_record()) != 'reportlab' or (self.cfg or {}).get('bon_only'):
            return QMessageBox.information(self, 'Dokumenteditor',
                'Der Dokumenteditor ist nur für reguläre ReportLab-Belege verfügbar.')
        try:
            from integrations.reportlab_designer.document_output import (
                quellvorlage, _girocode_im_layout, _leistungsdatum_im_kopf, bearbeiter_im_kopf)
            from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec
            from integrations.reportlab_designer.beleg_context import (
                context_fuer_beleg, ungebundene_felder_auffuellen,
                aktualisiere_auto_felder)
            from integrations.reportlab_designer.document_session import neu, laden, speichern
            from integrations.reportlab_designer.launcher import dokument_starten
            from core.storage import data_dir
            from pathlib import Path
            from documents.dispatcher import meta_fuer, _items_fuer_a4

            record = self._pseudo_record()
            meta, layout = meta_fuer(self.app, record)
            if layout == "standard":
                active_cfg = (self._aktive_formular_cfg()
                              if hasattr(self, "_aktive_formular_cfg") else self.cfg) or {}
                layout = active_cfg.get("word_layout") or layout
            context = context_fuer_beleg(self.app, record,
                                         meta=meta, items=_items_fuer_a4(record))
            qr_data = (context.get('images') or {}).get('zahlung.qr', '')
            leistungsinfo = meta.get('leistungsinfo', '') if self.typ == 'Rechnung' else ''

            def druckfelder_aktualisieren(spec):
                spec = _leistungsdatum_im_kopf(spec, leistungsinfo)
                return _girocode_im_layout(bearbeiter_im_kopf(spec, meta.get("bearbeiter")), qr_data)

            if self._reportlab_dokument_session:
                snapshot = self._reportlab_dokument_session
                stand = laden(snapshot)
                # Das Formular kann seit dem letzten Designer-Öffnen
                # geändert worden sein. Nur noch automatisch gebundene
                # Werte aktualisieren, manuell bearbeitete Inhalte bewahren.
                source = self._reportlab_dokument_quellvorlage
                last = self._reportlab_dokument_letzter_bind
                if source and last:
                    current_bound = druckfelder_aktualisieren(bind_spec(source, context))
                    updated = aktualisiere_auto_felder(stand['spec'], last, current_bound)
                    updated = druckfelder_aktualisieren(updated)
                    if updated != stand['spec']:
                        speichern(snapshot, updated, stand['revision'])
                    self._reportlab_dokument_letzter_bind = current_bound
                else:
                    updated = ungebundene_felder_auffuellen(stand['spec'], context)
                    updated = druckfelder_aktualisieren(updated)
                    if updated != stand['spec']:
                        speichern(snapshot, updated, stand['revision'])
            else:
                base = self._reportlab_dokument_spec
                if not base:
                    # Ein bereits als Original-PDF bearbeiteter Beleg bleibt
                    # auch dann ORIGINAL, wenn inzwischen jemand global
                    # eine andere Designer-Vorlage aktiviert hat.
                    if getattr(self, '_reportlab_original_pdf', None):
                        return self._im_reportlab_original_editor(record)
                    source = quellvorlage(
                        Path(data_dir()) / 'vorlagen' / 'reportlab_designer',
                        self.typ, str((context.get('firma') or {}).get('name') or '').strip(),
                        record, layout)
                    if source is None and self.typ == "Reiseplanung":
                        # Reiseplanung hat zusätzlich zum PDF-Vergleich einen
                        # strukturierten Editor für Hoteloptionen.
                        from integrations.reportlab_designer.system_templates import systemvorlage
                        source = systemvorlage(layout)
                    if source is None:
                        return self._im_reportlab_original_editor(record)
                    # The same side-by-side QR columns must exist in the
                    # editable source BEFORE binding, not only in final PDF.
                    source = _girocode_im_layout(source, qr_data)
                    self._reportlab_dokument_quellvorlage = source
                    base = druckfelder_aktualisieren(bind_spec(source, context))
                    self._reportlab_dokument_letzter_bind = base
                from integrations.reportlab_designer.vendor.document_header import prepare_instance
                base = druckfelder_aktualisieren(base)
                base = prepare_instance(base, record.get("ausgabe"), referenz=meta["referenz"])
                snapshot = neu(data_dir(), base,
                    name=f"{self.typ} {record.get('rechnungsnummer','')}")
                self._reportlab_dokument_session = snapshot
            from integrations.reportlab_designer.vendor.document_session import host_configure
            if hasattr(self, 'form_tabs'):
                host_configure(snapshot,record.get('rechnungsnummer',''),
                    [self.form_tabs.tabText(i) for i in range(self.form_tabs.count())], embedded=True)
            self._reportlab_dokument_revision = int(laden(snapshot)['revision'])
            self._reportlab_editor_prozess = dokument_starten(snapshot)
            if self._reportlab_editor_prozess is not None and hasattr(self, "_designer_right_host"):
                from ui.embedded_designer import install_designer
                install_designer(self, snapshot)
            # Opening an editor is read-only for the document. Adopt a new
            # instance only after an explicitly saved, newer revision.
            # An unsuccessful launch or Cancel must leave the PDF untouched.
            if not hasattr(self, '_reportlab_dokument_timer'):
                self._reportlab_dokument_timer = QTimer(self)
                self._reportlab_dokument_timer.setInterval(900)
                self._reportlab_dokument_timer.timeout.connect(self._reportlab_dokument_pruefen)
            self._reportlab_dokument_timer.start()
        except Exception as exc:
            QMessageBox.warning(self, 'Dokumenteditor', f'Konnte nicht gestartet werden:\n{exc}')

    def _im_reportlab_original_editor(self, record):
        """Öffnet das echte PDF des bisherigen Python-ReportLab-Builders.

        Ein natives PDF kann nicht ohne Umwandlung zu Designer-JSON
        werden. Diese Route bewahrt daher die Originalbytes und verwendet
        ein separates Dokumentfenster, das Text-/Bildänderungen am PDF
        vornimmt; die Systemvorlage bleibt unverändert.
        """
        import base64
        import os
        import tempfile
        from core.storage import data_dir
        from integrations.reportlab_designer.native_pdf_session import (
            neu, laden, pdf_bytes, record_pdf)
        from integrations.reportlab_designer.launcher import original_dokument_starten
        session = getattr(self, '_reportlab_original_session', None)
        if not session:
            existing = record_pdf(record)
            if existing is not None:
                raw_pdf = existing
            else:
                # Tatsächlich vorhandenen PDF-Builder rendern, nicht
                # irgendeine von der Bibliothek gelieferte Ersatzvorlage.
                from documents.dispatcher import reportlab_fuer
                fd, output = tempfile.mkstemp(prefix='sortware-original-', suffix='.pdf')
                os.close(fd)
                try:
                    record = dict(record)
                    record.pop('reportlab_dokument_spec', None)
                    record.pop('reportlab_original_pdf', None)
                    reportlab_fuer(self.app, record, output)
                    with open(output, 'rb') as handle:
                        raw_pdf = handle.read()
                finally:
                    try:
                        os.unlink(output)
                    except OSError:
                        pass
            session = neu(data_dir(), raw_pdf,
                name=f"{self.typ} {record.get('rechnungsnummer', '')}")
            self._reportlab_original_session = session
        self._reportlab_original_revision = int(laden(session)['revision'])
        self._reportlab_editor_prozess = original_dokument_starten(session)
        # Weder Spec noch Vorschau werden beim bloßen Öffnen ersetzt.
        # Erst explizit gespeicherte PDF-Änderungen übernehmen.
        if not hasattr(self, '_reportlab_dokument_timer'):
            self._reportlab_dokument_timer = QTimer(self)
            self._reportlab_dokument_timer.setInterval(900)
            self._reportlab_dokument_timer.timeout.connect(self._reportlab_dokument_pruefen)
        self._reportlab_dokument_timer.start()
        return session

    def _reportlab_dokument_pruefen(self):
        """Übernimmt nur vollständig atomar gespeicherte Revisionen."""
        process = getattr(self, '_reportlab_editor_prozess', None)
        if process is not None and process.poll() is not None:
            self._reportlab_editor_prozess = None
            if process.returncode:
                from pathlib import Path
                log = getattr(process, '_sortware_startlog', '')
                details = Path(log).read_text(encoding='utf-8', errors='replace')[-2500:] if log and Path(log).is_file() else ''
                QMessageBox.warning(self, 'Dokumenteditor',
                    'Der Dokumenteditor wurde beim Start beendet.\n' + details)
        session = getattr(self, '_reportlab_dokument_session', None)
        if session:
            from integrations.reportlab_designer.vendor.document_session import host_consume
            action = host_consume(session)
            if action:
                self._sortware_editor_aktion(action)
        native = getattr(self, '_reportlab_original_session', None)
        if native:
            try:
                import base64
                from integrations.reportlab_designer.native_pdf_session import laden, pdf_bytes
                revision = int(laden(native)['revision'])
                if revision <= getattr(self, '_reportlab_original_revision', 0):
                    return
                self._reportlab_original_revision = revision
                self._reportlab_original_pdf = base64.b64encode(pdf_bytes(native)).decode('ascii')
                self._dirty = True
                self._update_preview()
                bar = getattr(self.app, 'statusBar', lambda: None)()
                if bar is not None:
                    bar.showMessage('Original-PDF-Änderungen übernommen; Layout erhalten.', 5000)
            except (OSError, ValueError, TypeError, KeyError):
                return
            return
        try:
            from integrations.reportlab_designer.document_session import laden
            data = laden(self._reportlab_dokument_session)
            revision = int(data['revision'])
            if revision <= self._reportlab_dokument_revision:
                return
            self._reportlab_dokument_revision = revision
            self._reportlab_dokument_spec = data['spec']
            self._dirty = True
            self._update_preview()
            sb = getattr(self.app, 'statusBar', lambda: None)()
            if sb is not None:
                sb.showMessage('Änderungen aus dem Dokumenteditor übernommen.', 5000)
        except (OSError, ValueError, KeyError, TypeError):
            return

    def _sortware_editor_aktion(self, action):
        """Use the actual Sortware form and save workflow, including all plugins."""
        if action == 'cancel':
            self.reject()
            return
        if action == 'output-formats':
            if not self.app._aktion_erlaubt('dokumente.ausgabetypen'):
                QMessageBox.warning(self,'Berechtigung fehlt','Für das Bearbeiten von Ausgabetypen fehlt die Berechtigung.')
                return
            from ui.ausgabetypen_dialog import AusgabetypenDialog, refresh_output_choices
            dialog=AusgabetypenDialog(self.app,parent=self)
            dialog.exec()
            refresh_output_choices(self)
            return
        if action == 'sync':
            from integrations.reportlab_designer.document_session import laden
            from integrations.reportlab_designer.vendor.document_session import host_update
            from integrations.reportlab_designer.beleg_context import context_fuer_beleg, aktualisiere_auto_felder
            from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec
            path=self._reportlab_dokument_session
            current=laden(path)
            source=self._reportlab_dokument_quellvorlage
            if source:
                bound=bind_spec(source,context_fuer_beleg(self.app,self._pseudo_record()))
                from services.designer_merge import merge_document_layout
                merged=merge_document_layout(current['spec'],self._reportlab_dokument_letzter_bind,bound)
                host_update(path,merged,current['revision'])
                self._reportlab_dokument_letzter_bind=bound
            else:
                from copy import deepcopy
                from integrations.reportlab_designer.vendor.document_header import prepare_headers
                merged=deepcopy(current['spec'])
                for nodes in merged.get('decorations',{}).values():
                    for node in nodes:
                        if node.get('type')=='document_header':
                            node['props']['_output']=deepcopy(self._pseudo_record().get('ausgabe') or {})
                merged=prepare_headers(merged)
                if merged!=current['spec']:host_update(path,merged,current['revision'])
            return
        if action.startswith('tab:') and getattr(self,'_embedded_designer',False):
            from ui.embedded_designer import open_data_dialog
            open_data_dialog(self,action[4:])
            return
        self.show();self.raise_();self.activateWindow()
        if action.startswith('tab:'):
            title=action[4:]
            for i in range(self.form_tabs.count()):
                if self.form_tabs.tabText(i)==title:self.form_tabs.setCurrentIndex(i);break
        elif action=='create':
            self._sortware_editor_aktion('sync')
            # Adopt the explicitly saved designer revision before creating.
            self._reportlab_dokument_pruefen()
            self._speichern_geschuetzt()
            if getattr(self,'created_record',None):
                from integrations.reportlab_designer.vendor.document_session import host_completed
                host_completed(self._reportlab_dokument_session,self.created_record.get('rechnungsnummer',''))

