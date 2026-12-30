"""Anwendungsfarben und QSS ohne Import des Hauptfensters.

Import beim Login vermeidet das frühe Laden von POS, Payroll und Reports.
"""

from pathlib import Path
from ui.tab_style import NATIV_TAB_ABSTAND_INHALT, RIBBON_TAB_INNEN


_ARROW_ASSETS = Path(__file__).resolve().parents[1] / "assets"
DROPDOWN_ARROW_LIGHT = (_ARROW_ASSETS / "dropdown_hell.svg").as_posix()
DROPDOWN_ARROW_DARK = (_ARROW_ASSETS / "dropdown_dunkel.svg").as_posix()


EXCEL_GREEN = "#217346"
EXCEL_GREEN_HOVER = "#1a5c38"
BG_DARK = "#1e1e1e"
BG_PANEL = "#252526"
BG_INPUT = "#2d2d2d"
BORDER = "#3c3c3c"
TEXT = "#d4d4d4"

APP_QSS = f"""
/* ---------- Basis ---------- */
QWidget {{ color: {TEXT}; font-family: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif; font-size: 13px; }}
QMainWindow, QDialog {{ background: {BG_DARK}; }}
QDialog {{ background: {BG_PANEL}; }}
QLabel {{ background: transparent; }}
QLabel[uiStatus="secondary"] {{ color: palette(mid); font-size: 11px; }}
QWidget#stammdatenDetailHost {{ background: {BG_PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QToolTip {{ background: #2a2a2b; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 6px; }}

/* ---------- Scrollbars ---------- */
QScrollArea {{ border: 1px solid {BORDER}; background: {BG_PANEL}; border-radius: 8px; }}
QScrollArea > QWidget > QWidget {{ background: {BG_PANEL}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; min-height: 24px; border-radius: 5px; }}
QScrollBar::handle:vertical:hover {{ background: #4a4a4a; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; min-width: 24px; border-radius: 5px; }}
QScrollBar::handle:horizontal:hover {{ background: #4a4a4a; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------- Sidebar ---------- */
QFrame#sidebar {{ background: {BG_PANEL}; border-right: 1px solid {BORDER}; }}
QFrame#brand {{ background: transparent; border: none; border-bottom: 1px solid {BORDER}; }}
QLabel#brandMark {{ background: {EXCEL_GREEN}; color: white; font-family: "IBM Plex Mono", Consolas, monospace; font-weight: 600; font-size: 13px; border-radius: 6px; }}
QLabel#brandName {{ color: #ffffff; font-size: 14px; font-weight: 600; }}
QLabel#brandSub {{ color: #8a8a8a; font-size: 11px; }}
QLabel#groupLabel {{ color: #5f5f5f; font-size: 10px; padding: 10px 10px 2px 10px; background: transparent; }}
QPushButton#navItem {{ background: transparent; color: #8a8a8a; border: none; border-left: 2px solid transparent; border-radius: 6px; padding: 7px 10px; text-align: left; font-weight: 500; }}
QPushButton#navItem:hover {{ background: #2d2d2e; color: {TEXT}; }}
QPushButton#navItem[active="true"] {{ background: rgba(33,115,70,.16); color: #ffffff; border-left: 2px solid {EXCEL_GREEN}; font-weight: 600; }}
QPushButton#navItem[back="true"] {{ color: #6fbf92; }}
QPushButton#navItem[back="true"]:hover {{ color: #8fcfa8; }}
QPushButton#collapseBtn {{ background: transparent; color: #8a8a8a; border: none; text-align: left; padding: 8px 10px; border-radius: 6px; font-size: 12px; }}
QPushButton#collapseBtn:hover {{ background: #2d2d2e; color: {TEXT}; }}
QScrollArea#navScroll {{ border: none; background: transparent; }}
QScrollArea#navScroll > QWidget > QWidget {{ background: transparent; }}

/* ---------- Topbar ---------- */
QFrame#topbar {{ background: {BG_DARK}; border: none; border-bottom: 1px solid {BORDER}; }}
QLabel#crumbTitle {{ font-size: 15px; font-weight: 600; color: {TEXT}; background: transparent; }}
QLabel#crumbSub {{ font-size: 11px; color: #8a8a8a; background: transparent; }}
QComboBox#companyPick {{ background: {BG_INPUT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 10px; color: {TEXT}; font-size: 12px; }}
QLabel#avatar {{ background: #3a3a3a; color: {TEXT}; border-radius: 14px; font-family: "IBM Plex Mono", Consolas, monospace; font-weight: 600; font-size: 11px; }}
QLabel#userName {{ font-size: 12px; font-weight: 500; color: {TEXT}; background: transparent; }}
QLabel#userRole {{ font-size: 10px; color: #8a8a8a; background: transparent; }}
QToolButton#userBtn {{ background: transparent; color: {TEXT}; border: none;
    border-radius: 14px; padding: 5px 10px; font-weight: 500; font-size: 12px; }}
QToolButton#userBtn:hover {{ background: #2d2d2e; }}
QToolButton#userBtn::menu-indicator {{ image: none; width: 0px; }}

/* ---------- Meldungen in der Kopfzeile ---------- */
QPushButton#ticketNotifications, QPushButton#lockApplication, QPushButton#topbarUndo {{ background: transparent; border: 1px solid transparent;
    color: {TEXT}; border-radius: 6px; padding: 3px; }}
QPushButton#ticketNotifications:hover, QPushButton#lockApplication:hover, QPushButton#topbarUndo:hover {{ background: {BG_INPUT}; border-color: transparent; }}
QPushButton#ticketNotifications:pressed, QPushButton#lockApplication:pressed, QPushButton#topbarUndo:pressed {{ background: {BORDER}; border-color: transparent; }}
QPushButton#ticketNotifications:focus, QPushButton#lockApplication:focus, QPushButton#topbarUndo:focus {{ border-color: #8a8a8a; }}
QPushButton#ticketNotifications:disabled, QPushButton#lockApplication:disabled, QPushButton#topbarUndo:disabled {{ background: transparent; border-color: transparent; color: #777777; }}
QFrame#ticketNotificationPanel {{ background: {BG_PANEL}; border: 1px solid {BORDER};
    border-radius: 7px; margin: 4px 8px; }}
QLabel#ticketPanelHeading {{ padding: 2px 6px; font-weight: 600; }}
QTextEdit#ticketPanelPreview {{ background: transparent; padding: 0px; border: none; color: {TEXT}; }}
QLabel#ticketState {{ padding: 1px 5px; font-size: 11px; }}
QScrollArea#ticketPanelScroll {{ border: none; background: transparent; }}
QScrollArea#bonDruckbildScroll {{ background: palette(base); border: 0; }}
QLabel#bonDruckbildBild {{ background: palette(base); }}
QFrame#portalDashboardHero {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 palette(highlight),
        stop:0.66 palette(alternate-base),stop:1 palette(tooltip-base)); }}
QFrame#personalPortalTabHost, QTabBar#personalPortalTabs::tab {{
    background: palette(alternate-base); }}
QFrame#portalDienstplanTag {{ background: palette(base); }}
QFrame#portalDienstplanTag[portalHeute="true"] {{ background: palette(highlight); }}
QToolButton#ticketPanelAction {{ background: transparent; color: {TEXT}; text-align: left;
    border: 1px solid transparent; padding: 3px 6px; }}
QToolButton#ticketPanelAction:hover {{ background: {BG_INPUT}; }}
QToolButton#ticketPanelAction:focus {{ border-color: #8a8a8a; }}
QToolButton#ticketPanelAction:disabled {{ color: #8a8a8a; }}
QFrame#ticketPanelSeparator {{ background: {BORDER}; }}

/* ---------- Buttons ---------- */
QPushButton {{ background: {EXCEL_GREEN}; color: white; border: none;
    padding: 5px 12px; font-weight: 600; border-radius: 6px; }}
QPushButton:hover {{ background: {EXCEL_GREEN_HOVER}; }}
QPushButton:pressed {{ background: #14472b; }}
QPushButton:disabled {{ background: #3a3a3a; color: #7a7a7a; }}
QPushButton[class="secondary"] {{ background: #3a3a3a; color: {TEXT}; border: 1px solid {BORDER}; }}
QPushButton[class="secondary"]:hover {{ background: #454545; }}
QPushButton[class="ghost"] {{ background: transparent; color: #8a8a8a; border: 1px solid {BORDER}; }}
QPushButton[class="ghost"]:hover {{ color: {TEXT}; border-color: #555555; }}
QPushButton[class="danger"] {{ background: transparent; color: #e08a8a; border: 1px solid #7a2e2e; }}
QPushButton[class="danger"]:hover {{ background: #7a2e2e; color: white; }}

/* ---------- Pill-Buttons (Reports-Zeitfilter) ---------- */
QPushButton[pill="true"] {{ background: transparent; color: #8a8a8a; border: 1px solid {BORDER};
    padding: 6px 12px; border-radius: 20px; font-size: 12px; font-weight: 500; }}
QPushButton[pill="true"]:hover {{ color: {TEXT}; border-color: #555555; }}
QPushButton[pill="true"]:checked {{ background: rgba(33,115,70,.16); color: #ffffff;
    border: 1px solid {EXCEL_GREEN}; }}

/* ---------- ToolButton (Dropdowns) ---------- */
QToolButton {{ background: transparent; color: #8a8a8a; border: 1px solid {BORDER};
    padding: 5px 12px; font-weight: 500; border-radius: 6px; }}
QToolButton:hover {{ color: {TEXT}; border-color: #555555; }}
QToolButton:disabled {{ color: #5f5f5f; border-color: #333333; }}
QToolButton::menu-indicator {{ width: 10px; }}

/* ---------- Menüs ---------- */
QMenu {{ background: #2a2a2b; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {EXCEL_GREEN}; color: white; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}

/* ---------- Eingaben ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{
    background: {BG_INPUT}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 9px;
    selection-background-color: {EXCEL_GREEN}; }}
/* Zahleneingaben: gleiche Höhe und Einfassung wie Text- und Auswahllisten. */
QAbstractSpinBox {{ background: {BG_INPUT}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 9px;
    min-height: 22px; selection-background-color: {EXCEL_GREEN}; }}
QAbstractSpinBox:focus {{ border: 1px solid #5a8a6f; }}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 0px; height: 0px; border: none; background: transparent; }}
QSpinBox::up-arrow, QSpinBox::down-arrow,
QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow {{ image: none; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{ border: 1px solid #5a8a6f; }}
QLineEdit, QComboBox {{ min-height: 22px; }}
/* Native, unterhalb verankerte Auswahl statt Menüdarstellung. */
QComboBox {{ combobox-popup: 0; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right;
    width: 22px; border: 0; background: transparent; }}
QComboBox::down-arrow {{ image: url("{DROPDOWN_ARROW_LIGHT}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView::item {{ min-height: 24px; }}
QLineEdit:disabled {{ color: #5a5a5a; background: #262626; border: 1px solid #303030; }}
QLabel:disabled {{ color: #5a5a5a; }}
QComboBox QAbstractItemView {{ background: {BG_INPUT}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 6px; selection-background-color: {EXCEL_GREEN}; }}

/* ---------- Untertabs: exakt der flache Ribbon-Stil ---------- */
QTabWidget::pane {{ border: 0px; border-radius: 0px; background: transparent; top: 0px; }}
QTabBar {{ background: transparent; border: 0px; }}
QTabBar::tab {{ background: transparent; color: #a1a1a1; border: 0px;
    border-bottom: 3px solid transparent; border-radius: 0px;
    padding: 9px 15px; margin: 0 2px {NATIV_TAB_ABSTAND_INHALT}px 0; min-height: 20px; }}
QTabBar::tab:selected {{ color: #ffffff; background: transparent;
    border: 0px; border-bottom: 3px solid {EXCEL_GREEN}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; background: #2d2d2e;
    border: 0px; border-bottom: 3px solid transparent; }}
QTabBar QToolButton {{ border: 0px; background: transparent; border-radius: 0px; }}
QTabBar QToolButton:hover {{ background: #303032; }}

/* ---------- GroupBox / Panels ---------- */
QGroupBox {{ font-weight: 600; color: #ffffff; border: 1px solid {BORDER}; border-radius: 8px;
    margin-top: 12px; padding: 10px 8px 8px 8px; background: {BG_PANEL}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #6fbf92; }}

/* ---------- Gemeinsame Detail- und Kennzahlenflächen ---------- */
QFrame#protoPanel, QFrame#kpiCard {{ background: {BG_PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#kpiCard {{ border-top: 3px solid {EXCEL_GREEN}; }}
QLabel[themeKpiLabel="true"] {{ color: #8a8a8a; font-size: 10.5px; background: transparent; }}
QLabel[themeKpiValue="true"] {{ color: {TEXT}; font-family: 'IBM Plex Mono', Consolas, monospace;
    font-size: 21px; font-weight: 600; background: transparent; }}
/* ---------- Tabellen ---------- */
QTreeWidget, QTreeView, QTableWidget, QTableView {{ background: {BG_INPUT}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 2px;
    alternate-background-color: #2a2a2b; gridline-color: #2c2c2d;
    selection-background-color: #2f4a3c; selection-color: white; }}
QHeaderView {{ background: #232324; }}
QHeaderView::section {{ background: #232324; color: #8a8a8a; padding: 8px 12px;
    font-weight: 600; font-size: 11px; border: none;
    border-bottom: 1px solid {BORDER}; border-right: 1px solid #2c2c2d; }}

/* ---------- Splitter / Statusbar / Dialoge ---------- */
QWidget[wwsListenSeite="true"] {{ background: {BG_DARK}; }}
QTreeView[wwsListenTabelle="true"] {{ background: {BG_PANEL}; alternate-background-color: {BG_PANEL}; }}
QSplitter[joinedSplit="true"] {{ background: {BG_PANEL}; border: 1px solid {BORDER}; border-radius: 8px; padding: 2px; }}
QAbstractItemView QLineEdit, QAbstractItemView QDateEdit, QAbstractItemView QSpinBox, QAbstractItemView QDoubleSpinBox {{ margin: 0; padding: 0 4px; min-height: 0; border-radius: 4px; }}
QSplitter[joinedSplit="true"]::handle {{ background: {BORDER}; border: none; }}
QTreeView[joinedPane="left"], QTableView[joinedPane="left"] {{ border: none; border-radius: 0px; padding: 0; }}
QWidget[joinedPane="right"], QWidget#stammdatenDetailHost[joinedPane="right"] {{ background: {BG_PANEL}; border: none; border-radius: 0px; }}
QSplitter::handle {{ background: {BORDER}; }}
/* Kasse (POS): Trennlinie zwischen Produktfläche und Steuerung
   unsichtbar, aber verschiebbar (siehe KasseTab.kasse_splitter) */
QSplitter#kasseSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: #181818; color: #9a9a9a; border-top: 1px solid {BORDER};
    min-height: 22px; max-height: 24px; }}
QStatusBar QLabel {{ font-size: 11px; }}
QCheckBox, QRadioButton {{ spacing: 8px; color: {TEXT}; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px;
    border: 2px solid #9a9a9a; border-radius: 4px; background: {BG_INPUT}; }}
QCheckBox::indicator:hover {{ border: 2px solid {EXCEL_GREEN}; }}
QCheckBox::indicator:checked {{ background: {EXCEL_GREEN}; border: 2px solid #35b06b; }}
QRadioButton::indicator {{ width: 16px; height: 16px;
    border: 2px solid #9a9a9a; border-radius: 10px; background: {BG_INPUT}; }}
QRadioButton::indicator:checked {{ background: {EXCEL_GREEN}; border: 2px solid #35b06b;
    border-radius: 10px; }}
QMessageBox, QInputDialog {{ background: {BG_PANEL}; }}
"""

# ---------------------------------------------------------------------------
# Top-Ribbon (zweiter Ansichtsmodus neben der Sidebar)
# Object-Names wie im UI-Export: #RibbonTabBar, #RibbonBody, …
# ---------------------------------------------------------------------------
RIBBON_QSS = f"""
/* ---------- Ribbon-Tab-Leiste ---------- */
QFrame#ribbonTopbar {{ background: {BG_PANEL}; border: none; }}
QFrame#ribbonTabBar {{ background: {BG_PANEL}; border: none;
    border-bottom: 1px solid {BORDER}; }}
/* Trennlinie zwischen Bandkörper und Seitenfläche: Band, Unterseiten-
   Sidebar und gescrollter Seiteninhalt sind alle #252526 - nur eine
   1px-Linie hält die Kante sichtbar (Design: Trennung = #3c3c3c). */
QFrame#ribbonBandKante {{ background: {BORDER}; border: none; }}
QLabel#ribbonBrand {{ background: transparent; border: none; }}
QLabel#ribbonBrandName {{ background: transparent; border: none;
    color: #ffffff; font-size: 14px; font-weight: 600; }}
QPushButton#ribbonTabBtn {{ background: transparent; color: #8a8a8a;
    border: none; border-bottom: 3px solid transparent; border-radius: 0;
    padding: 4px {RIBBON_TAB_INNEN}px; }}
QPushButton#ribbonTabBtn:hover {{ background: #2d2d2e; color: {TEXT};
    border: none; border-bottom: 3px solid transparent; border-radius: 0; }}
QPushButton#ribbonTabBtn[active="true"] {{ background: transparent;
    color: #ffffff; border-bottom: 3px solid {EXCEL_GREEN};
    font-weight: 600; }}
QPushButton#ribbonTabBtn[back="true"] {{ color: #6fbf92; }}
QPushButton#ribbonTabBtn[hat_sub="true"]::menu-indicator {{
    image: none; width: 0; }}
QMenu#ribbonSubMenu {{ background: {BG_PANEL}; color: {TEXT};
    border: 1px solid {BORDER}; }}
QMenu#ribbonSubMenu::item:selected {{ background: rgba(33,115,70,.35); }}
QPushButton#FileTab {{ background: {EXCEL_GREEN}; border: none;
    color: white; border-radius: 4px; font-weight: 600; }}
QPushButton#FileTab:hover {{ background: {EXCEL_GREEN_HOVER}; }}
QPushButton#RibbonCollapse {{ background: transparent; color: {TEXT};
    border: none; border-radius: 4px; padding: 0; }}
QPushButton#RibbonCollapse:hover {{ background: #2d2d2e; color: {TEXT}; }}
/* Pfeile sind reine Navigationselemente, keine grünen Aktionsbuttons. */
QPushButton#ribbonTabArrow {{ background: transparent; color: #8a8a8a;
    border: none; border-radius: 4px; padding: 0; font-weight: 500; }}
QPushButton#ribbonTabArrow:hover {{ background: #2d2d2e; color: {TEXT}; }}
QPushButton#ribbonTabArrow:disabled {{ background: transparent; color: #555555; }}

/* ---------- Bandkörper ---------- */
QFrame#ribbonBody {{ border: none; background: {BG_PANEL};
    border-radius: 0; }}
QFrame#compactCommandRibbon {{
    background: {BG_PANEL}; border: 0; border-bottom: 1px solid {BORDER}; }}
QFrame#compactCommandRibbon QToolButton {{ background: transparent; border: 0;
    padding: 2px 5px; border-radius: 4px; }}
QFrame#compactCommandRibbon QToolButton:hover {{ background: #2d2d2e; }}
QFrame[kassenKompakt="true"] QToolButton:enabled {{ color: {TEXT}; }}
QPdfView#documentPdfPreview {{ background: {BG_PANEL}; border: 1px solid {BORDER}; }}
QFrame#ribbonGroup {{ background: transparent; border: none; }}
QFrame#ribbonGroup QToolButton#ribbonBtn {{
    background: transparent; color: {TEXT}; border: none;
    border-radius: 4px; padding: 2px 4px; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:hover {{ background: #2d2d2e;
    border: none; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:disabled {{ color: #5a5a5a; }}
QFrame#ribbonGroup QToolButton#ribbonBtn:pressed {{ background: #35404b; }}
QLabel#RibbonGroupLabel {{ color: #8a8a8a; font-size: 11px;
    background: transparent; }}
QFrame#RibbonSeparator {{ background: {BORDER}; max-width: 1px;
    min-width: 1px; border: none; }}
/* Nutzer-Trennstrich (Ribbon-Editor): 2px-Akzentlinie; der Pad davor
   ist nur Abstand. QFrame statt QWidget, sonst bleibt das QSS-Background
   unsichtbar (Grund für die fruehere 'Trennlinien werden nicht
   angezeigt'-Meldung). */
QFrame#RibbonUserSep {{ background: {EXCEL_GREEN}; max-width: 2px;
    min-width: 2px; border: none; }}
QFrame#RibbonSepPad {{ background: transparent; border: none; }}

/* ---------- Unterseiten-Sidebar im Ribbon-Modus (wie Sidebar-Modus) ---------- */
QFrame#subSidebar {{ background: {BG_PANEL}; border: 0; border-right: 1px solid {BORDER}; }}

/* ---------- Fenster-Buttons (nur Rahmenloser Modus) ---------- */
QPushButton#winBtn {{ background: transparent; color: #8a8a8a;
    border: none; border-radius: 0; font-size: 13px; padding: 0; }}
QPushButton#winBtn:hover {{ background: #2d2d2e; color: {TEXT}; }}
QPushButton#winBtn[close="true"]:hover {{ background: #c42b1c; color: white; }}

/* ---------- Fußleiste (nur Ribbon MIT Rahmen) ---------- */
QFrame#ribbonFooter {{ background: {BG_DARK}; border: none;
    border-top: 1px solid {BORDER}; }}
QFrame#sbFooter {{ background: {BG_DARK}; border: none; }}
"""

# ---------------------------------------------------------------------------
# Einheitlicher moderner Tabellenstil (kein Rueckschalter mehr).
# Moderne flache Zeilen, Mono-Zahlen,
# gedämpfte Kopfzeile, Hover-Highlight (Auswahl bleibt per Klick und
# Strg/Umschalt-Mehrfachauswahl – keine Checkboxen).
# ---------------------------------------------------------------------------
TABELLEN_QSS_MODERN = f"""
QTreeWidget, QTableWidget {{
    background: {BG_PANEL}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 2px; alternate-background-color: transparent;
    gridline-color: #2c2c2d; outline: none;
    selection-background-color: rgba(33,115,70,.16);
    selection-color: #ffffff; }}
QTreeWidget::item, QTableWidget::item {{
    border-bottom: 1px solid #2c2c2d; padding: 5px 6px; }}
QTreeWidget::item:hover, QTableWidget::item:hover {{ background: #28282a; }}
QTreeWidget::item:selected, QTableWidget::item:selected {{
    background: rgba(33,115,70,.16); color: #ffffff; }}
QHeaderView::section {{
    background: #232324; color: #8a8a8a; padding: 9px 12px;
    font-weight: 600; font-size: 11px; border: none;
    border-bottom: 1px solid {BORDER}; }}
QHeaderView::section:hover {{ color: {TEXT}; }}
"""


# Kategorie-Tabs über den Produktkacheln (Segmented-Look wie in der Wawi)
POS_KATEGORIEN_QSS = (
    "QTabBar#posKategorieLeiste { background: palette(base); border: 1px solid palette(mid);"
    " border-radius: 8px; }"
    "QTabBar#posKategorieLeiste::tab { background: transparent; color: palette(placeholder-text);"
    " padding: 7px 16px; margin: 3px; border-radius: 6px;"
    " font-weight: 600; border: none; }"
    "QTabBar#posKategorieLeiste::tab:selected { background: palette(link); color: palette(highlighted-text);"
    " font-weight: 600; border: none; }"
    "QTabBar#posKategorieLeiste::tab:hover:!selected { color: palette(text); border: none; }"
    # Scroll-Pfeile (viele Kategorien): bewusst flach OHNE Rahmen -
    # die globale QToolButton-Regel zeichnet sonst helle Kaestchen
    # in die Leiste.
    "QTabBar#posKategorieLeiste QToolButton { background: transparent; border: none;"
    " border-radius: 6px; margin: 2px; width: 20px; height: 20px; }"
    "QTabBar#posKategorieLeiste QToolButton:hover { background: palette(alternate-base); border: none; }"
    "QTabBar#posKategorieLeiste QToolButton:pressed { background: palette(highlight); border: none; }"
)


def build_app_qss(modern_tabellen=True):
    """Gesamt-QSS mit verbindlichem modernem Tabellenstil.

    Das bisherige Argument bleibt fuer alte Integrationen akzeptiert,
    schaltet den klassischen Tabellenstil aber nicht mehr ein.
    """
    from ui.qss_builder import dashboard_theme_qss
    basis = (APP_QSS + "\n" + TABELLEN_QSS_MODERN + dashboard_theme_qss()
             + "\n" + POS_KATEGORIEN_QSS)
    return (basis + "\n" + RIBBON_QSS + "\n" +
            'QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled '
            '{ color: #d9f5e4; font-weight: 600; }\n'
            'QToolButton#ribbonBtn[wwsAlwaysAvailable="true"]:enabled:hover '
            '{ color: #ffffff; background: #244333; }\n')


def build_server_qss():
    """Exact common default styling, without access to local profiles."""
    return build_app_qss()
