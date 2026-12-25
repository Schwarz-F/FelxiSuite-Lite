"""Ein Original-Windows-Fensterrahmen im gezeichneten FelxiSuite-Menüband.

Adaptiert aus AeroUI Classic PySide6 1.1.1 (MIT), Copyright 2026 AeroUI Contributors.
Lizenz: dokumentation/AeroUI-MIT-LICENSE.txt.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QPoint, QPointF, QRectF

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSEMOVE, WM_NCMOUSEHOVER, WM_NCMOUSELEAVE = 0x00A0, 0x02A0, 0x02A2
WM_WINDOWPOSCHANGED = 0x0047
WM_DISPLAYCHANGE, WM_SETTINGCHANGE = 0x007E, 0x001A
SPI_SETWORKAREA = 0x002F
WM_ENTERSIZEMOVE, WM_EXITSIZEMOVE = 0x0231, 0x0232
_DWM_NC = {0x0085, 0x0086}
WM_MOUSEMOVE, WM_LBUTTONDOWN = 0x0200, 0x0201
WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCDESTROY = 0x00A1, 0x00A2, 0x0082
WM_NCLBUTTONDBLCLK = 0x00A3
WM_GETTITLEBARINFOEX = 0x033F
WM_LBUTTONUP, WM_CANCELMODE, WM_CAPTURECHANGED = 0x0202, 0x001F, 0x0215
WM_SYSCOMMAND = 0x0112
SC_CLOSE, SC_MINIMIZE, SC_MAXIMIZE, SC_RESTORE = 0xF060, 0xF020, 0xF030, 0xF120
_RDW_INVALIDATE, _RDW_NOERASE, _RDW_FRAME = 0x0001, 0x0020, 0x0400
WM_DWMCOMPOSITIONCHANGED = 0x031E
WM_GETMINMAXINFO = 0x0024
WM_DPICHANGED = 0x02E0
WM_ACTIVATE = 0x0006
WVR_REDRAW = 0x0300
HTCLIENT, HTCAPTION, HTMINBUTTON, HTMAXBUTTON, HTCLOSE = 1, 2, 8, 9, 20
_SYSTEMKNOPF = {HTMINBUTTON: SC_MINIMIZE, HTMAXBUTTON: SC_MAXIMIZE, HTCLOSE: SC_CLOSE}
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CAPTION, WS_SYSMENU = 0x00C00000, 0x00080000
WS_THICKFRAME, WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00040000, 0x00020000, 0x00010000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOWNORMAL, SW_SHOWNOACTIVATE = 1, 4
SWP_FRAMECHANGED = 0x0020
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 1, 2, 4, 16
MONITOR_DEFAULTTONEAREST = 2
DWMWA_TRANSITIONS_FORCEDISABLED = 3
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWA_BORDER_COLOR = 33, 34
DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR = 35, 36
DWMWCP_DEFAULT, DWMWCP_DONOTROUND = 0, 1
DWMWA_COLOR_NONE, DWMWA_COLOR_DEFAULT = 0xFFFFFFFE, 0xFFFFFFFF


class RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


class TITLEBARINFOEX(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("title", RECT),
                ("states", wintypes.DWORD * 6), ("rects", RECT * 6)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwnd", wintypes.HWND), ("hover_time", wintypes.DWORD)]


class POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [('length', wintypes.UINT), ('flags', wintypes.UINT),
                ('showCmd', wintypes.UINT), ('ptMinPosition', POINT),
                ('ptMaxPosition', POINT), ('rcNormalPosition', RECT)]


class MARGINS(ctypes.Structure):
    _fields_ = [('cxLeftWidth', ctypes.c_int), ('cxRightWidth', ctypes.c_int),
                ('cyTopHeight', ctypes.c_int), ('cyBottomHeight', ctypes.c_int)]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [('ptReserved', POINT), ('ptMaxSize', POINT),
                ('ptMaxPosition', POINT), ('ptMinTrackSize', POINT),
                ('ptMaxTrackSize', POINT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', RECT),
                ('rcWork', RECT), ('dwFlags', wintypes.DWORD)]


# ctypes.wintypes.MSG maps to Windows' native MSG layout on the actual host.
# Use pointer-size LRESULT, not 32-bit LONG, on Windows ARM64/x64.
LRESULT = ctypes.c_ssize_t


class DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("enabled", wintypes.BOOL),
                ("region", wintypes.HRGN), ("transition", wintypes.BOOL)]


def signed_screen_xy(lparam: int) -> tuple[int, int]:
    """Negative monitor coordinates must use signed 16-bit LOW/HIGH words."""
    return (ctypes.c_short(lparam & 0xffff).value,
            ctypes.c_short((lparam >> 16) & 0xffff).value)


def compute_hit_test(x: int, y: int, width: int, height: int, border: int,
                     caption_height: int, *, maximized: bool = False,
                     quick_access_right: int = 0, native_button_left: int = 0) -> int:
    """Test hit regions in physical pixels (pure and platform independent)."""
    if not maximized:
        left, right = x < border, x >= width - border
        top, bottom = y < border, y >= height - border
        if top and left: return HTTOPLEFT
        if top and right: return HTTOPRIGHT
        if bottom and left: return HTBOTTOMLEFT
        if bottom and right: return HTBOTTOMRIGHT
        if left: return HTLEFT
        if right: return HTRIGHT
        if top: return HTTOP
        if bottom: return HTBOTTOM
    if 0 <= y < caption_height:
        if native_button_left and x >= native_button_left:
            return HTCLIENT  # DwmDefWindowProc owns this area first.
        if x < quick_access_right:
            return HTCLIENT  # QAction controls remain clickable.
        return HTCAPTION
    return HTCLIENT


class DwmIntegratedCaption(QAbstractNativeEventFilter):
    """App-level native event filter, installed *before* HWND frame recalculation.

    Keeping this QAbstractNativeEventFilter alive is crucial: nativeEvent on a
    QWidget alone can miss non-client messages managed by the Qt Windows plugin.
    """

    def __init__(self, widget, repaint=None):
        super().__init__()
        self.widget = widget
        self._repaint = repaint
        self._gedrueckter_knopf = 0
        self.hover_knopf = 0
        self.hover_gewechselt = None
        self.glas_max_klick = None
        self.arbeitsbereich_geaendert = None
        self.in_sizemove = False
        self._hover_aktiviert = False
        self._subclass_hwnd = 0
        self._subclass_callback = None
        self._comctl = None
        self.hwnd = 0
        self.active = False
        self.last_error = ''
        self.caption_height = 40
        self.messages = {'nccalc': 0, 'nchittest': 0, 'dwm_buttons': 0}
        self._dwm = None
        self._randgestaltung = None
        self._transitions_vorher = None
        self._user = None

    @staticmethod
    def available() -> bool:
        return os.name == 'nt' and sys.platform == 'win32'

    def _initialize(self):
        if self._user is not None:
            return
        self._user = ctypes.WinDLL('user32', use_last_error=True)
        self._dwm = ctypes.WinDLL('dwmapi', use_last_error=True)
        user, dwm = self._user, self._dwm
        # Auf 32-Bit-Windows sind die Ptr-Varianten Header-Aliase.
        if not hasattr(user, "GetWindowLongPtrW"):
            user.GetWindowLongPtrW = user.GetWindowLongW
            user.SetWindowLongPtrW = user.SetWindowLongW
        user.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        user.GetWindowRect.restype = wintypes.BOOL
        user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        user.GetClientRect.restype = wintypes.BOOL
        user.IsZoomed.argtypes = [wintypes.HWND]
        user.IsZoomed.restype = wintypes.BOOL
        user.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        user.GetWindowPlacement.restype = wintypes.BOOL
        user.SetWindowPlacement.argtypes = user.GetWindowPlacement.argtypes
        user.SetWindowPlacement.restype = wintypes.BOOL
        user.SetCapture.argtypes = [wintypes.HWND]
        user.SetCapture.restype = wintypes.HWND
        user.GetCapture.argtypes = []
        user.GetCapture.restype = wintypes.HWND
        user.ReleaseCapture.argtypes = []
        user.ReleaseCapture.restype = wintypes.BOOL
        user.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
        user.TrackMouseEvent.restype = wintypes.BOOL
        user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.PostMessageW.restype = wintypes.BOOL
        user.SendMessageW.argtypes = user.PostMessageW.argtypes
        user.SendMessageW.restype = LRESULT
        user.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user.GetCursorPos.restype = wintypes.BOOL
        user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        user.ClientToScreen.restype = wintypes.BOOL
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos.restype = wintypes.BOOL
        user.RedrawWindow.argtypes = [wintypes.HWND, ctypes.POINTER(RECT),
                                     wintypes.HRGN, wintypes.UINT]
        user.RedrawWindow.restype = wintypes.BOOL
        user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user.MonitorFromWindow.restype = wintypes.HMONITOR
        user.MonitorFromRect.argtypes = [ctypes.POINTER(RECT), wintypes.DWORD]
        user.MonitorFromRect.restype = wintypes.HMONITOR
        user.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        user.GetMonitorInfoW.restype = wintypes.BOOL
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(MARGINS)]
        dwm.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
        dwm.DwmDefWindowProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                         wintypes.LPARAM, ctypes.POINTER(LRESULT)]
        dwm.DwmDefWindowProc.restype = wintypes.BOOL
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                              ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmGetWindowAttribute.restype = ctypes.c_long
        dwm.DwmSetWindowAttribute.argtypes = dwm.DwmGetWindowAttribute.argtypes
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dwm.DwmEnableBlurBehindWindow.argtypes = [wintypes.HWND, ctypes.POINTER(DWM_BLURBEHIND)]
        dwm.DwmEnableBlurBehindWindow.restype = ctypes.c_long
        self._gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self._gdi.CreateRectRgn.argtypes = [ctypes.c_int] * 4
        self._gdi.CreateRectRgn.restype = wintypes.HRGN
        self._gdi.DeleteObject.argtypes = [wintypes.HANDLE]
        self._gdi.DeleteObject.restype = wintypes.BOOL

    def dpi(self) -> int:
        api = getattr(self._user, 'GetDpiForWindow', None)
        if api is None:
            return 96
        api.argtypes, api.restype = [wintypes.HWND], wintypes.UINT
        return int(api(self.hwnd)) or 96

    def resize_border(self) -> int:
        """Physical invisible sizing border kept outside the painted client."""
        api = getattr(self._user, 'GetSystemMetricsForDpi', None)
        if api is not None:
            api.argtypes = [ctypes.c_int, wintypes.UINT]
            api.restype = ctypes.c_int
            return max(1, int(api(32, self.dpi()) + api(92, self.dpi())))
        return max(1, round(8 * self.dpi() / 96))

    def setup(self) -> bool:
        if not self.available():
            self.last_error = 'Nur Windows 10/11 unterstützt native DWM-Buttons.'
            return False
        try:
            self._initialize()
            self._subclass_entfernen()
            self.hwnd = int(self.widget.winId())
            hwnd = wintypes.HWND(self.hwnd)
            style = int(self._user.GetWindowLongPtrW(hwnd, GWL_STYLE))
            needed = WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
            if style & needed != needed:
                self._user.SetWindowLongPtrW(hwnd, GWL_STYLE, style | needed)
            # Alpha backing store is required, but WS_EX_LAYERED is not: Qt
            # keeps framed alpha windows non-layered as long as opacity is 1.
            ex = int(self._user.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
            if ex & WS_EX_LAYERED:
                self.last_error = 'Qt hat WS_EX_LAYERED aktiviert; native DWM-Buttons benötigen einen nicht-layered HWND.'
                return False
            # Activate BEFORE FRAMECHANGED, since this triggers NCCALCSIZE.
            self.active = True
            hr = self.extend_frame()
            if hr != 0:
                self.active = False
                self.last_error = f'DwmExtendFrameIntoClientArea: 0x{hr & 0xffffffff:08X}'
                return False
            ok = self._user.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                      SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
            if not ok:
                self.active = False
                self.last_error = 'SetWindowPos(SWP_FRAMECHANGED) fehlgeschlagen.'
                return False
            if not self._subclass_anbringen():
                self.stop()
                self.last_error = "Windows-Klickweiterleitung konnte nicht aktiviert werden."
                return False
            self._glas_transitionen_deaktivieren()
            self.last_error = ""
            return True
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            if self.active:
                self.stop()
            self.last_error = f'{type(exc).__name__}: {exc}'
            return False

    def _glas_transitionen_deaktivieren(self):
        # Nur für diesen eigenen HWND: die native Maximize/Snap-Animation
        # präsentiert sonst zeitweise die noch ungefüllte Glasfläche.
        vorher = wintypes.BOOL()
        gelesen = self._dwm.DwmGetWindowAttribute(
            self.hwnd, DWMWA_TRANSITIONS_FORCEDISABLED, ctypes.byref(vorher),
            ctypes.sizeof(vorher)) == 0
        deaktiviert = wintypes.BOOL(True)
        if self._dwm.DwmSetWindowAttribute(
                self.hwnd, DWMWA_TRANSITIONS_FORCEDISABLED,
                ctypes.byref(deaktiviert), ctypes.sizeof(deaktiviert)) == 0:
            self._transitions_vorher = bool(vorher.value) if gelesen else False

    def _glas_transitionen_wiederherstellen(self):
        if self._transitions_vorher is not None:
            vorher = wintypes.BOOL(self._transitions_vorher)
            self._dwm.DwmSetWindowAttribute(
                self.hwnd, DWMWA_TRANSITIONS_FORCEDISABLED,
                ctypes.byref(vorher), ctypes.sizeof(vorher))
            self._transitions_vorher = None

    def extend_frame(self) -> int:
        """Reapply glass without triggering another WM_NCCALCSIZE cycle."""
        return self._dwm.DwmExtendFrameIntoClientArea(
            wintypes.HWND(self.hwnd), ctypes.byref(MARGINS(-1, -1, -1, -1)))

    def _subclass_anbringen(self):
        # Qt reicht nicht alle gesendeten NC-Mausnachrichten durch den
        # globalen Filter. Nur den eigenen HWND lokal unterklassifizieren.
        proc_typ = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM,
                                       ctypes.c_size_t, ctypes.c_size_t)
        self._comctl = ctypes.WinDLL("comctl32", use_last_error=True)
        api = self._comctl
        api.SetWindowSubclass.argtypes = [wintypes.HWND, proc_typ, ctypes.c_size_t, ctypes.c_size_t]
        api.SetWindowSubclass.restype = wintypes.BOOL
        api.RemoveWindowSubclass.argtypes = [wintypes.HWND, proc_typ, ctypes.c_size_t]
        api.RemoveWindowSubclass.restype = wintypes.BOOL
        api.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        api.DefSubclassProc.restype = LRESULT

        def proc(hwnd, msg, wparam, lparam, key, ref):
            if msg == WM_NCDESTROY:
                self._gedrueckter_knopf = self.hover_knopf = 0
                self._hover_aktiviert = False
                self.in_sizemove = False
                self._subclass_entfernen()
            elif self.active:
                try:
                    if msg in (WM_NCMOUSEMOVE, WM_NCMOUSEHOVER, WM_NCMOUSELEAVE):
                        # Windows zeichnet den Hover selbst. Derselbe native Hit-Test
                        # wie beim Klick, auch wenn Qt ein generisches wParam liefert.
                        knopf = self._hover_nachricht(msg, lparam)
                        if msg != WM_NCMOUSELEAVE and knopf:
                            wparam = knopf
                            lparam = self._dwm_hover_punkt(lparam)
                        handled, result = self._dwm_nachricht(msg, wparam, lparam)
                        if handled:
                            return result
                    elif msg in (WM_MOUSEMOVE, WM_LBUTTONDOWN):
                        # Maximiert kann Windows den sichtbaren unteren
                        # Streifen weiterhin als Client-Mausereignis liefern.
                        # Ausschliesslich die reservierte Systemzone umleiten.
                        punkt = self._max_client_knopf_punkt(lparam)
                        if punkt is not None and not self._gedrueckter_knopf:
                            if msg == WM_MOUSEMOVE:
                                knopf = self._knopf_an_position(punkt)
                                self._hover_setzen(knopf)
                                nativer_punkt = self._dwm_hover_punkt(punkt)
                                handled, result = self._dwm_nachricht(
                                    WM_NCMOUSEMOVE, knopf, nativer_punkt)
                                return result if handled else api.DefSubclassProc(
                                    hwnd, WM_NCMOUSEMOVE, knopf, nativer_punkt)
                            knopf = self._knopf_an_position(punkt)
                            if self._systemklick(WM_NCLBUTTONDOWN, knopf, punkt):
                                return 0
                        elif msg == WM_MOUSEMOVE and not self._gedrueckter_knopf:
                            self.hover_verlassen()
                    if (self.glas_max_klick is not None
                            and not self._user.IsZoomed(hwnd)
                            and ((msg == WM_NCLBUTTONDBLCLK and wparam == HTCAPTION)
                                 or (msg == WM_SYSCOMMAND and wparam & 0xFFF0 == SC_MAXIMIZE))
                            and self.glas_max_klick()):
                        return 0
                    if (msg == WM_WINDOWPOSCHANGED and self.glas_max_klick is not None
                            and self._user.IsZoomed(hwnd)):
                        # Native Snap-Zustandsmeldung ist kein zweiter
                        # Benutzer-Knopf: eine verspätete Meldung darf
                        # die gerade gefüllte Arbeitsfläche nicht toggeln.
                        self.glas_max_klick(native_snap=True)
                    if self._systemklick(msg, wparam, lparam):
                        return 0
                except (OSError, ValueError, RuntimeError, ctypes.ArgumentError):
                    self._druck_beenden()
            return api.DefSubclassProc(hwnd, msg, wparam, lparam)

        self._subclass_callback = proc_typ(proc)
        if api.SetWindowSubclass(self.hwnd, self._subclass_callback, 1, 0):
            self._subclass_hwnd = self.hwnd
            return True
        return False

    def _subclass_entfernen(self):
        if self._subclass_hwnd and self._subclass_callback is not None:
            self._comctl.RemoveWindowSubclass(self._subclass_hwnd, self._subclass_callback, 1)
            self._subclass_hwnd = 0

    def _framechanged(self):
        return bool(self._user.SetWindowPos(self.hwnd, None, 0, 0, 0, 0,
                    SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE))

    def stop(self):
        if self.active and self.hwnd:
            self._druck_beenden()
            self._hover_setzen(0)
            self._hover_aktiviert = False
            self._subclass_entfernen()
            if self._randgestaltung is not None:
                self._glasrand_setzen(DWMWA_COLOR_DEFAULT, DWMWCP_DEFAULT)
                self._randgestaltung = None
            self._glas_transitionen_wiederherstellen()
            self.active = False
            self.set_alpha(False)
            self._dwm.DwmExtendFrameIntoClientArea(self.hwnd, ctypes.byref(MARGINS(0, 0, 0, 0)))
            self._framechanged()

    def button_width(self):
        """Physische Breite der drei Original-Systemschaltflächen inkl. Rand."""
        box = RECT()
        if self._dwm.DwmGetWindowAttribute(self.hwnd, 5, ctypes.byref(box), ctypes.sizeof(box)) == 0:
            window = RECT()
            if self._user.GetWindowRect(self.hwnd, ctypes.byref(window)) and 40 < box.right-box.left < 900:
                return max(box.right-box.left, window.right-window.left-box.left)
        return round(3 * 46 * self.dpi() / 96) + self.resize_border()

    def _glasrand_setzen(self, farbe, eckstil):
        # Seit Windows 11. Ein aelteres Windows ignoriert diese Attribute;
        # der Qt-Rand bleibt dann als Rueckfall erhalten.
        for attr, zahl in ((DWMWA_BORDER_COLOR, farbe),
                           (DWMWA_WINDOW_CORNER_PREFERENCE, eckstil)):
            wert = wintypes.DWORD(zahl)
            self._dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(wert),
                                            ctypes.sizeof(wert))

    def glasrand_anpassen(self, arbeitsflaeche, farbe):
        if not (self.active and self.hwnd):
            return
        # Der ueber dem Qt-Inhalt liegende DWM-Strich darf nicht den Desktop
        # zeigen. Die normale Ecke bleibt nativ; nur die gefuellte Flaeche
        # ist bis in die Ecken buendig. Keine Aenderung an Hit-Tests/Geometrie.
        colorref = farbe.red() | farbe.green() << 8 | farbe.blue() << 16
        farbe_ecken = ((DWMWA_COLOR_NONE, DWMWCP_DONOTROUND) if arbeitsflaeche
                       else (colorref, DWMWCP_DEFAULT))
        status = (self.hwnd, *farbe_ecken)
        if self._randgestaltung != status:
            self._glasrand_setzen(*farbe_ecken)
            self._randgestaltung = status

    def dialog_titelfarben(self, titel=None, text=None, rand=None):
        """Farben der echten Windows-Dialogleiste, ohne deren Knopfraster zu aendern."""
        for attr, farbe in ((DWMWA_CAPTION_COLOR, titel), (DWMWA_TEXT_COLOR, text),
                            (DWMWA_BORDER_COLOR, rand)):
            rgb = (farbe.red() | farbe.green() << 8 | farbe.blue() << 16
                   if farbe is not None else DWMWA_COLOR_DEFAULT)
            wert = wintypes.DWORD(rgb)
            self._dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(wert),
                                            ctypes.sizeof(wert))

    def caption_dark(self, is_dark):
        enabled = ctypes.c_int(bool(is_dark))
        for attr in (20, 19):
            if self._dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(enabled), ctypes.sizeof(enabled)) == 0:
                return

    def set_alpha(self, enabled=True):
        """Leerregion wie in AeroUI: kombiniert ACCENT mit gerahmtem Qt-Alpha."""
        if not self._dwm or not self.hwnd:
            return False
        region = self._gdi.CreateRectRgn(0, 0, 0, 0) if enabled else None
        if enabled and not region:
            return False
        try:
            param = DWM_BLURBEHIND(3 if enabled else 1, enabled, region, False)
            return self._dwm.DwmEnableBlurBehindWindow(self.hwnd, ctypes.byref(param)) == 0
        finally:
            if region:
                self._gdi.DeleteObject(region)

    def caption_neu_zeichnen(self):
        if self.active and self.hwnd:
            # Nur invalidieren; kein synchrones WM_PAINT mitten in Qt-Layouts.
            return bool(self._user.RedrawWindow(self.hwnd, None, None,
                           _RDW_INVALIDATE | _RDW_FRAME | _RDW_NOERASE))
        return False

    def client_top_offset(self) -> int | None:
        """Detect a remaining separate OS title bar, not merely a successful HRESULT."""
        if not self.active:
            return None
        frame, client = RECT(), POINT(0, 0)
        hwnd = wintypes.HWND(self.hwnd)
        if not self._user.GetWindowRect(hwnd, ctypes.byref(frame)):
            return None
        if not self._user.ClientToScreen(hwnd, ctypes.byref(client)):
            return None
        return client.y - frame.top

    def frame_health(self) -> tuple[bool, str]:
        offset = self.client_top_offset()
        if offset is None:
            return False, 'Clientbereich kann nicht ermittelt werden.'
        tolerance = round((9 if self.widget.isMaximized() else 2) * self.dpi() / 96)
        if offset > tolerance:
            return False, f'Zusätzlicher OS-Titelbalken erkannt: Client-Offset {offset}px.'
        if not self.messages['nccalc']:
            return False, 'WM_NCCALCSIZE wurde nicht empfangen.'
        return True, f'Native DWM-Frame-Höhe geprüft; Client-Offset {offset}px.'

    def diagnostic(self) -> dict:
        if self._user is None or not self.hwnd:
            return {'mode': 'native-dwm', 'active': False, 'error': self.last_error}
        hwnd = wintypes.HWND(self.hwnd)
        return {'mode': 'native-dwm', 'active': self.active, 'hwnd': hex(self.hwnd),
                'style': hex(int(self._user.GetWindowLongPtrW(hwnd, GWL_STYLE)) & 0xffffffff),
                'exstyle': hex(int(self._user.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)) & 0xffffffff),
                'client_top_offset': self.client_top_offset(),
                'messages': dict(self.messages), 'error': self.last_error}

    def _monitor_info(self, rahmen=None):
        if rahmen is not None:
            monitor = self._user.MonitorFromRect(ctypes.byref(rahmen), MONITOR_DEFAULTTONEAREST)
        else:
            monitor = self._user.MonitorFromWindow(self.hwnd, MONITOR_DEFAULTTONEAREST)
        if not monitor:
            return None
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        return info if self._user.GetMonitorInfoW(monitor, ctypes.byref(info)) else None

    def _fensterrahmen(self):
        box = RECT()
        if self.active and self._user.GetWindowRect(self.hwnd, ctypes.byref(box)):
            return box
        return None

    @staticmethod
    def _rahmenwerte(rect):
        return rect.left, rect.top, rect.right, rect.bottom

    def _rahmen_setzen(self, rect):
        return bool(self._user.SetWindowPos(
            self.hwnd, None, rect.left, rect.top,
            rect.right-rect.left, rect.bottom-rect.top,
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED))

    def _arbeitsflaechen_rahmen(self, work):
        rand = self.resize_border()
        return RECT(work.left-rand, work.top, work.right+rand, work.bottom+rand)

    def _placement_koordinaten(self, rect, info, *, zu_workspace):
        # WINDOWPLACEMENT normal positions use workspace coordinates for
        # ordinary top-level windows. A taskbar at the left/top must not
        # make the saved window creep on repeated restores.
        if self._user.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return RECT(*self._rahmenwerte(rect))
        sign = -1 if zu_workspace else 1
        dx = sign * (info.rcWork.left-info.rcMonitor.left)
        dy = sign * (info.rcWork.top-info.rcMonitor.top)
        return RECT(rect.left+dx, rect.top+dy, rect.right+dx, rect.bottom+dy)

    def arbeitsflaeche_aus_maximum(self):
        """Atomically restore an actual Snap-maximized HWND into glass work area.

        SetWindowPlacement carries normal position and show state in one
        native call. Avoid showing a small temporary normal window before
        expanding it again, and keep the previous restore rectangle.
        """
        if not self.active or not self._user.IsZoomed(self.hwnd):
            return None
        info = self._monitor_info()
        if info is None:
            return None
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(wp)
        if not self._user.GetWindowPlacement(self.hwnd, ctypes.byref(wp)):
            return None
        vorher_workspace = RECT(*self._rahmenwerte(wp.rcNormalPosition))
        vorher_info = self._monitor_info(vorher_workspace) or info
        vorher = self._placement_koordinaten(vorher_workspace, vorher_info, zu_workspace=False)
        ziel = self._arbeitsflaechen_rahmen(info.rcWork)
        wp.rcNormalPosition = self._placement_koordinaten(ziel, info, zu_workspace=True)
        wp.flags = 0
        wp.showCmd = SW_SHOWNORMAL
        if not self._user.SetWindowPlacement(self.hwnd, ctypes.byref(wp)):
            return None
        nachher = self._fensterrahmen()
        if self._user.IsZoomed(self.hwnd):
            return None
        if (nachher is None or self._rahmenwerte(nachher) != self._rahmenwerte(ziel)
                or self.arbeitsflaechen_client() != self._rahmenwerte(info.rcWork)):
            # Manche Windows-Versionen begrenzen den unsichtbaren Restore-
            # Rahmen. Ein einziger korrigierender FRAMECHANGED-Aufruf in
            # derselben Transaktion schließt dann den sichtbaren Client.
            if not self._rahmen_setzen(ziel):
                self._rahmen_setzen(vorher)
                return None
        nachher = self._fensterrahmen()
        if (nachher is None or self._rahmenwerte(nachher) != self._rahmenwerte(ziel)
                or self.arbeitsflaechen_client() != self._rahmenwerte(info.rcWork)):
            self._rahmen_setzen(vorher)
            return None
        return vorher, self._rahmenwerte(ziel)

    def arbeitsflaeche_fuellen(self):
        """Physische Arbeitsflaeche fuellen, ohne WS_MAXIMIZE zu setzen."""
        info = self._monitor_info() if self.active else None
        if info is None or self._user.IsZoomed(self.hwnd):
            return None
        vorher = self._fensterrahmen()
        if vorher is None:
            return None
        work = info.rcWork
        # Der HWND muss auch im Glas-Arbeitsflächenmodus den vollständigen
        # unsichtbaren Größenrahmen behalten. Andernfalls berechnet Qt die
        # Client-Größe aus falschen normalen Rahmenabständen: z.B. Win32
        # 1920 px, Qt nur 1911 px, mit einem unbemalten Streifen am Rand.
        # Wie beim nativen Maximieren ragt nur der Größenrahmen über die
        # rcWork-Kante. _client_rect begrenzt den sichtbaren Client exakt
        # auf rcWork, die obere native Knopfleiste bleibt an work.top.
        ziel = self._arbeitsflaechen_rahmen(work)
        if not self._rahmen_setzen(ziel):
            return None
        nachher = self._fensterrahmen()
        if (nachher is None or self._rahmenwerte(nachher) != self._rahmenwerte(ziel)
                or self._user.IsZoomed(self.hwnd)
                or self.arbeitsflaechen_client() != self._rahmenwerte(work)):
            self._rahmen_setzen(vorher)
            return None
        return vorher, self._rahmenwerte(ziel)

    def arbeitsflaechen_client(self):
        """Sichtbaren Client statt des unsichtbaren Resize-Rahmens messen."""
        p, box = POINT(), RECT()
        if (self._user.ClientToScreen(self.hwnd, ctypes.byref(p))
                and self._user.GetClientRect(self.hwnd, ctypes.byref(box))):
            return p.x, p.y, p.x + box.right, p.y + box.bottom
        return None

    def arbeitsflaeche_gefuellt(self, ziel):
        box = self._fensterrahmen()
        return (box is not None and not self._user.IsZoomed(self.hwnd)
                and self._rahmenwerte(box) == ziel)

    def arbeitsflaeche_wiederherstellen(self, vorher):
        info = self._monitor_info(vorher)
        if info is None:
            return False
        arbeitsflaeche = info.rcWork
        if (min(arbeitsflaeche.right, vorher.right) <= max(arbeitsflaeche.left, vorher.left)
                or min(arbeitsflaeche.bottom, vorher.bottom) <= max(arbeitsflaeche.top, vorher.top)):
            # Monitor entfernt: vorherige Groesse in die naechste Arbeitsflaeche legen.
            x, y = arbeitsflaeche.left, arbeitsflaeche.top
            vorher = RECT(x, y, min(arbeitsflaeche.right, x + vorher.right-vorher.left),
                          min(arbeitsflaeche.bottom, y + vorher.bottom-vorher.top))
        return self._rahmen_setzen(vorher)

    def _max_size(self, lparam: int) -> bool:
        if not lparam:
            return False
        data = self._monitor_info()
        if data is None:
            return False
        m, work = data.rcMonitor, data.rcWork
        info = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
        # Der HWND darf mit seinem unsichtbaren Größenrahmen überstehen;
        # der Client wird separat und genau auf die Arbeitsfläche gesetzt.
        rand = self.resize_border()
        info.ptMaxPosition.x, info.ptMaxPosition.y = (work.left - m.left - rand,
                                                       work.top - m.top - rand)
        info.ptMaxSize.x, info.ptMaxSize.y = (work.right - work.left + 2 * rand,
                                              work.bottom - work.top + 2 * rand)
        return True

    def _client_rect(self, rect):
        rand = self.resize_border()
        # Qt aktualisiert isMaximized() teilweise erst nach WM_NCCALCSIZE.
        # Der HWND-Stil ist früher aktuell; die Form des Vorschlags deckt
        # zusätzlich die erste Maximieren-Nachricht ab.
        info = self._monitor_info(rect)
        work = info.rcWork if info is not None else None
        maximiert = bool(self._user.IsZoomed(self.hwnd)) or self.widget.isMaximized()
        if work is not None:
            nimmt_arbeitsflaeche_ein = (
                abs(rect.left - work.left) <= 2 * rand and
                abs(rect.top - work.top) <= 2 * rand and
                abs(rect.right - work.right) <= 2 * rand and
                abs(rect.bottom - work.bottom) <= 2 * rand)
            fast_voll = (rect.right - rect.left >= work.right - work.left - 2 * rand
                         and rect.bottom - rect.top >= work.bottom - work.top - 2 * rand)
            if nimmt_arbeitsflaeche_ein or (maximiert and fast_voll):
                rect.left, rect.top, rect.right, rect.bottom = (
                    work.left, work.top, work.right, work.bottom)
                return
        rect.left += rand
        rect.right -= rand
        rect.bottom -= rand
        if maximiert and work is None:
            rect.top += rand

    def nativeEventFilter(self, event_type, message):
        if not self.active or not self.hwnd or not self.available():
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            if int(msg.hWnd) != self.hwnd:
                return False, 0
            return self.process(msg)
        except (TypeError, ValueError, OSError, AttributeError, RuntimeError):
            return False, 0

    def _knopfgrenzen(self, *, sichtbar=True):
        box, fenster = RECT(), RECT()
        if (self._dwm.DwmGetWindowAttribute(self.hwnd, 5, ctypes.byref(box), ctypes.sizeof(box)) != 0
                or not self._user.GetWindowRect(self.hwnd, ctypes.byref(fenster))):
            return None
        if not 60 < box.right - box.left < 900 or not 5 < box.bottom - box.top < 200:
            return None
        top = fenster.top + box.top
        if sichtbar and self._user.IsZoomed(self.hwnd):
            # DWM meldet den Bereich relativ zum (teils unsichtbaren)
            # Fensterrahmen. Die Trefferzone beginnt im sichtbaren Client.
            origin = POINT()
            if self._user.ClientToScreen(self.hwnd, ctypes.byref(origin)):
                top = max(top, origin.y)
        return RECT(fenster.left + box.left, top,
                    fenster.left + box.right, top + box.bottom - box.top)

    def _knopf_an_position(self, punkt):
        """Echte DWM-Zonen, mit geometrischer Reserve bei verzögertem Hit-Test."""
        handled, wert = self._dwm_nachricht(WM_NCHITTEST, 0, punkt)
        if handled and wert in _SYSTEMKNOPF:
            return wert
        box = self._knopfgrenzen()
        sx, sy = signed_screen_xy(punkt)
        if box and box.left <= sx < box.right and box.top <= sy < box.bottom:
            drittel = min(2, 3 * (sx - box.left) // (box.right - box.left))
            return (HTMINBUTTON, HTMAXBUTTON, HTCLOSE)[drittel]
        return 0

    def _max_client_knopf_punkt(self, lparam):
        if not self._user.IsZoomed(self.hwnd):
            return None
        x, y = signed_screen_xy(lparam)
        p = POINT(x, y)
        if not self._user.ClientToScreen(self.hwnd, ctypes.byref(p)):
            return None
        bounds = self._knopfgrenzen()
        if bounds is None or not (bounds.left <= p.x < bounds.right
                                  and bounds.top <= p.y < bounds.bottom):
            return None
        if self._qt_titelflaeche(p.x, p.y) == "client":
            return None
        return ctypes.c_int32(((p.y & 0xFFFF) << 16) | (p.x & 0xFFFF)).value

    def _dwm_hover_punkt(self, punkt):
        if self._user.IsZoomed(self.hwnd):
            # Fuer den sichtbaren unteren Streifen bleibt das Hover-Ziel
            # der echte Windows-Knopf, nicht ein Qt-Overlay. Nur die an DWM
            # weitergereichte Y-Position auf dessen Bereich begrenzen.
            rahmen = self._knopfgrenzen(sichtbar=False)
            x, y = signed_screen_xy(punkt)
            if rahmen is not None and y >= rahmen.bottom:
                y = rahmen.bottom - 2
                return ctypes.c_int32(((y & 0xFFFF) << 16) | (x & 0xFFFF)).value
        return punkt

    def _nativer_knopfrahmen(self, knopf, *, zone=None):
        """Windows meldet die echten, verschieden breiten Einzelknopfflaechen."""
        if knopf not in _SYSTEMKNOPF:
            return None
        zone = zone or self._knopfgrenzen()
        if zone is None:
            return None
        details = TITLEBARINFOEX()
        details.size = ctypes.sizeof(details)
        self._user.SendMessageW(self.hwnd, WM_GETTITLEBARINFOEX, 0, ctypes.addressof(details))
        index = {HTMINBUTTON: 2, HTMAXBUTTON: 3, HTCLOSE: 5}[knopf]
        rect = details.rects[index]
        rand = max(3, self.resize_border())
        if (10 < rect.right-rect.left < 180 and 8 < rect.bottom-rect.top < 150
                and zone.left-rand <= rect.left < rect.right <= zone.right+rand
                and zone.top-rand <= rect.top < rect.bottom <= zone.bottom+rand):
            return rect
        return None

    def max_hover_rect(self):
        """Sichtbares Windows-Knopfrechteck, ohne Radius oder Innenabstand."""
        if (not self.active or self.hover_knopf not in _SYSTEMKNOPF
                or not self._user.IsZoomed(self.hwnd)):
            return QRectF()
        box = self._knopfgrenzen()
        origin = POINT()
        if box is None or not self._user.ClientToScreen(self.hwnd, ctypes.byref(origin)):
            return QRectF()
        native = self._nativer_knopfrahmen(self.hover_knopf, zone=box)
        if native is None:
            i = (HTMINBUTTON, HTMAXBUTTON, HTCLOSE).index(self.hover_knopf)
            width = (box.right - box.left) / 3
            native = RECT(round(box.left + i*width), box.top,
                          round(box.left + (i+1)*width), box.bottom)
        scale = self.widget.devicePixelRatioF()
        x1, x2 = (native.left-origin.x)/scale, (native.right-origin.x)/scale
        y1, y2 = (native.top-origin.y)/scale, (native.bottom-origin.y)/scale
        return QRectF(x1, y1, x2-x1, y2-y1).intersected(QRectF(self.widget.rect()))

    def max_hover_symbolmetrik(self, rect):
        """Symbolposition/-groesse aus Windows-DPI und nativem Einzelknopf."""
        box = self._knopfgrenzen()
        origin = POINT()
        qt_dpr = self.widget.devicePixelRatioF()
        win_scale = self.dpi() / 96
        vergroesserung = win_scale / qt_dpr
        if box is None or not self._user.ClientToScreen(self.hwnd, ctypes.byref(origin)):
            return QPointF(rect.center()), vergroesserung
        native = self._nativer_knopfrahmen(self.hover_knopf, zone=box)
        if native is not None:
            x = ((native.left + native.right - 1) / 2 - origin.x) / qt_dpr
            y = ((native.top + native.bottom - 1) / 2 - origin.y) / qt_dpr
        else:
            abstand = {HTCLOSE: 24, HTMAXBUTTON: 70, HTMINBUTTON: 116}[self.hover_knopf]
            x = (box.right - round(abstand * win_scale) - origin.x) / qt_dpr
            y = (box.top + round(14 * win_scale) - origin.y) / qt_dpr
        if not (rect.left()+4*vergroesserung <= x <= rect.right()-4*vergroesserung
                and rect.top()+4*vergroesserung <= y <= rect.bottom()-4*vergroesserung):
            return QPointF(rect.center()), vergroesserung
        return QPointF(x, y), vergroesserung

    def _hover_setzen(self, knopfid):
        if self.hover_knopf != knopfid:
            self.hover_knopf = knopfid
            if self.hover_gewechselt is not None:
                self.hover_gewechselt(knopfid)

    def _hover_nachricht(self, code, punkt):
        if code == WM_NCMOUSELEAVE:
            self._hover_aktiviert = False
            self._hover_setzen(0)
            return 0
        knopfid = self._knopf_an_position(punkt)
        self._hover_setzen(knopfid)
        if knopfid and not self._hover_aktiviert:
            # TME_LEAVE | TME_NONCLIENT: kein hängenbleibender Zustand
            # beim Übergang vom Glasrand auf App-Inhalte oder den Desktop.
            bereich = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), 0x12, self.hwnd, 0)
            self._hover_aktiviert = bool(self._user.TrackMouseEvent(ctypes.byref(bereich)))
        return knopfid

    def hover_verlassen(self):
        if self.hover_knopf:
            self._dwm_nachricht(WM_NCMOUSELEAVE)
            self._hover_aktiviert = False
            self._hover_setzen(0)

    def hover_position_pruefen(self):
        if not (self.active and self.hover_knopf and self.hwnd):
            return
        punkt = POINT()
        if self._user.GetCursorPos(ctypes.byref(punkt)):
            code = ((punkt.y & 0xFFFF) << 16) | (punkt.x & 0xFFFF)
            if self._knopf_an_position(code) != self.hover_knopf:
                self.hover_verlassen()

    def _dwm_nachricht(self, code, wparam=0, lparam=0):
        result = LRESULT(0)
        handled = self._dwm.DwmDefWindowProc(self.hwnd, code, wparam, lparam,
                                             ctypes.byref(result))
        return bool(handled), int(result.value)

    def _druck_beenden(self):
        knopfid = self._gedrueckter_knopf
        self._gedrueckter_knopf = 0
        if knopfid and self._user.GetCapture() == self.hwnd:
            self._user.ReleaseCapture()
        return knopfid

    def _systemklick(self, code, wparam, lparam):
        if code == WM_NCLBUTTONDOWN and wparam in _SYSTEMKNOPF:
            # Auch ohne Capture kann Windows das NC-Loslassen auf demselben
            # Knopf liefern. Nicht parallel die blockierende Standard-
            # Mausverfolgung starten: Es gibt genau einen Klickpfad.
            self._user.SetCapture(self.hwnd)
            self._gedrueckter_knopf = wparam
            return True
        if code in (WM_LBUTTONUP, WM_NCLBUTTONUP) and self._gedrueckter_knopf:
            sx, sy = signed_screen_xy(lparam)
            if code == WM_LBUTTONUP:
                release = POINT(sx, sy)
                if self._user.ClientToScreen(self.hwnd, ctypes.byref(release)):
                    sx, sy = release.x, release.y
            punkt = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
            druck = self._druck_beenden()
            getroffen = self._knopf_an_position(punkt)
            if getroffen == druck:
                auftrag = _SYSTEMKNOPF[druck]
                if druck == HTMAXBUTTON:
                    if self._user.IsZoomed(self.hwnd):
                        auftrag = SC_RESTORE
                    elif self.glas_max_klick is not None and self.glas_max_klick():
                        self.caption_neu_zeichnen()
                        return True
                # Den Standardbefehl an dieselbe native Fensterinstanz
                # schicken. Schließen läuft weiterhin durch Qt closeEvent.
                self._user.PostMessageW(self.hwnd, WM_SYSCOMMAND, auftrag, punkt)
            self.caption_neu_zeichnen()
            return True
        if code in (WM_CANCELMODE, WM_CAPTURECHANGED) and self._gedrueckter_knopf:
            self._druck_beenden()
        return False

    def _qt_titelflaeche(self, sx, sy):
        origin = POINT()
        if self._user.ClientToScreen(self.hwnd, ctypes.byref(origin)):
            qt_scale = self.widget.devicePixelRatioF()
            pos = self.widget.mapToGlobal(QPoint(round((sx-origin.x) / qt_scale),
                                                 round((sy-origin.y) / qt_scale)))
            pruefen = getattr(self.widget, "_ist_topbar_drag_flaeche", None)
            if pruefen is not None:
                return pruefen(pos.x(), pos.y())
        return False

    def process(self, msg) -> tuple[bool, int]:
        code = msg.message
        if code == WM_NCCALCSIZE:
            self.messages['nccalc'] += 1
            # Keep the proposed client rect, but do NOT preserve old pixels:
            # Windows' default upper-left copy leaves old caption/button alpha
            # blocks on a resized glass surface. DWM's extended frame remains.
            if msg.wParam:
                rc = ctypes.cast(msg.lParam, ctypes.POINTER(RECT)).contents
                self._client_rect(rc)
                return True, WVR_REDRAW
            return True, 0
        if code == WM_GETMINMAXINFO:
            self._max_size(int(msg.lParam))
            return False, 0
        if code == WM_DISPLAYCHANGE or (code == WM_SETTINGCHANGE and msg.wParam == SPI_SETWORKAREA):
            if self.arbeitsbereich_geaendert is not None and not self.in_sizemove:
                self.arbeitsbereich_geaendert()
            return False, 0
        if code in (WM_DWMCOMPOSITIONCHANGED, WM_DPICHANGED):
            if code == WM_DPICHANGED and self.arbeitsbereich_geaendert is not None and not self.in_sizemove:
                self.arbeitsbereich_geaendert()
            self.extend_frame()
            if code == WM_DWMCOMPOSITIONCHANGED:
                self.set_alpha()
            if self._repaint:
                self._repaint(True)
            return False
        # Eine reine Größenänderung oder Aktivierung braucht kein erneutes
        # DwmExtendFrame: das kann den Kompositionsfilm kurz zurücksetzen.
        if code in (WM_WINDOWPOSCHANGED, WM_ENTERSIZEMOVE, WM_EXITSIZEMOVE, WM_ACTIVATE):
            if code == WM_ENTERSIZEMOVE:
                self.in_sizemove = True
            elif code == WM_EXITSIZEMOVE:
                self.in_sizemove = False
            if self._repaint:
                self._repaint(False)
            return False, 0
        if code != WM_NCHITTEST and code not in _DWM_NC:
            return False, 0
        native_handled, result = self._dwm_nachricht(code, msg.wParam, msg.lParam)
        if code != WM_NCHITTEST:
            # DWM zeichnet nach wie vor die Originale samt Hover.
            return (True, result) if native_handled else (False, 0)
        self.messages["nchittest"] += 1
        window_rect = RECT()
        if not self._user.GetWindowRect(self.hwnd, ctypes.byref(window_rect)):
            return False, 0
        sx, sy = signed_screen_xy(int(msg.lParam))
        x, y = sx - window_rect.left, sy - window_rect.top
        width, height = window_rect.right - window_rect.left, window_rect.bottom - window_rect.top
        scale = self.dpi() / 96
        if 0 <= y < round(self.caption_height * scale):
            qt_flaeche = self._qt_titelflaeche(sx, sy)
        else:
            qt_flaeche = False
        # Interaktive Qt-Flächen, insbesondere der Benutzerrahmen, dürfen nie
        # an die unsichtbare native Verschiebe-/Buttonzone fallen.
        if qt_flaeche == "client":
            return True, HTCLIENT
        if native_handled and result in _SYSTEMKNOPF:
            self.messages["dwm_buttons"] += 1
            return True, result
        button_left = width - self.button_width()
        if 0 <= y < round(self.caption_height * scale) and x >= button_left:
            knopfid = self._knopf_an_position(int(msg.lParam))
            if knopfid:
                return True, knopfid
            return (True, result) if native_handled else (False, 0)
        hit = compute_hit_test(x, y, width, height, self.resize_border(), 0,
                               maximized=bool(self._user.IsZoomed(self.hwnd)))
        if hit != HTCLIENT:
            return True, hit
        if qt_flaeche is True:
            return True, HTCAPTION
        if native_handled and result not in (HTCAPTION, HTCLIENT):
            return True, result
        # Important: don't delegate plain client pixels to a WS_CAPTION window's
        # default hit test, or Windows may steal clicks from the quick-access bar.
        return True, HTCLIENT
