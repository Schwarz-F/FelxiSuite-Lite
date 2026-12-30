"""App-Shell: Sidebar-Navigation + Topbar (neues UI-Design).

Ersetzt die frühere Top-Tab-Leiste (QTabWidget). SidebarShell bietet die
gebräuchliche QTabWidget-Schnittstelle (addTab, count, tabText, indexOf,
widget, currentIndex, currentWidget, setCurrentIndex, setTabVisible und
das Signal currentChanged), damit app.py (Rechte-Loop) und
settings.apply_mode() unverändert weiterarbeiten.

Design nach UI-Prototyp (beleg-rechnung-ui.html):
- dunkle Sidebar mit Brand, Gruppen-Labels (Verkauf/Betrieb/System),
  Nav-Items mit Icon und Aktiv-Zustand in Akzentgrün, Einklappen-Button
- Topbar mit Seitentitel/Untertitel, Firmen-Auswahl und Benutzer-Badge
"""
from ui.tab_shell_common import TabShellPagesMixin
from ui.benutzermenu import benutzermenu_einrichten
from collections import OrderedDict
from PySide6.QtCore import QByteArray, QSize, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea,
                               QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget, QMenu, QSizePolicy)

from ui.sizing import app_icon
from ui.avatar import initials as _initials, avatar_icon

DIM = "#8a8a8a"
ACTIVE_ICON = "#6fbf92"

# SVG-Pfadteile (wie im HTML-Prototyp), gestrichelt: stroke wird parametriert
ICONS = {
    "Dashboard": ('<path d="M3 13h8V3H3v10zM13 21h8V11h-8v10zM13 3v6h8V3h-8z'
                  'M3 21h8v-6H3v6z"/>'),
    "Aufträge": '<path d="M3 7h18M3 12h18M3 17h18"/>',
    "Kunden": ('<path d="M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2'
               'M9 11a4 4 0 100-8 4 4 0 000 8z'
               'M22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75"/>'),
    "Kasse": ('<path d="M3 6h18M3 6l1.5 12a2 2 0 002 2h11a2 2 0 002-2L21 6'
              'M8 10v4m4-4v4m4-4v4"/>'),
    "Kassenverwaltung": '<path d="M12 8v4l3 3M12 21a9 9 0 100-18 9 9 0 000 18z"/>',
    "Warenwirtschaft": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0'
                        'l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0'
                        'l7-4A2 2 0 0021 16z"/>'),
    "Reports": '<path d="M3 3v18h18M18 17V9M13 17V5M8 17v-3"/>',
    "Bondruck": ('<path d="M6 9V2h12v7M6 18H4a2 2 0 01-2-2v-5a2 2 0 012-2h16'
                 'a2 2 0 012 2v5a2 2 0 01-2 2h-2M6 14h12v8H6z"/>'),    "Personal": ('<path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2'
                  'M12 11a4 4 0 100-8 4 4 0 000 8z"/>'),
    "Dokumente & Vorlagen": ('<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12'
                             'a2 2 0 002-2V8z"/><path d="M14 2v6h6M16 13H8'
                             'M16 17H8M10 9H8"/>'),
    "Einstellungen": ('<circle cx="12" cy="12" r="3"/>'
                      '<path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11'
                      '-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00'
                      '-1 1.51V21a2 2 0 01-4 0v-.09a1.65 1.65 0 00-1-1.51'
                      ' 1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83'
                      'l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 010-4'
                      'h.09a1.65 1.65 0 001.51-1 1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 11'
                      '2.83-2.83l.06.06a1.65 1.65 0 001.82.33h0a1.65 1.65 0 001-1.51V3a2 2 0 014 0'
                      'v.09a1.65 1.65 0 001 1.51h0a1.65 1.65 0 001.82-.33l.06-.06a2 2 0 11'
                      '2.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82v0a1.65 1.65 0 001.51 1H21a2 2 0 010 4'
                      'h-.09a1.65 1.65 0 00-1.51 1z"/>'),
    "Administration": '<path d="M4 3h16v7H4zM4 14h16v7H4zM7 6.5h.01M7 17.5h.01M11 6.5h6M11 17.5h6"/>',
    "_default": '<path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/>',
}

SUBTITLES = {
    "Dashboard": "Ihr Überblick für heute",
    "Aufträge": "Alle Dokumente & Belege",
    "Kunden": "Kundenstamm verwalten",
    "Kasse": "Touch-Verkauf am Point of Sale",
    "Kassenverwaltung": "Abschluss, Sammelgruppen, Terminals",
    "Warenwirtschaft": "Artikel, Bestand & Lagerbuchungen",
    "Reports": "Kennzahlen und Auswertungen",
    "Bondruck": "Bon-Layout & Vorlagen",
    "Personal": "Mitarbeiter, Zeiterfassung, Lohn",
    "Dokumente & Vorlagen": "Dokumenttypen, Nummernkreise & Design",
    "Einstellungen": "Firma, Drucker, Benutzer & Rechte",
    "Administration": "Serverstatus, Statistiken und Einstellungen",
}

GROUPS = {
    "Dashboard": None,
    "Aufträge": None,
    "Kunden": "Verkauf",
    "Kasse": "Verkauf",
    "Kassenverwaltung": "Verkauf",
    "Warenwirtschaft": "Betrieb",
    "Reports": "Betrieb",
    "Bondruck": "Betrieb",
    "Personal": "Betrieb",
    "Dokumente & Vorlagen": "System",
    "Einstellungen": "System",
    "Administration": "System",
}

# Icons für Drill-Down-Unterseiten (Schlüssel = Untertitel)
SUB_ICONS = {
    # Einstellungen
    "Allgemein": ('<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10"'
                  ' x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/>'
                  '<line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21"'
                  ' x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/>'
                  '<line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8"'
                  ' x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>'),
    "Firma & Logo": ('<path d="M3 21h18M5 21V7l7-4 7 4v14M9 9h1m4 0h1m-6 4h1'
                     'm4 0h1m-6 4h1m4 0h1"/>'),
    "Bondrucker & Papier": ('<path d="M6 9V2h12v7M6 18H4a2 2 0 01-2-2v-5a2 2 0 '
                            '012-2h16a2 2 0 012 2v5a2 2 0 01-2 2h-2M6 14h12v8H6z"/>'),
    "Dokumenttypen": ('<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 00'
                      '2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>'),
    "Personalisierung": ('<path d="M17 3a2.83 2.83 0 114 4L7.5 20.5 2 22l1.5-5.5z"/>'),
    "Benutzer & Rechte": ('<path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2'
                          'M9 11a4 4 0 100-8 4 4 0 000 8zM23 21v-2a4 4 0 00-3-3.87'
                          'M16 3.13a4 4 0 010 7.75"/>'),
    # Kassenverwaltung
    "Kasse & Abschluss": ('<path d="M3 6h18M3 6l1.5 12a2 2 0 002 2h11a2 2 0 002-2'
                          'L21 6M8 10v4m4-4v4m4-4v4"/>'),
    "Sammelgruppen": ('<path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5'
                      'M2 12l10 5 10-5"/>'),
    "Kartenterminals": ('<rect x="2" y="5" width="20" height="14" rx="2"/>'
                        '<path d="M2 10h20M6 15h4"/>'),
    "Wechselgeld-Profile": ('<path d="M12 1v22M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 '
                            '0 010 7H6"/>'),
    "Kassenbuch & Exporte": ('<path d="M4 19.5A2.5 2.5 0 016.5 17H20M4 19.5A2.5 '
                             '2.5 0 006.5 22H20V2H6.5A2.5 2.5 0 004 4.5z"/>'),
    "Shortcuts": ('<path d="M18 3a3 3 0 00-3 3v12a3 3 0 003 3 3 3 0 003-3 3 3 0 '
                  '00-3-3H6a3 3 0 00-3 3 3 3 0 003 3 3 3 0 003-3V6a3 3 0 00-3-3 '
                  '3 3 0 00-3 3 3 3 0 003 3h12a3 3 0 003-3 3 3 0 00-3-3z"/>'),
    # Warenwirtschaft
    "Artikel": ('<path d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4'
                'm0-10L4 7m8 4v10M4 7v10l8 4"/>'),
    "Bestand": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
                'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 '
                '16z"/>'),
    "Wareneingang": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
                     'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 '
                     '16z"/><path d="M12 9v6m0 0l-3-3m3 3l3-3"/>'),
    "Warenausgang": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
                     'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 '
                     '16z"/><path d="M12 15V9m0 0l-3 3m3-3l3 3"/>'),
    "Lieferscheine": ('<rect x="1" y="3" width="15" height="13"/><path d="M16 '
                      '8h4l3 3v5h-7V8z"/><circle cx="5.5" cy="18.5" r="2.5"/>'
                      '<circle cx="18.5" cy="18.5" r="2.5"/>'),
    "WWS-Reports": '<path d="M3 3v18h18M18 17V9M13 17V5M8 17v-3"/>',
    "Lagerjournal": ('<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 00'
                      '2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>'),
    # Personal
    "Übersicht": ('<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3"'
                  ' width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>'
                  '<rect x="3" y="14" width="7" height="7"/>'),
    "Mitarbeiter": ('<path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2'
                    'M12 11a4 4 0 100-8 4 4 0 000 8z"/>'),
    "Zeiterfassung": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "Urlaub & Krankheit": ('<rect x="3" y="4" width="18" height="18" rx="2"/>'
                           '<line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2"'
                           ' x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>'),
    "Dienstplan": ('<path d="M16 4h2a2 2 0 012 2v14a2 2 0 01-2 2H6a2 2 0 01-2-2V6'
                   'a2 2 0 012-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/>'),
    "Lohnabrechnung": ('<rect x="1" y="4" width="22" height="16" rx="2"/>'
                       '<path d="M1 10h22"/>'),
    "Meldungen": ('<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 '
                  '15 22 11 13 2 9 22 2"/>'),
    "Einstellungen (Personal)": ('<circle cx="12" cy="12" r="3"/><path d="M19.4 '
                                 '15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 010 2.83 '
                                 '2 2 0 01-2.83 0l-.06-.06a1.65 1.65 0 00-1.82-.33 '
                                 '1.65 1.65 0 00-1 1.51V21a2 2 0 01-2 2 2 2 0 '
                                 '01-2-2v-.09A1.65 1.65 0 008.6 19.4a1.65 1.65 0 '
                                 '00-1.82.33l-.06.06a2 2 0 01-2.83 0 2 2 0 '
                                 '010-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 '
                                 '1.65 0 00-1.51-1H3a2 2 0 01-2-2 2 2 0 012-2h.09'
                                 'A1.65 1.65 0 004.6 8.6a1.65 1.65 0 00-.33-1.82l'
                                 '-.06-.06a2 2 0 010-2.83 2 2 0 012.83 0l.06.06a'
                                 '1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a'
                                 '2 2 0 012-2 2 2 0 012 2v.09a1.65 1.65 0 001 1.51 '
                                 '1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 0 2 '
                                 '2 0 010 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9a'
                                 '1.65 1.65 0 001.51 1H21a2 2 0 012 2 2 2 0 01-2 '
                                 '2h-.09a1.65 1.65 0 00-1.51 1z"/>'),
    # Dokumente & Vorlagen
    "Dokumenttypen": ('<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 00'
                      '2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>'),
    "Design & Vorlagen": ('<path d="M17 3a2.83 2.83 0 114 4L7.5 20.5 2 22'
                          'l1.5-5.5z"/>'),
    "E-Mail-Vorlagen": ('<rect x="2" y="4" width="20" height="16" rx="2"/>'
                        '<path d="M22 6l-10 7L2 6"/>'),
}

_SUB_ICON_FALLBACK = ('<rect x="3" y="3" width="18" height="18" rx="2"/>'
                      '<path d="M3 9h18M9 21V9"/>')


# ------------------------------------------------------------- Farbwelt Icons
# Akzentfarben für Linien-Icons: statt einfarbigem Grau bekommt jeder
# Befehl eine eigene, wiedererkennbare Farbe (mehrfarbiges Icon-Konzept,
# siehe Ribbon-Band). Namen wie in ICONS/RIBBON_GROUPS.
ICON_AKZENT = {
    "plus": "#22c55e", "minus": "#ef4444", "save": "#64748b",
    "trash": "#ef4444", "file_move": "#38bdf8", "folder": "#facc15", "print": "#94a3b8",
    "mail": "#f472b6", "euro": "#facc15", "lock": "#e0a35c",
    "undo": "#f59e0b", "check": "#22c55e", "clock": "#94a3b8",
    "swap": "#3b82f6", "box_in": "#34d399", "box_out": "#f87171",
    "tag": "#38bdf8", "cart": "#ef4444", "card": "#38bdf8",
    "split": "#38bdf8", "group": "#60a5fa", "list": "#60a5fa",
    "sort_newest": "#60a5fa", "sort_oldest": "#60a5fa", "paperclip": "#38bdf8",
    "history": "#22d3ee", "edit": "#f59e0b", "eye": "#94a3b8",
    "file_text": "#60a5fa", "x_circle": "#ef4444", "refresh": "#38bdf8",
    "clock_off": "#94a3b8", "sliders": "#94a3b8", "credit_card": "#38bdf8",
    "gift": "#f472b6", "crown": "#facc15", "search": "#94a3b8",
    "home": "#34d399", "star": "#facc15", "heart": "#ef4444",
    "bell": "#f59e0b", "download": "#34d399", "upload": "#3b82f6",
    "copy": "#3b82f6", "filter": "#38bdf8", "grid": "#60a5fa",
    "bild": "#34d399", "play": "#22c55e", "report": "#60a5fa",
    "truck": "#34d399", "user": "#60a5fa", "calendar": "#f59e0b",
    # Neue Ribbon-Icons (WWS-Erweiterung: Einkauf/Lager/Struktur/…)
    "price_tag": "#38bdf8", "inventur": "#f59e0b", "charge": "#ef4444",
    "uhr_hist": "#22d3ee", "building": "#3b82f6", "boxes": "#34d399",
    "chip": "#2dd4bf", "import_box": "#34d399", "export_box": "#3b82f6",
}

# Sidebar-Modul-Icons: eigene Akzentfarbe je Modul (Fallback DIM-Grau)
MODUL_AKZENT = {
    "Dashboard": "#3fb17a", "Aufträge": "#60a5fa", "Kunden": "#38bdf8",
    "Kasse": "#22c55e",
    "Kassenverwaltung": "#94a3b8", "Warenwirtschaft": "#34d399",
    "Reports": "#60a5fa", "Bondruck": "#f472b6", "Personal": "#60a5fa",
    "Dokumente & Vorlagen": "#facc15", "Einstellungen": "#94a3b8",
}

# Unterseiten-Icons: eigene Akzentfarbe je Unterseite (mehrfarbiges
# Konzept wie im Ribbon-Band; Fallback DIM-Grau).
SUB_AKZENT = {
    # Warenwirtschaft
    "Artikel": "#f59e0b",
    "Bestand": "#f59e0b", "Lagerorte": "#3b82f6",
    "Lieferanten": "#34d399", "WWS-Reports": "#60a5fa",
    "Lagerjournal": "#22d3ee",
    # Kassenverwaltung
    "Kasse & Abschluss": "#22c55e", "Sammelgruppen": "#38bdf8",
    "Kartenterminals": "#facc15", "Wechselgeld-Profile": "#f472b6",
    "Kassenbuch & Exporte": "#34d399", "Shortcuts": "#94a3b8",
    # Einstellungen
    "Allgemein": "#94a3b8", "Firma & Logo": "#facc15",
    "Bondrucker & Papier": "#f472b6", "Dokumenttypen": "#60a5fa",
    "Personalisierung": "#34d399", "Benutzer & Rechte": "#38bdf8",
    "Design": "#38bdf8", "Module & Rechte": "#60a5fa",
    # Personal
    "Mitarbeiter": "#60a5fa", "Zeiterfassung": "#22d3ee",
    "Urlaub": "#22c55e", "Dienstplan": "#f59e0b", "Lohn": "#facc15",
    "Meldewesen": "#f472b6",
}


def _sub_akzent(titel):
    """Akzentfarbe einer Unterseite (SUB_AKZENT exakt, sonst über
    Schlüsselwort, sonst DIM-Grau)."""
    if titel in SUB_AKZENT:
        return SUB_AKZENT[titel]
    low = str(titel).lower()
    for key, farbe in SUB_AKZENT.items():
        first = key.split()[0].lower()
        if first and (first in low or low in key.lower()):
            return farbe
    return DIM


def _sub_icon_path(title):
    """Icon-Pfad für eine Unterseite (exakt, sonst über Schlüsselwort)."""
    if title in SUB_ICONS:
        return SUB_ICONS[title]
    if title == "Einstellungen":   # Personal-Subseite, nicht das Hauptmodul
        return SUB_ICONS["Einstellungen (Personal)"]
    low = str(title).lower()
    for key, path in SUB_ICONS.items():
        first = key.split()[0].lower()
        if first in low or low in key.lower():
            return path
    return _SUB_ICON_FALLBACK


# ---------------------------------------------------------------- UI-State
# Zuletzt gewählte Unterseite je Modul (über Neustarts gemerkt). Die
# Settings-Zugriffe laufen lazy gegen Import-Zyklen; Fehler werden
# still geschluckt (rein kosmetischer Zustand).


def _ui_state():
    try:
        from settings import load_ui_state
        return load_ui_state()
    except Exception:
        return {}


def _save_ui_state(d):
    try:
        from settings import save_ui_state
        save_ui_state(d)
    except Exception:
        pass


def saved_subpage_for(modul_titel, untertitel_liste):
    """Gespeicherte Unterseite für ein Modul – nur, wenn sie noch
    existiert (umbenannte/entfernte Seiten ignorieren -> erste Seite)."""
    saved = _ui_state().get("unterseiten", {}).get(modul_titel)
    return saved if saved in untertitel_liste else None


def merke_unterseite(modul_titel, untertitel):
    """Unterseiten-Wahl eines Moduls persistieren."""
    d = _ui_state()
    unterseiten = d.setdefault("unterseiten", {})
    if unterseiten.get(modul_titel) == untertitel:
        return
    unterseiten[modul_titel] = untertitel
    _save_ui_state(d)


def _diagnose_connect_fehler(btn, slot, exc):
    """Warum hat PySide6 ``connect`` abgelehnt? Ursache + Empfänger-Zustand
    ausgeben, damit der Schuldige Callable eindeutig ist.

    PySide6 greift in ``isMethodDecorator``/``extractFunctionArgumentsFromSlot``
    auf ``im_func``/``im_self`` zu (Python-2-Attribute). Fehlen sie, wird der
    ``AttributeError`` als ``SystemError`` weitergereicht. Hier wird notiert,
    ob der Slot eine gebundene Methode ist und was am Empfänger-Objekt
    (``slot.__self__``) unter demselben Namen liegt."""
    import sys
    import traceback
    try:
        print("--- connect-Diagnose ---", file=sys.stderr)
        print(f"slot: {type(slot).__module__}.{type(slot).__qualname__} "
              f"{getattr(slot, '__name__', '?')}", file=sys.stderr)
        print(f"btn:  {type(btn).__module__}.{type(btn).__qualname__} "
              f"signal={getattr(btn, 'signal', '?')}", file=sys.stderr)
        if exc.__cause__ is not None:
            print("cause:", type(exc.__cause__).__name__,
                  exc.__cause__, file=sys.stderr)
            traceback.print_exception(
                type(exc.__cause__), exc.__cause__,
                exc.__cause__.__traceback__, file=sys.stderr)
        empf = getattr(slot, "__self__", None)
        name = getattr(slot, "__name__", None)
        if empf is not None and name:
            vorhanden = getattr(empf, name, None)
            print(f"empfänger: {type(empf).__module__}."
                  f"{type(empf).__qualname__}", file=sys.stderr)
            print(f"empfänger.{name}: {type(vorhanden).__module__}."
                  f"{type(vorhanden).__qualname__} "
                  f"(in __dict__: {name in getattr(empf, '__dict__', {})})",
                  file=sys.stderr)
        print("---", file=sys.stderr)
    except Exception:                              # noqa: BLE001
        pass


def klick_verbinden(btn, slot):
    """Button-Klick an einen Slot hängen - auch wenn PySide6 ihn nicht mag.

    PySide6/shiboken inspiziert beim ``connect`` die Signatur des
    Callables und greift dabei auf Alt-Attribute aus Python 2 zu
    (``im_func``). Bei manchen Aufruf-Objekten wirft das einen
    ``AttributeError``, der als ``SystemError`` aus ``connect`` nach
    oben kommt und den START der gesamten Anwendung beendet
    (``AttributeError: 'function' object has no attribute 'im_func'``).

    Ein Band-/Seiten-Button darf den Start nicht killen: Deshalb der
    direkte Versuch und im Zweifel ein Wrapper-Lambda, das PySide6
    problemlos versteht. Liefert True, wenn der Klick nutzbar ist."""
    if slot is None:
        return False
    try:
        btn.clicked.connect(slot)
        return True
    except Exception as exc:                       # noqa: BLE001
        _diagnose_connect_fehler(btn, slot, exc)
        print(f"Slot {slot!r} direkt nicht verbindbar "
              f"({type(exc).__name__}: {exc}) - nutze Wrapper.")
    try:
        # Signal 'clicked(bool)' - das Argument wird verschluckt, damit
        # auch nullstellige Slots (die Mehrheit) sauber passen.
        btn.clicked.connect(lambda _=False, _s=slot: _s())
        return True
    except Exception as exc:                       # noqa: BLE001
        btn.setEnabled(False)
        print(f"Slot {slot!r} auch über Wrapper nicht verbindbar "
              f"({type(exc).__name__}: {exc}) - Button deaktiviert.")
        return False


# Unveränderliche Icon-Vorlagen müssen nicht für jeden Ribbon-Button neu
# gerendert werden. Der Cache hängt bewusst an der QGuiApplication: Ein
# QPixmap darf NICHT über das Lebensende der Qt-App hinaus verwendet werden.
# Ein begrenzter LRU vermeidet dauerhaft wachsenden Speicher bei frei
# konfigurierbaren Icon-Farben/Größen im Ribbon-Designer.
_SVG_CACHE_LIMIT = 256


def svg_icon(path_inner, color=DIM, size=16):
    """Linien-Icon (SVG, 24er-Raster) als QIcon rendern (2x für HiDPI).

    Wiederholte (Pfad, Farbe, Größe)-Kombinationen werden nur einmal
    gerendert. Ein QIcon-Kopierkonstruktor schützt die Cache-Vorlage vor
    späteren Änderungen am zurückgegebenen Icon (Qt implicit sharing).
    """
    application = QGuiApplication.instance()
    cache = getattr(application, '_sortware_svg_icons', None) if application else None
    if application is not None and cache is None:
        cache = OrderedDict()
        application._sortware_svg_icons = cache
    key = (path_inner, color, size)
    if cache is not None and key in cache:
        cache.move_to_end(key)
        return QIcon(cache[key])

    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="2" '
           'stroke-linecap="round" stroke-linejoin="round">'
           f'{path_inner}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    renderer.render(painter)
    painter.end()
    pm.setDevicePixelRatio(2.0)
    icon = QIcon(pm)
    if cache is not None:
        cache[key] = icon
        if len(cache) > _SVG_CACHE_LIMIT:
            cache.popitem(last=False)
    return QIcon(icon)


class SidebarShell(TabShellPagesMixin, QWidget):
    """Sidebar + Topbar als Ersatz für QTabWidget (kompatible API)."""

    currentChanged = Signal(int)
    subpage_changed = Signal(str,str)
    band_visible_changed = Signal(bool)
    company_changed = Signal(str)
    logout_requested = Signal()
    sperren_requested = Signal()
    global_search = Signal(str)

    def __init__(self, parent=None, *, persist_presentation=True):
        super().__init__(parent)
        self._persist_presentation=bool(persist_presentation)
        self._scoped_config={};self._scoped_actions={}
        self._scoped_owner=None;self._band_sichtbar=False
        self._pages = []           # [{widget, title, btn, visible, sub?, orig?}]
        self._current = -1
        self._current_sub = None   # aktive Seite mit Unterseiten
        self._collapsed = False
        self._group_labels = {}    # Gruppe -> QLabel
        self._group_visible = {}   # Gruppe -> bool

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        from ui.tab_style import NAV_ABSTAND_INHALT, NAV_RAND, NAV_ZEILENABSTAND
        root.setSpacing(NAV_ABSTAND_INHALT)

        # ---------------- Sidebar ----------------
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(236)
        root.addWidget(self.sidebar)

        sv = QVBoxLayout(self.sidebar)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(0)

        brand = QFrame()
        brand.setObjectName("brand")
        bh = QHBoxLayout(brand)
        bh.setContentsMargins(14, 12, 14, 12)
        bh.setSpacing(10)
        self.brand_mark = QLabel()
        self.brand_mark.setObjectName("brandMark")
        self.brand_mark.setFixedSize(26, 26)
        self.brand_mark.setAlignment(Qt.AlignCenter)
        _pm = app_icon().pixmap(26, 26)
        if not _pm.isNull():
            self.brand_mark.setPixmap(_pm)
            # grünen Platzhalter-Hintergrund abschalten, Logo spricht für sich
            self.brand_mark.setStyleSheet("background: transparent;")
        else:
            self.brand_mark.setText("F")
        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        self.brand_name = QLabel("FelxiSuite Lite")
        self.brand_name.setObjectName("brandName")
        from ui.fenster_titelaktionen import marke_verbinden
        marke_verbinden(self.brand_mark, self.brand_name)
        self.brand_sub = QLabel("")
        self.brand_sub.setObjectName("brandSub")
        brand_col.addWidget(self.brand_name)
        brand_col.addWidget(self.brand_sub)
        bh.addWidget(self.brand_mark)
        bh.addLayout(brand_col, 1)
        sv.addWidget(brand)

        # ---------------- Zurück-Eintrag (Menüpunkt, ganz oben) -------------
        # Kein eigener Kopf mit Button mehr: 'Zurück' ist ein normaler
        # Eintrag der Unterseiten-Liste und wird in _enter_sub_mode an
        # erster Stelle eingesetzt.
        self.btn_back_item = QPushButton(" Zurück")
        self.btn_back_item.setObjectName("navItem")
        self.btn_back_item.setProperty("back", True)
        self.btn_back_item.setIcon(svg_icon('<path d="M15 18l-6-6 6-6"/>'))
        self.btn_back_item.setIconSize(QSize(16, 16))
        self.btn_back_item.setCursor(Qt.PointingHandCursor)
        self.btn_back_item.clicked.connect(self._exit_sub_mode)
        self.btn_back = self.btn_back_item   # Alias für Bestandscode

        scroll = QScrollArea()
        scroll.setObjectName("navScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_host = QWidget()
        nav_host.setObjectName("navHost")
        self.nav_lay = QVBoxLayout(nav_host)
        self.nav_lay.setContentsMargins(*([NAV_RAND] * 4))
        self.nav_lay.setSpacing(NAV_ZEILENABSTAND)
        self.nav_lay.addStretch(1)
        sub_host = QWidget()
        sub_host.setObjectName("subNavHost")
        self.sub_lay = QVBoxLayout(sub_host)
        self.sub_lay.setContentsMargins(*([NAV_RAND] * 4))
        self.sub_lay.setSpacing(NAV_ZEILENABSTAND)
        self.sub_lay.addStretch(1)
        self.nav_switch = QStackedWidget()
        self.nav_switch.setMinimumWidth(0)
        self.nav_switch.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.nav_switch.addWidget(nav_host)     # 0 = Hauptnavigation
        self.nav_switch.addWidget(sub_host)     # 1 = Unterseiten-Nav
        scroll.setWidget(self.nav_switch)
        sv.addWidget(scroll, 1)

        footer = QFrame()
        footer.setObjectName("sbFooter")
        fh = QHBoxLayout(footer)
        fh.setContentsMargins(14, 4, 14, 4)
        # TSE-Hinweis + Kassen-Status stehen jetzt in der Statusleiste
        # des Hauptfensters (Zeile mit 'Ansicht: …', s. app.py) – hier
        # bleibt nur der Einklappen-Knopf.
        fh.addStretch()
        self.btn_collapse = QPushButton(" Einklappen")
        self.btn_collapse.setObjectName("collapseBtn")
        self.btn_collapse.setIcon(svg_icon('<path d="M15 18l-6-6 6-6"/>'))
        self.btn_collapse.setIconSize(QSize(15, 15))
        self.btn_collapse.setCursor(Qt.PointingHandCursor)
        self.btn_collapse.clicked.connect(self.toggle_sidebar)
        fh.addWidget(self.btn_collapse)
        fh.addStretch()
        sv.addWidget(footer)

        # ---------------- Rechte Spalte ----------------
        main = QWidget()
        main.setObjectName("mainCol")
        mv = QVBoxLayout(main)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)

        self.topbar = QFrame()
        self.topbar.setObjectName("topbar")
        self.topbar.setFixedHeight(56)
        th = QHBoxLayout(self.topbar)
        th.setContentsMargins(12, 4, 12, 4)
        th.setSpacing(8)
        self.btn_navigation = QToolButton()
        self.btn_navigation.setText('Menü')
        self.btn_navigation.setIcon(svg_icon('<path d="M3 6h18M3 12h18M3 18h18"/>', '#dddddd', 18))
        self.btn_navigation.setIconSize(QSize(18, 18))
        self.btn_navigation.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.btn_navigation.setFixedSize(32, 32)
        self.btn_navigation.setStyleSheet('QToolButton{padding:4px;} QToolButton::menu-indicator{image:none;width:0;}')
        self.btn_navigation.setAccessibleName('Menü')
        self.btn_navigation.setToolTip("Module und Unterseiten öffnen")
        self.btn_navigation.setPopupMode(QToolButton.InstantPopup)
        self.navigation_menu = QMenu(self.btn_navigation)
        self.navigation_menu.aboutToShow.connect(self._fill_navigation_menu)
        self.btn_navigation.setMenu(self.navigation_menu)
        self.btn_navigation.setParent(self.topbar)
        self.btn_navigation.hide()
        self.btn_actions = QToolButton()
        self.btn_actions.setText("Aktionen")
        self.btn_actions.setToolTip("Alle Aktionen der aktuellen Seite")
        self.btn_actions.setPopupMode(QToolButton.InstantPopup)
        self.actions_menu = QMenu(self.btn_actions)
        self.actions_menu.aboutToShow.connect(self._fill_actions_menu)
        self.btn_actions.setMenu(self.actions_menu)
        # Kept as a compatibility reference; commands live in the slim ribbon.
        self.btn_actions.hide()
        tcol = QVBoxLayout()
        tcol.setSpacing(0)
        self.lbl_title = QLabel("")
        self.lbl_title.setObjectName("crumbTitle")
        self.lbl_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_sub = QLabel("")
        self.lbl_sub.setObjectName("crumbSub")
        tcol.addWidget(self.lbl_title)
        tcol.addWidget(self.lbl_sub)
        th.addLayout(tcol)
        # Kassen-Badge ist in der Fußleiste verankert (s. Footer oben).
        th.addStretch()

        # ---- Globale Suchleiste (neben dem Modulnamen) ----
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("globalSearch")
        self.search_edit.setPlaceholderText(
            "Globale Suche (Belege, Kunden, Artikel) – EINGABE")
        self.search_edit.setFixedWidth(300)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip(
            "Sucht in Belegen, Kunden und Artikelstamm. "
            "Mit EINGABE starten.")
        self.search_edit.returnPressed.connect(
            lambda: self.global_search.emit(
                self.search_edit.text().strip()))
        th.addWidget(self.search_edit)

        self.company_pick = QComboBox()
        self.company_pick.setObjectName("companyPick")
        self.company_pick.setMaxVisibleItems(12)
        self.company_pick.setMinimumWidth(80)
        self.company_pick.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.company_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.company_pick.setMinimumContentsLength(6)
        self.company_pick.currentTextChanged.connect(self.company_pick.setToolTip)
        self.company_pick.currentTextChanged.connect(self.company_changed)
        th.addWidget(self.company_pick)

        # ---- Benutzer-Chip: Name groß, Quelle klein darunter;
        #      Dropdown mit Profil-/Passwort-Funktionen + Abmelden ----
        self.user_btn = QFrame()
        self.user_btn.setObjectName("userBtn")
        self.user_btn.setCursor(Qt.PointingHandCursor)
        self.user_btn.setToolTip("Benutzermenü")
        uh = QHBoxLayout(self.user_btn)
        uh.setContentsMargins(10, 4, 12, 4)
        uh.setSpacing(9)
        self.user_avatar = QLabel()
        self.user_avatar.setFixedSize(34, 34)
        self.user_avatar.setAlignment(Qt.AlignCenter)
        uh.addWidget(self.user_avatar)
        ucol = QVBoxLayout()
        ucol.setSpacing(0)
        self.user_name_lbl = QLabel("")
        _uf = QFont(); _uf.setPointSize(10); _uf.setBold(True)
        self.user_name_lbl.setFont(_uf)
        self.user_role_lbl = QLabel("")
        _ur = QFont(); _ur.setPointSize(8)
        self.user_role_lbl.setFont(_ur)
        self.user_role_lbl.setStyleSheet("color: #8a8a8a;")
        ucol.addWidget(self.user_name_lbl)
        ucol.addWidget(self.user_role_lbl)
        uh.addLayout(ucol)
        benutzermenu_einrichten(self)
        self.b_sperren = QPushButton("Sperren")
        self.b_sperren.setObjectName("lockApplication")
        self.b_sperren.setIcon(svg_icon('<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>', "#ffffff", 18))
        self.b_sperren.setIconSize(QSize(18, 18))
        self.b_sperren.setToolTip("Anwendung sperren (Touch-PIN)")
        self.b_sperren.setAccessibleName("Anwendung sperren")
        self.b_sperren.setMinimumHeight(32)
        self.b_sperren.clicked.connect(lambda _checked=False: self.sperren_requested.emit())
        from ui.ticket_bell import GLOCKE_SVG, TicketGlocke
        self.ticket_bell = TicketGlocke(svg_icon(GLOCKE_SVG, "#ffffff", 18), self.topbar)
        th.addWidget(self.ticket_bell)
        th.addWidget(self.b_sperren)
        th.addWidget(self.user_btn)
        # DWM zeichnet bei AeroUI die drei nativen Windows-Schaltflächen
        # rechts oben. Kein QWidget darf deren Hit-Test-Fläche überdecken.
        self.native_caption_spacer = QWidget()
        self.native_caption_spacer.setFixedWidth(0)
        self.native_caption_spacer.hide()
        th.addWidget(self.native_caption_spacer)
        self.btn_file = QPushButton("Datei")
        self.btn_file.setObjectName("FileTab")
        self.btn_file.setProperty("class", "secondary")
        self.menu_file = QMenu(self.btn_file)
        from ui.ticket_bell import ticket_menu_einrichten
        self.menu_tickets = ticket_menu_einrichten(self.menu_file, self.ticket_bell)
        self.act_support_ticket=self.ticket_bell.act_support_ticket
        if not self._persist_presentation:
            self.act_einstellungen=self.menu_file.addAction("Einstellungen öffnen",self._open_scoped_settings)
            self.act_glas_arbeitsflaeche=self.menu_file.addAction("Bildschirmfüllend mit Glas\tF11",self._scoped_fullscreen)
            self.act_glas_arbeitsflaeche.setVisible(False)
            self.menu_file.aboutToShow.connect(self._scoped_glass_menu)
            self.menu_file.addSeparator()
            self.menu_file.addAction("Anwendung sperren",self.sperren_requested.emit)
            self.menu_file.addAction("Abmelden",self.logout_requested.emit)
        self.btn_file.setMenu(self.menu_file)
        th.insertWidget(0, self.btn_file)
        mv.addWidget(self.topbar)
        from ui.compact_commands import CompactCommandRibbon
        self.command_ribbon = CompactCommandRibbon(self)
        mv.addWidget(self.command_ribbon)
        self._commands_timer = QTimer(self)
        self._commands_timer.setSingleShot(True)
        self._commands_timer.timeout.connect(self._refresh_commands)
        self._command_state = None

        self.stack = QStackedWidget()
        arbeitsbereich = QWidget()
        arbeitslayout = QHBoxLayout(arbeitsbereich)
        arbeitslayout.setContentsMargins(0, 0, 0, 0)
        arbeitslayout.setSpacing(6)
        arbeitslayout.addWidget(self.stack, 1)
        arbeitslayout.addWidget(self.ticket_bell.antwortbereich)
        mv.addWidget(arbeitsbereich, 1)
        root.addWidget(main, 1)
        self._fit_topbar()

    # ------------------------------------------------ QTabWidget-kompatibel
    def addTab(self, widget, label):
        title = str(label).replace("&&", "&")
        idx = len(self._pages)
        btn = QPushButton(" " + title.replace("&", "&&"))
        btn.setObjectName("navItem")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setIcon(svg_icon(ICONS.get(title, ICONS["_default"]),
                             MODUL_AKZENT.get(title, DIM)))
        btn.setIconSize(QSize(16, 16))
        if self._collapsed:
            btn.setText('')
            btn.setToolTip(title)
        if self._persist_presentation:
            btn.clicked.connect(lambda _=False, i=idx: self._select_nav(i))
        else:
            btn.clicked.connect(lambda _=False,button=btn:self._select_nav(next((i for i,p in enumerate(self._pages) if p['btn'] is button),-1)))
        self._insert_nav_item(title, btn)
        self.stack.addWidget(widget)
        self._pages.append({"widget": widget, "title": title, "label": title,
                            "btn": btn, "visible": True})
        # QTabWidget-Verhalten: die erste Seite ist sofort aktiv. Ohne
        # Initialisierung blieb _current=-1 und Tabwechsel-Warnungen
        # konnten beim ersten Wechsel nicht greifen.
        if idx == 0:
            self.setCurrentIndex(0)
        return idx

    def _insert_nav_item(self, title, btn):
        group = GROUPS.get(title, "Weitere")
        if group and group not in self._group_labels:
            lbl = QLabel(group)
            lbl.setObjectName("groupLabel")
            self._group_labels[group] = lbl
            self._group_visible.setdefault(group, True)
            self._nav_insert(lbl)
            lbl.setVisible(not self._collapsed)
        self._nav_insert(btn)

    def _nav_insert(self, w):
        """Vor dem abschließenden Stretch einfügen."""
        self.nav_lay.insertWidget(max(0, self.nav_lay.count() - 1), w)




    def setTabLabel(self, i, text):
        """Seite unter neuem Namen zeigen. Der Schlüssel (``title``)
        bleibt unangetastet, damit nichts an Funktionalität verliert.
        True, wenn geändert."""
        if not (0 <= i < len(self._pages)):
            return False
        neu = str(text).replace("&&", "&").strip()
        if not neu:
            return False
        p = self._pages[i]
        p["label"] = neu
        p["btn"].setText(" " + neu.replace("&", "&&"))
        if i == self._current:
            self.lbl_title.setText(neu)
        return True







    def _select_nav(self, i):
        """Nav-Klick. Wird die bereits aktive Seite mit Unterseiten erneut
        angeklickt (z. B. nach 'Zurück'), öffnet sich das Untermenü
        wieder, statt keine Reaktion zu zeigen."""
        if i == self._current:
            p = self._pages[i] if 0 <= i < len(self._pages) else None
            if p and p.get("sub"):
                self._enter_sub_mode(p)
            return
        self.setCurrentIndex(i)

    def _apply_current(self, i):
        self._current = i
        page = self._pages[i]
        self.stack.setCurrentIndex(i)
        self.lbl_title.setText(page.get("label") or page["title"])
        self.lbl_sub.setText(SUBTITLES.get(page["title"], ""))
        for j, p in enumerate(self._pages):
            active = (j == i)
            btn = p["btn"]
            if btn.property("active") != active:
                btn.setProperty("active", active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
            btn.setIcon(svg_icon(ICONS.get(p["title"], ICONS["_default"]),
                                 MODUL_AKZENT.get(p["title"], ACTIVE_ICON)))
        if page.get("sub"):
            self._enter_sub_mode(page)
        else:
            self._exit_sub_mode()
        self.currentChanged.emit(i)
        self.zustand_aktualisieren()

    def unterseite_oeffnen(self, modul_titel, sub_titel):
        """Unterseite eines Moduls direkt anspringen (z. B. aus den
        Personal-Kacheln: 'Personal' + 'Zeiterfassung'). Wirkt im
        Sidebar-Modus (Stack der Unterseiten) — im Ribbon-Modus bleibt
        die Wahl beim Modul-QTabWidget selbst. True, wenn gefunden."""
        i = next((k for k, p in enumerate(self._pages)
                  if p["title"] == modul_titel), -1)
        if i < 0:
            return False
        p = self._pages[i]
        if not p.get("sub") or (not self._persist_presentation and not p.get("visible",True)):
            return False
        item = next((it for it in p["sub"]["items"]
                     if it["title"] == sub_titel), None)
        if item is None or ((p.get("title") == "Personal" or not self._persist_presentation)
                            and not item.get("allowed", True)):
            return False
        guard=getattr(self,'before_subpage_target',None)
        if not self._persist_presentation and callable(guard) and not guard(sub_titel):return False
        if self._current != i:
            if self.setCurrentIndex(i) is False:
                return False
        else:
            self._enter_sub_mode(p)
        result=self._show_subpage(p,item["widget"],item["title"])
        return result is not False

    def setTabVisible(self, i, visible):
        if not (0 <= i < len(self._pages)):
            return
        p = self._pages[i]
        p["visible"] = bool(visible)
        p["btn"].setVisible(bool(visible))
        if not self._persist_presentation:self._scoped_group_visibility()

    def _scoped_group_visibility(self):
        for group,label in self._group_labels.items():
            visible=any(p.get('visible',True) and GROUPS.get(p['title'],'Weitere')==group for p in self._pages)
            self._group_visible[group]=visible;label.setVisible(visible and not self._collapsed)

    def _apply_tab_order(self,order):
        """Stable original sidebar order; button references remain valid."""
        if not order:return
        active=self._pages[self._current] if 0<=self._current<len(self._pages) else None
        rank={title:i for i,title in enumerate(order)}
        ordered=sorted(self._pages,key=lambda page:rank.get(page['title'],len(rank)))
        if all(a is b for a,b in zip(self._pages,ordered)):
            self._scoped_group_visibility();return
        self._pages=ordered
        for label in self._group_labels.values():
            self.nav_lay.removeWidget(label);label.hide();label.deleteLater()
        self._group_labels.clear();self._group_visible.clear()
        for i,page in enumerate(self._pages):
            self.nav_lay.removeWidget(page['btn']);self.stack.removeWidget(page['widget']);self.stack.insertWidget(i,page['widget'])
        for page in self._pages:
            self._insert_nav_item(page['title'],page['btn']);page['btn'].setVisible(page.get('visible',True))
        if active is not None:self._current=self._pages.index(active);self.stack.setCurrentIndex(self._current)
        self._scoped_group_visibility()

    def move_tab(self, von, nach):
        """Tab (Seite + Nav-Button) an eine neue Position verschieben.
        Aktive Seite bleibt erhalten; Rückgabe ist der neue Index.
        Die Navigation wird inkl. Gruppen-Labels neu aufgebaut."""
        if not (0 <= von < len(self._pages)):
            return None
        nach = max(0, min(nach, len(self._pages) - 1))
        if von == nach:
            return von
        p = self._pages.pop(von)
        self._pages.insert(nach, p)
        # Navigation neu aufbauen: Labels + Buttons raus, dann in
        # Seiten-Reihenfolge wieder einfügen (_insert_nav_item setzt
        # je Gruppen-Label vor den ersten Eintrag seiner Gruppe)
        lay = self.nav_lay
        for lbl in list(self._group_labels.values()):
            lay.removeWidget(lbl)
        self._group_labels.clear()
        for q in self._pages:
            lay.removeWidget(q["btn"])
        for q in self._pages:
            self._insert_nav_item(q["title"], q["btn"])
        return nach
        group = GROUPS.get(p["title"], "Weitere")
        if group:
            any_visible = any(q["visible"]
                              and GROUPS.get(q["title"], "Weitere") == group
                              for q in self._pages)
            self._group_visible[group] = any_visible
            if not self._collapsed:
                self._group_labels[group].setVisible(any_visible)
        if not visible and self._current == i:
            for j, q in enumerate(self._pages):
                if q["visible"]:
                    self.setCurrentIndex(j)
                    break

    # ------------------------------------------------ Unterseiten (Drill-Down)
    def _style_back_item(self):
        """Zurück-Eintrag an den Einklapp-Zustand anpassen.

        Ausgeklappt: Pfeil-Icon + Text. Eingeklappt: nur der Text 'Zurück'
        (kompakter Padding), damit er in der schmalen Leiste sichtbar
        bleibt – kein abgeschnittener Text.
        """
        if self._collapsed:
            self.btn_back_item.setText("Zurück")
            self.btn_back_item.setIcon(QIcon())
            self.btn_back_item.setStyleSheet(
                "padding: 7px 4px; font-size: 11px; text-align: center;")
            self.btn_back_item.setToolTip("Zurück")
        else:
            self.btn_back_item.setText(" Zurück")
            self.btn_back_item.setIcon(
                svg_icon('<path d="M15 18l-6-6 6-6"/>'))
            self.btn_back_item.setStyleSheet("")
            self.btn_back_item.setToolTip("")

    def defineSubPages(self, i, pages, start=None):
        """Seite i bekommt Unterseiten: [(widget, titel), ...].

        start=None (Standard) stellt die zuletzt gewählte Unterseite
        wieder her (UI-State, überlebt Neustarts); ein expliziter
        start-Index (z. B. beim Live-Shell-Wechsel) hat Vorrang.

        Beim Anklicken der Seite wechselt die Sidebar in den Untermodus
        (Zurück-Button + Unterseiten-Liste); der Inhalt rechts zeigt ein
        eigenes StackedWidget mit den Unterseiten. Das ursprüngliche
        Seiten-Widget (z. B. der SettingsTab-Container) bleibt als
        Controller erhalten, wird aber nicht mehr angezeigt.
        """
        if not (0 <= i < len(self._pages)) or not pages:
            return
        p = self._pages[i]
        container = QWidget()
        v = QVBoxLayout(container)
        v.setContentsMargins(0, 0, 0, 0)
        stack = QStackedWidget()
        v.addWidget(stack)
        items = []
        titel_liste = []
        for w, t in pages:
            t = str(t).replace("&&", "&")
            titel_liste.append(t)
            stack.addWidget(w)
            # OHNE ElTERN wäre der Button ein eigenes Fenster (QWidget
            # ohne Eltern = Top-Level). Er hängt deshalb sofort an der
            # Unterseiten-Nav und startet versteckt; _enter_sub_mode
            # ordnet ihn ins Layout ein und zeigt ihn.
            btn = QPushButton(" " + t.replace("&", "&&"), self.sub_lay.parentWidget())
            btn.hide()
            btn.setObjectName("navItem")
            btn.setCursor(Qt.PointingHandCursor)
            icon_path = _sub_icon_path(t)
            btn.setIcon(svg_icon(icon_path, _sub_akzent(t)
                                if _sub_akzent(t) != DIM else ACTIVE_ICON))
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(
                lambda _=False, sp=p, ww=w, tt=t: self._show_subpage(sp, ww, tt))
            items.append({"title": t, "widget": w, "btn": btn,
                          "icon": icon_path})
        if start is None and not self._persist_presentation:start=0
        if start is None:
            saved = saved_subpage_for(p["title"], titel_liste)
            start = titel_liste.index(saved) if saved else 0
        old = p["widget"]
        self.stack.removeWidget(old)      # alter Container bleibt als
        self.stack.insertWidget(i, container)   # Controller erhalten (p["orig"])
        # WICHTIG: Der entlassene Controller MUSS aus dem Shell-Stack
        # geloest werden (setParent(None)) - sonst bleibt er unsicht-
        # bares Kind des Stacks und stirbt beim späteren deleteLater()
        # der Shell (Wechsel auf das Menüband) mitsamt allen Kind-
        # Widgets (Modul-Inhalt). Folge: Alle Ribbon-Aktionen des
        # Moduls wären tote Slots ("Internal C++ object already
        # deleted") und die Band-Buttons reagieren nicht mehr.
        old.setParent(None)
        p["orig"] = old
        p["widget"] = container
        p["sub"] = {"stack": stack, "items": items,
                    "current": max(0, min(start, len(items) - 1))}
        if self._current == i:
            self._enter_sub_mode(p)

    def _show_subpage(self, p, widget, title):
        if p.get("title") == "Personal" or not self._persist_presentation:
            erlaubte = next((it.get("allowed", True) for it in p["sub"]["items"]
                             if it["widget"] is widget), True)
            if not erlaubte or (not self._persist_presentation and not p.get('visible',True)):
                return False
        stack = p["sub"]["stack"]
        previous = stack.currentWidget()
        before = getattr(self, "before_subpage_change", None)
        if (p.get("title") == "Einstellungen" and previous is not None and previous is not widget
                and before is not None and not before(previous)):
            return False
        target_guard=getattr(self,'before_subpage_target',None)
        if not self._persist_presentation and previous is not widget and callable(target_guard) and not target_guard(title):return False
        stack.setCurrentWidget(widget)
        p["sub"]["current"] = next((k for k, it in
                                    enumerate(p["sub"]["items"])
                                    if it["widget"] is widget), 0)
        for it in p["sub"]["items"]:
            active = it["widget"] is widget
            btn = it["btn"]
            btn.setIcon(svg_icon(it["icon"],
                                 _sub_akzent(it["title"]) if _sub_akzent(it["title"]) != DIM
                                 else ACTIVE_ICON))
            if btn.property("active") != active:
                btn.setProperty("active", active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self.lbl_sub.setText(title)
        if self._persist_presentation:merke_unterseite(p["title"],title)
        else:self.subpage_changed.emit(p["title"],title)
        self.zustand_aktualisieren()
        # Beim Unterseitenwechsel nur die nun sichtbare Personalseite laden.
        # Der Controller darf in der Sidebar vom Modul-Stack entkoppelt sein.
        if p.get("title") == "Personal":
            controller = p.get("orig")
            auffrischen = getattr(controller, "refresh_sichtbar", None)
            if callable(auffrischen):
                auffrischen(title)

    def set_subpage_availability(self,module,allowed_titles):
        page=next((p for p in self._pages if p['title']==module),None)
        if not page or not page.get('sub'):return
        sub=page['sub']
        for item in sub['items']:
            item['allowed']=item['title'] in allowed_titles
            item['btn'].setVisible(item['allowed'] and self._current_sub is page)
            item['widget'].setEnabled(item['allowed'])
        if not sub['items'][sub['current']].get('allowed',True):
            target=next((i for i,it in enumerate(sub['items']) if it['allowed']),None)
            if target is not None:
                sub['current']=target
                if self._current_sub is page:
                    item=sub['items'][target];self._show_subpage(page,item['widget'],item['title'])
                else:sub['stack'].setCurrentWidget(sub['items'][target]['widget'])

    def personal_navigationsmodus_aktualisieren(self):
        """Synchronisiert Personal-Unterseiten mit der Sessionberechtigung.

        Nicht erlaubte Verwaltungsseiten bleiben auch nach Shell-Wechsel
        unzugänglich. Nur die Personal-Navigation wird gefiltert; andere
        Module und die Kassen-/TSE-Anzeigen bleiben unbeeinflusst.
        """
        p = next((page for page in self._pages if page.get("title") == "Personal"), None)
        if not p or not p.get("sub"):
            return
        controller = p.get("orig")
        erlaubt = getattr(controller, "erlaubte_unterseite", None)
        if not callable(erlaubt):
            return
        sichtbare = []
        for it in p["sub"]["items"]:
            it["allowed"] = bool(erlaubt(it["title"]))
            it["btn"].setVisible(it["allowed"] and self._current_sub is p)
            if it["allowed"]:
                sichtbare.append(it)
        if not sichtbare:
            return
        aktiv = p["sub"]["items"][p["sub"]["current"]]
        if not aktiv.get("allowed", True) and self._current_sub is p:
            ziel = next((it for it in sichtbare if it["title"] == "Mein Portal"), sichtbare[0])
            self._show_subpage(p, ziel["widget"], ziel["title"])
        if getattr(self, "_current_sub", None) is p:
            controller = p.get("orig")
            management = bool(getattr(controller, "_management_modus", False))
            self.sidebar.setVisible(True)

    def _enter_sub_mode(self, p):
        self._current_sub = p
        # Sub-Nav neu befüllen (Buttons bleiben erhalten, nur umgehängt);
        # der Zurück-Eintrag steht immer ganz oben in der Liste.
        # WICHTIG: takeAt() entfernt nur die Layout-Verwaltung – das Widget
        # bliebe sonst als sichtbares Kind an alter Position liegen und
        # würde die Buttons der neuen Unterseite überlappen (Bug: beim
        # Wechsel zwischen Einstellungen <-> Kassenverwaltung usw. waren
        # zwei Menü-Sets übereinander gezeichnet). Deshalb hier explizit
        # verstecken.
        while self.sub_lay.count():
            item = self.sub_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setVisible(False)
        self.sub_lay.addWidget(self.btn_back_item)
        self.btn_back_item.setVisible(True)
        for it in p["sub"]["items"]:
            self.sub_lay.addWidget(it["btn"])
            it["btn"].setVisible(it.get("allowed", True))
            # Eingeklappt: Untertitel NICHT in die 60px-Leiste zeichnen
            # (sonst glitcht abgeschnittener Text wie bei Personal/
            #  Kassenverwaltung/Warenwirtschaft)
            it["btn"].setText("" if self._collapsed
                              else " " + it["title"].replace("&", "&&"))
            it["btn"].setToolTip(it["title"] if self._collapsed else "")
        self.sub_lay.addStretch(1)
        cur = p["sub"]["items"][p["sub"]["current"]]
        if not cur.get("allowed", True):
            cur = next((it for it in p["sub"]["items"] if it.get("allowed", True)), cur)
        self._show_subpage(p, cur["widget"], cur["title"])
        self._style_back_item()
        # Spalte grundsätzlich wieder da (Filter der App kann sie danach
        # nochmal zuklappen, s. sub_nav_zeigen).
        self.sidebar.setVisible(True)
        self.nav_switch.setCurrentIndex(1)

    def _exit_sub_mode(self):
        """Zurück zur Hauptnavigation (aktive Seite bleibt gewählt)."""
        self._current_sub = None
        self.nav_switch.setCurrentIndex(0)
        if self._current >= 0:
            self.lbl_sub.setText(
                SUBTITLES.get(self._pages[self._current]["title"], ""))
        self.sidebar.setVisible(True)

    def sub_nav_zeigen(self, an):
        """Kompatible Shell-API; die Sidebar bleibt als Rückweg erreichbar.

        Anders als im Ribbon ersetzt diese Spalte die Hauptnavigation und
        darf deshalb auch bei einer einzelnen Unterseite nicht verschwinden.
        """
        if getattr(self, "_current_sub", None) is None:
            return
        # This is the only route back to other modules, even with one subpage.
        self.sidebar.setVisible(True)

    def _fill_actions_menu(self):
        """Use the same permission-checked commands as the ribbon.

        Rebuild on opening so selection, lazy controllers and rights are current.
        The extra control exists only in SidebarShell.
        """
        from ui.ribbon import RIBBON_GROUPS, ICONS as ACTION_ICONS
        from ui.wws_actions import UNABHAENGIGE_WWS_AKTIONEN
        menu = self.actions_menu
        menu.clear()
        if not self._persist_presentation:
            # Native compact ribbon owns the exact scoped command list.
            for button,spec in self.command_ribbon.buttons:
                if button.isHidden() and button not in self.command_ribbon.hidden_commands:continue
                action=menu.addAction(button.icon(),spec['label']);action.setEnabled(button.isEnabled())
                action.triggered.connect(lambda _=False,b=button:b.click())
            if not menu.actions():menu.addAction('Aktionen direkt im Inhalt').setEnabled(False)
            return
        if self._current < 0:
            return
        page = self._pages[self._current]
        actions = getattr(self.window(), '_ribbon_aktionen', {})
        titles = [page['title']]
        if page.get('sub'):
            sub = page['sub']
            titles.insert(0, sub['items'][sub['current']]['title'])
        seen = set()
        for title in titles:
            for group in RIBBON_GROUPS.get(title, []):
                target = None
                for spec in group.get('aktionen', []):
                    key = spec.get('key')
                    slot = actions.get(key)
                    if key in seen or not callable(slot):
                        continue
                    from ui.ribbon import aktionssichtbarkeit
                    visible = aktionssichtbarkeit(spec, actions)
                    if callable(visible) and not visible():
                        continue
                    seen.add(key)
                    if target is None:
                        target = menu.addMenu(group['titel'])
                    action = target.addAction(svg_icon(
                        ACTION_ICONS.get(spec['icon'], ACTION_ICONS['_default']),
                        ICON_AKZENT.get(spec['icon'], ACTIVE_ICON)), spec['label'])
                    enabled = actions.get(spec.get('enabled_key'))
                    if callable(enabled) and key not in UNABHAENGIGE_WWS_AKTIONEN:
                        action.setEnabled(bool(enabled()))
                    checked = actions.get(spec.get('checked_key'))
                    if callable(checked):
                        action.setCheckable(True)
                        action.setChecked(bool(checked()))
                    action.triggered.connect(lambda _=False, fn=slot: fn())
        if not menu.actions():
            menu.addAction('Aktionen direkt im Inhalt').setEnabled(False)

    def _fill_navigation_menu(self):
        self.navigation_menu.clear()
        for index, page in enumerate(self._pages):
            if not page.get('visible', True):
                continue
            if page.get('sub'):
                menu = self.navigation_menu.addMenu(page.get('label') or page['title'])
                for item in page['sub']['items']:
                    if not item.get('allowed', True):
                        continue
                    if self._persist_presentation and page['title'] == 'Warenwirtschaft':
                        mode = getattr(self.window(), '_wws_modus', lambda: 'erweitert')()
                        if (mode == 'simpel') != (item['title'] == 'Artikel'):
                            continue
                    action = menu.addAction(item['title'])
                    action.triggered.connect(lambda _=False, p=page, it=item:
                        self.unterseite_oeffnen(p['title'], it['title']))
            else:
                action = self.navigation_menu.addAction(page.get('label') or page['title'])
                action.triggered.connect(lambda _=False, i=index: self.setCurrentIndex(i))

    def zustand_aktualisieren(self):
        if hasattr(self, '_commands_timer'):
            self._commands_timer.start(0)

    def _hat_kassen_command_ribbon(self):
        return (0 <= self._current < len(self._pages)
                and self._pages[self._current]['title'] == 'Kassenverwaltung')

    def configure(self,config,*,actions=None):
        """Explicit scoped command provider; never load local Ribbon settings."""
        if self._persist_presentation:return
        self._scoped_owner=self.window()
        self._scoped_config=dict(config);self._scoped_actions=dict(actions or {})
        self._refresh_commands()

    def clear_scoped_commands(self):
        if self._persist_presentation:return
        self._commands_timer.stop()
        self._scoped_config={};self._scoped_actions={}
        self.command_ribbon.configure([],{},config={});self._band_sichtbar=False
        for menu in (self.actions_menu,self.navigation_menu,self.menu_file,self.command_ribbon.menu):
            menu.hide()
            if menu is not self.menu_file:menu.clear()

    def _open_scoped_settings(self):
        i=next((i for i,p in enumerate(self._pages) if p['title']=='Einstellungen' and p.get('visible',True)),-1)
        if i>=0:self.setCurrentIndex(i)

    def _scoped_fullscreen(self):
        callback=getattr(self.window(),'_vollbild_umschalten',None)
        if callable(callback):callback()

    def _scoped_glass_menu(self):
        glas=getattr(self.window(),'fensterglas',None)
        allowed=bool(glas and glas.arbeitsflaeche_verfuegbar())
        self.act_glas_arbeitsflaeche.setVisible(allowed)
        if allowed:self.act_glas_arbeitsflaeche.setText('Fenstergröße wiederherstellen\tF11' if glas.arbeitsflaeche_aktiv() else 'Bildschirmfüllend mit Glas\tF11')

    def _refresh_commands(self):
        window = self.window()
        if getattr(window, 'tabs', self) is not self:
            return
        if not self._persist_presentation and window is not self._scoped_owner:return
        actions = (getattr(window, '_ribbon_aktionen', None) if self._persist_presentation else self._scoped_actions)
        if actions is None or self._current < 0:
            return
        page = self._pages[self._current]
        titles = [page['title']]
        if page.get('sub'):
            sub = page['sub']
            unterseite = sub['items'][sub['current']]['title']
            if self._hat_kassen_command_ribbon():
                from ui.kv_ribbon import kassenverwaltung_abschnitt
                abschnitt = kassenverwaltung_abschnitt(unterseite)
                if abschnitt:
                    titles.insert(0, abschnitt)
            else:
                titles.insert(0, unterseite)
        self.command_ribbon.configure(titles,actions,config=None if self._persist_presentation else self._scoped_config)
        state = self.command_ribbon.has_commands
        context = (tuple(titles), self.command_ribbon._signature)
        if state != self._command_state or context != getattr(self, '_command_context', None):
            self._command_state = state
            self._command_context = context
            if not self._persist_presentation:
                self._band_sichtbar=state;self.band_visible_changed.emit(state)
            else:
                setter = getattr(window, '_hide_native_buttons_for', None)
                if callable(setter):setter(state)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_topbar()

    def set_native_caption_reserve(self, breite):
        """Platz für die nativen Windows-Fensterknöpfe freihalten."""
        breite = max(0, breite)
        spacer = self.native_caption_spacer
        changed = spacer.minimumWidth() != breite
        if changed:
            spacer.setFixedWidth(breite)
        if spacer.isHidden() == bool(breite):
            spacer.setVisible(breite > 0)
            changed = True
        if changed:
            self._fit_topbar()

    def _fit_topbar(self):
        if not hasattr(self, 'search_edit'):
            return
        # Keep search and company selection accessible without a horizontal bar.
        narrow = self.width() < 1300
        if narrow != getattr(self, '_responsive_collapsed', None) and narrow != self._collapsed:
            self.toggle_sidebar()
        self._responsive_collapsed = narrow
        available = self.width() - self.sidebar.width() - self.native_caption_spacer.width()
        self.search_edit.setFixedWidth(max(110, min(300, available // 4)))
        self.company_pick.setFixedWidth(max(100, min(220, available // 5)))
        self.lbl_sub.setVisible(available >= 1000)
        self.b_sperren.setText('Sperren' if available >= 950 else '')
        self.user_name_lbl.setVisible(available >= 1150)
        self.user_role_lbl.setVisible(available >= 1150 and bool(self.user_role_lbl.text()))

    # ------------------------------------------------ Topbar / Sidebar
    def set_user(self, name, role=""):
        """Benutzer-Chip oben rechts: Name groß, Quelle (z.B. 'lokal')
        klein darunter. Avatar links."""
        self.user_name_lbl.setText(name or "")
        self.user_role_lbl.setText(role or "")
        self.user_role_lbl.setVisible(bool(role))
        pm = self._avatar_icon(name).pixmap(34, 34)
        self.user_avatar.setPixmap(pm)
        if self._collapsed:
            self.user_name_lbl.setVisible(False)
            self.user_role_lbl.setVisible(False)

    _avatar_icon = staticmethod(avatar_icon)


    def set_company_label(self, text):
        self.brand_sub.setText(text or "")

    def toggle_sidebar(self):
        self._collapsed = not self._collapsed
        self.sidebar.setFixedWidth(60 if self._collapsed else 236)
        # Marke: Text ausblenden, damit beim Einklappen nichts abgeschnitten
        # sichtbar bleibt (Logo genügt).
        self.brand_name.setVisible(not self._collapsed)
        self.brand_sub.setVisible(not self._collapsed)
        # Benutzer-Chip: eingeklappt nur das Avatar-Icon zeigen
        if self._collapsed:
            self._user_name = self.user_name_lbl.text()
            self.user_name_lbl.setVisible(False)
            self.user_role_lbl.setVisible(False)
            self.user_btn.setToolTip(self._user_name or "Benutzer")
        else:
            self.user_name_lbl.setVisible(True)
            self.user_role_lbl.setVisible(
                bool(self.user_role_lbl.text()))
            self.user_btn.setToolTip("Benutzermenü")
        for p in self._pages:
            btn = p["btn"]
            if self._collapsed:
                btn.setText("")
                btn.setToolTip(p.get("label") or p["title"])
            else:
                btn.setText(" " + (p.get("label") or p["title"]).replace("&", "&&"))
                btn.setToolTip("")
        if self._current_sub is not None:
            for it in self._current_sub["sub"]["items"]:
                if self._collapsed:
                    it["btn"].setText("")
                    it["btn"].setToolTip(it["title"])
                else:
                    it["btn"].setText(" " + it["title"].replace("&", "&&"))
                    it["btn"].setToolTip("")
            self._style_back_item()
        for group, lbl in self._group_labels.items():
            lbl.setVisible(not self._collapsed
                           and self._group_visible.get(group, True))
        if self._collapsed:
            self.btn_collapse.setText("")
            self.btn_collapse.setToolTip("Ausklappen")
            self.btn_collapse.setIcon(svg_icon('<path d="M9 18l6-6-6-6"/>'))
        else:
            self.btn_collapse.setText(" Einklappen")
            self.btn_collapse.setToolTip("")
            self.btn_collapse.setIcon(svg_icon('<path d="M15 18l-6-6 6-6"/>'))
