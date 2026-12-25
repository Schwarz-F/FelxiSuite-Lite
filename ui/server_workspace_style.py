"""Native, datenquellenunabhängige Oberflächenbausteine für den Serverbetrieb.

Nur Darstellung: dieselben Ribbon-Icons und CommandButtons wie im lokalen
Arbeitsbereich. Berechtigungen und die tatsächlichen Befehle bleiben beim
ServerWorkspace; insbesondere wird kein lokales Modul geladen.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QHeaderView

from ui.compact_commands import CommandButton, command_width, style_command


class ServerCommandBand(QFrame):
    """Kompaktes Standard-Menüband, ohne künstliche lokale Aktionen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("compactCommandRibbon")
        self.setFixedHeight(36)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(8, 2, 8, 2)
        self.row.setSpacing(4)
        self.row.addStretch()
        self.buttons = []
        self._captions = None

    def add_command(self, text, icon):
        from ui.ribbon import ICONS
        from ui.shell import ICON_AKZENT, svg_icon

        button = CommandButton(self)
        button.setText(text)
        button.setIcon(svg_icon(ICONS.get(icon, ICONS["_default"]),
                                ICON_AKZENT.get(icon, "#6fbf92"), 19))
        spec = {"label": text, "icon": icon}
        style_command(button, spec, labels=False)
        self.row.insertWidget(self.row.count() - 1, button)
        self.buttons.append((button, spec))
        self._captions = None
        return button

    def resizeEvent(self, event):
        super().resizeEvent(event)
        margins = self.row.contentsMargins()
        available = self.width() - margins.left() - margins.right()
        # Even when a conditional command later appears, keep the row within the
        # viewport without hiding commands or changing their permissions.
        needed = sum(command_width(button, True) + self.row.spacing()
                     for button, _ in self.buttons)
        captions = available >= needed
        if captions != self._captions:
            self._captions = captions
            for button, spec in self.buttons:
                style_command(button, spec, labels=captions)


def workspace_band(parent, name="ribbonTopbar", *, margins=(10, 4, 10, 4)):
    """Flache Sortware-Leiste, deren Farben aus dem gemeinsamen QSS stammen."""
    frame = QFrame(parent)
    frame.setObjectName(name)
    row = QHBoxLayout(frame)
    row.setContentsMargins(*margins)
    row.setSpacing(8)
    return frame, row


def style_workspace_table(table):
    """Dichte, moderne Tabelle wie in den normalen Sortware-Modulen."""
    table.verticalHeader().hide()
    table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
    table.verticalHeader().setDefaultSectionSize(32)
    # Kein Sortier-Pfeil ohne wirklich sortierbare, stabile Server-Zuordnung.
    table.horizontalHeader().setSectionsClickable(False)
    table.horizontalHeader().setSortIndicatorShown(False)
    table.setShowGrid(False)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    table.setAlternatingRowColors(True)
