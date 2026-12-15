"""DOCX -> PDF Konvertierung (für die Word-Einbahnstraße).

Nach dem Speichern in Word wird die geprüfte Datei automatisch zurück in
ein PDF gewandelt — die Software selbst bleibt aus der Gestaltung raus
(Einbahnstraße), erzeugt aber aus dem Word-Ergebnis den finalen Ausdruck.

Reihenfolge der Konvertierungswege:
1. pywin32 (win32com, Word installiert)        — schnell, im Prozess
2. PowerShell + Word-COM (WScript.Shell-free)  — wenn pywin32 defekt ist
3. LibreOffice (soffice --convert-to pdf)      — ohne MS Word
Rückgabe: PDF-Pfad oder None (nichts konvertiert — dann bleibt die
geprüfte DOCX das Ergebnis und die Software nutzt weiterhin die
klassische PDF-Erzeugung für Ausdrucke).
"""
import atexit
import base64
import os
import shutil
import sys
import subprocess
import tempfile
import threading
import time

__all__ = ["konvertiere", "konvertierer_art", "word_verfuegbar",
           "libreoffice_verfuegbar", "repariere_word_com",
           "word_com_reparierbar", "word_com_kaputt",
           "daemon_warmstart", "daemon_konvertiere", "daemon_beenden"]

# Word.Application-CLSID (Office 2016+, 32/64-Bit identisch)
_CLSID = "{000209FF-0000-0000-C000-000000000046}"
_PROGID = "Word.Application.16"

# Windows: Konvertierungen laufen im Hintergrund — ohne dieses Flag
# blitzt bei jedem Word-/LibreOffice-Aufruf ein Konsolenfenster auf.
# Auf macOS/Linux existiert CREATE_NO_WINDOW nicht -> 0.
_CREATE_FLAGS = (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

# Vorschau-Cache: DOCX-Inhaltshash (SHA-256) -> fertiges PDF. Die
# Word-COM-Konvertierung kostet je Aufruf 2–5 s; ein unveränderter
# Beleg (z. B. Editor-Vorschau ohne Textänderung) wird damit sofort
# aus dem Cache bedient. Begrenzte Anzahl, älteste Einträge zuerst
# entfernt (kein Zeitungs-Garbagecollector nötig).
_CACHE_MAX = 200

# ---------------------------------------------------------------- Daemon
# WARME WORD-INSTANZ: Jeder Einzelstart von Word (neuer Prozess je
# Konvertierung) kostet 2–5 s — beim Bearbeiten mit Live-Vorschau wird
# das je Tastenanschlag bezahlt. Der Daemon hält EINE PowerShell-Instanz
# mit EINER Word-Instanz am Leben; Aufträge gehen als Zeilen über stdin
# rein, Ergebnisse als Zeilen über stdout raus ('KONV|<b64-docx>|<b64-pdf>'
# -> 'OK'/'FEHLER'). Nur Windows (macOS/Linux: LibreOffice-Pfad unten).
_DAEMON_SPERRZEIT = 300.0      # s Pause nach wiederholtem Fehlstart
_DAEMON_SKRIPT_PFAD = os.path.join(tempfile.gettempdir(),
                                   "felxisuite-word-daemon.ps1")

_DAEMON_SKRIPT = """
$ErrorActionPreference = 'Stop'
function Neue-WordInstanz {
  $w = New-Object -ComObject Word.Application
  $w.Visible = $false
  $w.DisplayAlerts = 0
  return $w
}
$word = Neue-WordInstanz
$out = [Console]::Out
$out.WriteLine('READY')
$out.Flush()
$in = [Console]::In
try {
  while ($true) {
    $line = $in.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if (-not $line) { continue }
    if ($line -eq 'EXIT') { break }
    $ok = $false
    try {
      $teile = $line -split '\\|', 2
      if ($teile[0] -eq 'KONV' -and $teile.Count -ge 2) {
        $p = $teile[1] -split '\\|', 2
        $docx = [System.Text.Encoding]::UTF8.GetString(
            [Convert]::FromBase64String($p[0]))
        $pdf = [System.Text.Encoding]::UTF8.GetString(
            [Convert]::FromBase64String($p[1]))
        $doc = $word.Documents.Open($docx, $false, $true)
        try {
          $doc.SaveAs2($pdf, 17)      # 17 = wdFormatPDF
          $ok = $true
        } finally {
          $doc.Close($false)
        }
      }
    } catch {
      $ok = $false
      # Word gestorben? Selbstheilung: neue Word-Instanz in derselben
      # PowerShell-Sitzung (der Daemon selbst bleibt am Leben).
      try { $null = $word.Documents.Count } catch {
        try { $word = Neue-WordInstanz } catch { }
      }
    }
    if ($ok) { $out.WriteLine('OK') } else { $out.WriteLine('FEHLER') }
    $out.Flush()
  }
} finally {
  try { $word.Quit() } catch { }
}
"""

_DAEMON = None               # Singleton (_WordDaemon)
_DAEMON_GESPERRT_BIS = 0.0   # Zeitstempel: Versuche pausieren


class _WordDaemon:
    """Verwaltet die warme PowerShell+Word-Instanz. Alle Konvertierungen
    laufen serialisiert durch einen Lock (ein Word, ein Auftrag je Zeit —
    warm kostet das ~1–2 s statt 3–5 s Kaltstart je Aufruf)."""

    def __init__(self):
        self._prozess = None
        self._sperre = threading.RLock()   # RLock: _starten aus konvertiere

    def lebt(self):
        return self._prozess is not None and self._prozess.poll() is None

    def _starten(self):
        """PowerShell+Word starten und auf READY warten (Word-Kaltstart,
        bis zu 60 s auf langsamen Maschinen). Läuft KOMPLETT unter der
        Instanz-Sperre (RLock) — Warmstart-Thread und Konvertierungs-
        Worker kommen sich nicht in die Quere (kein Doppel-Word, kein
        Auftrag vor READY)."""
        with self._sperre:
            self._beenden_hart()
            try:
                with open(_DAEMON_SKRIPT_PFAD, "w",
                          encoding="utf-8-sig") as fh:
                    fh.write(_DAEMON_SKRIPT)
                self._prozess = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive",
                     "-ExecutionPolicy", "Bypass", "-File",
                     _DAEMON_SKRIPT_PFAD],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace",
                    creationflags=_CREATE_FLAGS)
            except OSError:
                self._prozess = None
                return False
            if os.name == "nt":
                # Below-Normal-Priorität: Word darf rechnen, die GUI
                # bleibt auch bei großen Dokumenten flüssig. Fehlschlag
                # ist egal (psutil fehlt vermutlich -> ctypes-Fallback).
                try:
                    import psutil
                    psutil.Process(self._prozess.pid).nice(
                        psutil.BELOW_NORMAL_PRIORITY_CLASS)
                except Exception:
                    try:
                        import ctypes
                        # 0x00004000 = BELOW_NORMAL_PRIORITY_CLASS
                        ctypes.windll.kernel32.SetPriorityClass(
                            int(self._prozess.pid), 0x00004000)
                    except Exception:
                        pass
            try:
                zeile = self._prozess.stdout.readline()
            except Exception:
                self._beenden_hart()
                return False
            if (zeile or "").strip() != "READY":
                self._beenden_hart()
                return False
            return True

    def _beenden_hart(self):
        p, self._prozess = self._prozess, None
        if p is None:
            return
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            p.terminate()
        except Exception:
            pass
        try:
            p.wait(timeout=3)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def konvertiere(self, docx_pfad, ziel_pdf):
        """Einen DOCX->PDF-Auftrag über die warme Word-Instanz laufen
        lassen. Rückgabe: PDF-Pfad oder None (Aufrufer fällt auf die
        Einzellauf-Wege zurück). EIN Neustart nach Prozess-Tod ist
        erlaubt; wiederholte Fehlstarts sperren den Daemon für 5 min,
        damit z. B. kaputtes COM nicht jeden Aufruf verteuert."""
        global _DAEMON_GESPERRT_BIS
        if time.time() < _DAEMON_GESPERRT_BIS:
            return None
        with self._sperre:
            for _versuch in (0, 1):
                if not self.lebt():
                    if not self._starten():
                        _DAEMON_GESPERRT_BIS = (time.time()
                                                + _DAEMON_SPERRZEIT)
                        return None
                p = self._prozess
                auftrag = "KONV|" + base64.b64encode(
                    os.path.abspath(docx_pfad).encode("utf-8")).decode(
                    "ascii") + "|" + base64.b64encode(
                    os.path.abspath(ziel_pdf).encode("utf-8")).decode(
                    "ascii")
                try:
                    p.stdin.write(auftrag + "\n")
                    p.stdin.flush()
                    antwort = p.stdout.readline()
                except Exception:
                    self._beenden_hart()
                    continue            # Neustart und nochmal
                antwort = (antwort or "").strip()
                if antwort == "OK" and os.path.exists(ziel_pdf):
                    return ziel_pdf
                if antwort == "FEHLER":
                    return None          # Word lebt, Datei problematisch
                self._beenden_hart()    # Prozess gestorben -> nochmal
            return None

    def beenden(self):
        """Sauberes Herunterfahren: EXIT-Kommando (Word macht mit Quit
        zu), dann notfalls terminate."""
        with self._sperre:
            if self._prozess is not None:
                try:
                    self._prozess.stdin.write("EXIT\n")
                    self._prozess.stdin.flush()
                except Exception:
                    pass
                try:
                    self._prozess.wait(timeout=8)
                except Exception:
                    pass
            self._beenden_hart()


def daemon_status():
    """Kurzer Zustand für die Oberfläche: 'aus', 'startet', 'bereit'
    oder 'gesperrt' (nach wiederholten Fehlstarts)."""
    if time.time() < _DAEMON_GESPERRT_BIS:
        return "gesperrt"
    if _DAEMON is None:
        return "aus"
    return "bereit" if _DAEMON.lebt() else "startet"


def daemon_warmstart():
    """Warmer Word-Daemon hochfahren (BLOCKIERT bis READY — daher im
    Hintergrund-Thread aufrufen, z. B. QTimer nach dem Fensterstart).
    Rückgabe: True, wenn der Daemon bereit ist."""
    global _DAEMON, _DAEMON_GESPERRT_BIS
    if os.name != "nt":
        return False                     # macOS/Linux: LibreOffice-Weg
    if _DAEMON is not None and _DAEMON.lebt():
        return True
    if time.time() < _DAEMON_GESPERRT_BIS:
        return False
    _DAEMON = _WordDaemon()
    if _DAEMON._starten():
        return True
    _DAEMON = None
    _DAEMON_GESPERRT_BIS = time.time() + _DAEMON_SPERRZEIT
    return False


def daemon_konvertiere(docx_pfad, ziel_pdf):
    """Konvertierung über den warmen Daemon. Rückgabe None = nicht
    möglich/fehlgeschlagen — der Aufrufer (konvertiere) nutzt dann die
    klassischen Einzellauf-Wege (pywin32/PowerShell/LibreOffice)."""
    global _DAEMON
    if os.name != "nt":
        return None
    if _DAEMON is None:
        _DAEMON = _WordDaemon()
    return _DAEMON.konvertiere(docx_pfad, ziel_pdf)


def daemon_beenden():
    """Daemon beim App-Ende sauber stoppen (Word schließt mit)."""
    global _DAEMON
    if _DAEMON is not None:
        _DAEMON.beenden()
        _DAEMON = None


atexit.register(daemon_beenden)


def _winword_pfade():
    """Mögliche WINWORD.EXE-Installationsorte (32/64-Bit + Store)."""
    out = [
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office 15\root\office15\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office 15\root\office15\WINWORD.EXE",
    ]
    lokal = os.environ.get("LOCALAPPDATA")
    if lokal:
        out.append(os.path.join(
            lokal, "Microsoft", "WindowsApps", "WINWORD.EXE"))
    return out


def _progid_clsid():
    """CLSID hinter dem ProgID (Word.Application.16), sonst ''."""
    try:
        import winreg
        return winreg.QueryValueEx(winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, _PROGID + r"\CLSID"), "")[0].strip()
    except Exception:
        return ""


def word_verfuegbar():
    """True, wenn MS Word per COM automatisiert werden kann."""
    try:
        import win32com.client            # noqa: F401
        return True
    except Exception:
        return False


def _libreoffice_exe():
    """Finder-installierte Mac-Apps funktionieren auch ohne Shell-PATH."""
    for command in ("soffice", "libreoffice"):
        candidate = shutil.which(command)
        if candidate:
            return candidate
    for name in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                 r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice",
                 os.path.expanduser("~/Applications/LibreOffice.app/Contents/MacOS/soffice"),
                 "/usr/bin/soffice", "/usr/local/bin/soffice",
                 "/opt/homebrew/bin/soffice"):
        if os.path.isfile(name):
            return name
    return None


def libreoffice_verfuegbar():
    return _libreoffice_exe() is not None


def mac_word_verfuegbar():
    """macOS-Word via AppleScript (nicht Windows-COM)."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return False
    return any(os.path.isdir(p) for p in (
        "/Applications/Microsoft Word.app",
        os.path.expanduser("~/Applications/Microsoft Word.app"),
    ))


def konverter_hinweis():
    """Handlungsorientierte Nachricht, niemals Windows-COM-Reparatur am Mac."""
    if sys.platform == "darwin":
        if libreoffice_verfuegbar() or mac_word_verfuegbar():
            return ("DOCX→PDF auf macOS fehlgeschlagen. Microsoft Word "
                    "bitte einmal direkt starten, damit sein geschützter "
                    "Dokumentenordner eingerichtet wird. Unter macOS "
                    "Systemeinstellungen → Datenschutz & Sicherheit → "
                    "Automation gegebenenfalls die Steuerung von Word erlauben. "
                    "Alternativ LibreOffice installieren und Sortware "
                    "neu starten. Die erzeugte DOCX bleibt erhalten.")
        return ("Kein DOCX→PDF-Konverter gefunden. Auf macOS bitte "
                "LibreOffice unter /Applications installieren (kostenlos), "
                "oder Microsoft Word installieren. Danach Sortware erneut starten. "
                "Die erzeugte DOCX-Datei bleibt erhalten.")
    return ("Keine PDF-Konvertierung verfügbar (Microsoft Word oder LibreOffice "
            "fehlt bzw. die Word-Verbindung ist gestört).")


def _server_exe_aus_wert(wert):
    """Aus einem Registry-Server-Wert ('"C:\\...\\WINWORD.EXE" /automation')
    den EXE-Pfad extrahieren — mit und ohne Anführungszeichen robust."""
    w = (wert or "").strip()
    if not w:
        return ""
    if w.startswith('"'):
        ende = w.find('"', 1)
        return w[1:ende] if ende > 0 else w.strip('"')
    return w.split(" /")[0].strip().strip('"')


def _word_com_registriert():
    """True, wenn die Word.Application-CLSID wirklich benutzbar ist.
    Nur der Schlüssel allein reicht nicht: Kaputte/Teil-Installationen
    hinterlassen einen leeren InprocServer32-Eintrag (kein Server-Pfad),
    CoCreateInstance schlägt dann mit 'Klasse nicht registriert' fehl.
    Geprüft wird, ob LocalServer32/InprocServer32 auf eine existierende
    Datei zeigen (in beiden Registry-Views — 32-Bit-Office)."""
    try:
        import winreg
    except Exception:
        return False
    clsid = r"CLSID\{000209FF-0000-0000-C000-000000000046}"
    for unter in ("LocalServer32", "InprocServer32"):
        for view in (0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(
                        winreg.HKEY_CLASSES_ROOT,
                        clsid + "\\" + unter, 0,
                        winreg.KEY_READ | view) as k:
                    wert = (winreg.QueryValueEx(k, "")[0] or "").strip()
                if wert:
                    if os.path.exists(_server_exe_aus_wert(wert)):
                        return True
            except OSError:
                continue
    return False


def word_com_kaputt():
    """True, wenn Word installiert ist, aber die COM-Registrierung
    defekt ist (CLSID ohne Server-Eintrag) — der klassische Fall für
    endlos hängende Konvertierungsversuche. Reparierbar per
    repariere_word_com()."""
    try:
        import winreg
    except Exception:
        return False
    if not any(os.path.exists(p) for p in _winword_pfade()):
        return False                        # gar kein Word da
    clsid = _progid_clsid() or _CLSID
    for unter in ("LocalServer32", "InprocServer32"):
        for view in (0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(
                        winreg.HKEY_CLASSES_ROOT,
                        r"CLSID\\" + clsid + "\\" + unter, 0,
                        winreg.KEY_READ | view) as k:
                    wert = (winreg.QueryValueEx(k, "")[0] or "").strip()
                if wert:
                    if os.path.exists(_server_exe_aus_wert(wert)):
                        return False        # Registrierung in Ordnung
            except OSError:
                continue
    return True


def word_com_reparierbar():
    """True, wenn repariere_word_com() den Zustand beheben kann:
    Word installiert, COM kaputt, und die ProgID zeigt (direkt oder
    über die Fallback-CLSID) auf die Standard-Word-CLSID."""
    if not word_com_kaputt():
        return False
    return (_progid_clsid().upper() == _CLSID
            or not _progid_clsid())


def repariere_word_com():
    """Fehlende Word-COM-Registrierung PRO BENUTZER reparieren.

    Schreibt unter HKCU\\Software\\Classes\\CLSID\\<clsid>\\LocalServer32
    den Pfad zur installierten WINWORD.EXE — HKCR ist eine zusammen-
    geführte Sicht aus HKLM und HKCU, der HKCU-Eintrag macht die Klasse
    damit wieder benutzbar, OHNE Adminrechte. Rückgabe (ok, meldung).
    """
    if not word_com_kaputt():
        return (True, "Word-Verbindung ist in Ordnung.")
    try:
        import winreg
    except Exception:
        return (False, "Windows-Registry nicht verfügbar.")
    clsid = _progid_clsid() or _CLSID
    exe = next((p for p in _winword_pfade() if os.path.exists(p)), None)
    if not exe:
        return (False, "Word ist nicht installiert oder wurde an einem "
                       "unbekannten Ort gefunden.")
    try:
        key_path = (r"Software\\Classes\\CLSID\\" + clsid
                    + r"\\LocalServer32")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path,
                                0, winreg.KEY_SET_VALUE) as k:
            # /automation: DCOM-Server-Modus (kein sichtbares Word-Fenster)
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ,
                              f'"{exe}" /automation')
        # Bestehende LEERE InprocServer32-Einträge unter HKCU beseitigen,
        # die den Aufruf auf den toten Server lenken würden.
        try:
            ip = (r"Software\\Classes\\CLSID\\" + clsid
                  + r"\\InprocServer32")
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, ip)
        except OSError:
            pass
        # Bekommt der Prozess nach dem Schreiben den Server zu sehen?
        if _word_com_registriert():
            return (True, "Word-Verbindung repariert — Konvertierung ist "
                          "jetzt verfügbar.")
        return (True, "Registrierung geschrieben (" + exe + "). Bitte "
                      "Anwendung neu starten und erneut versuchen.")
    except Exception as exc:
        return (False, f"Reparatur fehlgeschlagen: {exc}")


def konvertierer_art():
    """Name des verfügbaren Konvertierungswegs ('word', 'word-ps',
    'libreoffice') oder '' wenn keiner vorhanden ist. Ermöglicht
    Verfügbarkeits-Checks, OHNE eine Konvertierung zu starten."""
    if sys.platform == "darwin":
        if libreoffice_verfuegbar():
            return "libreoffice"
        return "word-mac" if mac_word_verfuegbar() else ""
    if word_verfuegbar():
        return "word"
    if _word_com_registriert():
        return "word-ps"                     # Word-COM da, pywin32 defekt
    if word_com_kaputt():
        return "word-kaputt"                 # reparierbar, aber defekt
    if libreoffice_verfuegbar():
        return "libreoffice"
    return ""


def stellt_word_verbindung_her(app=None, vorhaben="PDF-Erstellung"):
    """Defekte Word-COM-Verbindung MIT NACHFRAGE reparieren.

    - Verbindung intakt            -> True (ohne Dialog)
    - kaputt + Nutzer bestätigt    -> repariere_word_com(), Ergebnis
      als Statusbar-Meldung, Rückgabe des neuen Zustands
    - kaputt + abgelehnt           -> False; die App merkt sich die
      Ablehnung (kein Nachfragen bei jedem Export — im Tab
      'Dokumente' gibt es den Reparatur-Button dafür)
    """
    if not word_com_kaputt():
        return True
    if app is not None and getattr(app, "_word_reparatur_abgelehnt", False):
        return False
    try:
        from PySide6.QtWidgets import QMessageBox
        if app is not None and hasattr(app, "statusBar"):
            antwort = QMessageBox.question(
                app, "Word-Verbindung reparieren",
                f"Für die {vorhaben} muss Word automatisiert werden. "
                "Die Word-Verbindung scheint beschädigt (deshalb "
                "hingen Konvertierungen).\n\n"
                "Jetzt reparieren? (Es werden nur Registry-Einträge "
                "für diesen Benutzer geschrieben — keine "
                "Administratorrechte nötig.)",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes)
        else:
            antwort = QMessageBox.Yes      # ohne GUI: still reparieren
    except Exception:
        return _word_com_registriert()
    if antwort != QMessageBox.Yes:
        if app is not None:
            try:
                app._word_reparatur_abgelehnt = True
            except Exception:
                pass
        return False
    ok, meldung = repariere_word_com()
    try:
        if app is not None and hasattr(app, "statusBar"):
            sb = app.statusBar()
            if sb is not None:
                sb.showMessage(
                    ("Word-Verbindung: " if ok else "Word-Verbindung "
                     "NICHT repariert: ") + meldung, 10000)
    except Exception:
        pass
    return bool(ok and _word_com_registriert())


def _cache_pfad(docx_pfad):
    """Cache-Pfad zum DOCX-Inhalt (SHA-256 über die Dateibits) oder
    None, wenn die Datei nicht lesbar ist."""
    try:
        import hashlib
        h = hashlib.sha256()
        with open(docx_pfad, "rb") as fh:
            for block in iter(lambda: fh.read(65536), b""):
                h.update(block)
    except OSError:
        return None
    return os.path.join(tempfile.gettempdir(),
                        "felxisuite-docx-pdf-cache",
                        h.hexdigest() + ".pdf")


def _cache_speichern(pdf_pfad, cache_pfad):
    """Erfolgreich konvertiertes PDF unter seinem DOCX-Hash ablegen
    (Fehler stumm — der Cache darf niemals die Konvertierung brechen)."""
    if not cache_pfad or not os.path.exists(pdf_pfad):
        return
    try:
        os.makedirs(os.path.dirname(cache_pfad), exist_ok=True)
        shutil.copyfile(pdf_pfad, cache_pfad)
        ordner = os.path.dirname(cache_pfad)
        eintraege = []
        for name in os.listdir(ordner):
            p = os.path.join(ordner, name)
            try:
                eintraege.append((os.path.getmtime(p), p))
            except OSError:
                continue
        if len(eintraege) > _CACHE_MAX:
            eintraege.sort()
            for _, p in eintraege[:-_CACHE_MAX]:
                try:
                    os.remove(p)
                except OSError:
                    pass
    except OSError:
        pass


def konvertiere(docx_pfad, ziel_pdf, reparatur_callback=None):
    """DOCX nach PDF wandeln. Rückgabe: PDF-Pfad oder None bei Misserfolg.
    Wirft keine Ausnahmen — ein Scheitern darf den Word-Roundtrip nicht
    blockieren (die geprüfte DOCX bleibt in jedem Fall erhalten).

    reparatur_callback: optionaler Callable, der bei defekter COM-
    Registrierung (mit Nachfrage) repariere_word_com() auslösen darf
    (GUI-Dialog). Nur der erste Versuch fragt nach (Endlosschleife
    verhindern), wenn der Callback das Flag einmal setzt.
    """
    if not os.path.exists(docx_pfad):
        return None
    ziel_pdf = os.path.abspath(ziel_pdf)
    os.makedirs(os.path.dirname(ziel_pdf), exist_ok=True)
    # Vorschau-Cache: identischen DOCX-Inhalt nicht erneut durch Word
    # jagen — fertiges PDF direkt wiederverwenden.
    cache = _cache_pfad(docx_pfad)
    if cache and os.path.exists(cache):
        try:
            shutil.copyfile(cache, ziel_pdf)
            return ziel_pdf
        except OSError:
            pass
    if word_com_kaputt() and reparatur_callback is not None:
        try:
            reparatur_callback()
        except Exception:
            pass
    # 0) Warmer Word-Daemon (eine Word-Instanz für alle Aufrufe —
    # spart den 2–5-s-Kaltstart je Konvertierung). Scheitert er
    # (gesperrt/kein Windows/Datei-Problem), fallen die klassischen
    # Wege darunter ein.
    try:
        pdf = daemon_konvertiere(docx_pfad, ziel_pdf)
        if pdf:
            _cache_speichern(pdf, cache)
            return pdf
    except Exception:
        pass
    if sys.platform == "darwin":
        # LibreOffice zuerst: kein sichtbares Word und keine Automation-Freigabe nötig.
        pdf = _mit_libreoffice(docx_pfad, ziel_pdf)
        if not pdf:
            pdf = _mit_mac_word(docx_pfad, ziel_pdf)
        if pdf:
            _cache_speichern(pdf, cache)
        return pdf
    # 1) pywin32 im Prozess
    if word_verfuegbar():
        pdf = _mit_win32(docx_pfad, ziel_pdf)
        if pdf:
            _cache_speichern(pdf, cache)
            return pdf
    # 2) PowerShell + Word-COM (pywin32 defekt/fehlt, aber Word da)
    pdf = _mit_power_shell(docx_pfad, ziel_pdf) if os.name == "nt" else None
    if pdf:
        _cache_speichern(pdf, cache)
        return pdf
    # 3) LibreOffice
    pdf = _mit_libreoffice(docx_pfad, ziel_pdf)
    if pdf:
        _cache_speichern(pdf, cache)
    return pdf


def _mit_win32(docx_pfad, ziel_pdf):
    try:
        import win32com.client
        import pythoncom
        pythoncom.CoInitialize()
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(os.path.abspath(docx_pfad),
                                      ReadOnly=True)
            try:
                # 17 = wdFormatPDF
                doc.SaveAs2(os.path.abspath(ziel_pdf), FileFormat=17)
            finally:
                doc.Close(False)
        finally:
            word.Quit()
        return ziel_pdf if os.path.exists(ziel_pdf) else None
    except Exception:
        return None


_PS_SKRIPT = (
    "$word = New-Object -ComObject Word.Application;\n"
    "$word.Visible = $false;\n"
    "$doc = $word.Documents.Open('{doc}', $false, $true);\n"
    "$doc.SaveAs2('{ziel}', 17);\n"
    "$doc.Close($false);\n"
    "$word.Quit();\n"
)


def _mit_power_shell(docx_pfad, ziel_pdf):
    """Word-COM über PowerShell (umgeht defekte pywin32-Installationen)."""
    try:
        skript = _PS_SKRIPT.format(
            doc=os.path.abspath(docx_pfad).replace("'", "''"),
            ziel=os.path.abspath(ziel_pdf).replace("'", "''"))
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", skript],
            timeout=90, capture_output=True,
            creationflags=_CREATE_FLAGS)
        return ziel_pdf if os.path.exists(ziel_pdf) else None
    except Exception:
        return None


def _mit_libreoffice(docx_pfad, ziel_pdf):
    """Isoliertes Profil/Ausgabeverzeichnis; alte Ziel-PDF bleibt bei Fehler erhalten.

    Keine Konflikte mit bereits geöffnetem LibreOffice oder parallelen
    Sortware-Fenstern. Erst nach erfolgreicher Konvertierung ersetzt die
    Ausgabe atomar den gewünschten Zielpfad.
    """
    soffice = _libreoffice_exe()
    if not soffice:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="sortware-lo-") as tmpdir:
            from pathlib import Path
            profil = Path(tmpdir) / "profil"
            outdir = Path(tmpdir) / "ausgabe"
            outdir.mkdir()
            result = subprocess.run(
                [soffice, "-env:UserInstallation=" + profil.as_uri(),
                 "--headless", "--nologo", "--nodefault", "--norestore",
                 "--convert-to", "pdf:writer_pdf_Export",
                 "--outdir", str(outdir), os.path.abspath(docx_pfad)],
                timeout=120, capture_output=True, text=True,
                errors="replace", creationflags=_CREATE_FLAGS)
            kandidat = outdir / (Path(docx_pfad).stem + ".pdf")
            if result.returncode != 0 or not kandidat.is_file() or kandidat.stat().st_size == 0:
                import logging
                logging.warning("LibreOffice DOCX-PDF fehlgeschlagen (Code %s): %s %s",
                                result.returncode, result.stdout[-400:],
                                result.stderr[-400:])
                return None
            os.makedirs(os.path.dirname(os.path.abspath(ziel_pdf)), exist_ok=True)
            os.replace(str(kandidat), ziel_pdf)
        return ziel_pdf
    except (OSError, subprocess.TimeoutExpired) as exc:
        import logging
        logging.warning("LibreOffice DOCX-PDF: %s", exc)
        return None


def _mac_word_sandbox_documents():
    """Word-eigener Schreibbereich auf macOS, ohne Grant-Access-Dialog.

    Microsoft Word darf in seinem App-Sandbox-Container Dateien lesen
    und erstellen. Word darf dagegen nicht ohne Nutzerfreigabe in die
    zufälligen /private/var/folders/...-Dateien der Sortware-Vorschau
    schreiben. Wir verwenden ausschließlich den Word-Container.
    """
    return os.path.expanduser(
        "~/Library/Containers/com.microsoft.Word/Data/Documents")


def _mit_mac_word(docx_pfad, ziel_pdf):
    """DOCX auf macOS über Word konvertieren, ohne pro PDF eine Freigabe.

    Eingabe und Ausgabe liegen für Word vorübergehend im eigenen
    Sandbox-Dokumentenordner. Erst nach erfolgreichem AppleScript-Aufruf
    kopiert Sortware die PDF atomar an den gewünschten Zielpfad.
    """
    if not mac_word_verfuegbar():
        return None
    import logging

    # Word muss mindestens einmal gestartet worden sein, damit macOS
    # seinen Sandbox-Container angelegt hat. Diesen nie selbst erzeugen.
    word_docs = _mac_word_sandbox_documents()
    if not os.path.isdir(word_docs):
        logging.warning("Word-Sandbox-Dokumentenordner fehlt: %s. "
                        "Word bitte einmal direkt starten.", word_docs)
        return None

    script = r'''on run argv
    set docxPath to item 1 of argv
    set pdfPath to item 2 of argv
    set docxHFS to (POSIX file docxPath) as text
    set pdfHFS to (POSIX file pdfPath) as text
    tell application id "com.microsoft.Word"
        -- Kein activate: Preview-Konvertierung soll keine Nutzer-App fokussieren.
        set theDoc to open file name docxHFS
        -- Bei fehlendem LibreOffice den neuen Word-Preview-Tab nach Möglichkeit
        -- minimieren (Word unterstützt die Eigenschaft 'collapsed').
        try
            set collapsed of (first window whose name contains "Sortware_Preview_") to true
        end try
        try
            save as theDoc file name pdfHFS file format format PDF
        on error errMsg number errNum
            try
                close theDoc saving no
            end try
            error errMsg number errNum
        end try
        close theDoc saving no
    end tell
end run'''
    try:
        with tempfile.TemporaryDirectory(prefix="Sortware-", dir=word_docs) as job:
            # Unterschiedliche Unterordner für parallele Konvertierungen,
            # beide Dateien bleiben aber in der Word-Sandbox.
            docx_word = os.path.join(job, "Sortware_Preview_" + os.path.basename(job) + ".docx")
            pdf_word = os.path.join(job, "Ergebnis.pdf")
            shutil.copyfile(os.path.abspath(docx_pfad), docx_word)
            result = subprocess.run(
                ["osascript", "-e", script, docx_word, pdf_word],
                timeout=90, capture_output=True, text=True,
                errors="replace")
            if (result.returncode != 0 or not os.path.isfile(pdf_word)
                    or os.path.getsize(pdf_word) == 0):
                logging.warning("Mac Word→PDF AppleScript fehlgeschlagen "
                                "(Code %s): %s", result.returncode,
                                result.stderr[-600:])
                return None

            # Bestehende PDF bleibt auf Fehler unverändert.
            ziel_pdf = os.path.abspath(ziel_pdf)
            ziel_ordner = os.path.dirname(ziel_pdf)
            os.makedirs(ziel_ordner, exist_ok=True)
            fd, staging = tempfile.mkstemp(
                prefix=".sortware-pdf-", suffix=".pdf", dir=ziel_ordner)
            os.close(fd)
            try:
                shutil.copyfile(pdf_word, staging)
                os.replace(staging, ziel_pdf)
            finally:
                if os.path.exists(staging):
                    os.unlink(staging)
            return ziel_pdf
    except (OSError, subprocess.TimeoutExpired) as exc:
        logging.warning("Mac Word→PDF: %s", exc)
    return None
