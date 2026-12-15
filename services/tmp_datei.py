"""Stabile Temp-Dateinamen für Belege.

Statt tempfile.mkstemp (das Kauderwelsch wie 'Brief_BR-0035_k_n9eiaa'
anhängt) erhält der Beleg einen sprechenden, stabilen Namen:
'Brief_BR-0035.docx' / 'Rechnung_R-000042.pdf'. Ist der Name im
Temp-Verzeichnis belegt (z. B. von einem früheren Öffnen desselben
Belegs), wird er überschrieben; nur wenn die Datei gerade gesperrt ist
(Word hält sie offen), weicht der Name auf '-2', '-3', … aus.
"""
import os
import tempfile


def _safe_name(typ, nummer):
    name = f"{typ}_{nummer}".strip()
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "-")
    name = name.replace(" ", "_")
    # Doppelte/abschließende Bindestriche aufräumen
    while "--" in name:
        name = name.replace("--", "-")
    return (name.strip("-") or "Beleg")


def beleg_temp_datei(typ, nummer, suffix):
    """Freien Temp-Pfad 'Typ_Nummer.suffix' liefern (erzeugt die Datei
    bereits, damit keine Race-Lücke bleibt)."""
    safe = _safe_name(typ, nummer)
    basis = os.path.join(tempfile.gettempdir(), safe + suffix)
    pfad, i = basis, 2
    while True:
        try:
            # O_BINARY existiert nur auf Windows. Auf macOS/Linux sind
            # Dateien bereits byteorientiert; dort ist das Flag 0.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = os.open(pfad, flags, 0o600)
            os.close(fd)
            return pfad
        except FileExistsError:
            try:
                os.remove(pfad)          # alter Export desselben Belegs
                continue
            except OSError:
                pfad = os.path.join(tempfile.gettempdir(),
                                    f"{safe}-{i}{suffix}")
                i += 1
        except OSError:
            # Bei tatsächlichem Datei-/Berechtigungsfehler alternativen
            # Temp-Namen wählen; fehlendes O_BINARY ist kein Fehler mehr.
            fd, pfad = tempfile.mkstemp(prefix=f"{safe}_", suffix=suffix)
            os.close(fd)
            return pfad
