"""Gemeinsame Bausteine für das Prototyp-Design (FelxiSuite Lite).

Stellt die im HTML-Prototyp (beleg-rechnung-ui.html) verwendeten
UI-Elemente als PySide6-Widgets bereit:
- Segmented-Pill-Tab (QTabWidget mit SEGMENTED_QSS)
- Panel (abgerundeter Kasten mit Rand)
- field(label, widget)   -> Label ÜBER dem Feld (Wawi-Formulare)
- form_row(label, widget)-> Label LINKS vom Feld (Personal-Formular)
- badge(text, farbe)     -> Pill-Status (● Ausgestellt)
- kpi_card(...)          -> Kennzahl-Karte mit farbigem Oberrand
- empty_tree_item(...)   -> zentrierter Leer-Hinweis in Tabellen
- fmt_eur / fmt_menge / fmt_datum -> deutsche Zahl-/Datumsformate
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

ACCENT = "#217346"
ACCENT_HOVER = "#1a5c38"
PANEL = "#252526"
PANEL_RAISED = "#2a2a2b"
BORDER = "#3c3c3c"
INPUT_BG = "#2d2d2d"
TEXT = "#d4d4d4"
DIM = "#8a8a8a"
FAINT = "#5f5f5f"

# Segmented-Pill-Tabs (wie .segmented im Prototyp)
SEGMENTED_QSS = """
QTabWidget#segmented::pane { border: none; top: 0; background: transparent; }
QTabWidget#segmented QTabBar { background: palette(base); border: 1px solid palette(mid); border-radius: 8px; }
QTabWidget#segmented QTabBar::tab { background: transparent; color: palette(placeholder-text); padding: 7px 16px; margin: 3px; border-radius: 6px; font-weight: 500; }
QTabWidget#segmented QTabBar::tab:selected { background: palette(link); color: palette(highlighted-text); font-weight: 600; }
QTabWidget#segmented QTabBar::tab:hover:!selected { color: palette(text); }
"""


def _rgba(hexstr, alpha):
    h = str(hexstr).lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    a = alpha / 255 if alpha > 1 else alpha
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{a})"


# ------------------------------------------------------------------- Zahlen
# Reexport: der bestehende Importpfad ui.kit.fmt_eur bleibt erhalten.
from core.format_de import fmt_eur


def fmt_menge(n):
    """-1 / 100 (ganzzahlig, Deutsch-Minus)."""
    try:
        return f"{float(n):g}"
    except (TypeError, ValueError):
        return "0"


def fmt_betrag(n):
    """0,00 € ohne Tausenderzeichen (für Summenzeilen)."""
    try:
        neg = float(n) < 0
        v = abs(float(n))
    except (TypeError, ValueError):
        return "0,00 €"
    return ("-" if neg else "") + f"{v:.2f}".replace(".", ",") + " €"


def fmt_datum_zeit(zeit, mit_jahr2=True):
    """'06.09.2026 09:14:59' -> '06.09.26 09:14'."""
    try:
        datum, uhr = str(zeit).split(" ")
        t, m, j = datum.split(".")[:3]
        j2 = j[-2:] if mit_jahr2 and len(j) == 4 else j
        return f"{t}.{m}.{j2} {uhr[:5]}"
    except (ValueError, AttributeError):
        return str(zeit or "")


# ---------------------------------------------------------------- Panels
class Panel(QFrame):
    """Abgerundeter Kasten mit Rand (#252526)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("protoPanel")
        # Colours come from the application theme instead of widget-local QSS.


def field(label, widget):
    """Label ÜBER dem Feld (Wawi-Formular)."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(4)
    l = QLabel(label)
    l.setStyleSheet(f"color:{DIM}; font-size:11px; background:transparent;")
    v.addWidget(l)
    v.addWidget(widget)
    return w


def form_row(label, widget, label_w=150):
    """Label LINKS vom Feld (Personal-Formular)."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    l = QLabel(label)
    l.setFixedWidth(label_w)
    l.setStyleSheet(f"color:{DIM}; font-size:12px; background:transparent;")
    h.addWidget(l)
    h.addWidget(widget, 1)
    return w


# ----------------------------------------------------------------- Badge
def badge(text, farbe="#6fbf92"):
    """Pill-Status (● Ausgestellt) als QLabel."""
    l = QLabel("● " + text)
    l.setStyleSheet(
        f"color:{farbe}; background:{_rgba(farbe, 0.12)}; border-radius:10px;"
        " padding:3px 10px; font-family:'IBM Plex Mono',Consolas,monospace;"
        " font-size:11px; font-weight:600; background-clip: padding-box;")
    return l


# --------------------------------------------------------------- KPI-Karte
def kpi_card(label, value="", accent=ACCENT, frame_klasse=None):
    """Karte mit farbigem Oberrand: Label klein + Wert groß (Mono).
    frame_klasse: alternative QFrame-Unterklasse (z. B. klickbare
    Karte aus personal._KlickKarte) — Signatur (parent) wird erwartet."""
    c = (frame_klasse or QFrame)()
    c.setObjectName("kpiCard")
    if accent != ACCENT:
        # A caller's semantic KPI marker may still differ from the main accent.
        c.setStyleSheet(f"QFrame#kpiCard {{ border-top-color: {accent}; }}")
    lay = QVBoxLayout(c)
    lay.setContentsMargins(14, 12, 14, 10)
    l = QLabel(label)
    l.setProperty("themeKpiLabel", True)
    v = QLabel(value)
    v.setProperty("themeKpiValue", True)
    lay.addWidget(l)
    lay.addWidget(v)
    return c, v


# ----------------------------------------------------------------- Empty
def empty_tree_item(text, spalten):
    """Zentrierter, ausgegrauter Leer-Hinweis über alle Spalten."""
    it = QTreeWidgetItem([""] * spalten)
    it.setText(0, text)
    it.setFirstColumnSpanned(True)
    it.setTextAlignment(0, Qt.AlignCenter)
    it.setForeground(0, QColor(FAINT))
    it.setFlags(Qt.NoItemFlags)
    return it


def mono(value, farbe=None):
    """Mono-Schrift-QLabel (für Zahlen/Typ-Tags in Tabellen)."""
    l = QLabel(str(value))
    l.setStyleSheet(
        f"color:{farbe or DIM}; font-family:'IBM Plex Mono',Consolas,monospace;"
        " font-size:12px; background:transparent;")
    return l


def stacked_empty(widget, empty_text):
    """Ersetzt ein Tabellen-Widget durch einen Leer-Hinweis, wenn es leer ist."""
    return empty_text
