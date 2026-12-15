"""Bearbeitbare DOCX explizit im Textverarbeitungsprogramm öffnen.

Nicht app._open_file verwenden: das schluckt Startfehler und wählt auf macOS
nur den Standardhandler statt Microsoft Word aus.
"""
import os
import subprocess
import sys


def in_word_oeffnen(pfad):
    docx = os.path.abspath(os.fspath(pfad))
    if not os.path.isfile(docx):
        raise FileNotFoundError(f"Word-Vorlage nicht gefunden: {docx}")
    if not docx.lower().endswith(".docx"):
        raise ValueError("Nur DOCX-Vorlagen können in Word geöffnet werden.")
    if sys.platform == "darwin":
        # Bundle-ID statt Finder-Standardapp. Keine Shell/Quotes nötig.
        try:
            proc = subprocess.run(
                ["open", "-b", "com.microsoft.Word", docx],
                capture_output=True, text=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Microsoft Word konnte nicht gestartet werden: " + str(exc)) from exc
        if proc.returncode != 0:
            raise RuntimeError(
                "Microsoft Word wurde nicht geöffnet. Bitte Microsoft Word in "
                "Programme installieren und einmal starten.\n" +
                (proc.stderr.strip() or proc.stdout.strip() or
                 "macOS konnte die Anwendung nicht starten."))
        return docx
    if sys.platform == "win32":
        os.startfile(docx)  # noqa: S606 – lokal bearbeitbare Vorlage
        return docx
    # Linux: Word ist nicht verfügbar, Desktop-Standardhandler für DOCX.
    try:
        subprocess.Popen(["xdg-open", docx], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise RuntimeError("DOCX konnte nicht geöffnet werden: " + str(exc)) from exc
    return docx
