"""Datei- und SQLite-Sicherungen für den separat gestarteten Update-Worker."""

from contextlib import closing
import filecmp
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

if __package__:
    from .profilsperre import DATEINAME
else:
    from profilsperre import DATEINAME


def atomar_schreiben(ziel, daten):
    with tempfile.NamedTemporaryFile(dir=ziel.parent, prefix=".felxi-update-", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(daten)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, ziel)
    finally:
        temp.unlink(missing_ok=True)


def atomar_kopieren(quelle, ziel):
    ziel.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=ziel.parent, prefix=".felxi-update-")
    os.close(fd)
    temp = Path(name)
    try:
        shutil.copy2(quelle, temp)
        os.replace(temp, ziel)
    finally:
        temp.unlink(missing_ok=True)


def sichere_datei(root, name):
    """Prüft auch Verzeichnis-Symlinks und Windows-Junctions."""
    relativ = Path(name)
    if relativ.is_absolute() or relativ.drive or ".." in relativ.parts or not relativ.parts:
        raise ValueError(f"Unzulässiger Updatepfad: {name}")
    ziel = root / relativ
    if ziel.resolve() != ziel:
        raise ValueError(f"Umgeleiteter Updatepfad: {name}")
    return ziel


def _fehler(exc):
    raise exc


def _dateien(root, auslassen=()):
    if not root.exists():
        return
    for basis, ordner, dateien in os.walk(root, onerror=_fehler):
        basis = Path(basis)
        ordner[:] = sorted(n for n in ordner if (basis / n).resolve() == basis / n
                           and basis / n not in auslassen)
        for name in sorted(dateien):
            if name == DATEINAME:
                continue
            pfad = basis / name
            if pfad.is_file() and pfad.resolve() == pfad and pfad not in auslassen:
                yield pfad.relative_to(root).as_posix(), pfad


def _sqlite_datei(pfad):
    with pfad.open("rb") as stream:
        return stream.read(16) == b"SQLite format 3\0"


def _sqlite_kopieren(quelle, ziel):
    ziel.parent.mkdir(parents=True, exist_ok=True)
    letzte_seite = time.monotonic()

    def fortschritt(status, _rest, _gesamt):
        nonlocal letzte_seite
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            if time.monotonic() - letzte_seite > 10:
                raise RuntimeError(f"SQLite-Datei ist für die Sicherung gesperrt: {quelle}")
        else:
            letzte_seite = time.monotonic()

    with closing(sqlite3.connect(quelle.as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
        with closing(sqlite3.connect(ziel, timeout=5)) as dst:
            src.backup(dst, pages=128, progress=fortschritt)
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError(f"SQLite-Sicherung fehlerhaft: {quelle}")


def _neben_dateien(datenbanken):
    return {f"{name}{suffix}" for name in datenbanken for suffix in ("-wal", "-shm", "-journal")}


def _profilwurzeln(pfade, root, work):
    wurzeln = []
    for pfad in sorted({Path(p).resolve() for p in pfade}, key=lambda p: len(p.parts)):
        if pfad == pfad.parent or root.is_relative_to(pfad) or work.is_relative_to(pfad):
            raise ValueError(f"Uneindeutiges Update-Datenverzeichnis: {pfad}")
        if not any(pfad.is_relative_to(alt) for alt in wurzeln):
            wurzeln.append(pfad)
    return wurzeln


def erstellen(work, root, plan, report):
    programmpfade = set(plan["files"])
    retired = dict(plan.get("retire_selected", {}))
    programmpfade.update(retired)
    # Diese beiden Stammdateien kann die Startbestätigung aus einem
    # kompatiblen ZIP nachziehen, obwohl sie dort einen anderen Pfad haben.
    if "core/release_payload/README.md" in programmpfade:
        programmpfade.add("README.md")
    if "core/release_payload/requirements-browser.txt" in programmpfade:
        programmpfade.add("requirements-browser.txt")
    programm = sorted(programmpfade)
    programmbestand = [name for name in programm if sichere_datei(root, name).is_file()]

    profile = []
    auslassen = {work, root}
    bytes_noetig = sum((root / name).stat().st_size for name in programmbestand)
    for profil in _profilwurzeln(plan.get("data_dirs", ()), root, work):
        gefunden = dict(_dateien(profil, auslassen))
        datenbanken = [name for name, datei in gefunden.items() if _sqlite_datei(datei)]
        dateien = sorted(gefunden.keys() - _neben_dateien(datenbanken))
        bytes_noetig += sum(datei.stat().st_size for datei in gefunden.values())
        profile.append({"pfad": str(profil), "dateien": dateien, "sqlite": datenbanken})
    if shutil.disk_usage(work).free < bytes_noetig:
        raise RuntimeError("Zu wenig Speicherplatz für die vollständige Update-Sicherung")

    for name in programmbestand:
        dest = work / "backup" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, dest)
    for nummer, profil in enumerate(profile, 1):
        quelle = Path(profil["pfad"])
        ziel = work / "profiles" / str(nummer)
        for name in profil["dateien"]:
            if name in profil["sqlite"]:
                _sqlite_kopieren(quelle / name, ziel / name)
            else:
                (ziel / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(quelle / name, ziel / name)
        report("Datenprofil sichern", nummer, len(profile), str(quelle))
    bestand = {"programm": programm, "programmbestand": programmbestand, "profile": profile, "retired": retired}
    atomar_schreiben(work / "rollback.json", json.dumps(bestand).encode("utf-8"))
    return bestand


def wiederherstellen(work, root, bestand, report):
    fehler = []
    for name in bestand["programm"]:
        try:
            ziel = sichere_datei(root, name)
            if name in bestand.get("retired", {}):
                # If an untouched or externally modified historical file
                # is still present, never overwrite it during rollback.
                if not ziel.exists() and name in bestand["programmbestand"]:
                    atomar_kopieren(work / "backup" / name, ziel)
            elif name in bestand["programmbestand"]:
                atomar_kopieren(work / "backup" / name, ziel)
            else:
                ziel.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            fehler.append(f"{name}: {exc}")
    for nummer, profil in enumerate(bestand["profile"], 1):
        pfad = Path(profil["pfad"])
        try:
            vorhandene = dict(_dateien(pfad, {work, root}))
        except OSError as exc:
            fehler.append(str(exc))
            vorhandene = {}
        erwartete = set(profil["dateien"])
        neben_dateien = _neben_dateien(profil["sqlite"])
        for name in sorted(erwartete | (vorhandene.keys() - neben_dateien)):
            try:
                ziel = sichere_datei(pfad, name)
                if name not in erwartete:
                    # Neue Profildateien bleiben zur Prüfung erhalten, ohne
                    # beim nächsten Start die alte Installation zu verändern.
                    auffang = work / "new-profile-files" / str(nummer) / name
                    atomar_kopieren(ziel, auffang)
                    ziel.unlink()
                    continue
                quelle = work / "profiles" / str(nummer) / name
                if name in profil["sqlite"]:
                    # Nach dem Prozessende darf weder eine defekte Zieldatei
                    # noch ihr altes WAL in die gesicherte DB einfließen.
                    for nebenpfad in _neben_dateien((name,)):
                        sichere_datei(pfad, nebenpfad).unlink(missing_ok=True)
                    atomar_kopieren(quelle, ziel)
                elif not ziel.exists() or not filecmp.cmp(quelle, ziel, shallow=False):
                    atomar_kopieren(quelle, ziel)
            except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
                fehler.append(f"{pfad / name}: {exc}")
        report("Datenprofil wiederherstellen", nummer, len(bestand["profile"]), str(pfad))
    if fehler:
        raise RuntimeError("Wiederherstellung unvollständig:\n" + "\n".join(fehler))
