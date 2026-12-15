"""Integriertes Supportformular (Datei → Support-Ticket / Fehler melden).

Das externe Jotform wird nur nach Nutzerklick geladen. Es werden keine
Dokumente, Screenshots, Kundendaten oder Protokolle automatisch übertragen.
Unter macOS ist das native Qt-Fenster der Standard; nur bei fehlerhafter
QtWebEngine-Vorprüfung oder einem Ladefehler wird der Browser verwendet.
"""

# Originales vom Benutzer freigegebenes Formular, ohne zusätzliche Parameter.
TICKET_FORM_URL = "https://form.jotform.com/263046938378066"


def support_form_oeffnen(parent=None):
    """Qt-Dialog mit WebEngine und nicht-blockierender macOS-Absturzprüfung."""
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (
        QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
        QPushButton, QVBoxLayout,
    )

    url = QUrl(TICKET_FORM_URL)
    dialog = QDialog(parent)
    dialog.setObjectName("supportTicketDialog")
    dialog.setWindowTitle("Support-Ticket / Fehler melden")
    dialog.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint)
    dialog.setAttribute(Qt.WA_DeleteOnClose, True)
    screen = QApplication.primaryScreen()
    if screen:
        available = screen.availableGeometry()
        dialog.resize(min(1000, max(700, available.width() - 100)),
                      min(800, max(520, available.height() - 100)))
    else:
        dialog.resize(1000, 760)
    dialog.setMinimumSize(620, 470)

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(8)
    intro = QLabel(
        "Fehler oder Verbesserungsvorschlag an den IT-Support melden. "
        "Das Formular ist ein externer Dienst (Jotform). "
        "Anhänge und Angaben werden nur nach dem Absenden übermittelt.", dialog)
    intro.setWordWrap(True)
    intro.setObjectName('supportTicketIntro')
    layout.addWidget(intro)
    status = QLabel("Integriertes Supportformular wird vorbereitet …", dialog)
    status.setObjectName('supportTicketStatus')
    status.setWordWrap(True)
    layout.addWidget(status)

    web_frame = QFrame(dialog)
    web_frame.setObjectName('supportTicketWebFrame')
    frame_layout = QVBoxLayout(web_frame)
    frame_layout.setContentsMargins(0, 0, 0, 0)
    frame_layout.setSpacing(0)
    layout.addWidget(web_frame, 1)

    row = QHBoxLayout()
    row.setSpacing(8)
    refresh = QPushButton('Neu laden', dialog)
    refresh.setProperty('class', 'secondary')
    row.addWidget(refresh)
    browser = QPushButton('Im Browser öffnen', dialog)
    browser.setProperty('class', 'secondary')
    browser.setToolTip('Nur bei Problemen mit der eingebetteten Ansicht erforderlich')
    browser.clicked.connect(lambda: QDesktopServices.openUrl(url))
    row.addWidget(browser)
    row.addStretch(1)
    close = QPushButton('Schließen', dialog)
    close.setProperty('class', 'secondary')
    close.clicked.connect(dialog.close)
    row.addWidget(close)
    layout.addLayout(row)

    current = {'view': None, 'fallback': False}

    def alive():
        try:
            from shiboken6 import isValid
            return isValid(dialog) and dialog.isVisible()
        except RuntimeError:
            return False

    def fallback(reason):
        if not alive() or current['fallback']:
            return
        current['fallback'] = True
        view = current['view']
        if view is not None:
            view.stop()
            frame_layout.removeWidget(view)
            view.deleteLater()
            current['view'] = None
        message = QLabel(
            'Die integrierte Ansicht ist momentan nicht verfügbar.\n'
            'Das Supportformular wird deshalb im Standardbrowser geöffnet.\n\n'
            + reason[:650], web_frame)
        message.setAlignment(Qt.AlignCenter)
        message.setWordWrap(True)
        frame_layout.addWidget(message, 1)
        status.setText('Browser-Fallback aktiviert')
        if not QDesktopServices.openUrl(url):
            message.setText(message.text() + '\n\nBitte manuell öffnen: ' + TICKET_FORM_URL)

    def open_embedded(ok, reason):
        if not alive():
            return
        if not ok:
            fallback(reason)
            return
        try:
            # Lazy-Import: beim Anwendungsstart darf Chromium nicht geladen werden.
            from PySide6.QtWebEngineWidgets import QWebEngineView
            view = QWebEngineView(web_frame)
            view.setObjectName('supportTicketWebView')
            current['view'] = view
            frame_layout.addWidget(view)
            status.setText('Supportformular wird geladen …')

            def loaded(success):
                if current['fallback'] or not alive():
                    return
                if success:
                    status.setText('Supportformular geöffnet. Angaben und Anhänge werden '
                                   'erst nach dem Absenden übermittelt.')
                else:
                    fallback('Das externe Formular konnte in QtWebEngine nicht geladen werden.')

            view.loadFinished.connect(loaded)
            view.page().renderProcessTerminated.connect(
                lambda *_: fallback('Der QtWebEngine-Renderprozess wurde beendet.'))
            view.setUrl(url)
        except (ImportError, OSError, RuntimeError) as exc:
            fallback('QtWebEngine konnte nicht gestartet werden: ' + str(exc))

    refresh.clicked.connect(lambda: current['view'].reload()
                            if current['view'] is not None and not current['fallback']
                            else QDesktopServices.openUrl(url))
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    from ui.webengine_health import pruefe_webengine
    pruefe_webengine(open_embedded)
    return dialog
