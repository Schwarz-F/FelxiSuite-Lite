"""Helfer für den rahmenlosen Fenstermodus: Größenänderung am Fensterrand
und Aero-Snap, damit sich das Fenster wie ein natives verhält.

Windows: Das klassische Win32-Rezept für rahmenlose Fenster --
``WS_THICKFRAME``-Stil setzen und ``WM_NCCALCSIZE``/``WM_NCHITTEST``
behandeln, damit Windows selbst die 8-Richtungs-Größenänderung, die
Aero-Snap-Zonen (Ränder/Ecken, Win+Pfeiltasten) und die
Fensteranimationen übernimmt. Das Fenster-Widget delegiert
``nativeEvent`` an ``handle_native_event`` (Rückgabe siehe dort).

Andere Plattformen (Linux/macOS): Qt-Fallback -- unsichtbare 6px-Streifen
am Fensterrand starten eine Größenänderung per
``windowHandle().startSystemResize()``; Snap beim Ziehen an den Rand
übernimmt dort das Fenstersystem (Drag läuft über die Topbar der Shell).

Benutzung:
    helper = FramelessHelper(win)     # Hebel bauen
    helper.set_enabled(True)          # Modus ein-/ausschalten (live)

Im Fenster-Widget:
    def nativeEvent(self, event_type, message):
        res = self._frameless_helper.handle_native_event(event_type, message)
        if isinstance(res, tuple):        # ("ht", HTxxx) = NCHITTEST-Treffer
            return True, res[1]
        if res:                           # sonstige behandelte Nachricht
            return True, 0
        return super().nativeEvent(event_type, message)
"""
import ctypes
import platform

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QWidget

IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

# Windows-Konstanten
GWL_STYLE = -16
WS_MAXIMIZEBOX = 0x00010000
WS_THICKFRAME = 0x00040000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000

WM_SIZE = 0x0005
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_GETMINMAXINFO = 0x0024
SIZE_MAXIMIZED = 2
HTCLIENT = 1
HTCAPTION = 2
HTMINBUTTON = 8
HTMAXBUTTON = 9
HTCLOSE = 20
HTHELP = 21
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17

SM_CXSIZEFRAME = 32      # Resize-Zonen-Dicke (Systemmetrik)
SM_CXPADDEDBORDER = 92   # Win10+: zusätzlicher Rand um die Resize-Zone

SC_CLOSE = 0xF060        # Systemmenü-ID "Schließen"
MF_BYCOMMAND = 0x0
MF_ENABLED = 0x0
MF_DISABLED = 0x2
MF_GRAYED = 0x1

# MSG-Struktur (winuser.h) für das Parsen des nativeEvent-Zeigers:
#   hwnd (8) | message (4, +4 Padding) | wParam (8) | lParam (8) | ...
class _MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_ulonglong),
                ("lParam", ctypes.c_longlong),
                ("time", ctypes.c_ulong),
                ("pt", ctypes.c_long * 2),
                ("lPrivate", ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    """MONITORINFO (winuser.h) für GetMonitorInfoW."""
    _fields_ = [("cbSize", ctypes.c_ulong),
                ("rcMonitor", _RECT),
                ("rcWork", _RECT),
                ("dwFlags", ctypes.c_ulong)]


def _is_zoomed(hwnd):
    """IsZoomed(): Fenster gezoomt (maximiert ODER seitlich gesnappt)?"""
    try:
        import ctypes
        return bool(ctypes.windll.user32.IsZoomed(hwnd))
    except Exception:
        return False


class _MINMAXINFO(ctypes.Structure):
    """MINMAXINFO (winuser.h) für WM_GETMINMAXINFO."""
    _fields_ = [("ptReserved", _POINT),
                ("ptMaxSize", _POINT),
                ("ptMaxPosition", _POINT),
                ("ptMinTrackSize", _POINT),
                ("ptMaxTrackSize", _POINT)]


def _defwindowproc(hwnd, msg, wparam, lparam):
    """An DefWindowProcW delegieren (64-Bit-sicher verdrahtet)."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.DefWindowProcW.restype = ctypes.c_longlong
    user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.c_ulonglong, ctypes.c_longlong]
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def _win_border_thickness():
    """Resize-Zonen-Dicke in px aus den Systemmetriken.

    Windows 10/11 legt um jedes (auch rahmenlose) Fenster zusätzlich
    SM_CXPADDEDBORDER an; ohne diesen Summanden sind Zonen zu schmal
    und beim NCCALCSIZE-Inset würde Inhalt unter den Rand rutschen.
    """
    if not IS_WINDOWS:
        return 6
    try:
        import ctypes
        user32 = ctypes.windll.user32
        frame = user32.GetSystemMetrics(SM_CXSIZEFRAME)
        try:
            frame += user32.GetSystemMetrics(SM_CXPADDEDBORDER)
        except Exception:
            pass
        return frame
    except Exception:
        return 8


class FramelessHelper(QObject):
    """Macht ein QWidget-Fenster rahmenlos UND voll bedienbar
    (Rand-Resize, Aero-Snap, Win+Pfeiltasten auf Windows)."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.win = window
        self._enabled = False
        self._edges = []            # Qt-Fallback: Resize-Streifen
        self._margins = None        # Original-contentsMargins
        self._old_style = 0
        self._style_captured = False
        self._ohne_rand = None      # Layout-Rand wegen Zoom entfernt?
                                    # (None = noch nicht angewendet)
        self.caption_probe = None   # fn(gx, gy) -> True/'caption' = freie
                                    # Topbar (Drag), 'client' = Widget darunter
        self.mac_native = False     # macOS: NSWindow-Stil aktiv?

    # ------------------------------------------------------------- Aktivierung
    def capture_style(self):
        """Original-Fensterstil SICHERN, bevor Qt den Rahmen entfernt
        (muss beim noch nativen Fenster passieren, damit das Zurück-
        schalten den echten Ursprungszustand wiederherstellt)."""
        if not IS_WINDOWS or self._style_captured:
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = int(self.win.winId())
            getter = getattr(user32, "GetWindowLongPtrW",
                             user32.GetWindowLongW)
            self._old_style = getter(hwnd, GWL_STYLE)
            self._style_captured = True
        except Exception:
            pass

    def set_enabled(self, enabled):
        """Rahmenlosen Modus ein-/ausschalten (live)."""
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if IS_WINDOWS:
            self.capture_style()
            self._apply_windows_style(enabled)
            if enabled:
                # Layout-Rand um die (unsichtbare) Resize-Zone erweitern,
                # damit Inhalte nicht unter dem Systemrand liegen -- nur
                # im Normalzustand; gezoomt (maximiert/gesnappt) wird
                # randlos angezeigt (siehe _margins_anwenden).
                self._ohne_rand = False
                self._margins = self.win.contentsMargins()
                self._margins_anwenden(_is_zoomed(int(self.win.winId())))
            elif self._margins is not None:
                self.win.setContentsMargins(self._margins)
                self._margins = None
                self._ohne_rand = False
        elif IS_MAC:
            self._apply_mac(enabled)
        else:
            self._install_qt_edges(enabled)

    # ------------------------------------------------------------- Windows
    def _apply_windows_style(self, frameless):
        """WS_THICKFRAME setzen (Resize + Snap durch Windows) und die
        Titelleiste über WM_NCCALCSIZE ausblenden."""
        if not IS_WINDOWS:
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = int(self.win.winId())
            getter = getattr(user32, "GetWindowLongPtrW",
                             user32.GetWindowLongW)
            setter = getattr(user32, "SetWindowLongPtrW",
                             user32.SetWindowLongW)
            style = getter(hwnd, GWL_STYLE)
            if frameless:
                # THICKFRAME/SYSMENU behalten (Resize + Snap + Systemmenü),
                # CAPTION raus -> keine gezeichnete Titelleiste
                style = (style | WS_THICKFRAME | WS_MAXIMIZEBOX
                         | WS_MINIMIZEBOX | WS_SYSMENU) & ~WS_CAPTION
            else:
                style = self._old_style or style
            setter(hwnd, GWL_STYLE, style)
            # Stil anwenden (Frame neu berechnen, ohne Umweg über show/hide)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                                0x0020 | 0x0002 | 0x0001 | 0x0004)
        except Exception:
            pass

    def _apply_mac(self, enabled):
        """macOS: Fenster nativ lassen, aber ohne gezeichnete Titelleiste.

        NSWindow-StyleMask Titled|Closable|Miniaturizable|Resizable +
        FullSizeContentView, Titelleiste transparent und Titel versteckt:
        Ergebnis sind die echten Ampel-Buttons, natives Rand-Resize,
        natives Vollbild (grüner Button), Mission Control und Snap.
        Ohne pyobjc fällt es auf das reine Qt-Flag zurück.
        """
        w = self.win
        flags = w.windowFlags()
        if enabled:
            flags |= Qt.FramelessWindowHint
        else:
            flags &= ~Qt.FramelessWindowHint
        if w.isVisible():
            w.setWindowFlags(flags)
            w.show()
        else:
            w.setWindowFlags(flags)
        self.mac_native = False
        if not enabled:
            return
        try:
            import objc
            from AppKit import (
                NSWindowStyleMaskTitled, NSWindowStyleMaskClosable,
                NSWindowStyleMaskMiniaturizable, NSWindowStyleMaskResizable,
                NSWindowStyleMaskFullSizeContentView)
            # c_void_p muss aus ctypes stammen; ohne Präfix war der native
            # macOS-Fensterpfad bisher immer per NameError fehlgeschlagen.
            view = objc.objc_object(c_void_p=ctypes.c_void_p(int(w.winId())))
            nswin = view.window()
            mask = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
                    | NSWindowStyleMaskMiniaturizable
                    | NSWindowStyleMaskResizable
                    | NSWindowStyleMaskFullSizeContentView)
            nswin.setStyleMask_(mask)
            nswin.setTitlebarAppearsTransparent_(True)
            try:
                from AppKit import NSWindowTitleHidden
                nswin.setTitleVisibility_(NSWindowTitleHidden)
            except Exception:
                nswin.setTitleVisibility_(1)    # NSWindowTitleHidden
            nswin.setMovableByWindowBackground_(False)
            self.mac_native = True
        except Exception:
            self.mac_native = False

    # ------------------------------------------------- Zoom (Maximiert/Snap)
    @staticmethod
    def _monitor_arbeitsflaeche(hwnd):
        """(Arbeitsfläche, Monitor) als (l, t, r, b)-Tupel für das Fenster
        hwnd -- oder None. Getrennte Methode, damit Tests die Monitor-
        Abfrage stubben können (offscreen: kein echter Monitor)."""
        if not IS_WINDOWS:
            return None
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p,
                                                 ctypes.c_ulong]
            user32.GetMonitorInfoW.restype = ctypes.c_int
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p,
                                               ctypes.POINTER(_MONITORINFO)]
            hmon = user32.MonitorFromWindow(hwnd, 2)  # DEFAULTTONEAREST
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(mi)
            if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return None
            wa, mon = mi.rcWork, mi.rcMonitor
            return ((wa.left, wa.top, wa.right, wa.bottom),
                    (mon.left, mon.top, mon.right, mon.bottom))
        except Exception:
            return None

    def _zoom_ueberhang(self, rect=None):
        """Tatsächlicher Überhang eines Fensterrechtecks über die
        Arbeitsfläche seines Monitors, pro Seite:
        (links, oben, rechts, unten) in px.

        rect: optionales (l, t, r, b) in Screen-px (z. B. das VON
        WM_NCCALCSIZE vorgeschlagene Fensterrechteck -- GetWindowRect
        liefert während des Übergangs noch die ALTE Position!); ohne
        wird das aktuelle Fensterrechteck verwendet.

        Maximierte THICKFRAME-Fenster ragen um die Rahmen-Dicke über den
        Monitorrand hinaus; seitlich gesnapte Fenster (Win+Pfeiltaste)
        liegen dagegen EXAKT in ihrer Hälfte. Deshalb dynamisch messen
        statt mit einer festen Rahmen-Dicke zu rechnen (die je nach
        DPI/Monitor danebenliegt -> durchsichtige Ränder).
        """
        if not IS_WINDOWS:
            return (0, 0, 0, 0)
        try:
            import ctypes
            user32 = ctypes.windll.user32
            # Signatur deklarieren: HMONITOR ist ein 64-Bit-Handle --
            # ohne restype/argtypes trunciert ctypes auf 32 Bit und
            # GetMonitorInfoW schlaegt fehl.
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p,
                                                 ctypes.c_ulong]
            user32.MonitorFromRect.restype = ctypes.c_void_p
            user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT),
                                               ctypes.c_ulong]
            user32.GetMonitorInfoW.restype = ctypes.c_int
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p,
                                               ctypes.POINTER(_MONITORINFO)]
            user32.GetWindowRect.restype = ctypes.c_int
            user32.GetWindowRect.argtypes = [ctypes.c_void_p,
                                             ctypes.POINTER(_RECT)]
            hwnd = int(self.win.winId())
            if rect is not None:
                l, t, r, b = (int(v) for v in rect)
                hmon = user32.MonitorFromRect(
                    ctypes.byref(_RECT(l, t, r, b)), 2)
            else:
                wr = _RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(wr)):
                    return (0, 0, 0, 0)
                l, t, r, b = wr.left, wr.top, wr.right, wr.bottom
                hmon = user32.MonitorFromWindow(hwnd, 2)  # DEFAULTTONEAREST
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(mi)
            if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return (0, 0, 0, 0)
            return (max(0, mi.rcWork.left - l),
                    max(0, mi.rcWork.top - t),
                    max(0, r - mi.rcWork.right),
                    max(0, b - mi.rcWork.bottom))
        except Exception:
            return (0, 0, 0, 0)

    def _margins_anwenden(self, gezoomt):
        """Layout-Rand je nach Zoom-Zustand: im Normalzustand um die
        unsichtbare Resize-Zone erweitern (Inhalte nicht unter dem
        Systemrand), gezoomt (maximiert/gesnappt) komplett entfernen,
        damit der Inhalt randlos bis zum Bildschirm- bzw. Snap-Rand
        reicht und kein dunkler Rest-Rahmen übrig bleibt."""
        if not IS_WINDOWS or self._margins is None:
            return
        gezoomt = bool(gezoomt)
        if gezoomt == self._ohne_rand:
            return                      # Zustand unverändert -> kein Relayout
        self._ohne_rand = gezoomt
        if gezoomt:
            self.win.setContentsMargins(0, 0, 0, 0)
        else:
            d = _win_border_thickness()
            self.win.setContentsMargins(
                self._margins.left() + d, self._margins.top() + d,
                self._margins.right() + d, self._margins.bottom() + d)

    def handle_native_event(self, event_type, message):
        """Von QWidget.nativeEvent aus aufrufen (nur Windows sinnvoll).

        Rückgabe:
        - ("ht", code): WM_NCHITTEST getroffen -> (True, code) zurückgeben
        - True:         Nachricht behandelt -> (True, 0) zurückgeben
        - False:        nicht behandelt -> Basisklasse
        """
        if not (self._enabled and IS_WINDOWS):
            return False
        try:
            import ctypes
            msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
        except Exception:
            return False
        if msg.message == WM_GETMINMAXINFO:
            # 1) Defaults für den Monitor DES FENSTERS holen (die System-
            #    Vorbelegung kennt nur den Primärmonitor), 2) Mindestgröße
            #    nativ erzwingen, 3) Maximize-Bounds auf die ARBEITSFLÄCHE
            #    des Monitors klemmen. Ohne Schritt 3 ragt ein maximiertes
            #    THICKFRAME-Fenster um die Rahmen-Dicke über die Arbeits-
            #    fläche hinaus: das Fensterrechteck überdeckt die Taskleiste
            #    (Shell-Fullscreen-Erkennung blendet sie weg) und der
            #    Client-Inset kann unten einen ungemalten (weißen) Streifen
            #    hinterlassen. Mit exakten Bounds bleibt kein Überhang.
            try:
                import ctypes
                mmi = ctypes.cast(msg.lParam,
                                  ctypes.POINTER(_MINMAXINFO)).contents
                hwnd = int(self.win.winId()) or 0
                if hwnd:
                    _defwindowproc(hwnd, WM_GETMINMAXINFO, 0, msg.lParam)
                mmi.ptMinTrackSize.x = max(mmi.ptMinTrackSize.x,
                                           self.win.minimumWidth() or 0)
                mmi.ptMinTrackSize.y = max(mmi.ptMinTrackSize.y,
                                           self.win.minimumHeight() or 0)
                if hwnd:
                    arbeit = self._monitor_arbeitsflaeche(hwnd)
                    if arbeit is not None:
                        wa, mon = arbeit
                        # ptMaxPosition ist relativ zum Monitor-Ursprung
                        mmi.ptMaxPosition.x = wa[0] - mon[0]
                        mmi.ptMaxPosition.y = wa[1] - mon[1]
                        mmi.ptMaxSize.x = wa[2] - wa[0]
                        mmi.ptMaxSize.y = wa[3] - wa[1]
                return True
            except Exception:
                return False
        if msg.message == WM_SIZE:
            # Zoom-Übergang (maximiert <-> wiederhergestellt): Layout-
            # Rand umschalten, damit gezoomt kein Rest-Rahmen übrig bleibt.
            try:
                self._margins_anwenden(msg.wParam == SIZE_MAXIMIZED)
            except Exception:
                pass
            return False                 # Qt soll WM_SIZE normal behandeln
        if msg.message == WM_NCCALCSIZE:
            # Rahmen komplett unterdrücken (Rahmenrechteck = Client-
            # bereich). WICHTIG (Snap-fest): Nicht prüfen, ob das Fenster
            # 'maximiert' ist, sondern ob es GEZOOMT ist (IsZoomed) --
            # auch seitlich gesnapte Fenster (Win+Links/Rechts) sind
            # gezoomt! Gezoomt nur um den TATSÄCHLICHEN Überhang über
            # die Arbeitsfläche einziehen: Maximierte THICKFRAME-Fenster
            # ragen um die Rahmen-Dicke über den Monitorrand hinaus
            # (Einzug nötig, sonst liegt Inhalt im Off-Screen-Bereich),
            # gesnapte Fenster liegen dagegen exakt in ihrer Hälfte
            # (KEIN Einzug -- ein fester Einzug hinterlässt hier einen
            # unpaintierten Rand, durch den man hindurchsieht). Feste
            # Werte sind DPI-/Monitor-abhängig falsch -> _zoom_ueberhang.
            if _is_zoomed(int(self.win.winId())):
                try:
                    import ctypes
                    rect = ctypes.cast(msg.lParam,
                                       ctypes.POINTER(ctypes.c_int * 4))
                    r = rect.contents
                    # Überhang aus dem VORGESCHLAGENEN Rechteck bestimmen
                    # (rgrc[0] = neues Fensterrechteck in Screen-px;
                    # GetWindowRect wäre hier noch die alte Position).
                    l, t, ri, b = self._zoom_ueberhang(
                        (r[0], r[1], r[2], r[3]))
                    r[0] += l      # links
                    r[1] += t      # oben
                    r[2] -= ri     # rechts
                    r[3] -= b      # unten
                except Exception:
                    pass
            return True
        if msg.message == WM_NCHITTEST:
            lp = msg.lParam & 0xFFFFFFFF
            # lParam: LOWORD=x (signed), HIWORD=y (signed) in Screen-px
            x = ctypes.c_short(lp & 0xFFFF).value
            y = ctypes.c_short((lp >> 16) & 0xFFFF).value
            # 1) NATIVE Fenstertasten (vom System gezeichnete Buttons
            #    Minimieren/Maximieren/Schliessen oben rechts -- auch
            #    rahmenlos sichtbar, weil WS_SYSMENU gesetzt bleibt)
            #    ZUERST durch DefWindowProc testen. Ohne dieses
            #    Delegieren liefert unser Handler darunter HTCLIENT/
            #    HTTOPRIGHT -> die System-Buttons erscheinen aktiv,
            #    jeder Klick landet aber im Clientbereich (tote
            #    Buttons). DefWindowProc antwortet nur dort mit
            #    HTMIN/HTMAX/HTCLOSE, wo wirklich ein System-Button
            #    sitzt; ueberall sonst HTCLIENT (unsere Logik folgt).
            try:
                ht = _defwindowproc(int(self.win.winId()),
                                    WM_NCHITTEST, 0, msg.lParam)
                if ht in (HTMINBUTTON, HTMAXBUTTON, HTCLOSE, HTHELP):
                    return ("ht", ht)
            except Exception:
                pass
            d = _win_border_thickness() * 2
            geo = self.win.frameGeometry()
            maximized = bool(self.win.windowState() & Qt.WindowMaximized)
            if not maximized:
                top = y - geo.top() <= d
                bottom = geo.bottom() - y <= d
                left = x - geo.left() <= d
                right = geo.right() - x <= d
                if top and left:
                    return ("ht", HTTOPLEFT)
                if top and right:
                    return ("ht", HTTOPRIGHT)
                if bottom and left:
                    return ("ht", HTBOTTOMLEFT)
                if bottom and right:
                    return ("ht", HTBOTTOMRIGHT)
                if left:
                    return ("ht", HTLEFT)
                if right:
                    return ("ht", HTRIGHT)
                if top:
                    return ("ht", HTTOP)
            # Topbar-Probe: interaktive Widgets (Fenster-Buttons, Suche,
            # Firmen-Auswahl, Benutzer-Chip) melden 'client' -> Klick
            # gehört dem Widget. WICHTIG: Vor den Kanten-/Eck-Zonen
            # auswerten, sonst fängt die Resize-Zone oben rechts jeden
            # Klick auf den Schließen-Button als Größenänderung ab.
            # Freie Topbar-Fläche -> HTCAPTION: Windows übernimmt den
            # Drag MIT echtem Aero-Snap (Ränder, Ecken, Win+Pfeile).
            probe = self.caption_probe
            hit = None
            if probe is not None:
                try:
                    hit = probe(x, y)
                except Exception:
                    hit = None
            if hit == "client":
                return False       # Widget gewinnt gegen Eck-Zone
            if hit is True or hit == "caption":
                return ("ht", HTCAPTION)
            return False       # Rest = Client (Buttons/Klicks der Shell)
        return False

    @staticmethod
    def close_button_freigeben(widget):
        """Windows: Den Menüpunkt "Schließen" (SC_CLOSE) im Systemmenü
        wieder aktivieren.

        Hintergrund: Qt-Flag-Rundreisen (z. B. FramelessWindowHint an/
        aus beim Shell-Wechsel) lassen Windows den Zustand des SC_CLOSE-
        Menüeintrags als "deaktiviert" zurück -- die vom System
        gezeichneten Titelleisten-Buttons (insbesondere die Schließen-
        Fläche) reagieren dann nicht mehr auf Klicks, obwohl der
        Fensterrahmen selbst wieder da ist. DefWindowProc färbt die
        Buttons anhand genau dieses Menüzustands ein.
        """
        if not IS_WINDOWS:
            return
        try:
            import ctypes
            hwnd = int(widget.winId()) or 0
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            user32.GetSystemMenu.restype = ctypes.c_void_p
            user32.GetSystemMenu.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.EnableMenuItem.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                              ctypes.c_uint]
            hmenu = user32.GetSystemMenu(ctypes.c_void_p(hwnd), 0)
            if hmenu:
                user32.EnableMenuItem(ctypes.c_void_p(hmenu), SC_CLOSE,
                                      MF_BYCOMMAND | MF_ENABLED)
        except Exception:
            pass

    def start_native_drag(self):
        """Drag über das Fenstersystem starten (von der Shell bei
        Mausdruck auf freie Topbar-Fläche aufzurufen).

        Rückgabe True = System übernimmt (Aufrufer nichts mehr tun):
        - macOS (nativer Rahmenlos-Modus): startSystemMove -> NSWindow-
          Drag, dadurch natives Dock-Tiling + Fenster-Snap.
        - Linux/X11: startSystemMove (WM regelt Snap).
        Rückgabe False = Aufrufer nutzt den Qt-Fallback. Windows:
        WM_NCHITTEST/HTCAPTION regelt Drag + Aero-Snap vorher; ein
        startSystemMove würde den Snap brechen.
        """
        if IS_WINDOWS:
            return False
        handle = self.win.windowHandle()
        if handle is None:
            return False
        return bool(handle.startSystemMove())

    # ------------------------------------------------------------- Qt-Fallback
    def _install_qt_edges(self, enabled):
        """Unsichtbare Rand-Streifen für Größenänderung (non-Windows)."""
        if enabled and not self._edges:
            if self.win.windowHandle() is None:
                return
            for side, cur in (("l", Qt.SizeHorCursor),
                              ("r", Qt.SizeHorCursor),
                              ("t", Qt.SizeVerCursor),
                              ("b", Qt.SizeVerCursor),
                              ("tl", Qt.SizeFDiagCursor),
                              ("tr", Qt.SizeBDiagCursor),
                              ("bl", Qt.SizeBDiagCursor),
                              ("br", Qt.SizeFDiagCursor)):
                edge = _ResizeGrip(self.win, side, cur, self._start_resize)
                edge.show()
                self._edges.append(edge)
            self.win.installEventFilter(self)
        elif not enabled and self._edges:
            for e in self._edges:
                e.deleteLater()
            self._edges = []
            self.win.removeEventFilter(self)

    def _start_resize(self, side, global_pos):
        handle = self.win.windowHandle()
        if handle is None:
            return False
        edges = Qt.Edges()
        if side in ("t", "tl", "tr"):
            edges |= Qt.TopEdge
        if side in ("b", "bl", "br"):
            edges |= Qt.BottomEdge
        if side in ("l", "tl", "bl"):
            edges |= Qt.LeftEdge
        if side in ("r", "tr", "br"):
            edges |= Qt.RightEdge
        return handle.startSystemResize(edges)

    def eventFilter(self, obj, event):
        """Qt-Fallback: Resize-Streifen an die Fenstergröße anpassen."""
        from PySide6.QtCore import QEvent
        if obj is self.win and event.type() == QEvent.Resize:
            w, h = self.win.width(), self.win.height()
            d = 6
            for e in self._edges:
                e.reposition(w, h, d)
        return False


class _ResizeGrip(QWidget):
    """Unsichtbarer Streifen am Fensterrand (Qt-Fallback)."""

    def __init__(self, parent, side, cursor, starter):
        super().__init__(parent)
        self.side = side
        self.starter = starter
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.starter(self.side, event.globalPosition().toPoint()):
                event.accept()
                return
        super().mousePressEvent(event)

    def reposition(self, w, h, d):
        s = self.side
        if s == "l":
            self.setGeometry(0, d, d, h - 2 * d)
        elif s == "r":
            self.setGeometry(w - d, d, d, h - 2 * d)
        elif s == "t":
            self.setGeometry(d, 0, w - 2 * d, d)
        elif s == "b":
            self.setGeometry(d, h - d, w - 2 * d, d)
        elif s == "tl":
            self.setGeometry(0, 0, d, d)
        elif s == "tr":
            self.setGeometry(w - d, 0, d, d)
        elif s == "bl":
            self.setGeometry(0, h - d, d, d)
        elif s == "br":
            self.setGeometry(w - d, h - d, d, d)
