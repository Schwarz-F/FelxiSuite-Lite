"""Nativer ReportLab-Designer: Sortware-Ribbon, Dokumentaktionen und Fenster."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
import tempfile
import uuid

from shiboken6 import isValid
from PySide6.QtCore import QMimeData, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPalette, QShortcut, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget, QFormLayout, QDialogButtonBox,
    QTreeWidget, QTreeWidgetItem, QStyle, QStyleOptionToolButton, QStylePainter, QInputDialog, QColorDialog,
)

from ui.compact_commands import CommandButton
from ui.ribbon import ICONS as RIBBON_ICONS, _RibbonTabButton, BAND_HOEHE
from ui.shell import svg_icon, ICON_AKZENT
from ui.qss_builder import app_qss_mit_theme, theme_anwenden, theme_werte
from ui.sizing import fit_to_screen
from ui.tab_style import RIBBON_TAB_INNEN
from ..vendor.desktop.icons import anwendungs_icon, ICONS as DESIGNER_ICONS
from ..vendor.desktop.theme import (
    ACCENT, ACCENT_HOVER, ACCENT_PRESSED, ACCENT_LIGHT,
    BG_DARK, BG_PANEL, BG_INPUT, BORDER, TEXT, WHITE,
)

DESIGNER_THEME = {
    "name": "ReportLab Document Designer",
    "bg_dark": BG_DARK, "bg_panel": BG_PANEL, "bg_input": BG_INPUT,
    "border": BORDER, "text": TEXT, "accent": ACCENT,
    "accent_hover": ACCENT_HOVER, "accent_pressed": ACCENT_PRESSED,
    "accent_text": WHITE,
}
BRAND = "ReportLab Document Designer"
MIME_ELEMENT = "application/x-sortware-reportlab-element"
_MODE_LABEL = {"standalone": "Entwurf", "template": "Vorlage",
               "output": "Ausgabetyp", "document": "Dokumenteditor"}


def designer_qss():
    """Gemeinsame Sortware-Farbregeln mit dem eigenen Violett-Tokensatz."""
    return app_qss_mit_theme(DESIGNER_THEME) + """
QScrollArea#designerTabsScroll { border: 0; background: transparent; }
QScrollArea#designerTabsScroll > QWidget > QWidget { background: transparent; }
QScrollArea#designerRibbonScroll { border: 0; border-radius: 0; background: transparent; }
QScrollArea#designerRibbonScroll > QWidget > QWidget { background: transparent; }
QFrame#designerRibbonTabs, QWidget#designerWorkspace, QWidget#designerContent, QWidget#designerContentInsets { background: transparent; }
QToolButton#designerQuickAction { border: 0; padding: 3px 6px; background: transparent; }
QToolButton#designerQuickAction:hover { background: palette(alternate-base); }
QLabel#designerDocStatus { color: palette(text); font-weight: 500; }
QFrame#designerStatusBar { background: palette(window); border-top: 1px solid palette(mid); }
"""


def designer_palette():
    w = theme_werte(DESIGNER_THEME)
    palette = QPalette()
    teile = {
        QPalette.Window: w["bg_dark"], QPalette.WindowText: w["text"],
        QPalette.Base: w["bg_input"], QPalette.AlternateBase: w["panel_dunkler2"],
        QPalette.Text: w["text"], QPalette.Button: w["neutral_button"],
        QPalette.ButtonText: w["text"], QPalette.Highlight: w["selection_surface"],
        QPalette.HighlightedText: w["accent_text"], QPalette.PlaceholderText: w["neutral_muted"],
        QPalette.ToolTipBase: w["bg_panel"], QPalette.ToolTipText: w["text"],
        QPalette.Link: w["accent"], QPalette.Mid: w["border"],
    }
    for role, color in teile.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.ButtonText, QPalette.Text):
        palette.setColor(QPalette.Disabled, role, QColor(w["neutral_disabled"]))
    return palette


def apply_designer_theme():
    """Nur im eigenständigen Designerprozess; eingebettete Widgets bleiben lokal."""
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Qt-Anwendung fehlt.")
    app.setStyle("Fusion")
    from PySide6.QtGui import QFont, QFontDatabase
    font = QFont()
    available = QFontDatabase.families()
    font.setFamilies([family for family in ("IBM Plex Sans", "Segoe UI", "Arial")
                      if family in available] or [app.font().family()])
    font.setPixelSize(13)
    app.setFont(font)
    theme_anwenden(app, DESIGNER_THEME, qss=designer_qss())
    app.setWindowIcon(anwendungs_icon())


# Native designer-specific functions use the same semantic accent palette as Sortware.
_ICON_ALIASES = {"new":"plus", "open":"folder", "redo":"undo", "close":"trash",
    "pdf":"file_text", "code":"chip", "book":"report", "layers":"group",
    "tools":"sliders", "text":"file_text", "logo":"file_text", "font":"file_text",
    "zoomin":"search", "zoomout":"search", "arrowup":"swap", "arrowdown":"swap",
    "arrowleft":"swap", "arrowright":"swap", "fullscreen":"sliders",
    "i_paragraph":"file_text", "i_heading":"file_text", "i_spacer":"sliders",
    "i_hr":"sliders", "i_list":"list", "i_code":"chip", "i_table":"grid",
    "i_image":"bild", "i_shapes":"bild", "i_chart_line":"report",
    "i_chart_bar":"report", "i_chart_pie":"report", "i_toc":"list",
    "i_pagenum":"file_text", "i_pagebreak":"file_move", "i_template":"file_move",
    "i_framebreak":"split", "i_keep":"group", "i_python":"chip",
    "i_rect":"bild", "i_text":"file_text", "i_line":"sliders",
    "bold":"edit", "italic":"edit", "underline":"edit", "alignLeft":"list",
    "alignCenter":"list", "alignRight":"list", "alignJustify":"list",
    "size":"edit", "signature":"edit", "spacing":"sliders", "geometry":"sliders"}
_LOCAL_ICON_PATHS = {
    "arrowleft": '<path d="M19 12H5M12 5l-7 7 7 7"/>',
    "arrowright": '<path d="M5 12h14M12 5l7 7-7 7"/>',
    "arrowup": RIBBON_ICONS["up"], "arrowdown": RIBBON_ICONS["down"],
    "font": '<path d="M4 20L12 4l8 16M7 14h10"/>',
    "size": '<path d="M4 20L10 6l6 14M6 15h8M20 5v8M17 8l3-3 3 3"/>',
    "bold": '<path d="M7 4h6a4 4 0 010 8H7V4zm0 8h7a4 4 0 010 8H7v-8z"/>',
    "italic": '<path d="M11 4h9M4 20h9M15 4L9 20"/>',
    "underline": '<path d="M7 4v8a5 5 0 0010 0V4M5 21h14"/>',
    "alignLeft": '<path d="M4 5h16M4 10h10M4 15h16M4 20h10"/>',
    "alignCenter": '<path d="M4 5h16M7 10h10M4 15h16M7 20h10"/>',
    "alignRight": '<path d="M4 5h16M10 10h10M4 15h16M10 20h10"/>',
    "alignJustify": '<path d="M4 5h16M4 10h16M4 15h16M4 20h16"/>',
    "spacing": '<path d="M8 5h12M8 12h12M8 19h12M4 4v16M1 7l3-3 3 3M1 17l3 3 3-3"/>',
    "geometry": '<rect x="7" y="7" width="13" height="13"/><path d="M3 13V3h10M3 3l4 4"/>',
    "signature": '<path d="M4 19h16M5 15c2-9 4-10 5-7 1 4-3 7 1 7s3-5 5-3l3 3"/>',
}

def designer_icon(key, size=24, paths=None):
    """Sortware-Aktionsfarben und eindeutige Piktogramme, auch in Menüs."""
    path = (paths or {}).get(key) or _LOCAL_ICON_PATHS.get(key) or DESIGNER_ICONS.get(key) or RIBBON_ICONS.get(key)
    if not path:
        from ..vendor.app.registry import ICONS
        path = ICONS.get(key)
    if not path:
        path = RIBBON_ICONS.get(_ICON_ALIASES.get(key), RIBBON_ICONS.get("_default"))
    return svg_icon(path or DESIGNER_ICONS["logo"], ICON_AKZENT.get(_ICON_ALIASES.get(key, key), TEXT), size)


class _DesignerSmallCommandButton(CommandButton):
    def bind_menu_action(self, action):
        self._menu_action = action
        self.setText(action.text())
        self.setIcon(action.icon())
        self.setToolTip(action.toolTip())
        self.setMenu(action.menu())
        self.setPopupMode(QToolButton.InstantPopup)
        action.changed.connect(self._sync_menu_action)
        self._sync_menu_action()

    def _sync_menu_action(self):
        self.setEnabled(self._menu_action.isEnabled())


class _DesignerCommandButton(_DesignerSmallCommandButton):
    """Native Qt style handles hover/pressed; measured icon/label don't clip."""
    def measure(self):
        self.ensurePolished()
        m = self.fontMetrics()
        menu_room = 12 if self.menu() else 0
        self.setFixedSize(max(54, m.horizontalAdvance(self.text()) + 24 + menu_room),
                          max(58, 24 + 6 + m.height() + 10))

    def paintEvent(self, event):
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        # Native style otherwise gives menu buttons variable space for text/icon.
        opt.text = ""
        opt.icon = QIcon()
        opt.features &= ~QStyleOptionToolButton.HasMenu
        p = QStylePainter(self)
        p.drawComplexControl(QStyle.CC_ToolButton, opt)
        icon = self.icon()
        mode = QIcon.Normal if self.isEnabled() else QIcon.Disabled
        state = QIcon.On if self.isChecked() else QIcon.Off
        from PySide6.QtCore import QRect
        metrics = self.fontMetrics()
        block = 24 + 4 + metrics.height()
        y = (self.height() - block) // 2
        icon.paint(p, QRect((self.width() - 24)//2, y, 24, 24),
                   Qt.AlignCenter, mode, state)
        color = self.palette().color(QPalette.ButtonText if self.isEnabled() else QPalette.PlaceholderText)
        p.setPen(color)
        label_rect = QRect(3, y+28, self.width()-6-(10 if self.menu() else 0), metrics.height())
        p.drawText(label_rect, Qt.AlignCenter | Qt.TextSingleLine, self.text())
        if self.menu():
            x, yy = self.width()-9, label_rect.center().y()
            p.drawLine(x-3, yy-2, x, yy+1)
            p.drawLine(x, yy+1, x+3, yy-2)
        p.end()


class DesignerRibbon(QWidget):
    """Gruppiertes natives Menüband mit den Sortware-Buttons und Styles."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("designerRibbonTabs")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.tabbar = QFrame(self)
        self.tabbar.setObjectName("ribbonTabBar")
        self.tabbar.setFixedHeight(36)
        self.tabbar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(self.tabbar)
        row.setContentsMargins(8, 1, 8, 1)
        row.setSpacing(2)
        self.file_button = QPushButton("Datei", self.tabbar)
        self.file_button.setObjectName("FileTab")
        self.file_button.setFixedSize(68, 31)
        self.file_menu = QMenu(self.file_button)
        self.file_button.setMenu(self.file_menu)
        row.addWidget(self.file_button)
        self.tabs_host = QWidget(self.tabbar)
        self.tabs_lay = QHBoxLayout(self.tabs_host)
        self.tabs_lay.setContentsMargins(0, 0, 0, 0)
        self.tabs_lay.setSpacing(1)
        self.tabs_host.setFixedHeight(34)
        self.tab_scroll = QScrollArea(self.tabbar)
        self.tab_scroll.setObjectName("designerTabsScroll")
        self.tab_scroll.setFrameShape(QFrame.NoFrame)
        self.tab_scroll.setWidgetResizable(False)
        self.tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tab_scroll.setFixedHeight(34)
        self.tab_scroll.setMinimumWidth(1)
        self.tab_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.tab_scroll.setWidget(self.tabs_host)
        self.tabs_left = QPushButton("‹", self.tabbar)
        self.tabs_right = QPushButton("›", self.tabbar)
        for arrow, direction in ((self.tabs_left,-1),(self.tabs_right,1)):
            arrow.setObjectName("ribbonTabArrow")
            arrow.setFixedSize(20, 32)
            arrow.setToolTip("Weitere Register anzeigen")
            arrow.setAccessibleName("Register nach links" if direction<0 else "Register nach rechts")
            arrow.clicked.connect(lambda checked=False,d=direction: self._scroll_tabs(d))
            arrow.hide()
        row.addWidget(self.tabs_left)
        row.addWidget(self.tab_scroll, 1)
        row.addWidget(self.tabs_right)
        self.tab_scroll.horizontalScrollBar().rangeChanged.connect(self._update_tab_arrows)
        self.tab_scroll.horizontalScrollBar().valueChanged.connect(self._update_tab_arrows)
        self._tabs_group = QButtonGroup(self)
        self._tabs_group.setExclusive(True)
        self.collapse_button = QPushButton(self.tabbar)
        self.collapse_button.setObjectName("RibbonCollapse")
        self.collapse_button.setFixedSize(29, 29)
        self.collapse_button.setCheckable(True)
        self.collapse_button.setAccessibleName("Menüband einklappen")
        self.collapse_button.setToolTip("Menüband einklappen / ausklappen")
        self.collapse_button.setIcon(designer_icon("layers", 16))
        row.addWidget(self.collapse_button)
        root.addWidget(self.tabbar)
        self.body_stack = QStackedWidget(self)
        self.body_stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.body_stack.setFixedHeight(BAND_HOEHE["normal"])
        root.addWidget(self.body_stack)
        kante = QFrame(self)
        kante.setObjectName("ribbonBandKante")
        kante.setFixedHeight(1)
        root.addWidget(kante)
        self.collapse_button.toggled.connect(lambda state: self.body_stack.setVisible(not state))
        self._tabs = {}

    def add_tab(self, title, groups):
        if title in self._tabs:
            raise ValueError(f"Register bereits vorhanden: {title}")
        btn = _RibbonTabButton(title, self.tabs_host)
        btn.setObjectName("ribbonTabBtn")
        btn.setCheckable(True)
        btn.ensurePolished()
        font = QFont(btn.font())
        font.setBold(True)
        width = max(btn.fontMetrics().horizontalAdvance(title), QFontMetrics(font).horizontalAdvance(title))
        btn.setFixedSize(max(54, width + 2 * RIBBON_TAB_INNEN + 4), max(32, QFontMetrics(font).height()+10))
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn.setToolTip(title)
        self._tabs_group.addButton(btn)
        self.tabs_lay.addWidget(btn)
        scroll = QScrollArea(self)
        scroll.setObjectName("designerRibbonScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        band = QFrame(scroll)
        band.setObjectName("ribbonBody")
        band.setMinimumHeight(BAND_HOEHE["normal"])
        h = QHBoxLayout(band)
        h.setContentsMargins(8, 2, 8, 2)
        h.setSpacing(2)
        for gi, (g_title, actions) in enumerate(groups):
            if not actions:
                continue
            if h.count():
                sep = QFrame(band)
                sep.setObjectName("RibbonSeparator")
                sep.setFixedWidth(1)
                h.addWidget(sep)
            group = QFrame(band)
            group.setObjectName("ribbonGroup")
            group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            col = QVBoxLayout(group)
            col.setContentsMargins(6, 4, 6, 2)
            col.setSpacing(2)
            buttons = QHBoxLayout()
            buttons.setSpacing(4)
            small = []
            for act in actions:
                compact = bool(act.property("formatProperty") or act.property("ribbonCompact"))
                command = _DesignerSmallCommandButton(group) if compact else _DesignerCommandButton(group)
                command.setObjectName("ribbonBtn")
                menu = act.menu()
                if menu is not None:
                    # QAction-with-menu as defaultAction is unreliable in Qt:
                    # setMenu may replace/remove the bound action, so wire
                    # the concrete menu separately and mirror action state.
                    command.bind_menu_action(act)
                else:
                    command.setDefaultAction(act)
                command.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if compact else Qt.ToolButtonTextUnderIcon)
                command.setIconSize(QSize(16, 16) if compact else QSize(24, 24))
                if compact:
                    command.ensurePolished()
                    command.setMinimumSize(command.fontMetrics().horizontalAdvance(act.text()) + 34 + (10 if act.menu() else 0), 26)
                else:
                    command.measure()
                command.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                command.setCursor(Qt.PointingHandCursor)
                command.setAccessibleName(act.text())
                if compact:
                    small.append(command)
                else:
                    command.measure()
                    buttons.addWidget(command)
            for i in range(0, len(small), 2):
                tiny = QVBoxLayout()
                tiny.setSpacing(2)
                for command in small[i:i+2]:
                    tiny.addWidget(command)
                tiny.addStretch(1)
                buttons.addLayout(tiny)
            col.addLayout(buttons)
            col.addStretch(1)
            label = QLabel(g_title, group)
            label.setObjectName("RibbonGroupLabel")
            label.setAlignment(Qt.AlignCenter)
            col.addWidget(label)
            h.addWidget(group)
        h.addStretch(1)
        scroll.setWidget(band)
        scroll.horizontalScrollBar().rangeChanged.connect(self._update_band_height)
        self.body_stack.addWidget(scroll)
        self._tabs[title] = (btn, scroll)
        QTimer.singleShot(0, self, self._measure)
        btn.clicked.connect(lambda checked=False, t=title: self.select_tab(t))
        if len(self._tabs) == 1:
            self.select_tab(title)
        return btn

    def _measure(self):
        self.file_button.ensurePolished()
        file_width = self.file_button.fontMetrics().horizontalAdvance(self.file_button.text())
        self.file_button.setFixedSize(max(84, file_width + 48, self.file_button.sizeHint().width()), 31)
        for btn, page in self._tabs.values():
            font = QFont(btn.font())
            font.setBold(True)
            width = max(btn.fontMetrics().horizontalAdvance(btn.text()), QFontMetrics(font).horizontalAdvance(btn.text()))
            btn.setFixedSize(max(54, width + 2*RIBBON_TAB_INNEN + 4),
                             max(32, QFontMetrics(font).height()+10))
            for command in page.findChildren(CommandButton):
                if isinstance(command, _DesignerCommandButton):
                    command.measure()
                else:
                    command.ensurePolished()
                    command.setMinimumSize(command.fontMetrics().horizontalAdvance(command.text()) + 34 + (10 if command.menu() else 0),
                                           max(26, command.fontMetrics().height() + 8))
        visible_tabs = [btn for btn,_ in self._tabs.values() if not btn.isHidden()]
        self.tabs_host.setFixedWidth(max(1, sum(b.width() for b in visible_tabs) +
                        max(0,len(visible_tabs)-1)*self.tabs_lay.spacing()))
        tab_height = max([32]+[b.height() for b in visible_tabs]) + 2
        self.tabs_host.setFixedHeight(tab_height)
        self.tab_scroll.setFixedHeight(tab_height)
        self.tabbar.setFixedHeight(max(36, tab_height+2))
        self._update_tab_arrows()
        self._update_band_height()

    def _scroll_tabs(self, direction):
        bar = self.tab_scroll.horizontalScrollBar()
        bar.setValue(bar.value()+direction*max(100,self.tab_scroll.width()//2))

    def _update_tab_arrows(self, *_):
        # Scrollbars can emit during native child destruction. The ribbon
        # wrapper may still exist while its scroll area or arrows are gone.
        if not all(isValid(widget) for widget in
                   (self, self.tab_scroll, self.tabs_host, self.tabs_left, self.tabs_right)):
            return
        # Measure available row width without already displayed arrows.
        room = self.tab_scroll.width() + sum(a.width()+2 for a in (self.tabs_left,self.tabs_right) if a.isVisible())
        overflow = self.tabs_host.width() > max(1, room)
        bar = self.tab_scroll.horizontalScrollBar()
        if bar is None or not isValid(bar):
            return
        for arrow in (self.tabs_left,self.tabs_right):
            if arrow.isHidden() == overflow:
                arrow.setVisible(overflow)
        self.tabs_left.setEnabled(overflow and bar.value()>bar.minimum())
        self.tabs_right.setEnabled(overflow and bar.value()<bar.maximum())

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self._measure)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self._update_band_height)
        QTimer.singleShot(0, self, self._update_tab_arrows)

    def select_tab(self, title):
        if title not in self._tabs:
            return False
        btn, body = self._tabs[title]
        if btn.isHidden():
            return False
        self.body_stack.setCurrentWidget(body)
        for name, (other, _) in self._tabs.items():
            active = name == title
            other.setChecked(active)
            if other.property("active") != active:
                other.setProperty("active", active)
                other.style().unpolish(other)
                other.style().polish(other)
        QTimer.singleShot(0, self, self._measure)
        return True

    def _update_band_height(self, *_):
        if not isValid(self) or not isValid(self.body_stack):
            return
        page = self.body_stack.currentWidget()
        if page is not None and not isValid(page):
            return
        extra = 0
        if isinstance(page, QScrollArea) and isValid(page):
            bar = page.horizontalScrollBar()
            if bar is None or not isValid(bar):
                return
            if bar.maximum() > bar.minimum():
                extra = bar.sizeHint().height()
        content = page.widget() if isinstance(page, QScrollArea) else None
        if content is not None and isValid(content):
            layout = content.layout()
            if layout is None or not isValid(layout):
                return
            layout.activate()
            needed = max(content.minimumSizeHint().height(), content.sizeHint().height())
        else:
            needed = 0
        target = max(BAND_HOEHE["normal"], needed) + extra
        if self.body_stack.height() != target:
            self.body_stack.setFixedHeight(target)

    def clear_tabs(self):
        for btn, page in self._tabs.values():
            self._tabs_group.removeButton(btn)
            self.tabs_lay.removeWidget(btn)
            self.body_stack.removeWidget(page)
            btn.deleteLater()
            page.deleteLater()
        self._tabs.clear()
        self.tabs_host.setFixedWidth(1)

    def set_tab_visible(self, title, visible):
        if title not in self._tabs:
            return
        btn, body = self._tabs[title]
        if btn.isHidden() == bool(visible):
            btn.setVisible(visible)
            QTimer.singleShot(0, self, self._measure)
        if not visible and self.body_stack.currentWidget() is body:
            for name, (other, _) in self._tabs.items():
                if not other.isHidden():
                    self.select_tab(name)
                    break


class DesignerChrome(QWidget):
    """Sortware-kompatible Kopfzeile und Ribbon für beide Designerfenster."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("designerWorkspace")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.topbar = QFrame(self)
        self.topbar.setObjectName("ribbonTopbar")
        self.topbar.setFixedHeight(40)
        top = QHBoxLayout(self.topbar)
        top.setContentsMargins(14, 2, 8, 2)
        top.setSpacing(10)
        self.brand_mark = QLabel(self.topbar)
        self.brand_mark.setObjectName("ribbonBrand")
        self.brand_mark.setPixmap(anwendungs_icon().pixmap(20, 20))
        top.addWidget(self.brand_mark)
        self.brand_name = QLabel(BRAND, self.topbar)
        self.brand_name.setObjectName("ribbonBrandName")
        top.addWidget(self.brand_name)
        top.addStretch(1)
        self.document_status = QLabel("", self.topbar)
        self.document_status.setObjectName("designerDocStatus")
        self.document_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.document_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(self.document_status, 1)
        self.native_caption_spacer = QWidget(self.topbar)
        self.native_caption_spacer.setFixedWidth(0)
        top.addWidget(self.native_caption_spacer)
        root.addWidget(self.topbar)
        self.ribbon = DesignerRibbon(self)
        self.tabbar = self.ribbon.tabbar
        self.file_menu = self.ribbon.file_menu
        root.addWidget(self.ribbon)
        self.stack = QStackedWidget(self)
        self.stack.setObjectName("designerContent")
        content = QWidget(self)
        content.setObjectName("designerContentInsets")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setSpacing(0)
        content_layout.addWidget(self.stack)
        root.addWidget(content, 1)
        footer = QFrame(self)
        footer.setObjectName("designerStatusBar")
        footer.setFixedHeight(23)
        b = QHBoxLayout(footer)
        b.setContentsMargins(9, 0, 9, 0)
        self.status_label = QLabel("Bereit", footer)
        self.status_label.setProperty("uiStatus", "secondary")
        b.addWidget(self.status_label, 1)
        root.addWidget(footer)

    def set_native_caption_reserve(self, px):
        if self.native_caption_spacer.width() != max(0, int(px)):
            self.native_caption_spacer.setFixedWidth(max(0, int(px)))

    def add_tab(self, title, groups):
        return self.ribbon.add_tab(title, groups)

    def add_content(self, widget):
        self.stack.addWidget(widget)
        self.stack.setCurrentWidget(widget)


def _atomic_write(path, data):
    """Bei Schreibfehlern bleibt die alte Datei erhalten."""
    path = Path(path)
    fd, temp = tempfile.mkstemp(prefix=".reportlab-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


class _LibraryChooser(QDialog):
    def __init__(self, session, parent):
        super().__init__(parent)
        self.setWindowTitle("Vorlage oder Ausgabetyp öffnen")
        outer = QVBoxLayout(self)
        self.scope = QComboBox(self)
        self.scope.addItem("Dokumentvorlagen", "templates")
        self.scope.addItem("Ausgabetypen / Briefköpfe", "outputs")
        self.scope.setCurrentIndex(1 if session.mode == "output" else 0)
        outer.addWidget(self.scope)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(["Name", "Dokumenttyp / Unternehmen", "Revision"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        outer.addWidget(self.tree, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel, self)
        outer.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.tree.itemDoubleClicked.connect(lambda *_: self.accept())
        self.tree.itemSelectionChanged.connect(
            lambda: self.buttons.button(QDialogButtonBox.Open).setEnabled(bool(self.tree.currentItem())))
        self.scope.currentIndexChanged.connect(self._fill)
        self._session = session
        self.error = QLabel("", self)
        outer.insertWidget(1, self.error)
        self.error.setWordWrap(True)
        fit_to_screen(self, 700, 500, min_w=480, min_h=330)
        self._fill()

    def _fill(self):
        self.tree.clear()
        try:
            for entry in self._session.templates(self.scope.currentData()):
                item = QTreeWidgetItem([str(entry.get("name", "")),
                    str(entry.get("dokumenttyp") or entry.get("unternehmen") or ""),
                    str(entry.get("revision", ""))])
                item.setData(0, Qt.UserRole, entry.get("id"))
                self.tree.addTopLevelItem(item)
            self.error.setText("")
        except Exception as exc:
            self.error.setText(str(exc))
        self.tree.resizeColumnToContents(0)
        self.tree.resizeColumnToContents(1)
        self.buttons.button(QDialogButtonBox.Open).setEnabled(bool(self.tree.currentItem()))

    def accept(self):
        if self.tree.currentItem() and self.tree.currentItem().data(0, Qt.UserRole):
            super().accept()

    def selected(self):
        return self.tree.currentItem().data(0, Qt.UserRole), self.scope.currentData()


class DesignerWorkspace(DesignerChrome):
    """Editor-Arbeitsbereich für den eigenständigen und eingebetteten Designer."""

    cancel_requested = Signal()
    host_action_requested = Signal()

    def __init__(self, model, parent=None, embedded=False):
        super().__init__(parent)
        self.model = model
        self.embedded = embedded
        from .canvas import NativeCanvas
        from .inspector import PropertyInspector
        self.canvas = NativeCanvas(model, self)
        self.inspector = PropertyInspector(model, self)
        self.inspector.host_action_handler = self.request_host_action
        if hasattr(self.canvas, "host_field_requested"):
            self.canvas.host_field_requested.connect(lambda key:
                self._run(lambda: self.request_host_action("contract-field:" + key)))
        if hasattr(self.canvas, "host_action_requested"):
            self.canvas.host_action_requested.connect(lambda action:
                self._run(lambda: self.request_host_action(action)))
        if hasattr(self.canvas, "element_data_requested"):
            self.canvas.element_data_requested.connect(lambda ident:
                self._run(lambda: self.inspector.edit_element_data(ident)))
        self.inspector.setMinimumWidth(235)
        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.addWidget(self.canvas)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([1000, 330])
        self.add_content(self.splitter)
        self.setPalette(designer_palette())
        if embedded:
            self._embedded_glass_signature = None
            self._apply_embedded_glass()
        self._standalone_path = None
        self.actions = {}
        self._build_actions()
        self._quick_buttons = []
        if self.model.session.mode == "document":
            top = self.topbar.layout()
            for key in ("hostEdit", "hostCreate"):
                btn = QToolButton(self.topbar)
                btn.setObjectName("designerQuickAction")
                btn.setDefaultAction(self.actions[key])
                btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                btn.setIconSize(QSize(16, 16))
                btn.setAutoRaise(True)
                top.insertWidget(top.count()-1, btn)
                self._quick_buttons.append(btn)
        self._build_ribbon()
        # Standard-Tastenkürzel nur im Strukturbaum, damit Texteingaben
        # und ihre eigene Zwischenablage unverändert funktionieren.
        for key, sequence in (("copy", QKeySequence.Copy), ("paste", QKeySequence.Paste)):
            shortcut = QShortcut(QKeySequence(sequence), self.canvas.tree)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(lambda k=key: self.actions[k].trigger()
                                       if self.actions[k].isEnabled() else None)
        self.model.changed.connect(self._state_changed)
        self.model.selection_changed.connect(self._state_changed)
        self.model.saved.connect(self._state_changed)
        QApplication.clipboard().dataChanged.connect(self._state_changed)
        if hasattr(self.canvas, "preview_status"):
            self.canvas.preview_status.connect(self.status_label.setText)
        self._state_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Native titlebar buttons reserve the rightmost pixels. On narrow
        # screens only duplicate top-bar actions switch to icons; the full
        # labeled actions are always accessible via the Start ribbon.
        quick = getattr(self, "_quick_buttons", [])
        if quick:
            required = (self.brand_name.sizeHint().width() + 20 +
                        sum(b.fontMetrics().horizontalAdvance(b.text())+42 for b in quick) +
                        self.native_caption_spacer.width() + 160)
            style = Qt.ToolButtonTextBesideIcon if self.width() >= required else Qt.ToolButtonIconOnly
            for b in quick:
                if b.toolButtonStyle() != style:
                    b.setToolButtonStyle(style)

    def _apply_embedded_glass(self):
        if not self.embedded:
            return
        native_glass = getattr(self.window(), "_native_designer_glass", None)
        if native_glass is not None:
            # Nach der Promotion liegt allein auf dem echten Fenster der
            # komplette Designer- und Glasstil. Keine zweite Style-Kaskade
            # auf Workspace/Titelleiste, auch nicht im Start-Zeitfenster.
            self._embedded_glass_signature = None
            if self.styleSheet():
                self.setStyleSheet("")
            return
        host_glass = getattr(self.window(), "_dokument_glas", None)
        enabled = bool(host_glass and host_glass.aktiv)
        source = native_glass or getattr(host_glass, "quelle", None)
        stufe = getattr(source, "stufe", "ausgewogen")
        signature = (enabled, stufe, bool(native_glass), self.objectName())
        if signature == self._embedded_glass_signature:
            return
        self._embedded_glass_signature = signature
        qss = designer_qss()
        if enabled:
            from ui.fensterglas import _glas_qss
            qss += _glas_qss(designer_palette(), stufe, nativ=True)
            if self.objectName() != "fensterglasShell":
                qss = qss.replace("#fensterglasShell", "#designerWorkspace")
        self.setStyleSheet(qss)

    def showEvent(self, event):
        super().showEvent(event)
        if self.embedded:
            # Host aktiviert DWM nach dem nativen Show-Ereignis.
            QTimer.singleShot(0, self, self._apply_embedded_glass)
            QTimer.singleShot(160, self, self._apply_embedded_glass)

    def _action(self, key, title, icon, callback, shortcut=None):
        action = QAction(designer_icon(icon), title, self)
        action.setObjectName("designerAction_" + key)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        action.triggered.connect(lambda checked=False, cb=callback: self._run(cb))
        self.addAction(action)
        self.actions[key] = action
        return action

    def _run(self, callback):
        try:
            return callback()
        except Exception as exc:
            self.status_label.setText(str(exc))
            QMessageBox.warning(self, "ReportLab Designer", str(exc))
            return False

    def _build_actions(self):
        a = self._action
        a("new", "Neu", "new", self.new_document, "Ctrl+N")
        a("open", "Öffnen", "open", self.open_document, "Ctrl+O")
        a("save", "Speichern", "save", self.save, "Ctrl+S")
        a("saveAs", "Speichern unter", "save", lambda: self.save(as_new=True), "Ctrl+Shift+S")
        a("undo", "Rückgängig", "undo", self.model.undo, "Ctrl+Z")
        a("redo", "Wiederholen", "redo", self.model.redo, "Ctrl+Y")
        a("copy", "Kopieren", "copy", self.copy_element)
        a("paste", "Einfügen", "copy", self.paste_element)
        a("duplicate", "Duplizieren", "copy", self.model.duplicate)
        a("delete", "Entfernen", "trash", self.model.delete)
        a("up", "Nach oben", "arrowup", lambda: self.move_selected(-1))
        a("down", "Nach unten", "arrowdown", lambda: self.move_selected(1))
        a("outline", "Struktur", "layers", self.canvas.focus_outline)
        a("element", "Eigenschaften", "tools", self.edit_selection)
        a("page", "Seitenformat", "logo", self.inspector.show_page_settings)
        a("style", "Stile", "tools", self.inspector.show_styles)
        a("meta", "Metadaten", "book", self.inspector.show_metadata)
        a("build", "Seitenaufbau", "layers", self.inspector.show_build_settings)
        a("fonts", "Schriften", "text", self.inspector.show_fonts)
        a("vars", "Variablen", "list", self.inspector.show_variables)
        a("clause", "Klausel", "new", self.model.add_contract_clause)
        a("draft", "Vertragsentwurf", "book", self.inspector.show_contract_draft)
        a("output", "Ausgabeformat", "logo", self.inspector.show_output_settings)
        a("pdf", "PDF exportieren", "pdf", lambda: self.export("pdf"))
        a("code", "Python-Code", "code", lambda: self.export("code"))
        a("docs", "Dokumentation", "book", lambda: self.export("docs"))
        a("docsJson", "Dokumentationsdaten (JSON)", "book", lambda: self.export("json"))
        a("preview", "Aktualisieren", "refresh", self.refresh_preview, "F5")
        a("zoomIn", "Vergrößern", "zoomin", self.canvas.zoom_in)
        a("zoomOut", "Verkleinern", "zoomout", self.canvas.zoom_out)
        a("fit", "Ganze Seite", "fullscreen", self.canvas.fit_page)
        a("prevPage", "Vorherige Seite", "arrowleft", self.canvas.previous_page)
        a("nextPage", "Nächste Seite", "arrowright", self.canvas.next_page)
        a("hostSync", "Daten übernehmen", "refresh", lambda: self.request_host_action("sync"))
        a("hostCreate", "Anlegen / Übernehmen", "check", lambda: self.request_host_action("create"))
        a("hostCancel", "Abbrechen", "close", lambda: self.request_host_action("cancel"))
        a("hostFormats", "Ausgabetypen", "logo", lambda: self.request_host_action("output-formats"))
        a("hostEdit", "Dokumentdaten bearbeiten", "edit", self.edit_host_data)
        self.actions["hostData"] = QAction(designer_icon("list"), "Datenbereiche", self)
        self.actions["hostData"].setMenu(QMenu(self))
        self.actions["hostData"].setObjectName("designerAction_hostData")
        self._build_format_actions()
        for key in ("page", "build", "meta", "geometry", "up", "down", "outline", "style", "fonts"):
            self.actions[key].setProperty("ribbonCompact", True)
        self._insert = {}
        self._menus = []

    def _format(self, key, value):
        if not self._commit():
            return False
        return self.inspector.format_value(key, value)

    def _format_toggle(self, key):
        current = self.inspector.format_state()
        return self._format(key, not bool(current.get(key)))

    def _format_menu(self, key, title, icon, prop):
        action = QAction(designer_icon(icon), title, self)
        action.setObjectName("designerAction_" + key)
        menu = QMenu(self)
        menu.setObjectName("ribbonSubMenu")
        action.setMenu(menu)
        action.setProperty("formatProperty", prop)
        self.actions[key] = action
        return action

    def _build_format_actions(self):
        a = self._action
        for key, title, icon, prop in (
            ("formatStyle", "Absatzstil", "i_paragraph", "style"),
            ("formatFont", "Schriftart", "font", "fontName"),
            ("formatSize", "Schriftgröße", "size", "fontSize"),
            ("formatSpacing", "Abstände", "spacing", "leading"),
        ):
            self._format_menu(key, title, icon, prop)
        for key, title, icon, prop in (("formatBold","Fett","bold","bold"),
            ("formatItalic","Kursiv","italic","italic"), ("formatUnderline","Unterstreichen","underline","underline")):
            act = a(key, title, icon, lambda p=prop: self._format_toggle(p))
            act.setCheckable(True)
            act.setProperty("formatProperty", prop)
        for key, title, icon, value in (("formatLeft","Links","alignLeft","left"),
            ("formatCenter","Zentriert","alignCenter","center"),
            ("formatRight","Rechts","alignRight","right"),
            ("formatJustify","Blocksatz","alignJustify","justify")):
            act = a(key, title, icon, lambda v=value: self._format("align",v))
            act.setCheckable(True)
            act.setProperty("formatProperty","align")
            act.setData(value)
        color = a("formatColor", "Schriftfarbe", "edit", self._format_color)
        color.setProperty("formatProperty", "textColor")
        a("geometry", "Position / Größe", "geometry", self.inspector.geometry)
        a("tableData", "Tabellendaten", "i_table", lambda: self.inspector.table_operation("data"))
        a("tableCommands", "Tabellenformat", "grid", lambda: self.inspector.table_operation("commands"))

    def _format_color(self):
        value = self.inspector.format_state().get("textColor", "#000000")
        chosen = QColorDialog.getColor(QColor(value), self, "Schriftfarbe")
        return chosen.isValid() and self._format("textColor", chosen.name())

    def _format_custom_number(self, prop):
        current = self.inspector.format_state().get(prop) or 12
        val, ok = QInputDialog.getDouble(self, "Eigener Wert", "Punkt (pt)", float(current), 1, 200 if prop=="fontSize" else 300, 1)
        return ok and self._format(prop, val)

    def _format_menu_items(self, name, values, active):
        action = self.actions[name]
        menu = action.menu()
        prop = action.property("formatProperty")
        # Update menus on selection, not on every keystroke.
        sig = (tuple(values), str(active))
        if getattr(menu,"_format_sig",None) == sig:
            return
        menu._format_sig = sig
        menu.clear()
        for title, value in values:
            item = menu.addAction(designer_icon("check" if value == active else "file_text",16), str(title))
            item.setCheckable(True)
            item.setChecked(value == active)
            item.triggered.connect(lambda checked=False,p=prop,v=value:self._run(lambda:self._format(p,v)))
        if prop in ("fontSize","leading"):
            menu.addSeparator()
            custom = menu.addAction(designer_icon("edit",16), "Eigener Wert …")
            custom.triggered.connect(lambda checked=False,p=prop: self._run(lambda:self._format_custom_number(p)))

    def _format_state_changed(self):
        state = self.inspector.format_state()
        supported = set(state.get("_supported", []))
        reg = self.model.session.registry()
        for key, action in self.actions.items():
            prop = action.property("formatProperty")
            if prop:
                action.setEnabled(prop in supported)
                if action.isCheckable():
                    action.setChecked(state.get(prop) == action.data() if prop=="align" else bool(state.get(prop)))
        styles = [(name,name) for name in sorted(reg.get("style_names",[]),key=str.casefold)]
        fonts = []
        for f in reg.get("fonts",[]):
            val=f.get("value",f.get("name")) if isinstance(f,dict) else f
            if val:
                fonts.append((str(val),val))
        fonts.sort(key=lambda i:i[0].casefold())
        self._format_menu_items("formatStyle", styles, state.get("style"))
        self._format_menu_items("formatFont", fonts, state.get("fontName"))
        self._format_menu_items("formatSize", [(f"{n} pt",n) for n in (8,9,10,11,12,14,16,18,20,24,28,32,36,48,60,72)], state.get("fontSize"))
        self._format_menu_items("formatSpacing",[(f"{n} pt",n) for n in (8,10,12,14,16,18,20,24,28,32,36)],state.get("leading"))
        selected=self.model.node()
        typ=str((selected or {}).get("type",""))
        self.actions["geometry"].setEnabled(bool(selected))
        for key in ("tableData","tableCommands"):
            self.actions[key].setEnabled(typ.startswith("table"))

    def _group(self, title, keys):
        return title, [self.actions[k] for k in keys if k in self.actions]

    def _build_ribbon(self):
        self.ribbon.clear_tabs()
        self.file_menu.clear()
        mode = self.model.session.mode
        for key in ("new", "open", "save", "saveAs", "pdf", "code", "docs", "docsJson"):
            if key == "saveAs" and mode != "standalone":
                continue
            if key in ("new", "open") and mode == "document":
                continue
            self.file_menu.addAction(self.actions[key])
        self.add_tab("Start", [
            *([self._group("Dokument", ["hostEdit", "hostCreate", "hostCancel"])] if mode == "document" else []),
            self._group("Datei", ["save"] if mode == "document" else ["new", "open", "save"]),
            self._group("Zwischenablage", ["copy", "paste", "duplicate", "delete"]),
            self._group("Bearbeiten", ["undo", "redo", "element"]),
        ])
        self.add_tab("Einfügen", self._insert_groups())
        self.add_tab("Layout", [
            self._group("Seite", ["page", "build", "meta"]),
            self._group("Schrift", ["formatStyle", "formatFont", "formatSize", "formatBold", "formatItalic", "formatUnderline", "formatColor"]),
            self._group("Absatz", ["formatLeft", "formatCenter", "formatRight", "formatJustify", "formatSpacing"]),
            self._group("Objekt", ["geometry", "up", "down", "outline"]),
        ])
        data = [self._group("Feldauswahl", ["vars"]),
                self._group("Vorlagen", ["style", "fonts"])]
        if mode == "document":
            data.extend([self._group("Sortware", ["hostEdit", "hostData", "hostSync", "hostFormats"]),
                         self._group("Dokument", ["hostCreate", "hostCancel"])])
        else:
            if mode == "output":
                data.append(self._group("Ausgabe", ["output"]))
            data.append(self._group("Vertragsgestaltung", ["clause", "draft"]))
        if mode == "document" and self.model.session.host.get("contractClauses"):
            data.append(self._group("Vertragsgestaltung", ["clause", "draft"]))
        self.add_tab("Daten", data)
        self.add_tab("Vorschau", [
            self._group("Ansicht", ["preview", "zoomIn", "zoomOut", "fit"]),
            self._group("Seiten", ["prevPage", "nextPage"]),
            self._group("Export", ["pdf", "code", "docs"]),
        ])
        for tab, grp in (("Tabelle", ["tableData", "tableCommands", "geometry", "element", "vars", "duplicate"]),
                         ("Bild", ["geometry", "element", "duplicate", "delete"]),
                         ("Klausel", ["element", "clause", "vars", "up", "down"])):
            self.add_tab(tab, [self._group(tab, grp)])
            self.ribbon.set_tab_visible(tab, False)
        self.ribbon.select_tab("Start")

    def _insert_groups(self):
        """Registry bleibt die einzige Quelle aller erlaubten Bausteine."""
        for action in self._insert.values():
            action.deleteLater()
        for menu in getattr(self, "_menus", []):
            menu.deleteLater()
        self._insert = {}
        self._menus = []
        groups = []
        reg = self.model.session.registry()
        elements = [] if self.model.session.mode == "output" else reg.get("elements", [])
        decorations = reg.get("decorations", [])
        by_type = {d["type"]: d for d in elements}
        common = []
        for typ in ("paragraph", "table", "image", "signature_block", "page_break"):
            if typ in by_type:
                common.append(self._insert_action(by_type[typ], "story", reg))
        if common:
            groups.append(("Schnelleinfügen", common))
        menus = []
        for group in reg.get("groups", []):
            descs = [d for d in elements if d.get("group") == group["key"]]
            if not descs:
                continue
            menus.append(self._insert_menu(group["label"].replace("&","und"), descs, "story", reg, group["key"]))
        if decorations:
            menus.append(self._insert_menu("Kopf- / Fußzeile", decorations, "all", reg, "deko"))
        if menus:
            groups.append(("Alle Bausteine", menus))
        return groups

    def _insert_action(self, desc, zone, reg):
        typ = desc["type"]
        ident = (typ, zone)
        if ident not in self._insert:
            a = QAction(designer_icon("signature" if typ == "signature_block" else desc.get("icon", "i_shapes"), paths=reg.get("icons")),
                        desc["label"], self)
            a.setObjectName("designerInsert_" + typ)
            a.setToolTip(desc.get("doc", desc["label"]))
            a.triggered.connect(lambda checked=False, t=typ, z=zone:
                                self._run(lambda: self.insert_element(t, z)))
            self._insert[ident] = a
        return self._insert[ident]

    def _insert_menu(self, label, entries, zone, reg, category="text"):
        key = {"text":"i_paragraph", "tabellen":"i_table", "medien":"i_image",
               "diagramme":"i_chart_bar", "seiten":"i_pagebreak", "erweitert":"i_keep",
               "deko":"i_template"}.get(category,"i_shapes")
        button = QAction(designer_icon(key), label, self)
        menu = QMenu(self)
        for desc in sorted(entries, key=lambda d: d["label"].casefold()):
            menu.addAction(self._insert_action(desc, zone, reg))
        button.setMenu(menu)
        self._menus.extend((button, menu))
        return button

    def _state_changed(self, *_):
        session = self.model.session
        name = session.name or self.model.spec.get("name") or "Dokument"
        mode = _MODE_LABEL.get(session.mode, session.mode)
        info = f"{mode} · {name}" + (" •" if self.model.dirty else "")
        self.document_status.setText(info)
        self.document_status.setToolTip(info)
        self.actions["save"].setEnabled(True)
        central = bool(getattr(session,"central_design",False))
        self.actions["new"].setEnabled(session.mode != "document" and not central)
        self.actions["open"].setEnabled(session.mode != "document" and not central)
        self.actions["saveAs"].setEnabled(session.mode == "standalone")
        self.actions["undo"].setEnabled(bool(self.model.can_undo))
        self.actions["redo"].setEnabled(bool(self.model.can_redo))
        selected = self.model.node()
        for key in ("copy", "duplicate", "delete", "up", "down", "element"):
            self.actions[key].setEnabled(bool(selected))
        mime = QApplication.clipboard().mimeData()
        self.actions["paste"].setEnabled(bool(mime and mime.hasFormat(MIME_ELEMENT)))
        host = session.host or {}
        self.actions["clause"].setEnabled(session.mode != "output" and
            (session.mode != "document" or bool(host.get("contractClauses"))))
        self.actions["draft"].setEnabled(self.actions["clause"].isEnabled())
        if central:
            for key in ("clause","draft","fonts","code","docs","docsJson"):
                self.actions[key].setEnabled(False)

        typ = str((selected or {}).get("type", ""))
        self.ribbon.set_tab_visible("Tabelle", typ.startswith("table"))
        self.ribbon.set_tab_visible("Bild", typ in ("image", "drawing", "draw_image"))
        self.ribbon.set_tab_visible("Klausel", bool(selected and
            ((selected.get("props") or {}).get("sortwareContractClause") or
             str(selected.get("id","")).startswith("sortware-entwurfsklausel-"))))
        m = self.actions["hostData"].menu()
        tabs = host.get("tabs") or []
        if tuple(tabs) != getattr(self, "_host_tabs", None):
            self._host_tabs = tuple(tabs)
            m.clear()
            for tab in tabs:
                action = m.addAction(designer_icon("file_text", 16), str(tab))
                action.triggered.connect(lambda checked=False, t=tab:
                    self._run(lambda: self.request_host_action("tab:" + str(t))))
        self.actions["hostData"].setEnabled(bool(tabs))
        self.actions["hostEdit"].setEnabled(bool(tabs))
        self._format_state_changed()

    def edit_host_data(self):
        tabs = self.model.session.host.get("tabs") or []
        if not tabs:
            return False
        tab = next((t for t in tabs if str(t).casefold() == "allgemein"), tabs[0])
        return self.request_host_action("tab:" + str(tab))

    def insert_element(self, typ, zone="story"):
        selected = self.model.selected_id
        loc = self.model.location(selected) if selected else None
        if loc and zone == "story" and loc[0] == "story":
            self.model.add_element(typ, zone=zone, parent_id=loc[1], index=loc[2] + 1)
        else:
            if zone != "story" and loc and loc[0] in ("all", "first", "later"):
                zone = loc[0]
            if typ == "din_address":
                zone = "first"
            self.model.add_element(typ, zone=zone)

    def move_selected(self, direction):
        loc = self.model.location(self.model.selected_id)
        if loc:
            self.model.move(self.model.selected_id, loc[0], loc[1],
                            max(0, loc[2] + (2 if direction > 0 else -1)))

    def edit_selection(self):
        if hasattr(self.inspector, "show_element"):
            self.inspector.show_element()
        else:
            self.model.selection_changed.emit(self.model.selected_id)
        self.inspector.setFocus()

    def copy_element(self):
        node = self.model.node()
        if not node:
            return
        loc = self.model.location(node["id"])
        mime = QMimeData()
        mime.setData(MIME_ELEMENT, json.dumps({"node": node, "zone": loc[0]},
                                            ensure_ascii=False).encode("utf-8"))
        QApplication.clipboard().setMimeData(mime)

    def paste_element(self):
        mime = QApplication.clipboard().mimeData()
        if not mime or not mime.hasFormat(MIME_ELEMENT):
            return
        raw = bytes(mime.data(MIME_ELEMENT))
        if len(raw) > 5_000_000:
            raise ValueError("Zwischenablage zu groß.")
        payload = json.loads(raw.decode("utf-8"))
        node = copy.deepcopy(payload["node"])
        zone = payload.get("zone", "story")
        registry = self.model.session.registry()
        allowed = {d["type"] for d in registry.get(
            "elements" if zone == "story" else "decorations", [])}
        if (node["type"] not in allowed or zone not in ("story", "all", "first", "later")
                or (zone == "story" and self.model.session.mode == "output")):
            raise ValueError("Dieser Baustein passt nicht zum Dokument.")
        previous_id = node.get("id", "")
        clause = bool((node.get("props") or {}).get("sortwareContractClause"))
        new_id = ("sortware-entwurfsklausel-" if clause else "n-") + uuid.uuid4().hex
        def ids(n, top=False):
            old = n.get("id", "")
            n["id"] = (new_id if top else new_id + old[len(previous_id):]
                       if clause and old.startswith(previous_id + "-")
                       else "n-" + uuid.uuid4().hex)
            for child in n.get("children") or []:
                ids(child)
        ids(node, top=True)
        self.model.edit_document(lambda spec: (spec.setdefault("story", []) if zone == "story"
            else spec.setdefault("decorations", {}).setdefault(zone, [])).append(node),
                                 "Baustein eingefügt")
        self.model.select(node["id"])

    def _commit(self):
        for editor in (self.canvas, self.inspector):
            commit = getattr(editor, "commit_pending", None)
            if callable(commit) and commit() is False:
                return False
        return True

    def confirm_discard(self):
        if not self._commit():
            return False
        if not self.model.dirty:
            return True
        result = QMessageBox.question(self, "Ungespeicherte Änderungen",
            "Änderungen vor dem Verlassen speichern?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if result == QMessageBox.Save:
            return bool(self._run(self.save))
        return result == QMessageBox.Discard

    def save(self, as_new=False):
        if not self._commit():
            return False
        if self.model.session.mode == "standalone":
            path = None if as_new else self._standalone_path
            if path is None:
                chosen, _ = QFileDialog.getSaveFileName(self, "Designer-Entwurf speichern",
                    str(self.model.session.name or "Dokument") + ".json", "ReportLab-Vorlage (*.json)")
                if not chosen:
                    return False
                path = Path(chosen)
                if not path.suffix:
                    path = path.with_suffix(".json")
            # Model mutations are validated before commit; a draft whose
            # PDF layout is temporarily invalid can still be saved as JSON.
            _atomic_write(path, json.dumps(self.model.spec, ensure_ascii=False, indent=2).encode("utf-8"))
            self._standalone_path = path
        self.model.save()
        self.status_label.setText("Gespeichert")
        return True

    def new_document(self):
        if getattr(self.model.session,"central_design",False):return False
        if not self.confirm_discard():
            return False
        from .session import NativeSession
        mode = self.model.session.mode
        if mode == "document":
            return False
        if mode == "standalone":
            self.model.reset_session(NativeSession())
            self._standalone_path = None
        else:
            dialog = QDialog(self)
            dialog.setWindowTitle("Neue Vorlage")
            form = QFormLayout(dialog)
            name = QLineEdit(dialog)
            scope = QComboBox(dialog)
            scope.addItem("Dokumentvorlage", "templates")
            scope.addItem("Ausgabetyp / Briefkopf", "outputs")
            scope.setCurrentIndex(1 if mode == "output" else 0)
            typ = QLineEdit(dialog)
            def combo(values):
                box = QComboBox(dialog)
                for label, value in values:
                    box.addItem(label, value)
                return box
            art = combo([("Digital", "digital"), ("Brief", "brief")])
            envelope = combo([(x, x) for x in ("din-lang", "c6-5", "c5", "c4", "ohne-fenster")])
            size = combo([(x, x) for x in self.model.session.registry()["page_sizes"]])
            orientation = combo([("Hochformat", "portrait"), ("Querformat", "landscape")])
            brief = combo([("Form B", "B"), ("Form A", "A")])
            form.addRow("Name", name)
            form.addRow("Bereich", scope)
            form.addRow("Dokumenttyp", typ)
            form.addRow("Ausgabe", art)
            form.addRow("Umschlag", envelope)
            form.addRow("Papierformat", size)
            form.addRow("Ausrichtung", orientation)
            form.addRow("Briefbogen", brief)
            def output_fields():
                output = scope.currentData() == "outputs"
                for widget in (art, envelope, size, orientation, brief):
                    form.setRowVisible(widget, output)
            scope.currentIndexChanged.connect(output_fields)
            output_fields()
            bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dialog)
            bb.accepted.connect(dialog.accept)
            bb.rejected.connect(dialog.reject)
            form.addRow(bb)
            fit_to_screen(dialog, 490, 400, min_w=350, min_h=250)
            if dialog.exec() != QDialog.Accepted or not name.text().strip():
                return False
            self.model.session.new_template(name.text().strip(), scope=scope.currentData(),
                                            dokumenttyp=typ.text().strip(), art=art.currentData(),
                                            umschlag=envelope.currentData(), size=size.currentData(),
                                            orientation=orientation.currentData(), brief_form=brief.currentData())
            self.model.reload()
        self._build_ribbon()
        self._state_changed()
        return True

    def open_document(self):
        if getattr(self.model.session,"central_design",False):return False
        if not self.confirm_discard():
            return False
        from .session import NativeSession
        mode = self.model.session.mode
        if mode == "document":
            return False
        if mode == "standalone":
            chosen, _ = QFileDialog.getOpenFileName(self, "ReportLab-Vorlage öffnen", "", "Vorlage (*.json)")
            if not chosen:
                return False
            path = Path(chosen)
            if path.stat().st_size > 5_000_000:
                raise ValueError("Vorlage zu groß.")
            self.model.reset_session(NativeSession(spec=json.loads(path.read_text(encoding="utf-8"))))
            self._standalone_path = path
        else:
            dialog = _LibraryChooser(self.model.session, self)
            if dialog.exec() != QDialog.Accepted:
                return False
            ident, scope = dialog.selected()
            self.model.session.select_template(ident, scope)
            self.model.reload()
        self._build_ribbon()
        self._state_changed()
        return True

    def refresh_preview(self):
        if self._commit():
            self.canvas.refresh_preview()

    def export(self, typ):
        if not self._commit():
            return False
        options = {"pdf": (".pdf", "PDF (*.pdf)"),
                   "code": (".py", "Python (*.py)"),
                   "docs": (".md", "Markdown (*.md)"),
                   "json": (".json", "JSON-Dokumentation (*.json)")}
        suffix, filt = options[typ]
        path, _ = QFileDialog.getSaveFileName(self, "Export speichern",
            str(self.model.session.name or "Dokument") + suffix, filt)
        if not path:
            return False
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(suffix)
        if typ == "pdf":
            data = self.model.render_pdf()
        elif typ == "code":
            data = self.model.session.export_code(self.model.spec)
        else:
            data = self.model.session.export_docs(self.model.spec,
                     format="json" if typ == "json" else "markdown", include_code=True)
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False, indent=2)
        if isinstance(data, str):
            data = data.encode("utf-8")
        _atomic_write(path, data)
        self.status_label.setText("Export gespeichert")
        return True

    def request_host_action(self, action):
        if action == "cancel":
            if not self.embedded and not self.confirm_discard():
                return False
        else:
            if not self._commit():
                return False
            if self.model.dirty and not self.save():
                return False
        self.model.session.request_host_action(action)
        self.host_action_requested.emit()
        self.status_label.setText("Sortware-Aktion angefordert")
        return True

    def refresh_from_session(self):
        if self.model.dirty:
            return False
        session = self.model.session
        if session.mode == "document":
            from ..vendor.document_session import laden, host_info
            current = laden(session.document_path)
            if (int(current["revision"]) == session.revision and
                    (host_info(session.document_path) or {}) == session.host):
                return False
        # Only commit when an actual reload is necessary; the polling timer
        # must neither end active inline edits nor discard pending values.
        if not self._commit() or self.model.dirty:
            return False
        self.model.reload()
        self._state_changed()
        return True


class DesignerGlassWindow(QMainWindow):
    """Native DWM-Fensterintegration wie FelxiSuite, ohne globale Shell-Abhängigkeit."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.chrome = DesignerChrome(self)
        self.setCentralWidget(self.chrome)
        self.setPalette(designer_palette())
        self.setStyleSheet(designer_qss())
        self.setWindowTitle(BRAND)
        self.setWindowIcon(anwendungs_icon())
        self.fensterglas = None
        self._fullscreen_shortcut = QShortcut(QKeySequence("F11"), self)
        self._fullscreen_shortcut.activated.connect(self._vollbild_umschalten)

    def enable_glass(self, glass_mode=None, glass_strength=None):
        from ui.fensterglas import erstelle_fensterglas, fensterglas_modus, unterstuetzt, glas_einstellungen
        # Standalone verwendet dieselbe Display-Präferenz wie Sortware, falls
        # Aufrufer/Umgebung keine explizite Auswahl treffen.
        configured_mode, configured_strength = ("aus", "ausgewogen")
        if sys.platform == "darwin" and glass_mode is None:
            try:
                from settings import load_settings
                configured_mode, configured_strength = glas_einstellungen(load_settings(include_secrets=False))
            except Exception:
                pass
        mode = fensterglas_modus(glass_mode or os.environ.get("FELXI_DESIGNER_GLASS_MODE") or configured_mode)
        strength = glass_strength or os.environ.get("FELXI_DESIGNER_GLASS_STRENGTH") or configured_strength
        if self.fensterglas is None and mode != "aus" and unterstuetzt(mode):
            self.fensterglas = erstelle_fensterglas(self, mode, strength,
                                            palette_provider=designer_palette)
            if self.isVisible():
                self.fensterglas.aktualisieren()
        return self.fensterglas

    def _vollbild_umschalten(self):
        glas = self.fensterglas
        if glas is not None and glas.arbeitsflaeche_verfuegbar():
            if glas.arbeitsflaeche_umschalten():
                return
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _ist_topbar_drag_flaeche(self, gx, gy):
        top = self.chrome.topbar
        if not top.isVisible():
            return False
        from PySide6.QtCore import QPoint
        p = top.mapFromGlobal(QPoint(gx, gy))
        if not top.rect().contains(p):
            return False
        child = top.childAt(p)
        while child is not None and child is not top:
            if isinstance(child, (QAbstractButton, QComboBox, QLineEdit)):
                return "client"
            child = child.parentWidget()
        return True

    def paintEvent(self, event):
        super().paintEvent(event)
        glas = self.fensterglas
        if glas is not None:
            kopf = glas.transparenter_kopf()
            if not kopf.isEmpty():
                p = QPainter(self)
                p.setCompositionMode(QPainter.CompositionMode_Source)
                glas.arbeitsflaeche_malen(p)
                p.fillRect(kopf, glas.kopf_toenung())
                glas.max_hover_zeichnen(p, kopf)
                glas.arbeitsflaechen_rand_malen(p)
                p.end()


class DesignerWindow(DesignerGlassWindow):
    """Eigenständiger Designer mit eigener Marke und vollständigem Ribbon."""

    def __init__(self, model, *, glass_mode=None, glass_strength=None):
        super().__init__()
        old = self.takeCentralWidget()
        old.deleteLater()
        self.chrome = DesignerWorkspace(model, self, embedded=False)
        self.workspace = self.chrome
        self.model = model
        self.setCentralWidget(self.workspace)
        self.model.changed.connect(self._title)
        self.model.saved.connect(self._title)
        self._title()
        fit_to_screen(self, 1530, 930, min_w=900, min_h=590)
        self.enable_glass(glass_mode, glass_strength)

    def _title(self):
        suffix = " •" if self.model.dirty else ""
        mode = self.model.session.mode
        label = "ReportLab Dokumenteditor" if mode == "document" else BRAND
        self.setWindowTitle(f"{label} — {self.model.session.name}{suffix}")
        self.setWindowModified(self.model.dirty)

    def force_close_central(self):
        if not getattr(self.model.session,"central_design",False):return
        self._force_central_close=True
        self.close()

    def closeEvent(self, event):
        if not getattr(self,"_force_central_close",False) and not self.workspace.confirm_discard():
            event.ignore()
            return
        if self.fensterglas:
            self.fensterglas.rahmen_stoppen()
        super().closeEvent(event)
