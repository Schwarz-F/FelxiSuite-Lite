"""Einheitlicher Registerkartenstil, optisch wie die Ribbon-Tab-Leiste.

Keine hellen Kanten, Rahmen oder pillenförmigen Buttons. Der aktive Tab
bekommt eine passende Akzent-Unterstreichung; längere Titel werden gescrollt.
"""
# Gemeinsame Navigationsmaße (logische Qt-Pixel, keine DPI-Hardcodes).
NAV_ABSTAND_INHALT = 0  # Der jeweilige Seitenrand folgt erst hinter dem Trennstrich.
NAV_RAND = 10
NAV_ZEILENABSTAND = 3
RIBBON_TAB_INNEN = 8
NATIV_TAB_ABSTAND_INHALT = 6

RIBBON_TABS_QSS = """
QTabWidget { background: transparent; border: 0px; }
QTabWidget::pane { border: 0px; background: transparent; top: 0px; }
QTabBar { background: transparent; border: 0px; }
QTabBar::tab {
    background: transparent;
    color: palette(placeholder-text);
    border: 0px;
    border-bottom: 3px solid transparent;
    border-radius: 0px;
    padding: 9px 15px;
    margin: 0px 2px TAB_INHALTSABSTANDpx 0px;
    min-height: 20px;
}
QTabBar::tab:selected {
    color: palette(text);
    background: transparent;
    border: 0px;
    border-bottom: 3px solid palette(link);
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    color: palette(text);
    background: palette(base);
    border: 0px;
    border-bottom: 3px solid transparent;
}
QTabBar::tab:disabled { color: palette(placeholder-text); background: transparent; }
QTabBar QToolButton {
    border: 0px;
    border-radius: 0px;
    background: transparent;
    color: palette(placeholder-text);
    padding: 1px;
}
QTabBar QToolButton:hover { background: palette(alternate-base); color: palette(text); }
""".replace("TAB_INHALTSABSTAND", str(NATIV_TAB_ABSTAND_INHALT))
# Der bisherige Importname wird auch von Sortware-Verwaltungsdialogen benutzt:
# Er muss deshalb weiterhin den GRÜNEN Standardstil liefern.
DOKUMENT_TABS_QSS = RIBBON_TABS_QSS

# Lila ist ausschließlich im eigentlichen Dokumenteneditor/-designer erlaubt.
# Nicht als pauschalen Ersatz für DOKUMENT_TABS_QSS verwenden.
DOCUMENT_EDITOR_TABS_QSS = RIBBON_TABS_QSS.replace("palette(link)", "#a358c8")
