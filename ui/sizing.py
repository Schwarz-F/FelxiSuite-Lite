"""Hilfsfunktionen für DPI-korrektes Skalieren von Fenstern und Dialogen.

Löst zwei Probleme:
1. Auf High-DPI-Displays (z. B. 125 %/150 % Windows-Skalierung) wurden feste
   Pixelgrößen wie resize(1400, 940) größer als die Arbeitsfläche, wodurch
   Windows das Fenster wie "Vollbild" behandelte und Inhalte abschnitt.
2. Große Dialoge (Auftragserstellung, Positions-Editor, Vorschau, …) ragten
   über den Bildschirmrand, sodass Buttons unter den Rand rutschten.

Lösung:
- main.py aktiviert vor der QApplication die Qt-High-DPI-Policies
  (PassThroughScaling + RoundPreferFloor + HighDPIPixmaps).
- Jedes Fenster/Dialog ruft statt blindem resize() die Funktion
  fit_to_screen(w, h, min_w, min_h) auf: Sie klemmt die Wunschgröße an die
  verfügbare Arbeitsfläche des Bildschirms (inkl. Taskleiste) und setzt
  zusätzlich Mindestgrößen, damit Buttons/Spalten nicht verschwinden.
"""
import os
import platform

from PySide6.QtCore import Qt, QTimer, QObject, QEvent
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QFrame, QHeaderView, QScrollArea, QTableView, QTreeView, QTreeWidget
from shiboken6 import isValid


class _DeferredColumnFit(QObject):
    """Nur sichtbare Tabellen einmal einmessen; versteckte Tabs nicht blockieren."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self._scheduled = False
        view.installEventFilter(self)
        QTimer.singleShot(0, self._when_visible)

    def eventFilter(self, obj, event):
        if obj is self._view and event.type() == QEvent.Show:
            self._when_visible()
        return False

    def _when_visible(self):
        # QTimer.singleShot hält den Python-Callback auch dann noch, wenn
        # Qt dessen C++-Elternobjekt beim Schließen bereits freigegeben hat.
        if not isValid(self) or not isValid(self._view):
            return
        if not self._view.isVisible() or self._scheduled:
            return
        self._scheduled = True
        QTimer.singleShot(0, self._fit)

    def _fit(self):
        if not isValid(self) or not isValid(self._view):
            return
        self._scheduled = False
        if not self._view.isVisible():
            return
        try:
            header = (self._view.header() if isinstance(self._view, (QTreeWidget, QTreeView))
                      else self._view.horizontalHeader())
            if not isValid(header):
                return
            # Unter macOS kann ein initiales ResizeToContents auf großen
            # Qt-Tabellen viele tausend QTextLayout-Messungen auslösen.
            # Die Spalten bleiben dort editierbar; große Listen bekommen
            # sinnvoll begrenzte Standardbreiten statt einer Vollmessung.
            if platform.system() == "Darwin":
                rows = (self._view.topLevelItemCount()
                        if isinstance(self._view, QTreeWidget)
                        else self._view.model().rowCount())
                if rows > 300:
                    return
            for i in range(header.count()):
                if header.sectionResizeMode(i) != QHeaderView.Stretch:
                    self._view.resizeColumnToContents(i)
        except RuntimeError:  # Fenster während des Events bereits gelöscht
            return
        finally:
            # Auch im finally kann das Fenster inzwischen zerstört sein.
            if isValid(self) and isValid(self._view):
                self._view.removeEventFilter(self)
            if isValid(self):
                self.deleteLater()


def editable_columns(view, stretch_last=True):
    """Spalten bleiben verschiebbar; teure Größenmessung nur beim ersten Anzeigen.

    Bisher liefen beim Start QTimer(0)-Aufrufe für alle Tabellen aller
    Module, einschließlich unsichtbarer Tabs. Auf umfangreichen Datenbeständen
    blockierte das den ersten Klick nach der Anmeldung.
    """
    header = (view.header() if isinstance(view, (QTreeWidget, QTreeView))
              else view.horizontalHeader())
    header.setSectionResizeMode(QHeaderView.Interactive)
    header.setStretchLastSection(bool(stretch_last))
    if hasattr(header, "setResizeContentsPrecision"):
        # macOS berechnet Textbreiten teurer als Windows/Fusion.
        header.setResizeContentsPrecision(25 if platform.system() == "Darwin" else 100)
    _DeferredColumnFit(view)
    return view


def set_windows_app_id(app_id="FelxiSuite.Lite"):
    """Windows-Taskleiste: eigene AppUserModelID setzen, damit das
    FelxiSuite-Lite-Icon statt des Python-Icons angezeigt wird.
    Muss VOR dem ersten Fenster aufgerufen werden."""
    if platform.system() == "Windows":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                app_id)
        except Exception:
            pass


def enable_high_dpi():
    """High-DPI-Scaling aktivieren (Muss VOR QApplication geschehen)."""
    # Qt 6 setzt die DPI-Awareness selbst. Ein zusätzliches SetProcessDpiAwareness
    # kann unter Windows E_ACCESSDENIED verursachen und mit Qt konkurrieren.
    # Die Rundung der Qt-Skalierung konfigurieren wir weiterhin vor QApplication.
    # QtWebEngine benötigt auf macOS geteilte Render-Kontexte. Diese
    # Einstellung muss vor dem Erzeugen der QApplication gesetzt sein.
    if platform.system() == "Darwin":
        try:
            from PySide6.QtCore import QCoreApplication
            QCoreApplication.setAttribute(
                Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
        except (AttributeError, RuntimeError):
            pass
    # Qt-Policies (ab Qt 6.x verfügbar, harmlos, falls bereits gesetzt)
    try:
        Qt.HighDpiScaleFactorRoundingPolicy.PassThroughScaling
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.RoundPreferFloor)
    except AttributeError:
        pass
    try:
        from PySide6.QtCore import QT_VERSION_STR  # noqa: F401
        import PySide6.QtCore as QtCore
        # Qt6: AA_EnableHighDpiScaling/AA_UseHighDpiPixmaps sind Standard,
        # aber Pixmaps explizit aktivieren schadet nicht.
        QtCore.QCoreApplication.setAttribute(
            QtCore.Qt.ApplicationAttribute.AA_UseHighDpiPixmaps, True)
    except Exception:
        pass


_ICON_CACHE = None


def compact_display(widget, width=None, *, breakpoint=1400,
                    min_width=1400, min_screen_height=850, min_window_height=760):
    """Qt uses logical pixels: 1920x1080 at 150% is only 1280x720.

    Both the actual content width and the available screen height matter.
    Never infer available space from the physical monitor resolution.
    """
    width = widget.width() if width is None else width
    screen = widget.screen() or QGuiApplication.primaryScreen()
    area = screen.availableGeometry() if screen else None
    window = widget.window()
    return (width < max(min_width, breakpoint)
            or (area is not None and area.height() < min_screen_height)
            or (window.isVisible() and window.height() < min_window_height))


def app_icon():
    """Anwendungs-Icon als QIcon (gecacht).

    Bevorzugt icon.ico (mehrere Größen, gut für die Windows-Taskleiste),
    sonst icon.png im Projektstamm.
    """
    global _ICON_CACHE
    if _ICON_CACHE is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(base, "assets", "icon.ico")
        png = os.path.join(base, "assets", "icon.png")
        # macOS rendert PNG zuverlässig als App-Icon; ICO ist Windows-spezifisch.
        path = (png if platform.system() == "Darwin" and os.path.exists(png)
                else ico if os.path.exists(ico) else png)
        _ICON_CACHE = QIcon(path) if os.path.exists(path) else QIcon()
    return _ICON_CACHE


def wrap_in_scroll(widget):
    """Widget in einen rahmenlosen Scrollbereich packen.

    Für hohe Formular-Panels (Einstellungen, Personal, …): Ohne Scrollbereich
    quetscht Qt die Zeilen zusammen, wenn das Fenster kleiner ist als das
    Panel – dabei überlappen sich Felder. Mit Scrollbereich bleibt jedes
    Feld in seiner vollen Größe erreichbar.
    """
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setStyleSheet("QScrollArea { border: none; background: transparent; }")
    sa.setWidget(widget)
    from ui.responsive_forms import protect_form_scroll
    return protect_form_scroll(sa)


def volle_hoehe_fuer(widget, extra=4):
    """Panels mit Tabelle + Textzeile darunter: garantiert die volle
    Mindesthöhe (Tabellen-sizeHint + Textzeile).

    Hintergrund: In einem vertikal gestreckten Layout quetscht Qt die
    Tabellenzeilen zusammen, sobald der Platz knapp wird – die darunter
    liegende Hinweiszeile (Textzeile mit wordWrap) wird dann unten
    abgeschnitten (Nutzer-Fehler: 'unterer Text abgeschnitten, Zeile
    zu kurz'). Die Funktion setzt die Mindesthöhe des Panels auf die
    echte Content-Höhe (Tabelle + Umrandung + Extra), damit der
    übergeordnete Scrollbereich bei Platzmangel scrollt, statt den
    Text zu verstecken.

    Rückgabe: gesetzte Mindesthöhe (0, wenn keine Tabelle gefunden).
    """
    tabelle = widget.findChild(QTableView)
    if tabelle is None:
        return 0
    tabelle.resizeColumnsToContents()
    tabelle.resizeRowsToContents()
    rh = tabelle.verticalHeader()
    zeilen = (tabelle.rowCount()
              * max(rh.defaultSectionSize(), 24)) if tabelle.rowCount() else 0
    hoehe = (tabelle.horizontalHeader().sizeHint().height() + zeilen
             + tabelle.contentsMargins().top()
             + tabelle.contentsMargins().bottom()
             + tabelle.frameWidth() * 2 + extra)
    min_h = widget.minimumHeight()
    if hoehe > min_h:
        widget.setMinimumHeight(int(hoehe))
    return int(hoehe)


def fit_to_screen(widget, w, h, min_w=None, min_h=None):
    """Fenstergröße setzen, aber nie größer als die Arbeitsfläche.

    - w/h = Wunschgröße (wie bisher im Code)
    - min_w/min_h = garantierte Mindestgröße, damit Bedienelemente
      erreichbar bleiben (Default: 480x360)
    Das Fenster wird bei Bedarf zentriert auf den Bildschirm gelegt.
    """
    min_w = max(480, int(min_w or 480))
    min_h = max(360, int(min_h or 360))
    try:
        screen = widget.screen() or QGuiApplication.primaryScreen()
    except Exception:
        screen = QGuiApplication.primaryScreen()
    geo = screen.availableGeometry()
    # Die Arbeitsfläche gewinnt IMMER gegen Wunsch- UND Mindestgröße.
    max_w = max(200, geo.width() - 40)
    max_h = max(200, geo.height() - 40)
    eff_min_w = min(min_w, max_w)
    eff_min_h = min(min_h, max_h)
    w = max(eff_min_w, min(int(w), max_w))
    h = max(eff_min_h, min(int(h), max_h))
    widget.setMinimumSize(eff_min_w, eff_min_h)
    widget.resize(w, h)
    # Auf die Arbeitsfläche zentrieren
    frame = widget.frameGeometry()
    frame.moveCenter(geo.center())
    widget.move(frame.topLeft())
    return w, h
