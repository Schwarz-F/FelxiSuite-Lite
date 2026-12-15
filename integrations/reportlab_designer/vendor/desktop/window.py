"""Hauptfenster der Desktop-Shell.

Bauweise wie eine Electron-Anwendung: eine Chromium-Ansicht
(``QWebEngineView``) trägt die komplette Weboberfläche, das Python-Shell
liefert Menüleiste, Statusleiste, Kontextmenü und die nativen Dateidialoge.

Brücken zwischen Seite und Shell:

* **Seite → Shell:** ``document.title`` (Fenstertitel samt Änderungsmarkierung
  „●“) und Chryomiums Anfragen nach Dateien/Downloads, die hier in
  ``QFileDialog`` übersetzt werden.
* **Shell → Seite:** ``runJavaScript()`` – die Menüeinträge rufen dieselben
  Funktionen auf wie die Buttons in der Oberfläche.

Seiteneigene Tastenkürzel (Strg+S, Strg+O, Strg+Z …) bleiben denbew auf der
Seite; im Menü stehen sie als Hinweistext, **nicht** als aktives Qt-Kürzel –
sonst würde Qt das Ereignis abfangen und die Seite bekäme es nie.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, QStandardPaths, QUrl, Qt
from PySide6.QtGui import (
    QAction,
    QCursor,
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
)
# Qt 6.11 hat die Klassen umgezogen/umbenannt – für ältere Installationen
# gibt es diese Rückfallebenen.
try:                                     # Qt ≥ 6.9: Seite im Core-Modul
    from PySide6.QtWebEngineCore import QWebEnginePage
except ImportError:                      # pragma: no cover – älteres Qt
    from PySide6.QtWebEngineWidgets import QWebEnginePage

try:                                     # Qt ≥ 6.7: Download heißt …Request
    from PySide6.QtWebEngineCore import QWebEngineDownloadRequest as DownloadRequest
except ImportError:                      # pragma: no cover – älteres Qt
    from PySide6.QtWebEngineCore import QWebEngineDownloadItem as DownloadRequest

from PySide6.QtWebEngineWidgets import QWebEngineView

from .icons import anwendungs_icon, klassensymbol_setzen, svg_icon, symbolantwort_setzen
from .sizing import fit_to_screen
from .theme import ACCENT_LIGHT, DIM

TITEL = "ReportLab Document Designer"
MARKE = "●"          # Änderungsmarkierung im Fenstertitel

_DATEIFILTER = {
    ".json": "Designer-Vorlagen (*.json)",
    ".pdf": "PDF-Dokumente (*.pdf)",
    ".py": "Python-Skripte (*.py)",
    ".md": "Markdown-Dateien (*.md)",
    ".html": "HTML-Dateien (*.html)",
}


# ------------------------------------------------------------- Hilfsfunktionen


def _web_action(name: str):
    """``QWebEnginePage.WebAction.<name>`` auflösen (auch ohne Namensraum)."""
    scoped = getattr(QWebEnginePage, "WebAction", None)
    aktion = getattr(scoped, name, None) if scoped is not None else None
    if aktion is None:
        aktion = getattr(QWebEnginePage, name, None)
    return aktion


def _ausfuehren(page: QWebEnginePage, name: str) -> None:
    """WebAction auslösen, falls die Qt-Version sie kennt."""
    aktion = _web_action(name)
    if aktion is not None:
        page.triggerAction(aktion)


def _download_fertig(item: DownloadRequest) -> bool:
    """True, wenn der Download sauber abgeschlossen wurde."""
    scoped = getattr(item, "DownloadState", None)
    ziel = getattr(scoped, "DownloadCompleted", None) if scoped else None
    if ziel is None:
        ziel = getattr(DownloadRequest, "DownloadCompleted", None)
    try:
        return ziel is not None and item.state() == ziel
    except Exception:  # noqa: BLE001 – Zustand nicht auswertbar
        return False


class DesignerPage(QWebEnginePage):
    """Seite, die „Datei öffnen“ an den nativen Dialog der Shell übergibt."""

    def __init__(self, fenster: "DesignerFenster", parent=None) -> None:
        super().__init__(parent)
        self.fenster = fenster

    def chooseFiles(self, mode, initial_files=None, accepted_mime_types=None):
        """Von Chromium aufgerufen, wenn die Seite einen Dateiinput öffnet."""
        return self.fenster.nativer_oeffnen_dialog()


class DesignerView(QWebEngineView):
    """Ansicht mit deutschem Kontextmenü.

    Qt 6.9 hat das Signal ``QWebEnginePage.contextMenuRequested`` entfernt;
    abgefangen wird deshalb hier – ohne ``super()``-Aufruf erscheint das
    englische Chromium-Standardmenü nicht.
    """

    def __init__(self, fenster: "DesignerFenster", parent=None) -> None:
        super().__init__(parent)
        self.fenster = fenster

    def contextMenuEvent(self, event) -> None:  # noqa: N802 – Qt-Name
        del event
        if hasattr(self.page(), "contextMenuRequested"):
            return                      # Signal übernimmt (ältere Qt-Version)
        self.fenster._kontextmenu(self.fenster.letzte_kontext_anfrage())


# ------------------------------------------------------------------- Fenster


class DesignerFenster(QMainWindow):
    """Shell-Fenster mit Menüleiste, Statusleiste und Webansicht."""

    def __init__(self, url: str, server=None) -> None:
        super().__init__()
        self.setObjectName("hauptfenster")
        self.url = url
        self.sortware_mode = "sortware_token=" in url
        self.server = server
        self._zoom_faktor = 1.0          # Ansichtszoom, siehe _zoom()
        self.setWindowTitle(TITEL)
        self.setWindowIcon(anwendungs_icon())
        # Taskleiste: Windows-11 holt das Symbol über WM_GETICON – Qt
        # antwortet dort mit einem Handle, das außerhalb des Prozesses
        # ungültig ist (Fehler 1402), also fällt Explorer auf die .exe
        # zurück und zeigt das Python-Logo. Beides nachtragen: die
        # Fensterprozedur (eigene Antwort) und die Fensterklasse.
        klassensymbol_setzen(int(self.winId()))
        symbolantwort_setzen(int(self.winId()))
        fit_to_screen(self, 1500, 960, min_w=1080, min_h=700)

        # ---------------------------------------------------------- Ansicht
        self.view = DesignerView(self, self)
        self.page = DesignerPage(self, self.view)
        self.view.setPage(self.page)

        self.page.titleChanged.connect(self._titel_geaendert)
        self.page.loadStarted.connect(self._laden_gestartet)
        self.page.loadProgress.connect(self._laden_fortschritt)
        self.page.loadFinished.connect(self._laden_fertig)
        self.page.profile().downloadRequested.connect(self._download_gebeten)
        if hasattr(self.page, "newWindowRequested"):
            self.page.newWindowRequested.connect(self._vorschau_im_browser)
        # Rechtsklick: Qt 6.9+ hat kein Signal mehr, dann fängt die Ansicht
        # das Ereignis selbst ab (siehe DesignerView.contextMenuEvent).
        if hasattr(self.page, "contextMenuRequested"):
            self.page.contextMenuRequested.connect(self._kontextmenu)

        # Entwicklertools: eigene Ansicht, an das Fenster andockbar
        self.devtools = QWebEngineView(self)
        self.page.setDevToolsPage(self.devtools.page())
        self.dock = QDockWidget("Entwicklertools", self)
        self.dock.setObjectName("dockDevtools")
        self.dock.setWidget(self.devtools)
        self.dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea
                                  | Qt.DockWidgetArea.RightDockWidgetArea)
        self.dock.hide()
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)

        self.setCentralWidget(self.view)

        # ------------------------------------------------------------- Shell
        self._menue_bauen()
        self._statusmenue_bauen()
        self._geometrie_wiederherstellen()

        self.view.setUrl(QUrl(url))

    def _vorschau_im_browser(self, request):
        """Vorschau im Standardbrowser, niemals in einer weiteren Designer-Ansicht."""
        url = request.requestedUrl()
        origin = QUrl(self.url)
        if (url.scheme() in ("http", "https")
                and url.host() == origin.host() and url.port() == origin.port()
                and url.path().startswith("/api/preview/browser/")):
            QDesktopServices.openUrl(url)

    # ------------------------------------------------------------- Menüleiste

    def _aktion(self, text: str, slot, *, icon_key: str | None = None,
                shortcut: str | None = None, hinweis: str | None = None,
                tip: str | None = None, checkable: bool = False) -> QAction:
        """Menüeintrag erzeugen.

        ``shortcut`` ist ein **echtes** Qt-Kürzel (greift vor der Seite),
        ``hinweis`` nur ein rechts stehender Text – für alles, was die Seite
        selbst behandelt, damit ihr Tastaturgriff erhalten bleibt.
        """
        beschriftung = text + (("\t" + hinweis) if hinweis else "")
        aktion = QAction(beschriftung, self)
        if icon_key:
            aktion.setIcon(svg_icon(icon_key))
        if shortcut:
            aktion.setShortcut(QKeySequence(shortcut))
        if tip:
            aktion.setToolTip(tip)
        if checkable:
            aktion.setCheckable(True)
        aktion.triggered.connect(slot)
        return aktion

    def _menue_bauen(self) -> None:
        bar = self.menuBar()

        # ----------------------------------------------------------- Datei
        m_datei = bar.addMenu("Datei")
        m_datei.addAction(self._aktion(
            "Neu", self._neu, icon_key="new", shortcut="Ctrl+N",
            tip="Neues leeres Dokument anlegen"))
        m_datei.addAction(self._aktion(
            "Öffnen …", self._oeffnen, icon_key="open", hinweis="Strg+O",
            tip="Dokumentvorlage oder Ausgabetyp öffnen" if self.sortware_mode else "Vorlage aus einer JSON-Datei öffnen"))
        m_datei.addAction(self._aktion(
            "Speichern", self._speichern, icon_key="save", hinweis="Strg+S",
            tip="Vorlage als JSON-Datei speichern"))
        m_datei.addSeparator()
        m_datei.addAction(self._aktion(
            "Systemvorlagen …" if self.sortware_mode else "Beispiel öffnen …",
            self._beispiel, icon_key="folder"))
        m_datei.addSeparator()
        m_datei.addAction(self._aktion(
            "Vorschau im Browser" if self.sortware_mode else "PDF erzeugen …",
            self._pdf, icon_key="pdf", shortcut="Ctrl+P",
            tip="Generiertes PDF im Standardbrowser öffnen" if self.sortware_mode else "PDF erzeugen"))
        if not self.sortware_mode:
            m_datei.addAction(self._aktion(
                "PDF-Vorschau", self._pdf_vorschau, icon_key="eye"))
            m_datei.addAction(self._aktion(
                "Python-Code …", self._code, icon_key="code"))
            m_datei.addAction(self._aktion(
                "KI-Dokumentation …", self._doku, icon_key="book"))
        m_datei.addSeparator()
        m_datei.addAction(self._aktion(
            "Beenden", self.close, icon_key="close", shortcut="Ctrl+Q"))

        # -------------------------------------------------------- Bearbeiten
        m_bearb = bar.addMenu("Bearbeiten")
        m_bearb.addAction(self._aktion(
            "Rückgängig", self._rueckgaengig, icon_key="undo", hinweis="Strg+Z"))
        m_bearb.addAction(self._aktion(
            "Wiederholen", self._wiederholen, icon_key="redo", hinweis="Strg+Y"))
        m_bearb.addSeparator()
        m_bearb.addAction(self._aktion(
            "Duplizieren", self._duplizieren, icon_key="copy", hinweis="Strg+D"))
        m_bearb.addAction(self._aktion(
            "Löschen", self._loeschen, icon_key="trash", hinweis="Entf"))
        m_bearb.addSeparator()
        m_bearb.addAction(self._aktion(
            "Prüfen", self._pruefen, icon_key="check",
            tip="Spezifikation auf Warnungen prüfen"))

        # ----------------------------------------------------------- Ansicht
        m_sicht = bar.addMenu("Ansicht")
        m_sicht.addAction(self._aktion(
            "Vergrößern", lambda: self._zoom(+1), icon_key="zoomin",
            shortcut="Ctrl++",
            tip="Oberfläche vergrößern – das Seitenzoom steht in der Leiste "
                "über dem Blatt"))
        m_sicht.addAction(self._aktion(
            "Verkleinern", lambda: self._zoom(-1), icon_key="zoomout",
            shortcut="Ctrl+-"))
        m_sicht.addAction(self._aktion(
            "Ansicht zurücksetzen", lambda: self._zoom(0), icon_key="layers",
            shortcut="Ctrl+0",
            tip="Ansicht auf 100 % zurücksetzen"))
        m_sicht.addSeparator()
        m_sicht.addAction(self._aktion(
            "Neu laden", self.view.reload, icon_key="refresh", shortcut="F5"))
        self.act_vollbild = self._aktion(
            "Vollbild", self._vollbild, icon_key="fullscreen", shortcut="F11",
            checkable=True)
        m_sicht.addAction(self.act_vollbild)
        self.act_devtools = self._aktion(
            "Entwicklertools", self._devtools, icon_key="tools", shortcut="F12",
            checkable=True)
        m_sicht.addAction(self.act_devtools)
        m_sicht.addSeparator()
        m_sicht.addAction(self._aktion(
            "Im Browser öffnen", self._im_browser, icon_key="globe",
            tip="Die Oberfläche im Standardbrowser öffnen"))

        # ------------------------------------------------------------- Hilfe
        m_hilfe = bar.addMenu("Hilfe")
        # Ersatz für die frühere Statusleiste am unteren Fensterrand:
        # Status, Adresse und Port stehen hier als Untermenü.
        # „&&“ zeigt in Qt ein echtes & – ein einzelnes & wäre ein
        # Tastenkürzel-Marker („Server Verbindung“ mit unterstrichenem V).
        self.menu_status = QMenu("Server && Verbindung", self)
        self.menu_status.aboutToShow.connect(self._statusmenue_fuellen)
        m_hilfe.addMenu(self.menu_status)
        m_hilfe.addSeparator()
        m_hilfe.addAction(self._aktion(
            "Über den Designer …", self._ueber, icon_key="info"))
        # Document tools live in the web ribbon. Keep actions for existing
        # shortcuts/internal callers without a second visible menu strip.
        bar.setNativeMenuBar(False)
        bar.hide()

    # ---------------------------------------------------------------- Status
    #
    # Es gibt bewusst keine Statusleiste mehr. Der Inhalt (Meldung, Adresse,
    # Port, Zoom, Aktionen) steht im Untermenü „Hilfe → Server & Verbindung“
    # und wird beim Öffnen frisch aufgebaut, damit er aktuell ist.

    def _statusmenue_bauen(self) -> None:
        self._status_text = "Verbindung wird aufgebaut …"

    def _statusmenue_fuellen(self) -> None:
        menue = self.menu_status
        menue.clear()

        meldung = menue.addAction(self._status_text)
        meldung.setEnabled(False)

        zoom = menue.addAction(f"Ansicht: {round(self._zoom_faktor * 100)} %")
        zoom.setEnabled(False)

        adresse = menue.addAction(self.url.replace("http://", ""))
        adresse.setEnabled(False)
        adresse.setToolTip(f"Adresse der lokalen Oberfläche: {self.url}")

        menue.addSeparator()

        kopieren = menue.addAction(
            svg_icon("copy", DIM, 16), "Adresse kopieren")
        kopieren.triggered.connect(self._adresse_kopieren)

        oeffnen = menue.addAction(
            svg_icon("globe", DIM, 16), "Im Browser öffnen")
        oeffnen.triggered.connect(self._im_browser)

        laden = menue.addAction(
            svg_icon("refresh", DIM, 16), "Oberfläche neu laden\tF5")
        laden.triggered.connect(self.view.reload)

    def _adresse_kopieren(self) -> None:
        QGuiApplication.clipboard().setText(self.url)
        self._status(f"Adresse kopiert: {self.url}")

    def _status(self, text: str) -> None:
        """Statusmeldung merken – sichtbar im Untermenü „Server & Verbindung“."""
        self._status_text = text

    # ----------------------------------------------------- Seitenzustände

    def _titel_geaendert(self, titel: str) -> None:
        self.setWindowTitle(titel or TITEL)

    def _laden_gestartet(self) -> None:
        self._status("Oberfläche wird geladen …")

    def _laden_fortschritt(self, wert: int) -> None:
        self._status(f"Oberfläche lädt … {int(wert)} %")

    def _laden_fertig(self, ok: bool) -> None:
        # Chromium setzt den Faktor beim Seitenwechsel zurück
        self.page.setZoomFactor(self._zoom_faktor)
        if ok:
            self._status("Bereit")
        else:
            self._status("Oberfläche konnte nicht geladen werden – "
                         "Server prüfen (F5).")

    # -------------------------------------------------------- Datei-Brücken

    def nativer_oeffnen_dialog(self) -> list:
        """Dateiauswahl in nativem Dialog – Rückgabe für ``chooseFiles``."""
        start = self._verzeichnis("oeffnen")
        names, _ = QFileDialog.getOpenFileNames(
            self, "Vorlage öffnen (JSON)", start,
            "Designer-Vorlagen (*.json);;Alle Dateien (*)")
        if names:
            self._merke_verzeichnis(os.path.dirname(names[0]), "oeffnen")
        return list(names)

    def _download_gebeten(self, item: DownloadRequest) -> None:
        """Chromium will etwas speichern → nativen Speicherdialog zeigen."""
        vorschlag = item.suggestedFileName() or "dokument"
        start = self._speicherpfad(vorschlag, self._verzeichnis("speichern"))
        suffix = Path(vorschlag).suffix.lower()
        filter_text = _DATEIFILTER.get(suffix, "Alle Dateien (*)")
        ziel, _ = QFileDialog.getSaveFileName(
            self, "Datei speichern", start, filter_text)

        if not ziel:
            item.cancel()
            self._status("Speichern abgebrochen.")
            return

        self._merke_verzeichnis(os.path.dirname(ziel), "speichern")
        if hasattr(item, "setPath"):
            item.setPath(ziel)
        else:  # ältere Qt-Versionen
            item.setDownloadDirectory(os.path.dirname(ziel))
            item.setDownloadFileName(os.path.basename(ziel))
        item.accept()
        item.downloadFinished.connect(
            lambda it=item: self._download_meldung(it, ziel))

    def _download_meldung(self, item: DownloadRequest, ziel: str) -> None:
        """Abschlussmeldung nach dem Speichern (steht im Status-Untermenü)."""
        if _download_fertig(item):
            self._status(f"Gespeichert: {os.path.basename(ziel)}")
        else:
            self._status(f"Speichern abgebrochen: {os.path.basename(ziel)}")

    @staticmethod
    def _speicherpfad(vorschlag: str, verzeichnis: str) -> str:
        """Vorgeschlagener Speicherpfad.

        Muss eine **Zeichenkette** sein – ``_verzeichnis()`` liefert ``str``
        und QFileDialog erwartet ``str``. (Ein ``verzeichnis / vorschlag``
        mit einem „Pfad“-Objekt stürzte die Shell beim PDF-Download ab.)
        """
        return os.path.join(str(verzeichnis), str(vorschlag))

    # --------------------------------------------------- Verzeichnisverlauf

    def _merke_verzeichnis(self, ordner: str, schluessel: str = "oeffnen") -> None:
        QSettings().setValue(f"ordner/{schluessel}", ordner)

    def _verzeichnis(self, schluessel: str = "oeffnen") -> str:
        gemerkt = QSettings().value(f"ordner/{schluessel}", "")
        if gemerkt and os.path.isdir(str(gemerkt)):
            return str(gemerkt)
        for pfad in (QStandardPaths.StandardLocation.DownloadLocation,
                     QStandardPaths.StandardLocation.DocumentsLocation):
            ordner = QStandardPaths.writableLocation(pfad)
            if ordner and os.path.isdir(ordner):
                return ordner
        return str(Path.home())

    # ------------------------------------------------------- Menü-Slots (JS)

    def _js(self, code: str) -> None:
        """JavaScript in der Seite ausführen (wie der entsprechende Button)."""
        self.page.runJavaScript(code)

    def _neu(self) -> None:
        self._js("newDocument()")

    def _oeffnen(self) -> None:
        self._js("openSpecFile()")

    def _speichern(self) -> None:
        self._js("saveSpecFile()")

    def _beispiel(self) -> None:
        self._js("showExamples()")

    def _pdf(self) -> None:
        self._js("previewPdfInBrowser()" if self.sortware_mode else "downloadPdf()")

    def _pdf_vorschau(self) -> None:
        self._js("buildPreview(true)")

    def _code(self) -> None:
        self._js("showCode()")

    def _doku(self) -> None:
        self._js("showDocs()")

    def _rueckgaengig(self) -> None:
        self._js("undo()")

    def _wiederholen(self) -> None:
        self._js("redo()")

    def _duplizieren(self) -> None:
        self._js("duplicateSelected()")

    def _loeschen(self) -> None:
        self._js("removeSelected()")

    def _pruefen(self) -> None:
        self._js("validateNow(false)")

    # -------------------------------------------------------------- Ansicht

    ZOOM_MIN = 0.5
    ZOOM_MAX = 3.0
    ZOOM_SCHRITT = 0.1

    def _zoom(self, richtung: int) -> None:
        """Ansichtsvergrößerung: größer (>0), kleiner (<0), 100 % (=0).

        Qt 6.9 hat die Zoom-WebActions entfernt, deshalb wird der Faktor
        selbst verwaltet und im Einstellungsstand gemerkt.
        """
        if richtung == 0:
            faktor = 1.0
        else:
            faktor = self._zoom_faktor + richtung * self.ZOOM_SCHRITT
            faktor = min(self.ZOOM_MAX, max(self.ZOOM_MIN, faktor))
        self._zoom_faktor = round(faktor, 2)
        self.page.setZoomFactor(self._zoom_faktor)
        QSettings().setValue("fenster/zoom", self._zoom_faktor)
        self._status(f"Ansicht {round(self._zoom_faktor * 100)} %")

    def _vollbild(self, aktiv: bool) -> None:
        if aktiv:
            self.showFullScreen()
        else:
            self.showNormal()

    def _devtools(self, aktiv: bool) -> None:
        self.dock.setVisible(aktiv)
        if aktiv:
            _ausfuehren(self.page, "InspectElement")

    def _im_browser(self) -> None:
        QDesktopServices.openUrl(QUrl(self.url))
        self._status(f"Im Browser geöffnet: {self.url}")

    def _ueber(self) -> None:
        QMessageBox.about(
            self, "Über den ReportLab Document Designer",
            "<b>ReportLab Document Designer</b><br>"
            "Drag-&amp;-Drop-Dokumentendesigner für ReportLab.<br><br>"
            f"Lokaler Server: <span style='color:{ACCENT_LIGHT}'>{self.url}</span><br>"
            "Oberfläche: Vanillen-JS ohne Build-Schritt, Ausgabe als PDF, "
            "Python-Code und KI-Dokumentation.<br><br>"
            "<span style='color:#8a8a8a'>Desktop-Shell: PySide6 "
            "(Chromium-Ansicht + natives Menü).</span>")

    # ------------------------------------------------------------ Kontextmenü

    def _kontextmenu(self, request=None) -> None:
        """Rechtsklick in der Seite: deutsches Menü statt des englischen
        Chromium-Standardmenüs.

        ``request`` kommt bei älterem Qt vom Signal der Seite, sonst von
        ``DesignerView.contextMenuEvent`` – fehlt er, wird der Menüpunkt an
        der Mausposition geöffnet.
        """
        menue = QMenu(self)
        hist = self.view.history()

        if hist.canGoBack():
            menue.addAction(self._aktion("Zurück", self.view.back, icon_key="undo"))
        if hist.canGoForward():
            menue.addAction(self._aktion("Vor", self.view.forward, icon_key="redo"))
        menue.addAction(self._aktion("Neu laden", self.view.reload, icon_key="refresh"))
        menue.addSeparator()

        hat_text = bool(self.page.selectedText())
        bearbeitbar = bool(getattr(request, "isContentEditable", False))

        act_ausschneiden = QAction(svg_icon("trash", DIM, 16), "Ausschneiden", self)
        act_ausschneiden.setShortcut(QKeySequence("Ctrl+X"))
        act_ausschneiden.setEnabled(bearbeitbar)
        act_ausschneiden.triggered.connect(
            lambda: _ausfuehren(self.page, "Cut"))
        menue.addAction(act_ausschneiden)

        act_kopieren = QAction(svg_icon("copy", DIM, 16), "Kopieren", self)
        act_kopieren.setShortcut(QKeySequence("Ctrl+C"))
        act_kopieren.setEnabled(hat_text or bearbeitbar)
        act_kopieren.triggered.connect(
            lambda: _ausfuehren(self.page, "Copy"))
        menue.addAction(act_kopieren)

        act_einfuegen = QAction(svg_icon("save", DIM, 16), "Einfügen", self)
        act_einfuegen.setShortcut(QKeySequence("Ctrl+V"))
        act_einfuegen.setEnabled(bearbeitbar)
        act_einfuegen.triggered.connect(
            lambda: _ausfuehren(self.page, "Paste"))
        menue.addAction(act_einfuegen)

        act_alle = QAction("Alles markieren", self)
        act_alle.setShortcut(QKeySequence("Ctrl+A"))
        act_alle.triggered.connect(lambda: _ausfuehren(self.page, "SelectAll"))
        menue.addAction(act_alle)

        menue.addSeparator()
        menue.addAction(self._aktion(
            "Quelltext anzeigen", lambda: _ausfuehren(self.page, "ViewSource"),
            icon_key="code"))
        act_dev = self._aktion("Entwicklertools", self._devtools,
                               icon_key="tools")
        act_dev.setCheckable(True)
        act_dev.setChecked(self.dock.isVisible())
        menue.addAction(act_dev)

        menue.exec(self.view.mapToGlobal(self._anfrage_punkt(request)))

    def letzte_kontext_anfrage(self):
        """Letzte ``QWebEngineContextMenuRequest`` der Ansicht auslesen."""
        getter = getattr(self.view, "lastContextMenuRequest", None)
        if getter is None:
            return None
        try:
            return getter() if callable(getter) else getter
        except Exception:  # noqa: BLE001 – Anfrage ungültig/nicht gesetzt
            return None

    @staticmethod
    def _anfrage_punkt(request) -> QPoint:
        """Klickposition der Anfrage – älteres Qt sagt ``pos()``, neueres
        ``position()``; ohne Anfrage die Mausposition."""
        for name in ("position", "pos"):
            methode = getattr(request, name, None)
            if callable(methode):
                try:
                    punkt = methode()
                except Exception:  # noqa: BLE001 – nicht auswertbar
                    punkt = None
                if isinstance(punkt, QPoint):
                    return punkt
        return QPoint(QCursor.pos())

    # ------------------------------------------------------------ Geometrie

    def _geometrie_wiederherstellen(self) -> None:
        settings = QSettings()
        geo = settings.value("fenster/geometrie")
        if geo:
            self.restoreGeometry(geo)
        state = settings.value("fenster/zustand")
        if state:
            try:
                self.restoreState(state)
            except Exception:  # noqa: BLE001 – Dock-Anordnung egal
                pass
        try:
            self._zoom_faktor = float(settings.value("fenster/zoom", 1.0))
        except (TypeError, ValueError):
            self._zoom_faktor = 1.0
        self.page.setZoomFactor(self._zoom_faktor)

    def _geometrie_speichern(self) -> None:
        settings = QSettings()
        settings.setValue("fenster/geometrie", self.saveGeometry())
        settings.setValue("fenster/zustand", self.saveState())

    # ------------------------------------------------------------- Beenden

    def closeEvent(self, event) -> None:  # noqa: N802 – Qt-Name
        """Fenster schließen: bei ungespeicherten Änderungen nachfragen."""
        if MARKE in self.windowTitle():
            antwort = QMessageBox.question(
                self, "Beenden",
                "Das Dokument hat ungespeicherte Änderungen "
                f"(im Titel mit {MARKE} markiert).\n\n"
                "Beim Beenden gehen sie verloren. Vorher mit "
                "„Speichern“ (Strg+S) als Datei sichern?\n\n"
                "Trotzdem beenden?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if antwort != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._geometrie_speichern()
        event.accept()


__all__ = ["DesignerFenster", "DesignerPage", "DesignerView", "TITEL", "MARKE"]
