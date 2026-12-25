"""Echte Einzelansicht statt vertikal gestapelter Splitview auf kleinen Displays.

Das vorhandene Detail-Widget wird beim Öffnen in einen eigenen Dialog
umgehängt. Es wird nicht kopiert: Datenbindung, Editorzustand und Signale
bleiben erhalten. Nach dem Schließen wird es wieder in den Splitter gedockt.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QSizePolicy, QScrollArea, QFrame


class _DetailDialog(QDialog):
    def __init__(self, controller):
        super().__init__(controller.splitter.window())
        self.controller = controller
        self.setWindowTitle(controller.title)
        self.setObjectName('responsiveDetailDialog')
        self.setModal(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.scroller = None
        if controller.scroll_popup:
            self.scroller = QScrollArea(self)
            self.scroller.setObjectName('responsiveDetailScroll')
            self.scroller.setFrameShape(QFrame.NoFrame)
            self.scroller.setWidgetResizable(True)
            self.scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.scroller.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            layout.addWidget(self.scroller, 1)
        from ui.sizing import fit_to_screen
        fit_to_screen(self, 960, 720)

    def done(self, result):
        # Escape/reject and the window close button share the same cleanup.
        if self.controller.dialog is self:
            self.controller._restore()
        super().done(result)
        self.deleteLater()


class ResponsiveSinglePanel:
    """Bei schmaler Ansicht nur Hauptpane; Sekundärpane per Button im Dialog."""
    def __init__(self, splitter, detail, button, *, title, breakpoint=1100, scroll_popup=True):
        self.splitter = splitter
        self.detail = detail
        self._index = splitter.indexOf(detail)
        self.button = button
        self.title = title
        self.breakpoint = breakpoint
        self.scroll_popup = scroll_popup
        self.dialog = None
        self._narrow = None
        self._enabled = True
        self._sizes = None
        button.setToolTip('Zweite Ansicht in einem eigenen Fenster öffnen')
        button.clicked.connect(self.open)
        button.hide()

    def update(self, width, *, enabled=True, is_narrow=None):
        from ui.sizing import compact_display
        narrow = (compact_display(self.splitter, width, breakpoint=self.breakpoint)
                  if is_narrow is None else bool(is_narrow))
        self._narrow = narrow
        self._enabled = enabled
        self.button.setVisible(narrow and enabled)
        if self.dialog is not None:
            if enabled and narrow:
                return
            self.dialog.done(QDialog.Accepted)
        self.splitter.setOrientation(Qt.Horizontal)
        if narrow or not enabled:
            if not self.detail.isHidden():
                sizes = self.splitter.sizes()
                if len(sizes) == 2 and min(sizes) > 0:
                    self._sizes = sizes
            self.detail.hide()
        elif self.detail.isHidden():
            self.detail.show()
            if self._sizes:
                self.splitter.setSizes(self._sizes)

    def open(self):
        if not self._enabled or not self._narrow:
            return
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        dlg = _DetailDialog(self)
        self.dialog = dlg
        self._inline_size_policy = self.detail.sizePolicy()
        self.detail.setParent(None)
        if dlg.scroller is not None:
            self.detail.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            dlg.scroller.setWidget(self.detail)
            from ui.responsive_forms import protect_form_scroll
            protect_form_scroll(dlg.scroller)
        else:
            dlg.layout().addWidget(self.detail, 1)
        self.detail.show()
        shell = getattr(self.splitter.window(), 'tabs', None)
        if getattr(shell, 'is_browser', False):
            shell.exec_dialog(dlg)
            # If the shell declines to open a tab, reattach the pane too.
            if self.dialog is dlg:
                dlg.reject()
            return
        dlg.show()

    def restore_inline(self):
        """Sekundärfläche unabhängig von Breite und Vorschau-Dialog einbetten."""
        popup = self.dialog
        if popup is not None:
            self._restore()
            popup.reject()
        self.update(self.splitter.width(), enabled=True, is_narrow=False)

    def _restore(self):
        if self.dialog is None:
            return
        dlg = self.dialog
        self.dialog = None
        if dlg.scroller is not None:
            dlg.scroller.takeWidget()
        else:
            dlg.layout().removeWidget(self.detail)
        self.detail.setParent(None)
        self.detail.setSizePolicy(self._inline_size_policy)
        self.splitter.insertWidget(self._index, self.detail)
        if self._narrow or not self._enabled:
            self.detail.hide()
        else:
            self.detail.show()
            if self._sizes:
                self.splitter.setSizes(self._sizes)
