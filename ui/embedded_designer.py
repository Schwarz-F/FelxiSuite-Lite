"""Full-width designer with a separate, data-only editing dialog."""
import hashlib
import json
import sys
from pathlib import Path
from PySide6.QtCore import QTimer,Qt,QUrl,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel,QScrollBar,QDialog,QVBoxLayout,QPushButton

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


def sync_designer(editor):
    if not getattr(editor,'_embedded_designer',False):return
    record=editor._pseudo_record().copy()
    record.pop('reportlab_dokument_spec',None);record.pop('reportlab_original_pdf',None)
    cfg=editor._aktive_formular_cfg()
    signature=hashlib.sha256(json.dumps([record,cfg,editor.app.get_company_data()],sort_keys=True,default=str).encode()).hexdigest()
    if signature==getattr(editor,'_embedded_data_signature',None):return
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
    from integrations.reportlab_designer.vendor.document_session import host_configure
    host_configure(editor._reportlab_dokument_session,editor.e_nummer.text(),
                   [editor.form_tabs.tabText(i) for i in range(editor.form_tabs.count())],embedded=True)
    editor.setWindowTitle('Dokumenteditor · '+editor.e_nummer.text())
    editor._sortware_editor_aktion('sync')
    editor._embedded_data_signature=signature


def detach_designer_window(editor):
    """Leave a caller's modal exec loop while retaining the live document."""
    if getattr(editor,'_designer_detached',False):return
    editor._designer_detached=True
    keep=getattr(editor.app,'_open_document_designers',None)
    if keep is None:keep=editor.app._open_document_designers=set()
    keep.add(editor)
    editor.finished.connect(lambda *_:keep.discard(editor))
    # Do not emit finished: that would shut down this document's preview/server.
    with QSignalBlocker(editor):
        editor.done(0)
    editor.setModal(False)
    editor.setWindowModality(Qt.NonModal)
    editor.setParent(None,Qt.Window|Qt.WindowCloseButtonHint|Qt.WindowMinMaxButtonsHint)
    from ui.sizing import app_icon
    editor.setWindowIcon(app_icon())
    editor.layout().setContentsMargins(0,0,0,0)
    editor.layout().setSpacing(0)
    editor._designer_right_host.layout().setContentsMargins(0,0,0,0)
    editor._designer_right_host.layout().setSpacing(0)
    editor._layout_splitter.setHandleWidth(0)
    editor.show()


def install_designer(editor, session):
    """Dokumenteditor zunächst nativ starten, mit isolierter macOS-Prüfung.

    Unter macOS wird Chromium zuerst in einem separaten, datenlosen Prozess
    geprüft. Der echte Editor bleibt anschließend als QWebEngineView im
    Sortware-Fenster. Nur bei Fehlern wird der Standardbrowser verwendet.
    """
    if getattr(editor, '_embedded_designer', False):
        return
    editor._embedded_designer = True
    editor._editor_footer.hide()
    editor.setStyleSheet(editor.styleSheet() + DESIGNER_COLORS)
    from ui.document_editor_layout import form_tabs_qss
    editor.form_tabs.setStyleSheet(form_tabs_qss(designer=True))
    detach_designer_window(editor)
    label = QLabel('Dokumenteditor wird gestartet …')
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    host = editor._designer_right_host
    for i in range(host.layout().count()):
        widget = host.layout().itemAt(i).widget()
        if widget:
            widget.hide()
    host.layout().addWidget(label, 1)
    editor.b_reportlab_dokument.hide()
    for combo in (getattr(editor, 'typ_combo', None), getattr(editor, 'auftragsart', None)):
        if combo is not None:
            combo.setEnabled(False)
            editor.gb_k.layout().setRowVisible(combo, False)
    editor._layout_splitter.widget(0).hide()
    editor._embedded_designer_timer = QTimer(editor)
    editor._embedded_designer_timer.setInterval(150)
    attempts = [0]
    editor._designer_browser_fallback = False

    def make_window():
        editor._layout_splitter.widget(0).hide()
        editor._layout_splitter.setSizes([0, 1500])
        editor.setWindowTitle('Dokumenteditor · ' + editor.e_nummer.text())
        from ui.sizing import app_icon
        editor.setWindowIcon(app_icon())
        editor.setWindowFlags(Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint)
        editor.showMaximized()
        # Unter Windows ist dies ein Taskleisten-Fenster; auf macOS
        # bleiben die gewohnten nativen Fensterknöpfe erhalten.
        if sys.platform == 'win32':
            editor.setAttribute(Qt.WA_NativeWindow, True)
            from ui.taskbar_icon import set_taskbar_icon
            set_taskbar_icon(editor, designer=True)
        for bar in editor.findChildren(QScrollBar):
            bar.setTracking(True)
            if not bar.property('_sortware_direct_scroll'):
                bar.sliderMoved.connect(bar.setValue)
                bar.setProperty('_sortware_direct_scroll', True)

    def ready():
        attempts[0] += 1
        file = Path(session).with_suffix('.server.json')
        if not file.is_file():
            child = getattr(editor, '_reportlab_editor_prozess', None)
            if child is not None and child.poll() is not None:
                logfile = Path(getattr(child, '_sortware_startlog', ''))
                details = (logfile.read_text(encoding='utf-8', errors='replace')[-1000:]
                           if logfile.is_file() else '')
                label.setText('Dokumenteditor konnte nicht gestartet werden.\n' +
                              (details or 'Bitte das Startprotokoll prüfen.'))
                editor._embedded_designer_timer.stop()
                return
            if attempts[0] > 200:
                label.setText('Designer konnte nicht gestartet werden. Details im Startprotokoll.')
                editor._embedded_designer_timer.stop()
            return

        editor._embedded_designer_timer.stop()
        try:
            url = json.loads(file.read_text(encoding='utf-8'))['url']
            from urllib.parse import urlsplit
            parsed = urlsplit(url)
            if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost'} or not parsed.port:
                raise ValueError('Die Dokumentsitzung hat keine gültige lokale Serveradresse.')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            label.setText('Dokumenteditor konnte nicht geladen werden: ' + str(exc))
            return

        def is_alive():
            # Ein Preflight kann später fertig sein als das Elternfenster.
            try:
                from shiboken6 import isValid
                return isValid(editor) and isValid(host) and editor.isVisible()
            except RuntimeError:
                return False

        def fallback(reason):
            if not is_alive() or editor._designer_browser_fallback:
                return
            editor._designer_browser_fallback = True
            view = getattr(editor, '_embedded_web_view', None)
            if view is not None:
                try:
                    view.stop()
                    host.layout().removeWidget(view)
                    view.deleteLater()
                except RuntimeError:
                    pass
                editor._embedded_web_view = None
            info = QLabel(
                'Der integrierte Dokumenteditor konnte nicht geladen werden.\n'
                'Die Bearbeitung ist weiterhin im Standardbrowser möglich.\n\n'
                + reason[:850], host)
            info.setAlignment(Qt.AlignCenter)
            info.setWordWrap(True)
            host.layout().addWidget(info, 1)
            try:
                from shiboken6 import isValid
                if isValid(label):
                    label.hide()
            except RuntimeError:
                pass
            open_button = QPushButton('Dokumenteditor im Browser öffnen', host)
            open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
            host.layout().addWidget(open_button)
            data_button = QPushButton('Dokumentdaten bearbeiten', host)
            data_button.clicked.connect(lambda: open_data_dialog(editor))
            host.layout().addWidget(data_button)
            make_window()
            if not QDesktopServices.openUrl(QUrl(url)):
                info.setText(info.text() + '\n\nDer Standardbrowser konnte nicht geöffnet werden.')
            try:
                sync_designer(editor)
            except Exception as exc:
                info.setText(info.text() + '\nSynchronisierung: ' + str(exc))

        def open_embedded(ok, reason):
            if not is_alive():
                return
            if not ok:
                fallback(reason)
                return
            try:
                from PySide6.QtWebEngineWidgets import QWebEngineView
                from PySide6.QtWebEngineCore import QWebEngineSettings
                view = QWebEngineView(host)
                view.setObjectName('sortwareDocumentWebView')
                view.settings().setAttribute(QWebEngineSettings.ScrollAnimatorEnabled, False)
                editor._embedded_web_view = view
                host.layout().addWidget(view, 1)
                label.hide()

                def loaded(success):
                    if editor._designer_browser_fallback or not is_alive():
                        return
                    if success:
                        label.deleteLater()
                    else:
                        fallback('Die lokale Editor-Seite konnte in QtWebEngine nicht geladen werden.')

                view.loadFinished.connect(loaded)
                view.page().renderProcessTerminated.connect(
                    lambda *_: fallback('Der QtWebEngine-Renderprozess wurde beendet.'))
                make_window()
                view.setUrl(QUrl(url))
                sync_designer(editor)
            except (ImportError, OSError, RuntimeError) as exc:
                fallback('QtWebEngine konnte nicht initialisiert werden: ' + str(exc))
            except Exception as exc:
                # Auch Fehler beim Konfigurieren der nativen Oberfläche
                # sollen das bearbeitbare Dokument nicht unzugänglich machen.
                fallback('Der integrierte Editor konnte nicht geöffnet werden: ' + str(exc))

        if sys.platform == 'darwin':
            label.setText('Integrierter Dokumenteditor wird vorbereitet …')
        from ui.webengine_health import pruefe_webengine
        pruefe_webengine(open_embedded)

    editor._embedded_designer_timer.timeout.connect(ready)
    editor._embedded_designer_timer.start()

def open_data_dialog(editor,title=None):
    """Move the existing data widgets into an owned dialog, never a second form."""
    from ui.ausgabetypen_dialog import refresh_output_choices
    refresh_output_choices(editor)
    dialog=getattr(editor,'_designer_data_dialog',None)
    if dialog is None:
        dialog=QDialog(editor)
        dialog.setObjectName('designerDataDialog')
        dialog.setStyleSheet(DESIGNER_COLORS)
        dialog.setWindowTitle('Dokumentdaten · '+editor.e_nummer.text())
        dialog.setWindowModality(Qt.WindowModal)
        from ui.sizing import fit_to_screen
        fit_to_screen(dialog,800,660,min_w=620,min_h=430)
        layout=QVBoxLayout(dialog)
        kind=(editor.auftragsart.currentText() if getattr(editor,'auftragsart',None) is not None else editor.typ)
        layout.addWidget(QLabel('Dokumenttyp: '+kind+' (festgelegt)'))
        layout.addWidget(editor.form_tabs,1)
        apply=QPushButton('Übernehmen und schließen')
        apply.clicked.connect(dialog.accept)
        layout.addWidget(apply)
        dialog.finished.connect(lambda *_:sync_designer(editor))
        editor._designer_data_dialog=dialog
    if title:
        for i in range(editor.form_tabs.count()):
            if editor.form_tabs.tabText(i)==title:editor.form_tabs.setCurrentIndex(i);break
    dialog.show();dialog.raise_();dialog.activateWindow()
    return dialog
