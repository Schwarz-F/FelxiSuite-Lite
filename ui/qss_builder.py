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


def _farbmischung(a, b, anteil):
    a, b = a.lstrip('#'), b.lstrip('#')
    if len(a) == 3:
        a = ''.join(v * 2 for v in a)
    if len(b) == 3:
        b = ''.join(v * 2 for v in b)
    return '#'+''.join(f'{round(int(a[i:i+2],16)*(1-anteil)+int(b[i:i+2],16)*anteil):02x}'
                       for i in (0, 2, 4))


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
        "neutral_muted": _farbmischung(t["bg_panel"], t["text"], .76),
        "neutral_disabled": _farbmischung(t["bg_panel"], t["text"], .53),
        "neutral_button": _farbmischung(t["bg_panel"], t["text"], .10),
        "neutral_button_hover": _farbmischung(t["bg_panel"], t["text"], .17),
        "selection_surface": _farbmischung(t["bg_input"], accent, auswahl),
        # Abgeleitete Überlagerungen
        "accent_rgba": _hex_zu_rgba(accent, auswahl),
        "accent_strong_rgba": _hex_zu_rgba(accent,
                                           min(auswahl * 2.2, 1.0)),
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
QFrame#ribbonBody {{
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
QFrame#ribbonBody {{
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


def theme_anwenden(app, theme=None, *, qss=None):
    """Apply the same native Qt palette at startup and during preview changes."""
    from PySide6.QtGui import QColor, QPalette
    from ui.app_styles import build_app_qss
    w = theme_werte(theme or {})
    app.setProperty("sortwareThemeAktiv", bool(theme))
    palette = QPalette()
    teile = {
        QPalette.Window: w['bg_dark'], QPalette.WindowText: w['text'],
        QPalette.Base: w['bg_input'], QPalette.AlternateBase: w['panel_dunkler2'],
        QPalette.Text: w['text'], QPalette.Button: w['neutral_button'],
        QPalette.ButtonText: w['text'], QPalette.Highlight: w['selection_surface'],
        QPalette.HighlightedText: w['accent_text'], QPalette.PlaceholderText: w['neutral_muted'],
        QPalette.ToolTipBase: w['bg_panel'], QPalette.ToolTipText: w['text'],
        QPalette.Link: w['accent'], QPalette.Mid: w['border'],
    }
    for rolle, farbe in teile.items():
        palette.setColor(rolle, QColor(farbe))
    for rolle in (QPalette.WindowText, QPalette.ButtonText, QPalette.Text):
        palette.setColor(QPalette.Disabled, rolle, QColor(w['neutral_disabled']))
    if app.palette() != palette:
        app.setPalette(palette)
    if qss is None:
        qss = app_qss_mit_theme(theme) if theme else build_app_qss()
    if app.styleSheet() != qss:
        app.setStyleSheet(qss)


def dashboard_theme_qss(w=None):
    if w is None:
        w = theme_werte({})
    panel, bord, dark, accent, text = (w[k] for k in ('bg_panel', 'border', 'bg_dark', 'accent', 'text'))
    base, hover, muted = (w[k] for k in ('bg_input', 'hover_overlay', 'neutral_muted'))
    return f"""
QFrame#dashPanel, QFrame#dashCustomWidget {{background: {panel}; border: 1px solid {bord}; border-radius: 8px;}}
QFrame#reportKpiCard, QFrame#portalCard, QFrame#kpiCard {{background-color: {panel};}}
QFrame#kpiCard[dashboardActionable="true"]:hover {{background: {w['neutral_button']};}}
QLabel[dashboardKpiValue="true"] {{color: {text}; font-size: 15px; font-weight: 600;
    font-family: 'IBM Plex Mono', Consolas, monospace; background: transparent; border: none;}}
QFrame#dashboardUmsatzBalken {{background: {accent}; border-radius: 3px 3px 0 0; border: none;}}
QFrame#dashboardWechslerHost {{background: {dark}; border-top: 1px solid {bord};}}
QTabBar#dashboardWechsler::tab {{background: {base}; color: {muted}; padding: 1px 10px; margin: 0 1px;
    border: 1px solid {bord}; border-bottom: none; border-radius: 4px 4px 0 0; font-size: 10.5px;}}
QTabBar#dashboardWechsler::tab:selected {{background: {panel}; color: {text};
    border-top: 2px solid {accent}; font-weight: 600;}}
QTabBar#dashboardWechsler::tab:hover:!selected {{color: {text};}}
QPushButton[dashboardButton="true"] {{padding: 0; background: transparent;
    border: 1px solid transparent; border-radius: 5px;}}
QPushButton[dashboardPrimary="true"] {{background: {accent};}}
QPushButton[dashboardButton="true"]:hover {{background: {hover}; border-color: {bord};}}
QPushButton[dashboardPrimary="true"]:hover {{background: {w['accent_hover']};}}
QPushButton[dashboardButton="true"]:focus {{border-color: {accent};}}
QPushButton[dashboardButton="true"]:pressed, QPushButton[dashboardActive="true"] {{background: {accent};}}
QPushButton[dashboardButton="true"]:disabled {{background: transparent; border-color: transparent;}}
"""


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
    muted = w["neutral_muted"]
    disabled = w["neutral_disabled"]
    secondary = w["neutral_button"]
    secondary_hover = w["neutral_button_hover"]
    # Tabellen liegen optisch zwischen Panel und Eingabefeld. Alternierende
    # Zeilen nur leicht absetzen; keine aufgehellte Panel-Farbe als Zebra.
    table_body = _farbmischung(bg_panel, bg_input, .40)
    table_alt = _farbmischung(table_body, text, .025)
    table_header = _farbmischung(table_body, text, .045)
    table_rule = _farbmischung(table_body, text, .105)
    table_hover = _farbmischung(table_body, text, .060)
    table_strength = min(w["opacity_auswahl"] / 100.0 * 1.65, .60)
    table_selected = _farbmischung(table_body, accent, table_strength)

    from ui.app_styles import DROPDOWN_ARROW_DARK, DROPDOWN_ARROW_LIGHT
    dropdown_arrow = DROPDOWN_ARROW_LIGHT if _ist_dunkel(bg_input) else DROPDOWN_ARROW_DARK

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
QPushButton#navItem {{ color: {muted}; }}
QPushButton#navItem:hover {{ background: {hover}; color: {text}; }}
QPushButton#navItem[active="true"] {{ background: {accent_rgba}; color: #ffffff;
    border-left: 2px solid {accent}; }}
QPushButton#navItem[back="true"] {{ color: {accent_hover}; }}
QPushButton#navItem[back="true"]:hover {{ color: {accent}; }}
QLabel#crumbTitle {{ color: {text}; }}
QLabel#crumbSub, QLabel#userRole, QLabel#brandSub {{ color: {muted}; }}
QToolButton#userBtn {{ color: {text}; }}
QToolButton#userBtn:hover {{ background: {hover}; }}

/* Buttons */
QPushButton {{ background: {accent}; color: {accent_text}; }}
QPushButton:hover {{ background: {accent_hover}; }}
QPushButton:pressed {{ background: {accent_pressed}; }}
QPushButton:disabled {{ background: {secondary}; color: {disabled}; }}
QPushButton#ticketNotifications, QPushButton#lockApplication, QPushButton#topbarUndo {{ background: transparent; border: 1px solid transparent; color: {text}; }}
QPushButton#ticketNotifications:hover, QPushButton#lockApplication:hover, QPushButton#topbarUndo:hover {{ background: {hover}; border-color: transparent; }}
QPushButton#ticketNotifications:pressed, QPushButton#lockApplication:pressed, QPushButton#topbarUndo:pressed {{ background: {secondary_hover}; border-color: transparent; }}
QPushButton#ticketNotifications:disabled, QPushButton#lockApplication:disabled, QPushButton#topbarUndo:disabled {{ background: transparent; border-color: transparent; color: {disabled}; }}
QPushButton[class="secondary"] {{ background: {secondary}; color: {text}; border: 1px solid {border}; }}
QPushButton[class="secondary"]:hover {{ background: {secondary_hover}; }}
QPushButton[class="ghost"] {{ background: transparent; color: {muted}; border: 1px solid {border}; }}
QPushButton[class="ghost"]:hover {{ color: {text}; }}
QPushButton[class="danger"] {{ background: transparent; color: #e08a8a; border: 1px solid #7a2e2e; }}
QPushButton[pill="true"] {{ background: transparent; color: {muted}; border: 1px solid {border}; }}
QPushButton[pill="true"]:checked {{ background: {accent_rgba}; color: #ffffff;
    border: 1px solid {accent}; }}
QToolButton {{ color: {muted}; border: 1px solid {border}; }}
QToolButton:hover {{ color: {text}; }}

QComboBox#companyPick {{background: {bg_input}; color: {text}; border-color: {border};}}

/* Menüs / Eingaben / Tabs */
QMenu {{ background: {bg_panel}; color: {text}; border: 1px solid {border}; }}
QMenu::item:selected {{ background: {accent}; color: {accent_text}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{
    background: {bg_input}; color: {text}; border: 1px solid {border};
    selection-background-color: {accent}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QComboBox:focus, QAbstractSpinBox:focus {{
    border: 1px solid {accent}; }}
QComboBox::down-arrow {{ image: url("{dropdown_arrow}"); }}
QComboBox QAbstractItemView {{ background: {bg_input}; color: {text};
    selection-background-color: {accent}; }}
QTabWidget::pane {{ border: 0px; background: transparent; }}
QTabBar::tab {{ background: transparent; border: 0px; border-bottom: 3px solid transparent;
    color: #a1a1a1; border-radius: 0px; }}
QTabBar::tab:selected {{ background: transparent; border: 0px; color: {text};
    border-bottom: 3px solid {accent}; }}
QTabBar::tab:hover:!selected {{ background: {hover}; color: {text};
    border: 0px; border-bottom: 3px solid transparent; }}

QFrame#protoPanel, QFrame#kpiCard {{ background: {bg_panel}; border-color: {border}; }}
QFrame#kpiCard {{ border-top-color: {accent}; }}
QLabel[themeKpiLabel="true"] {{ color: {muted}; }}
QLabel[themeKpiValue="true"] {{ color: {text}; }}

/* GroupBox / Tabellen / Statusbar */
QGroupBox {{ border: 1px solid {border}; background: {bg_panel}; }}
QGroupBox::title {{ color: {accent_hell}; }}
QTreeWidget, QTreeView, QTableWidget, QTableView {{
    background-color: {table_body}; color: {text};
    border: 1px solid {border}; border-radius: 8px; padding: 2px;
    alternate-background-color: {table_alt}; gridline-color: {table_rule};
    selection-background-color: {table_selected}; selection-color: {text}; outline: 0;
}}
QListWidget {{ background: {bg_input}; color: {text};
    border: 1px solid {border}; border-radius: 8px; padding: 2px;
    alternate-background-color: {w['panel_dunkler2']}; outline: 0; }}
QTreeView::item, QTableView::item, QTreeWidget::item, QTableWidget::item {{
    padding: 3px 6px; border: 0; border-bottom: 1px solid {table_rule}; }}
QHeaderView, QTableCornerButton::section {{ background: {table_header}; }}
QHeaderView::section {{ background: {table_header}; color: {text};
    padding: 6px 8px; border: 0; border-bottom: 1px solid {table_rule};
    border-right: 1px solid {table_rule}; font-weight: 600; }}
QTreeView#belegBaumView {{ background-color: {table_body};
    alternate-background-color: {table_alt}; border: 1px solid {border}; show-decoration-selected: 1; }}
QTreeView#belegBaumView::item {{ padding: 4px 8px; }}
QTreeView#belegBaumView::item:hover:!selected {{ background-color: {table_hover}; }}
QTreeView#belegBaumView::item:selected {{ background-color: {table_selected}; color: {text}; }}
QTreeView#belegBaumView::branch {{ background: transparent; }}
QTreeView#belegBaumView QHeaderView::section {{
    background: {table_header}; color: {text}; padding: 6px 8px;
    border: 0; border-bottom: 1px solid {table_rule}; border-right: 1px solid {table_rule};
    font-weight: 600; }}
QWidget[wwsListenSeite="true"] {{ background: {bg_dark}; }}
QTreeView[wwsListenTabelle="true"] {{ background-color: {table_body}; alternate-background-color: {table_alt}; }}
QSplitter[joinedSplit="true"] {{ background: {bg_panel}; border: 1px solid {border}; border-radius: 8px; padding: 2px; }}
QAbstractItemView QLineEdit, QAbstractItemView QDateEdit, QAbstractItemView QSpinBox, QAbstractItemView QDoubleSpinBox {{ margin: 0; padding: 0 4px; min-height: 0; border-radius: 4px; }}
QSplitter[joinedSplit="true"]::handle {{ background: {border}; border: none; }}
QTreeView[joinedPane="left"], QTableView[joinedPane="left"] {{ border: none; border-radius: 0px; padding: 0; }}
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
QPushButton#ribbonTabBtn {{ color: {muted}; }}
QPushButton#ribbonTabBtn:hover {{ background: {hover}; color: {text}; }}
QPushButton#ribbonTabBtn[active="true"] {{ color: {text};
    border-bottom: 3px solid {accent}; }}
QPushButton#ribbonTabBtn[back="true"] {{ color: {accent_hover}; }}
QMenu#ribbonSubMenu {{ background: {bg_panel}; color: {text};
    border: 1px solid {border}; }}
QMenu#ribbonSubMenu::item:selected {{ background: {accent_rgba}; }}
QPushButton#FileTab {{ background: {accent}; color: {accent_text}; }}
QPushButton#FileTab:hover {{ background: {accent_hover}; }}
QPushButton#RibbonCollapse {{ color: {text}; }}
QPushButton#RibbonCollapse:hover {{ background: {hover}; color: {text}; }}
QPushButton#ribbonTabArrow:hover {{ background: {hover}; color: {text}; }}
QFrame#ribbonBody {{
    background: {bg_panel}; }}
QFrame#compactCommandRibbon {{
    background: {bg_panel}; border-bottom-color: {border}; }}
QFrame#compactCommandRibbon QToolButton:hover {{ background: {hover}; }}
QFrame[kassenKompakt="true"] QToolButton:enabled {{ color: {text}; }}
QPdfView#documentPdfPreview {{ background: {bg_panel}; border-color: {border}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn {{ color: {text}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:hover {{ background: {hover}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:disabled {{ color: {disabled}; }}
QFrame#ribbonGroup QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled {{
    color: {text}; font-weight: 600; }}
QFrame#ribbonGroup QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled:hover {{
    color: {accent_hover}; }}
QLabel#RibbonGroupLabel {{ color: {muted}; }}
QFrame#RibbonSeparator {{ background: {border}; }}
QFrame#RibbonUserSep {{ background: {accent}; }}
QFrame#RibbonSepPad {{ background: transparent; }}
QFrame#subSidebar {{ background: {bg_panel}; border: 0; border-right: 1px solid {border}; }}
QPushButton#winBtn {{ color: {muted}; }}
QPushButton#winBtn:hover {{ background: {hover}; color: {text}; }}
QPushButton#winBtn[close="true"]:hover {{ background: #c42b1c; color: white; }}
QFrame#ribbonFooter, QFrame#sbFooter {{ background: {bg_dark}; }}
"""]

    # Moderne Tabellen-Overrides (falls aktiv, durch Kaskade nachziehen)
    teile.append(f"""
QTreeWidget::item:selected, QTreeView::item:selected,
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: {table_selected}; color: {text}; }}
QTreeWidget::item:hover:!selected, QTreeView::item:hover:!selected,
QTableWidget::item:hover:!selected, QTableView::item:hover:!selected {{ background-color: {table_hover}; }}
QListWidget::item:selected {{ background: {accent_rgba}; color: {text}; }}
QListWidget::item:hover:!selected {{ background: {hover}; }}
""")

    # Verläufe + Opacity (überschreiben die Flachfarben oben)
    regeln = verlauf_regeln_theme(w)
    if regeln:
        teile.append(regeln)

    teile.append(dashboard_theme_qss(w))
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
QFrame#ribbonBody {{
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
QFrame#ribbonBody {{
    background: {basis}; }}
""")
    if w["opacity_panels_f"] < 1.0:
        basis = _hex_zu_rgba(w["bg_panel"], w["opacity_panels_f"])
        regeln.append(f"""
QGroupBox {{ background: {basis}; }}
QTabWidget::pane {{ background: {basis}; }}
""")
    return "\n".join(regeln)
