"""Nativer Cocoa-Material-Backend. Nur auf Darwin/Cocoa aktiv.

Keine privaten macOS APIs, keine Änderung der globalen Appearance.
Qt behält sein NSView und seine Fenster-/Eingabeverwaltung.
"""
from __future__ import annotations

import ctypes
import sys
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QPalette, QPainter
from PySide6.QtWidgets import (QApplication, QWidget, QDialog, QFileDialog,
                               QColorDialog, QFontDialog, QMessageBox,
                               QProgressDialog, QComboBox)
from shiboken6 import isValid

_EFFECT_CLASS = None
# Gleiches Stufenmodell wie Windows, Cocoa-Material selbst bleibt systemnatürlich.
_BASE_ALPHA = {"dezent": 185, "ausgewogen": 145, "deutlich": 105}
_DIALOG_ALPHA = {"dezent": 195, "ausgewogen": 155, "deutlich": 115}


def cocoa_verfuegbar():
    if (sys.platform != "darwin" or QApplication.instance() is None
            or QApplication.platformName() != "cocoa"):
        return False
    try:
        import objc
        import AppKit
        from Foundation import NSThread
        return (NSThread.isMainThread() and hasattr(AppKit, "NSVisualEffectView")
                and hasattr(AppKit, "NSVisualEffectMaterialUnderWindowBackground")
                and hasattr(objc, "objc_object"))
    except (ImportError, OSError):
        return False


def _appkit():
    import AppKit
    return AppKit


def _effect_class():
    global _EFFECT_CLASS
    if _EFFECT_CLASS is None:
        from AppKit import NSVisualEffectView

        class SortwareNativeBackdropView(NSVisualEffectView):
            # Niemals die Maus, Tab-Navigation oder Barrierefreiheit der Qt-
            # Oberfläche übernehmen. Ausschließlich ein Hintergrundmaterial.
            def hitTest_(self, point):
                return None

            def acceptsFirstResponder(self):
                return False

            def isAccessibilityElement(self):
                return False

        _EFFECT_CLASS = SortwareNativeBackdropView
    return _EFFECT_CLASS


def _native_view(widget):
    import objc
    return objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))


def system_deckend():
    """Systemweit reduzierte Transparenz/Kontrast nie übergehen."""
    try:
        ws = _appkit().NSWorkspace.sharedWorkspace()
        return bool(ws.accessibilityDisplayShouldReduceTransparency()
                    or ws.accessibilityDisplayShouldIncreaseContrast())
    except Exception:
        # Fehlende/inkonsistente Cocoa-Version: sicherer Fallback.
        return True


class CocoaMaterial:
    """Genau eine nichtinteraktive Materialfläche hinter dem Qt-NSView.

    Kein Reparenting des Qt-Views oder Ersetzen des NSWindow.contentView.
    Wenn Qt keine sichere sibling-Hierarchie bereitstellt, deckend bleiben.
    """
    def __init__(self):
        self.view = self.window = self.parent = self.effect = None
        self.original = None
        self.handle = None
        self._appearance = None

    def aktualisieren(self, widget, palette, rolle):
        if not cocoa_verfuegbar() or system_deckend():
            self.detach()
            return False
        return self._attach(widget, palette, rolle)

    def _attach(self, widget, palette, rolle):
        try:
            a = _appkit()
            handle = int(widget.winId())
            if not handle:
                self.detach()
                return False
            view = _native_view(widget)
            win = view.window()
            parent = view.superview()
            if win is None or parent is None or not widget.isWindow():
                self.detach()
                return False
            if (self.effect is not None and
                    (self.handle != handle or self.window != win
                     or self.parent != parent or self.effect.superview() != parent)):
                self.detach()
            if self.effect is None:
                # Bereits der normale Qt-Cocoa-Backingstore muss Alpha können.
                # Opaque NSViews verdecken das Material vollständig; ohne
                # validen Qt-Alpha-Pfad nicht die native Fensterfläche verändern.
                if view.isOpaque():
                    return False
                effect = _effect_class().alloc().initWithFrame_(view.frame())
                if effect is None:
                    return False
                effect.setBlendingMode_(a.NSVisualEffectBlendingModeBehindWindow)
                effect.setState_(a.NSVisualEffectStateActive)
                effect.setMaterial_(a.NSVisualEffectMaterialUnderWindowBackground)
                effect.setAutoresizingMask_(a.NSViewWidthSizable | a.NSViewHeightSizable)
                self.handle = handle
                self.view, self.window, self.parent, self.effect = view, win, parent, effect
                self.original = (win.isOpaque(), win.backgroundColor())
                parent.addSubview_positioned_relativeTo_(effect, a.NSWindowBelow, view)
                if effect.superview() != parent or effect.window() != win:
                    self.detach()
                    return False
                # Erst nach erfolgreichem Material-Einbau den native Root ändern.
                win.setBackgroundColor_(a.NSColor.clearColor())
                win.setOpaque_(False)
            # Qt-/AppKit-Layout kann sich bei Resize/Fullscreen ändern.
            if self.effect.frame() != view.frame():
                self.effect.setFrame_(view.frame())
            dark = palette.color(QPalette.Window).lightness() < 128
            if self._appearance != dark:
                name = (a.NSAppearanceNameDarkAqua if dark else a.NSAppearanceNameAqua)
                self.effect.setAppearance_(a.NSAppearance.appearanceNamed_(name))
                self._appearance = dark
            # Fenster- und Dialogmaterial nach semantischer Rolle.
            wanted = (a.NSVisualEffectMaterialHUDWindow if rolle == "dialog"
                      else a.NSVisualEffectMaterialPopover if rolle == "popup"
                      else a.NSVisualEffectMaterialUnderWindowBackground)
            if self.effect.material() != wanted:
                self.effect.setMaterial_(wanted)
            return True
        except Exception:
            self.detach()
            return False

    def detach(self):
        effect, win, original = self.effect, self.window, self.original
        self.effect = self.view = self.window = self.parent = self.original = None
        self.handle = self._appearance = None
        try:
            if effect is not None:
                effect.removeFromSuperview()
        except Exception:
            pass
        try:
            if win is not None and original is not None:
                win.setBackgroundColor_(original[1])
                win.setOpaque_(original[0])
        except Exception:
            pass


class _AccessibilityObserver:
    def __init__(self, owner):
        self.center = self.token = None
        try:
            a = _appkit()
            from Foundation import NSOperationQueue
            owner_ref = weakref.ref(owner)

            def changed(_):
                obj = owner_ref()
                if obj is not None and isValid(obj):
                    obj._system_gewechselt()

            self.center = a.NSWorkspace.sharedWorkspace().notificationCenter()
            self.token = self.center.addObserverForName_object_queue_usingBlock_(
                a.NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification,
                None, NSOperationQueue.mainQueue(), changed)
        except Exception:
            self.stop()

    def stop(self):
        if self.center is not None and self.token is not None:
            try:
                self.center.removeObserver_(self.token)
            except Exception:
                pass
        self.center = self.token = None


def _prepare(widget):
    # Vor dem Show und vor winId: Qt braucht den Alpha-Backingstore.
    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)


def _root_style(widget, basis, color):
    # Opaque Theme-Root auch wenn Qt bereits Alpha-Backingstore angelegt hat.
    typ = widget.metaObject().className()
    if isinstance(widget, QDialog):
        typ = "QDialog"
    elif widget.inherits("QMainWindow"):
        typ = "QMainWindow"
    return basis + f"\n{typ}#{widget.objectName()} {{background-color: {color.name()};}}\n"


class MacFensterGlas(QObject):
    """Cocoa-Controller mit derselben Host-Schnittstelle wie Windows."""

    def __init__(self, fenster, modus, stufe=None, *, palette_provider=None,
                 material_factory=CocoaMaterial):
        super().__init__(fenster)
        from ui.fensterglas import fensterglas_stufe
        self.fenster, self.modus = fenster, modus
        self.stufe = fensterglas_stufe(stufe)
        self._palette_provider = palette_provider
        self._material_factory = material_factory
        self._material = material_factory()
        self._basis_qss = fenster.styleSheet()
        self._shell = None
        self._shell_name = None
        self._shell_styled = None
        self._start_max = False
        self._closed = False
        self.aktiv = False
        self._children = weakref.WeakSet()
        fenster.setObjectName("fensterglasHauptfenster")
        _prepare(fenster)
        fenster.setStyleSheet(_root_style(fenster, self._basis_qss,
                                          self._palette().color(QPalette.Window)))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.aktualisieren)
        self._observer = _AccessibilityObserver(self)
        QApplication.instance().installEventFilter(self)
        # Native Ressourcen unabhängig vom Python/Qt-Wrapper aufräumen.
        material, observer = self._material, self._observer
        fenster.destroyed.connect(lambda *_: (material.detach(), observer.stop()))
        self._timer.start(0)

    def _palette(self):
        return (self._palette_provider() if self._palette_provider is not None
                else QApplication.palette())

    def _system_gewechselt(self):
        if not self._closed:
            self.aktualisieren()

    def eventFilter(self, obj, event):
        typ = event.type()
        if obj is self.fenster:
            if typ in (QEvent.Show, QEvent.WinIdChange, QEvent.PaletteChange,
                       QEvent.ApplicationPaletteChange, QEvent.WindowStateChange,
                       QEvent.Resize, QEvent.Move,
                       getattr(QEvent.Type, "DevicePixelRatioChange", QEvent.Resize)):
                if not self._closed:
                    self._timer.start(0)
            elif typ == QEvent.Hide:
                self._material.detach()
                self.aktiv = False
            return False
        if typ == QEvent.ApplicationPaletteChange and not self._closed:
            self._timer.start(0)
        if self._closed or typ not in (QEvent.Polish, QEvent.Show):
            return False
        if isinstance(obj, QDialog) and obj.isWindow():
            if isinstance(obj, (QFileDialog, QColorDialog, QFontDialog,
                                QMessageBox, QProgressDialog)):
                return False
            if getattr(obj, "_native_designer_glass", None) is not None:
                return False
            if (getattr(obj, "_dokument_glas", None) is not None
                    or getattr(obj, "_glas_initialisierung", False)
                    or getattr(obj, "_glas_native_uebergabe", False)):
                return False
            if getattr(obj, "_embedded_designer", False):
                return False
            parent = obj.parentWidget()
            while parent is not None and parent is not self.fenster:
                # Bereits verwalteter anderer Designer ist eigene Quelle.
                if getattr(parent, "_native_designer_glass", None) is not None:
                    return False
                parent = parent.parentWidget()
            if parent is self.fenster:
                from ui.fensterglas import erstelle_dialogglas
                erstelle_dialogglas(obj, self)
        elif (isinstance(obj, QWidget)
              and obj.metaObject().className() == "QComboBoxPrivateContainer"):
            combo = obj.parentWidget()
            if isinstance(combo, QComboBox):
                win = combo.window()
                child = getattr(win, "_dokument_glas", None)
                if (win is self.fenster or getattr(child, "quelle", None) is self):
                    ctl = getattr(obj, "_mac_popup_glass", None)
                    if ctl is None or ctl.quelle is not self:
                        if ctl is not None:
                            ctl.stop()
                        ctl = MacPopupGlas(obj, combo, self)
                        obj._mac_popup_glass = ctl
                        self._children.add(ctl)
                    if typ == QEvent.Show:
                        ctl.planen()
        return False

    def aktualisieren(self):
        if self._closed or not self.fenster.isVisible() or self.fenster.isMinimized():
            return
        from ui.fensterglas import _glas_qss, _DECKKRAFT, _rgba
        w = self.fenster
        palette = self._palette()
        # Jede Aktualisierung prüft die tatsächliche native View-Hierarchie.
        self.aktiv = self._material.aktualisieren(w, palette, "window")
        shell = w.centralWidget()
        if shell is not self._shell:
            self._restore_shell()
            self._shell = shell
            if shell is not None:
                self._shell_name = shell.objectName()
                self._shell_styled = shell.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        if shell is not None:
            name = "fensterglasShell" if self.aktiv else (self._shell_name or "")
            styled = True if self.aktiv else self._shell_styled
            if shell.objectName() != name:
                shell.setObjectName(name)
            if shell.testAttribute(Qt.WidgetAttribute.WA_StyledBackground) != styled:
                shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, styled)
        if self.aktiv:
            qss = self._basis_qss + _glas_qss(palette, self.stufe, nativ=True,
                                               dialog_root=isinstance(w, QDialog))
            # Sidebar-/Browser-Varianten bleiben auf macOS anwählbar.
            # Die konkreten Objektrollen ergänzen den gemeinsamen Ribbon-Stil.
            gruppe, karte = _DECKKRAFT[self.stufe][1:]
            panel = palette.color(QPalette.ToolTipBase)
            base = palette.color(QPalette.Window)
            qss += f"""
#fensterglasShell QFrame#sidebar, #fensterglasShell QFrame#browserCommandRibbon {{
    background-color: {_rgba(panel, gruppe)}; }}
#fensterglasShell QFrame#topbar {{
    background-color: {_rgba(base, gruppe)}; }}
#fensterglasShell QWidget#mainCol, #fensterglasShell QWidget#browserWorkspace,
#fensterglasShell QWidget#navHost, #fensterglasShell QWidget#subNavHost {{
    background-color: transparent; }}
#fensterglasShell QPushButton#moduleLauncherCard {{
    background-color: {_rgba(panel, karte)}; }}
"""
        else:
            qss = _root_style(w, self._basis_qss, palette.color(QPalette.Window))
        if w.styleSheet() != qss:
            w.setStyleSheet(qss)
            w.update()
        if shell is not None:
            refresh = getattr(shell, "_apply_embedded_glass", None)
            if refresh:
                refresh()
            # Bestehender FramelessHelper hat Ampel-/Drag-Pfad eingerichtet.
            # Reservierung aus echten NSButton-Rechten nur falls integrierte
            # Mac-Titelleiste tatsächlich vorhanden ist.
            helper = getattr(w, "_frameless_helper", None)
            spacer = getattr(shell, "mac_spacer", None)
            if helper and helper.mac_native and spacer is not None and self.aktiv:
                try:
                    a = _appkit()
                    close = self._material.window.standardWindowButton_(a.NSWindowCloseButton)
                    zoom = self._material.window.standardWindowButton_(a.NSWindowZoomButton)
                    if close is not None and zoom is not None:
                        rect = zoom.convertRect_toView_(zoom.bounds(), None)
                        end = int(rect.origin.x + rect.size.width + 10)
                        if 0 < end < 180 and spacer.width() != end:
                            spacer.setFixedWidth(end)
                except Exception:
                    pass
        if self._start_max:
            self._start_max = False
            w.showMaximized()
        for child in list(self._children):
            if isValid(child):
                child.aktualisieren()

    def _restore_shell(self):
        if self._shell is not None and isValid(self._shell):
            self._shell.setObjectName(self._shell_name or "")
            self._shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,
                                     self._shell_styled)
        self._shell = self._shell_name = self._shell_styled = None

    def stufe_setzen(self, stufe):
        from ui.fensterglas import fensterglas_stufe
        self.stufe = fensterglas_stufe(stufe)
        self.aktualisieren()

    def start_arbeitsflaeche_vormerken(self):
        self._start_max = True
        self._timer.start(0)

    def arbeitsflaeche_verfuegbar(self):
        # F11 = macOS-Vollbild, ausdrücklich kein Windows-Faux-Maximize.
        return self.fenster.isVisible() and not self.fenster.isMinimized()

    def arbeitsflaeche_umschalten(self):
        if not self.arbeitsflaeche_verfuegbar():
            return False
        w = self.fenster
        try:
            # Cocoa entscheidet selbst über Space/Zoom-Restore. Kein
            # zweistufiges showNormal()/showMaximized()-Flackern.
            if cocoa_verfuegbar():
                native = _native_view(w).window()
                if native is not None:
                    native.toggleFullScreen_(None)
                    return True
        except Exception:
            pass
        if w.isFullScreen():
            state = w.windowState() & ~Qt.WindowFullScreen
            if getattr(self, "_war_max", False):
                state |= Qt.WindowMaximized
            w.setWindowState(state)
        else:
            self._war_max = w.isMaximized()
            w.showFullScreen()
        return True

    def arbeitsflaeche_aktiv(self):
        return self.fenster.isFullScreen()

    def arbeitsflaeche_vorher(self):
        return None  # Standard-Qt-Geometriespeicherung.

    def transparenter_kopf(self):
        # Gemeinsamer Paint-Hook zeichnet den vollständigen Client,
        # ohne Windows-Rand-/Caption-Nachbildung.
        return self.fenster.rect()

    def kopf_toenung(self):
        color = QColor(self._palette().color(QPalette.Window))
        color.setAlpha(_BASE_ALPHA[self.stufe] if self.aktiv else 255)
        return color

    def arbeitsflaeche_malen(self, painter):
        pass

    def max_hover_zeichnen(self, painter, rect):
        pass

    def arbeitsflaechen_rand_malen(self, painter):
        pass

    def rahmen_stoppen(self):
        self._timer.stop()
        self._closed = True
        self._observer.stop()
        for child in list(self._children):
            if isValid(child):
                child.stop()
        self._children.clear()
        self._material.detach()
        self.aktiv = False
        self._restore_shell()
        self.fenster.setStyleSheet(_root_style(self.fenster, self._basis_qss,
                                              self._palette().color(QPalette.Window)))

    def ansicht_gewechselt(self):
        self._closed = False
        self._observer = _AccessibilityObserver(self)
        observer = self._observer
        self.fenster.destroyed.connect(lambda *_: observer.stop())
        self._timer.start(0)


class MacDialogGlas(QObject):
    """Einzelner Sortware-Dialog, Modalität und native OS-Dialoge unverändert."""
    def __init__(self, dialog, quelle):
        super().__init__()
        self._bereit = False
        self.dialog, self.quelle = dialog, quelle
        self._material = quelle._material_factory()
        self._basis_qss = dialog.styleSheet()
        self._stopped = False
        self.aktiv = False
        self._deckender_fallback = False
        self._grundton = quelle._palette().color(QPalette.Window)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.aktualisieren)
        self.setParent(dialog)
        quelle._children.add(self)
        _prepare(dialog)
        dialog.setProperty("glasDialog", True)
        self._fallback_style()
        dialog.installEventFilter(self)
        self._bereit = True
        material = self._material
        dialog.destroyed.connect(lambda *_: material.detach())

    def eventFilter(self, obj, event):
        if (not getattr(self, "_bereit", False) or self._stopped
                or not isValid(self) or not isValid(obj) or not isValid(self.dialog)):
            return False
        typ = event.type()
        if typ in (QEvent.Show, QEvent.WinIdChange, QEvent.PaletteChange,
                   QEvent.ParentChange, QEvent.Resize):
            self._timer.start(0)
        elif typ == QEvent.Hide:
            self._material.detach()
            self.aktiv = False
            if not self._stopped:
                self._fallback_style()
        elif (typ == QEvent.Paint and obj.isWindow() and not self._stopped
              and obj.objectName() != "documentEditorDialog"):
            with QPainter(obj) as painter:
                self.grund_zeichnen(painter, event.rect())
        return False

    def _fallback_style(self):
        selector = ("QDialog#documentEditorDialog" if self.dialog.objectName() == "documentEditorDialog"
                    else 'QDialog[glasDialog="true"]')
        qss = self._basis_qss + f"\n{selector} {{background-color:{self._grundton.name()};}}"
        if self.dialog.styleSheet() != qss:
            self.dialog.setStyleSheet(qss)
            self.dialog.update()

    def grund_zeichnen(self, painter, rect):
        color = QColor(self._grundton)
        color.setAlpha(_DIALOG_ALPHA[self.quelle.stufe] if self.aktiv else 255)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(rect, color)

    def aktualisieren(self):
        if self._stopped or not isValid(self.dialog) or not self.dialog.isVisible():
            return
        from ui.fensterglas import (_dialog_grundfarbe, _dialog_flaechenfarben,
                                  _DECKKRAFT, _DIALOG_FELD, _eingabefelder_qss, _rgba)
        w, palette = self.dialog, self.quelle._palette()
        self._grundton = _dialog_grundfarbe(palette)
        self.aktiv = (w.isWindow() and self.quelle.aktiv
                      and self._material.aktualisieren(w, palette, "dialog"))
        selector = ("QDialog#documentEditorDialog" if w.objectName() == "documentEditorDialog"
                    else 'QDialog[glasDialog="true"]')
        if not self.aktiv:
            self._material.detach()
            self._deckender_fallback = True
            qss = self._basis_qss + f"\n{selector} {{background-color:{self._grundton.name()};}}"
        else:
            self._deckender_fallback = False
            gruppe = _DECKKRAFT[self.quelle.stufe][1]
            karte = _DIALOG_FELD[self.quelle.stufe]
            panel, input_, table, inactive, border = _dialog_flaechenfarben(palette)
            qss = self._basis_qss + _eingabefelder_qss(selector, input_, inactive, karte) + f"""
{selector} {{background: transparent;}}
{selector} QTabWidget::pane, {selector} QScrollArea,
{selector} QScrollArea > QWidget, {selector} QScrollArea > QWidget > QWidget {{background: transparent;}}
{selector} QGroupBox {{background-color:{_rgba(panel, gruppe)};border:1px solid {_rgba(border,205)};border-radius:8px;}}
{selector} QTableView, {selector} QTreeView {{background-color:{_rgba(table, karte)};border:1px solid {_rgba(border,205)};border-radius:8px;}}
{selector} QHeaderView {{background:transparent;}}
{selector} QHeaderView::section {{background-color:{_rgba(table,48)};}}
{selector} QWidget#glasDokumentVorschau {{background-color:{_rgba(panel,gruppe//3)};}}
"""
        if w.styleSheet() != qss:
            w.setStyleSheet(qss)
            w.update()
        if hasattr(w, "_pdf_vorschau_palette"):
            w._pdf_vorschau_palette()

    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        self._bereit = False
        self._timer.stop()
        self._material.detach()
        self.aktiv = False
        self.dialog.removeEventFilter(self)
        self.dialog.setStyleSheet(self._basis_qss)
        if getattr(self.dialog, "_dokument_glas", None) is self:
            self.dialog._dokument_glas = None

    def an_native_shell_abgeben(self):
        self.stop()


class MacPopupGlas(QObject):
    """Nur eigenes Qt-Combo-Popup; zunächst deckende lesbare Theme-Liste."""
    def __init__(self, popup, combo, quelle):
        super().__init__(popup)
        self.popup, self.combo, self.quelle = popup, combo, quelle
        self._material = quelle._material_factory()
        self._basis_qss = popup.styleSheet()
        view = combo.view()
        self._view_flags = (view.autoFillBackground(), view.viewport().autoFillBackground(),
                            view.viewport().testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.aktualisieren)
        _prepare(popup)
        popup.installEventFilter(self)
        material = self._material
        popup.destroyed.connect(lambda *_: material.detach())

    def planen(self):
        # Erst deckend, danach nur bei erfolgreichem Cocoa-Blur transparent.
        self._style(False)
        self._timer.start(0)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Hide:
            self._material.detach()
            self._timer.stop()
            self._style(False)
        elif event.type() in (QEvent.WinIdChange, QEvent.Resize):
            self._timer.start(0)
        return False

    def _style(self, aktiv):
        from ui.fensterglas import _rgba, _DECKKRAFT
        p = self.quelle._palette()
        bg, fg = p.color(QPalette.ToolTipBase), p.color(QPalette.Text)
        accent, selected = p.color(QPalette.Link), p.color(QPalette.HighlightedText)
        fill = _rgba(bg, max(198, _DECKKRAFT[self.quelle.stufe][2]+30)) if aktiv else bg.name()
        root = "transparent" if aktiv else bg.name()
        qss = self._basis_qss + f"""
QComboBoxPrivateContainer {{background:{root};border:0;}}
QComboBoxPrivateContainer QAbstractItemView {{background-color:{fill};color:{fg.name()};
border:1px solid {_rgba(fg,48)};border-radius:6px;outline:0;selection-background-color:{accent.name()};selection-color:{selected.name()};}}
QComboBoxPrivateContainer QAbstractItemView::item:selected {{background:{accent.name()};color:{selected.name()};}}
"""
        if self.popup.styleSheet() != qss:
            self.popup.setStyleSheet(qss)
        view = self.combo.view()
        auto, vp_auto, opaque = self._view_flags
        view.setAutoFillBackground(False if aktiv else auto)
        view.viewport().setAutoFillBackground(False if aktiv else vp_auto)
        view.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False if aktiv else opaque)

    def aktualisieren(self):
        if not self.popup.isVisible():
            return
        host = getattr(self.combo.window(), "_dokument_glas", None)
        aktiv = bool(self.quelle.aktiv and (host is None or host.aktiv)
                     and self._material.aktualisieren(self.popup, self.quelle._palette(), "popup"))
        if not aktiv:
            self._material.detach()
        self._style(aktiv)

    def stop(self):
        self._timer.stop()
        self._material.detach()
        self.popup.removeEventFilter(self)
        self._style(False)
        self.popup.setStyleSheet(self._basis_qss)
        if getattr(self.popup, "_mac_popup_glass", None) is self:
            self.popup._mac_popup_glass = None
