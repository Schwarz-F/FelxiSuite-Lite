"""Optionale Windows-Hintergründe für den Rahmen des Sortware-Hauptfensters.

ACCENT_POLICY-Strukturen und Werte nach AeroUI Classic PySide6 (MIT),
Copyright (c) 2026 AeroUI Contributors. Lizenz: dokumentation/AeroUI-MIT-LICENSE.txt.
Verändert weder die Deckkraft des ganzen Fensters noch den Anwendungsinhalt.
"""
from __future__ import annotations

from math import ceil

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPalette
from PySide6.QtWidgets import (QApplication, QComboBox, QWidget, QDialog, QFileDialog,
                               QColorDialog, QFontDialog, QMessageBox, QProgressDialog)


MODI = (
    ("aus", "Ohne Fenstereffekt"),
    ("acrylic", "Acrylic via ACCENT (experimentell)"),
    ("aero", "Aero-Blur (experimentell)"),
)
SCHLUESSEL = "fensterglas_modus"
STUFENSCHLUESSEL = "fensterglas_inhalt"
MAC_SCHLUESSEL = "fensterglas_macos_modus"
MAC_STUFENSCHLUESSEL = "fensterglas_macos_inhalt"


def fensterglas_schluessel(plattform=None):
    """Einstellungen pro Plattform; Windows-Werte nie durch Mac überschreiben."""
    return ((MAC_SCHLUESSEL, MAC_STUFENSCHLUESSEL)
            if (plattform or sys.platform) == "darwin" else (SCHLUESSEL, STUFENSCHLUESSEL))


def fensterglas_modi(plattform=None):
    if (plattform or sys.platform) == "darwin":
        return (("aus", "Ohne Fenstereffekt"), ("macos", "Natives macOS-Glas (experimentell)"))
    return MODI


def glas_einstellungen(einstellungen, plattform=None):
    modus, stufe = fensterglas_schluessel(plattform)
    wert = fensterglas_modus(einstellungen.get(modus))
    if wert not in {kennung for kennung, _ in fensterglas_modi(plattform)}:
        wert = "aus"
    return wert, fensterglas_stufe(einstellungen.get(stufe))


def erstelle_fensterglas(fenster, modus, stufe=None, *, palette_provider=None):
    """Nur den Backend-Controller des tatsächlichen Qt-Plattformplugins laden."""
    if modus == "aus" or not unterstuetzt(modus):
        return None
    if modus == "macos":
        from ui.fensterglas_macos import MacFensterGlas
        return MacFensterGlas(fenster, modus, stufe, palette_provider=palette_provider)
    return FensterGlas(fenster, modus, stufe, palette_provider=palette_provider)

STUFEN = (("dezent", "Dezent"), ("ausgewogen", "Ausgewogen"), ("deutlich", "Deutlich"))
# Grundfläche, Gruppen/Navigation und Karten/Tabellen.
_DECKKRAFT = {
    "dezent": (138, 158, 194),
    "ausgewogen": (88, 125, 157),
    "deutlich": (52, 94, 125),
}
# Dialoge brauchen native Unschärfe, damit Text im Fenster dahinter nicht
# mit den Formularfeldern konkurriert. Deckkraft und Blur bleiben erhalten;
# Grundton, Gruppen und Eingaben werden getrennt aus dem Theme abgeleitet.
_DIALOG_BASIS = {"dezent": 170, "ausgewogen": 132, "deutlich": 96}
_DIALOG_FELD = {stufe: deckung[2] for stufe, deckung in _DECKKRAFT.items()}
_BASIS_MAX = {"dezent": 105, "ausgewogen": 52, "deutlich": 19}
# Der Windows-Blur und die Qt-Flächen werden übereinander verrechnet.
# Bei maximierter Arbeitsflaeche den Acrylic-Farbfilm weiter reduzieren.
_ACCENT_ALPHA = {"dezent": (108, 82), "ausgewogen": (76, 43), "deutlich": (47, 20)}
_KOPF_ALPHA = {"dezent": 124, "ausgewogen": 87, "deutlich": 61}
_KOPF_ALPHA_MAX = {"dezent": 95, "ausgewogen": 59, "deutlich": 36}
_ACCENT_ZUSTAND = {"aus": 0, "aero": 3, "acrylic": 4}


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_uint32),
                ("color", ctypes.c_uint32), ("animation", ctypes.c_int)]


class _CompositionAttribute(ctypes.Structure):
    _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p),
                ("size", ctypes.c_size_t)]


def erstelle_dialogglas(dialog, quelle):
    if quelle is None:
        return None
    if quelle.modus != "macos" and not quelle.aktiv:
        return None
    vorhandener = getattr(dialog, "_dokument_glas", None)
    if vorhandener is not None:
        return vorhandener
    # Qt kann schon waehrend QObject-Parenting und WA-Aenderungen erneut
    # Polish ausliefern. Vor jeder nativen Operation reservieren.
    if (getattr(dialog, "_glas_initialisierung", False)
            or getattr(dialog, "_glas_native_uebergabe", False)):
        return None
    dialog._glas_initialisierung = True
    try:
        if quelle.modus == "macos":
            from ui.fensterglas_macos import MacDialogGlas
            glas = MacDialogGlas(dialog, quelle)
        else:
            glas = DokumentDialogGlas(dialog, quelle)
        dialog._dokument_glas = glas
        return glas
    finally:
        dialog._glas_initialisierung = False


def fensterglas_modus(wert):
    return wert if isinstance(wert, str) and (wert in _ACCENT_ZUSTAND or wert == "macos") else "aus"


def fensterglas_stufe(wert):
    return wert if isinstance(wert, str) and wert in _DECKKRAFT else "ausgewogen"


def unterstuetzt(modus=None):
    """Native Plattformfähigkeit, kein Glas in offscreen/minimal oder Fremd-Backend."""
    if sys.platform == "darwin":
        if modus not in (None, "macos", "aus"):
            return False
        from ui.fensterglas_macos import cocoa_verfuegbar
        return cocoa_verfuegbar()
    if modus == "macos":
        return False
    modus = modus or "aero"
    if (sys.platform != "win32" or QApplication.instance() is None
            or QApplication.platformName() != "windows"):
        return False
    try:
        # Acrylic via ACCENT ist seit Windows 10 1803 verfügbar.
        return sys.getwindowsversion().build >= (17134 if modus == "acrylic" else 10240)
    except (AttributeError, OSError):
        return False


def _accent_anwenden(hwnd, modus, qfarbe, alpha=76):
    if sys.platform != "win32" or modus not in _ACCENT_ZUSTAND or not hwnd or not unterstuetzt(modus):
        return False
    try:
        fun = ctypes.WinDLL("user32", use_last_error=True).SetWindowCompositionAttribute
        fun.argtypes = [wintypes.HWND, ctypes.POINTER(_CompositionAttribute)]
        fun.restype = wintypes.BOOL
        # ACCENT_POLICY erwartet AABBGGRR, nicht Qt-ARGB.
        farbe = (alpha << 24) | (qfarbe.blue() << 16) | (qfarbe.green() << 8) | qfarbe.red()
        policy = _AccentPolicy(_ACCENT_ZUSTAND[modus], 0, farbe if modus != "aus" else 0, 0)
        data = _CompositionAttribute(19, ctypes.addressof(policy), ctypes.sizeof(policy))
        return bool(fun(hwnd, ctypes.byref(data)))
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return False


def _glas_qss(palette, stufe, *, nativ=False, dialog_root=False):
    def rgba(c, alpha):
        return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"

    def mischen(a, b, anteil):
        return QColor(*(round(x + (y - x) * anteil)
                        for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))

    basis, gruppe, karte = _DECKKRAFT[stufe]
    fenster = palette.color(QPalette.Window)
    panel = palette.color(QPalette.ToolTipBase)
    eingabe = palette.color(QPalette.Base)
    text = palette.color(QPalette.Text)
    kartenfarbe = mischen(panel, eingabe, .17)
    auswahl = palette.color(QPalette.Highlight)
    posakzent = palette.color(QPalette.Link)
    leiste = min(160, gruppe)
    # Aktive Auswahl, Text, Statusfarben, tatsächliche Bilder, Eingabefelder und
    # Papier bleiben ungetönt. Es sind nur gestaffelte Hintergrundfüllungen.
    shell = "QWidget#fensterglasShell"
    shellgrund = "transparent" if nativ else rgba(fenster, basis)
    titelgrund = "transparent" if nativ else rgba(fenster, max(gruppe, 180))
    arbeitsflaeche = "transparent" if nativ else rgba(fenster, basis)
    fenster_selector = ("QDialog#fensterglasHauptfenster" if dialog_root
                        else "QMainWindow#fensterglasHauptfenster")
    return _eingabefelder_qss(shell, eingabe, mischen(eingabe, panel, .55), karte) + f"""
{fenster_selector} {{ background: transparent; }}
{shell} {{ background: {shellgrund}; }}
{shell} QStackedWidget#fensterglasArbeitsflaeche {{
    background-color: {arbeitsflaeche}; }}
{shell} QWidget[wwsListenSeite="true"] {{ background-color: transparent; }}
{shell} QFrame#ribbonTopbar, {shell} QFrame#ribbonTabBar,
{shell} QFrame#topbar {{ background: {titelgrund}; }}
{shell} QFrame#sidebar, {shell} QFrame#sbFooter {{ background: {rgba(panel, gruppe)}; }}
{shell} QWidget#mainCol, {shell} QWidget#navHost, {shell} QWidget#subNavHost,
{shell} QScrollArea#navScroll, {shell} QScrollArea#navScroll > QWidget,
{shell} QScrollArea#navScroll QStackedWidget {{ background: transparent; }}
QMainWindow#fensterglasHauptfenster QStatusBar {{ background: {rgba(fenster, leiste)}; }}
{shell} QFrame#dashboardWechslerHost, {shell} QFrame#personalPortalTabHost,
{shell} QFrame#compactCommandRibbon {{ background-color: {rgba(panel, leiste)}; }}
{shell} QTabBar#dashboardWechsler::tab:!selected,
{shell} QTabBar#personalPortalTabs::tab:!selected {{ background-color: {rgba(eingabe, gruppe)}; }}
{shell} QTabBar#dashboardWechsler::tab:selected {{ background-color: {rgba(panel, karte)}; }}
{shell} QTabBar#posKategorieLeiste {{ background-color: {rgba(eingabe, gruppe)}; }}
{shell} QTabBar#posKategorieLeiste::tab:selected {{ background-color: {rgba(posakzent, max(145, karte))}; }}
{shell} QPushButton[posVerzehr="true"]:enabled:!checked {{ background-color: {rgba(eingabe, karte)}; }}
{shell} QPushButton[posVerzehr="true"]:enabled:checked {{ background-color: {rgba(posakzent, max(145, karte))}; }}
{shell} QPushButton[posTextKachel="true"]:enabled {{ background-color: {rgba(posakzent, karte)}; }}
{shell} QPushButton[posVerzehr="true"]:enabled:hover:!checked {{ background-color: {rgba(eingabe, min(246, karte + 21))}; }}
{shell} QPushButton[posVerzehr="true"]:enabled:checked:hover,
{shell} QPushButton[posTextKachel="true"]:enabled:hover {{ background-color: {rgba(posakzent, min(245, max(145, karte) + 32))}; }}
{shell} QFrame#ticketNotificationPanel {{ background-color: {rgba(panel, karte)}; }}
{shell} QScrollArea#ticketPanelScroll > QWidget,
{shell} QScrollArea#ticketPanelScroll > QWidget > QWidget,
{shell} QScrollArea[glasScrollInhalt="true"],
{shell} QScrollArea[glasScrollInhalt="true"] > QWidget,
{shell} QScrollArea[glasScrollInhalt="true"] > QWidget > QWidget {{
    background-color: transparent; }}
{shell} QFrame#portalDashboardHero {{ background: qlineargradient(
    x1:0,y1:0,x2:1,y2:0,stop:0 {rgba(auswahl, gruppe)},
    stop:0.66 {rgba(fenster, gruppe)},stop:1 {rgba(panel, gruppe)}); }}
{shell} QFrame#portalDienstplanTag {{ background-color: {rgba(eingabe, gruppe)}; }}
{shell} QFrame#portalDienstplanTag[portalHeute="true"] {{
    background-color: {rgba(auswahl, karte)}; }}
{shell} QWidget#reportGlasInhalt {{ background: transparent; }}
{shell} QFrame#ribbonBody, {shell} QFrame#subSidebar, {shell} QGroupBox {{
    background: {rgba(panel, gruppe)}; }}
{shell} QSplitter[joinedSplit="true"] {{ background-color: transparent; }}
{shell} QWidget#stammdatenDetailHost, {shell} QWidget[joinedPane="right"] {{
    background-color: {rgba(kartenfarbe, karte)}; }}
/* Nativer ReportLab-Arbeitsbereich: genau eine getönte Paneelfläche.
   QGraphicsView zeigt deckende PDF-Pixmaps, der freie Bereich bleibt Glas. */
{shell} QWidget#reportlabNativePreview, {shell} QWidget#nativeOriginalPdfContent,
{shell} QWidget#designerPropertyInspector {{
    background-color: {rgba(kartenfarbe, karte)}; }}
{shell} QGraphicsView#reportlabNativePdfView, {shell} QGraphicsView#nativeOriginalPdfView,
{shell} QGraphicsView#reportlabNativePdfView > QWidget,
{shell} QGraphicsView#nativeOriginalPdfView > QWidget {{
    background-color: transparent; }}
{shell} QWidget#designerPropertyInspector QScrollArea,
{shell} QWidget#designerPropertyInspector QScrollArea > QWidget,
{shell} QWidget#designerPropertyInspector QScrollArea > QWidget > QWidget {{
    background-color: transparent; border: 0; }}
{shell} QWidget#designerPropertyInspector QGroupBox {{
    background-color: {rgba(panel, 22)}; }}
{shell} QWidget#stammdatenDetailHost QTabWidget::pane,
{shell} QWidget[joinedPane="right"] QTabWidget::pane,
{shell} QScrollArea[splitDetailScroll="true"],
{shell} QScrollArea[splitDetailScroll="true"] > QWidget,
{shell} QScrollArea[splitDetailScroll="true"] > QWidget > QWidget {{
    background-color: transparent; }}
{shell} QWidget#stammdatenDetailHost QGroupBox,
{shell} QWidget[joinedPane="right"] QGroupBox {{
    background-color: {rgba(panel, 22)}; }}
{shell} QFrame#dashPanel, {shell} QFrame#dashCustomWidget,
{shell} QFrame#kpiCard, {shell} QFrame#protoPanel,
{shell} QFrame#reportKpiCard, {shell} QFrame#portalCard {{
    background-color: {rgba(kartenfarbe, karte)}; }}
{shell} QFrame#kpiCard[dashboardActionable="true"]:hover {{
    background-color: {rgba(mischen(panel, text, .10), min(246, karte + 21))}; }}
{shell} QGroupBox#bonPositionenGruppe {{ background-color: transparent; }}
{shell} QTreeView, {shell} QTableView,
{shell} QTreeView#belegBaumView, {shell} QTreeView[wwsListenTabelle="true"] {{
    background-color: {rgba(kartenfarbe, karte)};
    alternate-background-color: {rgba(text, 11)}; }}
/* BelegBaumView ist eine QTreeView, keine QTreeWidget-Instanz.
   Die lokale Standardregel weicht fuer die Glasfarben zurueck.
   Deshalb auch Zeilenmetriken und Trennlinien beibehalten. */
{shell} QTreeView#belegBaumView {{
    padding: 2px; border-radius: 8px; outline: 0;
    show-decoration-selected: 1;
    selection-background-color: {auswahl.name()}; }}
{shell} QTreeView#belegBaumView::item {{
    padding: 4px 8px; border: 0;
    border-bottom: 1px solid {rgba(text, 20)}; }}
{shell} QTreeView#belegBaumView::item:hover:!selected {{
    background-color: {rgba(text, 15)}; }}
{shell} QTreeView#belegBaumView::item:selected {{
    background-color: {auswahl.name()};
    color: {palette.color(QPalette.HighlightedText).name()}; }}
{shell} QTreeView#belegBaumView::branch {{ background: transparent; }}
{shell} QTreeView#belegBaumView QScrollBar:vertical,
{shell} QTreeView#belegBaumView QScrollBar:horizontal {{
    background: transparent; margin: 0; }}
{shell} QTreeView#belegBaumView QScrollBar:vertical {{ width: 12px; }}
{shell} QTreeView#belegBaumView QScrollBar:horizontal {{ height: 12px; }}
{shell} QTreeView#belegBaumView QScrollBar::handle:vertical,
{shell} QTreeView#belegBaumView QScrollBar::handle:horizontal {{
    background-color: {rgba(text, 52)}; min-height: 28px;
    min-width: 28px; border-radius: 5px; margin: 2px; }}
{shell} QTreeView#belegBaumView QScrollBar::add-line:vertical,
{shell} QTreeView#belegBaumView QScrollBar::sub-line:vertical,
{shell} QTreeView#belegBaumView QScrollBar::add-page:vertical,
{shell} QTreeView#belegBaumView QScrollBar::sub-page:vertical,
{shell} QTreeView#belegBaumView QScrollBar::add-line:horizontal,
{shell} QTreeView#belegBaumView QScrollBar::sub-line:horizontal,
{shell} QTreeView#belegBaumView QScrollBar::add-page:horizontal,
{shell} QTreeView#belegBaumView QScrollBar::sub-page:horizontal {{
    background: transparent; border: none; }}
{shell} QTableView QHeaderView, {shell} QTreeView QHeaderView {{
    background-color: transparent; }}
{shell} QTableView QHeaderView::section, {shell} QTreeView QHeaderView::section,
{shell} QTableView QTableCornerButton::section {{
    background-color: {rgba(mischen(panel, fenster, .22), 24)}; }}
{shell} QTreeView#belegBaumView QHeaderView::section {{
    background-color: {rgba(mischen(panel, fenster, .22), 24)};
    color: {mischen(text, panel, .21).name()}; padding: 6px 8px;
    border: 0; border-bottom: 1px solid {rgba(text, 28)};
    border-right: 1px solid {rgba(text, 22)};
    font-size: 13px; font-weight: 500; }}
"""


def _rgba(farbe, alpha):
    return f"rgba({farbe.red()}, {farbe.green()}, {farbe.blue()}, {alpha})"


def _eingabefelder_qss(host, farbe, inaktiv, deckung):
    """Gemeinsame einfache Glasflaeche aller Eingaben; kein Popup-Styling."""
    widgets = ("QLineEdit", "QLineEdit#globalSearch", 'QLineEdit[glasSuchfeld="true"]',
               "QPlainTextEdit", "QTextEdit", "QAbstractSpinBox",
               "QComboBox", "QComboBox#companyPick")
    def selektoren(zustand):
        return ",\n".join(f"{host} {w}:{zustand}" for w in widgets)
    return (
        selektoren("enabled") + f" {{ background-color: {_rgba(farbe, deckung)}; }}\n"
        + selektoren("disabled") + f" {{ background-color: {_rgba(inaktiv, deckung)}; "
          "color: palette(placeholder-text); }\n"
        + selektoren("enabled:hover:!focus") + " { border-color: palette(placeholder-text); }\n"
        + selektoren("enabled:focus") + " { border-color: palette(link); }\n"
        # Der Container ist bereits getoent; sein Editor darf nicht stapeln.
        + f"{host} QComboBox:editable QLineEdit, {host} QAbstractSpinBox QLineEdit "
          "{ background-color: transparent; border-color: transparent; }\n"
    )


class AuswahlPopupGlas(QObject):
    """Erhaelt Qt-Auswahlliste, Tastatur und Position und toent ihr Popupfenster."""

    def __init__(self, quelle):
        super().__init__(quelle)
        self.quelle = quelle
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, fenster, event):
        typ = event.type()
        if (typ not in (QEvent.Type.Polish, QEvent.Type.Show)
                or not isinstance(fenster, QWidget)
                or fenster.metaObject().className() != "QComboBoxPrivateContainer"):
            return False
        combo = fenster.parentWidget()
        if not isinstance(combo, QComboBox):
            return False
        w = combo.window()
        dialogglas = getattr(w, "_dokument_glas", None)
        if w is not self.quelle.fenster and getattr(dialogglas, "quelle", None) is not self.quelle:
            return False
        if typ == QEvent.Type.Polish:
            # Qt erzeugt den Windows-Fenstergriff erst nach Polish.
            fenster.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            fenster.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            fenster.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        basis = fenster.property("glasBasisStil")
        if not self.quelle.aktiv or (dialogglas is not None and not dialogglas.aktiv):
            if basis is not None and fenster.styleSheet() != basis:
                fenster.setStyleSheet(basis)
            self._blur_aus(fenster)
            return False
        # Der native Dokumentdesigner hat lokal eine violette Palette,
        # auch wenn er in der grünen Sortware-Hauptanwendung lebt.
        palette = combo.palette()
        grund = palette.color(QPalette.ToolTipBase)
        farbe = palette.color(QPalette.Text)
        # Highlight ist im Sortware-Palette eine gedimmte Auswahltönung
        # für Tabellenzeilen. In der Liste gilt der eigentliche Theme-Akzent.
        akzent = palette.color(QPalette.Link)
        kontrast = palette.color(QPalette.HighlightedText)
        deckung = max(198, _DECKKRAFT[self.quelle.stufe][2] + 30)
        if basis is None:
            basis = fenster.styleSheet()
            fenster.setProperty("glasBasisStil", basis)
        qss = basis + f"""
QComboBoxPrivateContainer {{
    background: transparent; border: 0; }}
QComboBoxPrivateContainer QAbstractItemView {{
    background-color: {_rgba(grund, deckung)}; color: {farbe.name()};
    border: 1px solid {_rgba(farbe, 48)}; border-radius: 6px;
    alternate-background-color: transparent; outline: 0;
    selection-background-color: {akzent.name()}; selection-color: {kontrast.name()}; }}
QComboBoxPrivateContainer QAbstractItemView::item:selected {{
    background: {akzent.name()}; color: {kontrast.name()}; }}
"""
        if fenster.styleSheet() != qss:
            fenster.setStyleSheet(qss)
        # Transparenz nur im Hintergrundeimer des Popups zeichnen, nicht in
        # jeder Zeile. So wird die Liste weder doppelt getoent noch fleckig.
        view = combo.view()
        view.setAutoFillBackground(False)
        view.viewport().setAutoFillBackground(False)
        view.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        if typ == QEvent.Type.Show:
            # Das Popup hat jetzt seinen eigenen HWND. Nur dort echten Blur
            # anwenden: bloßes Qt-Alpha macht Tabellentext dahinter lesbar.
            QTimer.singleShot(0, fenster, lambda: self._blur_an(fenster, qss, grund, deckung))
        return False

    def _blur_an(self, popup, qss, grund, deckung):
        if not popup.isVisible() or not self.quelle.aktiv:
            return
        if QApplication.platformName() != "windows" or not unterstuetzt(self.quelle.modus):
            return
        try:
            from ui.fensterglas_dwm import DwmIntegratedCaption
            controller = getattr(popup, "_glas_blur_controller", None)
            if controller is None:
                controller = DwmIntegratedCaption(popup)
                controller._initialize()
                popup._glas_blur_controller = controller
            hwnd = int(popup.winId())
            alpha = {"dezent": 30, "ausgewogen": 20, "deutlich": 10}[self.quelle.stufe]
            schluessel = (hwnd, self.quelle.modus, grund.name(), alpha)
            # Nach jedem Öffnen erneut setzen: der Kompositor kann den
            # Hintergrund beim Verbergen des nativen Popups verwerfen.
            controller.hwnd = hwnd
            if (controller.set_alpha()
                    and _accent_anwenden(hwnd, self.quelle.modus, grund, alpha)):
                popup._glas_blur_schluessel = schluessel
                return
        except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
            pass
        # Wenn Blur auf diesem Windows nicht funktioniert, Lesbarkeit vor
        # reiner Transparenz: deckender Theme-Hintergrund statt Geistertext.
        fallback = qss.replace(_rgba(grund, deckung), grund.name())
        if popup.styleSheet() != fallback:
            popup.setStyleSheet(fallback)

    def _blur_aus(self, popup):
        controller = getattr(popup, "_glas_blur_controller", None)
        if controller is not None and getattr(popup, "_glas_blur_schluessel", None):
            if (popup.testAttribute(Qt.WidgetAttribute.WA_WState_Created)
                    and int(popup.winId()) == controller.hwnd):
                _accent_anwenden(controller.hwnd, "aus", QColor())
                controller.set_alpha(False)
            popup._glas_blur_schluessel = None


class DialogGlasFilter(QObject):
    """Erfasst eigene Sortware-Dialoge vor dem ersten nativen Fenstergriff."""

    def __init__(self, quelle):
        super().__init__(quelle)
        self.quelle = quelle
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, dialog, event):
        if (event.type() != QEvent.Type.Polish or not self.quelle.aktiv
                or not isinstance(dialog, QDialog) or not dialog.isWindow()
                or isinstance(dialog, (QFileDialog, QColorDialog, QFontDialog,
                                       QMessageBox, QProgressDialog))
                or getattr(dialog, "_native_designer_glass", None) is not None
                or getattr(dialog, "_dokument_glas", None) is not None
                or getattr(dialog, "_glas_initialisierung", False)
                or getattr(dialog, "_glas_native_uebergabe", False)
                or (getattr(dialog, "_embedded_designer", False)
                    and not getattr(dialog, "_embedded_native_designer", False))):
            return False
        # Nur vom Hauptfenster abstammende Anwendungsdialoge. Systemdialoge,
        # Login, fremde Fenster und Splitview-Widgets bleiben unverändert.
        eltern = dialog.parentWidget()
        while eltern is not None and eltern is not self.quelle.fenster:
            eltern = eltern.parentWidget()
        if eltern is self.quelle.fenster:
            erstelle_dialogglas(dialog, self.quelle)
        return False


class FensterGlas(QObject):
    """Qt vor dem ersten HWND vorbereiten; ACCENT erst auf das sichtbare Fenster setzen."""

    def __init__(self, fenster, modus, stufe=None, *, palette_provider=None):
        super().__init__(fenster)
        self.fenster = fenster
        self._palette_provider = palette_provider
        self.modus = fensterglas_modus(modus)
        self.stufe = fensterglas_stufe(stufe)
        self.aktiv = False
        self._letzter_hwnd = 0
        self._dwm_rahmen = None
        self._rahmen_fehler = 0
        self._letzte_farbe = ""
        self._letzter_max_zustand = None
        self._arbeitsflaeche = None
        self._max_umwandlung_laeuft = False
        self._max_auftrag = None
        self._start_arbeitsflaeche = False
        self._letzte_flaechentoenung = None
        self._basis_qss = fenster.styleSheet()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.aktualisieren)
        self._kopf_timer = QTimer(self)
        self._kopf_timer.setSingleShot(True)
        self._kopf_timer.setInterval(16)
        self._kopf_timer.timeout.connect(self._kopf_neu_zeichnen)
        self._max_knopf_timer = QTimer(self)
        self._max_knopf_timer.setSingleShot(True)
        self._max_knopf_timer.timeout.connect(self._max_knopf_ausfuehren)
        self._client_timer = QTimer(self)
        self._client_timer.setSingleShot(True)
        self._client_timer.setInterval(0)
        self._client_timer.timeout.connect(self._client_erneuern)
        self._korrektur_schluessel = None
        self._arbeitsbereich_timer = QTimer(self)
        self._arbeitsbereich_timer.setSingleShot(True)
        self._arbeitsbereich_timer.timeout.connect(self._arbeitsbereich_erneuern)
        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(140)
        self._hover_timer.timeout.connect(self._hover_pruefen)
        fenster.setObjectName("fensterglasHauptfenster")
        fenster.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        fenster.installEventFilter(self)
        self._auswahl_popup_glas = AuswahlPopupGlas(self)
        self._dialog_glas_filter = DialogGlasFilter(self)

    def _palette(self):
        return self._palette_provider() if self._palette_provider is not None else self.fenster.palette()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange,
                             QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange,
                             QEvent.Type.WindowStateChange):
            self._timer.start(0)
        if (event.type() == QEvent.Type.WindowStateChange and not self._max_umwandlung_laeuft
                and self._dwm_rahmen is not None and self._dwm_rahmen.glas_max_klick is not None
                and obj.isMaximized() and not (event.oldState() & Qt.WindowState.WindowMaximized)):
            # Manche Windows-Snap-Wege setzen den Zustand ohne SC_MAXIMIZE.
            # Erst nach der Zustandsnachricht in das Glasfenster wechseln.
            self._max_knopf_planen(native_snap=True)
        # Abgetrennter Designer benutzt die native Hauptfenster-Engine
        # mit eigener Palette. DWM kann nach Fokuswechsel die Accent-Tonung
        # verwerfen; nur diesen sekundären HWND erneut anfordern.
        if (self._palette_provider is not None
                and event.type() in (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate)):
            self._letzte_farbe = ""
            self._timer.start(0)
        if event.type() in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
            if self._dwm_rahmen is not None:
                self._dwm_rahmen.hover_verlassen()
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._kopf_planen()
            if event.type() == QEvent.Type.Resize and self.aktiv and not self._client_timer.isActive():
                self._client_timer.start()
            if self._arbeitsflaeche is not None:
                # Beim manuellen Verlassen der Arbeitsflaeche zur
                # urspruenglichen Fenstertoenung zurueckkehren.
                self._timer.start(0)
        return False

    def _hover_gewechselt(self, knopfid):
        if knopfid:
            self._hover_timer.start()
        else:
            self._hover_timer.stop()
        # Der Qt-Hintergrund muss auch beim Verlassen neu gezeichnet werden.
        # Nicht DWM invalidieren: Das koennte dessen Hover-Zustand zuruecksetzen.
        rahmen = self._dwm_rahmen
        if self.aktiv and rahmen is not None and rahmen._user.IsZoomed(rahmen.hwnd):
            self.fenster.update(self.transparenter_kopf())

    def max_hover_hintergrund(self):
        rahmen = self._dwm_rahmen
        if not self.aktiv or rahmen is None:
            return None
        rect = rahmen.max_hover_rect()
        if rect.isEmpty():
            return None
        from ui.fensterglas_dwm import HTCLOSE
        if rahmen.hover_knopf == HTCLOSE:
            # Gleicher ungedimmter Schliessen-Hover wie beim Windows-Knopf
            # der FelxiSuite-Shell; keine Alpha-Toennung ueber Glas.
            farbe = QColor("#c42b1c")
        else:
            palette = self._palette()
            grund = palette.color(QPalette.Window)
            text = palette.color(QPalette.WindowText)
            anteil = .12 if grund.lightness() < 128 else .09
            farbe = QColor(*(round(a + (b-a)*anteil)
                            for a,b in zip(grund.getRgb()[:3], text.getRgb()[:3])))
        return rect, farbe

    def max_hover_zeichnen(self, pinsel, kopf):
        """Nur der markierte Knopf: kompakte Windows-Symbole auf seiner Flaeche."""
        hover = self.max_hover_hintergrund()
        if hover is None:
            return
        from PySide6.QtCore import QLineF, QRectF
        from PySide6.QtGui import QPainter, QPen
        from ui.fensterglas_dwm import HTCLOSE, HTMINBUTTON

        rect, grund = hover
        knopf = self._dwm_rahmen.hover_knopf
        text = (QColor("white") if knopf == HTCLOSE
                else self.fenster.palette().color(QPalette.WindowText))
        pinsel.save()
        pinsel.setClipRect(rect.intersected(QRectF(kopf)), Qt.ClipOperation.IntersectClip)
        pinsel.fillRect(rect, grund)
        # Beim Maxi-Hover kann die Qt-Flaeche das darunterliegende
        # DWM-Symbol verdecken. Nur dieses Zeichen im gleichen Zug zeichnen.
        dpr = self.fenster.devicePixelRatioF()
        # Eine gedachte Linie durch physische Pixelzentren vermeidet
        # halbtransparente, unscharfe Striche bei 100 und 125 Prozent.
        punkt, massstab = self._dwm_rahmen.max_hover_symbolmetrik(rect)
        x = (int(punkt.x() * dpr) + .5) / dpr
        y = (int(punkt.y() * dpr) + .5) / dpr
        pinsel.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        pen = QPen(text, massstab)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        pinsel.setPen(pen)
        pinsel.setBrush(Qt.BrushStyle.NoBrush)
        if knopf == HTCLOSE:
            pinsel.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            r = 4.5 * massstab
            pinsel.drawLine(QLineF(x-r, y-r, x+r, y+r))
            pinsel.drawLine(QLineF(x+r, y-r, x-r, y+r))
        elif knopf == HTMINBUTTON:
            r = 5 * massstab
            pinsel.drawLine(QLineF(x-r, y, x+r, y))
        else:
            m = massstab
            pinsel.drawRect(QRectF(x-2*m, y-5*m, 7*m, 7*m))
            vorn = QRectF(x-4*m, y-3*m, 7*m, 7*m)
            pinsel.fillRect(vorn, grund)
            pinsel.drawRect(vorn)
        pinsel.restore()

    def _hover_pruefen(self):
        rahmen = self._dwm_rahmen
        if rahmen is not None and rahmen.hover_knopf:
            rahmen.hover_position_pruefen()
        if rahmen is None or not rahmen.hover_knopf:
            self._hover_timer.stop()

    def _kopf_planen(self, tint_erneuern=False):
        if tint_erneuern:
            self._letzte_farbe = ""
            self._timer.start(0)
        if self.aktiv and not self._kopf_timer.isActive():
            self._kopf_timer.start()

    def _kopf_neu_zeichnen(self):
        rahmen = self._dwm_rahmen
        if not (self.aktiv and rahmen and rahmen.active and self.fenster.isVisible()
                and not self.fenster.isMinimized()):
            return
        shell = self.fenster.centralWidget()
        if shell is None:
            return
        for leiste in (getattr(shell, "topbar", None), getattr(shell, "tabbar", None)):
            if leiste is not None:
                leiste.update()  # Ganze Leisten statt nur des neu freigelegten Qt-Streifens.
        self.fenster.update(self.transparenter_kopf())
        if rahmen.active:
            rahmen.caption_neu_zeichnen()

    def transparenter_kopf(self):
        """Rechteck des durchgehenden, von DWM hinterlegten Fensterkopfs."""
        from PySide6.QtCore import QPoint, QRect
        if not (self.aktiv and self._dwm_rahmen and self._dwm_rahmen.active):
            return QRect()
        shell = self.fenster.centralWidget()
        leiste = getattr(shell, "tabbar", None) or getattr(shell, "topbar", None)
        if leiste is None:
            return QRect()
        ende = leiste.mapTo(self.fenster, QPoint(0, leiste.height())).y()
        return QRect(0, 0, self.fenster.width(), ende)

    def arbeitsflaeche_malen(self, pinsel):
        """Nur die Grundflaeche neu zeichnen statt die ganze Qt-Shell zu polieren."""
        from PySide6.QtCore import QPoint, QRect
        if not (self.aktiv and self._dwm_rahmen and self._dwm_rahmen.active):
            return
        stack = getattr(self.fenster.centralWidget(), "stack", None)
        if stack is None or not stack.isVisible():
            return
        # Beim Resize kann Qt die neue Clientgröße schon kennen, während
        # der Stack noch sein altes Layoutrechteck meldet. Grundtönung
        # trotzdem bis zur neuen unteren/rechten Clientkante zeichnen.
        # Beim abgelösten Designer muss der gesamte Alpha-Client initial
        # gefüllt werden. Das QDialog-Backingstore kann beim ersten Resize
        # sonst Reste der alten Formularfläche in freien Randstreifen halten.
        oben = (0 if self._palette_provider is not None
                else max(0, stack.mapTo(self.fenster, QPoint()).y()))
        box = QRect(0, oben, self.fenster.width(), max(0, self.fenster.height() - oben))
        farbe = self._palette().color(QPalette.Window)
        gross = bool(self._letzter_max_zustand or self.arbeitsflaeche_aktiv())
        alpha = _BASIS_MAX[self.stufe] if gross else _DECKKRAFT[self.stufe][0]
        if self._echter_snap_uebergang() and farbe.lightness() < 128:
            # DWM kann einen einzelnen nativen Maximierungsframe zeigen,
            # bevor die atomare Überführung in den Glaszustand läuft.
            # Dunkler Zwischenpuffer statt eines hellen Acrylic-Flashs.
            alpha = max(alpha, 230)
        farbe.setAlpha(alpha)
        pinsel.fillRect(box, farbe)

    def arbeitsflaechen_rand_malen(self, pinsel):
        """Schliesst den klaren Pixelstreifen am Rand der gefuellten Arbeitsflaeche."""
        if not self.arbeitsflaeche_aktiv():
            return
        from PySide6.QtCore import QRectF
        w = self.fenster
        breite, hoehe = w.width(), w.height()
        strich = 1 / w.devicePixelRatioF()
        farbe = self._palette().color(QPalette.Window)
        farbe.setAlpha(255)
        # Nur der physische Aussenpixel; keine Tonung von Karten oder Tabellen.
        for r in (QRectF(0, 0, breite, strich),
                  QRectF(0, hoehe-strich, breite, strich),
                  QRectF(0, 0, strich, hoehe),
                  QRectF(breite-strich, 0, strich, hoehe)):
            pinsel.fillRect(r, farbe)

    def kopf_toenung(self):
        """Verdunkelt die Leisten, ohne die Pixel der DWM-Knöpfe zu bemalen."""
        w = self.fenster
        shell = w.centralWidget()
        breite = max(1, w.width())
        native_reserve = getattr(shell, "native_caption_spacer", None)
        freie_breite = max(0, breite - (native_reserve.width() if native_reserve else 0))
        bis = freie_breite / breite
        ab = max(0, (freie_breite - 112) / breite)
        farbe = self._palette().color(QPalette.Window)
        # Dunkle Themes sollen auch auf hellem Desktop klar lesbar bleiben;
        # helle Themes behalten ihre eigene Grundfarbe.
        gross = bool(self._letzter_max_zustand or self.arbeitsflaeche_aktiv())
        alpha = (_KOPF_ALPHA_MAX if gross else _KOPF_ALPHA)[self.stufe]
        if self._echter_snap_uebergang() and farbe.lightness() < 128:
            alpha = max(alpha, 225)
        farbe.setAlpha(alpha)
        verlauf = QLinearGradient(0, 0, breite, 0)
        verlauf.setColorAt(0, farbe)
        verlauf.setColorAt(ab, farbe)
        farbe.setAlpha(0)
        verlauf.setColorAt(bis, farbe)
        verlauf.setColorAt(1, farbe)
        return verlauf

    def stufe_setzen(self, stufe):
        stufe = fensterglas_stufe(stufe)
        if stufe != self.stufe:
            self.stufe = stufe
            self.aktualisieren()

    def _echter_snap_uebergang(self):
        rahmen = self._dwm_rahmen
        return bool(self.aktiv and rahmen and rahmen.active
                    and rahmen.glas_max_klick is not None and rahmen._user.IsZoomed(rahmen.hwnd))

    def _max_knopf_planen(self, *, native_snap=False):
        if self._max_umwandlung_laeuft or not self.arbeitsflaeche_verfuegbar():
            return False
        # Native Zustandsnachricht (ggf. verspätet) und expliziter Klick
        # haben unterschiedliche Semantik. Nur Klicks dürfen toggeln.
        if self._max_auftrag != "toggle" or not native_snap:
            self._max_auftrag = "snap" if native_snap else "toggle"
        if not self._max_knopf_timer.isActive():
            self._max_knopf_timer.start(0)
        return True

    def _max_knopf_ausfuehren(self):
        auftrag, self._max_auftrag = self._max_auftrag, None
        if not self.arbeitsflaeche_verfuegbar():
            self._max_umwandlung_laeuft = False
            return
        if not self._max_umwandlung_laeuft and self._dwm_rahmen._user.IsZoomed(self._dwm_rahmen.hwnd):
            self._snap_in_glas()
            return
        if auftrag == "snap":
            # Das Betriebssystem hat die Zustandsmeldung eventuell erst
            # nach der atomaren Konvertierung ausgeliefert. Nicht erneut
            # zwischen Fenster- und Arbeitsflächenmodus umschalten.
            return
        try:
            if self._max_umwandlung_laeuft and self.arbeitsflaeche_aktiv():
                return
            umschalten = getattr(self.fenster, "_vollbild_umschalten", None)
            if umschalten is not None:
                umschalten()
            else:
                self.arbeitsflaeche_umschalten()
        finally:
            self._max_umwandlung_laeuft = False

    def _snap_in_glas(self):
        """Echten Windows-Maximize ohne sichtbaren Normalzustand überführen."""
        from PySide6.QtCore import QRect
        w, rahmen = self.fenster, self._dwm_rahmen
        alt = QRect(w.normalGeometry())
        updates = w.updatesEnabled()
        self._max_umwandlung_laeuft = True
        if updates:
            w.setUpdatesEnabled(False)
        try:
            position = rahmen.arbeitsflaeche_aus_maximum()
            if position is None:
                # Kompatibilitätsrückfall nur in derselben Eventloop-
                # Transaktion. Kein 120-ms-Warten auf ein kleines Fenster.
                if rahmen._user.IsZoomed(rahmen.hwnd):
                    w.showNormal()
                position = rahmen.arbeitsflaeche_fuellen()
            if position is not None:
                self._arbeitsflaeche = (*position, alt if alt.isValid() else QRect(w.geometry()), False)
                self._korrektur_schluessel = None
                self._letzter_max_zustand = False
                # Ein echter nativer Maximize kann den DWM-Farbfilm
                # verworfen haben. Genau einmal nach dem finalen Rahmen.
                self._letzte_farbe = ""
                self.aktualisieren()
            else:
                self._arbeitsflaeche = None
                self._letzte_farbe = ""
                self.aktualisieren()
        finally:
            self._max_umwandlung_laeuft = False
            if updates:
                w.setUpdatesEnabled(True)
            self._client_timer.start()
            self._kopf_planen()

    def start_arbeitsflaeche_vormerken(self):
        """Gespeicherte Arbeitsflaeche anwenden, sobald der Rahmengriff bereit ist."""
        self._start_arbeitsflaeche = True

    def _start_arbeitsflaeche_anwenden(self, nativ):
        if not self._start_arbeitsflaeche:
            return
        from PySide6.QtCore import QRect
        self._start_arbeitsflaeche = False
        alt = QRect(self.fenster.geometry())
        position = self._dwm_rahmen.arbeitsflaeche_fuellen() if nativ else None
        if position is None:
            self.fenster.showMaximized()
            return
        self._arbeitsflaeche = (*position, alt, False)

    def arbeitsflaeche_verfuegbar(self):
        return bool(self.aktiv and self._dwm_rahmen and self._dwm_rahmen.active
                    and not self.fenster.isMinimized() and not self.fenster.isFullScreen())

    def arbeitsflaeche_aktiv(self):
        return bool(self._arbeitsflaeche and self.arbeitsflaeche_verfuegbar()
                    and self._dwm_rahmen.arbeitsflaeche_gefuellt(self._arbeitsflaeche[1]))

    def arbeitsflaeche_vorher(self):
        """Normale Qt-Geometrie und Zustand fuer das Speichern beim Schliessen."""
        return self._arbeitsflaeche[2:] if self.arbeitsflaeche_aktiv() else None

    def arbeitsflaeche_umschalten(self):
        from PySide6.QtCore import QRect
        if not self.arbeitsflaeche_verfuegbar():
            return False
        w, rahmen = self.fenster, self._dwm_rahmen
        if self.arbeitsflaeche_aktiv():
            vorher, _, _, war_maximiert = self._arbeitsflaeche
            if not rahmen.arbeitsflaeche_wiederherstellen(vorher):
                return False
            self._arbeitsflaeche = None
            if war_maximiert:
                w.showMaximized()
        else:
            war_maximiert = w.isMaximized() or bool(rahmen._user.IsZoomed(rahmen.hwnd))
            if war_maximiert:
                w.showNormal()
            alt = QRect(w.geometry())
            position = rahmen.arbeitsflaeche_fuellen()
            if position is None:
                if war_maximiert:
                    w.showMaximized()
                return False
            # Ein von Windows kurz maximiertes Snap-Fenster soll beim
            # Verlassen zum letzten normalen Rechteck zurueckkehren.
            self._arbeitsflaeche = (*position, alt, False)
        self.aktualisieren()
        self._kopf_planen()
        return True

    def _dwm_bereitstellen(self, hwnd):
        if self._rahmen_fehler == hwnd:
            return False
        if self._dwm_rahmen is None:
            from ui.fensterglas_dwm import DwmIntegratedCaption
            controller = DwmIntegratedCaption(self.fenster, self._kopf_planen)
            controller.hover_gewechselt = self._hover_gewechselt
            controller.glas_max_klick = self._max_knopf_planen
            controller.arbeitsbereich_geaendert = self._arbeitsbereich_planen
            self._dwm_rahmen = controller
            app = QApplication.instance()
            app.installNativeEventFilter(controller)
            self.fenster.destroyed.connect(lambda *_: app.removeNativeEventFilter(controller))
        rahmen = self._dwm_rahmen
        if rahmen.active and rahmen.hwnd == hwnd:
            return True
        rahmen.active = False
        rahmen.messages["nccalc"] = 0
        if not rahmen.setup() or not rahmen.frame_health()[0] or not rahmen.set_alpha():
            rahmen.stop()
            self._rahmen_fehler = hwnd
            return False
        return True

    def _arbeitsbereich_planen(self):
        if (self._arbeitsflaeche is not None and self.aktiv
                and self._dwm_rahmen is not None
                and self._dwm_rahmen.arbeitsflaeche_gefuellt(self._arbeitsflaeche[1])
                and not self._max_umwandlung_laeuft):
            # Taskleisten-/Monitor-/DPI-Wechsel erst nach der nativen
            # Zustandsnachricht, ohne die normale Benutzer-Ziehbewegung
            # umzulenken, auf genau die neue Arbeitsfläche anpassen.
            self._arbeitsbereich_timer.start(0)

    def _arbeitsbereich_erneuern(self):
        if (not self.arbeitsflaeche_verfuegbar() or self._arbeitsflaeche is None
                or self._max_umwandlung_laeuft or self._dwm_rahmen.in_sizemove):
            return
        h = self._dwm_rahmen
        info = h._monitor_info()
        if info is None or h._user.IsZoomed(h.hwnd):
            return
        ziel = h._rahmenwerte(h._arbeitsflaechen_rahmen(info.rcWork))
        if (ziel == self._arbeitsflaeche[1] and h.arbeitsflaechen_gefuellt(ziel)
                and h.arbeitsflaechen_client() == h._rahmenwerte(info.rcWork)):
            self._client_timer.start()
            return
        vorher, _, qt_alt, war_maximiert = self._arbeitsflaeche
        position = h.arbeitsflaeche_fuellen()
        self._arbeitsflaeche = ((vorher, position[1], qt_alt, war_maximiert)
                               if position is not None else None)
        self._korrektur_schluessel = None
        self.aktualisieren()
        self._client_timer.start()

    def rahmen_stoppen(self):
        self._max_knopf_timer.stop()
        self._max_auftrag = None
        self._client_timer.stop()
        self._arbeitsbereich_timer.stop()
        self._korrektur_schluessel = None
        self._max_umwandlung_laeuft = False
        self._arbeitsflaeche = None
        w = self.fenster
        if self._dwm_rahmen is not None and self._dwm_rahmen.active:
            if self.aktiv and self._letzter_hwnd:
                _accent_anwenden(self._letzter_hwnd, "aus", self._palette().color(QPalette.Window))
            self._dwm_rahmen.stop()
        shell = w.centralWidget()
        reserve = getattr(shell, "set_native_caption_reserve", None)
        if reserve is not None:
            reserve(0)
        self.aktiv = False
        self._letzter_hwnd = 0
        if w.styleSheet() != self._basis_qss:
            w.setStyleSheet(self._basis_qss)

    def ansicht_gewechselt(self):
        self._rahmen_fehler = 0
        self._timer.start(0)

    def aktualisieren(self):
        w = self.fenster
        if not w.isVisible() or w.isMinimized():
            return
        hwnd = int(w.winId())
        palette = self._palette()
        farbe = palette.color(QPalette.Window)
        rahmenlos = bool(w.windowFlags() & Qt.WindowType.FramelessWindowHint)
        shell = w.centralWidget()
        reserve = getattr(shell, "set_native_caption_reserve", None)
        nativ = False
        if reserve is not None and not rahmenlos and unterstuetzt(self.modus):
            nativ = self._dwm_bereitstellen(hwnd)
        self._start_arbeitsflaeche_anwenden(nativ)
        # Reiner Alpha-Host für kleine fensterlose Test-/Demo-Widgets.
        # Die FelxiSuite-Shell nutzt im Glasmodus ausschließlich DWM.
        if (nativ or (rahmenlos and reserve is None)) and unterstuetzt(self.modus):
            maximiert = (bool(self._dwm_rahmen._user.IsZoomed(hwnd))
                         if nativ else w.isMaximized())
            # Snap kann den echten WS_MAXIMIZE-Zustand kurz setzen, bevor
            # der Controller ihn in den Glasmodus überführt. In dieser
            # Zwischenphase keinen zweiten ACCENT-/Alpha-Wechsel auslösen.
            if (self.aktiv and nativ and maximiert
                    and self._dwm_rahmen.glas_max_klick is not None):
                if not self._max_umwandlung_laeuft and not self._max_knopf_timer.isActive():
                    self._max_knopf_planen(native_snap=True)
                return
            if nativ and maximiert != self._letzter_max_zustand:
                if self._letzter_max_zustand is not None:
                    # DWM kann beim Maximieren eine andere Komposition wählen.
                    # Grundfarbe erneut mit passender Tönungsstärke anwenden.
                    self._dwm_rahmen.extend_frame()
                    self._dwm_rahmen.set_alpha()
                    self._letzte_farbe = ""
            self._letzter_max_zustand = maximiert
            if (self._arbeitsflaeche is not None and not self.arbeitsflaeche_aktiv()
                    and self._dwm_rahmen is not None and self._dwm_rahmen.in_sizemove
                    and not self._max_umwandlung_laeuft):
                # Nur eine tatsächliche Benutzer-Ziehbewegung beendet den
                # alten Arbeitsflächenmodus; Qt kann beim Start/Resize
                # zwischendurch noch das vorherige Rahmenrechteck melden.
                self._arbeitsflaeche = None
            gross = bool(maximiert or self.arbeitsflaeche_aktiv())
            alpha = _ACCENT_ALPHA[self.stufe][int(gross)]
            farbschluessel = (farbe.name(), alpha)
            if (not self.aktiv or self._letzter_hwnd != hwnd
                    or self._letzte_farbe != farbschluessel):
                self.aktiv = _accent_anwenden(hwnd, self.modus, farbe, alpha)
                self._letzter_hwnd = hwnd
                self._letzte_farbe = farbschluessel
                if nativ and not self.aktiv:
                    self.rahmen_stoppen()
                    self._rahmen_fehler = hwnd
                    if gross and not maximiert:
                        w.showMaximized()
                    return
            if nativ:
                rahmen = self._dwm_rahmen
                rahmen.caption_dark(farbe.lightness() < 128)
                rahmen.glasrand_anpassen(gross, farbe)
                reserve(ceil(rahmen.button_width() / w.devicePixelRatioF()) + 6)
        elif self.aktiv:
            _accent_anwenden(hwnd, "aus", farbe)
            self.rahmen_stoppen()
        if self.aktiv and shell is not None:
            if shell.objectName() != "fensterglasShell":
                shell.setObjectName("fensterglasShell")
                shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            stack = getattr(shell, "stack", None)
            if nativ and stack is not None and stack.objectName() != "fensterglasArbeitsflaeche":
                stack.setObjectName("fensterglasArbeitsflaeche")
                stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        qss = (self._basis_qss + _glas_qss(palette, self.stufe, nativ=nativ,
                                          dialog_root=isinstance(w,QDialog))
               if self.aktiv else self._basis_qss)
        if w.styleSheet() != qss:
            w.setStyleSheet(qss)
            self._kopf_planen()
        if self._palette_provider is not None and shell is not None:
            # Der vollständige Designer-Host besitzt exklusiv den Glasstil.
            # Ein lokales altes Workspace-QSS würde native Buttons übermalen.
            refresh = getattr(shell, "_apply_embedded_glass", None)
            if refresh is not None:
                refresh()
        flaechenschluessel = (self.aktiv, self.stufe, farbe.name(),
                             bool(self._letzter_max_zustand or self.arbeitsflaeche_aktiv()))
        if self._letzte_flaechentoenung != flaechenschluessel:
            self._letzte_flaechentoenung = flaechenschluessel
            w.update()
            self._kopf_planen()
            # Nach der echten Windows-Resize-Nachricht Qt-Layout und
            # kompletten Client einmal invalidieren, nicht nur den Kopf.
            self._client_timer.start()

    def _client_erneuern(self):
        w = self.fenster
        if not (w.isVisible() and self.aktiv and self._dwm_rahmen
                and self._dwm_rahmen.active):
            return
        shell = w.centralWidget()
        if shell is None:
            return
        if self.arbeitsflaeche_aktiv():
            h = self._dwm_rahmen
            physical = h.arbeitsflaechen_client()
            if physical:
                dpr = w.devicePixelRatioF()
                width = physical[2] - physical[0]
                height = physical[3] - physical[1]
                target = self._arbeitsflaeche[1]
                key = (h.hwnd, target, dpr)
                # Win32 und Qt können nach einem Snap/Rahmenwechsel für
                # denselben Client verschiedene Größen melden. Die 8px-
                # Streifen entstehen, wenn der Qt-Puffer zu klein bleibt.
                if (abs(w.width()*dpr-width) > 1 or abs(w.height()*dpr-height) > 1) and key != self._korrektur_schluessel:
                    from ui.fensterglas_dwm import RECT
                    self._korrektur_schluessel = key
                    w.resize(round(width/dpr), round(height/dpr))
                    h._rahmen_setzen(RECT(*target))
        else:
            self._korrektur_schluessel = None
        if w.layout() is not None:
            w.layout().activate()
        if shell.layout() is not None:
            shell.layout().activate()
        w.update(w.rect())
        shell.update(shell.rect())
        self._kopf_planen()


def _dialog_mischen(a, b, anteil):
    return QColor(*(round(x + (y - x) * anteil)
                    for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


def _dialog_grundfarbe(palette):
    """Gleicher Theme-Grundton wie im Hauptfenster; nicht gegen Weiss mischen."""
    return QColor(palette.color(QPalette.Window))


def _dialog_flaechenfarben(palette):
    """Gestaffelte Themefarben; Alpha kommt ausschließlich aus den Glasstufen."""
    basis = palette.color(QPalette.Window)
    panel = palette.color(QPalette.ToolTipBase)
    eingabe = palette.color(QPalette.Base)
    schrift = palette.color(QPalette.Text)
    rand = palette.color(QPalette.Mid)
    karte = _dialog_mischen(panel, eingabe, .17)
    if basis.lightness() < 128 and schrift.lightness() > basis.lightness():
        return (panel, eingabe,
                karte,  # Gleiche Tabellen-/Kartenfarbe und Glasstufe wie die Shell
                _dialog_mischen(eingabe, panel, .55),
                _dialog_mischen(rand, schrift, .25))
    return panel, eingabe, karte, _dialog_mischen(eingabe, panel, .25), rand


class DokumentDialogGlas(QObject):
    """Transparenz eigener nativer Dialoge; Vorschaupapier und Text bleiben deckend."""

    def __init__(self, dialog, quelle):
        # Kein ChildAdded an den Dialog aus einem halbfertigen QObject.
        super().__init__()
        self._bereit = False
        self._abgegeben = False
        self._anwenden_laeuft = False
        self._fokus_inaktiv = False
        self.dialog = dialog
        self.quelle = quelle
        self._basis_qss = dialog.styleSheet()
        # Dieselbe unveränderte Theme-Palette wie im Hauptfenster. Das
        # nachträglich transparente QSS kann Widget-Paletten auf Alpha 0
        # oder dunkle Ersatzwerte setzen und darf nicht zur Farbquelle werden.
        self._grundpalette = QPalette(QApplication.palette())
        self._anwendungspalette = QPalette(self._grundpalette)
        self._grundton = _dialog_grundfarbe(self._grundpalette)
        self._alpha = None
        self._nativ_farben = None
        self._hwnd = 0
        self.aktiv = False
        self._deckender_fallback = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._anwenden)
        # Alle Felder sind initialisiert, bevor Parenting Qt-Ereignisse ausloest.
        self.setParent(dialog)
        # Vor dem ersten nativen Fenstergriff setzen; die normalen Qt-
        # Fensterflags, Modalitaet und Windows-Titelleiste bleiben bestehen.
        dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dialog.setProperty("glasDialog", True)
        dialog.installEventFilter(self)
        self._bereit = True
        if dialog.isVisible():
            self._timer.start(0)

    def eventFilter(self, obj, event):
        if not getattr(self, "_bereit", False) or self._abgegeben:
            return False
        if obj is not self.dialog:
            return False
        if event.type() in (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            inaktiv = event.type() == QEvent.Type.WindowDeactivate
            if self._fokus_inaktiv != inaktiv:
                self._fokus_inaktiv = inaktiv
                # Acrylic kann auf inaktiven Windows die Blur-Flaeche
                # verwerfen. Ein eigener Theme-Farbfilm verhindert den
                # hellen Milchschleier; erneutes Aktivieren stellt ihn zurueck.
                self._nativ_farben = None
                if not self._anwenden_laeuft:
                    self._timer.start(0)
                obj.update()
        if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange,
                             QEvent.Type.PaletteChange, QEvent.Type.ParentChange):
            if not self._anwenden_laeuft:
                self._timer.start(0)
        if (event.type() == QEvent.Type.Paint and obj.isWindow()
                and (self._deckender_fallback
                     or (self.aktiv and obj.objectName() != "documentEditorDialog"))):
            from PySide6.QtGui import QPainter
            # Qt zeichnet bei WA_TranslucentBackground die Dialogfläche nicht
            # zuverlässig aus QSS. Dieselbe Source-Füllung wie im Belegeditor
            # garantiert einen getönten echten Alpha-Puffer vor den Kindern.
            with QPainter(obj) as pinsel:
                self.grund_zeichnen(pinsel, event.rect())
        return False

    def an_native_shell_abgeben(self):
        """Die eingebettete native Designer-Shell übernimmt den ganzen HWND."""
        if self._abgegeben:
            return
        self._abgegeben = True
        self._bereit = False
        self._timer.stop()
        self.dialog.removeEventFilter(self)
        if self._alpha is not None and self._hwnd:
            if self._alpha._user.IsWindow(self._hwnd):
                _accent_anwenden(self._hwnd, "aus", QColor())
                self._alpha.set_alpha(False)
                self._alpha.dialog_titelfarben()
        self._nativ_farben = None
        self._hwnd = 0
        self.aktiv = False
        self._deckender_fallback = False

    def _basis_alpha(self):
        if self._deckender_fallback:
            return 255
        basis = _DIALOG_BASIS[self.quelle.stufe]
        if self._fokus_inaktiv and self._grundton.lightness() < 128:
            return min(230, basis + 45)
        return basis

    def grund_zeichnen(self, pinsel, flaeche):
        from PySide6.QtGui import QPainter
        # Ab hier kann das transparente QSS den Window-Palette-Eintrag
        # schon auf Schwarz/Alpha 0 gesetzt haben. DWM und Paint verwenden
        # deshalb denselben vorher ermittelten Theme-Grundton.
        farbe = QColor(self._grundton)
        farbe.setAlpha(self._basis_alpha())
        pinsel.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        pinsel.fillRect(flaeche, farbe)

    def _anwenden(self):
        if not self._bereit or self._abgegeben or self._anwenden_laeuft:
            return
        self._anwenden_laeuft = True
        try:
            self._anwenden_impl()
        finally:
            self._anwenden_laeuft = False

    def _anwenden_impl(self):
        w = self.dialog
        if not w.isVisible():
            return
        # WebEngine-Einbettung musste deckend bleiben. Der neue native
        # Workspace darf auch im abgetrennten Dokumenteditor Glas nutzen.
        if (not w.isWindow() or (getattr(w, "_embedded_designer", False)
                                 and not getattr(w, "_embedded_native_designer", False))):
            if self._alpha is not None and self.aktiv and not w.isWindow():
                # Die native Altinstanz kann beim Einbetten bereits ersetzt
                # sein. Nur am noch gueltigen bekannten HWND zuruecksetzen.
                if self._alpha._user.IsWindow(self._hwnd):
                    self._alpha.set_alpha(False)
                    _accent_anwenden(self._hwnd, "aus", QColor())
                    self._alpha.dialog_titelfarben()
            self._nativ_farben = None
            self._hwnd = 0
            self.aktiv = False
            self._deckender_fallback = False
            if w.styleSheet() != self._basis_qss:
                w.setStyleSheet(self._basis_qss)
            if hasattr(w, "_pdf_vorschau_palette"):
                w._pdf_vorschau_palette()
            return
        if not self.quelle.aktiv or not unterstuetzt(self.quelle.modus):
            if self.aktiv and self._alpha is not None:
                _accent_anwenden(self._hwnd, "aus", QColor())
                self._alpha.set_alpha(False)
                self._alpha.dialog_titelfarben()
            self.aktiv = False
            self._deckender_fallback = False
            if w.styleSheet() != self._basis_qss:
                w.setStyleSheet(self._basis_qss)
            if hasattr(w, "_pdf_vorschau_palette"):
                w._pdf_vorschau_palette()
            return
        hwnd = int(w.winId())
        try:
            from ui.fensterglas_dwm import DwmIntegratedCaption, GWL_EXSTYLE, WS_EX_LAYERED
            if self._alpha is None:
                # Nur die DWM-Alpha-Hilfe, nicht den Fensterrahmen-Controller
                # installieren. Der Belegdialog bleibt ein normaler Dialog.
                self._alpha = DwmIntegratedCaption(w)
                self._alpha._initialize()
                is_window = self._alpha._user.IsWindow
                is_window.argtypes = [wintypes.HWND]
                is_window.restype = wintypes.BOOL
            alpha = self._alpha
            layered = bool(alpha._user.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_LAYERED)
            alpha.hwnd = hwnd
            app_palette = QApplication.palette()
            if ((not self.aktiv and not self._deckender_fallback)
                    or app_palette != self._anwendungspalette):
                self._grundpalette = QPalette(app_palette)
                self._anwendungspalette = QPalette(app_palette)
                self._grundton = _dialog_grundfarbe(self._grundpalette)
            palette = self._grundpalette
            grund = QColor(self._grundton)
            panel = palette.color(QPalette.ToolTipBase)
            rahmen = palette.color(QPalette.Mid)
            schrift = palette.color(QPalette.WindowText)
            deckung = _ACCENT_ALPHA[self.quelle.stufe][0]
            nativ_farben = (hwnd, self.quelle.modus, grund.name(), panel.name(),
                           rahmen.name(), schrift.name(), deckung)
            if hwnd != self._hwnd or not self.aktiv or self._nativ_farben != nativ_farben:
                # Native Titel und echte Per-Pixel-Flächen bleiben erhalten,
                # jetzt mit nativer Unschärfe statt scharfem Durchscheinen.
                self.aktiv = bool((alpha.set_alpha() or layered)
                                  and _accent_anwenden(hwnd, self.quelle.modus, grund, deckung))
                self._hwnd = hwnd
                self._deckender_fallback = not self.aktiv
                if not self.aktiv:
                    alpha.set_alpha(False)
                    selector = ("QDialog#documentEditorDialog" if w.objectName() == "documentEditorDialog"
                                else 'QDialog[glasDialog="true"]')
                    # Bei nicht verfügbarem Blur kein lesefeindliches
                    # unverschwommenes Durchscheinen, sondern Themefarbe.
                    fallback = self._basis_qss + f"\n{selector} {{ background-color: {grund.name()}; }}"
                    if w.styleSheet() != fallback:
                        w.setStyleSheet(fallback)
                    w.update()
                    return
            if self._nativ_farben != nativ_farben:
                # DWM zeichnet die native Leiste auch im inaktiven Fenster
                # in passenden Themefarben statt voruebergehend schwarz.
                alpha.dialog_titelfarben(panel, schrift, rahmen)
                self._nativ_farben = nativ_farben
            _, gruppe, _ = _DECKKRAFT[self.quelle.stufe]
            karte = _DIALOG_FELD[self.quelle.stufe]
            gruppenfarbe, eingabe, kartenfarbe, inaktiv, kontur = _dialog_flaechenfarben(palette)
            # Der DokumentEditor zeichnet Source selbst, andere eigene
            # QDialoge im Paint-Filter. Keine zweite Hintergrundfüllung.
            dokument = w.objectName() == "documentEditorDialog"
            host = "QDialog#documentEditorDialog" if dokument else 'QDialog[glasDialog="true"]'
            dialoggrund = "transparent"
            visuell = _eingabefelder_qss(host, eingabe, inaktiv, karte)
            qss = self._basis_qss + visuell + f"""
{host} {{ background-color: {dialoggrund}; }}
{host} QTabWidget::pane, {host} QScrollArea, {host} QScrollArea > QWidget,
{host} QScrollArea > QWidget > QWidget {{ background-color: transparent; }}
{host} QGroupBox {{ background-color: {_rgba(gruppenfarbe, gruppe)};
    border: 1px solid {_rgba(kontur, 205)}; border-radius: 8px; }}
/* Die große Schreibfläche bleibt beim dunklen Theme-Eingabefarbton,
   statt für kleine Formularfelder aufgehellt zu werden. Alpha unverändert. */
{host} QTextEdit#composeMessageBody {{ background-color: {_rgba(palette.color(QPalette.Base), karte)}; }}
{host} QTreeView, {host} QTableView {{ background-color: {_rgba(kartenfarbe, karte)};
    alternate-background-color: {_rgba(schrift, 11)};
    border: 1px solid {_rgba(kontur, 205)}; border-radius: 8px; }}
{host} QHeaderView {{ background-color: transparent; }}
{host} QHeaderView::section {{ background-color: {_rgba(kartenfarbe, 48)}; }}
{host} QPushButton[class="secondary"]:enabled {{ background-color: {_rgba(eingabe, karte)}; }}
{host} QWidget#glasDokumentVorschau {{ background-color: {_rgba(gruppenfarbe, gruppe // 3)}; }}
{host} QPdfView#documentPdfPreview, {host} QPdfView#documentPdfPreview > QWidget {{
    background-color: transparent; }}
"""
            if w.styleSheet() != qss:
                w.setStyleSheet(qss)
            if hasattr(w, "_pdf_vorschau_palette"):
                w._pdf_vorschau_palette()
            w.update()
        except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
            self.aktiv = False


def setup_native_designer_glass(editor, workspace, *, fill=True):
    """Den abgetrennten nativen Editor wie ein Sortware-Hauptfenster verglasen.

    Der tatsächliche Dokumentdialog behält seine native Modalität und
    Abschluss-Signale. Seine Chrome ist die zentrale Arbeitsfläche für DWM.
    Aufrufer rufen dies nach endgültigem Reparenting vor dem Anzeigen auf.
    """
    source = getattr(getattr(editor, "app", None), "fensterglas", None)
    if source is None or not unterstuetzt(source.modus) or source.modus == "aus":
        return None
    existing = getattr(editor, "_native_designer_glass", None)
    if existing is not None:
        return existing
    # Den bisherigen einfachen Dialog-Blur beenden; niemals zwei DWM-
    # Controller auf demselben HWND installieren.
    # setPalette/setStyleSheet/reparent may synchronously Polish again in
    # the gap after the old controller is removed. Do not recreate it.
    editor._glas_native_uebergabe = True
    old = getattr(editor, "_dokument_glas", None)
    if old is not None:
        old.an_native_shell_abgeben()
        editor._dokument_glas = None
    from integrations.reportlab_designer.native.window import designer_qss, designer_palette
    editor.setPalette(designer_palette())
    editor.setStyleSheet(designer_qss())
    editor._native_designer_workspace = workspace
    if editor.isMaximized() or editor.isFullScreen() or editor.isMinimized():
        editor.setWindowState(editor.windowState() & ~(Qt.WindowMaximized | Qt.WindowFullScreen | Qt.WindowMinimized))
    # Native Designer-Palette unabhängig vom transparenten Qt-Window-Role
    # halten (sonst schwarzer Rand/Caption und wechselnde Akzentfarbe).
    controller = erstelle_fensterglas(editor, source.modus, source.stufe,
                             palette_provider=designer_palette)
    editor._native_designer_glass = controller
    editor._glas_native_uebergabe = False
    if fill:
        controller.start_arbeitsflaeche_vormerken()
    from PySide6.QtGui import QKeySequence, QShortcut
    editor._native_designer_f11 = QShortcut(QKeySequence("F11"), editor)
    editor._native_designer_f11.activated.connect(editor._vollbild_umschalten)
    editor.finished.connect(lambda *_: controller.rahmen_stoppen())
    if editor.isVisible():
        controller.aktualisieren()
    return controller
