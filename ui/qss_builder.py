"""QSS-Builder: wendet Themes auf die Stylesheets der App an.

Ersetzt die Farbwerte in APP_QSS / RIBBON_QSS / TABELLEN_QSS_MODERN
(app.py) durch die Werte des aktiven Themes und setzt zusätzliche
QSS-Regeln für Verläufe und Transparenzen obendrauf.

Zwei Wege:
- qss_fuer_theme(theme, modern_tabellen) -> Gesamt-QSS (Startup)
- verlauf_regeln(theme) -> Zusatz-QSS-Block (Verläufe/Opacity)
"""
import re

from core.theme import (GRADIENTS, OPACITIES, TOKENS, css_zu_qss_verlauf,
                        normalisiere)


def _hex_zu_rgba(hexfarbe: str, alpha: float) -> str:
    h = (hexfarbe or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 8:
        h = h[:6]
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
    except (ValueError, IndexError):
        return f"rgba(0, 0, 0, {int(alpha * 255)})"
    return f"rgba({r}, {g}, {b}, {int(round(alpha * 255))})"


def _aufhellung(hexfarbe: str, faktor: float) -> str:
    """Farbe aufhellen (<1) bzw. abdunkeln (>1) – für abgeleitete Töne."""
    h = (hexfarbe or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 8:
        h = h[:6]
    try:
        r, g, b = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except (ValueError, IndexError):
        return "#000000"
    if faktor <= 1.0:
        # Aufhellen Richtung Weiß
        r = int(r + (255 - r) * faktor)
        g = int(g + (255 - g) * faktor)
        b = int(b + (255 - b) * faktor)
    else:
        r = int(r / faktor)
        g = int(g / faktor)
        b = int(b / faktor)
    return f"#{min(r, 255):02x}{min(g, 255):02x}{min(b, 255):02x}"


def theme_werte(theme: dict) -> dict:
    """Theme -> Wertedict, das APP_QSS/RIBBON_QSS substituieren kann.

    Enthält die Basis-Tokens plus abgeleitete Werte (Auszug):
    - accent_hex / accent_hover_hex / accent_pressed_hex:裸 Hex ohne Alpha
    - accent_alpha: Auswahl-Overlay als rgba(...)
    - hover_overlay: Hover auf Panels
    - verlauf_*: QSS-Verläufe ('' = keine)
    """
    t = normalisiere(theme)
    auswahl = max(0, min(100, int(t["opacity_auswahl"]))) / 100.0
    ribbon = max(0, min(100, int(t["opacity_ribbon"]))) / 100.0
    panels = max(0, min(100, int(t["opacity_panels"]))) / 100.0
    accent = t["accent"]
    return {
        # Basis
        "bg_dark": t["bg_dark"],
        "bg_panel": t["bg_panel"],
        "bg_input": t["bg_input"],
        "border": t["border"],
        "text": t["text"],
        "accent": accent,
        "accent_hover": t["accent_hover"],
        "accent_pressed": t["accent_pressed"],
        "accent_text": t["accent_text"],
        # Abgeleitete Überlagerungen
        "accent_rgba": _hex_zu_rgba(accent, auswahl),
        "accent_strong_rgba": _hex_zu_rgba(accent,
                                           max(auswahl * 2.2, 0.35)),
        "hover_overlay": _hex_zu_rgba(
            "#ffffff" if _ist_dunkel(t["bg_panel"]) else "#000000",
            0.08),
        "accent_hell": _aufhellung(accent, 0.25),
        "panel_dunkler": _aufhellung(t["bg_panel"], 1.35),
        "panel_dunkler2": _aufhellung(t["bg_panel"], 1.6),
        # Opacity-Faktoren
        "opacity_ribbon_f": ribbon,
        "opacity_panels_f": panels,
        # Verläufe (QSS-fertig oder '')
        **{g[0]: css_zu_qss_verlauf(t.get(g[0], "")) for g in GRADIENTS},
        # Rohwerte fürs Panel
        **{k: t[k] for k, _l, _d, _h in TOKENS},
        **{g[0] + "_css": t.get(g[0], "") for g in GRADIENTS},
        **{o[0]: t[o[0]] for o in OPACITIES},
    }


def _ist_dunkel(hexfarbe: str) -> bool:
    h = (hexfarbe or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 8:
        h = h[:6]
    try:
        r, g, b = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except (ValueError, IndexError):
        return True
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


def _ersetze(qss: str, werte: dict) -> str:
    """Ersetzt {token}-Platzhalter in QSS-Strings (nur bekannte Keys,
    doppelte geschweifte Klammern bleiben erhalten -> caller wird QSS
    mit .format nicht mehr bauen, wir ersetzen regex-basiert)."""
    def repl(m):
        key = m.group(1)
        if key in werte:
            return str(werte[key])
        return m.group(0)
    return re.sub(r"\{([a-z_][a-z0-9_]*)\}", repl, qss)


def verlauf_regeln(theme: dict) -> str:
    """Zusatz-QSS: Verläufe auf Kernflächen + Opacity-Overlays.

    Diese Regeln kommen NACH APP_QSS/RIBBON_QSS und überschreiben
    dort die Flachfarben der Flächen, für die ein Verlauf gesetzt ist.
    """
    w = theme_werte(theme)
    regeln = []

    if w["grad_fenster"]:
        regeln.append(f"""
QMainWindow, QDialog {{ background: {w['grad_fenster']}; }}
QFrame#topbar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonTopbar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonTabBar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonFooter {{ background: {w['grad_fenster']}; }}
QFrame#sbFooter {{ background: {w['grad_fenster']}; }}
QStatusBar {{ background: {w['grad_fenster']}; }}
""")

    if w["grad_ribbon"]:
        regeln.append(f"""
QScrollArea#ribbonBody, QScrollArea#ribbonBody > QWidget > QWidget {{
    background: {w['grad_ribbon']}; }}
QGroupBox {{ background: {w['grad_ribbon']}; }}
""")

    if w["grad_sidebar"]:
        regeln.append(f"""
QFrame#sidebar {{ background: {w['grad_sidebar']}; }}
QFrame#subSidebar {{ background: {w['grad_sidebar']}; }}
""")

    # Ribbon-Abdeckung < 100 %: Bandkörper transparenter machen
    if w["opacity_ribbon_f"] < 1.0:
        alpha = w["opacity_ribbon_f"]
        basis = _hex_zu_rgba(w["bg_panel"], alpha)
        regeln.append(f"""
QScrollArea#ribbonBody, QScrollArea#ribbonBody > QWidget > QWidget {{
    background: {basis}; }}
""")

    # Panels-Opacity < 100 %: Gruppenboxen halbtransparent über Verlauf
    if w["opacity_panels_f"] < 1.0:
        basis = _hex_zu_rgba(w["bg_panel"], w["opacity_panels_f"])
        regeln.append(f"""
QGroupBox {{ background: {basis}; }}
QTabWidget::pane {{ background: {basis}; }}
""")

    return "\n".join(regeln)


def app_qss_mit_theme(theme: dict, modern_tabellen: bool = True) -> str:
    """Gesamt-QSS: build_app_qss() + Theme-Override-Regeln am Ende.

    APP_QSS/RIBBON_QSS bleiben unverändert (f-Strings mit den
    Standardfarben); die Theme-Werte greifen per CSS-Kaskade: Spätere
    Selektoren gleichen Gewichts überschreiben frühere. Das
    Standard-Theme erzeugt dadurch EXAKT die bisherige Darstellung.
    """
    from ui.app_styles import build_app_qss
    w = theme_werte(theme)
    return build_app_qss(modern_tabellen) + "\n" + theme_override_qss(w)


def theme_override_qss(w: dict) -> str:
    """Override-Block: alle theme-relevanten Regeln mit Theme-Werten.

    Bewusst als SPÄTERER Block (Kaskade!): gleiche Spezifität wie die
    Basis-Regeln in app.py, darum gewinnen die letzten.
    """
    accent = w["accent"]
    accent_hover = w["accent_hover"]
    accent_pressed = w["accent_pressed"]
    accent_text = w["accent_text"]
    bg_dark = w["bg_dark"]
    bg_panel = w["bg_panel"]
    bg_input = w["bg_input"]
    border = w["border"]
    text = w["text"]
    accent_rgba = w["accent_rgba"]
    accent_strong = w["accent_strong_rgba"]
    accent_hell = w["accent_hell"]
    hover = w["hover_overlay"]

    teile = [f"""
/* ---------- Theme-Override ---------- */
QWidget {{ color: {text}; }}
QMainWindow, QDialog {{ background: {bg_dark}; }}
QDialog {{ background: {bg_panel}; }}
QToolTip {{ background: {bg_panel}; color: {text}; border: 1px solid {border}; }}
QScrollArea {{ background: {bg_panel}; border: 1px solid {border}; }}
QScrollArea > QWidget > QWidget {{ background: {bg_panel}; }}
QWidget#stammdatenDetailHost {{ background: {bg_panel}; border: 1px solid {border}; border-radius: 8px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {border}; }}

/* Sidebar / Topbar / Ribbon-Chrom */
QFrame#sidebar {{ background: {bg_panel}; border-right: 1px solid {border}; }}
QFrame#brand {{ border-bottom: 1px solid {border}; }}
QLabel#brandMark {{ background: {accent}; }}
QFrame#topbar {{ background: {bg_dark}; border-bottom: 1px solid {border}; }}
QPushButton#navItem {{ color: #8a8a8a; }}
QPushButton#navItem:hover {{ background: {hover}; color: {text}; }}
QPushButton#navItem[active="true"] {{ background: {accent_rgba}; color: #ffffff;
    border-left: 2px solid {accent}; }}
QPushButton#navItem[back="true"] {{ color: {accent_hover}; }}
QPushButton#navItem[back="true"]:hover {{ color: {accent}; }}
QLabel#crumbTitle {{ color: {text}; }}
QLabel#crumbSub, QLabel#userRole, QLabel#brandSub {{ color: #8a8a8a; }}
QToolButton#userBtn {{ color: {text}; }}
QToolButton#userBtn:hover {{ background: {hover}; }}

/* Buttons */
QPushButton {{ background: {accent}; color: {accent_text}; }}
QPushButton:hover {{ background: {accent_hover}; }}
QPushButton:pressed {{ background: {accent_pressed}; }}
QPushButton:disabled {{ background: #3a3a3a; color: #7a7a7a; }}
QPushButton[class="secondary"] {{ background: #3a3a3a; color: {text}; border: 1px solid {border}; }}
QPushButton[class="secondary"]:hover {{ background: #454545; }}
QPushButton[class="ghost"] {{ background: transparent; color: #8a8a8a; border: 1px solid {border}; }}
QPushButton[class="ghost"]:hover {{ color: {text}; }}
QPushButton[class="danger"] {{ background: transparent; color: #e08a8a; border: 1px solid #7a2e2e; }}
QPushButton[pill="true"] {{ background: transparent; color: #8a8a8a; border: 1px solid {border}; }}
QPushButton[pill="true"]:checked {{ background: {accent_rgba}; color: #ffffff;
    border: 1px solid {accent}; }}
QToolButton {{ color: #8a8a8a; border: 1px solid {border}; }}
QToolButton:hover {{ color: {text}; }}

/* Menüs / Eingaben / Tabs */
QMenu {{ background: {bg_panel}; color: {text}; border: 1px solid {border}; }}
QMenu::item:selected {{ background: {accent}; color: {accent_text}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {bg_input}; color: {text}; border: 1px solid {border};
    selection-background-color: {accent}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {accent}; }}
QComboBox QAbstractItemView {{ background: {bg_input}; color: {text};
    selection-background-color: {accent}; }}
QTabWidget::pane {{ border: 0px; background: transparent; }}
QTabBar::tab {{ background: transparent; border: 0px; border-bottom: 3px solid transparent;
    color: #a1a1a1; border-radius: 0px; }}
QTabBar::tab:selected {{ background: transparent; border: 0px; color: {text};
    border-bottom: 3px solid {accent}; }}
QTabBar::tab:hover:!selected {{ background: {hover}; color: {text};
    border: 0px; border-bottom: 3px solid transparent; }}

/* GroupBox / Tabellen / Statusbar */
QGroupBox {{ border: 1px solid {border}; background: {bg_panel}; }}
QGroupBox::title {{ color: {accent_hell}; }}
QTreeWidget, QTreeView, QTableWidget, QTableView {{ background: {bg_input}; color: {text};
    border: 1px solid {border}; border-radius: 8px; selection-background-color: {accent_strong};
    alternate-background-color: {w['panel_dunkler2']}; outline: 0; }}
QTreeView::item, QTableView::item, QTreeWidget::item, QTableWidget::item {{
    padding: 3px 6px; border: none; }}
QHeaderView::section {{ background: {w['panel_dunkler2']}; color: #a9b5be;
    padding: 6px 8px; border: 0; border-bottom: 1px solid {border};
    border-right: 1px solid {border}; font-weight: 600; }}
QTreeView#belegBaumView {{ background: {bg_input}; alternate-background-color: {w['panel_dunkler2']};
    border: 1px solid {border}; show-decoration-selected: 1; }}
QTreeView#belegBaumView::item {{ padding: 4px 6px; }}
QTreeView#belegBaumView::item:hover {{ background: {hover}; }}
QTreeView#belegBaumView::item:selected {{ background: {accent_rgba}; color: #ffffff; }}
QTreeView#belegBaumView QHeaderView::section {{
    background: {w['panel_dunkler2']}; color: #d3dbe2; padding: 7px 8px;
    border: 0; border-bottom: 1px solid {border}; border-right: 1px solid {border};
    font-weight: 600; }}
QSplitter[joinedSplit="true"] {{ background: {bg_panel}; border: 1px solid {border}; border-radius: 8px; }}
QAbstractItemView QLineEdit, QAbstractItemView QDateEdit, QAbstractItemView QSpinBox, QAbstractItemView QDoubleSpinBox {{ margin: 0; padding: 0 4px; min-height: 0; border-radius: 4px; }}
QSplitter[joinedSplit="true"]::handle {{ background: {border}; border: none; }}
QTreeWidget[joinedPane="left"], QTableWidget[joinedPane="left"] {{ border: none; border-radius: 0px; }}
QWidget[joinedPane="right"], QWidget#stammdatenDetailHost[joinedPane="right"] {{ background: {bg_panel}; border: none; border-radius: 0px; }}
QSplitter::handle {{ background: {border}; }}
/* Kasse (POS): Trennlinie zwischen Produktflächen und Steuerung
   unsichtbar, aber verschiebbar (Breite/Setzen siehe KasseTab) */
QSplitter#kasseSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: {bg_dark};
    border-top: 1px solid {border}; }}
QCheckBox::indicator {{ border: 2px solid #9a9a9a; background: {bg_input}; }}
QCheckBox::indicator:hover {{ border: 2px solid {accent}; }}
QCheckBox::indicator:checked {{ background: {accent}; border: 2px solid {accent_hover}; }}
QRadioButton::indicator {{ border: 2px solid #9a9a9a; background: {bg_input}; }}
QRadioButton::indicator:checked {{ background: {accent}; border: 2px solid {accent_hover}; }}

/* Ribbon */
QFrame#ribbonTopbar, QFrame#ribbonTabBar {{ background: {bg_dark}; }}
QFrame#ribbonTabBar {{ border-bottom: 1px solid {border}; }}
QFrame#ribbonBandKante {{ background: {border}; border: none; }}
QPushButton#ribbonTabBtn {{ color: #8a8a8a; }}
QPushButton#ribbonTabBtn:hover {{ background: {hover}; color: {text}; }}
QPushButton#ribbonTabBtn[active="true"] {{ color: #ffffff;
    border-bottom: 3px solid {accent}; }}
QPushButton#ribbonTabBtn[back="true"] {{ color: {accent_hover}; }}
QMenu#ribbonSubMenu {{ background: {bg_panel}; color: {text};
    border: 1px solid {border}; }}
QMenu#ribbonSubMenu::item:selected {{ background: {accent_rgba}; }}
QPushButton#FileTab {{ background: {accent}; color: {accent_text}; }}
QPushButton#FileTab:hover {{ background: {accent_hover}; }}
QPushButton#RibbonCollapse {{ color: #8a8a8a; }}
QPushButton#RibbonCollapse:hover {{ background: {hover}; color: {text}; }}
QPushButton#ribbonTabArrow:hover {{ background: {hover}; color: {text}; }}
QScrollArea#ribbonBody, QScrollArea#ribbonBody > QWidget > QWidget {{
    background: {bg_panel}; }}
QFrame#compactCommandRibbon, QFrame#browserCommandRibbon {{
    background: {bg_panel}; border-bottom-color: {border}; }}
QFrame#compactCommandRibbon QToolButton:hover {{ background: {hover}; }}
QPdfView#documentPdfPreview {{ background: {bg_panel}; border-color: {border}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn {{ color: {text}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:hover {{ background: {hover}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:disabled {{ color: #5a5a5a; }}
QFrame#ribbonGroup QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled {{
    color: {text}; font-weight: 600; }}
QFrame#ribbonGroup QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled:hover {{
    color: {accent_hover}; }}
QLabel#RibbonGroupLabel {{ color: #8a8a8a; }}
QFrame#RibbonSeparator {{ background: {border}; }}
QFrame#RibbonUserSep {{ background: {accent}; }}
QFrame#RibbonSepPad {{ background: transparent; }}
QFrame#subSidebar {{ background: {bg_panel}; border-right: 1px solid {border}; }}
QPushButton#winBtn {{ color: #8a8a8a; }}
QPushButton#winBtn:hover {{ background: {hover}; color: {text}; }}
QPushButton#winBtn[close="true"]:hover {{ background: #c42b1c; color: white; }}
QFrame#ribbonFooter, QFrame#sbFooter {{ background: {bg_dark}; }}
"""]

    # Moderne Tabellen-Overrides (falls aktiv, durch Kaskade nachziehen)
    teile.append(f"""
QTreeWidget::item:selected, QTreeView::item:selected,
QTableWidget::item:selected, QTableView::item:selected {{
    background: {accent_rgba}; color: #ffffff; }}
QTreeWidget::item:hover, QTreeView::item:hover,
QTableWidget::item:hover, QTableView::item:hover {{ background: {hover}; }}
""")

    # Verläufe + Opacity (überschreiben die Flachfarben oben)
    regeln = verlauf_regeln_theme(w)
    if regeln:
        teile.append(regeln)

    return "\n".join(teile)


def verlauf_regeln_theme(w: dict) -> str:
    """Verlaufs-/Opacity-Regeln aus fertigen theme_werte()."""
    regeln = []
    if w["grad_fenster"]:
        regeln.append(f"""
QMainWindow {{ background: {w['grad_fenster']}; }}
QFrame#topbar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonTopbar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonTabBar {{ background: {w['grad_fenster']}; }}
QFrame#ribbonFooter {{ background: {w['grad_fenster']}; }}
QFrame#sbFooter {{ background: {w['grad_fenster']}; }}
QStatusBar {{ background: {w['grad_fenster']}; }}
""")
    if w["grad_ribbon"]:
        regeln.append(f"""
QScrollArea#ribbonBody, QScrollArea#ribbonBody > QWidget > QWidget {{
    background: {w['grad_ribbon']}; }}
""")
    if w["grad_sidebar"]:
        regeln.append(f"""
QFrame#sidebar {{ background: {w['grad_sidebar']}; }}
QFrame#subSidebar {{ background: {w['grad_sidebar']}; }}
""")
    if w["opacity_ribbon_f"] < 1.0:
        basis = _hex_zu_rgba(w["bg_panel"], w["opacity_ribbon_f"])
        regeln.append(f"""
QScrollArea#ribbonBody, QScrollArea#ribbonBody > QWidget > QWidget {{
    background: {basis}; }}
""")
    if w["opacity_panels_f"] < 1.0:
        basis = _hex_zu_rgba(w["bg_panel"], w["opacity_panels_f"])
        regeln.append(f"""
QGroupBox {{ background: {basis}; }}
QTabWidget::pane {{ background: {basis}; }}
""")
    return "\n".join(regeln)
