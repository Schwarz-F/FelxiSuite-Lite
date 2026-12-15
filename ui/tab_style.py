"""Einheitlicher Registerkartenstil, optisch wie die Ribbon-Tab-Leiste.

Keine hellen Kanten, Rahmen oder pillenförmigen Buttons. Der aktive Tab
bekommt eine passende Akzent-Unterstreichung; längere Titel werden gescrollt.
"""
RIBBON_TABS_QSS = """
QTabWidget { background: transparent; border: 0px; }
QTabWidget::pane { border: 0px; background: transparent; top: 0px; }
QTabBar { background: transparent; border: 0px; }
QTabBar::tab {
    background: transparent;
    color: #a1a1a1;
    border: 0px;
    border-bottom: 3px solid transparent;
    border-radius: 0px;
    padding: 9px 15px;
    margin: 0px 2px 0px 0px;
    min-height: 20px;
}
QTabBar::tab:selected {
    color: #ffffff;
    background: transparent;
    border: 0px;
    border-bottom: 3px solid #2fa66d;
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    color: #f1f1f1;
    background: #2d2d2e;
    border: 0px;
    border-bottom: 3px solid transparent;
}
QTabBar::tab:disabled { color: #777777; background: transparent; }
QTabBar QToolButton {
    border: 0px;
    border-radius: 0px;
    background: transparent;
    color: #a1a1a1;
    padding: 1px;
}
QTabBar QToolButton:hover { background: #303032; color: #ffffff; }
"""
# Der bisherige Importname wird auch von Sortware-Verwaltungsdialogen benutzt:
# Er muss deshalb weiterhin den GRÜNEN Standardstil liefern.
DOKUMENT_TABS_QSS = RIBBON_TABS_QSS

# Lila ist ausschließlich im eigentlichen Dokumenteneditor/-designer erlaubt.
# Nicht als pauschalen Ersatz für DOKUMENT_TABS_QSS verwenden.
DOCUMENT_EDITOR_TABS_QSS = RIBBON_TABS_QSS.replace("#2fa66d", "#a358c8")
