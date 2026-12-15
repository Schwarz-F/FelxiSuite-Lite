"""Begrenzte lokale Zwischendateien fuer die Word-Vorschau.

Nur selbst erzeugte DOCX-Dateien im uebergebenen Temp-Verzeichnis
werden entfernt. Gerade konvertierte oder vorgemerkte Dateien bleiben
unbedingt erhalten; Belege, Word-Originale und PDF-Caches sind tabu.
"""
from __future__ import annotations

from pathlib import Path
from stat import S_ISREG


def docx_vorschauen_begrenzen(verzeichnis, *, behalten=(), maximal=12):
    """Begrenzt die Zahl alter Vorschau-DOCX ohne laufende Jobs anzufassen.

    Rueckgabe: Anzahl erfolgreich geloeschter Dateien. Fuer gesperrte Dateien
    (z.B. von Word unter Windows) wird der Fehler bewusst ignoriert.
    """
    if not verzeichnis:
        return 0
    basis = Path(verzeichnis)
    if not basis.is_dir():
        return 0
    geschuetzt = {str(Path(p).absolute()) for p in behalten if p}
    try:
        eintraege = list(basis.iterdir())
    except OSError:
        return 0
    dateien = []
    for eintrag in eintraege:
        if eintrag.suffix.lower() != '.docx':
            continue
        try:
            # Nur EIN Dateisystemzugriff pro Eintrag: Path.is_file() kann je
            # nach Python-Version intern erneut stat() ausloesen. Bei einer
            # zeitgleich geloeschten Datei wird nur dieser Eintrag uebersprungen.
            info = eintrag.stat()
            if S_ISREG(info.st_mode):
                dateien.append((info.st_mtime_ns, eintrag.name, eintrag))
        except OSError:
            continue
    dateien.sort(key=lambda zeile: (zeile[0], zeile[1]), reverse=True)
    geloescht = 0
    # Geschuetzte Jobs zaehlen nicht zum Limit: sie duerfen nie weichen.
    freie = [p for _, _, p in dateien if str(p.absolute()) not in geschuetzt]
    for pfad in freie[max(0, int(maximal)):]:
        try:
            pfad.unlink()
            geloescht += 1
        except OSError:
            pass
    return geloescht
