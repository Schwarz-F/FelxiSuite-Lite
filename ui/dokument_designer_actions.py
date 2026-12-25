"""Designer-Integration des Dokumenteditors: Sitzungen, Revisionen, Aktionen.

Die eigentliche Druck-/PDF-Erzeugung bleibt beim Dispatcher; blosses
Oeffnen einer Designervorlage aendert keinen ausgestellten Beleg.
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox


def original_pdf_rendern(editor, record):
    """Render the actual document builder, excluding any edited PDF override."""
    import os
    import tempfile
    from documents.dispatcher import reportlab_fuer
    fd, output = tempfile.mkstemp(prefix="sortware-original-", suffix=".pdf")
    os.close(fd)
    try:
        record = dict(record)
        record.pop("reportlab_dokument_spec", None)
        record.pop("reportlab_original_pdf", None)
        reportlab_fuer(editor.app, record, output)
        with open(output, "rb") as handle:
            return handle.read()
    finally:
        try:
            os.unlink(output)
        except OSError:
            pass


def _legacy_source_recover(source, old_bound, saved):
    """Align historical DOCX UUIDs only if the stored content is provably identical."""
    import copy
    import re
    mapping = {}
    uuid = re.compile(r"^[0-9a-f]{32}")
    def pairs(old, new):
        if len(old) != len(new):
            return False
        for a,b in zip(old,new):
            if a.get("type") != b.get("type"):
                return False
            aid,bid = str(a.get("id","")),str(b.get("id",""))
            am,bm = uuid.match(aid),uuid.match(bid)
            if am and bm and aid[32:] == bid[32:]:
                previous = mapping.setdefault(am.group(), bm.group())
                if previous != bm.group():
                    return False
            elif aid != bid:
                return False
            if not pairs(a.get("children") or [], b.get("children") or []):
                return False
        return True
    def zones(spec):
        return [spec.get("story") or []] + [
            (spec.get("decorations") or {}).get(k) or [] for k in ("all","first","later")]
    if not all(pairs(a,b) for a,b in zip(zones(old_bound),zones(saved))):
        return None
    if len(set(mapping.values())) != len(mapping):
        return None
    def transform(value):
        if isinstance(value, dict):
            return {k: transform(v) for k,v in value.items()}
        if isinstance(value,list):
            return [transform(v) for v in value]
        if isinstance(value,str):
            match = uuid.match(value)
            if match and match.group() in mapping:
                return mapping[match.group()] + value[32:]
        return value
    def same_content(a,b):
        for aa,bb in zip(a,b):
            pa,pb=aa.get("props") or {},bb.get("props") or {}
            for key in ("text","title","subtitle","caption","data","items","labels",
                        "categories","company_text","recipient_text","sender_text","details_text"):
                if pa.get(key) != pb.get(key):
                    return False
            if not same_content(aa.get("children") or [],bb.get("children") or []):
                return False
        return True
    remapped=transform(old_bound)
    if not all(same_content(a,b) for a,b in zip(zones(remapped),zones(saved))):
        return None
    return transform(copy.deepcopy(source))


def _aktueller_quellstand(source, record):
    if source and source.get('_sortware_reiseplanung') and not source.get('_sortware_reiseplanung_template'):
        from pdfs.reisevergleich import reiseplanung_spec
        return reiseplanung_spec(record)
    return source



def _legacy_travel_stock_hash(spec):
    """Recognize only audited Word stock layouts, not user-named copies."""
    from hashlib import sha256
    from integrations.reportlab_designer.standard_layout import TEMPLATES
    if not spec or not spec.get('word_import') or spec.get('_sortware_reiseplanung'):
        return False
    try:
        current_hash = sha256((TEMPLATES/'reiseplanung.docx').read_bytes()).hexdigest()
    except OSError:
        return False
    return spec.get('word_source_sha256') in {
        current_hash,
        '886499bc360cd70eac7d828ecd29774319cb71fecb09fadefa717a4faa9c58c0',
        '33b5b6e1dd133e0a8e3f8b668ee1383463b64cf927bca64cd991b643e3c4371f',
        '1f536d0975ca6c11da79620292a02556b6e394b62217a33def44341e5b6444be',
    }


def _normalisiere_word_ids(spec):
    """Canonicalize generated UUIDs and their references, compare all else exactly."""
    import re
    uuid = re.compile(r'^[0-9a-f]{32}')
    mapping = {}
    def visit(nodes):
        for n in nodes or []:
            if match := uuid.match(str(n.get('id',''))):
                mapping.setdefault(match.group(), f'word-node-{len(mapping)}')
            visit(n.get('children'))
    visit(spec.get('story'))
    for key in ('all','first','later'):
        visit(spec.get('decorations',{}).get(key))
    def transform(value):
        if isinstance(value,dict):return {k: transform(v) for k,v in value.items()}
        if isinstance(value,list):return [transform(v) for v in value]
        if isinstance(value,str):
            match=uuid.match(value)
            if match and match.group() in mapping:
                return mapping[match.group()]+value[32:]
        return value
    return transform(spec)


def _legacy_travel_untouched(source, saved, app, old_record):
    """Only migrate silently when both the stock source AND full snapshot match.

    Previous renderer/converter versions or data/profile changes can make the
    proof impossible. In that case the caller asks instead of losing edits.
    """
    if not source or not old_record or not _legacy_travel_stock_hash(source):
        return False
    from integrations.reportlab_designer.standard_layout import TEMPLATES, kompakter_systemstil
    from integrations.reportlab_designer.vendor.document_header import beleginfos_in_dokument, prepare_instance
    from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec
    from integrations.reportlab_designer.document_output import _girocode_im_layout
    from integrations.reportlab_designer.beleg_context import context_fuer_beleg
    from services.docx_reportlab_import import docx_als_spec
    from documents.dispatcher import meta_fuer
    from documents.layouts import KNOWN_VORLAGEN
    try:
        # Reproduce the one removed travel-only step exclusively for the
        # provenance comparison. This obsolete source is NEVER displayed.
        expected = docx_als_spec(TEMPLATES/'reiseplanung.docx',
                                 'Word-Gegenstück - '+KNOWN_VORLAGEN['reiseplanung'])
        if expected['story'] and expected['story'][0]['type']=='table':
            del expected['story'][0]
        expected=kompakter_systemstil(expected,'reiseplanung')
        expected=_girocode_im_layout(expected,'')
        if _normalisiere_word_ids(source)!=_normalisiere_word_ids(expected):
            return False
        ctx=context_fuer_beleg(app,old_record)
        qr=(ctx.get('images') or {}).get('zahlung.qr','')
        regenerated=_girocode_im_layout(beleginfos_in_dokument(bind_spec(source,ctx),gebunden=True),qr)
        meta,_=meta_fuer(app,old_record)
        regenerated=prepare_instance(regenerated,old_record.get('ausgabe'),referenz=meta['referenz'])
        return regenerated==saved
    except (ValueError,TypeError,KeyError,OSError,RuntimeError):
        return False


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
                quellvorlage, _girocode_im_layout, _paypal_im_layout)
            from integrations.reportlab_designer.vendor.document_header import beleginfos_in_dokument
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
            def druckfelder_aktualisieren(spec):
                return _paypal_im_layout(_girocode_im_layout(beleginfos_in_dokument(spec, gebunden=True), qr_data),(context.get("images") or {}).get("zahlung.paypal_qr",""))

            if self._reportlab_dokument_session:
                snapshot = self._reportlab_dokument_session
                stand = laden(snapshot)
                # Das Formular kann seit dem letzten Designer-Öffnen
                # geändert worden sein. Nur noch automatisch gebundene
                # Werte aktualisieren, manuell bearbeitete Inhalte bewahren.
                source = self._reportlab_dokument_quellvorlage
                last = self._reportlab_dokument_letzter_bind
                if source and last:
                    source = _aktueller_quellstand(source, record)
                    self._reportlab_dokument_quellvorlage = source
                    current_bound = druckfelder_aktualisieren(bind_spec(source, context))
                    from services.designer_merge import merge_document_layout
                    updated = merge_document_layout(stand['spec'], last, current_bound)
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
                migrated_legacy = False
                if base and self.typ == 'Reiseplanung' and _legacy_travel_stock_hash(
                        self._reportlab_dokument_quellvorlage or base):
                    # Respect the now configured custom template. Only the
                    # current standard travel layout can replace a legacy stock
                    # snapshot, and only in this unsaved working copy.
                    current_source = quellvorlage(
                        Path(data_dir()) / 'vorlagen' / 'reportlab_designer',
                        self.typ, str((context.get('firma') or {}).get('name') or '').strip(),
                        record, layout)
                    if current_source and current_source.get('_sortware_reiseplanung') and not current_source.get('_sortware_reiseplanung_template'):
                        safe = _legacy_travel_untouched(self._reportlab_dokument_quellvorlage,
                                                        base, self.app, self.rec)
                        if not safe:
                            safe = QMessageBox.question(self, 'Reiseplanung aktualisieren',
                                'Diese Reiseplanung verwendet noch ein altes Word-basiertes Layout. '
                                'Es lässt sich nicht sicher ausschließen, dass es individuell bearbeitet wurde.\n\n'
                                'Möchtest du die aktuelle Standardvorlage aus den vorhandenen Reisedaten neu aufbauen? '
                                'Individuelle Änderungen am alten Dokumentlayout gehen dabei in der Arbeitskopie verloren. '
                                'Der gespeicherte Beleg bleibt bis zum normalen Speichern unverändert.',
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
                        if safe:
                            self._reportlab_dokument_quellvorlage = current_source
                            self._reportlab_dokument_letzter_bind = druckfelder_aktualisieren(bind_spec(current_source, context))
                            base = self._reportlab_dokument_letzter_bind
                            migrated_legacy = True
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
                    if source is None:
                        return self._im_reportlab_original_editor(record)
                    # The same side-by-side QR columns must exist in the
                    # editable source BEFORE binding, not only in final PDF.
                    source = _girocode_im_layout(source, qr_data)
                    self._reportlab_dokument_quellvorlage = source
                    base = druckfelder_aktualisieren(bind_spec(source, context))
                    self._reportlab_dokument_letzter_bind = base
                elif not self._reportlab_dokument_quellvorlage:
                    # Older structured snapshots did not store their source.
                    # Recover only a true stable-ID source, not a random
                    # re-import of a Word template with unrelated node IDs.
                    candidate = quellvorlage(
                        Path(data_dir()) / 'vorlagen' / 'reportlab_designer',
                        self.typ, str((context.get('firma') or {}).get('name') or '').strip(),
                        record, layout)
                    if candidate:
                        self._legacy_rebuild_candidate = candidate
                        previous = druckfelder_aktualisieren(bind_spec(candidate,
                            context_fuer_beleg(self.app, self.rec or record)))
                        old_ids = {n.get('id') for n in base.get('story', [])}
                        previous_ids = {n.get('id') for n in previous.get('story', [])}
                        if candidate.get('word_import'):
                            candidate = _legacy_source_recover(candidate, previous, base)
                        elif not {i for i in old_ids & previous_ids if i}:
                            candidate = None
                        if candidate is not None:
                            self._reportlab_dokument_quellvorlage = candidate
                            self._legacy_rebuild_candidate = None
                            self._reportlab_dokument_letzter_bind = previous
                if not migrated_legacy and self._reportlab_dokument_spec and base and self._reportlab_dokument_quellvorlage:
                    # Reopening a saved editable document retains its exact
                    # unbound source and stable node IDs, including DOCX repeat
                    # rows. Only auto-bound values are updated.
                    source = self._reportlab_dokument_quellvorlage
                    previous = druckfelder_aktualisieren(bind_spec(_aktueller_quellstand(source, self.rec or record),
                        context_fuer_beleg(self.app, self.rec or record)))
                    source = _aktueller_quellstand(source, record)
                    self._reportlab_dokument_quellvorlage = source
                    bound = druckfelder_aktualisieren(bind_spec(source, context))
                    from services.designer_merge import merge_document_layout
                    base = merge_document_layout(base, previous, bound)
                    self._reportlab_dokument_letzter_bind = bound
                from integrations.reportlab_designer.vendor.document_header import prepare_instance
                base = druckfelder_aktualisieren(base)
                base = prepare_instance(base, record.get("ausgabe"), referenz=meta["referenz"])
                snapshot = neu(data_dir(), base,
                    name=f"{self.typ} {record.get('rechnungsnummer','')}")
                self._reportlab_dokument_session = snapshot
                if migrated_legacy:
                    # Assign copies, never mutate self.rec (the persisted record).
                    # Normal document Save now adopts the coherent new layout;
                    # cancel/discard keeps the original stored document intact.
                    self._reportlab_dokument_spec = base
                    self._dirty = True
            from integrations.reportlab_designer.vendor.document_session import host_configure
            if hasattr(self, 'form_tabs'):
                from ui.designer_document_fields import configure_document_host
                configure_document_host(self,snapshot,laden(snapshot)['spec'])
            self._reportlab_dokument_revision = int(laden(snapshot)['revision'])
            self._reportlab_editor_prozess = dokument_starten(snapshot)
            if self._reportlab_editor_prozess is not None and hasattr(self, "_designer_right_host"):
                from ui.embedded_designer import install_designer
                try:
                    install_designer(self, snapshot)
                except Exception:
                    if self._reportlab_editor_prozess.poll() is None:
                        self._reportlab_editor_prozess.terminate()
                    self._reportlab_editor_prozess = None
                    raise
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
                raw_pdf = original_pdf_rendern(self, record)
            session = neu(data_dir(), raw_pdf,
                name=f"{self.typ} {record.get('rechnungsnummer', '')}")
            self._reportlab_original_session = session
        self._reportlab_original_revision = int(laden(session)['revision'])
        if hasattr(self, "_designer_right_host") and hasattr(self, "form_tabs"):
            from integrations.reportlab_designer.launcher import EingebetteterDesignerHandle
            from ui.embedded_designer import install_original_designer
            self._reportlab_editor_prozess = EingebetteterDesignerHandle()
            install_original_designer(self, session)
        else:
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
        from ui.designer_host_security import designer_access_allowed
        if not designer_access_allowed(self):
            return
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
                if self.isVisible():
                    from ui.embedded_designer import refresh_designer
                    refresh_designer(self)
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
        if action.startswith('document-field:') and getattr(self,'_embedded_designer',False):
            from ui.designer_document_fields import open_document_field
            return open_document_field(self,action.split(':',1)[1])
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
                record=self._pseudo_record()
                source=_aktueller_quellstand(source,record)
                self._reportlab_dokument_quellvorlage=source
                bound=bind_spec(source,context_fuer_beleg(self.app,record))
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
            if hasattr(self, "form_tabs"):
                from ui.designer_document_fields import configure_document_host
                configure_document_host(self,path,laden(path)["spec"])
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

