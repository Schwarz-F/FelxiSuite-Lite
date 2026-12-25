"""Scoped Windows AeroUI for the original shared ServerWorkspace shell.

The native machinery is prepared before the first HWND; the login never
selects a user's preferences. No business data or local settings are read.
"""
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox, QLineEdit, QWidget
from ui.fensterglas import AuswahlPopupGlas, FensterGlas, glas_einstellungen, unterstuetzt


def supported():
    return QApplication.platformName() == 'windows' and unterstuetzt('aero')


class ServerGlassRoot(QWidget):
    """Existing session stack remains intact; expose the active native shell only."""
    def __init__(self, window):
        super().__init__(window)
        self.shell = None

    @property
    def topbar(self): return getattr(self.shell, 'topbar', None)
    @property
    def tabbar(self): return getattr(self.shell, 'tabbar', None)
    @property
    def stack(self): return getattr(self.shell, 'stack', None)
    @property
    def native_caption_spacer(self): return getattr(self.shell, 'native_caption_spacer', None)

    def set_native_caption_reserve(self, width):
        if self.shell is not None:self.shell.set_native_caption_reserve(width)


class _ServerPopupGlass(AuswahlPopupGlas):
    """Never retrofit translucent backing stores onto already used opaque popups."""
    def eventFilter(self, popup,event):
        if (isinstance(popup,QWidget) and popup.metaObject().className()=='QComboBoxPrivateContainer'
                and event.type() in (QEvent.Type.Polish,QEvent.Type.Show)):
            combo=popup.parentWidget()
            if isinstance(combo,QComboBox) and combo.window() is self.quelle.fenster:
                if not self.quelle.aktiv:return False
                if event.type()==QEvent.Type.Show and not popup.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
                    # Qt cannot safely change this after the native popup exists.
                    # Readable ordinary popup instead of translucent ghost text.
                    return False
        return super().eventFilter(popup,event)


class ServerWindowGlass(FensterGlas):
    def __init__(self,window):
        # WA_TranslucentBackground is prepared at construction, not toggled
        # after a HWND is visible. Native ACCENT remains off until auth.
        super().__init__(window,'aus')
        self._scope_token=None
        # Replace just the popup gateway. The native blur and Qt styling remain
        # the same implementation; the server shell can outlive a glass scope.
        previous=self._auswahl_popup_glas
        QApplication.instance().removeEventFilter(previous)
        previous.deleteLater()
        self._auswahl_popup_glas=_ServerPopupGlass(self)
        self._filters_attached=True
        self._caption_attached=False
        self._filters(False)
        self._root_name=''
        self._stack_name=''

    def _filters(self,on):
        if on == self._filters_attached:return
        app=QApplication.instance()
        for filter_ in (self._auswahl_popup_glas,self._dialog_glas_filter):
            (app.installEventFilter if on else app.removeEventFilter)(filter_)
        self._filters_attached=on

    def _dwm_bereitstellen(self,hwnd):
        if self._dwm_rahmen is not None and not self._caption_attached:
            QApplication.instance().installNativeEventFilter(self._dwm_rahmen)
        result=super()._dwm_bereitstellen(hwnd)
        self._caption_attached=self._dwm_rahmen is not None
        return result

    def _restore_popups(self):
        for popup in self.fenster.findChildren(QWidget):
            if popup.metaObject().className()!='QComboBoxPrivateContainer':continue
            basis=popup.property('glasBasisStil')
            if basis is None:continue
            popup.hide()
            self._auswahl_popup_glas._blur_aus(popup)
            popup.setStyleSheet(basis)
            # Popup is hidden; leave the saved original QSS and do not leave
            # translucent pixels carrying the previous authenticated accent.
            popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,False)
            popup.setProperty('glasBasisStil',None)

    def deactivate(self):
        # Invalidate first; queued GUI timers must not resurrect old scope.
        self._scope_token=None
        self.modus='aus'
        if self.arbeitsflaeche_aktiv():self.arbeitsflaeche_umschalten()
        self.rahmen_stoppen()
        if self._caption_attached:
            QApplication.instance().removeNativeEventFilter(self._dwm_rahmen)
            self._caption_attached=False
        self._restore_popups()
        for timer in (self._timer,self._kopf_timer,self._hover_timer,self._max_knopf_timer,
                      self._client_timer,self._arbeitsbereich_timer):timer.stop()
        self._filters(False)
        root=self.fenster.centralWidget()
        if root.shell is not None:
            if root.stack is not None:root.stack.setObjectName(self._stack_name)
            root.setObjectName(self._root_name)
            root.shell=None
        self._letzte_farbe=''
        self._letzter_max_zustand=None
        self._letzte_flaechentoenung=None
        self._rahmen_fehler=0
        self.fenster.update()

    def activate_scope(self,preferences):
        w=self.fenster
        if not preferences or not preferences.active or w.tabs is None or w._login_view:
            self.deactivate();return
        token=preferences.scope_token
        if token is self._scope_token:return
        self.deactivate()
        self._scope_token=token
        mode,stage=glas_einstellungen(preferences.load())
        if mode=='aus' or not unterstuetzt(mode):return
        if w.isFullScreen():w.showNormal()
        root=w.centralWidget();root.shell=w.tabs
        self._root_name=root.objectName()
        self._stack_name=root.stack.objectName()
        self.modus,self.stufe=mode,stage
        self._filters(True)
        self.aktualisieren()

    def aktualisieren(self):
        p=getattr(self.fenster,'_appearance_preferences',None)
        if (self.modus=='aus' or self._scope_token is None or p is None or not p.active
                or self._scope_token is not p.scope_token or self.fenster._login_view):
            return
        super().aktualisieren()

    def draw(self):
        kopf=self.transparenter_kopf()
        if kopf.isEmpty():return
        p=QPainter(self.fenster)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        self.arbeitsflaeche_malen(p)
        p.fillRect(kopf,self.kopf_toenung())
        self.max_hover_zeichnen(p,kopf)
        self.arbeitsflaechen_rand_malen(p)
        p.end()


def drag_area(win,gx,gy):
    shell=win.tabs
    if shell is None or not shell.isVisible():return False
    topbar=shell.topbar;pos=topbar.mapFromGlobal(QPoint(gx,gy))
    if not topbar.rect().contains(pos):return False
    child=topbar.childAt(pos)
    while child is not None and child is not topbar:
        if isinstance(child,(QAbstractButton,QComboBox,QLineEdit)) or child in (getattr(shell,'user_btn',None),getattr(shell,'ticket_bell',None)):
            return 'client'
        child=child.parentWidget()
    return True
