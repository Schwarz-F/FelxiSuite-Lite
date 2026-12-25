"""Per-window branding without changing shared Win32 classes or Qt HWNDs."""
import logging
import sys
from functools import lru_cache
from pathlib import Path


_PROJEKT = Path(__file__).resolve().parents[1]
SORTWARE_ICO = _PROJEKT / "assets" / "icon.ico"
DESIGNER_ICO = _PROJEKT / "integrations" / "reportlab_designer" / "vendor" / "desktop" / "app.ico"
DESIGNER_APP_ID = "Sortware.DocumentEditor"
_LOG = logging.getLogger(__name__)


def designer_window_icon():
    """The same application artwork as the standalone ReportLab Designer."""
    from PySide6.QtGui import QIcon
    if sys.platform == "win32" and DESIGNER_ICO.is_file():
        icon = QIcon(str(DESIGNER_ICO))
        if not icon.isNull():
            return icon
    from integrations.reportlab_designer.vendor.desktop.icons import anwendungs_icon
    return anwendungs_icon()


def set_designer_window_icon(window, *, native=False, before_show=False):
    """Style the Qt window now; install taskbar metadata only on an existing HWND."""
    window.setWindowIcon(designer_window_icon())
    if native:
        return _set_native_icon(window, DESIGNER_ICO, designer=True, before_show=before_show)
    return False



def follow_designer_native_window(window):
    """Rebind after WebEngine/Qt replaces the top-level HWND."""
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtGui import QGuiApplication
    if (sys.platform != "win32" or QGuiApplication.platformName() != "windows"
            or getattr(window, "_reportlab_taskbar_watcher", None) is not None):
        return

    class NativeWindowWatcher(QObject):
        def eventFilter(self, obj, event):
            if event.type() in (QEvent.WinIdChange, QEvent.Show):
                self.update.start()
            return False

    watcher = NativeWindowWatcher(window)
    watcher.update = QTimer(watcher)
    watcher.update.setSingleShot(True)
    watcher.update.timeout.connect(
        lambda: _set_native_icon(window, DESIGNER_ICO, designer=True)
        if window.isVisible() and window.windowHandle() is not None else None)
    window._reportlab_taskbar_watcher = watcher
    window.installEventFilter(watcher)


def set_taskbar_icon(window, designer=False):
    """Compatibility entry point; no Win32 class-wide side effects."""
    if designer:
        return set_designer_window_icon(window, native=True)
    if sys.platform == "win32":
        from PySide6.QtGui import QIcon
        window.setWindowIcon(QIcon(str(SORTWARE_ICO)))
        return _set_native_icon(window, SORTWARE_ICO)
    return False


def _set_native_icon(window, path, *, designer=False, before_show=False):
    from PySide6.QtGui import QGuiApplication
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows" or not path.is_file():
        return False
    # Calling QWidget.winId() too early forces native window creation. At this
    # point the host already exists; use its current native QWindow unchanged.
    if before_show and window.isWindow() and window.windowHandle() is None:
        # Only for a finished top-level editor, before Explorer sees it.
        window.winId()
    qwindow = window.windowHandle()
    if qwindow is None or not window.isWindow():
        return False
    hwnd = int(qwindow.winId())
    if not hwnd:
        return False
    applied = _wm_seticon(hwnd, path)
    if designer:
        _install_designer_taskbar_properties(qwindow, hwnd, path)
        _register_owned_designer_taskbar(window, hwnd)
    return applied


@lru_cache(maxsize=None)
def _load_native_icon(filename, breite, hoehe):
    # Windows may retain HICONs for live HWNDs; keep this small set until exit.
    import ctypes
    user32 = ctypes.WinDLL("user32")
    laden = user32.LoadImageW
    laden.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                      ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    laden.restype = ctypes.c_void_p
    return laden(None, filename, 1, breite, hoehe, 0x0010)  # IMAGE_ICON, LR_LOADFROMFILE


def _wm_seticon(hwnd, path):
    import ctypes
    user32 = ctypes.WinDLL("user32")
    dpi = getattr(user32, "GetDpiForWindow", None)
    metrisch = getattr(user32, "GetSystemMetricsForDpi", None)
    if dpi is not None and metrisch is not None:
        dpi.argtypes = [ctypes.c_void_p]
        dpi.restype = ctypes.c_uint
        metrisch.argtypes = [ctypes.c_int, ctypes.c_uint]
        metrisch.restype = ctypes.c_int
        aufloesung = dpi(hwnd) or 96
        def masse(n):
            return metrisch(n, aufloesung)
    else:
        def masse(n):
            return user32.GetSystemMetrics(n)
    senden = user32.SendMessageW
    senden.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    senden.restype = ctypes.c_ssize_t
    gesetzt = False
    for art, w, h in ((0, 49, 50), (1, 11, 12)):  # ICON_SMALL/ICON_BIG, SM_CX/CY(SM)ICON
        win_icon = _load_native_icon(str(path), masse(w), masse(h))
        if win_icon:
            senden(hwnd, 0x0080, art, win_icon)  # WM_SETICON
            gesetzt = True
    return gesetzt


def _designer_shell_properties(hwnd, path, *, clear=False):
    """Use the Windows property store directly, including in builds without pywin32."""
    import ctypes as c
    from ctypes import wintypes as w
    from uuid import UUID

    class PropertyKey(c.Structure):
        _fields_ = [("fmtid", c.c_ubyte * 16), ("pid", w.DWORD)]

    # Native PROPVARIANT union also contains count + pointer (alignment/size
    # differ on x64 and x86). Keep the complete layout even for VT_LPWSTR.
    class Counted(c.Structure):
        _fields_ = [("count", w.ULONG), ("data", c.c_void_p)]

    class Value(c.Union):
        _fields_ = [("text", w.LPWSTR), ("counted", Counted), ("wide", c.c_int64)]

    class PropVariant(c.Structure):
        _fields_ = [("vt", w.USHORT), ("reserved", w.USHORT * 3), ("value", Value)]

    byte_guid = c.c_ubyte * 16
    iid = byte_guid.from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
    fmtid = byte_guid.from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)
    get_store = c.WinDLL("shell32").SHGetPropertyStoreForWindow
    get_store.argtypes = [w.HWND, c.POINTER(byte_guid), c.POINTER(c.c_void_p)]
    get_store.restype = c.HRESULT

    def checked(hr):
        if hr < 0:
            raise OSError(f"HRESULT 0x{hr & 0xFFFFFFFF:08X}")

    store = c.c_void_p()
    checked(get_store(hwnd, c.byref(iid), c.byref(store)))
    vtable = c.cast(store, c.POINTER(c.POINTER(c.c_void_p))).contents
    release = c.WINFUNCTYPE(w.ULONG, c.c_void_p)(vtable[2])
    try:
        set_value = c.WINFUNCTYPE(c.HRESULT, c.c_void_p, c.POINTER(PropertyKey),
                                  c.POINTER(PropVariant))(vtable[6])
        # Setting the ID notifies Explorer. Publish the icon first. The
        # window store applies SetValue immediately; Commit has no effect.
        for pid, text in ((3, str(path) + ",0"), (5, DESIGNER_APP_ID)):
            key = PropertyKey(fmtid, pid)
            prop = PropVariant()
            if not clear:
                prop.vt = 31  # VT_LPWSTR (not VT_BSTR)
                prop.value.text = text
            try:
                checked(set_value(store, c.byref(key), c.byref(prop)))
            except OSError:
                if pid == 5:
                    raise
                _LOG.debug("ReportLab-Taskleistensymbol konnte nicht gesetzt werden.",
                           exc_info=True)
    finally:
        release(store)


def _install_designer_taskbar_properties(qwindow, hwnd, path):
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QPlatformSurfaceEvent

    existing = getattr(qwindow, "_reportlab_taskbar_lifetime", None)
    # Explorer may rebuild its taskbar entry during Qt's show/polish or
    # maximize transition. Write again on the final HWND, even if it is the
    # same integer we saw while configuring the window.
    try:
        _designer_shell_properties(hwnd, path)
    except OSError:
        _LOG.warning("Separate Windows-Taskleistengruppe für Dokumenteditor nicht gesetzt.",
                     exc_info=True)
        return False

    class SurfaceLifetime(QObject):
        def eventFilter(self, obj, event):
            if (self.hwnd and event.type() == QEvent.PlatformSurface
                    and event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed):
                try:
                    _designer_shell_properties(self.hwnd, path, clear=True)
                except OSError:
                    _LOG.debug("Dokumenteditor-Fensterdaten nicht mehr verfügbar.",
                               exc_info=True)
                self.hwnd = None
            return False

    if existing is None:
        existing = SurfaceLifetime(qwindow)
        qwindow._reportlab_taskbar_lifetime = existing
        qwindow.installEventFilter(existing)
    existing.hwnd = hwnd
    return True


def _taskbar_liste():
    import pythoncom
    from win32com.shell import shell
    taskbar = pythoncom.CoCreateInstance(shell.CLSID_TaskbarList, None,
                                        pythoncom.CLSCTX_INPROC_SERVER, shell.IID_ITaskbarList)
    taskbar.HrInit()
    return taskbar


def _hat_owner(hwnd):
    import ctypes
    user32 = ctypes.WinDLL("user32")
    owner = user32.GetWindow
    owner.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    owner.restype = ctypes.c_void_p
    return bool(owner(hwnd, 4))  # GW_OWNER


def _register_owned_designer_taskbar(window, hwnd):
    """Owned modal contracts are not given a button by default by Explorer."""
    if not window.isVisible() or window.property("reportlabTaskbarHwnd") == hwnd or not _hat_owner(hwnd):
        return False
    try:
        # Windows can add this already-shown HWND without toggling its Qt
        # flags, owner, modality, window procedure or position.
        taskbar = _taskbar_liste()
        taskbar.AddTab(hwnd)
    except Exception:
        return False

    import weakref
    referenz = weakref.ref(window)
    window.setProperty("reportlabTaskbarHwnd", hwnd)
    aktiv = True

    def entfernen(*_):
        nonlocal aktiv
        if not aktiv:
            return
        aktiv = False
        try:
            taskbar.DeleteTab(hwnd)
        except Exception:
            pass
        from shiboken6 import isValid
        dialog = referenz()
        if dialog is not None and isValid(dialog) and dialog.property("reportlabTaskbarHwnd") == hwnd:
            dialog.setProperty("reportlabTaskbarHwnd", None)

    fertig = getattr(window, "finished", None)
    if fertig is not None:
        fertig.connect(entfernen)
    window.destroyed.connect(entfernen)
    return True

