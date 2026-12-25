"""Linien-Icons der Desktop-Shell.

Einheitliches Set wie in der Designrichtlinie: 24×24-ViewBox,
``stroke-width="2"``, runde Enden, kein Fill. Die Pfaddaten des gemeinsamen nativen Icon-Satzes sind direkt eingebettet.

Farben: inaktiv ``#8a8a8a``, hell ``#ae95b7``, auf Akzent ``#ffffff``.
Keine Emoji, keine PNG, keine Icon-Fonts.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import ACCENT_LIGHT, DIM

# Projektwurzel (…/Reportlab Document Designer) und das vom Nutzer
# abgelegte Anwendungsicon.
PROJEKT = Path(__file__).resolve().parents[1]
ANWENDUNGSDATEI = PROJEKT / "R.png"
# Mehrgrößen-ICO aus derselben Datei – ausschließlich für Win32-Aufrufe
# (Qt lädt lieber die PNG-Datei, Windows' Fensterklasse will ein ICO).
SYMBOLDATEI = Path(__file__).with_name("app.ico")

# Pfaddaten (Inhalt des 24er-Rasters) je Schlüssel
ICONS: dict = {
    "logo": '<path d="M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/>'
            '<path d="M14 3v5h5"/><path d="M8.5 13h7M8.5 16.5h5"/>',
    "new": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h4"/>'
           '<path d="M12 11.5v5M9.5 14h5"/>',
    "open": '<path d="M3 8a1 1 0 0 1 1-1h5l2 2h8a1 1 0 0 1 1 1v1"/>'
            '<path d="M3.2 9.2h17.1l-1.9 7a1 1 0 0 1-1 .8H5.6a1 1 0 0 1-1-.8z"/>',
    "save": '<path d="M4.5 4h11L20 8.5V19a1 1 0 0 1-1 1H5.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z"/>'
            '<path d="M8 4v5h7V4"/><path d="M8 14h8v6H8z"/>',
    "folder": '<path d="M3 7a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
    "pdf": '<path d="M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/>'
           '<path d="M14 3v5h5"/><path d="M8.5 14h2a1.5 1.5 0 0 0 0-3h-2v6"/>'
           '<path d="M13.5 17v-6h1.5a3 3 0 0 1 0 6z"/>',
    "code": '<path d="M8.5 8L4.5 12l4 4M15.5 8l4 4-4 4M13.5 5l-3 14"/>',
    "book": '<path d="M4 5a1 1 0 0 1 1-1h5a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H5a1 1 0 0 1-1-1z"/>'
            '<path d="M20 5a1 1 0 0 0-1-1h-5a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h5a1 1 0 0 0 1-1z"/>',
    "trash": '<path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/>'
            '<path d="M5 15H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v1"/>',
    "undo": '<path d="M4 9h10a5 5 0 0 1 0 10h-4"/><path d="M7.5 5.5L4 9l3.5 3.5"/>',
    "redo": '<path d="M20 9H10a5 5 0 0 0 0 10h4"/><path d="M16.5 5.5L20 9l-3.5 3.5"/>',
    "check": '<path d="M4 12.5l5 5L20 6.5"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "zoomin": '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L20 20M11 8.5v5M8.5 11h5"/>',
    "zoomout": '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L20 20M8.5 11h5"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/>'
           '<circle cx="12" cy="12" r="2.7"/>',
    "warn": '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.2v.3"/>',
    "layers": '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13.5l9 5 9-5"/>',
    # nachträglich gezeichnet, gleicher Stil
    "refresh": '<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4.5V9h-4.5"/>',
    "globe": '<circle cx="12" cy="12" r="8.5"/><path d="M3.6 9.5h16.8M3.6 14.5h16.8"/>'
             '<path d="M12 3.5c2.4 2.4 3.6 5.3 3.6 8.5S14.4 18.1 12 20.5c-2.4-2.4-3.6-5.3-3.6-8.5S9.6 5.9 12 3.5z"/>',
    "fullscreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "tools": '<path d="M9 7l-4 5 4 5M15 7l4 5-4 5"/><path d="M13 5l-2 14"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.3"/>',
}


def svg_icon(key: str, color: str = DIM, size: int = 16) -> QIcon:
    """Linien-Icon als ``QIcon`` – 2× gerendert, damit HiDPI scharf bleibt.

    ``key`` muss in ``ICONS`` stehen, sonst liefert die Funktion ein leeres
    Icon (die Menüerstellung bricht sonst hart ab).
    """
    path = ICONS.get(key, "")
    if not path:
        # Unbekannter Schlüssel: leeres Icon liefern statt einer leeren Fläche,
        # die als „gesetzt“ durchgeht.
        return QIcon()
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'width="24" height="24" fill="none" stroke="' + color + '" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        + path + "</svg>"
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        return QIcon()
    px = max(8, int(size)) * 2
    pix = QPixmap(px, px)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)


def aktives_icon(key: str, size: int = 16) -> QIcon:
    """Helles Icon (Akzent hell) für aktive/hervorgehobene Zustände."""
    return svg_icon(key, ACCENT_LIGHT, size)


def anwendungs_icon(max_kante: int = 256) -> QIcon:
    """Anwendungsicon: ``R.png`` aus dem Projektverzeichnis.

    Fällt auf das Linien-Logo zurück, falls die Datei fehlt – ein leeres
    Icon würde in Taskleiste und Alt-Tab leer erscheinen. Die Datei ist
    groß (2048 px), deshalb wird sie nur für die Anzeige herunterskaliert.
    """
    if ANWENDUNGSDATEI.is_file():
        pix = QPixmap(str(ANWENDUNGSDATEI))
        if not pix.isNull():
            if max(pix.width(), pix.height()) > max_kante:
                pix = pix.scaled(max_kante, max_kante,
                                 Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            if not pix.isNull():
                return QIcon(pix)
    return svg_icon("logo", ACCENT_LIGHT, 24)


# ------------------------------------------------------------ Win32 (nur Windows)
# Konstanten aus ``winuser.h``.
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_WM_SETICON = 0x0080            # wParam: 0 = ICON_SMALL, 1 = ICON_BIG
_GCLP_HICON = -14               # Symbol der Fensterklasse (groß)
_GCLP_HICONSM = -34             # Symbol der Fensterklasse (klein)

# Icon-Handle bleibt über die Lebensdauer des Prozesses erhalten: die
# Fensterklasse hält einen Verweis darauf, ein DestroyIcon() wäre ein
# Use-After-Free, wenn das Fenster noch existiert.
_symbol_handle: int = 0


def klassensymbol_setzen(hwnd: int) -> bool:
    """Anwendungsicon in die Win32-Fensterklasse eintragen.

    Qt beantwortet ``WM_GETICON`` zuverlässig (Titelleiste und Alt-Tab
    zeigen damit ``R.png``), hinterlegt das Icon aber **nicht** in der
    Fensterklasse. Genau dorthin greift die Windows-11-Taskleiste; fehlt
    es dort, greift Explorer auf das Symbol der Prozessdatei zurück – bei
    ``python -m desktop`` also auf das Python-Logo. Deshalb tragen wir
    ``desktop/app.ico`` zusätzlich über ``SetClassLongPtrW`` nach, bevor
    das Fenster zum ersten Mal gezeigt wird.

    Funktioniert nur unter Windows und nur, wenn die ICO-Datei existiert;
    alles andere wird still übersprungen (Tests laufen auch ohne).
    Rückgabe: True, wenn das Symbol gesetzt werden konnte.
    """
    global _symbol_handle
    if sys.platform != "win32" or not hwnd or not SYMBOLDATEI.is_file():
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.LoadImageW.restype = ctypes.c_void_p
    handle = user32.LoadImageW(
        None, str(SYMBOLDATEI), _IMAGE_ICON, 0, 0,
        _LR_LOADFROMFILE | _LR_DEFAULTSIZE)
    if not handle:
        return False
    _symbol_handle = int(handle)

    # argtypes sind Pflicht: ohne sie würde ctypes die 64-Bit-Handles auf
    # 32 Bit abschneiden – und das Fenster bekäme ein kaputtes Symbol.
    setze = getattr(user32, "SetClassLongPtrW", None)
    if setze is None:                      # 32-Bit-Windows
        setze = user32.SetClassLongW
        setze.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ulong]
        setze.restype = ctypes.c_ulong
    else:
        setze.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        setze.restype = ctypes.c_size_t
    setze(hwnd, _GCLP_HICON, handle)
    setze(hwnd, _GCLP_HICONSM, handle)

    # Zusätzlich per WM_SETICON: Deckung für Pfade, die nicht über die
    # Klasse gehen (Alt-Tab, Vorschaubild).
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_size_t]
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW(hwnd, _WM_SETICON, 1, handle)
    user32.SendMessageW(hwnd, _WM_SETICON, 0, handle)

    # Erfolg über die Rücklesung bestimmen: SetClassLongPtrW liefert 0, wenn
    # vorher kein Symbol stand – der Rückgabewert ist also kein Fehlschlag.
    lese = getattr(user32, "GetClassLongPtrW", None)
    if lese is None:
        lese = user32.GetClassLongW
    lese.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lese.restype = ctypes.c_size_t
    return bool(lese(hwnd, _GCLP_HICON) or lese(hwnd, _GCLP_HICONSM))


# ------------------------------------------------------------ WM_GETICON selbst beantworten
_WM_GETICON = 0x007F                # wParam: 0 = ICON_SMALL, 1 = ICON_BIG, 2 = ICON_SMALL2
_GWL_WNDPROC = -4                   # Fensterprozedur des Fensters

# Zustand der Umhängung (nur Windows gefüllt).
_wndproc_typ = None                 # ctypes-WINFUNCTYPE-Typ
_vorherige: dict = {}               # hwnd -> vorherige Fensterprozedur
_prozeduren: list = []              # Referenzen halten: sonst sammelt gc die Callbacks
_kleine_symbol: int = 0
_grosse_symbol: int = 0
_call = None                        # CallWindowProcW
_def = None                         # DefWindowProcW


def _symbol_prozedur(hwnd, msg, wparam, lparam):
    """Fängt ``WM_GETICON`` ab, alles andere geht unverändert an Qt."""
    try:
        if msg == _WM_GETICON:
            groesse = _grosse_symbol if int(wparam) == 1 else _kleine_symbol
            if groesse:
                return groesse
        vorher = _vorherige.get(int(hwnd or 0))
        if vorher:
            return _call(vorher, hwnd, msg, wparam, lparam)
    except Exception:
        pass                      # Niemals eine Exception durch das Fenster reichen
    try:
        return _def(hwnd, msg, wparam, lparam)
    except Exception:
        return 0


def symbolantwort_setzen(hwnd: int) -> bool:
    """Die Antwort auf ``WM_GETICON`` selbst übernehmen – und warum.

    Gemessen mit ``DrawIconEx``/``CopyImage``: Qt beantwortet
    ``WM_GETICON`` mit einem Handle, das **außerhalb des Prozesses
    ungültig** ist (Win32-Fehler 1402). Die Windows-11-Taskleiste holt
    sich das Symbol genau dort, kann es nicht zeichnen und fällt auf die
    Prozessdatei zurück – bei ``python -m desktop`` also aufs
    Python-Logo. Das Symbol der Fensterklasse (siehe
    ``klassensymbol_setzen``) ist davon nicht betroffen, wird von der
    Taskleiste aber nicht abgefragt.

    Abhilfe: die Fensterprozedur umhängen und selbst mit
    ``desktop/app.ico`` antworten – ein ``LoadImageW``-Handle, das
    cross-process gezeichnet werden kann (geprüft: 396 violette Pixel,
    0 gelbe). Qt bekommt danach alle übrigen Nachrichten unverändert
    über ``CallWindowProcW``.

    Funktioniert nur unter Windows und nur, wenn die ICO-Datei existiert;
    alles andere wird still übersprungen. Rückgabe: True, wenn die
    Prozedur umgehängt werden konnte.
    """
    global _wndproc_typ, _kleine_symbol, _grosse_symbol, _call, _def
    if sys.platform != "win32" or not hwnd or not SYMBOLDATEI.is_file():
        return False
    if hwnd in _vorherige:
        return True                # schon umgehängt
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.LoadImageW.restype = ctypes.c_void_p
    if not _kleine_symbol:
        _kleine_symbol = int(user32.LoadImageW(
            None, str(SYMBOLDATEI), _IMAGE_ICON, 16, 16, _LR_LOADFROMFILE) or 0)
        _grosse_symbol = int(user32.LoadImageW(
            None, str(SYMBOLDATEI), _IMAGE_ICON, 32, 32, _LR_LOADFROMFILE) or 0)
    if not _kleine_symbol or not _grosse_symbol:
        return False

    # argtypes wie gehabt: ohne sie würden die 64-Bit-Zeiger abgeschnitten.
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                       ctypes.c_size_t, ctypes.c_size_t]
    user32.CallWindowProcW.restype = ctypes.c_size_t
    user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.c_size_t, ctypes.c_size_t]
    user32.DefWindowProcW.restype = ctypes.c_size_t
    _call, _def = user32.CallWindowProcW, user32.DefWindowProcW

    # 32-Bit-Windows: es gibt nur SetWindowLongW/GetWindowLongW.
    holen = user32.GetWindowLongPtrW
    holen.argtypes = [ctypes.c_void_p, ctypes.c_int]
    holen.restype = ctypes.c_size_t
    setzen = user32.SetWindowLongPtrW
    setzen.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    setzen.restype = ctypes.c_size_t

    vorher = int(holen(hwnd, _GWL_WNDPROC))
    if not vorher:
        return False                # Fenster hat keine Prozedur – nicht anfassen

    if _wndproc_typ is None:
        _wndproc_typ = ctypes.WINFUNCTYPE(
            ctypes.c_size_t,        # LRESULT
            ctypes.c_void_p,        # HWND
            ctypes.c_uint,          # UINT
            ctypes.c_size_t,        # WPARAM
            ctypes.c_size_t)        # LPARAM (Bitmuster bleibt erhalten)
    prozedur = _wndproc_typ(_symbol_prozedur)
    zeiger = int(ctypes.cast(prozedur, ctypes.c_void_p).value or 0)
    if not zeiger:
        return False
    setzen(hwnd, _GWL_WNDPROC, zeiger)

    # Erfolg über die Rücklesung prüfen – SetWindowLongPtrW meldet auch
    # dann 0, wenn etwas schiefging.
    if int(holen(hwnd, _GWL_WNDPROC)) != zeiger:
        setzen(hwnd, _GWL_WNDPROC, vorher)      # Sauber zurückstellen
        return False

    _prozeduren.append(prozedur)                # Referenz gegen gc sichern
    _vorherige[int(hwnd)] = vorher
    return True
