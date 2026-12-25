"""Native ReportLab workspace im Dokumentfenster mit verbundenem Datenformular."""
import hashlib
import json
from pathlib import Path
from PySide6.QtCore import QTimer,Qt,QSignalBlocker
from PySide6.QtWidgets import QLabel,QScrollBar,QDialog,QVBoxLayout,QPushButton,QWidget,QSizePolicy,QMessageBox

DESIGNER_COLORS = '''
QDialog#documentEditorDialog QPushButton, QDialog#designerDataDialog QPushButton {
    background:#4a145f; border:1px solid #7a349b; color:white;
}
QDialog#documentEditorDialog QPushButton:hover, QDialog#designerDataDialog QPushButton:hover {
    background:#6b3e7c;
}
QDialog#documentEditorDialog QPushButton[class="secondary"],
QDialog#designerDataDialog QPushButton[class="secondary"] {
    background:#2d2d2d; border:1px solid #7a349b;
}
QDialog#documentEditorDialog QMenu::item:selected, QDialog#designerDataDialog QMenu::item:selected {
    background:#4a145f;
}
QDialog#documentEditorDialog QCheckBox::indicator:checked,
QDialog#designerDataDialog QCheckBox::indicator:checked {
    background:#4a145f; border:2px solid #7a349b;
}
QDialog#documentEditorDialog QComboBox QAbstractItemView,
QDialog#designerDataDialog QAbstractItemView,
QDialog#designerDataDialog QLineEdit,
QDialog#designerDataDialog QPlainTextEdit { selection-background-color:#4a145f; }
QDialog#designerDataDialog QGroupBox::title { color: #bc8bd9; }
QDialog#designerDataDialog QRadioButton::indicator:checked {
    background:#4a145f; border:2px solid #7a349b;
}
QDialog#designerDataDialog QCheckBox::indicator:hover { border-color:#7a349b; }
QDialog#designerDataDialog QLineEdit:focus, QDialog#designerDataDialog QComboBox:focus,
QDialog#designerDataDialog QPlainTextEdit:focus {
    border:1px solid #7a349b;
}
'''


def native_workspace(editor):
    return getattr(editor, "_native_designer_workspace", None)


def refresh_designer(editor):
    """Übernimmt nur einen neueren Host-Stand; ungespeicherte Layouts bleiben geschützt."""
    workspace = native_workspace(editor)
    if workspace is None:
        return
    try:
        from shiboken6 import isValid
        if not isValid(workspace):
            return
        if not getattr(editor, "_embedded_original_designer", False):
            workspace.refresh_from_session()
    except (OSError, ValueError, RuntimeError):
        # Die Sitzung bleibt revisionsgeschützt. Ein späterer expliziter
        # Reload zeigt einen Konflikt an statt lokale Änderungen zu löschen.
        pass


def _data_signature(editor):
    record = editor._pseudo_record().copy()
    record.pop("reportlab_dokument_spec", None)
    record.pop("reportlab_original_pdf", None)
    cfg = editor._aktive_formular_cfg()
    return (record, cfg, hashlib.sha256(json.dumps(
        [record, cfg, editor.app.get_company_data()], sort_keys=True,
        default=str).encode()).hexdigest())


def sync_designer(editor):
    if not getattr(editor,'_embedded_designer',False):return
    from ui.designer_host_security import designer_access_allowed
    if not designer_access_allowed(editor):
        return
    if getattr(editor, "_embedded_original_designer", False):
        # Original regeneration is explicit; don't rebuild every keystroke.
        dialog = getattr(editor, "_designer_data_dialog", None)
        if dialog is not None and dialog.isVisible():
            return True
        return sync_original_designer(editor)
    if getattr(editor, "_embedded_contract_designer", False):
        # The contract context is not a normal order and has no DOCX source.
        if (editor._vertragseditor_pfad and not getattr(editor, "_vertragseditor_problem", False)
                and editor._vertragseditor_darf_host_aktion()):
            editor._vertragseditor_pruefen()
            refresh_designer(editor)
        return
    record, cfg, signature = _data_signature(editor)
    if signature==getattr(editor,'_embedded_data_signature',None):
        editor._legacy_rebuild_confirmed = False
        return
    if getattr(editor, "_legacy_rebuild_confirmed", False):
        dialog = getattr(editor, "_designer_data_dialog", None)
        if dialog is not None and dialog.isVisible():
            return
        from integrations.reportlab_designer.document_session import laden
        from integrations.reportlab_designer.vendor.document_session import host_update
        from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec
        from integrations.reportlab_designer.beleg_context import context_fuer_beleg
        try:
            candidate = editor._legacy_rebuild_candidate
            context = context_fuer_beleg(editor.app, record)
            bound = bind_spec(candidate, context)
            current = laden(editor._reportlab_dokument_session)
            host_update(editor._reportlab_dokument_session, bound, current["revision"])
            editor._reportlab_dokument_quellvorlage = candidate
            editor._reportlab_dokument_letzter_bind = bound
            editor._legacy_rebuild_candidate = None
            editor._legacy_rebuild_confirmed = False
        except Exception as exc:
            QMessageBox.warning(editor, "Dokumenteditor", str(exc))
            return
    from documents.layouts import word_template_path
    from core.doktypen import docx_vorlage_pfad
    from core.auftragstypen import auftrag_docx_vorlage_pfad
    from services.docx_reportlab_import import docx_als_spec
    template=(auftrag_docx_vorlage_pfad(record.get('auftragsart')) if editor.typ=='Bestellung' else docx_vorlage_pfad(editor.typ)) or word_template_path(cfg.get('word_layout') or 'standard')
    source_key=(template,Path(template).stat().st_mtime_ns) if template else None
    if not hasattr(editor,'_embedded_source_key'):
        editor._embedded_source_key=source_key
    if source_key!=editor._embedded_source_key:
        editor._reportlab_dokument_quellvorlage=docx_als_spec(template)
        editor._reportlab_dokument_letzter_bind={}
        editor._embedded_source_key=source_key
    editor.setWindowTitle('Dokumenteditor · '+editor.e_nummer.text())
    editor._sortware_editor_aktion('sync')
    editor._embedded_data_signature=signature
    refresh_designer(editor)


def detach_designer_window(editor, *, retain_result=True):
    """Promote to an ownerless, nonmodal native window without ending the workflow."""
    if getattr(editor, "_designer_top_level", False):
        return
    from ui.designer_host_security import register_designer
    editor._designer_top_level = True
    register_designer(editor)
    # Den früheren Dialog-ACCENT und dessen Paint-Filter am alten HWND
    # beenden, bevor Qt beim Reparenting das native Fenster austauscht.
    old = getattr(editor, "_dokument_glas", None)
    if old is not None:
        old.an_native_shell_abgeben()
        editor._dokument_glas = None
    if editor.isVisible():
        editor.hide()
    flags = (Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint |
             Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint)
    if not editor.isWindow() or editor.parentWidget() is not None:
        workspace = getattr(getattr(editor.app, "tabs", None), "workspace", None)
        if workspace is not None:
            index = workspace.indexOf(editor)
            if index >= 0:
                workspace.removeTab(index)
                tab_set = getattr(getattr(editor.app, "tabs", None), "_dialog_tabs", None)
                if tab_set is not None:
                    tab_set.discard(editor)
        editor.setParent(None, flags)
    elif editor.windowFlags() != flags:
        editor.setWindowFlags(flags)
    # The hidden ownerless Qt.Window acquires its definitive native frame
    # before the new DWM controller establishes its alpha backing store.
    editor.setModal(False)
    editor.setWindowModality(Qt.NonModal)
    from ui.taskbar_icon import follow_designer_native_window, set_designer_window_icon
    follow_designer_native_window(editor)
    set_designer_window_icon(editor)
    editor.layout().setContentsMargins(0,0,0,0)
    editor.layout().setSpacing(0)


def show_contract_designer(editor):
    """Den Startstatus im normalen Windows-/Qt-Fenster sofort anzeigen."""
    from ui.sizing import fit_to_screen
    nummer = editor.vertragsfelder["nummer"].text()
    editor.setWindowTitle("Dokumenteditor · " + nummer)
    fit_to_screen(editor, 1410, 900, min_w=740, min_h=530)
    # Qt maximiert auf die Arbeitsfläche statt auf die Monitorgröße
    # (Windows-Titelleiste/Taskleiste bleiben nutzbar). Nicht die Qt-Flags
    # wechseln: der native HWND eines laufenden exec bleibt derselbe.
    from ui.taskbar_icon import set_designer_window_icon
    set_designer_window_icon(editor)
    editor.setWindowState((editor.windowState() & ~Qt.WindowMinimized) | Qt.WindowMaximized)
    set_designer_window_icon(editor, native=True, before_show=True)
    QWidget.show(editor)
    editor.raise_()
    editor.activateWindow()


def install_designer(editor, session, *, contract=False):
    """Native Arbeitsoberfläche in den bestehenden Dokumenteditor einsetzen.

    Das Fenster und die vorhandenen Formular-Widgets bleiben erhalten; die
    Snapshot-/Host-Schnittstelle wird direkt in Python benutzt. Es gibt keinen
    Browser-Fallback und keine Wartezeit auf einen lokalen Server.
    """
    if getattr(editor, "_embedded_designer", False):
        existing = native_workspace(editor)
        if existing is not None:
            refresh_designer(editor)
            editor.show()
            editor.raise_()
            return existing
    from integrations.reportlab_designer.native.session import NativeSession
    from integrations.reportlab_designer.native.model import NativeModel
    from integrations.reportlab_designer.native.window import DesignerWorkspace, designer_palette
    from ui.document_editor_layout import form_tabs_qss
    from ui.taskbar_icon import set_designer_window_icon

    model = NativeModel(NativeSession(document_path=session))
    workspace = DesignerWorkspace(model, parent=editor, embedded=True)
    _mount_workspace(editor, workspace, contract=contract)

    def host_verarbeiten():
        from ui.designer_host_security import designer_access_allowed
        if not editor.isVisible() or not designer_access_allowed(editor):
            return
        if contract:
            editor._vertragseditor_pruefen()
        else:
            editor._reportlab_dokument_pruefen()
        if editor.isVisible():
            refresh_designer(editor)

    # Sofort auf explizite Saves und Host-Aktionen reagieren. Der vorhandene
    # Poll-Timer bleibt als Rückfallebene für eine getrennte Sitzung.
    def host_planen(*_):
        QTimer.singleShot(0, editor, host_verarbeiten)
    model.saved.connect(host_planen)
    host_action = getattr(workspace, "host_action_requested", None)
    if host_action is not None:
        host_action.connect(host_planen)
    return workspace


def _mount_workspace(editor, workspace, *, contract=False, original=False):
    """Native Vollfensterfläche statt verschachtelter Vorschau-Splitter."""
    from integrations.reportlab_designer.native.window import designer_palette
    from ui.document_editor_layout import form_tabs_qss
    from ui.taskbar_icon import set_designer_window_icon
    workspace.setProperty("sortwareNativeDocumentDesigner", True)
    editor._native_designer_workspace = workspace
    editor._embedded_designer = True
    editor._embedded_native_designer = True
    editor._embedded_original_designer = original
    editor._embedded_contract_designer = contract
    editor._editor_footer.hide()
    editor.setPalette(designer_palette())
    editor.setStyleSheet(editor.styleSheet() + DESIGNER_COLORS)
    editor.form_tabs.setStyleSheet(form_tabs_qss(designer=True))

    panel = getattr(editor, "_preview_single_panel", None)
    if panel is not None:
        panel.restore_inline()
    editor._layout_splitter.hide()
    # Hide the old preview/form splitter as one unit. The workspace owns
    # its complete vertical geometry, including ribbon and status bar.
    outer = editor.layout()
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    outer.addWidget(workspace, 1)
    workspace.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    editor.b_reportlab_dokument.hide()
    fixed_types = [getattr(editor, "typ_combo", None), getattr(editor, "auftragsart", None)]
    if contract:
        fixed_types.append(editor._vertragsart)
    for combo in fixed_types:
        if combo is not None:
            combo.setEnabled(False)
            editor.gb_k.layout().setRowVisible(combo, False)
    if not contract:
        _, _, editor._embedded_data_signature = _data_signature(editor)
    # Retain exec()/browser result for invoices/orders exactly as for
    # contracts. done(0) previously terminated the calling workflow.
    detach_designer_window(editor, retain_result=True)
    nummer = editor.vertragsfelder["nummer"].text() if contract else editor.e_nummer.text()
    editor.setWindowTitle("Dokumenteditor – " + nummer)
    from ui.fensterglas import setup_native_designer_glass
    glas = setup_native_designer_glass(editor, workspace, fill=True)
    if glas is not None:
        # Prepare the native-owned style before exposing the client area.
        refresh = getattr(workspace, "_apply_embedded_glass", None)
        if refresh is not None:
            refresh()
        workspace.show()
        QWidget.show(editor)
        editor.raise_()
        editor.activateWindow()
    elif contract:
        workspace.show()
        show_contract_designer(editor)
    else:
        workspace.show()
        editor.showMaximized()
        editor.raise_()
        editor.activateWindow()
    set_designer_window_icon(editor, native=True)
    for bar in editor.findChildren(QScrollBar):
        bar.setTracking(True)
        if not bar.property("_sortware_direct_scroll"):
            bar.sliderMoved.connect(bar.setValue)
            bar.setProperty("_sortware_direct_scroll", True)


def install_original_designer(editor, session):
    from integrations.reportlab_designer.native.original_pdf import NativeOriginalPdfWorkspace
    if getattr(editor, "_embedded_original_designer", False):
        existing = native_workspace(editor)
        if existing is not None:
            editor.show()
            editor.raise_()
            return existing
    workspace = NativeOriginalPdfWorkspace(session, parent=editor, embedded=True,
                                           host_tabs=visible_host_tabs(editor))
    _mount_workspace(editor, workspace, original=True)

    def saved(*_):
        if editor.isVisible():
            editor._reportlab_dokument_pruefen()

    def action(name):
        def run():
            from ui.designer_host_security import designer_access_allowed
            if not editor.isVisible() or not designer_access_allowed(editor):
                return
            if name == "create":
                if not sync_original_designer(editor):
                    return
                if workspace.dirty and not workspace.speichern():
                    return
                editor._reportlab_dokument_pruefen()
                editor._speichern_geschuetzt()
            elif name == "sync":
                sync_original_designer(editor)
            else:
                editor._sortware_editor_aktion(name)
        QTimer.singleShot(0, editor, run)

    workspace.saved.connect(lambda: QTimer.singleShot(0, editor, saved))
    workspace.host_action_requested.connect(action)
    return workspace


def visible_host_tabs(editor):
    return [editor.form_tabs.tabText(i) for i in range(editor.form_tabs.count())
            if editor.form_tabs.isTabVisible(i)]


def sync_original_designer(editor):
    """Rebuild from the real form only after the user applies changed data."""
    workspace = native_workspace(editor)
    if workspace is None:
        return False
    record, _, signature = _data_signature(editor)
    if signature == getattr(editor, "_embedded_data_signature", None):
        editor._original_rebuild_confirmed = False
        return True
    # Original PDFs contain no variable binding. Never silently replace
    # existing manual PDF edits when the form changes.
    manual = bool(getattr(editor, "_reportlab_original_pdf", None) or workspace.has_manual_edits)
    if manual and not getattr(editor, "_original_rebuild_confirmed", False):
        if QMessageBox.question(
                editor, "Original-PDF neu erstellen",
                "Die geänderten Dokumentdaten erfordern ein neu erzeugtes PDF. "
                "Manuelle PDF-Änderungen werden dabei ersetzt. Fortfahren?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
    try:
        from ui.dokument_designer_actions import original_pdf_rendern
        new_pdf = original_pdf_rendern(editor, record)
        if not workspace.replace_pdf(new_pdf, discard_confirmed=True):
            return False
        if not workspace.speichern():
            return False
        editor._reportlab_original_revision = workspace.revision
        # The builder result is not a custom PDF override; following data
        # changes may continue to re-render without replacing manual edits.
        editor._reportlab_original_pdf = None
        editor._dirty = True
        editor._embedded_data_signature = signature
        editor._original_rebuild_confirmed = False
        workspace.set_host_tabs(visible_host_tabs(editor))
        editor.setWindowTitle("Dokumenteditor – " + editor.e_nummer.text())
        return True
    except Exception as exc:
        QMessageBox.warning(editor, "Dokumenteditor", str(exc))
        return False


def open_data_dialog(editor,title=None, *, focus_widget=None):
    """Move the existing data widgets into an owned dialog, never a second form."""
    from ui.ausgabetypen_dialog import refresh_output_choices
    from PySide6.QtWidgets import QScrollArea
    contract = getattr(editor, "_embedded_contract_designer", False)
    if getattr(editor, "_embedded_original_designer", False):
        workspace = native_workspace(editor)
        if getattr(editor, "_reportlab_original_pdf", None) or workspace.has_manual_edits:
            if QMessageBox.question(editor, "Original-PDF bearbeiten",
                    "Wenn Sie Dokumentdaten ändern, muss das Original-PDF neu erzeugt werden. "
                    "Manuelle PDF-Änderungen werden dann ersetzt. Daten bearbeiten?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return None
            editor._original_rebuild_confirmed = True
    if (not contract and not getattr(editor, "_embedded_original_designer", False)
            and not getattr(editor, "_reportlab_dokument_quellvorlage", None)):
        candidate = getattr(editor, "_legacy_rebuild_candidate", None)
        if candidate is not None:
            if QMessageBox.question(editor, "Historisches Dokumentlayout",
                    "Die alte Dokumentkopie enthält keine zuverlässig zuordenbare Bindungsquelle. "
                    "Wenn Sie Daten ändern, wird sie aus der aktuellen Vorlage neu aufgebaut; "
                    "individuelle Layoutänderungen können verloren gehen. Daten bearbeiten?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return None
            editor._legacy_rebuild_confirmed = True
        else:
            QMessageBox.warning(editor, "Historisches Dokumentlayout",
                "Die Bindungsquelle dieses alten Dokuments ist nicht mehr verfügbar. "
                "Eine automatische Aktualisierung des Layouts ist deshalb nicht möglich.")
            return None
    if contract:
        editor._vertragseditor_daten_fokus = True
        combo = editor._vertragsausgabe
        refresh_output_choices(editor, combo=combo, standardtext=combo.itemText(0))
    else:
        refresh_output_choices(editor)
    dialog=getattr(editor,'_designer_data_dialog',None)
    if dialog is None:
        if getattr(editor, "_embedded_original_designer", False):
            class OriginalDataDialog(QDialog):
                def accept(self):
                    if sync_original_designer(editor):
                        super().accept()
                def reject(self):
                    # Eingaben befinden sich im echten Hostformular. Schließen
                    # übernimmt deshalb ebenfalls den aktuellen Stand.
                    self.accept()
            dialog = OriginalDataDialog(editor)
        else:
            dialog = QDialog(editor)
        dialog.setObjectName('designerDataDialog')
        dialog.setStyleSheet(DESIGNER_COLORS)
        nummer = editor.vertragsfelder["nummer"].text() if contract else editor.e_nummer.text()
        dialog.setWindowTitle('Dokumentdaten · '+nummer)
        from ui.taskbar_icon import set_designer_window_icon
        set_designer_window_icon(dialog)
        dialog.setWindowModality(Qt.WindowModal)
        from ui.sizing import fit_to_screen
        fit_to_screen(dialog,800,660,min_w=620,min_h=430)
        layout=QVBoxLayout(dialog)
        kind = (editor._vertragsart.currentText() if contract else
                editor.auftragsart.currentText() if getattr(editor, 'auftragsart', None) is not None else editor.typ)
        layout.addWidget(QLabel('Dokumenttyp: '+kind+' (festgelegt)'))
        layout.addWidget(editor.form_tabs,1)
        apply=QPushButton('Übernehmen und schließen')
        apply.clicked.connect(dialog.accept)
        layout.addWidget(apply)
        if not getattr(editor, "_embedded_original_designer", False):
            dialog.finished.connect(lambda *_:sync_designer(editor))
        editor._designer_data_dialog=dialog
    if title:
        for i in range(editor.form_tabs.count()):
            if editor.form_tabs.isTabVisible(i) and editor.form_tabs.tabText(i) == title:
                editor.form_tabs.setCurrentIndex(i)
                break
    dialog.show();editor.form_tabs.show();dialog.raise_();dialog.activateWindow()
    if focus_widget is not None:
        for scroll in editor.form_tabs.currentWidget().findChildren(QScrollArea):
            if scroll.isAncestorOf(focus_widget):
                scroll.ensureWidgetVisible(focus_widget)
                break
        focus_widget.setFocus()
    return dialog
