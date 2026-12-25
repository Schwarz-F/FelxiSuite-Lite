#!/usr/bin/env python3
"""Lokaler macOS-Funktionscheck vor produktiver Inbetriebnahme.

Ausführung auf dem Ziel-Mac: python3 tools/check_macos.py
Keine Änderungen am Datenbestand oder an Drucker-Konfigurationen.
"""
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGES = ("PySide6", "PySide6.QtPrintSupport", "PySide6.QtWebEngineWidgets", "docx",
            "reportlab", "pymupdf", "PIL", "openpyxl", "keyring", "ldap3",
            "objc", "AppKit", "Vision", "playwright", "truststore", "certifi")


def check(platform_name=None, which=None, spec=None):
    name = platform_name or platform.system()
    which = which or shutil.which
    spec = spec or importlib.util.find_spec
    results = []
    results.append(("macOS", name == "Darwin", f"Erkannt: {name}"))
    for package in PACKAGES:
        try:
            present = spec(package) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            present = False
        results.append((package, present, "Python-Abhängigkeit"))
    if name == "Darwin":
        try:
            from AppKit import NSVisualEffectView, NSWorkspace
            supported = hasattr(NSVisualEffectView, "setBlendingMode_")
            reduced = NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
            detail = "Native AppKit-Materialien vorhanden; " + ("System reduziert Transparenz" if reduced else "native GUI-Abnahme separat")
        except Exception as exc:
            supported, detail = False, f"Cocoa-Glas nicht verfügbar: {type(exc).__name__}"
        results.append(("AeroUI Cocoa-Fähigkeit", supported, detail))
    if name == "Darwin" and sys.platform == "darwin":
        try:
            import json
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from core import aerion_runtime
            path = aerion_runtime.prepare_macos(aerion_runtime.executable())
            reply = subprocess.run([str(path)], input=b'{"protocol":1,"op":"hello"}',
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   timeout=8, check=True)
            info = json.loads(reply.stdout)
            data = info.get("data") or {}
            ok = (info.get("ok") is True and data.get("protocol") == 1
                  and data.get("upstream") == aerion_runtime.UPSTREAM
                  and data.get("goos", "darwin") == "darwin"
                  and data.get("goarch", aerion_runtime.mac_arch()) == aerion_runtime.mac_arch())
            results.append(("Aerion-Mailkern", ok, f"Native Architektur {aerion_runtime.mac_arch()}; IPC-Protokoll 1"))
        except (ValueError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
            results.append(("Aerion-Mailkern", False, f"Backend nicht startfähig: {type(exc).__name__}"))
    # Unterschiedliche Qt/PySide-WebEngine-Builds können erst beim
    # Erzeugen der nativen Browseransicht abstürzen. Versionen ohne
    # Initialisierung von Chromium aus den Paketmetadaten lesen.
    try:
        from importlib.metadata import version
        qt_ver = version('PySide6')
        web_ver = version('PySide6-WebEngine')
        compatible = qt_ver == web_ver
        detail = f'PySide6 {qt_ver} / PySide6-WebEngine {web_ver}'
    except Exception as exc:
        compatible, detail = False, f'Versionsprüfung nicht möglich: {exc}'
    results.append(('QtWebEngine-Versionen', compatible, detail))
    # Seit R62 ist PyMuPDF der bevorzugte Viewer auf macOS. QtPdf ist
    # nur noch ein optionaler Renderer, nicht mehr Voraussetzung.
    try:
        pdf_backend = (spec("pymupdf") is not None or
                       spec("PySide6.QtPdf") is not None)
    except (ImportError, ModuleNotFoundError, ValueError):
        pdf_backend = False
    results.append(("PDF-Vorschau-Renderer", pdf_backend,
                    "PyMuPDF bevorzugt; QtPdf nur als Fallback"))
    soffice = which("soffice") or (
        "/Applications/LibreOffice.app/Contents/MacOS/soffice"
        if Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").is_file() else None)
    word = any(Path(p).is_dir() for p in (
        "/Applications/Microsoft Word.app",
        str(Path.home() / "Applications" / "Microsoft Word.app"),
    )) and bool(which("osascript"))
    results.append(("Word-DOCX→PDF-Konverter", bool(soffice or word),
                    ("LibreOffice vorhanden" if soffice else
                     "Microsoft Word per AppleScript vorhanden" if word else
                     "LibreOffice unter /Applications installieren oder Microsoft Word verwenden")))
    results.append(("Apple Vision OCR", spec("Vision") is not None,
                    "macOS-eigene OCR, keine Tesseract/Homebrew-Installation erforderlich"))
    results.append(("Chromium-Browser", True,
                    "Wird beim ersten benötigten Reiseangebotsabruf automatisch im Benutzerprofil eingerichtet"))
    results.append(("CUPS / lp", bool(which("lp")), "PDF-Druck und Druckerwarteschlange"))
    results.append(("open", bool(which("open")), "Dateien und E-Mail-Entwürfe öffnen"))
    return results


def main():
    if platform.system() != "Darwin":
        print("Dieser Check muss auf einem Mac ausgeführt werden.")
        return 2
    fails = 0
    for label, ok, detail in check():
        print(("[OK]" if ok else "[FEHLT]") + f" {label} — {detail}")
        if not ok and label != "Word-DOCX→PDF-Konverter":
            fails += 1
    print("\nHinweis: Dies ersetzt KEINEN echten Test von Login, Word-Vorschau, "
          "Kassenbondruck, PDF-Druck und Zahlungsanbieter auf macOS.")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
