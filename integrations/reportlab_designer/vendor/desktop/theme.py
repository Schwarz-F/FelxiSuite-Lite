"""Farb-Tokens und QSS der Desktop-Shell.

Verbindliche Quelle ist die FelxiSuite-Designrichtlinie: dunkles
Office-/Excel-Design, flach, 1-px-Rahmen, keine Schatten. Abweichend von
der Richtlinie ist die **Primärfarbe nicht Excel-Grün, sondern das dunkle
Violett ``#4a145f``** (vom Auftraggeber festgelegt); alle davon
abgeleiteten Stufen (hover/mid/light/selection) sind unten benannt.

Regeln dieses Moduls:

* Nur die Token aus ``TOKENS`` verwenden – ein neuer Hex-Wert braucht eine
  Begründung im Kommentar.
* ``{token}`` wird per simplem Ersetzen eingefügt. **Nie** f-String oder
  ``str.format()``: QSS enthält selbst geschweifte Klammern.
* Dieses Projekt hat keinen separaten Theme-Builder – hier liegen Tokens und
  Stylesheet an einem Ort, damit sie nie auseinanderlaufen.
"""
from __future__ import annotations

# ------------------------------------------------------------ Farb-Tokens

BG_DARK = "#1e1e1e"          # Fensterhintergrund, Menüleiste, Statusleiste
BG_PANEL = "#252526"         # Panels, Dialoge, Dock-Titel
BG_INPUT = "#2d2d2d"         # Eingaben, ruhige Flächen in Panels
BORDER = "#3c3c3c"           # alle 1-px-Rahmen, Trenner, Splitter
TEXT = "#d4d4d4"             # Fließtext, Feldwerte
WHITE = "#ffffff"            # Überschriften, Text auf Akzent
DIM = "#8a8a8a"              # Sekundärtext, Labels, inaktive Zustände
FAINT = "#5f5f5f"            # Tertiärtext, Platzhalter
ACCENT = "#4a145f"           # Primärfläche, Text auf hellem Papier
ACCENT_HOVER = "#6b3e7c"     # Hover: heller als die Basis – dunkel auf dunkel
ACCENT_PRESSED = "#3b104c"   # gedrückt
ACCENT_MID = "#7a349b"       # Ränder/Fokus auf dunklen Flächen
ACCENT_LIGHT = "#ae95b7"     # Icons/Texte auf dunklen Flächen, Fortschritt
FOCUS = "#7a349b"            # Fokusrand Eingaben (= ACCENT_MID)
CHECK = "#ae95b7"            # Checkbox/Radio:checked Rand (= ACCENT_LIGHT)
SECONDARY = "#3a3a3a"        # Sekundärbutton
SECONDARY_HOVER = "#454545"
SELECTION = "rgba(122,52,155,.16)"   # Auswahl-/Aktivfläche (aus ACCENT_MID)
HOVER_FLAT = "#2d2d2e"       # flaches Hover-Overlay (Toolbar/Nav)
DANGER_TEXT = "#e08a8a"
DANGER_BORDER = "#7a2e2e"

SANS = '"IBM Plex Sans", "Segoe UI", system-ui, sans-serif'
MONO = '"IBM Plex Mono", Consolas, monospace'

TOKENS = {
    "bg_dark": BG_DARK, "bg_panel": BG_PANEL, "bg_input": BG_INPUT,
    "border": BORDER, "text": TEXT, "white": WHITE, "dim": DIM,
    "faint": FAINT, "accent": ACCENT, "accent_hover": ACCENT_HOVER,
    "accent_pressed": ACCENT_PRESSED, "accent_mid": ACCENT_MID,
    "accent_light": ACCENT_LIGHT,
    "focus": FOCUS, "check": CHECK, "secondary": SECONDARY,
    "secondary_hover": SECONDARY_HOVER, "selection": SELECTION,
    "hover_flat": HOVER_FLAT, "danger_text": DANGER_TEXT,
    "danger_border": DANGER_BORDER, "sans": SANS, "mono": MONO,
}

# --------------------------------------------------------- QSS-Vorlage

_QSS_TEMPLATE = """
/* ------------------------------------------------------------ Basis */
QMainWindow { background: {bg_dark}; }
QDialog, QMessageBox, QDockWidget { background: {bg_panel}; }
QWidget {
  font-family: {sans};
  font-size: 13px;
  color: {text};
  background: transparent;
}
QLabel { background: transparent; color: {text}; }
QToolTip {
  background: {bg_input}; color: {text};
  border: 1px solid {border}; padding: 4px 6px; font-size: 12px;
}

/* -------------------------------------------------------- Menüleiste */
QMenuBar {
  background: {bg_dark};
  border-bottom: 1px solid {border};
  padding: 2px 6px;
}
QMenuBar::item {
  background: transparent; color: {text};
  padding: 5px 9px; border-radius: 6px;
}
QMenuBar::item:selected { background: {selection}; color: {white}; }
QMenuBar::item:pressed  { background: {accent_hover}; color: {white}; }

QMenu {
  background: {bg_panel};
  border: 1px solid {border};
  border-radius: 8px;
  padding: 6px;
}
QMenu::item {
  background: transparent; color: {text};
  padding: 7px 22px 7px 12px; border-radius: 5px;
}
QMenu::item:selected { background: {selection}; color: {white}; }
QMenu::item:disabled { color: {faint}; }
QMenu::separator { height: 1px; background: {border}; margin: 5px 8px; }
QMenu::indicator { width: 12px; height: 12px; }

/* ------------------------------------------------------------ Toolbar */
QToolBar {
  background: {bg_dark};
  border: none; border-bottom: 1px solid {border};
  spacing: 4px; padding: 4px 6px;
}
QToolButton {
  background: transparent; color: {text};
  border: 1px solid transparent; border-radius: 6px; padding: 5px;
}
QToolButton:hover  { background: {hover_flat}; border-color: {border}; }
QToolButton:pressed { background: {accent_hover}; }
QToolButton:checked { background: {selection}; border-color: {accent_mid}; color: {white}; }
QToolButton::menu-indicator { image: none; }

/* ------------------------------------------------------------ Buttons */
QPushButton {
  background: {accent}; color: {white};
  border: 1px solid {accent_mid}; border-radius: 6px;
  padding: 5px 12px; font-weight: 600;
}
QPushButton:hover  { background: {accent_hover}; border-color: {accent_light}; }
QPushButton:pressed { background: {accent_pressed}; border-color: {accent_mid}; }
QPushButton:disabled { background: {bg_input}; color: {faint}; }
QPushButton[class="secondary"] {
  background: {secondary}; border-color: {accent_mid}; color: {accent_light};
}
QPushButton[class="secondary"]:hover  { background: {secondary_hover}; }
QPushButton[class="secondary"]:pressed { background: {bg_input}; }
QPushButton[class="ghost"] {
  background: transparent; border-color: {border}; color: {text};
}
QPushButton[class="ghost"]:hover { background: {hover_flat}; }
QPushButton[class="danger"] {
  background: transparent; border-color: {danger_border}; color: {danger_text};
}
QPushButton[class="danger"]:hover { background: {danger_border}; color: {white}; }

/* ------------------------------------------------------------ Eingaben */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {
  background: {bg_input}; color: {text};
  border: 1px solid {border}; border-radius: 6px;
  padding: 4px 9px; selection-background-color: {accent};
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {
  border-color: {focus};
}
QLineEdit[readOnly="true"] { color: {dim}; }

/* ------------------------------------------------------------- Statusmeldungen
   Die frühere Statusleiste gibt es nicht mehr – ihre Infos stehen im
   Untermenü „Hilfe → Server & Verbindung“. */

/* -------------------------------------------------------------- Docks */
QDockWidget { color: {text}; font-weight: 600; }
QDockWidget::title {
  background: {bg_panel}; color: {text};
  border-bottom: 1px solid {border};
  padding: 6px 8px; text-align: left;
}
QDockWidget::close-button, QDockWidget::float-button {
  background: transparent; border: none; padding: 2px;
}

/* --------------------------------------------------- Sonstiges & Ränder */
QSplitter::handle { background: {border}; }
QScrollBar:vertical {
  background: transparent; width: 10px; margin: 2px;
}
QScrollBar::handle:vertical {
  background: {border}; min-height: 24px; border-radius: 5px;
}
QScrollBar::handle:vertical:hover { background: {dim}; }
QScrollBar:horizontal {
  background: transparent; height: 10px; margin: 2px;
}
QScrollBar::handle:horizontal {
  background: {border}; min-width: 24px; border-radius: 5px;
}
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox, QRadioButton { spacing: 6px; color: {text}; }
QCheckBox::indicator, QRadioButton::indicator {
  width: 14px; height: 14px;
  border: 1px solid {border}; background: {bg_input};
}
QCheckBox::indicator { border-radius: 4px; }
QRadioButton::indicator { border-radius: 7px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
  background: {accent}; border-color: {check};
}
QGroupBox {
  background: transparent; border: 1px solid {border};
  border-radius: 8px; margin-top: 12px; padding: 10px 8px 8px 8px;
  font-weight: 600;
}
QGroupBox::title {
  subcontrol-origin: margin; left: 10px; padding: 0 4px;
  color: {accent_light};
}
QAbstractItemView {
  background: {bg_input}; color: {text};
  border: 1px solid {border}; border-radius: 8px;
  alternate-background-color: {bg_panel};
  selection-background-color: {selection};
  selection-color: {white};
}
QHeaderView::section {
  background: {bg_panel}; color: {dim};
  border: none; border-bottom: 1px solid {border};
  padding: 6px 8px; font-size: 11px; font-weight: 600;
}
"""


def _fill(template: str) -> str:
    """``{token}`` durch die Token-Werte ersetzen (QSS-Klammern bleiben)."""
    out = template
    for key, value in TOKENS.items():
        out = out.replace("{" + key + "}", value)
    return out


APP_QSS = _fill(_QSS_TEMPLATE)


def unersetzte_tokens(qss: str) -> list:
    """Noch nicht ersetzte ``{token}``-Platzhalter – für die Tests."""
    import re

    return re.findall(r"\{([a-z_]+)\}", qss)
