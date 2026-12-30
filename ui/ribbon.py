"""Top-Ribbon (Menüband) als zweiter Ansichtsmodus neben der Sidebar.

RibbonShell bietet dieselbe QTabWidget-kompatible Schnittstelle wie
SidebarShell (addTab, defineSubPages, setTabVisible, currentChanged, …),
damit app.py und settings.apply_mode() unverändert mit beiden Shells
arbeiten. Der Modus wird in den Einstellungen (Allgemein → Darstellung)
gewählt; app.BelegApp tauscht die Shell live (_switch_shell).

Layout (nach docs/ribbon-ui-export.json des Prototyps):
- Tab-Leiste: 'Datei'-Button links (Backstage-Menü), Ribbon-Tabs mit
  3px-Unterstrich in Akzentfarbe, Einklapp-Knopf (28x28) rechts
- Bandkörper (112 px fix): Gruppen mit Gruppentitel (11px, gedimmt),
  Large-Buttons (Icon 32px über dem Text) und Small-Buttons (Icon 16px
  neben dem Text, spaltenweise gestapelt), 1px-Trennlinien dazwischen
- Topbar wie in der Sidebar: Titel/Untertitel, globale Suche,
  Firmen-Auswahl, Benutzer-Chip mit Menü

Unterseiten (defineSubPages) erscheinen als kompakte Sidebar neben dem
Inhaltsbereich: Die Tab-Leiste zeigt nur die Überkategorien; wählt man
ein Modul mit Unterseiten, erscheinen links die Unterseiten als
Nav-Buttons (mit Zurück-Eintrag), genau wie im Sidebar-Modus.

Die aktuell gewählte Kategorie trägt immer einen flachen grünen
Unterstreifen (border-bottom 3px, App-Akzentgrün).

Modul-Tabs ohne Band-Eintrag (z. B. Kasse/POS, Reports, Bondruck,
Dokumente & Vorlagen, Einstellungen samt Unterseiten) bekommen keinen
Bandkörper - deren Aktions-Buttons bleiben vollständig in der Seite
selbst. Modul-Tabs MIT Band zeigen das Band über dem Inhalt; die in das
Band übernommenen Aktionen werden in den Modulen ausgeblendet, solange
das Band sichtbar ist (Signal band_visible_changed ->
app.BelegApp._hide_native_buttons_for).

Kontext-Steuerung: set_group_visible(titel, visible) blendet Gruppen per
Titel ein/aus (z. B. 'Kassieren' nur bei geöffneter Kasse). Buttons mit
enabled_key werden per refresh() an- oder abgeschaltet.
"""
from ui.wws_actions import UNABHAENGIGE_WWS_AKTIONEN
from ui.tab_shell_common import TabShellPagesMixin
from ui.benutzermenu import benutzermenu_einrichten
from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLayout,
                               QLineEdit, QMenu, QPushButton, QScrollArea,
                               QStackedWidget, QToolButton, QVBoxLayout, QSizePolicy,
                               QWidget, QStylePainter, QStyleOptionButton, QStyle)

from ui.shell import (ICONS as SIDEBAR_ICONS, SUBTITLES, _initials, _sub_icon_path,
                      merke_unterseite, saved_subpage_for, svg_icon, ICON_AKZENT,
                      MODUL_AKZENT, _sub_akzent, klick_verbinden)
from ui.sizing import app_icon
from ui.avatar import avatar_icon
from ui.responsive_tabs import tab_breiten

try:
    import platform as _platform
    _IS_WINDOWS = _platform.system() == "Windows"
    _IS_MAC = _platform.system() == "Darwin"
except Exception:                                   # pragma: no cover
    _IS_WINDOWS = False
    _IS_MAC = False

from ui.tab_style import NAV_ABSTAND_INHALT, NAV_RAND, NAV_ZEILENABSTAND, RIBBON_TAB_INNEN

def update_ribbon_toggle_icon(button, full):
    """Klares SVG-Chevron, gleicher Button für volle und kompakte Leiste."""
    button.ensurePolished()
    color = button.palette().buttonText().color().name()
    key = (bool(full), color)
    if getattr(button, "_sortware_toggle_icon", None) != key:
        path = '<path d="M5 15l7-7 7 7"/>' if full else '<path d="M5 9l7 7 7-7"/>'
        button.setText("")
        button.setIcon(svg_icon(path, color, 18))
        button.setIconSize(QSize(18, 18))
        button._sortware_toggle_icon = key
    label = "Symbolleiste anzeigen" if full else "Volles Menüband anzeigen"
    button.setAccessibleName(label)
    button.setToolTip(label)


class _RibbonTabButton(QPushButton):
    """Vollständige Beschriftung als Widgetzustand erhalten.

    Nur der angezeigte Text wird beim Zeichnen verkürzt. Insbesondere
    Windows-High-DPI und dynamisch umbenannte Register dürfen nicht ihren
    gespeicherten Namen bzw. ihren Accessibility-Text verlieren.
    """

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        # StylePainter übernimmt die QSS/Pressed/Hover/Focus-Darstellung.
        metrics = self.fontMetrics()
        opt.text = metrics.elidedText(self.text(), Qt.ElideRight,
                                      max(0, self.width() - 2 * RIBBON_TAB_INNEN - 2))
        opt.text = opt.text.replace("&", "&&")
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, opt)


TEXT = "#d4d4d4"
TEXT_DIM = "#8a8a8a"

# Zusätzliche Linien-Icons für Ribbon-Aktionen (24er-Raster, wie Sidebar)
ICONS = {
    **SIDEBAR_ICONS,
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "down": '<path d="M12 5v14M5 12l7 7 7-7"/>',
    "minus": '<path d="M5 12h14"/>',
    "save": ('<path d="M19 21H5a2 2 0 01-2-2V5a2 2 0 012-2h11l5 5v11'
             'a2 2 0 01-2 2z"/><path d="M17 21v-8H7v8M7 3v5h8"/>'),
    "trash": ('<path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2m3 0v14'
              'a2 2 0 01-2 2H7a2 2 0 01-2-2V6h14"/>'),
    "file_move": '<path d="M13 21H4V3h9l5 5v3M13 3v5h5M11 16h10m-4-4 4 4-4 4"/>',
    "folder": ('<path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5'
               'l2 3h9a2 2 0 012 2z"/>'),
    "print": ('<path d="M6 9V2h12v7M6 18H4a2 2 0 01-2-2v-5a2 2 0 012-2h16'
              'a2 2 0 012 2v5a2 2 0 01-2 2h-2M6 14h12v8H6z"/>'),
    "mail": ('<path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4'
             'c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><path d="M22 6l-10 7L2 6"/>'),
    "euro": ('<path d="M18 7a7 7 0 100 10M4 10h9M4 14h9"/>'),
    "lock": ('<rect x="3" y="11" width="18" height="11" rx="2"/>'
             '<path d="M7 11V7a5 5 0 0110 0v4"/>'),
    "undo": ('<path d="M3 7v6h6"/><path d="M21 17a9 9 0 00-15-6.7L3 13"/>'),
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "swap": ('<path d="M17 1l4 4-4 4"/><path d="M3 11V9a4 4 0 014-4h14"/>'
             '<path d="M7 23l-4-4 4-4"/><path d="M21 13v2a4 4 0 01-4 4H3"/>'),
    "box_in": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
               'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z"/>'
               '<path d="M12 9v6m0 0l-3-3m3 3l3-3"/>'),
    "box_out": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
                'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z"/>'
                '<path d="M12 15V9m0 0l-3 3m3-3l3 3"/>'),
    "tag": ('<path d="M20.59 13.41l-7.17 7.17a2 2 0 01-2.83 0L2 12V2h10'
            'l8.59 8.59a2 2 0 010 2.82z"/><circle cx="7" cy="7" r="1.5"/>'),
    "cart": ('<circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/>'
             '<path d="M1 1h4l2.68 13.39a2 2 0 002 1.61h9.72a2 2 0 002-1.61L23 6H6"/>'),
    "card": ('<rect x="1" y="4" width="22" height="16" rx="2"/>'
             '<path d="M1 10h22"/>'),
    "split": ('<path d="M16 3h5v5"/><path d="M8 3H3v5"/><path d="M12 21V11"/>'
              '<path d="M3 8l9 3 9-3"/>'),
    "group": ('<path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2'
              'M9 11a4 4 0 100-8 4 4 0 000 8z"/>'),
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "sort_newest": '<path d="M3 5h11M3 10h8M3 15h5M19 4v16m-4-4 4 4 4-4"/>',
    "sort_oldest": '<path d="M3 19h11M3 14h8M3 9h5M19 20V4m-4 4 4-4 4 4"/>',
    "history": '<path d="M3 3v18h18M18 17V9M13 17V5M8 17v-3"/>',
    "edit": '<path d="M17 3a2.83 2.83 0 114 4L7.5 20.5 2 22l1.5-5.5z"/>',
    # ---- WWS-Erweiterung (Einkauf/Lager/Struktur/Automatik/Daten) ----
    "price_tag": ('<path d="M20.59 13.41l-7.17 7.17a2 2 0 01-2.83 0L2 12V2h10'
                  'l8.59 8.59a2 2 0 010 2.82z"/><circle cx="7" cy="7" r="1.5"/>'
                  '<path d="M11 9l3-3M13 13l3-3"/>'),
    "inventur": ('<path d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7'
                 'a2 2 0 00-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/>'
                 '<path d="M9 12l2 2 4-4"/>'),
    "charge": ('<rect x="3" y="4" width="18" height="18" rx="2"/>'
               '<line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2"'
               ' x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>'
               '<path d="M12 14v4m0 0l-2-2m2 2l2-2"/>'),
    "uhr_hist": ('<path d="M3 12a9 9 0 109-9 9 9 0 00-7.6 4.2"/><path d="M3 3v5h5"/>'
                 '<path d="M12 7v5l3 3"/>'),
    "building": ('<rect x="4" y="2" width="16" height="20" rx="1"/>'
                 '<path d="M9 22v-4h6v4"/><path d="M8 6h.01M12 6h.01M16 6h.01'
                 'M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01"/>'),
    "boxes": ('<path d="M21 8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8'
              'v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z"/>'
              '<path d="M3.3 7l8.7 5 8.7-5M12 22V12"/>'),
    "chip": ('<rect x="5" y="5" width="14" height="14" rx="2"/>'
             '<path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>'
             '<path d="M9.5 10.5l2 3M14.5 9.5l-3 5"/>'),
    "import_box": ('<path d="M21 8V5a2 2 0 00-2-2H5a2 2 0 00-2 2v3"/>'
                   '<path d="M21 16v3a2 2 0 01-2 2H5a2 2 0 01-2-2v-3"/>'
                   '<path d="M12 8v8m0 0l-3-3m3 3l3-3"/>'),
    "export_box": ('<path d="M21 8V5a2 2 0 00-2-2H5a2 2 0 00-2 2v3"/>'
                   '<path d="M21 16v3a2 2 0 01-2 2H5a2 2 0 01-2-2v-3"/>'
                   '<path d="M12 16V8m0 0l-3 3m3-3l3 3"/>'),
    "eye": ('<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>'
            '<circle cx="12" cy="12" r="3"/>'),
    "file_text": ('<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12'
                  'a2 2 0 002-2V8z"/><path d="M14 2v6h6"/>'
                  '<path d="M16 13H8M16 17H8M10 9H8"/>'),
    "x_circle": ('<circle cx="12" cy="12" r="10"/><path d="M15 9l-6 6M9 9l6 6"/>'),
    "refresh": ('<path d="M23 4v6h-6"/><path d="M1 20v-6h6"/>'
                '<path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36'
                'A9 9 0 0020.49 15"/>'),
    "clock_off": ('<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>'
                  '<path d="M4 4l16 16"/>'),
    "sliders": ('<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3"/>'
                '<path d="M1 14h6M9 8h6M17 16h6"/>'),
    "credit_card": ('<rect x="1" y="4" width="22" height="16" rx="2"/>'
                    '<path d="M1 10h22"/>'),
    "gift": ('<path d="M20 12v10H4V12M2 7h20v5H2zM12 22V7M12 7H7.5'
             'a2.5 2.5 0 010-5C11 2 12 7 12 7zM12 7h4.5a2.5 2.5 0 000-5'
             'C13 2 12 7 12 7z"/>'),
    "crown": ('<path d="M2 18h20L20 7l-5 4-3-7-3 7-4-4z"/>'),
    # ---- Erweiterter Katalog (Ribbon-Editor) ----
    "search": '<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/>',
    "home": ('<path d="M3 9l9-7 9 7v11a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>'
             '<path d="M9 22V12h6v10"/>'),
    "star": ('<path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88'
             'L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z"/>'),
    "heart": ('<path d="M20.84 4.61a5.5 5.5 0 00-7.78 0L12 5.67l-1.06-1.06'
              'a5.5 5.5 0 00-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 '
              '1.06-1.06a5.5 5.5 0 000-7.78z"/>'),
    "bell": ('<path d="M18 8A6 6 0 006 8c0 7-3 9-3 9h18s-3-2-3-9"/>'
             '<path d="M13.73 21a2 2 0 01-3.46 0"/>'),
    "download": ('<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"/>'
                 '<path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>'),
    "upload": ('<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"/>'
               '<path d="M17 8l-5-5-5 5"/><path d="M12 3v12"/>'),
    "copy": ('<rect x="9" y="9" width="13" height="13" rx="2"/>'
             '<path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/>'),
    "filter": '<path d="M22 3H2l8 9.46V19l4 2v-8.54z"/>',
    "grid": ('<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" '
             'width="7" height="7"/><rect x="14" y="14" width="7" '
             'height="7"/><rect x="3" y="14" width="7" height="7"/>'),
    "calendar": ('<rect x="3" y="4" width="18" height="18" rx="2"/>'
                 '<path d="M16 2v4M8 2v4M3 10h18"/>'),
    "phone": ('<path d="M22 16.92v3a2 2 0 01-2.18 2 19.79 19.79 0 01-8.63-3.07 '
              '19.5 19.5 0 01-6-6A19.79 19.79 0 012.12 4.18 2 2 0 014.11 2h3'
              'a2 2 0 012 1.72c.13.96.36 1.9.7 2.81a2 2 0 01-.45 2.11L8.09 '
              '9.91a16 16 0 006 6l1.27-1.27a2 2 0 012.11-.45c.91.34 1.85.57 '
              '2.81.7A2 2 0 0122 16.92z"/>'),
    "user": ('<path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2"/>'
             '<circle cx="12" cy="7" r="4"/>'),
    "users": ('<path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2"/>'
              '<circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 '
              '00-3-3.87M16 3.13a4 4 0 010 7.75"/>'),
    "truck": ('<rect x="1" y="3" width="15" height="13" rx="1"/>'
              '<path d="M16 8h4l3 3v5h-7V8z"/><circle cx="5.5" cy="18.5" '
              'r="2.5"/><circle cx="18.5" cy="18.5" r="2.5"/>'),
    "package": ('<path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4'
                'A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 '
                '0021 16z"/><path d="M3.27 6.96L12 12.01l8.73-5.05"/>'
                '<path d="M12 22.08V12"/>'),
    "percent": ('<path d="M19 5L5 19"/><circle cx="6.5" cy="6.5" r="2.5"/>'
                '<circle cx="17.5" cy="17.5" r="2.5"/>'),
    "link": ('<path d="M10 13a5 5 0 007.54.54l3-3a5 5 0 00-7.07-7.07l-1.72 '
             '1.71"/><path d="M14 11a5 5 0 00-7.54-.54l-3 3a5 5 0 007.07 '
             '7.07l1.71-1.71"/>'),
    "zap": '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>',
    "shield": ('<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
               '<path d="M9 12l2 2 4-4"/>'),
    "book": ('<path d="M4 19.5A2.5 2.5 0 016.5 17H20"/><path d="M6.5 2H20v20'
             'H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z"/>'),
    "flag": ('<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 '
             '1-4 1z"/><line x1="4" y1="22" x2="4" y2="15"/>'),
    "info": ('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>'),
    "archive": ('<rect x="2" y="3" width="20" height="5" rx="1"/>'
                '<path d="M4 8v11a2 2 0 002 2h12a2 2 0 002-2V8"/>'
                '<path d="M10 12h4"/>'),
    "bookmark": ('<path d="M19 21l-7-5-7 5V5a2 2 0 012-2h10a2 2 0 012 2z"/>'),
    # ---- Katalog Teil 2 ----
    "play": '<path d="M5 3l14 9-14 9V3z"/>',
    "pause": '<rect x="6" y="4" width="4" height="16"/>'
             '<rect x="14" y="4" width="4" height="16"/>',
    "square": '<rect x="4" y="4" width="16" height="16" rx="2"/>',
    "volume": ('<path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.54 8.46'
               'a5 5 0 010 7.07M19.07 4.93a10 10 0 010 14.14"/>'),
    "mic": ('<path d="M12 1a3 3 0 00-3 3v8a3 3 0 006 0V4a3 3 0 00-3-3z"/>'
            '<path d="M19 10v2a7 7 0 01-14 0v-2M12 19v4M8 23h8"/>'),
    "camera": ('<path d="M23 19a2 2 0 01-2 2H3a2 2 0 01-2-2V8a2 2 0 012-2h4'
               'l2-3h6l2 3h4a2 2 0 012 2z"/><circle cx="12" cy="13" r="4"/>'),
    "video": ('<path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" '
              'height="14" rx="2"/>'),
    "map": ('<path d="M1 6v16l7-4 8 4 7-4V2l-7 4-8-4-7 4z"/><path d="M8 2v16"'
            '/><path d="M16 6v16"/>'),
    "pin": ('<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0118 0z"/>'
            '<circle cx="12" cy="10" r="3"/>'),
    "globe": ('<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/>'
              '<path d="M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 '
              '15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z"/>'),
    "monitor": ('<rect x="2" y="3" width="20" height="14" rx="2"/>'
                '<path d="M8 21h8M12 17v4"/>'),
    "smartphone": ('<rect x="5" y="2" width="14" height="20" rx="2"/>'
                   '<path d="M12 18h.01"/>'),
    "keyboard": ('<rect x="2" y="4" width="20" height="16" rx="2"/>'
                 '<path d="M6 8h.01M10 8h.01M14 8h.01M18 8h.01M6 12h.01'
                 'M10 12h.01M14 12h.01M18 12h.01M7 16h10"/>'),
    "database": ('<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 '
                 '1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 '
                 '3s9-1.34 9-3V5"/>'),
    "server": ('<rect x="2" y="2" width="20" height="8" rx="2"/>'
               '<rect x="2" y="14" width="20" height="8" rx="2"/>'
               '<path d="M6 6h.01M6 18h.01"/>'),
    "cloud": ('<path d="M18 10h-1.26A8 8 0 109 20h9a5 5 0 000-10z"/>'),
    "wifi": ('<path d="M5 12.55a11 11 0 0114.08 0M1.42 9a16 16 0 0121.16 0"'
             '/><path d="M8.53 16.11a6 6 0 016.95 0"/><path d="M12 20h.01"/>'),
    "power": '<path d="M18.36 6.64a9 9 0 11-12.73 0M12 2v10"/>',
    "inbox": ('<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11L2 12v6'
              'a2 2 0 002 2h16a2 2 0 002-2v-6l-3.45-6.89A2 2 0 0016.76 4H7.24'
              'a2 2 0 00-1.79 1.11z"/>'),
    "layers": ('<path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 '
               '10-5M2 12l10 5 10-5"/>'),
    "clipboard": ('<path d="M16 4h2a2 2 0 012 2v14a2 2 0 01-2 2H6a2 2 0 '
                  '01-2-2V6a2 2 0 012-2h2"/><rect x="8" y="2" width="8" '
                  'height="4" rx="1"/>'),
    "paperclip": ('<path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19'
                  '-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49'
                  '-8.48"/>'),
    "send": ('<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/>'),
    "thumbs_up": ('<path d="M14 9V5a3 3 0 00-3-3l-4 9v11h11.28a2 2 0 002-1.7'
                  'l1.38-9a2 2 0 00-2-2.3zM7 22H4a2 2 0 01-2-2v-7a2 2 0 '
                  '012-2h3"/>'),
}


# ---------------------------------------------------------------------------
# Ribbon-Konfiguration (Einstellungen → Ribbon)
#
# Ein Eintrag ist ein Dict {key, label, icon, size, enabled_key}; der Key
# verweist auf die in app.BelegApp._ribbon_actions() registrierte Aktion.
# Die Konfiguration wird als JSON in den Einstellungen gespeichert
# ('ribbon_config': {Tabtitel: [Eintrag, ...]}) – fehlt sie oder ist sie
# unvollständig, greift die Standard-Konfiguration (RIBBON_GROUPS).
#
# Zusätzlich kennt die Konfiguration TRENnSTRICHE (Key SEP_KEY = '@sep'):
# Sie teilen die flache Aktionsliste optisch; davor/danach beginnt eine
# neue Gruppe. Der Ribbon-Editor kann sie anlegen/verschieben.
# ---------------------------------------------------------------------------

# Aktions-Key eines Trennstrich-Eintrags (kein echter Befehl)
SEP_KEY = "@sep"


def ist_sep(eintrag):
    """True, wenn der Konfigurations-Eintrag ein Trennstrich ist."""
    return isinstance(eintrag, dict) and eintrag.get("key") == SEP_KEY


def _default_config():
    """RIBBON_GROUPS als speicherbare Konfiguration serialisieren."""
    cfg = {}
    for titel, gruppen in RIBBON_GROUPS.items():
        cfg[titel] = [{"key": a["key"], "label": a["label"],
                       "icon": a["icon"], "size": a.get("size", "large"),
                       "group": g["titel"],
                       "enabled_key": a.get("enabled_key"),
                       "sichtbar_key": a.get("sichtbar_key"),
                       "checked_key": a.get("checked_key"),
                       **({"hidden": True} if a.get("hidden") else {}),
                       **({"menu_key": a["menu_key"]} if a.get("menu_key") else {})}
                      for g in gruppen for a in g["aktionen"]]
    return cfg


def _flat_groups(entries):
    """Flache Aktionsliste -> Gruppen (Ribbon-Layout).

    Standard: Aufeinanderfolgende Einträge mit gleichem 'group'-Attribut
    werden zu EINER Gruppe zusammengefasst (Standard-Gruppe je Key aus
    RIBBON_GROUPS, siehe _home_gruppe()).

    Trennstriche (SEP_KEY) markieren NUTZER-Trennlinien mit zwei Fällen:

    1. Innerhalb einer Gruppe: Sie teilt die Gruppe, und zwischen den
       beiden Hälften steht eine Trennlinie zwischen den Frames (Trenner
       mit Kennung (None, None) in _separatoren). Die zweite Hälfte
       trägt kein Label (sep_davor), es steht nur EIN Titel.

    2. An einer GRUPPENGRENZE (Nachbargruppen heißen verschieden, wie
       'Buchungen | Lieferscheine'): Dort existiert bereits der
       Standard-Gruppentrenner. Der Nutzer-Trennstrich verstärkt die
       Grenze als sichtbarer ABSTAND (Gap-Widget 'RibbonGroupGap',
       Kennung (None, '')). Die Nachbargruppe behält ihr Label (früher
       Bug: sep_davor unterdrückte es auch hier - 'Lieferscheine'
       verschwand optisch in die Gruppe 'Buchungen').
    """
    gruppen = []
    offen = None          # laufende Gruppe oder None (nach Trennstrich)
    trenner_vor = False   # letzter Eintrag war ein Trennstrich?
    for e in entries or []:
        if ist_sep(e):
            if offen:
                gruppen.append(offen)
            offen = None
            trenner_vor = True
            continue
        g = e.get("group") or "Aktionen"
        if offen is not None and offen["titel"] == g:
            offen["aktionen"].append(e)
            continue
        if offen:
            gruppen.append(offen)
        offen = {"titel": g, "aktionen": [e], "sep_davor": trenner_vor}
        trenner_vor = False
    if offen:
        gruppen.append(offen)
    # Trennstrich-Auswertung: sep_davor heißt hier nur noch 'entstand
    # direkt nach einem Trennstrich'. Bei GLEICHEM Nachbartitel = Split
    # (Label der zweiten Hälfte unterdrücken, Nutzer-Trennlinie zeigen).
    # Bei VERSCHIEDENEN Nachbartiteln ist der Trennstrich an einer
    # Gruppengrenze: kein Label-Verlust, stattdessen Grenz-Abstand
    # (gap_vor - sichtbares Signal für den Nutzer-Trennstrich).
    gemischt = []
    for g in gruppen:
        if not g["aktionen"]:
            continue
        if gemischt and g.get("sep_davor"):
            if gemischt[-1]["titel"] == g["titel"]:
                gemischt[-1]["sep_nach"] = True
            else:
                # Grenz-Trennstrich: Abstand vor der NACHFOLGERGRUPPE
                # (finalize fragt gap_vor an der neuen Gruppe ab); die
                # Gruppe behält ihr Label (sep_davor zurücknehmen).
                gemischt[-1]["gap_nach"] = True
                g["gap_vor"] = True
                g["sep_davor"] = False
        if (gemischt and not g.get("sep_davor")
                and gemischt[-1]["titel"] == g["titel"]
                and "sep_nach" not in gemischt[-1]):
            # Ohne Trennstrich: zusammenlegen (Standardverhalten)
            gemischt[-1]["aktionen"].extend(g["aktionen"])
            continue
        gemischt.append(g)
    return [g for g in gemischt if g["aktionen"]]


# Key -> Standard-Gruppentitel (wird nach dem Aufbau von RIBBON_GROUPS
# gefüllt; der Ribbon-Editor nutzt ihn als Vorschlag)
_HOME_GRUPPE = {}

# Aktionen, die im Band REDUNDANT sind, weil derselbe Befehl daneben
# auch als sichtbarer Button auf der aktuellen SEITE existiert
# (ausgeklapptes Band -> Band-Kopie ausblenden, eingeklappt -> Band
# ist eh zu). Wichtig: Aktionen, deren Seiten-Button beim ausgeklappten
# Band von _hide_native_buttons_for() versteckt wird, dürfen NICHT hier
# stehen - sonst ist der Befehl doppelt versteckt und damit
# unerreichbar (war der Grund für 'fehlende' Buttons wie Neues
# Dokument/Storno/Löschen). Keys wie in RIBBON_GROUPS.
REDUNDANT_WHEN_EXPANDED = {
    # Der Workflow-Button existiert NUR im Ribbon (kein Seiten-Button
    # mehr) — er ist also nicht redundant und bleibt beim Ausklappen
    # immer sichtbar.
    # Früher: KV-Verwaltungs-Aktionen (Band der Kassenverwaltung).
    # Das KV-Band ist vollständig entfernt - die Befehle existieren
    # ausschließlich als Buttons in den Unterseiten. Die WWS-Bestand-
    # Aktionen (wws.artikel_neu, wws.mindestbestand, …) laufen umgekehrt:
    # Das Band bleibt, die Seiten-Buttons versteckt die APP über
    # _hide_native_buttons_for().
}


def _home_gruppe_map_bauen():
    _HOME_GRUPPE.clear()
    for titel, gruppen in RIBBON_GROUPS.items():
        for g in gruppen:
            for a in g["aktionen"]:
                _HOME_GRUPPE.setdefault(a["key"], g["titel"])


def _icon_map_und_home_bauen():
    """_HOME_GRUPPE lazy füllen (Fallback für Aufrufe vor dem regulären
    Modul-Init, z. B. frühe load_ribbon_config-Aufrufe in Tests)."""
    _home_gruppe_map_bauen()
    return _HOME_GRUPPE



# Standard-Icon je Befehls-Key (aus RIBBON_GROUPS abgeleitet). Dient als
# Vorbelegung im AktionDialog (Neue Aktion) und als Icon-Migration beim
# Laden: Nutzer-Konfigurationen aus Zeiten, bevor die neuen Icons
# existierten, speichern veraltete bzw. kaputte Werte (z. B. "Dokumente
# & Vorlagen" bei 'Erstellen' - ein Gruppenname als Icon) und werden
# damit auf den aktuellen Standard gehoben, sofern der Nutzer das Icon
# nicht bewusst geändert hat (dann steht dort ein gültiger, abweichender
# Name - der bleibt unangetastet).
_ICON_MAP = {}


def _icon_map_bauen():
    _ICON_MAP.clear()
    for gruppen in RIBBON_GROUPS.values():
        for g in gruppen:
            for a in g["aktionen"]:
                _ICON_MAP.setdefault(a["key"], a["icon"])


# Aktionen, die im Band REDUNDANT sind, weil derselbe Befehl als
# Original-Button in der Seite bleibt (ausgeklapptes Band -> ausblenden,
# eingeklappt -> wieder einblenden). Keys wie in RIBBON_GROUPS.


_KV_KOMPAKT_PREFIX = "Kassenverwaltung · "


def _kv_altkonfiguration(stored, defaults):
    """Übernehme nur erkannte alte KV-Anpassungen in die passende Unterseite."""
    result = dict(stored)
    alt_modul = stored.get("Kassenverwaltung")
    for section, standard in defaults.items():
        if not section.startswith(_KV_KOMPAKT_PREFIX) or section in result:
            continue
        alt_unterseite = stored.get(section.removeprefix(_KV_KOMPAKT_PREFIX))
        bekannte = {e["key"] for e in standard}
        alt = [e for quelle in (alt_unterseite, alt_modul) if isinstance(quelle, list)
               for e in quelle if isinstance(e, dict) and e.get("key") in bekannte]
        if alt:
            gesehen = set()
            angepasst = []
            for e in alt:
                if e["key"] not in gesehen:
                    angepasst.append(e)
                    gesehen.add(e["key"])
            result[section] = angepasst + [e for e in standard if e["key"] not in gesehen]
    return result


def _kv_sizes(cfg):
    for tab, werte in cfg.items():
        if tab.startswith(_KV_KOMPAKT_PREFIX):
            cfg[tab] = [e if ist_sep(e) else {**e, "size": "small"} for e in werte]
    return cfg


# Prior stock assignments. Matching a key AND its previous default group
# lets migration update inherited headings without touching custom group names.
_AUFTRAEGE_ALT_GRUPPEN = {
    **{f"auftraege.{key}": "Workflow" for key in
       ("bearbeiten", "drucken", "email", "korrespondenz", "kunde_oeffnen",
        "mailanlagen", "bezahlt", "teilzahlung", "offen")},
    **{f"auftraege.{key}": "Export & Belege" for key in
       ("pdf_export", "e_rechnung_export", "mahnung", "eingangsmahnung",
        "bon_nachdruck", "mahnung_storno", "vorschau", "ausgabe_pruefen", "unternehmen_wechseln")},
    "auftraege.sammelrechnung": "Sammelrechnung",
    "auftraege.anlagen": "Belegaktionen",
}


def _auftraege_standardgruppen(entries, defaults, *, zusammenfassen=False):
    """Repair inherited heading splits; user-defined groups/separators stay intact.

    Move only stock-assigned actions, retaining their order within each group
    and the first occurrence of every group. A separator or custom group is a
    deliberate layout boundary. Explicit configurations already using the
    new groups need no migration or implicit reordering.
    """
    standard = {}
    for entry in defaults:
        standard.setdefault(entry["key"], set()).add(entry["group"])
    angepasst = []
    migriert = False
    for original in entries:
        entry = original
        if isinstance(entry, dict) and isinstance(entry.get("key"), str):
            key = entry["key"]
            ziel = standard.get(key, set())
            alt = _AUFTRAEGE_ALT_GRUPPEN.get(key)
            if alt and len(ziel) == 1 and (entry.get("group") == alt or not entry.get("group")):
                gruppe = next(iter(ziel))
                if entry.get("group") != gruppe:
                    entry = {**entry, "group": gruppe}
                    migriert = True
        angepasst.append(entry)
    if not (migriert or zusammenfassen):
        return angepasst
    result = []
    stock = {}
    def ausgeben():
        for gruppe in stock.values():
            result.extend(gruppe)
        stock.clear()
    for entry in angepasst:
        if (isinstance(entry, dict) and isinstance(entry.get("key"), str)
                and entry.get("group") in standard.get(entry["key"], ())):
            stock.setdefault(entry["group"], []).append(entry)
        else:
            ausgeben()
            result.append(entry)
    ausgeben()
    return result


def load_ribbon_config(settings):
    """Band-Konfiguration aus den Einstellungen (JSON) laden; fehlende
    Tabs/Keys werden aus der Standard-Konfiguration ergänzt, unbekannte
    Keys verworfen (Robustheit bei Modul-Deaktivierung).

    Fehlt einem gespeicherten Eintrag der sichtbar_key (ältere
    Konfigurationen vor der Zustands-Steuerung), wird er aus der
    Standard-Konfiguration übernommen - sonst blieben Buttons wie
    'Bezahlt'/'Abo abbrechen' dauerhaft sichtbar, obwohl sie je nach
    Beleg-Status auszublenden sind.

    Zeigt ein gespeicherter Tab-NICHT auf die aktuelle Standard-
    Konfiguration (z. B. Altbestand aus einer früheren Modulstruktur:
    'Warenwirtschaft' ohne 'wws.transfer', das Modul zeigt Buchungs-
    Buttons), so gilt für diesen Tab das Standardband – die Stored-
    Einträge wären sonst verwaiste Ersatzeinträge (Altstruktur) oder
    würden neue Standard-Aktionen verlieren.

    Kennzeichen je Tab: Enthält der gespeicherte Tab KEINEN einzigen
    gültigen Standard-Key (reine Altstruktur, z. B. 'wws.ls_reexport'),
    wird er verworfen; legitime Nutzeranpassungen (Reihenfolge,
    Entfernungen, Labels) bleiben erhalten. Andere Tabs bleiben
    unangetastet (dort darf der Nutzer frei hinzufügen/entfernen –
    wie vom Ribbon-Editor vorgesehen). Alte Einträge der Kassenverwaltung
    werden nur den passenden kompakten Unterseiten zugeordnet."""
    stored = settings.get("ribbon_config") if settings else None
    base = _default_config()
    if not isinstance(stored, dict):
        return _kv_sizes(dict(base))
    stored = dict(_kv_altkonfiguration(stored, base))
    # The former default compose action was named Neu with a pink envelope.
    # Migrate only this exact old default; preserve customised text/icons.
    mail_entries = stored.get("Kommunikation: Mailclient")
    if isinstance(mail_entries, list):
        stored = dict(stored)
        stored["Kommunikation: Mailclient"] = [
            {**e, "label": "Verfassen", "icon": "plus"}
            if isinstance(e, dict) and e.get("key") == "mail.neu"
            and e.get("label") == "Neu" and e.get("icon") == "mail"
            else e for e in mail_entries]
    # Alte unveränderte Standardleisten (vor den großen Mailaktionen und
    # vor dem neuen Anhangsbefehl) migrieren, ohne eigene Anordnungen zu ersetzen.
    promoted_mail = {"mail.antwort","mail.antwort_all","mail.weiterleiten","mail.entwurf",
                     "mail.archiv","mail.verschieben","mail.papierkorb","mail.zuordnen"}
    mail_entries=stored.get("Kommunikation: Mailclient")
    standard_mail=base.get("Kommunikation: Mailclient", [])
    old_mail=[{**entry,"size":"small"} if entry["key"] in promoted_mail else entry
              for entry in standard_mail]
    def stock_mail(entries,expected):
        return (isinstance(entries,list) and len(entries)==len(expected)
                and all(isinstance(actual,dict) and
                        all(actual.get(k,vorlage.get(k))==vorlage.get(k)
                            for k in ("key","label","icon","group","size","hidden"))
                        and actual.get("show_text") is not False
                        for actual,vorlage in zip(entries,expected)))
    # "Offen" bekommt die große Standarddarstellung wie "Bezahlt".
    # Automatisch gespeicherte Altleisten und exakt unveränderte Standards
    # migrieren; ausdrückliche, individuelle Ribbon-Einstellungen bleiben frei.
    orders = stored.get("Aufträge")
    standard_orders = base.get("Aufträge", [])
    old_orders = [{**entry, "size": "small"} if entry["key"] == "auftraege.offen" else entry
                  for entry in standard_orders]
    if isinstance(orders, list) and (not settings.get("ribbon_config_explizit") or stock_mail(orders, old_orders)):
        stored["Aufträge"] = [
            {**entry, "size": "large"}
            if isinstance(entry, dict) and entry.get("key") == "auftraege.offen"
            and entry.get("label", "Offen") == "Offen" and entry.get("icon", "clock") == "clock"
            and entry.get("group", "Zahlungen") in ("Workflow", "Zahlungen") and entry.get("size") == "small"
            and entry.get("show_text") is not False and not entry.get("hidden") else entry
            for entry in orders]
    order_entries = stored.get("Aufträge")
    if isinstance(order_entries, list):
        stored["Aufträge"] = _auftraege_standardgruppen(
            order_entries, standard_orders,
            zusammenfassen=not settings.get("ribbon_config_explizit"))
    variants=[]
    for basis in (old_mail,standard_mail):
        for ohne_anhang in (False,True):
            version=[e for e in basis if not (ohne_anhang and e["key"]=="mail.als_anhang")]
            variants.append(version)
    if any(stock_mail(mail_entries,variant) for variant in variants):
        # Die neuen Standardgrößen und der Anhangsbefehl ohne Doppelung.
        vorher={e["key"]:e for e in mail_entries}
        stored["Kommunikation: Mailclient"]=[
            {**vorher.get(entry["key"],entry),"size":entry["size"]}
            for entry in standard_mail]
    # Fruehe Version des kompakten Shortcuts-Menues speicherte nur
    # den Profilwaehler. Die drei damals fehlenden Befehle nachtragen,
    # auch wenn das alte Menue als explizite Konfiguration markiert ist.
    shortcuts = _KV_KOMPAKT_PREFIX + "Shortcuts"
    alt_shortcuts = stored.get(shortcuts)
    waehler_key = "kv.shortcut_waehlen"
    if (not settings.get("ribbon_shortcuts_layout_editiert")
            and isinstance(alt_shortcuts, list) and len(alt_shortcuts) == 1
            and isinstance(alt_shortcuts[0], dict)
            and alt_shortcuts[0].get("key") == waehler_key
            and not alt_shortcuts[0].get("hidden")):
        stored[shortcuts] = [alt_shortcuts[0] if e["key"] == waehler_key else e
                             for e in base.get(shortcuts, [])]
    # Neue Nachdruckbefehle auch in gekürzten Abschlussleisten nachtragen.
    # V2: Eine frühere Migration setzte PDF-Export als Anker voraus. Gerade
    # individuell auf Kassenaktionen gekürzte Leisten hatten diesen nicht.
    # Erst ein Speichern mit der korrigierten Version gilt als bewusste Wahl.
    abschluss = _KV_KOMPAKT_PREFIX + "Kasse & Abschluss"
    alt_abschluss = stored.get(abschluss)
    if (not settings.get("ribbon_abschluss_druck_layout_v2")
            and isinstance(alt_abschluss, list) and alt_abschluss):
        print_keys = {"kv.abschluss_drucken", "kv.abschluss_bondruck"}
        known = {e.get("key") for e in alt_abschluss if isinstance(e, dict)}
        standard = base.get(abschluss, [])
        if known.intersection(e["key"] for e in standard):
            fehlend = [e for e in standard if e["key"] in print_keys - known]
            if fehlend:
                entries = list(alt_abschluss)
                before = next((i for i, e in enumerate(entries)
                               if isinstance(e, dict) and e.get("key") in ("kv.abschluss_pdf", "kv.abschluss_xlsx")), len(entries))
                entries[before:before] = fehlend
                stored[abschluss] = entries
    if settings.get("ribbon_config_explizit") is True:
        # Eine explizit gespeicherte Liste ersetzt den Bereich vollständig.
        # Eine leere Liste (alle Befehle entfernt) ist ebenfalls eine Wahl.
        # Inaktive Schlüssel bleiben als Konfiguration erhalten; nur die
        # aktuell registrierte Ribbon-Aktionszuordnung kann sie ausführen.
        katalog = {e["key"]: e for entries in base.values() for e in entries}
        cfg = dict(base)
        for tab, werte in stored.items():
            if not isinstance(tab, str) or not isinstance(werte, list) or tab == "Kassenverwaltung":
                continue
            entries, gesehen = [], set()
            defaults = {e["key"]: e for e in base.get(tab, [])}
            for e in werte:
                if not isinstance(e, dict):
                    continue
                key = e.get("key")
                if not isinstance(key, str) or not key or key in gesehen:
                    continue
                if key == SEP_KEY:
                    entries.append({"key": SEP_KEY})
                    continue
                gesehen.add(key)
                vorlage = defaults.get(key) or katalog.get(key) or {}
                wirkung = {k: vorlage.get(k) if vorlage else e.get(k)
                           for k in ("enabled_key", "sichtbar_key", "checked_key", "menu_key")}
                icon = e.get("icon") or vorlage.get("icon")
                entries.append({**e, **wirkung, "label": str(e.get("label") or vorlage.get("label") or key),
                                "icon": icon if icon in ICONS else "report",
                                "size": "small" if e.get("size") == "small" else "large",
                                "group": e.get("group") or vorlage.get("group") or "Aktionen"})
            cfg[tab] = entries
        return _kv_sizes(cfg)
    stored = dict(stored)  # Legacy-Migration mutiert nicht die Originaldaten.
    # Frueher automatisch hinterlegte Profilbaender in genau der
    # alten Standardreihenfolge ablösen. Explizite Einstellungen und
    # bereits veraenderte Altleisten bleiben vollstaendig erhalten.
    for seite in ("Wechselgeld-Profile", "Shortcuts"):
        bereich = _KV_KOMPAKT_PREFIX + seite
        alt = stored.get(bereich)
        standard = base.get(bereich, [])
        if len(standard) != 5 or not isinstance(alt, list) or len(alt) != 5:
            continue
        alt_standard = [standard[i] for i in (3, 0, 1, 2, 4)]
        if all(isinstance(e, dict) and e.get("key") == neu.get("key")
               and all(e.get(k, neu.get(k)) == neu.get(k)
                       for k in ("label", "icon", "group", "size"))
               and e.get("show_text") is None and not e.get("hidden")
               for e, neu in zip(alt, alt_standard)):
            stored.pop(bereich)
    # ---- ALTSTRUKTUREN VERWERFEN (per Tab) ----
    # Ein gespeicherter Tab gilt nur, wenn er wenigstens EINEN Key der
    # aktuellen Modulstruktur enthält. Ein reiner Altbestand (nur
    # inzwischen entfernte Aktionen wie wws.ls_reexport) würde sonst
    # Band-Buttons ohne Funktion zeigen – die folgenden Filter
    # schrumpfen ihn ohnehin auf null Einträge.
    alle_keys = {e["key"] for eintraege in base.values() for e in eintraege}
    for tab, default in base.items():
        stored_keys = {e.get("key") for e in (stored.get(tab) or [])
                       if isinstance(e, dict)}
        if not (stored_keys & alle_keys):
            stored.pop(tab, None)
    # V20: alte Kunden-Bänder enthielten zahlreiche Detail- und Filterbefehle.
    # Wenn diese Keys noch in einer gespeicherten Konfiguration stehen, darf
    # ihre damalige Gruppierung (u. a. "Filter" und "Dokumente") nicht das
    # neue schlanke Standardband verzerren. Einmalig umsortieren, individuelle
    # Labels/Icons aber erhalten. Nach Speichern in V20 existieren die alten
    # Keys nicht mehr und weitere Nutzeranpassungen bleiben unangetastet.
    kundeneintraege = stored.get("Kunden")
    if isinstance(kundeneintraege, list):
        neue_kunden = {entry["key"] for entry in base.get("Kunden", [])}
        alte_kunden = {entry.get("key") for entry in kundeneintraege
                       if isinstance(entry, dict) and entry.get("key") != SEP_KEY}
        if alte_kunden - neue_kunden:
            alte_belegung = {entry.get("key"): entry for entry in kundeneintraege
                             if isinstance(entry, dict) and entry.get("key") in neue_kunden}
            bereinigt = []
            for standard in base["Kunden"]:
                bisher = alte_belegung.get(standard["key"]) or {}
                daten = dict(standard)
                for feld in ("label", "icon", "size"):
                    if bisher.get(feld):
                        daten[feld] = bisher[feld]
                if 'show_text' in bisher:
                    daten['show_text'] = bisher['show_text']
                bereinigt.append(daten)
            stored["Kunden"] = bereinigt

    # Kein zusätzliches Hauptband: Altbefehle konnten oben bereits auf die
    # tatsächlich zuständigen kompakten Unterseiten übernommen werden.
    stored.pop("Kassenverwaltung", None)
    # Zustands-Sichtbarkeit gehört zum BEFEHL (nicht zum Eintrag):
    # Nachschlage-Tabelle aus der Standard-Konfiguration.
    sichtbar_map = {e["key"]: e.get("sichtbar_key")
                    for default in base.values() for e in default}
    checked_map = {e["key"]: e.get("checked_key")
                   for default in base.values() for e in default}
    menu_map = {e["key"]: e.get("menu_key")
                for default in base.values() for e in default}
    icon_map = {e["key"]: e.get("icon")
                for default in base.values() for e in default}
    cfg = {}
    gemeinsam_aktiv = {"auftraege.email": "auftraege.email_aktiv",
                       "auftraege.drucken": "auftraege.drucken_aktiv",
                       "auftraege.workflow": "auftraege.workflow_aktiv",
                       "auftraege.pdf_export": "auftraege.pdf_export_aktiv"}
    def aktiviert(e):
        if e["key"] == "auftraege.lieferschein" and not e.get("sichtbar_key"):
            return "auftraege.standard_lieferschein_aktiv"
        return gemeinsam_aktiv.get(e["key"], e.get("enabled_key"))

    for tab, default in base.items():
        entries = []
        known = {e["key"] for e in default}
        saved = list(stored.get(tab) or [])
        # Den vorherigen Standard neben „Löschen“ migrieren. Individuell
        # umbenannte oder umsortierte Befehle behalten ihre Konfiguration.
        old_move = next((entry for entry in saved if isinstance(entry, dict)
                         and entry.get("key") == "auftraege.unternehmen_wechseln"
                         and entry.get("label") == "Unternehmen wechseln"
                         and entry.get("group") in (None, "Export & Belege")), None)
        updated = next((entry for entry in default
                        if entry["key"] == "auftraege.unternehmen_wechseln"), None)
        if updated and (old_move or not any(isinstance(entry, dict)
                and entry.get("key") == updated["key"] for entry in saved)):
            if old_move:
                saved.remove(old_move)
            delete_index = next((i for i, entry in enumerate(saved) if isinstance(entry, dict)
                                 and entry.get("key") == "auftraege.loeschen"), len(saved) - 1)
            saved.insert(delete_index + 1, {**(old_move or {}), **updated})
        for new_key, anchor in (("auftraege.bearbeiten", "auftraege.drucken"),
                                ("auftraege.e_rechnung_export", "auftraege.pdf_export")):
            new = next((entry for entry in default if entry["key"] == new_key), None)
            if new and not any(isinstance(entry, dict) and entry.get("key") == new_key for entry in saved):
                index = next((i for i, entry in enumerate(saved) if isinstance(entry, dict)
                              and entry.get("key") == anchor), None)
                if index is not None:
                    saved.insert(index + (new_key.endswith("_export")), new)
        for e in saved:
            try:
                if ist_sep(e):
                    # Trennstrich unverändert übernehmen (kein Katalog-Key)
                    entries.append({"key": SEP_KEY})
                    continue
                if e.get("key") in known:
                    # Icon-Migration: gespeicherte Konfigurationen aus
                    # Zeiten vor den neuen Katalog-Icons tragen veraltete
                    # oder kaputte Werte (z. B. einen GRUPPENNAMEN als
                    # Icon bei 'Erstellen'). Steht dort der VORGÄNGER-
                    # Standard oder ein ungültiger Name, heben wir auf
                    # den AKTUELLEN Standard an; eine bewusste Nutzer-
                    # Wahl (gültiger, abweichender Name) bleibt erhalten.
                    icon = e.get("icon") or icon_map.get(e["key"], "report")
                    std = icon_map.get(e["key"])
                    if std and icon != std and (
                            icon not in ICONS
                            or icon in _ICON_ALT.get(e["key"], ())):
                        icon = std
                    entries.append({"key": e["key"],
                                    "label": str(e.get("label") or e["key"]),
                                    "icon": icon,
                                    "size": e.get("size") or "large",
                                    "icon_std": _ICON_MAP.get(e["key"]),
                                    "group": ("Belegaktionen" if e.get("group") == "Sperren"
                                              and e["key"] in ("auftraege.storno", "auftraege.loeschen",
                                                               "auftraege.unternehmen_wechseln")
                                              else e.get("group"))
                                    or _HOME_GRUPPE.get(e["key"], "Aktionen"),
                                    "enabled_key": aktiviert(e),
                                    "sichtbar_key": e.get("sichtbar_key")
                                    or sichtbar_map.get(e["key"]),
                                    "show_text": e.get("show_text"),
                                    **({"hidden": bool(e.get("hidden"))} if tab.startswith(_KV_KOMPAKT_PREFIX) else {}),
                                    "checked_key": checked_map.get(e["key"]),
                                    "menu_key": menu_map.get(e["key"])})
            except AttributeError:
                continue
        # Neue (noch nicht gespeicherte) Aktionen ans Ende anhängen
        for e in default:
            if e["key"] not in {x["key"] for x in entries}:
                entries.append(e)
        if tab == "Aufträge":
            entries = _auftraege_standardgruppen(entries, default, zusammenfassen=True)
        cfg[tab] = entries
    # ---- ZUSAETZLICHE Tabs (nicht in der Standard-Konfiguration) ----
    # Bandlose Module (z. B. 'Dashboard') sind im Ribbon-Editor waehlbar
    # und koennen mit Aktionen befuellt werden. Ohne diese Ergaenzung
    # wurde ein gespeicherter 'Dashboard'-Eintrag beim Laden verworfen
    # (Bug: 'ich kann aufs Dashboard keine Ribbon-Elemente anlegen').
    # Valide sind nur registrierte Aktions-Keys + Trennstriche; die
    # Felder werden wie bei Standard-Tabs angereichert.
    home = _HOME_GRUPPE or _icon_map_und_home_bauen()
    for tab, stored_entries in stored.items():
        if tab in base or not isinstance(stored_entries, list):
            continue
        entries = []
        for e in stored_entries:
            try:
                if ist_sep(e):
                    entries.append({"key": SEP_KEY})
                    continue
                if isinstance(e, dict) and e.get("key") in alle_keys:
                    key = e["key"]
                    icon = e.get("icon") or icon_map.get(key, "report")
                    std = icon_map.get(key)
                    if std and icon != std and (
                            icon not in ICONS
                            or icon in _ICON_ALT.get(key, ())):
                        icon = std
                    entries.append({"key": key,
                                    "label": str(e.get("label") or key),
                                    "icon": icon,
                                    "size": e.get("size") or "large",
                                    "icon_std": _ICON_MAP.get(key),
                                    "group": e.get("group")
                                    or home.get(key, "Aktionen"),
                                    "enabled_key": aktiviert(e),
                                    "sichtbar_key": e.get("sichtbar_key")
                                    or sichtbar_map.get(key),
                                    "show_text": e.get("show_text"),
                                    "checked_key": checked_map.get(key)})
            except AttributeError:
                continue
        if entries:
            cfg[tab] = entries
    for tab, entries in cfg.items():
        if tab in ("Personal", "Mein Portal", "Übersicht", "Mitarbeiter", "Zeiterfassung", "Urlaub & Krankheit", "Dienstplan", "Abteilungen", "Lohnabrechnung", "Meldungen", "Personal-Einstellungen"):
            toggle_vorhanden = False
            bereinigt = []
            for entry in entries:
                if tab == "Übersicht" and entry.get("key") == "personal.portal_dashboard":
                    continue
                if entry.get("key") == "personal.management":
                    if toggle_vorhanden:
                        continue
                    toggle_vorhanden = True
                    entry.update(size="large", group="Ansicht")
                elif entry.get("group") == "Ansicht":
                    if entry.get("key") == "personal.portal_dashboard":
                        continue
                    entry["group"] = "Daten"
                bereinigt.append(entry)
            cfg[tab] = bereinigt
    return _kv_sizes(cfg)


def load_ribbon_tabs(settings):
    """Rückwärtskompatibilität: Die alte Einstellung 'ribbon_tabs'
    (früher: Tab-Sichtbarkeit im Ribbon-Editor) definiert seit dem
    Umbau NUR noch, ob ein Tab ein Band bekommt - nicht mehr, ob er
    sichtbar ist. Liefert {Tabtitel: bool} (True = Band zeigen).
    """
    return load_ribbon_baender(settings)


def load_ribbon_baender(settings):
    """Band-Zuordnung aus den Einstellungen ('ribbon_tabs':
    {Tabtitel: bool}, gepflegt im Ribbon-Editor-Baum: Häkchen = Tab
    bekommt ein Band). Nicht-boolsche Einträge werden verworfen; fehlende
    Tabs bekommen das Standard-Band (aus RIBBON_GROUPS). Wird von der
    App gegen die TITEL der tatsächlichen Shell-Tabs gematcht - unbekannte
    Einträge (Modul entfernt, Tippfehler) bleiben wirkungslos.
    """
    roh = settings.get("ribbon_tabs") if settings else None
    tabs = {}
    if isinstance(roh, dict):
        for t, band in roh.items():
            if isinstance(t, str) and isinstance(band, bool):
                tabs[t] = band
    return tabs


def load_ribbon_reihenfolge(settings):
    """Gespeicherte Tab-Reihenfolge laden ('ribbon_reihenfolge':
    [Tabtitel, ...]). Enthält sie nicht alle aktuellen Tabs (neues
    Modul, Umbenennung), werden fehlende am Ende ergänzt und unbekannte
    Einträge verworfen - übrig bleibt die natürliche Tab-Reihenfolge."""
    roh = settings.get("ribbon_reihenfolge") if settings else None
    if not isinstance(roh, list):
        return []
    reihenfolge=[t for t in roh if isinstance(t,str)]
    # Kommunikation war bei Altprofilen häufig als neu angehängter letzter
    # Tab gespeichert. Nur dessen Position migrieren, alle übrigen Tabs und
    # eine später ausdrücklich neu gespeicherte Anordnung erhalten.
    if "Warenwirtschaft" in reihenfolge and not settings.get("ribbon_kommunikation_position_v2"):
        reihenfolge=[t for t in reihenfolge if t!="Kommunikation"]
        reihenfolge.insert(reihenfolge.index("Warenwirtschaft")+1,"Kommunikation")
    return reihenfolge


def _std_baender_bestimmen(tabs):
    """Aktuellen Band-Zustand der Shell ablesen -> {Körper-Titel: bool}
    als Auto-Vorbelegung für die Ribbon-Editor-Häkchen (wenn nichts
    gespeichert ist). Ein Körper gilt als 'mit Band', wenn er einen
    nicht-leeren Standard-Eintrag hat und nicht bewusst abgewählt ist
    - bandlose Module (Dashboard, Kasse, Reports, Einstellungen) und
    das abgeschaffte KV-Band starten UNANGEHAKT, echte Band-Module und
    -Unterseiten ANGEHAKT."""
    aus = {}
    try:
        standard = _default_config()
        for i in range(tabs.count()):
            p = tabs._pages[i]
            koerper = dict(p["bodies"])
            if p.get("sub"):
                koerper.update({it["title"]: it["body"]
                                for it in p["sub"]["items"]})
            for titel, body in koerper.items():
                hat_band = (titel in standard
                            and bool(standard[titel])
                            and not body.get("band_aus"))
                aus[titel] = bool(hat_band)
    except Exception:
        pass
    return aus


# Diese Standardbefehle brauchen normale Rechnungs-/Auftragsbelege.
# Auch alte, individuell gespeicherte Ribbon-Konfigurationen erben den Schutz.
VERTRAGS_VORGANGSFREMDE = frozenset(
    "auftraege." + name for name in (
        "lieferschein", "bezahlt", "teilzahlung", "offen", "mahnung",
        "mahnung_storno", "eingangsmahnung", "bon_nachdruck", "bestellung_fertig",
        "bestellung_neu", "abo_abbuchen", "abo_abbrechen", "storno", "loeschen",
        "unternehmen_wechseln", "sammelrechnung", "e_rechnung_export",
    )
)
VERTRAGS_GEMEINSAM = {
    "auftraege.bearbeiten": "entwurf",
    "auftraege.drucken": "druck",
    "auftraege.pdf_export": "export",
    "auftraege.email": "mail",
}


def aktionssichtbarkeit(spec, actions):
    """Gemeinsame Kontextsichtbarkeit für Band und Überlaufmenüs."""
    key = spec.get("key", "")
    basis = actions.get(spec.get("sichtbar_key"))
    if key in VERTRAGS_VORGANGSFREMDE:
        normal = actions.get("auftraege.standard_belegaktionen_sichtbar")
        if normal is not None:
            return lambda: normal() and (basis is None or basis())
    elif key in VERTRAGS_GEMEINSAM:
        kontextsichtbarkeit = actions.get(key + "_kontext_sichtbar")
        if kontextsichtbarkeit is not None:
            return lambda: kontextsichtbarkeit() and (basis is None or basis())
    return basis


def A(label, icon, key, size="large", enabled_key=None, sichtbar_key=None, checked_key=None):
    """Eine Ribbon-Aktion: Label, Icon-Name, Aktions-Key ('@...' bzw.
    'modul.aktion'), size large|small, optional enabled_key (Funktion
    -> bool, die in refresh() den Button-Zustand steuert) und
    sichtbar_key (Funktion -> bool; False blendet den Button ganz aus,
    wenn die Aktion im aktuellen Zustand keinen Sinn ergibt - z. B.
    'Bezahlt' bei einer bereits bezahlten Bestellung)."""
    result = {"label": label, "icon": icon, "key": key, "size": size,
              "enabled_key": enabled_key, "sichtbar_key": sichtbar_key}
    if checked_key is not None:
        result["checked_key"] = checked_key
    return result


# ---------------------------------------------------------------------------
# Tabs und Gruppen (Keys werden von app.BelegApp._ribbon_actions aufgelöst)
# ---------------------------------------------------------------------------
RIBBON_GROUPS = {
    "Firma & Logo": [
        {"titel": "Firmenprofile", "aktionen": [
            A("Neues Profil", "plus", "firma.neu"),
            A("Bearbeiten", "edit", "firma.bearbeiten", enabled_key="firma.hat_auswahl"),
            A("Duplizieren", "copy", "firma.duplizieren", enabled_key="firma.hat_auswahl"),
            A("Unternehmen aktivieren", "check", "firma.aktivieren", enabled_key="firma.kann_aktivieren"),
            A("Speichern", "save", "firma.speichern", enabled_key="firma.bearbeitet"),
            A("Löschen", "trash", "firma.loeschen", enabled_key="firma.hat_auswahl"),
        ]},
    ],
    # Der vollständige Stammdaten-Designer benutzt ab jetzt ausschließlich
    # diesen kontextsensitiven Ribbon (Einstellungen → Daten).
    "Daten": [
        {"titel": "Eigenschaften", "aktionen": [
            A("Neue Eigenschaft", "plus", "daten.feld_neu"),
            A("Duplizieren", "edit", "daten.feld_duplizieren", size="small"),
            A("Entfernen", "trash", "daten.feld_entfernen", size="small"),
            A("Nach oben", "up", "daten.feld_hoch", size="small"),
            A("Nach unten", "down", "daten.feld_runter", size="small"),
            A("Übernehmen", "check", "daten.feld_uebernehmen", size="small"),
        ]},
        {"titel": "Stammdatenbereiche", "aktionen": [
            A("Neuer Bereich", "plus", "daten.bereich_neu"),
            A("Bereich umbenennen", "edit", "daten.bereich_umbenennen", size="small"),
            A("Bereich löschen", "trash", "daten.bereich_loeschen", size="small"),
        ]},
        {"titel": "Filter", "aktionen": [
            A("Filter hinzufügen", "plus", "daten.filter_neu"),
            A("Filter entfernen", "trash", "daten.filter_entfernen", size="small"),
        ]},
        {"titel": "Registerkarten", "aktionen": [
            A("Neues Register", "plus", "daten.tab_neu"),
            A("Register entfernen", "trash", "daten.tab_entfernen", size="small"),
            A("Register hoch", "up", "daten.tab_hoch", size="small"),
            A("Register runter", "down", "daten.tab_runter", size="small"),
        ]},
        {"titel": "Änderungen", "aktionen": [
            A("Speichern", "save", "daten.speichern"),
            A("Zurücksetzen", "undo", "daten.zuruecksetzen", size="small"),
        ]},
        {"titel": "Datenpflege", "aktionen": [
            A("Spaltenwerte löschen", "trash", "daten.spaltenwerte", size="small"),
            A("Alle Stammdaten löschen", "trash", "daten.datensaetze"),
            A("Alle Aufträge löschen", "trash", "daten.auftraege_loeschen", size="small"),
        ]},
    ],
    # Dashboard bewusst ohne Band: die Schnellzugriffe (+ Neue Rechnung,
    # + Neuer Kunde, Zur Kasse) bleiben als Original-Buttons auf der Seite.
    "Aufträge": [
        {"titel": "Neu", "aktionen": [
            A("Neues Dokument", "file_text", "auftraege.neues_dokument"),
            A("Neuer Auftrag", "cart", "auftraege.neue_bestellung"),
            A("Lieferschein", "truck", "auftraege.lieferschein",
              enabled_key="auftraege.standard_lieferschein_aktiv"),
        ]},
        {"titel": "Belegaktionen", "aktionen": [
            A("Bearbeiten", "edit", "auftraege.bearbeiten",
              sichtbar_key="auftraege.einzelbeleg_bearbeitbar"),
            A("Storno", "undo", "auftraege.storno",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.stornierbar_vorhanden"),
            A("Löschen", "trash", "auftraege.loeschen",
              size="small", enabled_key="auftraege.hat_auswahl"),
            A("Beleg verschieben", "file_move", "auftraege.unternehmen_wechseln",
              size="small", enabled_key="auftraege.kann_unternehmen_wechseln"),
        ]},
        {"titel": "Ausgabe", "aktionen": [
            A("Drucken", "print", "auftraege.drucken",
              enabled_key="auftraege.drucken_aktiv"),
            A("E-Mail", "send", "auftraege.email",
              enabled_key="auftraege.email_aktiv"),
            A("PDF exportieren", "file_text", "auftraege.pdf_export",
              enabled_key="auftraege.pdf_export_aktiv"),
            A("E-Rechnung", "file_text", "auftraege.e_rechnung_export",
              size="small", sichtbar_key="auftraege.e_rechnung_auswahl"),
            A("Bon nachdrucken", "print", "auftraege.bon_nachdruck",
              size="small", sichtbar_key="auftraege.bon_vorhanden",
              enabled_key="auftraege.bon_vorhanden"),
        ]},
        {"titel": "Zahlungen", "aktionen": [
            A("Bezahlt", "check", "auftraege.bezahlt",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.offen_vorhanden"),
            A("Teilzahlung", "euro", "auftraege.teilzahlung",
              size="small", enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.offen_vorhanden"),
            A("Offen", "clock", "auftraege.offen",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.nicht_offen_vorhanden"),
            A("Mahnung", "mail", "auftraege.mahnung",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.mahnbar_vorhanden"),
            A("Empfangene Mahnung", "mail", "auftraege.eingangsmahnung", size="small",
              sichtbar_key="auftraege.ist_kreditor"),
            A("Mahnung stornieren", "x_circle", "auftraege.mahnung_storno",
              size="small", enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.aktive_mahnung_vorhanden"),
            A("Sammelrechnung", "euro", "auftraege.sammelrechnung"),
        ]},
        {"titel": "Workflow", "aktionen": [
            A("Workflow", "play", "auftraege.workflow",
              enabled_key="auftraege.workflow_aktiv"),
        ]},
        {"titel": "Bestellungen", "aktionen": [
            A("Als fertig markieren", "check", "auftraege.bestellung_fertig",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.entwurf_auftrag_vorhanden"),
            A("Dokumente neu", "refresh", "auftraege.bestellung_neu",
              size="small", enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.bestellung_vorhanden"),
            A("Lieferung anlegen", "truck", "auftraege.lieferschein",
              size="small", enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.bestellung_vorhanden"),
        ]},
        {"titel": "Abonnements", "aktionen": [
            A("Aborechnungen erstellen", "gift", "auftraege.abo_abbuchen",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.abo_faellig_vorhanden"),
            A("Abo abbrechen", "x_circle", "auftraege.abo_abbrechen",
              enabled_key="auftraege.hat_auswahl",
              sichtbar_key="auftraege.abo_aktiv_vorhanden"),
        ]},
        {"titel": "Verknüpfungen", "aktionen": [
            A("Zugeordnete E-Mails", "mail", "auftraege.korrespondenz",
              size="small", enabled_key="auftraege.korrespondenz_aktiv"),
            A("Interne Mailanlagen", "paperclip", "auftraege.mailanlagen", size="small", enabled_key="auftraege.mailanlagen_aktiv"),
            A("Kunde öffnen", "user", "auftraege.kunde_oeffnen", size="small", enabled_key="auftraege.kunde_oeffnen_aktiv"),
        ]},
    ],
    "Dokumente & Vorlagen": [
        {"titel": "Typen", "aktionen": [
            A("Neuer Dokumenttyp", "file_text", "dokumente.neu_dokument"),
            A("Neue Auftragsart", "plus", "dokumente.neu_auftrag"),
            A("Bearbeiten", "edit", "dokumente.bearbeiten",
              enabled_key="dokumente.auswahl"),
            A("Duplizieren", "copy", "dokumente.duplizieren",
              size="small", enabled_key="dokumente.aenderbarer_typ"),
            A("Löschen", "trash", "dokumente.loeschen",
              size="small", enabled_key="dokumente.aenderbarer_typ"),
        ]},
        {"titel": "Vorlagen", "aktionen": [
            A("Designvorlagen", "sliders", "dokumente.design"),
            A("Ausgabetypen bearbeiten", "file_text", "dokumente.ausgabetypen"),
            A("Systemvorlagen bearbeiten", "lock", "dokumente.systembearbeitung",
              size="small"),
            A("Aktualisieren", "refresh", "dokumente.aktualisieren",
              size="small"),
        ]},
    ],
    "Kunden": [
        {"titel": "Kunden", "aktionen": [
            A("Neuer Kunde", "plus", "kunden.neu"),
            A("Kontaktieren", "mail", "kunden.kontaktieren", enabled_key="kunden.kontaktierbar"),
            A("Kundenpost", "mail", "kunden.korrespondenz", size="small", enabled_key="kunden.korrespondenz_aktiv"),
            A("Duplizieren", "copy", "kunden.duplizieren", size="small",
              enabled_key="kunden.kann_loeschen"),
            A("Löschen", "trash", "kunden.loeschen", size="small",
              enabled_key="kunden.kann_loeschen"),
        ]},
        {"titel": "Bank & SEPA", "aktionen": [
            A("SEPA-Mandat erstellen", "euro", "kunden.sepa",
              enabled_key="kunden.kann_loeschen"),
        ]},
        {"titel": "Verwaltung", "aktionen": [
            A("Archivieren / Wiederherstellen", "archive", "kunden.archivieren",
              enabled_key="kunden.kann_loeschen"),
        ]},
        {"titel": "Ansicht", "aktionen": [
            A("Erweitert", "layers", "kunden.ansicht_toggle", size="small",
              sichtbar_key="kunden.ansicht_verfuegbar",
              checked_key="kunden.ansicht_aktiv"),
        ]},
    ],
    # Unterseite 'Artikel' des Moduls Warenwirtschaft (Simpel-Modus;
    # früher ein eigener Haupttab 'Artikelverwaltung').
    "Artikel": [
        {"titel": "Artikel", "aktionen": [
            A("Artikel hinzufügen", "plus", "artikel.neu"),
            A("Speichern", "save", "artikel.speichern",
              enabled_key="artikel.kann_speichern",
              sichtbar_key="artikel.kann_speichern"),
            A("Löschen", "trash", "artikel.loeschen", size="small",
              enabled_key="artikel.kann_loeschen",
              sichtbar_key="artikel.kann_loeschen"),
            A("Aktualisieren", "clock", "artikel.refresh", size="small"),
        ]},
        {"titel": "Bild", "aktionen": [
            A("Bild wählen", "camera", "artikel.bild"),
            A("Bild entfernen", "trash", "artikel.bild_weg",
              size="small", enabled_key="artikel.bild_da"),
        ]},
        # 'Navigation' (NICHT 'Ansicht': dieser Titel ist für den
        # eingebetteten Simpel/Erweitert-Umschalter reserviert - sonst
        # schlösse der Gruppenname den Umschalter hier aus).
        {"titel": "Navigation", "aktionen": [
            A("Historie", "history", "artikel.historie", size="small"),
            A("Inventur", "boxes", "artikel.inventur", size="small"),
        ]},
    ],
    "Warenwirtschaft": [
        # Modul-Band: Buchungen öffnen ihre eigenen Fenster (statt
        # Untertabs); Bestand/Lagerorte laufen über die Unterseiten
        {"titel": "Buchungen", "aktionen": [
            A("Umlagerung", "swap", "wws.transfer"),
            A("Wareneingang", "box_in", "wws.eingang"),
            A("Warenausgang", "box_out", "wws.ausgang"),
        ]},
        {"titel": "Lieferscheine", "aktionen": [
            A("Erstellen", "truck", "wws.ls_erstellen"),
            A("Verwalten", "truck", "wws.ls_verwalten", size="small"),
        ]},
        {"titel": "Lager", "aktionen": [
            A("Mindestbestand", "lock", "wws.mindestbestand",
              enabled_key="wws.artikel_gewaehlt"),
            A("Etikett drucken", "print", "wws.etikett",
              enabled_key="wws.artikel_gewaehlt"),
            A("Artikelfoto", "bild", "wws.foto",
              enabled_key="wws.artikel_gewaehlt"),
            A("Aktualisieren", "clock", "wws.bestand_refresh",
              size="small"),
        ]},
    ],
    "Bestand": [
        # Erweitertes Band (Artikel/Lager/Einkauf/Struktur/Automatik/
        # Daten) – alle Aktionen öffnen eigene Dialoge
        # (ww_ribbon_dialoge.py). Bewusst OHNE Webhooks-Gruppe.
        {"titel": "Artikel", "aktionen": [
            A("Neu", "plus", "wws.artikel_neu"),
            A("Duplizieren", "copy", "wws.artikel_duplizieren",
              enabled_key="wws.artikel_gewaehlt"),
            A("Etikett", "print", "wws.etikett",
              enabled_key="wws.artikel_gewaehlt"),
            A("Preise", "price_tag", "wws.preise"),
            A("Mindestbestand", "lock", "wws.mindestbestand",
              size="small", enabled_key="wws.artikel_gewaehlt"),
            A("Aktualisieren", "clock", "wws.bestand_refresh",
              size="small"),
        ]},
        {"titel": "Lager", "aktionen": [
            A("Umbuchung", "swap", "wws.transfer"),
            A("Korrektur", "edit", "wws.korrektur"),
            A("Inventur", "inventur", "wws.inventur"),
            A("Charge/MHD", "charge", "wws.charge_mhd"),
            A("Historie", "uhr_hist", "wws.historie",
              enabled_key="wws.artikel_gewaehlt"),
        ]},
        {"titel": "Einkauf", "aktionen": [
            A("Bestellung", "cart", "wws.bestellung"),
            A("Bestellübersicht", "list", "wws.bestell_uebersicht"),
            A("Wareneingang", "box_in", "wws.eingang"),
            A("Lieferanten", "building", "wws.lieferanten"),
        ]},
        {"titel": "Struktur", "aktionen": [
            A("Bundle", "boxes", "wws.bundle"),
        ]},
        {"titel": "Automatik", "aktionen": [
            A("KI-Vorschläge", "chip", "wws.ki_vorschlaege"),
        ]},
        {"titel": "Daten", "aktionen": [
            A("Import", "import_box", "wws.import_csv"),
            A("Export", "export_box", "wws.export_csv"),
        ]},
    ],
    "Lagerorte": [
        {"titel": "Lagerorte", "aktionen": [
            A("Neu", "plus", "wws.ort_neu", size="small"),
            A("Details speichern", "save", "wws.ort_details",
              size="small"),
            A("Löschen", "trash", "wws.ort_loeschen", size="small"),
        ]},
        # Neue Buchungsgruppe: Die Buchungen hängen unmittelbar am
        # Lagerort (wo wird um-/ein-/ausgebucht) - vorher waren sie nur
        # im Modul-Band der Warenwirtschaft zu finden.
        {"titel": "Buchungen", "aktionen": [
            A("Umlagerung", "swap", "wws.transfer"),
            A("Wareneingang", "box_in", "wws.eingang"),
            A("Warenausgang", "box_out", "wws.ausgang"),
        ]},
        {"titel": "Navigation", "aktionen": [
            A("Lagerjournal", "history", "wws.journal_oeffnen"),
        ]},
    ],
    # Unterseite 'Lieferanten' (Komplex-Modus): eigenes Band - vorher
    # ohne jedes Ribbon. Die Seiten-Buttons (anlegen/bearbeiten/löschen)
    # liegen hier doppelt vor und werden von
    # BelegApp._hide_native_buttons_for() beim Ausklappen verborgen.
    "Lieferanten": [
        {"titel": "Lieferanten", "aktionen": [
            A("Neu", "plus", "lieferant.neu"),
            A("Kontaktieren", "mail", "lieferant.kontaktieren", enabled_key="lieferant.kontaktierbar"),
            A("Bearbeiten", "edit", "lieferant.bearbeiten",
              enabled_key="lieferant.gewaehlt"),
            A("Löschen", "trash", "lieferant.loeschen", size="small",
              enabled_key="lieferant.gewaehlt"),
            A("Aktualisieren", "clock", "lieferant.refresh",
              size="small"),
        ]},
        {"titel": "Einkauf", "aktionen": [
            A("Bestellung", "cart", "wws.bestellung"),
            A("Bestellübersicht", "list", "wws.bestell_uebersicht",
              size="small"),
        ]},
        {"titel": "Lieferung", "aktionen": [
            A("Lieferschein", "truck", "wws.ls_erstellen"),
            A("Verwalten", "list", "wws.ls_verwalten", size="small"),
        ]},
    ],
    "Umlagerung": [
        {"titel": "Umlagern", "aktionen": [
            A("Umlagerung buchen", "swap", "wws.transfer"),
            A("Aktualisieren", "clock", "wws.transfer_refresh",
              size="small"),
        ]},
    ],
    "Wareneingang": [
        {"titel": "Wareneingang", "aktionen": [
            A("Buchen", "box_in", "wws.eingang"),
        ]},
    ],
    "Warenausgang": [
        {"titel": "Warenausgang", "aktionen": [
            A("Buchen", "box_out", "wws.ausgang"),
        ]},
    ],
    "Lieferscheine": [
        {"titel": "Lieferscheine", "aktionen": [
            A("Erstellen", "truck", "wws.ls_erstellen"),
            A("Verwalten", "truck", "wws.ls_verwalten", size="small"),
        ]},
    ],
    "WWS-Reports": [
        {"titel": "Custom Reports", "aktionen": [
            # 'Anzeigen' fehlte im Band: Der Seiten-Button ist mit '_dyn'
            # markiert und wird beim ausgeklappten Band versteckt - ohne
            # Band-Gegenstück ließ sich der Report dort gar nicht mehr
            # ausführen.
            A("Anzeigen", "play", "wws.report_anzeigen",
              enabled_key="wws.report_gewaehlt"),
            A("Neuer Report", "plus", "wws.report_neu"),
            A("Report bearbeiten", "edit", "wws.report_bearbeiten",
              size="small", enabled_key="wws.report_gewaehlt"),
            A("Report löschen", "trash", "wws.report_loeschen",
              size="small", enabled_key="wws.report_gewaehlt"),
            A("Aktualisieren", "clock", "wws.reports_refresh",
              size="small"),
        ]},
        {"titel": "Navigation", "aktionen": [
            A("Lagerjournal", "history", "wws.journal_oeffnen"),
            A("Lagerorte", "pin", "wws.ort_oeffnen", size="small"),
        ]},
        {"titel": "Daten", "aktionen": [
            A("Import", "import_box", "wws.import_csv"),
            A("Export", "export_box", "wws.export_csv"),
        ]},
    ],
    "Lagerjournal": [
        {"titel": "Journal", "aktionen": [
            A("Aktualisieren", "clock", "wws.journal_refresh"),
            A("Filter zurücksetzen", "filter", "wws.journal_filter",
              size="small"),
        ]},
        {"titel": "Buchungen", "aktionen": [
            A("Wareneingang", "box_in", "wws.eingang"),
            A("Warenausgang", "box_out", "wws.ausgang"),
            A("Umlagerung", "swap", "wws.transfer", size="small"),
        ]},
        {"titel": "Navigation", "aktionen": [
            A("Lagerorte", "pin", "wws.ort_oeffnen"),
        ]},
    ],
    # Personal: jedes echte Unterregister besitzt ein an die Aufgaben
    # angepasstes Ribbon. Das Portal selbst nutzt eine untere Tab-Leiste.
    "Personal": [
        {"titel": "Mitarbeiterportal", "aktionen": [
            A("Übersicht", "user", "personal.portal_dashboard"),
            A("Dokumente", "file_text", "personal.portal_dokumente"),
            A("Anträge", "calendar", "personal.portal_antraege", size="small"),
            A("Wünsche", "flag", "personal.portal_wuensche", size="small"),
        ]},
        {"titel": "Arbeitszeit", "aktionen": [
            A("Kommen", "play", "personal.portal_kommen", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
            A("Pause / Weiter", "pause", "personal.portal_pause", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
            A("Gehen", "square", "personal.portal_gehen", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
        ]},
        {"titel": "Ansicht", "aktionen": [
            A("Management", "layers", "personal.management", size="small",
              sichtbar_key="personal.management_verfuegbar",
              checked_key="personal.management_aktiv"),
        ]},
    ],
    "Mein Portal": [
        {"titel": "Navigation", "aktionen": [
            A("Übersicht", "user", "personal.portal_dashboard"),
            A("Dokumente", "file_text", "personal.portal_dokumente"),
            A("Anträge", "calendar", "personal.portal_antraege", size="small"),
            A("Wünsche", "flag", "personal.portal_wuensche", size="small"),
        ]},
        {"titel": "Meine Aktionen", "aktionen": [
            A("Stundenzettel", "file_text", "personal.stundenzettel_portal", size="small"),
            A("Kommen", "play", "personal.portal_kommen", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
            A("Pause / Weiter", "pause", "personal.portal_pause", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
            A("Gehen", "square", "personal.portal_gehen", size="small",
              sichtbar_key="personal.portal_zeit_erlaubt"),
        ]},
        {"titel": "Ansicht", "aktionen": [
            A("Management", "layers", "personal.management", size="small",
              sichtbar_key="personal.management_verfuegbar",
              checked_key="personal.management_aktiv"),
        ]},
    ],
    "Übersicht": [
        {"titel": "Personal", "aktionen": [
            A("Mitarbeiterportal", "user", "personal.portal_dashboard"),
            A("Mitarbeiter", "users", "personal.ma_anzeigen", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
            A("Management", "layers", "personal.management", size="small",
              sichtbar_key="personal.management_verfuegbar",
              checked_key="personal.management_aktiv"),
        ]},
    ],
    "Mitarbeiter": [
        {"titel": "Mitarbeiter", "aktionen": [
            A("Neu", "plus", "personal.neu"),
            A("Bearbeiten", "edit", "personal.ma_bearbeiten", size="small",
              enabled_key="personal.ma_gewaehlt"),
            A("Konto zuweisen", "user", "personal.konto_zuweisen", size="small"),
            A("Urlaubskonto", "calendar", "personal.ma_urlaubskonto", size="small",
              enabled_key="personal.ma_gewaehlt"),
            A("Speichern", "save", "personal.speichern", size="small"),
            A("Löschen", "trash", "personal.loeschen", size="small"),
            A("Deaktivieren", "x_circle", "personal.toggle_aktiv", size="small"),
        ]},
        {"titel": "Ansicht", "aktionen": [
            A("Alle Unternehmen", "layers", "personal.toggle_alle_unternehmen", size="small",
              sichtbar_key="personal.vollzugriff",
              checked_key="personal.alle_unternehmen_aktiv"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
            A("Management", "layers", "personal.management", size="small",
              sichtbar_key="personal.management_verfuegbar",
              checked_key="personal.management_aktiv"),
        ]},
    ],
    "Zeiterfassung": [
        {"titel": "Zeitverwaltung", "aktionen": [
            A("Kommen", "play", "personal.zeit_kommen", size="small"),
            A("Gehen", "square", "personal.zeit_gehen", size="small"),
            A("Zeitbuchung", "plus", "personal.zeit_buchung"),
            A("Buchung löschen", "trash", "personal.zeit_buchung_loeschen", size="small"),
            A("Stundenzettel", "file_text", "personal.stundenzettel_management", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],
    "Abteilungen": [
        {"titel": "Organisation", "aktionen": [
            A("Abteilung anlegen", "plus", "personal.abt_neu",
              sichtbar_key="personal.vollzugriff"),
            A("Leitung zuweisen", "users", "personal.abt_leitung", size="small",
              sichtbar_key="personal.vollzugriff"),
            A("Abteilung löschen", "trash", "personal.abt_loeschen", size="small",
              sichtbar_key="personal.vollzugriff"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],
    "Urlaub & Krankheit": [
        {"titel": "Abwesenheiten", "aktionen": [
            A("Antrag stellen", "plus", "personal.urlaub_antrag"),
            A("Neuer Antrag", "plus", "personal.urlaub_neu", size="small"),
            A("Antrag bearbeiten", "edit", "personal.urlaub_bearbeiten", size="small"),
            A("Genehmigen", "check", "personal.urlaub_genehmigen", size="small"),
            A("Ablehnen", "x_circle", "personal.urlaub_ablehnen", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],
    "Dienstplan": [
        {"titel": "Kalender", "aktionen": [
            A("Vorherige Woche", "undo", "personal.plan_zurueck", size="small"),
            A("Diese Woche", "calendar", "personal.plan_heute"),
            A("Nächste Woche", "refresh", "personal.plan_weiter", size="small"),
        ]},
        {"titel": "Schichten", "aktionen": [
            A("Schicht bearbeiten", "edit", "personal.plan_schicht"),
            A("Woche kopieren", "copy", "personal.plan_woche_kopieren", size="small",
              sichtbar_key="personal.vollzugriff"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
        {"titel": "Wünsche", "aktionen": [
            A("Wunsch annehmen", "check", "personal.plan_wunsch_ok", size="small"),
            A("Wunsch ablehnen", "x_circle", "personal.plan_wunsch_no", size="small"),
        ]},
    ],
    "Lohnabrechnung": [
        {"titel": "Abrechnung", "aktionen": [
            A("Berechnen", "euro", "personal.lohn_berechnen"),
            A("Prüfen", "check", "personal.lohn_plausi", size="small"),
            A("Freigeben", "check", "personal.lohn_freigeben", size="small"),
            A("Abschließen", "lock", "personal.lohn_abschliessen", size="small"),
        ]},
        {"titel": "Exporte", "aktionen": [
            A("Abrechnung PDF", "file_text", "personal.lohn_pdf", size="small"),
            A("Überweisungsliste", "download", "personal.ueberweisungsliste", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],
    "Meldungen": [
        {"titel": "Meldewesen", "aktionen": [
            A("Anmeldungen erstellen", "plus", "personal.meldungen_anmeldungen"),
            A("Jahresmeldung", "calendar", "personal.meldungen_jahr", size="small"),
            A("CSV-Export", "download", "personal.meldungen_export", size="small"),
            A("ELStAM-Import", "upload", "personal.meldungen_import", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],
    "Personal-Einstellungen": [
        {"titel": "Personalparameter", "aktionen": [
            A("Parameter exportieren", "download", "personal.param_export", size="small"),
            A("Feiertag hinzufügen", "calendar", "personal.feiertag_neu", size="small"),
            A("Entgeltart hinzufügen", "plus", "personal.entgeltart_neu", size="small"),
            A("Aktualisieren", "clock", "personal.refresh", size="small"),
        ]},
    ],

    # Bewusst OHNE Band-Eintrag (Aktions-Buttons bleiben vollständig in
    # der Seite):
    # - "Kasse" (POS) – Touch-Fläche mit eigenen Zahl-/Warenkorb-Buttons
    # - "Kassenverwaltung" samt Unterseiten (Kasse & Abschluss,
    #   Sammelgruppen, Kartenterminals, Wechselgeld-Profile,
    #   Kassenbuch & Exporte, Shortcuts) – alle Befehle bleiben als
    #   Buttons in ihren Unterseiten; Alt-Einträge aus gespeicherten
    #   Konfigurationen entfernt load_ribbon_config beim Laden.
    # - "Reports" – Auswertungen steuern sich über die Seite selbst
    # - "Bondruck" samt Bon-Modi – Vorlagen-Buttons bleiben über dem
    #   Editor
    # - "Einstellungen" samt Unterseiten – Standard war/ist ohne Band;
    #   per Ribbon-Editor (Einstellungen → Ribbon) lassen sich den
    #   Seiten trotzdem Aktionen zuweisen.
}

ICON_BILD = ('<rect x="3" y="3" width="18" height="18" rx="2"/>'
             '<circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>')
ICONS["bild"] = ICON_BILD

# Umschalten zwischen Mitarbeiterportal und Management bleibt auch auf
# Management-Unterseiten verfügbar; der Check-Zustand ist sessionabhängig.
for _personal_seite in ("Personal", "Mein Portal", "Übersicht", "Mitarbeiter", "Zeiterfassung",
                         "Urlaub & Krankheit", "Dienstplan", "Abteilungen",
                         "Lohnabrechnung", "Meldungen", "Personal-Einstellungen"):
    _gruppen = RIBBON_GROUPS.get(_personal_seite)
    if _gruppen is not None:
        for _gruppe in list(_gruppen):
            _gruppe["aktionen"] = [a for a in _gruppe["aktionen"] if a.get("key") != "personal.management"]
            if _personal_seite == "Übersicht":
                _gruppe["aktionen"] = [a for a in _gruppe["aktionen"] if a.get("key") != "personal.portal_dashboard"]
            if _gruppe["titel"] == "Ansicht":
                _gruppe["aktionen"] = [a for a in _gruppe["aktionen"] if a.get("key") not in ("personal.management", "personal.portal_dashboard")]
                if not _gruppe["aktionen"]:
                    _gruppen.remove(_gruppe)
                else:
                    _gruppe["titel"] = "Daten"
        _gruppen.append({"titel": "Ansicht", "aktionen": [
            A("Management", "layers", "personal.management",
              sichtbar_key="personal.management_verfuegbar",
              checked_key="personal.management_aktiv"),
        ]})

RIBBON_GROUPS["Dokumente"] = RIBBON_GROUPS["Aufträge"]

from ui.kv_ribbon import kv_ribbon_gruppen
RIBBON_GROUPS.update(kv_ribbon_gruppen())
RIBBON_GROUPS["Kommunikation: Mailclient"] = [
    {"titel":"Nachrichten","aktionen":[
        A("Verfassen","plus","mail.neu",enabled_key="mail.can_new"),
        A("Aktualisieren","refresh","mail.aktualisieren",enabled_key="mail.can_read"),
        A("Antworten","undo","mail.antwort",enabled_key="mail.can_reply"),
        A("Allen antworten","mail","mail.antwort_all",enabled_key="mail.can_reply"),
        A("Weiterleiten","send","mail.weiterleiten",enabled_key="mail.can_reply"),
        A("Entwurf bearbeiten","edit","mail.entwurf",enabled_key="mail.can_edit")]},
    {"titel":"Verwalten","aktionen":[
        A("Gelesen/Ungelesen","check","mail.gelesen",size="small",enabled_key="mail.can_seen"),
        A("Markieren","star","mail.markieren",size="small",enabled_key="mail.can_mutate"),
        A("Archiv","archive","mail.archiv",enabled_key="mail.can_mutate"),
        A("Spam","archive","mail.spam",size="small",enabled_key="mail.can_mutate"),
        A("Verschieben","folder","mail.verschieben",enabled_key="mail.can_mutate"),
        A("Papierkorb","trash","mail.papierkorb",enabled_key="mail.can_mutate"),
        A("Vorgang zuordnen","link","mail.zuordnen",enabled_key="mail.can_link"),
        A("Als Anhang","paperclip","mail.als_anhang",enabled_key="mail.can_attach"),
        dict(A("Kopieren","folder","mail.copy",size="small",enabled_key="mail.can_mutate"),hidden=True),
        dict(A("Endgültig löschen","trash","mail.delete_trash",size="small",enabled_key="mail.can_delete"),hidden=True)]},
    {"titel":"Extras","aktionen":[
        dict(A("Adressbuch","user","mail.contacts",size="small",enabled_key="mail.can_settings"),hidden=True),
        dict(A("Kalender","calendar","mail.calendar",size="small",enabled_key="mail.can_view"),hidden=True),
        dict(A("Schlüssel und Zertifikate","lock","mail.keys",size="small",enabled_key="mail.can_keys"),hidden=True),
        dict(A("Offline abrufen","download","mail.sync",size="small",enabled_key="mail.can_sync"),hidden=True)]}
]


# Standard-Gruppenzuordnung (nach vollständigem Aufbau von RIBBON_GROUPS)
_home_gruppe_map_bauen()
_icon_map_bauen()

# VORGÄNGER-Standard-Icons je Befehls-Key (vor Erweiterung des Katalogs):
# Diese gespeicherten Werte werden beim Laden auf den AKTUELLEN Standard
# gehoben (Icon-Auffrischung: truck für Lieferscheine, send für E-Mail).
# Mengen, weil ein Key je Kontext unterschiedliche Vorgänger hatte
# (z. B. 'Lieferschein' groß = box_out, 'Lieferung anlegen' klein =
# box_in). Gültige, davon abweichende Namen gelten als bewusste
# Nutzer-Wahl und bleiben unangetastet.
_ICON_ALT = {
    "wws.ls_erstellen": {"report", "Dokumente & Vorlagen"},
    "wws.ls_verwalten": {"list"},
    "auftraege.lieferschein": {"box_out", "box_in"},
    "auftraege.email": {"mail"},
}


# Band-Eintrag 'Ansicht' des Moduls Warenwirtschaft: Umschalter zwischen
# 'Simpel' (nur die Artikelverwaltung - früher ein eigener Tab) und
# 'Erweitert' (gesamtes Modul). Die Gruppe wird in JEDEM Bandkörper des
# Moduls ergänzt (RibbonShell._ansicht_gruppe_einbetten), damit von
# jeder Unterseite aus umgeschaltet werden kann; genau einer der beiden
# Buttons ist je Modus sichtbar.
ANSICHT_GRUPPE = {
    "titel": "Ansicht",
    "aktionen": [
        A("Simpel", "list", "wws.ansicht_simpel",
          sichtbar_key="wws.zeige_simpel"),
        A("Erweitert", "layers", "wws.ansicht_erweitert",
          enabled_key="wws.erweitert_darf",
          sichtbar_key="wws.zeige_erweitert"),
    ],
}


# Bandhöhe: kompakt per Einstellung ('ribbon_hoehe': 'kompakt')
BAND_HOEHE = {"normal": 88, "kompakt": 76}
BTN_GROSS = {"normal": (54, 58, 24), "kompakt": (48, 48, 20)}   # minW, minH, Icon
# Platzbedarf je Klein-Button-Zeile bzw. Gruppentitel (Bandhöhen-Formel)
SMALL_ZEILE = {"normal": 28, "kompakt": 22}
# Klein-Buttons werden je Gruppe höchstens so oft untereinander gestapelt;
# alles darüber bricht in eine zweite Spalte um (Excel-Verhalten). Nur so
# bleibt die einheitliche Bandhöhe niedrig, statt sich nach dem höchsten
# Stapel zu richten.
SMALL_SPALTE = 2
LABEL_H = 16
# Gruppentitel + Abstand Zeile->Titel + Rand oben/unten des Gruppen-Frames
LABEL_RAUM = 8
BAND_MAX = 148          	 # Obergrenze, damit das Band nie zur Wand wird


def _band_sollhoehe(spec, mode, mindest=None, maximum=None):
    """Nötige Bandhöhe für eine Gruppen-Spezifikation: die höchste
    Gruppe bestimmt (Groß-Button ODER Stapel der Klein-Buttons, plus
    Gruppentitel und Ränder). So bleibt das Band auch bei nutzer-
    konfigurierten Aktionen vollständig sichtbar - ohne Leerraum,
    weil die Höhe direkt aus dem Inhalt gerechnet wird.

    ``mindest``/``maximum`` (Pixel) kommen aus dem UI-Layout des
    Designers und ersetzen die Modus-Festwerte ``BAND_HOEHE``/``BAND_MAX``.
    Der Inhalt gewinnt IMMER gegenüber dem Minimum - das Band darf nie
    scrollen (Anforderung: ganze Bandbreite sichtbar)."""
    boden = mindest if isinstance(mindest, int) and mindest > 0 \
        else BAND_HOEHE.get(mode, 96)
    oben = maximum if isinstance(maximum, int) and maximum > 0 else BAND_MAX
    oben = max(oben, boden)          # Höchstgrenze nie unter dem Boden
    gross_h = BTN_GROSS.get(mode, (58, 78, 32))[1]
    zeile = SMALL_ZEILE.get(mode, 26)
    needed = 0
    for gruppe in spec or []:
        n_small = sum(1 for a in gruppe.get("aktionen", [])
                      if a.get("size", "large") != "large")
        n_large = len(gruppe.get("aktionen", [])) - n_small
        zeilen = min(n_small, SMALL_SPALTE)
        h = (gross_h if n_large else 0)
        h = max(h, zeilen * zeile)
        h += LABEL_H + LABEL_RAUM
        needed = max(needed, h)
    return min(max(needed, boden), oben)


class RibbonShell(TabShellPagesMixin, QWidget):
    """Top-Ribbon als Ersatz für QTabWidget (kompatible API)."""

    currentChanged = Signal(int)
    subpage_changed = Signal(str,str)
    band_visible_changed = Signal(bool)
    company_changed = Signal(str)
    logout_requested = Signal()
    sperren_requested = Signal()
    global_search = Signal(str)

    def __init__(self, parent=None, *, presentation_preferences=None, persist_presentation=True):
        super().__init__(parent)
        self._presentation_preferences = presentation_preferences
        self._persist_presentation = persist_presentation
        self._pages = []            # [{widget,title,btn,visible,bodies,…}]
        self._current = -1
        self._current_sub = None
        self._collapsed = False
        self._band_sichtbar = False   # letzter emittierter Band-Zustand
        self._group_override = {}   # Gruppentitel -> bool
        self._group_frames = []     # (frame, gruppentitel)
        self._separatoren = []      # (sep, links, rechts)
        self._band_groesse = "normal"   # 'normal' | 'kompakt'
        # Bandhöhe aus dem UI-Layout des Designers: freier Pixel-Wert
        # (None = die Modus-Festwerte BAND_HOEHE/BAND_MAX gelten).
        self._band_mindest = None
        self._band_max_hoehe = None
        self._redundanz_an = True   # redundante Aktionen im Band ausblenden?
        self._actions = {}          # key -> Slot (per finalize gesetzt)
        self._buttons = []          # (btn, spec, slot, enabled_fn)
        self._sichtbar_buttons = []  # (btn, fn) – Zustands-Sichtbarkeit
        self._redundant_buttons = []  # (btn, key) – red. Aktionen je Klappeffekt
        # Entprellter Zustands-Refresh: Auswahl-/Status-Signale der
        # Seiten feuern hier gebündelt ein (einmal pro Eventloop-Loop),
        # statt die Band-Buttons per Poll-Timer abzufragen.
        self._refresh_nachziehen = QTimer(self)
        self._refresh_nachziehen.setSingleShot(True)
        self._refresh_nachziehen.setInterval(0)
        self._refresh_nachziehen.timeout.connect(self.refresh)
        # Entprellte Neumessung der Bandhöhe (Stylesheet-/Fontwechsel
        # liefert eine Serie von Events - einmal nachziehen genügt).
        self._band_messen = QTimer(self)
        self._band_messen.setSingleShot(True)
        self._band_messen.setInterval(0)
        self._band_messen.timeout.connect(lambda: self.bandhoehe_anpassen(nur_aktiv=True))
        self._window_buttons = None # Frameless: (btn_min, btn_max, btn_close)
        self._drag_pos = None       # Frameless: Fenster verschieben
        self._frameless = False
        self._is_windows = _IS_WINDOWS
        self._is_mac = _IS_MAC

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------------- Topbar (schlank; Sidebar-Topbar unberührt) ---
        self.topbar = QFrame()
        # Eigener Object-Name (nicht 'topbar'): die gemeinsame QSS-Regel
        # zieht sonst eine Trennlinie zwischen Titel- und Tab-Leiste.
        self.topbar.setObjectName("ribbonTopbar")
        self.topbar.setFixedHeight(40)
        th = QHBoxLayout(self.topbar)
        th.setContentsMargins(14, 2, 8, 2)
        th.setSpacing(10)

        # Marke: Logo + Schriftzug in derselben Zeile wie der Seitentitel
        self.brand_mark = QLabel()
        self.brand_mark.setObjectName("ribbonBrand")
        _bpm = app_icon().pixmap(20, 20)
        if not _bpm.isNull():
            self.brand_mark.setPixmap(_bpm)
        self.brand_mark.setToolTip("FelxiSuite Lite")
        th.addWidget(self.brand_mark)
        self.brand_name = QLabel("FelxiSuite Lite")
        self.brand_name.setObjectName("ribbonBrandName")
        from ui.fenster_titelaktionen import marke_verbinden
        marke_verbinden(self.brand_mark, self.brand_name)
        th.addWidget(self.brand_name)
        th.addSpacing(10)

        # Modul-Titel/Untertitel entfallen im Ribbon (wirkt klobig);
        # die QLabel-Attribute bleiben als Datenhalter erhalten (z. B.
        # Firmennamen-Tooltip in set_company_label) - in einem nie
        # sichtbaren Host-Widget, damit setVisible() sie nie zeigt.
        self._crumb_host = QWidget()
        self._crumb_host.setVisible(False)
        tcol = QVBoxLayout(self._crumb_host)
        tcol.setContentsMargins(0, 0, 0, 0)
        tcol.setSpacing(0)
        self.lbl_title = QLabel("")
        self.lbl_title.setObjectName("crumbTitle")
        self.lbl_sub = QLabel("")
        self.lbl_sub.setObjectName("crumbSub")
        tcol.addWidget(self.lbl_title)
        tcol.addWidget(self.lbl_sub)
        th.addStretch()

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("globalSearch")
        self.search_edit.setPlaceholderText(
            "Globale Suche (Belege, Kunden, Artikel) – EINGABE")
        # Komprimierbar statt fix (300): schmalere Fenster dürfen die
        # Suche verkleinern, bevor sie ganz ausgeblendet wird
        self.search_edit.setMinimumWidth(140)
        self.search_edit.setMaximumWidth(320)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip(
            "Sucht in Belegen, Kunden und Artikelstamm. "
            "Mit EINGABE starten.")
        self.search_edit.returnPressed.connect(
            lambda: self.global_search.emit(self.search_edit.text().strip()))
        th.addWidget(self.search_edit)

        self.company_pick = QComboBox()
        self.company_pick.setObjectName("companyPick")
        self.company_pick.setMaxVisibleItems(12)
        # Grundbreite nach ~12 Zeichen: typische Firmennamen sind ganz
        # lesbar (die alte Einstellung '4' schnitt sie ab); Elide +
        # Tooltip fangen Ausnahmen ab, ohne die schmale Topbar zu sprengen
        self.company_pick.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.company_pick.setMinimumContentsLength(12)
        self.company_pick.currentTextChanged.connect(self.company_changed)
        self.company_pick.currentTextChanged.connect(
            self.company_pick.setToolTip)
        th.addWidget(self.company_pick)

        self.user_btn = QFrame()
        self.user_btn.setObjectName("userBtn")
        self.user_btn.setCursor(Qt.PointingHandCursor)
        self.user_btn.setToolTip("Benutzermenü")
        uh = QHBoxLayout(self.user_btn)
        uh.setContentsMargins(8, 2, 10, 2)
        uh.setSpacing(9)
        self.user_avatar = QLabel()
        self.user_avatar.setFixedSize(28, 28)
        self.user_avatar.setAlignment(Qt.AlignCenter)
        uh.addWidget(self.user_avatar)
        ucol = QVBoxLayout()
        ucol.setSpacing(0)
        self.user_name_lbl = QLabel("")
        _uf = QFont()
        _uf.setPointSize(9)
        _uf.setBold(True)
        self.user_name_lbl.setFont(_uf)
        self.user_role_lbl = QLabel("")
        _ur = QFont()
        _ur.setPointSize(7)
        self.user_role_lbl.setFont(_ur)
        self.user_role_lbl.setStyleSheet(f"color: {TEXT_DIM};")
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

        # ---------------- Fenster-Buttons (nur Frameless-Modus) ----------------
        # macOS nativ: Abstandshalter für die echten Ampel-Buttons
        self.mac_spacer = QWidget()
        self.mac_spacer.setFixedWidth(64)
        self.mac_spacer.setVisible(False)
        th.addWidget(self.mac_spacer)
        self.btn_win_min = QPushButton("\u2013")     # –
        self.btn_win_min.setObjectName("winBtn")
        self.btn_win_max = QPushButton("\u25a1")     # □
        self.btn_win_max.setObjectName("winBtn")
        self.btn_win_close = QPushButton("\u2715")   # ✕
        self.btn_win_close.setObjectName("winBtn")
        self.btn_win_close.setProperty("close", True)
        for b in (self.btn_win_min, self.btn_win_max, self.btn_win_close):
            b.setFixedSize(44, 32)
            b.setCursor(Qt.PointingHandCursor)
            b.setVisible(False)     # per set_frameless() einblenden
        self.btn_win_min.clicked.connect(
            lambda: self.window().showMinimized())
        self.btn_win_max.clicked.connect(self._toggle_max_restore)
        self.btn_win_close.clicked.connect(lambda: self.window().close())
        self._window_buttons = (self.btn_win_min, self.btn_win_max,
                                self.btn_win_close)
        th.addWidget(self.btn_win_min)
        th.addWidget(self.btn_win_max)
        th.addWidget(self.btn_win_close)
        self.native_caption_spacer = QWidget()
        self.native_caption_spacer.setFixedWidth(0)
        self.native_caption_spacer.hide()
        th.addWidget(self.native_caption_spacer)
        root.addWidget(self.topbar)

        # ---------------- Ribbon-Tab-Leiste ----------------
        self.tabbar = QFrame()
        self.tabbar.setObjectName("ribbonTabBar")
        self.tabbar.setFixedHeight(36)
        tb = QHBoxLayout(self.tabbar)
        tb.setContentsMargins(8, 1, 8, 1)
        tb.setSpacing(2)

        self.btn_file = QPushButton("Datei")
        self.btn_file.setObjectName("FileTab")
        self.btn_file.setFixedHeight(32)
        self.btn_file.setCursor(Qt.PointingHandCursor)
        self.menu_file = QMenu(self.btn_file)
        from ui.ticket_bell import ticket_menu_einrichten
        self.menu_tickets = ticket_menu_einrichten(
            self.menu_file, self.ticket_bell, self._open_support_ticket)
        self.act_support_ticket = self.ticket_bell.act_support_ticket
        self.act_einstellungen = self.menu_file.addAction(
            "Einstellungen öffnen")
        self.act_einstellungen.triggered.connect(self._open_settings)
        self.act_glas_arbeitsflaeche = self.menu_file.addAction("Bildschirmfüllend mit Glas\tF11")
        self.act_glas_arbeitsflaeche.setVisible(False)
        self.act_glas_arbeitsflaeche.triggered.connect(self._glas_arbeitsflaeche_umschalten)
        self.menu_file.aboutToShow.connect(self._glas_arbeitsflaeche_menu)
        self.menu_file.addSeparator()
        self.menu_file.addAction(
            "Anwendung sperren", lambda: self.sperren_requested.emit())
        self.menu_file.addAction(
            "Abmelden", lambda: self.logout_requested.emit())
        self.btn_file.setMenu(self.menu_file)
        tb.addWidget(self.btn_file)

        self.btn_collapse = QPushButton()
        self.btn_collapse.setObjectName("RibbonCollapse")
        self.btn_collapse.setFixedSize(28, 28)
        self.btn_collapse.setCursor(Qt.PointingHandCursor)
        self.btn_collapse.setToolTip("Volles Menüband / Symbolleiste")
        self.btn_collapse.clicked.connect(self.toggle_ribbon)
        from ui.responsive_ribbon import presentation
        update_ribbon_toggle_icon(self.btn_collapse, presentation(self) == "klassisch")
        # Echte Tabbreiten statt gleichmäßig verteilten Mini-Tabs:
        # Bei Platzmangel bleibt der ganze Text erhalten und die Leiste
        # kann mit den Pfeilen bewegt werden (kein vorschnelles „...“).
        self.tabs_links = QPushButton("‹")
        self.tabs_rechts = QPushButton("›")
        for arrow in (self.tabs_links, self.tabs_rechts):
            arrow.setObjectName("ribbonTabArrow")
            arrow.setFixedWidth(20)
            arrow.setToolTip("Weitere Register anzeigen")
            arrow.hide()
        self.tabs_scroll = QScrollArea(self.tabbar)
        self.tabs_scroll.setObjectName("ribbonTabsScroll")
        self.tabs_scroll.setFrameShape(QFrame.NoFrame)
        self.tabs_scroll.setWidgetResizable(False)
        self.tabs_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tabs_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tabs_scroll.viewport().setObjectName("ribbonTabsViewport")
        # Die globale ScrollArea-Regel gibt Inhalts-Widgets die hellere
        # Panel-Farbe. Bei der Ribbon-Navigation soll dagegen überall
        # der Hintergrund der Tab-Leiste durchscheinen (auch bei Themes).
        self.tabs_scroll.setStyleSheet("""
            QScrollArea#ribbonTabsScroll { border: none; background: transparent; }
            QScrollArea#ribbonTabsScroll > QWidget#ribbonTabsViewport {
                background: transparent;
            }
            QWidget#ribbonTabsContainer { background: transparent; }
        """)
        self.tabs_container = QWidget()
        self.tabs_container.setObjectName("ribbonTabsContainer")
        self.tabs_container.setFixedHeight(36)
        self.tabs_layout = QHBoxLayout(self.tabs_container)
        self.tabs_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs_layout.setSpacing(1)
        self.tabs_scroll.setWidget(self.tabs_container)
        self.tabs_scroll.setMinimumWidth(1)
        self.tabs_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.tabs_scroll.setFixedHeight(37)
        self.tabs_links.clicked.connect(lambda: self._tabs_scrollen(-190))
        self.tabs_rechts.clicked.connect(lambda: self._tabs_scrollen(190))
        self.tabs_scroll.horizontalScrollBar().valueChanged.connect(
            lambda *_: self._tabs_pfeile_aktualisieren())
        tb.addWidget(self.tabs_links)
        tb.addWidget(self.tabs_scroll, 1)
        tb.addWidget(self.tabs_rechts)
        tb.addWidget(self.btn_collapse)
        root.addWidget(self.tabbar)
        self._tabs_messen = QTimer(self)
        self._tabs_messen.setSingleShot(True)
        self._tabs_messen.setInterval(0)
        self._tabs_messen.timeout.connect(self._tabbreiten_anpassen)

        # ---------------- Inhalt: Unterseiten-Sidebar + Seite ----------------
        self.content_row = QHBoxLayout()
        self.content_row.setContentsMargins(0, 0, 0, 0)
        # Die Seitenfläche besitzt ihren eigenen symmetrischen Rand.
        # Das Navigationslayout darf links keinen zweiten Rand addieren.
        self.content_row.setSpacing(NAV_ABSTAND_INHALT)

        # Kompakte Unterseiten-Navigation (wie im Sidebar-Modus)
        self.sub_sidebar = QFrame()
        self.sub_sidebar.setObjectName("subSidebar")
        self.sub_sidebar.setFixedWidth(210)
        self.sub_lay = QVBoxLayout(self.sub_sidebar)
        self.sub_lay.setContentsMargins(*([NAV_RAND] * 4))
        self.sub_lay.setSpacing(NAV_ZEILENABSTAND)
        self.sub_lay.addStretch(1)
        self.sub_sidebar.setVisible(False)

        self.btn_back_item = QPushButton(" Zurück")
        self.btn_back_item.setObjectName("navItem")
        self.btn_back_item.setProperty("back", True)
        self.btn_back_item.setIcon(svg_icon('<path d="M15 18l-6-6 6-6"/>'))
        self.btn_back_item.setIconSize(QSize(16, 16))
        self.btn_back_item.setCursor(Qt.PointingHandCursor)
        self.btn_back_item.clicked.connect(self._exit_sub_mode)
        self.btn_back = self.btn_back_item   # Alias für Bestandscode

        self.stack = QStackedWidget()
        self.content_row.addWidget(self.sub_sidebar)
        # Kommandoleiste der Kassenverwaltung beginnt mit der Inhaltskante,
        # nicht ueber der Unterseiten-Navigation.
        content_column = QVBoxLayout()
        content_column.setContentsMargins(0, 0, 0, 0)
        content_column.setSpacing(0)
        from ui.compact_commands import CompactCommandRibbon
        self.kassen_command_ribbon = CompactCommandRibbon(self)
        self.kassen_command_ribbon.row.setContentsMargins(0, 2, 8, 2)
        content_column.addWidget(self.kassen_command_ribbon)
        content_column.addWidget(self.stack, 1)
        self.content_row.addLayout(content_column, 1)
        self.content_row.addWidget(self.ticket_bell.antwortbereich)

        self.body_stack = QStackedWidget()
        root.addWidget(self.body_stack)

        # Sichtbare Kante zwischen Band und Seitenfläche (1px #3c3c3c).
        # Bandkörper, Unterseiten-Sidebar und der gescrollte Seiteninhalt
        # tragen dieselbe Flächenfarbe (#252526); ohne Trennlinie
        # verschmilzt das Band auf Seiten MIT Sidebar mit dem
        # darunterliegenden Fenster - auf Seiten ohne Sidebar dagegen
        # trennte bisher nur der Farbwechsel auf #1e1e1e (inkonsistente
        # Kante, je nach Tab unterschiedlich). Die Linie folgt der
        # Sichtbarkeit des Bandkörpers (siehe _update_body_visible).
        self.band_kante = QFrame()
        self.band_kante.setObjectName("ribbonBandKante")
        self.band_kante.setFixedHeight(1)
        root.addWidget(self.band_kante)

        root.addLayout(self.content_row, 1)

        # TSE-Hinweis + Kassen-Status stehen in der Statusleiste des
        # Hauptfensters (Zeile mit 'Ansicht: …', s. app.py) – hier
        # unten keine eigene Fußleiste mehr.

        # Maus-Events der Topbar für Frameless-Drag abfangen
        self.topbar.installEventFilter(self)
        self.topbar.mousePressEvent = self._topbar_mouse_press
        self.topbar.mouseMoveEvent = self._topbar_mouse_move
        self.topbar.mouseReleaseEvent = self._topbar_mouse_release
        self.topbar.mouseDoubleClickEvent = self._topbar_double_click
        self._fit_topbar()

    # ------------------------------------------------------------- Bandkörper
    def _make_body(self, titel, fallback=None):
        """Bandkörper-Spezifikation für eine (Unter-)Seite bauen."""
        spec = RIBBON_GROUPS.get(titel)
        if spec is None and fallback:
            spec = RIBBON_GROUPS.get(fallback, [])
        spec = spec or []
        # Ein festes Band ist kein Scrollbereich: ScrollBarAlwaysOff
        # blendet bei QScrollArea lediglich die Leisten aus, blockiert aber
        # weder Mausrad noch Fokus-Scrollen. Breite Befehle kommen ins Menü.
        band = QFrame()
        band.setObjectName("ribbonBody")
        band.setFrameShape(QFrame.NoFrame)
        from ui.responsive_ribbon import presentation
        band.setFixedHeight(
            _band_sollhoehe(spec, self._band_groesse,
                            self._band_mindest, self._band_max_hoehe)
            if presentation(self) == 'klassisch' else self._band_boden())
        band.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        lay = QHBoxLayout(band)
        lay.setSizeConstraint(QLayout.SetNoConstraint)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(2)
        return {"scroll": band, "lay": lay, "spec": spec, "standard_spec": spec}

    def _make_group(self, gruppe, actions):
        """Eine Gruppe (Buttons + Gruppentitel) als Frame bauen."""
        frame = QFrame()
        frame.setObjectName("ribbonGroup")
        v = QVBoxLayout(frame)
        v.setContentsMargins(6, 4, 6, 2)
        v.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(4)
        smalls = []
        for spec in gruppe["aktionen"]:
            if ist_sep(spec):
                # Nutzer-Trennstrich (Ribbon-Editor): 2px-Linie in
                # AKZENTFARBE mitten in der Button-Reihe - deutlich
                # sichtbar und vom blassen Standard-Gruppentrenner
                # unterscheidbar. Kennzeichnung (None, None): die
                # Aufräum-Logik behandelt Gruppen-Trenner anders (dort
                # zählen die Nachbar-GRUPPEN; hier regelt die Sichtbar-
                # keit der eigenen Gruppe die Linie).
                sep = QFrame()
                sep.setObjectName("RibbonUserSep")
                sep.setFixedWidth(2)
                row.addWidget(sep)
                self._separatoren.append((sep, None, None))
                continue
            large = spec.get("size", "large") == "large"
            slot = None if spec.get("server_unavailable") else actions.get(spec["key"])
            # Auch eine alte benutzerdefinierte Ribbon-Konfiguration
            # darf diese bestandsunabhängigen Funktionen nicht an eine
            # Artikelauswahl binden.
            unabhaengig = spec["key"] in UNABHAENGIGE_WWS_AKTIONEN and not spec.get("server_guarded")
            enabled_fn = (None if unabhaengig else
                          actions.get(spec.get("enabled_key"))
                          if spec.get("enabled_key") else None)
            from ui.compact_commands import CommandButton
            btn = CommandButton()
            btn.setObjectName("ribbonBtn")
            if spec.get("server_guarded"):btn.setProperty("serverGuarded",True)
            btn.setText(spec["label"].replace("&", "&&"))
            if spec.get("key") == "dokumente.systembearbeitung" or spec.get("checked_key"):
                btn.setCheckable(True)
            # Icons kleiner (24 statt 32 / 14 statt 16) und mehrfarbig:
            # jeder Befehl trägt seine Akzentfarbe (ICON_AKZENT).
            px = (24 if self._band_groesse == "normal" else 20) if large else 14
            farbe = ICON_AKZENT.get(spec["icon"], TEXT)
            btn.setIcon(svg_icon(ICONS.get(spec["icon"], ICONS["_default"]),
                                 farbe, px))
            btn.setIconSize(QSize(px, px))
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if large
                                   else Qt.ToolButtonTextBesideIcon)
            btn.setCursor(Qt.PointingHandCursor)
            textbreite = btn.fontMetrics().horizontalAdvance(spec["label"].replace("&&", "&"))
            btn.setMinimumWidth(textbreite + (24 if large else px + 28))
            if not large:
                btn.setMinimumHeight(25 if self._band_groesse == "normal" else 21)
            if large:
                min_w, min_h, _px = BTN_GROSS.get(self._band_groesse,
                                                  (58, 78, 32))
                btn.setMinimumWidth(max(min_w, textbreite + 24))
                btn.setMinimumHeight(min_h)
            btn.setToolTip(spec["label"])
            # Diese WWS-Befehle benötigen keine Artikelauswahl und
            # keinen Lagerbestand. Standard-Icons sind bewusst grau;
            # markiere diese verfügbaren Funktionen daher eindeutig.
            if slot is not None and unabhaengig:
                btn.setProperty("wwsAlwaysAvailable", "true")
            if slot is not None:
                klick_verbinden(btn, slot)
            else:
                btn.setEnabled(False)
                btn.setToolTip(f"{spec['label']} (Modul nicht aktiv)")
            sichtbar_fn = aktionssichtbarkeit(spec, actions)
            self._buttons.append((btn, spec, slot, enabled_fn))
            if sichtbar_fn is not None:
                self._sichtbar_buttons.append((btn, sichtbar_fn))
            if spec.get("key") in REDUNDANT_WHEN_EXPANDED:
                self._redundant_buttons.append((btn, spec["key"]))
            if large:
                row.addWidget(btn)
            else:
                smalls.append(btn)
        if smalls:
            # Stapel bricht nach SMALL_SPALTE Einträgen in eine neue
            # Spalte um - hält die Bandhöhe niedrig (siehe SMALL_SPALTE).
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setSpacing(3)
            for start in range(0, len(smalls), SMALL_SPALTE):
                col = QVBoxLayout()
                col.setSpacing(1)
                for b in smalls[start:start + SMALL_SPALTE]:
                    col.addWidget(b)
                col.addStretch(1)
                wl.addLayout(col)
            row.addWidget(wrap)
        row.addStretch(1)
        v.addLayout(row)
        if gruppe.get("sep_davor"):
            # Zweite Hälfte eines Nutzer-Trennstrichs: Label unterdrücken
            # (der linke Frame trägt es bereits) - Abstandhalter in
            # gleicher Höhe, damit die Bandlinie nicht springt.
            lbl = QLabel("")
            lbl.setObjectName("RibbonGroupLabel")
        else:
            lbl = QLabel(gruppe["titel"])
            lbl.setObjectName("RibbonGroupLabel")
        lbl.setAlignment(Qt.AlignCenter)
        # Gruppenuntertitel in allen Ribbon-Gruppen an derselben unteren
        # Grundlinie ausrichten, auch bei unterschiedlicher Button-Anzahl.
        v.addStretch(1)
        v.addWidget(lbl)
        self._group_frames.append((frame, gruppe["titel"]))
        return frame

    def _ansicht_gruppe_einbetten(self, page):
        """Gruppe 'Ansicht' (Simpel/Erweitert) in alle Bandkörper des
        Moduls Warenwirtschaft einfügen - Hauptseite UND jede Unterseite
        (Artikel, Bestand, Lagerorte, …), damit der Umschalter von jeder
        Unterseite aus erreichbar bleibt. Die Specs sind die Objekte aus
        RIBBON_GROUPS; vor dem Ergänzen wird kopiert, damit kein
        Standard mehrfach landet (Neuaufbau über configure())."""
        if page.get("title") != "Warenwirtschaft" or not self._persist_presentation:
            return
        bodies = list(page["bodies"].values())
        if page.get("sub"):
            bodies += [it["body"] for it in page["sub"]["items"]]
        for body in bodies:
            spec = list(body.get("spec") or [])
            if any(g.get("titel") == ANSICHT_GRUPPE["titel"]
                   for g in spec):
                continue
            spec.append(dict(ANSICHT_GRUPPE))
            body["spec"] = spec

    def finalize(self, actions):
        """Gruppen-Buttons bauen (einmalig nach dem Einhängen aller Tabs).

        actions: key -> callable (Aktions-Key -> Slot) bzw.
        enabled_key -> callable -> bool.
        """
        self._actions = dict(actions)
        self._buttons = []
        self._group_frames = []
        self._separatoren = []
        self._sichtbar_buttons = []
        self._redundant_buttons = []
        for page in self._pages:
            # Alle Bandkörper der Seite: Hauptseite + Unterseiten
            bodies = list(page["bodies"].items())
            if page.get("sub"):
                bodies += [(it["title"], it["body"])
                           for it in page["sub"]["items"]]
            # Hauptseite ohne eigenen Band-Eintrag (Modul mit
            # Unterseiten): Gruppen der ersten Unterseite erben
            haupt = page["bodies"].get(page["title"])
            if haupt is not None and not haupt["spec"]:
                subs = [b for t, b in bodies
                        if t != page["title"] and b["spec"]]
                if subs:
                    haupt["spec"] = subs[0]["spec"]
            # Ansichts-Umschalter in alle Bandkörper des Moduls
            self._ansicht_gruppe_einbetten(page)
            for titel, body in bodies:
                while body["lay"].count():
                    item = body["lay"].takeAt(0)
                    w = item.widget()
                    if w is not None:
                        w.hide()
                        w.deleteLater()
                spec = body["spec"]
                grp_count = 0
                vorher = None
                for i, gruppe in enumerate(spec):
                    if not self._vis(gruppe["titel"]):
                        vorher = None
                        continue
                    if vorher:
                        if vorher == gruppe["titel"]:
                            # Trennstrich-Merge: zwei gleichnamige Gruppen
                            # NEBENEINANDER = Nutzer-Trennstrich (Label
                            # nur einmal, Linie im Body dazwischen) -
                            # wie im Gruppeninneren als 2px-Akzentlinie.
                            sep = QFrame()
                            sep.setObjectName("RibbonUserSep")
                            sep.setFixedWidth(2)
                            body["lay"].addWidget(sep)
                            self._separatoren.append((sep, None, None))
                        else:
                            # Verschiedene Gruppen: Standard-
                            # Gruppentrenner; eine MARKIERTE Grenze
                            # (Nutzer-Trennstrich) bekommt zusätzlich
                            # einen sichtbaren Abstand (Gap), sonst
                            # wäre der Trennstrich zwischen zwei
                            # verschiedenen Gruppen unsichtbar.
                            if gruppe.get("gap_vor"):
                                # Grenz-Trennstrich: Abstandshalter +
                                # 2px-AKZENTLINIE vor dem blassen Standard-
                                # trenner (Doppellinie). Als QFrame gemalt
                                # (ein reines QWidget mit QSS-Background
                                # bleibt unsichtbar - der Grund, warum
                                # der Gap vorher 'nicht angezeigt' wurde).
                                pad = QFrame()
                                pad.setObjectName("RibbonSepPad")
                                pad.setFixedWidth(10)
                                body["lay"].addWidget(pad)
                                self._separatoren.append((pad, None, ""))
                                linie = QFrame()
                                linie.setObjectName("RibbonUserSep")
                                linie.setFixedWidth(2)
                                body["lay"].addWidget(linie)
                                self._separatoren.append((linie, None, ""))
                            sep = QFrame()
                            sep.setObjectName("RibbonSeparator")
                            sep.setFixedWidth(1)
                            body["lay"].addWidget(sep)
                            self._separatoren.append(
                                (sep, vorher, gruppe["titel"]))
                    # WICHTIG: Trenner VOR dem Frame der neuen Gruppe
                    # einfügen - sonst rutscht jede Trennlinie eine
                    # Gruppe nach rechts (Trenner 'Buchungen|Lieferscheine'
                    # saß sichtbar zwischen Lieferscheine und Bestand,
                    # an der echten Grenze war nur Leere).
                    frame = self._make_group(gruppe, actions)
                    body["lay"].addWidget(frame)
                    grp_count += 1
                    vorher = gruppe["titel"]
                body["lay"].addStretch(1)
                body["leer"] = grp_count == 0
                body.pop("fitted_mode", None)
                # Leeres Band ausblenden (Modul ohne Band-Aktionen, z. B.
                # Kasse/Einstellungen) - die Seite behält ihre Buttons.
                # Nur der AKTUELLE Körper des body_stack darf sichtbar
                # werden, sonst läge ein fremder Körper mit veralteter
                # Geometrie übers echte Band und fing dessen Klicks ab.
                self._koerper_anzeigen(body, grp_count > 0)
        # Inaktive Körper einmal auf ihre natürliche Höhe bringen.
        # Die Breitenanpassung erfolgt erst beim Aktivieren.
        self.bandhoehe_anpassen()
        self._apply_context()
        self.refresh()
        # refresh() zieht die Zustands-/Sichtbarkeitsregeln NACH
        # (_apply_context lief davor) — Gruppen wie 'Sperren' kommen erst
        # jetzt dazu und können den Bedarf wachsen lassen. Einmal entprellt
        # nachmessen, damit die neu sichtbaren Gruppen vollständig passen.
        timer = getattr(self, "_band_messen", None)
        if timer is not None:
            timer.start()

    def _band_boden(self):
        """Gleiche Höhe pro Darstellungsmodus, auch auf Seiten mit wenigen Befehlen."""
        from ui.responsive_ribbon import presentation
        modus = presentation(self)
        if modus == 'klassisch':
            normal = self._band_groesse == 'normal'
            zeile = max(25 if normal else 21, self.fontMetrics().height() + 8)
            # Zwei Standardzeilen (oder ein großer Button) plus Gruppenname.
            grund = max(BAND_HOEHE["normal" if normal else "kompakt"], 2 * zeile + 31)
        else:
            grund = 36
        return max(grund, self._band_mindest or 0)

    def _band_bedarf(self, body):
        """Nur falls die echten Widget-Maße mehr brauchen, den Boden überschreiten."""
        host = body["lay"].parentWidget()
        body['lay'].activate()
        return max(self._band_boden(), host.minimumSizeHint().height(),
                   host.sizeHint().height())

    def bandhoehe_anpassen(self, *, nur_aktiv=False):
        """Inaktive Körper bei Bedarf messen, aber nur den aktiven einpassen."""
        from ui.responsive_ribbon import presentation
        update_ribbon_toggle_icon(self.btn_collapse, presentation(self) == "klassisch")
        stack = self.body_stack
        active = stack.currentWidget()
        # Mail owns the standard band body inline, right of its account
        # sidebar. The one main ribbon toggle drives the same presentation.
        current = self._pages[self._current] if 0 <= self._current < len(self._pages) else None
        if current and current.get("title") == "Kommunikation":
            tab = getattr(getattr(self.window(),"kommunikation_tab",current.get("orig")), "mail", None)
            sync = getattr(tab, "_sync_native_ribbon", None)
            if callable(sync):
                sync(self)
        if self._hat_kassen_command_ribbon() and nur_aktiv:
            return
        if not nur_aktiv:
            for scroll in stack.findChildren(QFrame, "ribbonBody", Qt.FindDirectChildrenOnly):
                if scroll is not active:
                    host = scroll
                    scroll.setFixedHeight(max(host.minimumSizeHint().height(),
                                              host.sizeHint().height()))
        body = self._koerper_fuer(active)
        if body is None or body.get("leer"):
            return
        from ui.responsive_ribbon import fit_body
        fit_body(self, body)
        hoehe = self._band_bedarf(body)
        if hoehe > 0:
            body["scroll"].setFixedHeight(hoehe)
            stack.setFixedHeight(hoehe)

    # ------------------------------------------------- Zustands-Signale
    def zustand_aktualisieren(self):
        """Band-Zustand (enabled/sichtbar/leere Gruppen) zeitnah
        nachziehen. Öffentlicher Einstieg für die Auslöser der Seiten
        (Auswahlwechsel, Kassen-Status, …): gebündelt über einen
        SingleShot-Timer, sodass beliebig viele Signale in einem
        Eventloop-Durchlauf nur EINEN Refresh auslösen."""
        self._refresh_nachziehen.start()

    # ------------------------------------------------- Ribbon konfigurieren
    def configure(self, config, redundanz=True, *, actions=None):
        """Band-Inhalte aus der (in den Einstellungen bearbeitbaren)
        Konfiguration neu aufbauen.

        config: {Tabtitel: [Aktions-Dict, ...]} – ersetzt je Seite den
        Band-Inhalt komplett (eine Gruppe pro Tab). redundanz=False
        zeigt auch mehrfach vorhandene Aktionen im ausgeklappten Band.
        ``actions`` erlaubt beim ersten Start die Aktionszuordnung direkt
        mit der Konfiguration zu verbinden. Dadurch wird das Band nicht
        zuerst mit Standardgruppen und danach erneut gebaut. Ohne diesen
        Parameter bleibt der bisherige Live-Rebuild vollständig erhalten.
        """
        if self._persist_presentation:
            self._presentation_preferences = None
        self._kompakt_config = config
        if actions is not None:
            self._actions = dict(actions)
        self._redundanz_an = bool(redundanz)
        for page in self._pages:
            # Je Bandkörper (Hauptseite UND Unterseiten): existiert der
            # Titel in der Konfiguration, ersetzt er den Standard-Inhalt
            bodies = list(page["bodies"].items())
            if page.get("sub"):
                bodies += [(it["title"], it["body"])
                           for it in page["sub"]["items"]]
            for titel, body in bodies:
                if titel in config:
                    body["spec"] = _flat_groups(config[titel])
                else:
                    body["spec"] = body.get("standard_spec", [])
        self.finalize(self._actions or {})

    def refresh(self):
        """Zustand aller Band-Buttons aktualisieren:
        - sichtbar_key: Button ganz ausblenden, wenn die Aktion im
          aktuellen Zustand keinen Sinn ergibt (z. B. 'Bezahlt' bei
          einer bereits bezahlten Bestellung)
        - enabled_key: an-/abschalten (hat_auswahl, kv.offen, …)
        - redundante Aktionen (auch in der Seite vorhanden) nur zeigen,
          wenn das Band eingeklappt ist"""
        if self._hat_kassen_command_ribbon():
            vorher = self.kassen_command_ribbon.has_commands
            if hasattr(self.kassen_command_ribbon, "_actions"):
                self.kassen_command_ribbon.refresh()
                jetzt = self.kassen_command_ribbon.has_commands
                if vorher != jetzt:
                    self._band_sichtbar = jetzt
                    self.band_visible_changed.emit(jetzt)
        self._tote_bandwidgets_raeumen()
        sichtbarkeit_geaendert = False
        # Identische Prädikate mehrerer Band-Buttons lesen den aktuellen
        # Zustand in diesem Durchlauf nur einmal (z. B. Kassen-State/DB).
        # Kein Cache über Refresh-Grenzen: Daten- und Rechtewechsel greifen sofort.
        praedikate = {}
        def zustand(fn):
            ident = id(fn)
            if ident not in praedikate:
                praedikate[ident] = bool(fn())
            return praedikate[ident]
        # Prädikat UND Widget-Aktion getrennt behandeln: Ein totes
        # Widget (deleteLater beim Abschalten eines Bandes) darf die
        # Schleife NICHT abbrechen - sonst lief die enabled-Schleife
        # nie mehr und alle Band-Buttons blieben dauerhaft grau.
        for btn, sichtbar_fn in self._sichtbar_buttons:
            try:
                sichtbar = zustand(sichtbar_fn)
            except Exception:
                try:sichtbar = not bool(btn.property("serverGuarded"))
                except RuntimeError:continue  # Widget wurde bereits gelöscht
            try:
                if (not btn.isHidden()) != sichtbar:
                    btn.setVisible(sichtbar)
                    sichtbarkeit_geaendert = True
            except RuntimeError:
                pass                     # Button soeben gelöscht
        for btn, spec, _slot, enabled_fn in self._buttons:
            if spec.get("key") == "personal.management":
                aktiv = self._actions.get("personal.management_aktiv", lambda: False)()
                label, icon = ("Mitarbeiterportal", "user") if aktiv else ("Management", "layers")
                tooltip = "Zur " + ("Mitarbeiteransicht" if aktiv else "Managementansicht") + " wechseln"
                if btn.text() != label or btn.toolTip() != tooltip:
                    btn.setText(label)
                    btn.setMinimumWidth(btn.fontMetrics().horizontalAdvance(label) + 24)
                    btn.setToolTip(tooltip)
                    btn.setIcon(svg_icon(ICONS[icon], ICON_AKZENT.get(icon, TEXT), 24))
                    sichtbarkeit_geaendert = True
            checked_key = spec.get("checked_key")
            if spec.get("key") == "dokumente.systembearbeitung":
                checked_key = "dokumente.systembearbeitung_aktiv"
            state = self._actions.get(checked_key) if checked_key else None
            if callable(state):
                try:
                    btn.setChecked(zustand(state))
                except RuntimeError:
                    continue
            if enabled_fn is None:
                continue
            try:
                an = (not spec.get("server_guarded") or _slot is not None) and zustand(enabled_fn)
            except Exception:
                an = not bool(spec.get("server_guarded"))
            try:
                if btn.isEnabled() != an:
                    btn.setEnabled(an)
            except RuntimeError:
                pass                     # Button soeben gelöscht
        redundant = self._redundanz_an and not self._collapsed
        for btn, key in self._redundant_buttons:
            try:
                gewuenscht = not redundant
                if (not btn.isHidden()) != gewuenscht:
                    btn.setVisible(gewuenscht)
                    sichtbarkeit_geaendert = True
            except RuntimeError:
                pass
        # Zustands-Sichtbarkeit kann Gruppen LEEREN (z. B. 'Sperren',
        # wenn nichts stornierbar ist) – dieselbe Aufräum-Logik wie
        # beim Kontextwechsel, sonst bleiben leere Kästen mit Titel
        # stehen, bis der Tab gewechselt wird.
        if sichtbarkeit_geaendert:
            self._leere_gruppen_aufräumen()
            self._band_nachmessen()
        # Eine reine Enabled-/Checked-Änderung ändert keine Bandgeometrie.
        # Die Navigation selbst und Style-/Resize-Ereignisse messen separat.

    # ------------------------------------------------- Kontext (Gruppen)
    def set_group_visible(self, titel, visible):
        """Gruppe per Titel ein-/ausblenden (Kontext-Steuerung, z. B.
        'Kassieren' nur bei geöffneter Kasse). Wirkt auf alle Gruppen
        dieses Titels."""
        self._group_override[titel] = bool(visible)
        self._apply_context()

    def _koerper_fuer(self, scroll):
        """Bandkörper-Dict zum Band-Widget."""
        for page in self._pages:
            for b in page["bodies"].values():
                if b["scroll"] is scroll:
                    return b
            if page.get("sub"):
                for it in page["sub"]["items"]:
                    if it["body"]["scroll"] is scroll:
                        return it["body"]
        return None

    def _koerper_anzeigen(self, body, zeigen):
        """EINEN Bandkörper ein-/ausblenden.

        Nur der AKTUELLE Körper des body_stack darf jemals sichtbar
        werden: Ein show() auf einem fremden QStackedWidget-Kind
        überlebt den Seitenwechsel (der Stack versteckt handgezeigte
        Kinder nicht selbst) und liegt dann mit veralteter Geometrie
        übers echte Band - die darauf liegenden Band-Buttons fingen
        alle Klicks ab (Umschalter 'Simpel/Erweitert' der WWS war
        z. B. hinter fremden Körpern verdeckt)."""
        stack = getattr(self, "body_stack", None)
        aktuell = stack.currentWidget() if stack is not None else None
        if body["scroll"] is not aktuell:
            body["scroll"].setVisible(False)
        else:
            body["scroll"].setVisible(bool(zeigen))

    def _band_nachmessen(self):
        """Sichtbaren Bandkörper gegen die gesetzte Höhe prüfen.

        Zustandsabhängige Gruppen können erst nach finalize() dazukommen
        ('Sperren' z. B. erst bei ausgewählter Bestellung) - der sichtbare
        Körper wird bei gewachsenem Mindestbedarf erneut eingepasst."""
        stack = getattr(self, "body_stack", None)
        scroll = stack.currentWidget() if stack is not None else None
        if scroll is None or not scroll.isVisible():
            return
        body = self._koerper_fuer(scroll)
        if body is None:
            return
        host = body["lay"].parentWidget()
        if host is not None and host.sizeHint().height() > scroll.height():
            self.bandhoehe_anpassen(nur_aktiv=True)

    def _vis(self, titel):
        return self._group_override.get(titel, True)

    def _tote_bandwidgets_raeumen(self):
        """Widgets, die deleteLater() überlebt haben, aus den Listen
        werfen.

        Die Listen (_group_frames, _separatoren, _buttons, …) halten
        rohe PySide-Referenzen. Wird ein Frame/Button zwischendurch
        gelöscht (Neuaufbau über finalize()), bricht jeder weitere
        Zugriff mit 'Internal C++ object already deleted' ab - der
        Band-Wechsel blieb dann mitten in _apply_context() liegen.
        Der Aufruf ist billig (leere Listen kosten nichts) und heilt
        die Listen selbstständig."""
        for attr in ("_group_frames", "_separatoren", "_buttons",
                     "_sichtbar_buttons", "_redundant_buttons"):
            liste = getattr(self, attr, None)
            if not liste:
                continue
            lebend = []
            for eintrag in liste:
                try:
                    eintrag[0].objectName()
                except RuntimeError:
                    continue
                lebend.append(eintrag)
            if len(lebend) != len(liste):
                setattr(self, attr, lebend)

    def _apply_context(self, *, nur_aktiv=False):
        self._tote_bandwidgets_raeumen()
        self._leere_gruppen_aufräumen(nur_aktiv=nur_aktiv)
        self._band_nachmessen()

    def _leere_gruppen_aufräumen(self, *, nur_aktiv=False):
        """Sichtbare Gruppen ohne sichtbare Kinder ausblenden, damit
        keine leeren Kästen mit Titel übrig bleiben. isVisibleTo(frame)
        ignoriert den expliziten Hidden-Zustand des Frames selbst, daher
        braucht die Berechnung ihn nicht vorher anzuzeigen. Anschließend die Gruppentrenner
        räumen: Ein Trenner bleibt nur stehen, wenn BEIDE Nachbar-
        gruppen sichtbar sind - sonst bleiben 'gesammelte Striche'
        zurück, wenn eine zustandsabhängige Gruppe leer kollabiert."""
        aktiver_koerper = self.body_stack.currentWidget() if nur_aktiv else None
        for frame, _titel in self._group_frames:
            if nur_aktiv and frame.parentWidget() is not aktiver_koerper:
                continue
            sichtbar = self._vis(_titel) and any(
                c.isVisibleTo(frame) or c.property('ribbonOverflow')
                for c in frame.findChildren(QToolButton))
            if frame.isHidden() == sichtbar:
                frame.setVisible(sichtbar)

        def _nachbar_gruppe_sichtbar(sep, richtung):
            """Nächstgelegene Gruppen-Frame links/rechts des Trenners
            (im selben Bandkörper) und deren Sichtbarkeit."""
            eltern = sep.parentWidget()
            lay = eltern.layout() if eltern else None
            if lay is None:
                return False
            i = lay.indexOf(sep) + richtung
            while 0 <= i < lay.count():
                w = lay.itemAt(i).widget()
                if w is not None and w.objectName() == "ribbonGroup":
                    return w.isVisibleTo(eltern)
                i += richtung
            return False

        for sep, links, rechts in self._separatoren:
            if nur_aktiv and (aktiver_koerper is None
                              or not aktiver_koerper.isAncestorOf(sep)):
                continue
            if links is None and rechts is None:
                # In-Gruppen-Trenner (Ribbon-Editor): sichtbar, solange
                # die eigene Gruppe sichtbar ist - keine Nachbar-Logik.
                if sep.isHidden():
                    sep.setVisible(True)
                continue
            # Grenz-Abstand/Trenner: nur zwischen zwei sichtbaren Gruppen.
            sichtbar = (_nachbar_gruppe_sichtbar(sep, -1)
                        and _nachbar_gruppe_sichtbar(sep, 1))
            if sep.isHidden() == sichtbar:
                sep.setVisible(sichtbar)
        # Komplett leere Bandkörper: 'leer'-Flag neu bewerten (kann
        # durch Zustands-Sichtbarkeit entstehen) und den Körper
        # ausblenden; _update_body_visible meldet den Band-Zustand
        # weiter (native Seiten-Buttons folgen).
        for page in self._pages:
            koerper = list(page["bodies"].values())
            if page.get("sub"):
                koerper += [it["body"] for it in page["sub"]["items"]]
            for body in koerper:
                if nur_aktiv and body["scroll"] is not aktiver_koerper:
                    continue
                host = body["lay"].parentWidget()
                leer = not any(
                    w.objectName() == "ribbonGroup" and w.isVisibleTo(host)
                    for w in host.findChildren(QFrame))
                if body.get('hidden_commands'):
                    leer = False
                if leer != body.get("leer", False):
                    body["leer"] = leer
                    self._koerper_anzeigen(body, not leer)
        self._update_body_visible()

    # ------------------------------------------------ QTabWidget-kompatibel
    def addTab(self, widget, label):
        title = str(label).replace("&&", "&")
        idx = len(self._pages)
        btn = _RibbonTabButton(title)
        btn.setObjectName("ribbonTabBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumWidth(1)
        btn.setFixedHeight(32)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        # Ein Tab darf nach benutzerdefinierter Umordnung nie den
        # ursprünglichen Index öffnen. Die Identität ist der Button.
        btn.clicked.connect(lambda _=False, b=btn: self._select_tab_button(b))
        self._insert_tab_button(btn)
        body = self._make_body(title)
        self.body_stack.addWidget(body["scroll"])
        self.stack.addWidget(widget)
        self._pages.append({"widget": widget, "title": title, "label": title,
                            "btn": btn, "visible": True, "bodies": {title: body},
                            "sub": None, "orig": None, "menu_sub": None,
                            "_last_body": title})
        self._tabs_messen.start()
        if idx == 0:
            self.setCurrentIndex(0)
        return idx

    def _insert_tab_button(self, btn):
        """Register bleiben vollständig lesbar und bei Platzmangel scrollbar."""
        self.tabs_layout.addWidget(btn)

    def _tabs_scrollen(self, delta):
        bar = self.tabs_scroll.horizontalScrollBar()
        bar.setValue(bar.value() + delta)

    def _tabs_pfeile_aktualisieren(self):
        if not hasattr(self, 'tabs_scroll'):
            return
        sb = self.tabs_scroll.horizontalScrollBar()
        ueberlauf = sb.maximum() > 0
        self.tabs_links.setVisible(ueberlauf)
        self.tabs_rechts.setVisible(ueberlauf)
        self.tabs_links.setEnabled(sb.value() > sb.minimum())
        self.tabs_rechts.setEnabled(sb.value() < sb.maximum())




    def setTabLabel(self, i, text):
        """Seite unter neuem Namen zeigen (Titel oben links + Reiter).
        True, wenn geändert."""
        if not (0 <= i < len(self._pages)):
            return False
        neu = str(text).replace("&&", "&").strip()
        if not neu:
            return False
        p = self._pages[i]
        p["label"] = neu
        p["btn"].setText(neu)
        self._tabs_messen.start()
        if i == self._current:
            self.lbl_title.setText(neu)
        return True







    def _select_tab(self, i):
        """Tab-Klick wählt das Modul (Unterseiten erscheinen links)."""
        self.setCurrentIndex(i)

    def _select_tab_button(self, button):
        """Aktuelle Position nach Sortierung aus der echten Identität."""
        for index, page in enumerate(self._pages):
            if page["btn"] is button:
                return self.setCurrentIndex(index)

    def _tabbreiten_anpassen(self):
        """Auf kleinen Displays alle Register in die verfügbare Breite passen.

        Vollständige Namen bleiben als Tooltip und Widgettext erhalten;
        _RibbonTabButton kürzt nur die gezeichnete Beschriftung.
        """
        pages = [p for p in self._pages if p.get("visible", True)]
        from PySide6.QtGui import QFontMetrics
        basis = QFont(self.font())
        gesamt = 0
        for p in self._pages:
            btn = p['btn']
            name = p.get('label') or p['title']
            if btn.text() != name:
                btn.setText(name)
            # Breite Schriften dürfen die Tab-Leiste nicht unnötig aufblähen.
            # Eine reduzierte Punktgröße bewahrt die vollständigen Titel.
            angepasst = QFont(basis)
            if basis.stretch() > 100 and basis.pointSizeF() > 0:
                angepasst.setStretch(100)
                angepasst.setPointSizeF(max(7.0, basis.pointSizeF() * 0.75))
            btn.setFont(angepasst)
            # Windows und High-DPI: Style/Fett sind bereits in der
            # tatsächlichen QWidget-Schrift berücksichtigt.
            erforderlich = QFontMetrics(btn.font()).horizontalAdvance(name) + 2 * RIBBON_TAB_INNEN + 6
            breite = max(btn.sizeHint().width(), erforderlich)
            btn.setFixedWidth(breite)
            btn.setToolTip(name)
            if p in pages:
                gesamt += breite + self.tabs_layout.spacing()
        from ui.sizing import compact_display
        if compact_display(self) and pages:
            available = max(1, self.tabs_scroll.viewport().width())
            widths = tab_breiten([p['btn'].width() for p in pages],
                                 available - len(pages) * self.tabs_layout.spacing())
            for page, width in zip(pages, widths):
                page['btn'].setFixedWidth(width)
            gesamt = available
        self.tabs_container.setFixedWidth(max(1, gesamt))
        self.tabs_container.updateGeometry()
        # Bei Resize können sich die Scrollbar-Grenzen erst nach dem
        # Layout-Durchlauf aktualisieren.
        self._tabs_pfeile_aktualisieren()
        if 0 <= self._current < len(self._pages):
            self.tabs_scroll.ensureWidgetVisible(self._pages[self._current]['btn'], 8, 0)

    def eventFilter(self, obj, event):
        """Reserviert (Drag läuft über die Topbar-Handler direkt)."""
        return super().eventFilter(obj, event)

    def unterseite_oeffnen(self, modul_titel, sub_titel):
        """Unterseite eines Moduls direkt anspringen (Ribbon-Shell):
        setzt zuerst das Modul (setCurrentIndex), dann die Unterseite
        im Stack. True, wenn gefunden."""
        i = next((k for k, p in enumerate(self._pages)
                  if p["title"] == modul_titel), -1)
        if i < 0 or not self._pages[i].get("sub"):
            return False
        p = self._pages[i]
        if not self._persist_presentation and not p.get("visible",True):return False
        item = next((it for it in p["sub"]["items"]
                     if it["title"] == sub_titel), None)
        if item is None or not item.get("allowed", True):
            return False
        guard=getattr(self,"before_subpage_target",None)
        if not self._persist_presentation and callable(guard) and not guard(sub_titel):return False
        return self._show_subpage(p, item["widget"], item["title"]) is not False

    def setTabVisible(self, i, visible):
        if not (0 <= i < len(self._pages)):
            return
        p = self._pages[i]
        p["visible"] = bool(visible)
        p["btn"].setVisible(bool(visible))
        self._tabs_messen.start()
        if not visible and self._current == i:
            for j, q in enumerate(self._pages):
                if q["visible"]:
                    self.setCurrentIndex(j)
                    break

    # --------------------------------------------------- Tab-Reihenfolge
    def _reorder_page_stacks(self):
        """Seiten-Stack und Bandkörper-Stack an die _pages-Reihenfolge
        anpassen (nötig nach move_tab/_apply_tab_order: _apply_current
        adressiert den Seiten-Stack per INDEX). Der sichtbare Bandkörper
        bleibt erhalten; Unterseiten-Körper hängen hinter den Haupt-
        körpern (ihr Stack-Index wird nie direkt adressiert)."""
        cur_widget = self.stack.currentWidget()
        for idx, q in enumerate(self._pages):
            if self.stack.indexOf(q["widget"]) != idx:
                self.stack.removeWidget(q["widget"])
                self.stack.insertWidget(idx, q["widget"])
        if cur_widget is not None:
            self.stack.setCurrentWidget(cur_widget)
        cur_body = self.body_stack.currentWidget()
        for idx, q in enumerate(self._pages):
            b = q["bodies"].get(q["title"])
            if b is not None:
                self.body_stack.removeWidget(b["scroll"])
                self.body_stack.insertWidget(idx, b["scroll"])
        if cur_body is not None:
            self.body_stack.setCurrentWidget(cur_body)

    def _apply_tab_order(self, reihenfolge):
        """Tabs gemäß gespeicherter Reihenfolge (Namen-Liste) sortieren.
        Unbekannte Namen fliegen heraus, fehlende Tabs behalten ihre
        natürliche Reihenfolge (stabiler Sort) und hängen hinten an.
        Aktiver Tab & sichtbarer Bandkörper bleiben erhalten."""
        if not reihenfolge:
            return
        pos = {t: i for i, t in enumerate(reihenfolge)}
        aktiv = self._pages[self._current] \
            if 0 <= self._current < len(self._pages) else None
        self._pages.sort(
            key=lambda p: pos.get(p["title"], len(reihenfolge)))
        self._reorder_page_stacks()
        self._apply_tab_button_order()
        if aktiv is not None:
            self._current = self._pages.index(aktiv)
            self.stack.setCurrentIndex(self._current)
        self._update_body_visible()

    def set_band_for_tab(self, i, band):
        """Band eines Tabs zeigen (Standard) oder entfernen. Der Tab
        SELBST bleibt sichtbar und nutzbar - nur das Menüband über der
        Seite verschwindet (die App blendet die nativen Seiten-Buttons
        über _hide_native_buttons_for() wieder ein)."""
        if not (0 <= i < len(self._pages)):
            return
        self.apply_band_map({self._pages[i]["title"]: bool(band)})

    def apply_band_map(self, baender):
        """Band-Zuordnung {Körper-Titel: bool} auf ALLE Bandkörper
        anwenden - Hauptseiten UND Unterseiten (je Unterseite eigenes
        Häkchen im Ribbon-Editor). True = Band zeigen (Standard),
        False = Band entfernen (Seite bleibt sichtbar). Titel ohne
        Eintrag behalten ihr Standard-Band.

        Abgewählte Körper parken ihren Band-Inhalt ('_spec_geparkt');
        ein späteres Wieder-Anhaken stellt GENAU diesen Inhalt wieder
        her (idempotent, ohne configure-Abhängigkeit). configure()
        überschreibt den Inhalt normal - nach einem configure muss
        apply_band_map erneut laufen (macht app._apply_ribbon_tabs).
        """
        baender = {}  # Commands are always available; legacy disable flags are retired.
        for p in self._pages:
            koerper = dict(p["bodies"])
            if p.get("sub"):
                koerper.update({it["title"]: it["body"]
                                for it in p["sub"]["items"]})
            # Haupt-Tab abgewaehlt => GANZES Modul ohne Band (Unterseiten
            # erben); Haupt-Tab angehakt => je Unterseite eigener Stand.
            haupt_an = bool(baender.get(p["title"], True))
            for titel, body in koerper.items():
                if titel == p["title"]:
                    an = haupt_an
                else:
                    an = haupt_an and bool(baender.get(titel, True))
                if an:
                    body["band_aus"] = False
                    geparkt = body.pop("_spec_geparkt", None)
                    if geparkt is not None and not body.get("spec"):
                        body["spec"] = geparkt
                    continue
                body["band_aus"] = True
                if body.get("spec"):
                    body["_spec_geparkt"] = body["spec"]
                body["spec"] = []
                while body["lay"].count():
                    item = body["lay"].takeAt(0)
                    w = item.widget()
                    if w is not None:
                        w.hide()
                        w.deleteLater()
                body["leer"] = True
                body["scroll"].setVisible(False)
        # Die gelöschten Frames/Buttons hängen sonst noch in
        # _group_frames/_buttons/_sichtbar_buttons - der nächste
        # refresh() bzw. _apply_context() bräche mit 'Internal C++
        # object already deleted' ab (Band-Buttons blieben grau, der
        # WWS-Umschalter tat nichts).
        self._tote_bandwidgets_raeumen()
        self._update_body_visible()

    def move_tab(self, von, nach):
        """Tab (Seite, Buttons, Bandkörper) an eine neue Position
        verschieben. aktiver Tab & Unterseiten-Auswahl bleiben erhalten;
        die Rückgabe ist der NEUE Index (oder None bei ungültiger
        Angabe)."""
        if not (0 <= von < len(self._pages)):
            return None
        nach = max(0, min(nach, len(self._pages) - 1))
        if von == nach:
            return von
        alt_aktiv = self._pages[self._current] \
            if 0 <= self._current < len(self._pages) else None
        p = self._pages.pop(von)
        self._pages.insert(nach, p)
        # Seiten-Stack + Bandkörper-Stack + Buttons an die neue
        # Reihenfolge anpassen (sichtbare Seite/Bandkörper bleiben)
        self._reorder_page_stacks()
        self._apply_tab_button_order()
        # Aktive SEITE (nicht den Index) erhalten
        if alt_aktiv is not None:
            self._current = self._pages.index(alt_aktiv)
            self.stack.setCurrentIndex(self._current)
        self._update_body_visible()
        return nach

    def _apply_tab_button_order(self):
        """Register gemäß der aktuellen Designer-Reihenfolge anordnen."""
        lay = self.tabs_layout
        for p in self._pages:
            lay.removeWidget(p['btn'])
        for pos, p in enumerate(self._pages):
            lay.insertWidget(pos, p['btn'])
        self._tabs_messen.start()

    def _apply_current(self, i):
        self._current = i
        page = self._pages[i]
        self.stack.setCurrentIndex(i)
        self.lbl_title.setText(page.get("label") or page["title"])
        self.lbl_sub.setText(SUBTITLES.get(page["title"], ""))
        # Aktive Kategorie: flacher grüner Streifen (active-Property +
        # QSS border-bottom); alle anderen zurücksetzen
        for k, q in enumerate(self._pages):
            self._set_active(q["btn"], k == i)
        if page.get("sub"):
            self._enter_sub_mode(page)
        else:
            self._exit_sub_mode()
        # Sichtbarkeit und Bandmessung wurden beim eigentlichen Wechsel
        # bereits nachgezogen, nicht noch einmal den kompletten Stack anfassen.
        # Auch das letzte Register muss beim Wechsel sofort erreichbar sein.
        self.tabs_scroll.ensureWidgetVisible(page['btn'], 12, 0)
        self._tabs_pfeile_aktualisieren()
        self.currentChanged.emit(i)

    def _hat_kassen_command_ribbon(self):
        return (0 <= self._current < len(self._pages)
                and self._pages[self._current]["title"] == "Kassenverwaltung")

    def _update_kassen_commands(self, page):
        compact = self.kassen_command_ribbon
        if not self._hat_kassen_command_ribbon():
            compact.hide()
            return False
        titles = [page["title"]]
        sub = page.get("sub")
        if sub and 0 <= sub["current"] < len(sub["items"]):
            from ui.kv_ribbon import kassenverwaltung_abschnitt
            abschnitt = kassenverwaltung_abschnitt(sub["items"][sub["current"]]["title"])
            if abschnitt:
                titles.insert(0, abschnitt)
        compact.configure(titles, self._actions, config=getattr(self, "_kompakt_config", None))
        return compact.has_commands

    def _update_body_visible(self):
        """Bandkörper nur zeigen, wenn die aktuelle Seite einen
        sichtbaren Bandinhalt hat UND das Band nicht eingeklappt ist.
        """
        page = self._pages[self._current] \
            if 0 <= self._current < len(self._pages) else None
        w = self.body_stack.currentWidget()
        body = next((b for b in (page["bodies"].values() if page else [])
                     if b["scroll"] is w), None)
        if body is None and page and page.get("sub"):
            # Bandkörper der aktiven Unterseite
            body = next((it["body"] for it in page["sub"]["items"]
                         if it["body"]["scroll"] is w), None)
        kassen_aktiv = self._hat_kassen_command_ribbon()
        if page and page.get("title") == "Kommunikation":
            tab = getattr(getattr(self.window(),"kommunikation_tab",page.get("orig")), "mail", None)
            sync = getattr(tab, "_sync_native_ribbon", None)
            if callable(sync):
                sync(self)
        self.btn_collapse.setVisible(not kassen_aktiv)
        kompakt_sichtbar = self._update_kassen_commands(page)
        sichtbar = (not kassen_aktiv and not self._collapsed and body is not None
                    and not body.get("leer", False))
        # Sicherheitsnetz: ALLE Bandkörper aktiv nachziehen - nur der
        # AKTUELLE des body_stack bleibt sichtbar. Ein explizites show()
        # auf einem fremden QStackedWidget-Kind überlebt den Wechsel des
        # currentWidget (der Stack versteckt handgezeigte Kinder nicht
        # selbst); solche Körper lagen dann mit veralteter Geometrie
        # übers echte Band und fingen dessen Klicks ab.
        for q in self._pages:
            liste = list(q["bodies"].values())
            if q.get("sub"):
                liste += [it["body"] for it in q["sub"]["items"]]
            for b in liste:
                soll = sichtbar and b["scroll"] is w
                if b["scroll"].isHidden() == soll:
                    b["scroll"].setVisible(soll)
        self.body_stack.setVisible(sichtbar)
        # Trennlinie Band/Seite nur zeigen, wenn auch das Band da ist
        kante = getattr(self, "band_kante", None)
        if kante is not None:
            kante.setVisible(sichtbar)
        if sichtbar and body is not None:
            # Höhe neu aus dem Inhalt ableuten: Der soeben eingeblendete
            # Körper kann anders breit sein, und der QStackedWidget
            # würde sonst die Höhe des HÖCHSTEN (auch versteckten) Kinds
            # annehmen - der sichtbare Bandkörper endet dann mitten im
            # Stack -> kantiger Absatz zur Seite (Band-Synthesis-Bug).
            self.bandhoehe_anpassen(nur_aktiv=True)
            # Nachlauf: Der eingeblendete Körper wird erst im nächsten
            # Eventloop-Durchlauf endgültig laid out - dann die Leisten-
            # Sichtbarkeit final prüfen.
            timer = getattr(self, "_band_messen", None)
            if timer is not None:
                timer.start()
        band_aktiv = sichtbar or kompakt_sichtbar
        if band_aktiv != self._band_sichtbar:
            self._band_sichtbar = band_aktiv
            self.band_visible_changed.emit(band_aktiv)

    # --------------------------------------------------------- Tab-Optik
    def _set_active(self, btn, active):
        if btn.property("active") != active:
            btn.setProperty("active", active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    # ------------------------------------------------- Unterseiten-Sidebar
    def defineSubPages(self, i, pages, start=None):
        """Seite i bekommt Unterseiten: [(widget, titel), ...].

        start=None (Standard) stellt die zuletzt gewählte Unterseite
        wieder her (UI-State, überlebt Neustarts); ein expliziter
        start-Index (z. B. beim Live-Shell-Wechsel) hat Vorrang.

        Die Unterseiten erscheinen in der kompakten Sidebar links vom
        Inhalt. Anders als im Sidebar-Modus gibt es dort KEINEN
        'Zurück'-Eintrag: Das Modul wird über die Ribbon-Tab-Leiste
        verlassen. Je Unterseite bekommt einen eigenen Bandkörper (über
        RIBBON_GROUPS[Untertitel]); hat die Hauptseite keinen eigenen
        Bandinhalt, erbt sie den der ersten Unterseite. Das ursprüngliche
        Seiten-Widget bleibt als Controller erhalten (p['orig']).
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
            # OHNE Eltern wäre der Button ein eigenes Top-Level-Fenster
            # (QWidget ohne Eltern = Fenster). _wws_ansicht_anwenden()
            # schaltet die WWS-Buttons schon vor dem Betreten des Moduls
            # ein - das Ergebnis waren schwebende Mini-Fenster mit den
            # einzelnen WWS-Bereichen. Direkt an die Sub-Nav hängen und
            # versteckt starten; _enter_sub_mode ordnet sie ins Layout
            # ein und zeigt sie.
            btn = QPushButton(" " + t.replace("&", "&&"), self.sub_lay.parentWidget())
            btn.hide()
            btn.setObjectName("navItem")
            btn.setCursor(Qt.PointingHandCursor)
            icon_path = _sub_icon_path(t)
            btn.setIcon(svg_icon(icon_path))
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(
                lambda _=False, sp=p, ww=w, tt=t: self._show_subpage(
                    sp, ww, tt))
            items.append({"title": t, "widget": w, "btn": btn,
                          "icon": icon_path, "body": self._make_body(t)})
        for it in items:
            self.body_stack.addWidget(it["body"]["scroll"])
        if start is None and not self._persist_presentation:
            start = 0
        if start is None:
            saved = saved_subpage_for(p["title"], titel_liste)
            start = titel_liste.index(saved) if saved else 0
        old = p["widget"]
        self.stack.removeWidget(old)
        self.stack.insertWidget(i, container)
        # WICHTIG: Ehemaliger Controller aus dem Shell-Stack loesen
        # (setParent(None)) - sonst stirbt er beim deleteLater() der
        # Shell mitsamt seinem Modul-Inhalt und alle Ribbon-Aktionen
        # des Moduls werden zu toten Slots.
        old.setParent(None)
        p["orig"] = old
        p["widget"] = container
        p["sub"] = {"stack": stack, "items": items,
                    "current": max(0, min(start, len(items) - 1))}
        if self._current == i:
            self._enter_sub_mode(p)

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
            # Im Mitarbeiterportal ist die untere Portal-Leiste die einzige
            # Navigation; eine 210px breite Sidebar bringt dort keinen Nutzen.
            self.sub_sidebar.setVisible(management and len(sichtbare) > 1)

    def _enter_sub_mode(self, p):
        self._current_sub = p
        # Sub-Sidebar befüllen (Buttons bleiben erhalten, nur umgehängt).
        # Im Ribbon-Modus bewusst OHNE 'Zurück'-Eintrag: Die Module
        # werden über die Ribbon-Tab-Leiste gewechselt.
        while self.sub_lay.count():
            item = self.sub_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setVisible(False)
        for it in p["sub"]["items"]:
            self.sub_lay.addWidget(it["btn"])
            it["btn"].setVisible(it.get("allowed", True))
        self.sub_lay.addStretch(1)
        self.sub_sidebar.setVisible(
            not (p.get("title") == "Personal" and
                 not getattr(p.get("orig"), "_management_modus", False)))
        cur = p["sub"]["items"][p["sub"]["current"]]
        if not cur.get("allowed", True):
            cur = next((it for it in p["sub"]["items"] if it.get("allowed", True)), cur)
        if self._show_subpage(p, cur["widget"], cur["title"]) is False:
            self._update_body_visible()

    def set_subpage_availability(self, module, allowed_titles):
        """Set authorized native subsections without persisting user preferences."""
        p=next((x for x in self._pages if x["title"]==module),None)
        if not p or not p.get("sub"):return
        for item in p["sub"]["items"]:
            item["allowed"]=item["title"] in allowed_titles
            item["btn"].setVisible(item["allowed"] and self._current_sub is p)
            item["widget"].setEnabled(item["allowed"])
        current=p["sub"]["items"][p["sub"]["current"]]
        if not current["allowed"]:
            idx=next((i for i,it in enumerate(p["sub"]["items"]) if it["allowed"]),None)
            if idx is not None:
                p["sub"]["current"]=idx
                if self._current_sub is p:
                    item=p["sub"]["items"][idx];self._show_subpage(p,item["widget"],item["title"])

    def sub_nav_zeigen(self, an):
        """Unterseiten-Sidebar ein-/ausblenden.

        Wird vom App-Shell-Filter genutzt: Bleibt nach dem Modus-Filter
        nur EIN Eintrag übrig (Simpel-Modus der Warenwirtschaft mit nur
        'Artikel'), ist die Sidebar fast leer und kostet nur Platz."""
        self.sub_sidebar.setVisible(bool(an))

    def _show_subpage(self, p, widget, title):
        erlaubte = next((it.get("allowed", True) for it in p["sub"]["items"]
                         if it["widget"] is widget), True)
        if not erlaubte:
            return False
        # Seite nicht aktuell? Erst Modul wählen (ruft _enter_sub_mode
        # -> _show_subpage mit der gespeicherten Unterseite auf).
        cur_ok = 0 <= self._current < len(self._pages)
        if not cur_ok or self._pages[self._current] is not p:
            p["sub"]["current"] = next(
                (k for k, it in enumerate(p["sub"]["items"])
                 if it["widget"] is widget), 0)
            result=self.setCurrentIndex(self.indexOf(p["widget"]))
            if not self._persist_presentation and result is False:return False
            return
        self._current_sub = p
        stack = p["sub"]["stack"]
        previous = stack.currentWidget()
        before = getattr(self, "before_subpage_change", None)
        if (p.get("title") == "Einstellungen" and previous is not None and previous is not widget
                and before is not None and not before(previous)):
            return False
        target_guard = getattr(self, "before_subpage_target", None)
        if previous is not widget and callable(target_guard) and not target_guard(title):
            return False
        stack.setCurrentWidget(widget)
        p["sub"]["current"] = next(
            (k for k, it in enumerate(p["sub"]["items"])
             if it["widget"] is widget), 0)
        # Untereinträge aktive-markieren (Akzentfarbe der Unterseite,
        # inaktiv DIM-Grau)
        for it in p["sub"]["items"]:
            active = it["widget"] is widget
            btn = it["btn"]
            btn.setIcon(svg_icon(
                it["icon"],
                _sub_akzent(it["title"]) if active else "#8a8a8a"))
            if btn.property("active") != active:
                btn.setProperty("active", active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        it = next((it for it in p["sub"]["items"]
                   if it["widget"] is widget), None)
        if it is not None and it.get("body") is not None:
            # Je Unterseite eigener Bandkörper (RIBBON_GROUPS[Untertitel])
            self.body_stack.setCurrentWidget(it["body"]["scroll"])
            p["_last_body"] = None
        self.lbl_sub.setText(title)
        if self._persist_presentation:
            merke_unterseite(p["title"], title)
        self.subpage_changed.emit(p["title"],title)
        # Beim Unterseitenwechsel nur die nun sichtbare Personalseite laden.
        # Der Controller darf in der Sidebar vom Modul-Stack entkoppelt sein.
        if p.get("title") == "Personal":
            controller = p.get("orig")
            auffrischen = getattr(controller, "refresh_sichtbar", None)
            if callable(auffrischen):
                auffrischen(title)
        # Beim reinen Seitenwechsel nur das tatsächlich aktive Band prüfen.
        # Globale Zustands-/Konfigurationsänderungen prüfen weiterhin alle.
        self._apply_context(nur_aktiv=True)
        self.zustand_aktualisieren()

    def _exit_sub_mode(self):
        """Zurück zur Hauptnavigation (aktive Seite bleibt gewählt)."""
        self._current_sub = None
        self.sub_sidebar.setVisible(False)
        if 0 <= self._current < len(self._pages):
            page = self._pages[self._current]
            self.body_stack.setCurrentWidget(
                page["bodies"][page["title"]]["scroll"])
            page["_last_body"] = page["title"]
            self.lbl_sub.setText(SUBTITLES.get(page["title"], ""))
        self._apply_context(nur_aktiv=True)

    # ------------------------------------------------------ Datei / Einklappen
    def _glas_arbeitsflaeche_menu(self):
        glas = getattr(self.window(), "fensterglas", None)
        verfuegbar = bool(glas and glas.arbeitsflaeche_verfuegbar())
        self.act_glas_arbeitsflaeche.setVisible(verfuegbar)
        if verfuegbar:
            self.act_glas_arbeitsflaeche.setText(
                "Fenstergröße wiederherstellen\tF11" if glas.arbeitsflaeche_aktiv()
                else "Bildschirmfüllend mit Glas\tF11")

    def _glas_arbeitsflaeche_umschalten(self):
        umschalten = getattr(self.window(), "_vollbild_umschalten", None)
        if umschalten is not None:
            umschalten()

    def _open_settings(self):
        for i, p in enumerate(self._pages):
            if p["title"] == "Einstellungen":
                self.setCurrentIndex(i)
                return

    def _open_support_ticket(self):
        self.ticket_bell.ticket_erstellen()

    def band_groesse(self, mode):
        """Bandgröße ändern und vorhandene Bandkörper sofort nachmessen."""
        if mode not in BAND_HOEHE or mode == self._band_groesse:
            return
        self._band_groesse = mode
        # `configure` baut die Schaltflächen mit passenden Größen auf;
        # der Aufrufer führt den Neubau nach der Moduswahl aus.
        self.bandhoehe_anpassen()

    @staticmethod
    def _px(wert):
        """Pixel-Wert prüfen (Ganzzahl im sinnvollen Bereich) sonst None."""
        if isinstance(wert, bool) or not isinstance(wert, int):
            return None
        return wert if 20 <= wert <= 600 else None

    def set_bandhoehe(self, mindest=None, maximum=None):
        """Bandhöhe aus dem UI-Layout des Designers setzen (freier
        Pixel-Wert, z.B. 128 statt Moduswert 96). None = die Modus-
        Festwerte ``BAND_HOEHE``/``BAND_MAX`` gelten weiterhin.

        Die Bandkörper werden sofort nachgemessen - der Nutzer sieht die
        Änderung beim nächsten Start sofort, ohne dass das Band scrollt."""
        neu_min = self._px(mindest)
        neu_max = self._px(maximum)
        if neu_min is None and mindest is not None:
            return False          # unsinniger Wert: unverändert lassen
        if neu_max is None and maximum is not None:
            return False
        if neu_max is not None and neu_min is not None:
            neu_max = max(neu_max, neu_min)
        if (neu_min, neu_max) == (self._band_mindest, self._band_max_hoehe):
            return False
        self._band_mindest = neu_min
        self._band_max_hoehe = neu_max
        self.bandhoehe_anpassen()
        return True

    def toggle_ribbon(self):
        """Switch between the full and icon ribbon without hiding commands."""
        if self._hat_kassen_command_ribbon():
            return
        from ui.responsive_ribbon import presentation
        mode = 'klassisch' if presentation(self) != 'klassisch' else 'symbole'
        if self._persist_presentation:
            from settings import update_ribbon_presentation
            update_ribbon_presentation(mode)
        else:
            persist=getattr(self.window(),"server_save_ribbon_presentation",None)
            if callable(persist) and not persist(mode):return
        owner = getattr(self.window(), 'settings_tab', None)
        if owner is not None:
            owner.settings.update(ribbon_automatik=False, ribbon_darstellung=mode)
        self._presentation_preferences = (False, mode)
        self._collapsed = False
        update_ribbon_toggle_icon(self.btn_collapse, mode == "klassisch")
        self.bandhoehe_anpassen(nur_aktiv=True)
        mail = getattr(getattr(self.window(), "kommunikation_tab", None), "mail", None)
        if mail is not None and mail.isVisible():
            mail._sync_native_ribbon(self)

    def toggle_sidebar(self):
        """Kompatibilität zum Sidebar-Modus: klappt das Band ein/aus."""
        self.toggle_ribbon()

    def _toggle_max_restore(self):
        """Fenster-Button und Doppelklick verwenden denselben Pfad."""
        from ui.fenster_titelaktionen import maximieren_umschalten
        maximieren_umschalten(self.window())

    # ------------------------------------------------------ Frameless-Modus
    def set_native_caption_reserve(self, breite):
        breite = max(0, breite)
        if self.native_caption_spacer.minimumWidth() != breite:
            self.native_caption_spacer.setFixedWidth(breite)
        if self.native_caption_spacer.isHidden() == bool(breite):
            self.native_caption_spacer.setVisible(breite > 0)

    def set_frameless(self, frameless, native_mac=False):
        """Rahmenlosen Fenstermodus ein-/ausschalten.

        Versteckt die native Titelleiste (Qt.FramelessWindowHint) und
        zeigt stattdessen Minimieren/Maximieren/Schließen rechts in der
        Topbar; die Topbar dient als Drag-Handle. Farben/Widgets bleiben
        unverändert.

        native_mac=True (macOS mit pyobjc): Qt-Flags unangetastet
        lassen -- der FramelessHelper macht das Fenster über die
        NSWindow-StyleMask nativ rahmenlos (echte Ampel-Buttons,
        natives Resize/Fullscreen).
        """
        self._frameless = bool(frameless)
        w = self.window()
        if not native_mac:
            flags = w.windowFlags()
            if self._frameless:
                flags |= Qt.FramelessWindowHint
            else:
                flags &= ~Qt.FramelessWindowHint
            visible = w.isVisible()
            if visible:
                w.setWindowFlags(flags)
                w.show()
            else:
                w.setWindowFlags(flags)
        for b in self._window_buttons:
            b.setVisible(self._frameless)
        self._drag_pos = None

    def set_mac_traffic_lights(self, on):
        """macOS, nativer Rahmenlos-Modus: Platz für die echten
        Ampel-Buttons links in der Topbar schaffen und die eigenen
        Fenster-Buttons verstecken (Doppelbedienung vermeiden)."""
        self.mac_spacer.setVisible(bool(on))
        if on:
            for b in self._window_buttons:
                b.setVisible(False)

    def changeEvent(self, event):
        """Stylesheet-/Font-Wechsel (Theme-Umschaltung in den
        Einstellungen) ändert den Platzbedarf der Bandkörper: die
        Höhe neu messen, damit das feste Band vollständig sichtbar bleibt. Der Timer entprellt die Serie der
        Einzel-Events eines QApplication-Stylesheet-Wechsels."""
        if event.type() in (QEvent.StyleChange, QEvent.FontChange):
            timer = getattr(self, "_band_messen", None)
            if timer is not None:
                timer.start()
        super().changeEvent(event)

    def resizeEvent(self, event):
        """Topbar responsiv: erst Untertitel, dann Suche, Firmen-Auswahl
        und Marken-Text ausblenden, statt Elemente ineinander zu
        schieben (Fenster sehr schmal)."""
        super().resizeEvent(event)
        w = self.width()
        self._tabs_messen.start()
        self.sub_sidebar.setFixedWidth(165 if w < 1160 else 210)
        self.lbl_sub.setVisible(w >= 980)
        self.search_edit.setVisible(w >= 760)
        self.company_pick.setVisible(w >= 620)
        self._fit_topbar()
        # Fensterbreite ändert, welche Befehle ins Überlaufmenü kommen.
        # Der Timer entprellt die Serie der Resize-Events.
        timer = getattr(self, "_band_messen", None)
        if timer is not None:
            timer.start()

    def _fit_topbar(self):
        if not hasattr(self, 'brand_name'):
            return
        width = self.width()
        self.brand_name.setVisible(width >= 1000)
        self.search_edit.setVisible(width >= 760)
        self.company_pick.setVisible(width >= 620)
        self.company_pick.setMinimumContentsLength(6 if width < 1000 else 12)
        self.company_pick.setMaximumWidth(160 if width < 1000 else 260)
        self.user_name_lbl.setVisible(width >= 1100)
        self.user_role_lbl.setVisible(width >= 1100 and bool(self.user_role_lbl.text()))
        self.b_sperren.setText('Sperren' if width >= 1000 else '')

    def _topbar_mouse_press(self, event):
        """Frameless: Drag starten, wenn auf freie Topbar-Fläche geklickt
        wurde (childAt == None => kein Kind-Widget unter der Maus).

        Reihenfolge: nativer System-Drag (macOS-Tiling, Windows regelt
        das vorher schon über HTCAPTION) -> Qt-Drag als Fallback.
        """
        if self._frameless and event.button() == Qt.LeftButton \
                and self.topbar.childAt(event.position().toPoint()) is None:
            w = self.window()
            helper = getattr(w, "_frameless_helper", None)
            if helper is not None and helper.start_native_drag():
                event.accept()      # natives Drag-Drag-Loop übernimmt
                return
            self._drag_pos = event.globalPosition().toPoint() \
                - w.frameGeometry().topLeft()
            event.accept()
            return
        QFrame.mousePressEvent(self.topbar, event)

    def _topbar_mouse_move(self, event):
        if self._frameless and self._drag_pos is not None \
                and event.buttons() & Qt.LeftButton:
            gp = event.globalPosition().toPoint()
            # Linux: Fenster-Snap beim Randkontakt dem Fenstersystem
            # überlassen (startSystemMove bricht den Qt-Drag ab;
            # Windows regelt Drag+Snap über HTCAPTION, macOS über
            # startSystemMove im Nativen Pfad).
            if not getattr(self, "_is_windows", False) \
                    and not getattr(self, "_is_mac", False):
                screen = self.screen().availableGeometry() \
                    if self.screen() else None
                if screen is not None and gp.y() - screen.top() <= 2:
                    self._drag_pos = None
                    handle = self.window().windowHandle()
                    if handle is not None:
                        handle.startSystemMove()
                    event.accept()
                    return
            self.window().move(gp - self._drag_pos)
            event.accept()
            return
        QFrame.mouseMoveEvent(self.topbar, event)

    def _topbar_mouse_release(self, event):
        self._drag_pos = None
        QFrame.mouseReleaseEvent(self.topbar, event)

    def _topbar_double_click(self, event):
        """Freie Titelflaeche: derselbe Pfad wie Marke und Fensterknopf."""
        if event.button() == Qt.LeftButton:
            w = self.window()
            pruefer = getattr(w, "_ist_topbar_drag_flaeche", None)
            gp = event.globalPosition().toPoint()
            drag = pruefer(gp.x(), gp.y()) if callable(pruefer) else (
                self.topbar.childAt(event.position().toPoint()) is None)
            if drag is True:
                self._drag_pos = None
                self._toggle_max_restore()
                event.accept()
                return
        QFrame.mouseDoubleClickEvent(self.topbar, event)

    # ------------------------------------------------------ Topbar (wie Sidebar)
    def set_user(self, name, role=""):
        """Benutzer-Chip oben rechts: nur der Name (Quelle wie 'lokal'
        entfällt im Ribbon - die schlanke Topbar hat keinen Platz für
        die zweite Zeile). Die Info bleibt als Tooltip erhalten
        ('Name · Quelle'); role bleibt als Parameter kompatibel."""
        self.user_name_lbl.setText(name or "")
        self.user_role_lbl.setVisible(False)
        tip = name or ""
        if role:
            tip = f"{tip} · {role}" if tip else role
        self.user_btn.setToolTip(tip)
        self.user_name_lbl.setToolTip(tip)
        self.user_avatar.setToolTip(tip)
        pm = self._avatar_icon(name).pixmap(28, 28)
        self.user_avatar.setPixmap(pm)

    _avatar_icon = staticmethod(avatar_icon)


    def set_company_label(self, text):
        self.lbl_title.setToolTip(text or "")

    def set_kassen_badge(self, offen, text=""):
        """(Kompatibilitäts-Rest) Der Kassen-Status lebt in der
        Statusleiste des Hauptfensters (app.set_kassen_status);
        diese Shell-Methode hat nichts mehr zu tun."""
