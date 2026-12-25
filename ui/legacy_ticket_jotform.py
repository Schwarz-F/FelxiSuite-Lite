'''Original R84 form, separate from the native private GitHub support flow.'''
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

# Recovered unchanged from the R84 source and its release documentation.
TICKET_FORM_URL = "https://form.jotform.com/263046938378066"


def _make_web_view(parent, dialog):
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView

    view = QWebEngineView(parent)
    profile = QWebEngineProfile(dialog)  # temporary, no shared browser cookies
    page = QWebEnginePage(profile, view)
    permissions = getattr(page, 'permissionRequested', None)
    if permissions is not None:
        permissions.connect(lambda permission: permission.deny())
    view.setPage(page)
    return view


def open_legacy_ticket(parent=None):
    '''Load only the original URL; never prefill the form or send anything.'''
    from shiboken6 import isValid
    from ui.webengine_health import pruefe_webengine

    dialog = QDialog(parent)
    dialog.setObjectName("legacyJotformTicketDialog")
    dialog.setWindowTitle("Legacy-Ticket (Jotform)")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(920, 705)
    layout = QVBoxLayout(dialog)
    intro = QLabel("Externes Jotform-Formular. FelxiSuite fügt keine Diagnosedaten, "
                   "Dateien oder Zugangsdaten hinzu und sendet nichts automatisch ab.")
    intro.setWordWrap(True)
    layout.addWidget(intro)
    status = QLabel("Jotform wird vorbereitet …")
    status.setObjectName("legacyJotformStatus")
    status.setWordWrap(True)
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)
    frame = QFrame(dialog)
    frame_layout = QVBoxLayout(frame)
    frame_layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(frame, 1)
    row = QHBoxLayout()
    refresh = QPushButton("Neu laden")
    refresh.setEnabled(False)
    row.addWidget(refresh)
    browser = QPushButton("Im Browser öffnen")
    browser.setObjectName("legacyJotformBrowser")
    row.addWidget(browser)
    row.addStretch(1)
    close = QPushButton("Schließen")
    close.clicked.connect(dialog.close)
    row.addWidget(close)
    layout.addLayout(row)
    current = {"view": None, "fallback": False}

    def open_browser():
        if not QDesktopServices.openUrl(QUrl(TICKET_FORM_URL)):
            status.setText("Der Browser konnte nicht geöffnet werden. Formularadresse: " + TICKET_FORM_URL)

    browser.clicked.connect(open_browser)

    def alive():
        return isValid(dialog) and dialog.isVisible()

    def fallback():
        if not alive() or current["fallback"]:
            return
        current["fallback"] = True
        view, current["view"] = current["view"], None
        if view is not None:
            view.stop()
            frame_layout.removeWidget(view)
            view.hide()
            view.deleteLater()
        refresh.setEnabled(False)
        status.setText("Das integrierte Formular ist nicht verfügbar. Öffne Jotform mit „Im Browser öffnen“.")

    def loaded(ok):
        if not alive() or current["fallback"]:
            return
        if ok:
            status.setText("Formular geöffnet. Angaben und Anhänge sendest du selbst in Jotform ab.")
        else:
            fallback()

    def start_embedded(ok, _reason):
        if not alive():
            return
        if not ok:
            fallback()
            return
        try:
            view = current["view"] = _make_web_view(frame, dialog)
            frame_layout.addWidget(view)
            view.loadFinished.connect(loaded)
            view.page().renderProcessTerminated.connect(lambda *_: fallback())
            refresh.setEnabled(True)
            status.setText("Jotform wird geladen …")
            view.setUrl(QUrl(TICKET_FORM_URL))
        except (ImportError, OSError, RuntimeError):
            fallback()

    refresh.clicked.connect(lambda: current["view"].reload() if current["view"] is not None else None)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    pruefe_webengine(start_embedded)
    return dialog
