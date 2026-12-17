"""Desktop-Shell: Design-Tokens, Fenstergrößen, lokaler Server, Menübrücke.

Das Fenster wird in einem **Unterprozess** geprüft: die Chromium-Ansicht
könnte einen Prozabbruch auslösen, der darf die übrigen Tests nicht mitreißen.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QWidget

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from desktop import theme                 # noqa: E402
from desktop.icons import ICONS, svg_icon  # noqa: E402
from desktop.sizing import arbeitsfläche, fit_to_screen  # noqa: E402
from desktop.server import DesignServer, freier_port, port_frei  # noqa: E402
from desktop.window import DesignerFenster, MARKE, TITEL          # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _einstellungen_im_temp():
    """QSettings nie in die echte Benutzerkonfiguration schreiben."""
    tmp = tempfile.mkdtemp(prefix="designer_qsettings_")
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tmp)
    yield tmp


@pytest.fixture(scope="session")
def qapp():
    """Einzige QApplication der Sitzung – ``QWidget`` braucht sie zwingend."""
    return QApplication.instance() or QApplication([])


# ------------------------------------------------------------- Design-Tokens


def test_stylesheets_ohne_platzhalter():
    """Alle {token} sind ersetzt – sonst erscheint im QSS ein roher Text."""
    assert theme.unersetzte_tokens(theme.APP_QSS) == []
    assert "{accent}" not in theme.APP_QSS


def test_nur_farben_aus_der_richtlinie():
    """Im Stylesheet steht ausschließlich eine Farbe aus den Token."""
    erlaubt = {v.lower() for v in theme.TOKENS.values()
               if v.startswith("#")}
    gefunden = {m.lower() for m in re.findall(r"#[0-9a-fA-F]{6}", theme.APP_QSS)}
    assert gefunden <= erlaubt, f"neue Farben ohne Token: {gefunden - erlaubt}"


def test_akzentgruen_und_radien():
    """Akzentgrün gesetzt, flache Radien wie in der Richtlinie (6/8 px)."""
    assert theme.ACCENT == "#4a145f"
    assert "border-radius: 6px" in theme.APP_QSS
    assert "border-radius: 8px" in theme.APP_QSS
    assert "box-shadow" not in theme.APP_QSS


# ------------------------------------------------------------------ Icons


def test_icons_sind_linien(qapp):
    icon = svg_icon("logo", theme.ACCENT_LIGHT, 16)
    assert not icon.isNull()
    assert icon.pixmap(32, 32).width() > 0
    assert set(ICONS) >= {"logo", "new", "open", "save", "pdf", "code", "book"}


def test_unbekanntes_icon_ist_leer(qapp):
    assert svg_icon("gibt_es_nicht").isNull()


def test_anwendungsicon_aus_projektdatei(qapp):
    """Das abgelegte ``R.png`` ist das Anwendungsicon der Shell."""
    from desktop import icons

    assert icons.ANWENDUNGSDATEI.name == "R.png"
    assert icons.ANWENDUNGSDATEI.is_file()
    icon = icons.anwendungs_icon()
    assert not icon.isNull()
    assert icon.pixmap(48, 48).width() == 48


def test_anwendungsicon_faellt_auf_logo_zurueck(qapp, monkeypatch):
    """Fehlt die Datei, liefert das Icon das Linien-Logo – nie ein leeres."""
    from desktop import icons

    monkeypatch.setattr(icons, "ANWENDUNGSDATEI", Path("gibt_es_nicht.png"))
    icon = icons.anwendungs_icon()
    assert not icon.isNull()
    assert icon.pixmap(32, 32).width() == 32


def test_multigroessen_ico_gehoert_zum_projekt():
    """``desktop/app.ico`` ist das Mehrgrößen-ICO aus ``R.png``.

    Win32-Fensterklassen laden ausschließlich ICO-Dateien, Qt bevorzugt
    die PNG-Quelle – beide müssen vorhanden und inhaltlich verwandt sein.
    """
    from desktop.icons import ANWENDUNGSDATEI, SYMBOLDATEI

    assert ANWENDUNGSDATEI.is_file(), "R.png fehlt"
    assert SYMBOLDATEI.name == "app.ico"
    assert SYMBOLDATEI.is_file(), "app.ico fehlt (Taskleisten-Symbol)"
    assert SYMBOLDATEI.stat().st_size > 10_000
    roh = SYMBOLDATEI.read_bytes()
    assert roh[:4] == b"\x00\x00\x01\x00", "kein ICO-Format"
    eintraege = int.from_bytes(roh[4:6], "little")
    assert eintraege >= 4, f"zu wenige Größen im ICO: {eintraege}"


def test_klassensymbol_ohne_fenster_faellt_still_aus(qapp):
    """hwnd 0 (oder fremde Plattform) wird ohne Win32-Aufruf abgelehnt."""
    from desktop.icons import klassensymbol_setzen

    assert klassensymbol_setzen(0) is False


def test_klassensymbol_wird_in_die_fensterklasse_eingetragen():
    """Ein echtes Win32-Fenster bekommt das ICO als Klassensymbol.

    Die Rücklesung über ``GetClassLongPtrW`` prüft auch die ctypes-``argtypes``
    – ohne sie würden die 64-Bit-Handles abgeschnitten und Windows träte ein
    kaputtes Symbol in die Taskleiste ein.
    """
    if sys.platform != "win32":
        pytest.skip("Win32-Fenster nur unter Windows")
    from desktop.icons import SYMBOLDATEI, klassensymbol_setzen

    if not SYMBOLDATEI.is_file():
        pytest.skip("app.ico fehlt")

    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", ctypes.c_void_p),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", ctypes.c_wchar_p),
            ("lpszClassName", ctypes.c_wchar_p),
        ]

    user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.c_size_t, ctypes.c_ssize_t]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    modul = ctypes.WinDLL("kernel32", use_last_error=True).GetModuleHandleW
    modul.argtypes = [ctypes.c_wchar_p]
    modul.restype = ctypes.c_void_p
    hinst = modul(None)
    klasse = "DesignSymbolTest"

    wc = WNDCLASSW()
    wc.hInstance = hinst
    wc.lpfnWndProc = ctypes.cast(user32.DefWindowProcW, ctypes.c_void_p)
    wc.lpszClassName = klasse
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = ctypes.c_ushort
    assert user32.RegisterClassW(ctypes.byref(wc)), ctypes.WinError(ctypes.get_last_error())
    user32.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p,
                                       ctypes.c_wchar_p, ctypes.c_uint,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_void_p]
    user32.CreateWindowExW.restype = ctypes.c_void_p
    hwnd = user32.CreateWindowExW(0, klasse, "DesignSymbolTestFenster",
                                  0x80000000, 0, 0, 100, 100,          # WS_POPUP
                                  None, None, hinst, None)
    try:
        assert hwnd, ctypes.WinError(ctypes.get_last_error())
        assert klassensymbol_setzen(int(hwnd)) is True
        user32.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetClassLongPtrW.restype = ctypes.c_void_p
        assert user32.GetClassLongPtrW(hwnd, -14), "GCLP_HICON ist leer"
        assert user32.GetClassLongPtrW(hwnd, -34), "GCLP_HICONSM ist leer"
    finally:
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.UnregisterClassW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        user32.UnregisterClassW.restype = ctypes.c_int
        if hwnd:
            user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(klasse, hinst)


# ------------------------------------------------------------ Fenstergröße


def test_fit_to_screen(qapp):
    widget = QWidget()
    fit_to_screen(widget, 5000, 4000, min_w=1200, min_h=800)
    verfuegbar = arbeitsfläche(widget)
    assert widget.width() <= verfuegbar.width()
    assert widget.height() <= verfuegbar.height()
    assert widget.width() >= 1
    widget.close()


def test_mindestgroesse_wird_nicht_ueberschritten(qapp):
    widget = QWidget()
    fit_to_screen(widget, 400, 300, min_w=900, min_h=700)
    verfuegbar = arbeitsfläche(widget)
    assert widget.width() <= verfuegbar.width()
    widget.close()


# ------------------------------------------------------------------ Server


def test_server_startet_und_antwortet():
    server = DesignServer(port=freier_port())
    url = server.start(timeout=20)
    try:
        assert server.laeuft
        assert url.startswith("http://127.0.0.1:")

        import urllib.request
        with urllib.request.urlopen(url + "/api/registry", timeout=10) as res:
            daten = json.loads(res.read().decode("utf-8"))
        assert daten["elements"] and daten["decorations"]
    finally:
        server.stop()
    assert not server.laeuft


def test_port_frei_meldet_belegung():
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = int(sock.getsockname()[1])
    try:
        assert not port_frei(port)
        assert port_frei(freier_port())
    finally:
        sock.close()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_server_waehlt_belegten_port_nicht():
    """Ein zweiter Server auf demselben Port darf nicht einfach glücklich sein."""
    erster = DesignServer(port=freier_port())
    zweiter = DesignServer(port=erster.port)
    erster.start(timeout=20)
    try:
        with pytest.raises(Exception):
            zweiter.start(timeout=3)
    finally:
        erster.stop(timeout=2)
        zweiter.stop(timeout=2)


def test_speicherpfad_ist_zeichenkette():
    """Vorschlagspfad ist str – mit ``Path`` stürzte der PDF-Download ab."""
    pfad = DesignerFenster._speicherpfad("dokument.pdf", "C:/Temp")
    assert isinstance(pfad, str)
    assert os.path.basename(pfad) == "dokument.pdf"

    aus_pfad = DesignerFenster._speicherpfad("x.json", Path("C:/Temp"))
    assert isinstance(aus_pfad, str)
    assert os.path.basename(aus_pfad) == "x.json"


# -------------------------------------------------------------- Menü / Shell

_FENSTER_PRUEFUNG = r'''
import json, os, sys, tempfile
os.environ["QT_QPA_PLATFORM"] = os.environ.get("FELXI_DESIGNER_TEST_PLATFORM", "offscreen")
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"

from PySide6.QtCore import QCoreApplication, QSettings
QCoreApplication.setOrganizationName("ReportLabDesignerTest")
QCoreApplication.setApplicationName("DesktopShellTest")
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope,
                  tempfile.mkdtemp(prefix="designer_win_"))

from PySide6.QtWidgets import QApplication, QStatusBar
from desktop.window import DesignerFenster, MARKE, TITEL

app = QApplication(sys.argv)
fenster = DesignerFenster("http://127.0.0.1:1/")
if os.environ["QT_QPA_PLATFORM"] != "offscreen":
    fenster.show()
    app.processEvents()

menues = [a.text() for a in fenster.menuBar().actions()]
aktionen = {}
for eintrag in fenster.menuBar().actions():
    menue = eintrag.menu()
    if menue is None:
        continue
    for a in menue.actions():
        if a.isSeparator():
            continue
        grund, _, hinweis = a.text().partition("\t")
        aktionen[grund] = {
            "hint": hinweis,
            "shortcut": a.shortcut().toString(),
            "icon": not a.icon().isNull(),
        }

# Status-Untermenü unter „Hilfe“ – so wie es die Menüleiste aufbaut
statusmenue = []
for eintrag in fenster.menuBar().actions():
    if eintrag.text() != "Hilfe" or eintrag.menu() is None:
        continue
    for a in eintrag.menu().actions():
        if a.menu() is not None and a.text() == "Server && Verbindung":
            try:
                a.menu().aboutToShow.emit()
            except Exception:
                fenster._statusmenue_fuellen()
            statusmenue = [x.text() for x in a.menu().actions()]

out = {
    "menues": menues,
    "menueleiste_versteckt": fenster.menuBar().isHidden(),
    "statusleiste_weg": not fenster.findChildren(QStatusBar),
    "statusmenue": statusmenue,
    "status_text": getattr(fenster, "_status_text", ""),
    "speichern_hint": aktionen.get("Speichern", {}).get("hint", ""),
    "speichern_kuerzel": aktionen.get("Speichern", {}).get("shortcut", ""),
    "neu_kuerzel": aktionen.get("Neu", {}).get("shortcut", ""),
    "neu_icon": aktionen.get("Neu", {}).get("icon", False),
    "marke": MARKE,
    "titel": fenster.windowTitle(),
    "fenster_icon": not fenster.windowIcon().isNull(),
    "fenster_icon_kante": fenster.windowIcon().pixmap(32, 32).width(),
    "anzahl": len(aktionen),
}
print("ERGEBNIS:" + json.dumps(out, ensure_ascii=False))
'''


def test_fenster_menue_und_statusmenue():
    """Fenster baut Menü auf – Tastenkürzel der Seite bleiben Hinweise,
    die Statusmeldung lebt im Untermenü statt in einer Statusleiste."""
    with tempfile.TemporaryDirectory(prefix="designer-webengine-test-") as profil:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DESIGNER_TEST_PROFILE": profil}
        env.update(LOCALAPPDATA=profil, APPDATA=profil, XDG_CACHE_HOME=profil,
                   XDG_DATA_HOME=profil, XDG_CONFIG_HOME=profil)
        # Der Offscreen-Test lädt nur eine lokale Testadresse. So bleibt der
        # Test auch in verschachtelten, eingeschränkten CI-Prozessen ausführbar.
        if env.get("FELXI_DESIGNER_TEST_PLATFORM", "offscreen") == "offscreen":
            env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
        res = subprocess.run(
            [sys.executable, "-X", "faulthandler", "-c", _FENSTER_PRUEFUNG],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace", env=env,
        )
    assert res.returncode == 0, f"Fenster-Subprozess {res.returncode:#x}:\n{res.stderr}"

    zeile = [z for z in res.stdout.splitlines() if z.startswith("ERGEBNIS:")]
    assert zeile, f"keine Prüfergebnisse: {res.stdout}"
    daten = json.loads(zeile[-1][len("ERGEBNIS:"):])
    assert daten["menueleiste_versteckt"]

    for name in ("Datei", "Bearbeiten", "Ansicht", "Hilfe"):
        assert name in daten["menues"]
    assert daten["anzahl"] >= 15

    # Keine Statusleiste mehr, der Inhalt steht im Untermenü „Hilfe“
    assert daten["statusleiste_weg"], "die schwarze Statusleiste ist noch da"
    texte = [t.partition("\t")[0] for t in daten["statusmenue"]]
    assert texte, "kein Untermenü „Server & Verbindung“ unter Hilfe"
    assert any("127.0.0.1" in t for t in texte), texte
    assert "Adresse kopieren" in texte, texte
    assert "Im Browser öffnen" in texte, texte
    assert "Bereit" in daten["status_text"] or daten["status_text"]

    # Strg+S darf Qt NICHT abfangen – die Seite handelt es selbst ab
    assert daten["speichern_hint"] == "Strg+S"
    assert daten["speichern_kuerzel"] == ""
    # Strg+N hingegen ist ein echtes Qt-Kürzel (die Seite kennt es nicht)
    assert daten["neu_kuerzel"] != ""
    assert daten["neu_icon"]
    assert daten["titel"] == TITEL
    assert daten["marke"] == "●"
    # Anwendungsicon = das abgelegte R.png (Taskleiste, Alt-Tab)
    assert daten["fenster_icon"], "das Fenster hat kein Anwendungsicon"
    assert daten["fenster_icon_kante"] == 32
