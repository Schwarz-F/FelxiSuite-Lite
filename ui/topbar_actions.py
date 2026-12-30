"""Shared, borderless native header actions in both workspace shells."""
from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QIcon, QPalette
from PySide6.QtWidgets import QPushButton

LOCK_SVG = '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>'
UNDO_SVG = '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 00-15-6.7L3 13"/>'


class TopbarIconButton(QPushButton):
    def __init__(self, path, parent=None, *, name, expand=False):
        super().__init__(parent)
        self._glyph=path
        self._icon_colors=None
        self.setObjectName(name)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(18,18))
        self.setMinimumSize(32,32)
        if not expand:self.setFixedSize(32,32)
        self._sync_icon()

    def _sync_icon(self):
        if not hasattr(self,"_glyph"):return
        from ui.shell import svg_icon
        pal=self.palette()
        normal=pal.color(QPalette.ColorGroup.Active,QPalette.ColorRole.ButtonText).name()
        disabled=pal.color(QPalette.ColorGroup.Disabled,QPalette.ColorRole.ButtonText).name()
        colors=(normal,disabled)
        if colors==self._icon_colors:return
        self._icon_colors=colors
        icon=QIcon(svg_icon(self._glyph,normal,18))
        icon.addPixmap(svg_icon(self._glyph,disabled,18).pixmap(18,18),QIcon.Mode.Disabled)
        self.setIcon(icon)

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type() in (QEvent.PaletteChange,QEvent.ApplicationPaletteChange,QEvent.StyleChange):self._sync_icon()

    def showEvent(self,event):
        super().showEvent(event);self._sync_icon()


def workspace_actions(shell,layout):
    """The Undo button always reserves its place. Only a scoped manager activates it."""
    from ui.ticket_bell import TicketGlocke,GLOCKE_SVG
    from ui.shell import svg_icon
    shell.ticket_bell=TicketGlocke(svg_icon(GLOCKE_SVG,"#ffffff",18),shell.topbar)
    shell.b_sperren=TopbarIconButton(LOCK_SVG,shell.topbar,name="lockApplication")
    shell.b_sperren.setToolTip("Anwendung sperren (Touch-PIN)")
    shell.b_sperren.setAccessibleName("Anwendung sperren")
    shell.b_sperren.clicked.connect(lambda _checked=False:shell.sperren_requested.emit())
    shell.b_undo=TopbarIconButton(UNDO_SVG,shell.topbar,name="topbarUndo")
    shell.b_undo.setToolTip("R\u00fcckg\u00e4ngig (Strg+Z)")
    shell.b_undo.setAccessibleName("R\u00fcckg\u00e4ngig")
    shell.b_undo.setEnabled(False)
    layout.addWidget(shell.b_undo)
    layout.addWidget(shell.ticket_bell)
    layout.addWidget(shell.b_sperren)
