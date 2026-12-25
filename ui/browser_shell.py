"""Browser workspace using the same module controllers and permission model."""
from PySide6.QtCore import Qt, QEventLoop, QTimer, QSize, QMimeData
from PySide6.QtGui import QShortcut, QKeySequence, QDrag
from PySide6.QtWidgets import (QWidget, QTabWidget, QGridLayout, QVBoxLayout, QHBoxLayout,
                               QPushButton, QComboBox, QLabel, QMenu, QDialog,
                               QSizePolicy, QTabBar, QToolButton)
from ui.shell import SidebarShell, ICONS, MODUL_AKZENT, svg_icon
from ui.literal_tabs import LiteralTabWidget


class LauncherButton(QPushButton):
    MIME = 'application/x-sortware-launcher-module'

    def __init__(self, text, key, shell):
        super().__init__(text)
        self.key, self.shell, self._press = key, shell, None
        self.setAcceptDrops(True)

    def mousePressEvent(self, event):
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self.shell._launcher_edit and self._press is not None
                and event.buttons() & Qt.LeftButton
                and (event.position().toPoint()-self._press).manhattanLength() > 8):
            self._press = None
            self.setDown(False)
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(self.MIME, self.key.encode('utf-8'))
            drag.setMimeData(mime)
            drag.setPixmap(self.grab().scaledToWidth(220, Qt.SmoothTransformation))
            drag.exec(Qt.MoveAction)
            return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event):
        if self.shell._launcher_edit and event.mimeData().hasFormat(self.MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = bytes(event.mimeData().data(self.MIME)).decode('utf-8')
        self.shell.move_launcher_module(source, self.key)
        event.acceptProposedAction()


class PageStore(QWidget):
    """Keep module indices stable while their widgets live in workspace tabs."""
    def __init__(self, parent):
        super().__init__(parent)
        self.pages, self.current = [], -1
        self.hide()

    def addWidget(self, widget):
        return self.insertWidget(len(self.pages), widget)

    def insertWidget(self, index, widget):
        self.pages.insert(index, widget)
        widget.setParent(self)
        widget.hide()
        return index

    def removeWidget(self, widget):
        if widget in self.pages:
            self.pages.remove(widget)

    def setCurrentIndex(self, index):
        self.current = index

    def currentWidget(self):
        return self.widget(self.current)

    def widget(self, index):
        return self.pages[index] if 0 <= index < len(self.pages) else None

    def count(self):
        return len(self.pages)

    def indexOf(self, widget):
        return self.pages.index(widget) if widget in self.pages else -1


class BrowserShell(SidebarShell):
    is_browser = True

    def __init__(self):
        super().__init__()
        self.topbar.setFixedHeight(48)
        self.user_avatar.setFixedSize(30, 30)
        self.user_btn.layout().setContentsMargins(8, 2, 8, 2)
        old = self.stack
        self.workspace = LiteralTabWidget()
        self.workspace.setDocumentMode(True)
        self.workspace.setTabsClosable(True)
        self.workspace.setMovable(True)
        self.workspace.setMinimumSize(0, 0)
        self.workspace.setObjectName('browserWorkspace')
        # Der globale Registerstil gilt auch hier, ohne lokale QSS-Regeln
        # auf die Register der eingebetteten Module zu vererben.
        self.workspace.setUsesScrollButtons(True)
        self.workspace.setElideMode(Qt.ElideNone)
        self.workspace.tabBar().setExpanding(False)
        old.parentWidget().layout().replaceWidget(old, self.workspace)
        old.deleteLater()
        self.stack = PageStore(self)
        # QTabWidget reserves the tab strip; the toolbar belongs to its page,
        # so showing or resizing it cannot overlap the strip.
        from ui.browser_ribbon import BrowserCommandRibbon
        old_commands = self.command_ribbon
        old_commands.parentWidget().layout().removeWidget(old_commands)
        old_commands.hide()
        old_commands.deleteLater()
        self.command_ribbon = BrowserCommandRibbon(self)
        self._module_views = {}
        self._launcher_edit = False
        self.launcher = QWidget()
        self.launcher_layout = QGridLayout(self.launcher)
        self.launcher_layout.setContentsMargins(20, 16, 20, 16)
        self.launcher_layout.setSpacing(12)
        self.workspace.addTab(self.launcher, 'Start')
        self.workspace.tabBar().setTabButton(0, QTabBar.RightSide, None)
        self._dialog_tabs = set()
        self._syncing = False
        self.workspace.currentChanged.connect(self._workspace_changed)
        self.workspace.tabCloseRequested.connect(self.close_tab)
        bar = self.workspace.tabBar()
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._tab_menu)
        self._launcher_timer = QTimer(self)
        self._launcher_timer.setInterval(30000)
        self._launcher_timer.timeout.connect(self._refresh_launcher_header)
        self._launcher_timer.start()
        self.sidebar.hide()
        self.btn_navigation.hide()
        for sequence, callback in [('Ctrl+W', lambda: self.close_tab(self.workspace.currentIndex())),
                                   ('Ctrl+L', lambda: self._open_launcher()),
                                   ('Ctrl+Tab', lambda: self.workspace.setCurrentIndex(
                                       (self.workspace.currentIndex()+1) % self.workspace.count()))]:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)

    def _open_launcher(self):
        self.workspace.setCurrentWidget(self.launcher)
        self._refresh_launcher_header()

    def addTab(self, widget, label):
        index = super().addTab(widget, label)
        self._rebuild_launcher()
        return index

    def _rebuild_launcher(self):
        if not hasattr(self, 'launcher_layout'):
            return
        for row in range(self.launcher_layout.rowCount()):
            self.launcher_layout.setRowStretch(row, 0)
        while self.launcher_layout.count():
            item = self.launcher_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        self.launcher_greeting = QLabel('Hallo')
        self.launcher_greeting.setStyleSheet('font-size:18px;font-weight:600;')
        row.addWidget(self.launcher_greeting, 1)
        arrange = QPushButton('Anordnen' if not self._launcher_edit else 'Fertig')
        arrange.setProperty('class', 'secondary')
        arrange.clicked.connect(self._toggle_launcher_edit)
        row.addWidget(arrange)
        self.launcher_layout.addWidget(header, 0, 0, 1, 3)
        self.launcher_stamp = QWidget()
        stamp = QHBoxLayout(self.launcher_stamp)
        stamp.setContentsMargins(0, 0, 0, 0)
        self.launcher_stamp_status = QLabel('')
        stamp.addWidget(self.launcher_stamp_status, 1)
        self.launcher_stamp_buttons = []
        for text, callback in [('Kommen', lambda d: d._stempel('kommen')),
                               ('Pause', lambda d: d._stempel_pause()),
                               ('Gehen', lambda d: d._stempel('gehen'))]:
            button = QPushButton(text)
            button.setProperty('class', 'secondary')
            button.clicked.connect(lambda _=False, fn=callback: self._launcher_stamp_action(fn))
            stamp.addWidget(button)
            self.launcher_stamp_buttons.append(button)
        self.launcher_layout.addWidget(self.launcher_stamp, 1, 0, 1, 3)
        pages = [(i, p) for i, p in enumerate(self._pages)
                 if p.get('visible', True) and p['title'] != 'Dashboard']
        from settings import load_settings
        order = load_settings(include_secrets=False).get('browser_modul_order', [])
        pages.sort(key=lambda pair: order.index(pair[1]['title']) if pair[1]['title'] in order else 100+pair[0])
        for number, (i, page) in enumerate(pages):
            caption = (page.get('label') or page['title']).replace('&', '&&')
            button = LauncherButton(('⠿  ' if self._launcher_edit else '') + caption,
                                    page['title'], self)
            button.setObjectName('moduleLauncherCard')
            button.setStyleSheet('QPushButton#moduleLauncherCard{background:#2b2b2b;'
                                'border:1px solid #444;border-radius:8px;padding:10px;}'
                                'QPushButton#moduleLauncherCard:hover{background:#343c37;'
                                'border-color:#6fbf92;}')
            button.setIcon(svg_icon(ICONS.get(page['title'], ICONS['_default']),
                                     MODUL_AKZENT.get(page['title'], '#6fbf92')))
            button.setMinimumSize(0, 56)
            button.setMaximumHeight(80)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            button.clicked.connect(lambda _=False, target=i: self.open_module(target)
                                   if not self._launcher_edit else None)
            self.launcher_layout.addWidget(button, 2+number//3, number % 3)
        self.launcher_layout.setRowStretch(2+(len(pages)+2)//3, 1)
        self._refresh_launcher_header()

    def _toggle_launcher_edit(self):
        self._launcher_edit = not self._launcher_edit
        self._rebuild_launcher()

    def move_launcher_module(self, source, target):
        from settings import load_settings, save_settings
        settings = load_settings(include_secrets=False)
        names = [p['title'] for p in self._pages if p['title'] != 'Dashboard']
        order = [name for name in settings.get('browser_modul_order', []) if name in names]
        order += [name for name in names if name not in order]
        if source not in order or target not in order or source == target:
            return
        order.remove(source)
        order.insert(order.index(target), source)
        settings['browser_modul_order'] = order
        save_settings(settings)
        self._rebuild_launcher()

    def _refresh_launcher_header(self):
        dashboard = getattr(self.window(), 'dashboard_tab', None)
        if dashboard is None or not hasattr(self, 'launcher_greeting'):
            return
        dashboard.refresh()
        self.launcher_greeting.setText(dashboard.lbl_greet.text())
        self.launcher_stamp.setVisible(dashboard._stempel_erlaubt())
        self.launcher_stamp_status.setText(dashboard.lbl_stempel.text())
        self.launcher_stamp_status.setWordWrap(True)
        for button, original in zip(self.launcher_stamp_buttons, (
                dashboard.b_stempel_kommen, dashboard.b_stempel_pause, dashboard.b_stempel_gehen)):
            button.setEnabled(original.isEnabled())
            button.setText(original.text())

    def _launcher_stamp_action(self, callback):
        dashboard = getattr(self.window(), 'dashboard_tab', None)
        if dashboard is not None:
            callback(dashboard)
            self._refresh_launcher_header()

    def open_module(self, index):
        if not 0 <= index < len(self._pages) or not self._pages[index].get('visible', True):
            return False
        if index == self._current:
            self._show_workspace_module(index)
            return True
        return self.setCurrentIndex(index)

    def setCurrentIndex(self, index):
        if (hasattr(self, 'workspace') and index == self._current
                and 0 <= index < len(self._pages)):
            self._show_workspace_module(index)
            return True
        return super().setCurrentIndex(index)

    def unterseite_oeffnen(self, modul_titel, sub_titel):
        result = super().unterseite_oeffnen(modul_titel, sub_titel)
        if result:
            self._show_workspace_module(self._current)
        return result

    def _apply_current(self, index):
        super()._apply_current(index)
        if hasattr(self, 'workspace'):
            self._show_workspace_module(index)
        self.sidebar.hide()

    def _show_workspace_module(self, index):
        page = self._pages[index]
        widget = self.launcher if page['title'] == 'Dashboard' else self._module_view(page['widget'])
        if widget is self.launcher:
            self.lbl_title.setText('Start')
            self.lbl_sub.setText('Module öffnen')
        self._syncing = True
        try:
            if self.workspace.indexOf(widget) < 0:
                self.workspace.addTab(widget, page.get('label') or page['title'])
                self._style_close_tab(widget)
            self.workspace.setCurrentWidget(widget)
        finally:
            self._syncing = False
        self._refresh_commands()

    def _module_view(self, content):
        if content not in self._module_views:
            host = QWidget()
            layout = QVBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            layout.addWidget(content, 1)
            host.module_content = content
            self._module_views[content] = host
        host = self._module_views[content]
        if content.parentWidget() is not host:
            host.layout().addWidget(content, 1)
        content.show()
        return self._module_views[content]

    def _workspace_module_index(self, widget):
        return self.indexOf(getattr(widget, 'module_content', widget))

    def _style_close_tab(self, widget):
        button = QToolButton()
        button.setText('×')
        button.setFixedSize(20, 20)
        button.setToolTip('Tab schließen')
        button.setStyleSheet('QToolButton{background:transparent;border:0;color:#aaa;'
                            'font-size:17px;padding:0;}QToolButton:hover{'
                            'background:#424242;color:white;border-radius:4px;}')
        button.clicked.connect(lambda: self.close_tab(self.workspace.indexOf(widget)))
        self.workspace.tabBar().setTabButton(self.workspace.indexOf(widget), QTabBar.RightSide, button)

    def _workspace_changed(self, index):
        if self._syncing or index < 0:
            return
        widget = self.workspace.widget(index)
        target = (next((i for i, p in enumerate(self._pages) if p['title'] == 'Dashboard'), -1)
                  if widget is self.launcher else self._workspace_module_index(widget))
        if target >= 0 and target != self._current:
            if self.setCurrentIndex(target) is False:
                self._show_workspace_module(self._current)
        self._refresh_commands()

    def _refresh_commands(self):
        if hasattr(self, 'workspace'):
            current = self.workspace.currentWidget()
            if current is not None and hasattr(current, 'module_content'):
                current.layout().insertWidget(0, self.command_ribbon)
        super()._refresh_commands()
        if self._current >= 0 and self._pages[self._current].get('sub'):
            self._sync_picker(self._pages[self._current])
        if hasattr(self, 'workspace') and (self.workspace.currentWidget() is self.launcher
                                          or self.workspace.currentWidget() in self._dialog_tabs):
            self.command_ribbon.hide()
        self.sidebar.hide()

    def _enter_sub_mode(self, page):
        super()._enter_sub_mode(page)
        self._sync_picker(page)
        self.sidebar.hide()

    def sub_nav_zeigen(self, visible):
        self.sidebar.hide()
        if self._current >= 0:
            self._sync_picker(self._pages[self._current])

    def setTabLabel(self, index, text):
        result = super().setTabLabel(index, text)
        position = self.workspace.indexOf(self._module_views.get(self.widget(index)))
        if position >= 0:
            self.workspace.setTabText(position, text)
        self._rebuild_launcher()
        return result

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sidebar.hide()

    def defineSubPages(self, index, pages, start=None):
        old = self.widget(index)
        position = self.workspace.indexOf(self._module_views.get(old))
        if position >= 0:
            self.workspace.removeTab(position)
        super().defineSubPages(index, pages, start)
        page = self._pages[index]
        picker = QComboBox()
        picker.setAccessibleName('Modulbereich auswählen')
        page['browser_picker'] = picker
        page['widget'].layout().insertWidget(0, picker)
        self._sync_picker(page)
        picker.activated.connect(lambda n: self._show_subpage(
            page, picker.itemData(n)['widget'], picker.itemData(n)['title']))
        if index == self._current:
            self._show_workspace_module(index)

    def _sync_picker(self, page):
        picker = page.get('browser_picker')
        if picker is None:
            return
        picker.blockSignals(True)
        picker.clear()
        for item in page['sub']['items']:
            if item.get('allowed', True) and not item['btn'].isHidden():
                picker.addItem(item['title'], item)
        current = page['sub']['stack'].currentWidget()
        for index in range(picker.count()):
            if picker.itemData(index)['widget'] is current:
                picker.setCurrentIndex(index)
        picker.blockSignals(False)

    def _show_subpage(self, page, widget, title):
        result = super()._show_subpage(page, widget, title)
        self._sync_picker(page)
        return result

    def setTabVisible(self, index, visible):
        super().setTabVisible(index, visible)
        if not visible:
            position = self.workspace.indexOf(self._module_views.get(self.widget(index)))
            if position >= 0:
                self.workspace.removeTab(position)
                self.widget(index).setParent(self.stack)
        self._rebuild_launcher()

    def close_tab(self, index):
        widget = self.workspace.widget(index)
        if widget is None or widget is self.launcher:
            return False
        if widget in self._dialog_tabs:
            # reject() includes the editor's save/discard/cancel decision.
            self._request_dialog_close(widget)
            return widget not in self._dialog_tabs
        target = self._workspace_module_index(widget)
        before = getattr(self, 'before_tab_change', None)
        if callable(before) and before(target, 0) is False:
            return False
        self.workspace.removeTab(index)
        widget.setParent(self.stack)
        widget.hide()
        return True

    def close_documents(self):
        for dialog in list(self._dialog_tabs):
            self._request_dialog_close(dialog)
            if dialog in self._dialog_tabs:
                return False
        return True

    def _request_dialog_close(self, dialog):
        if (type(dialog).closeEvent != QDialog.closeEvent
                and type(dialog).reject == QDialog.reject):
            if dialog.close() and dialog in self._dialog_tabs:
                dialog.done(QDialog.Rejected)
        else:
            dialog.reject()

    def open_dialog_tab(self, dialog):
        """Embed modal and modeless forms; their domain signals stay unchanged."""
        if dialog in self._dialog_tabs:
            self.workspace.setCurrentWidget(dialog)
            return True
        record = getattr(dialog, 'rec', None) or {}
        identity = record.get('id') or record.get('rechnungsnummer')
        if identity:
            for existing in self._dialog_tabs:
                other = getattr(existing, 'rec', None) or {}
                if (type(existing) is type(dialog)
                        and (other.get('id') or other.get('rechnungsnummer')) == identity):
                    self.workspace.setCurrentWidget(existing)
                    # Stop the unused editor's preview workers using its existing hook.
                    stop = getattr(dialog, '_vorschau_bei_dialogende_stoppen', None)
                    if callable(stop):
                        stop(QDialog.Rejected)
                    dialog.hide()
                    return False
        self._dialog_tabs.add(dialog)
        dialog.setModal(False)
        dialog.setWindowModality(Qt.NonModal)
        dialog.setWindowFlags(Qt.Widget)
        dialog.setMinimumSize(0, 0)
        dialog.setMaximumSize(16777215, 16777215)
        self.workspace.addTab(dialog, dialog.windowTitle())
        self._style_close_tab(dialog)
        self.workspace.setCurrentWidget(dialog)
        from ui.context_menu import install_missing_context_menus
        install_missing_context_menus(dialog)
        def finished(_code):
            # A promoted native editor has its own lifecycle. The original
            # shell may already have been replaced while it was modeless.
            if getattr(dialog, "_designer_top_level", False):
                self._dialog_tabs.discard(dialog)
                dialog.finished.disconnect(finished)
                return
            from PySide6.QtWidgets import QFileDialog
            if isinstance(dialog, QFileDialog):
                dialog._browser_selected_files = list(dialog.selectedFiles())
                dialog._browser_selected_filter = dialog.selectedNameFilter()
            self._dialog_tabs.discard(dialog)
            position = self.workspace.indexOf(dialog)
            if position >= 0:
                self.workspace.removeTab(position)
            dialog.hide()
            dialog.setParent(self.window(), Qt.Dialog)
            dialog.finished.disconnect(finished)
        dialog.finished.connect(finished)
        QWidget.show(dialog)
        return True

    def exec_dialog(self, dialog):
        """Retain synchronous workflow results while the workspace stays usable."""
        loop = QEventLoop(dialog)
        result = [QDialog.Rejected]
        def completed(code):
            result[0] = code
            loop.quit()
        dialog.finished.connect(completed)
        if self.open_dialog_tab(dialog):
            loop.exec()
        dialog.finished.disconnect(completed)
        loop.deleteLater()
        return result[0]

    def _tab_menu(self, position):
        index = self.workspace.tabBar().tabAt(position)
        menu = QMenu(self)
        menu.addAction('Start / Module öffnen', self._open_launcher)
        close = menu.addAction('Tab schließen', lambda: self.close_tab(index))
        close.setEnabled(index >= 0 and self.workspace.widget(index) is not self.launcher)
        menu.addAction('Andere Tabs schließen', lambda: self._close_others(index))
        menu.exec(self.workspace.tabBar().mapToGlobal(position))

    def _close_others(self, keep):
        widget = self.workspace.widget(keep)
        for index in range(self.workspace.count()-1, -1, -1):
            candidate = self.workspace.widget(index)
            if candidate is not widget and candidate is not self.launcher:
                if not self.close_tab(index):
                    break


def browser_exec(dialog):
    app = getattr(dialog, 'app', None)
    parent = dialog.parentWidget()
    while app is None and parent is not None:
        candidate = getattr(parent, 'app', None)
        if hasattr(parent, 'tabs'):
            app = parent
        elif candidate is not None and hasattr(candidate, 'tabs'):
            app = candidate
        parent = parent.parentWidget()
    shell = getattr(app, 'tabs', None)
    if isinstance(shell, BrowserShell):
        return shell.exec_dialog(dialog)
    return None
