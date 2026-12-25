"""Prüfung und Vorbereitung lokaler FelxiSuite-Updatepakete."""

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from core import github_updates as gh, update_retirement
from core.update_signatur import manifest_verifizieren

MANIFEST = "felxisuite-update.json"
MAX_PAKET = 300 * 1024 * 1024
MAX_MANIFEST = 2 * 1024 * 1024
_RESERVIERT = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])",
                         re.IGNORECASE)


def downloads():
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Downloads"


def file_hash(path):
    with open(path, "rb") as stream:
        return _hash_stream(stream)


def _hash_stream(stream, output=None):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(65536), b""):
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return digest.hexdigest()


def _json_objekt(paare):
    ergebnis = {}
    for key, value in paare:
        if key in ergebnis:
            raise ValueError("Manifest enthält einen doppelten Schlüssel")
        ergebnis[key] = value
    return ergebnis


def _datei_pruefen(info):
    dateiart = stat.S_IFMT(info.external_attr >> 16)
    if info.is_dir() or dateiart not in (0, stat.S_IFREG) or info.flag_bits & 1:
        raise ValueError("Paket enthält einen unzulässigen Dateieintrag")


def _manifest(archiv, *, pruefschluessel=None, basisversion=None):
    entries = archiv.infolist()
    if len(entries) > 16000 or sum(i.file_size for i in entries) > MAX_PAKET:
        raise ValueError("Updatepaket ist zu groß")
    by_name = {}
    for entry in entries:
        name = entry.filename.casefold()
        if name in by_name:
            raise ValueError("Updatepaket enthält doppelte Dateinamen")
        by_name[name] = entry
        _datei_pruefen(entry)

    manifest = by_name.get(MANIFEST)
    if not manifest or manifest.filename != MANIFEST or manifest.file_size > MAX_MANIFEST:
        raise ValueError("Update-Manifest fehlt oder ist zu groß")
    daten = json.loads(archiv.read(manifest), object_pairs_hook=_json_objekt)
    if not isinstance(daten, dict) or daten.get("product") != "FelxiSuite-Lite":
        raise ValueError("Paket gehört nicht zu FelxiSuite Lite")
    manifest_verifizieren(daten, pruefschluessel)
    basis = gh.version(basisversion or gh.VERSION)
    if gh.version(daten.get("version")) <= basis:
        raise ValueError("Keine neuere FelxiSuite-Version")
    if basis < gh.version(daten.get("minimum_version")):
        raise ValueError("Basisversion zu alt")
    files = daten.get("files")
    if not isinstance(files, dict) or not files or MANIFEST in files:
        raise ValueError("Ungültige Dateiliste im Update-Manifest")
    if set(files) | {MANIFEST} != {entry.filename for entry in entries}:
        raise ValueError("Paketinhalt stimmt nicht mit dem Manifest überein")
    if not isinstance(daten.get("notes", ""), str):
        raise ValueError("Patch Notes müssen als Text vorliegen")
    for name, digest in files.items():
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or path.as_posix() != name
                or ".." in path.parts or not gh.allowed(path)):
            raise ValueError("Unzulässiger Updatepfad")
        for part in path.parts:
            if (part.endswith((".", " "))
                    or _RESERVIERT.fullmatch(part.split(".", 1)[0].rstrip())
                    or any(ord(char) < 32 or char in '<>:"\\|?*' for char in part)):
                raise ValueError("Unzulässiger Dateiname im Updatepaket")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Ungültige SHA-256-Angabe im Manifest")
    update_retirement.validate(daten.get("retired", {}), files, allowed=gh.allowed)
    return daten


def _pruefen_und_kopieren(archiv, daten, ziel=None):
    for name, digest in daten["files"].items():
        with archiv.open(name) as stream:
            if ziel is None:
                ermittelt = _hash_stream(stream)
            else:
                datei = ziel / name
                datei.parent.mkdir(parents=True, exist_ok=True)
                with datei.open("xb") as output:
                    ermittelt = _hash_stream(stream, output)
        if ermittelt != digest:
            raise ValueError(f"Prüfsumme ungültig: {name}")


def inspect(path, *, pruefschluessel=None, basisversion=None):
    if Path(path).stat().st_size > MAX_PAKET:
        raise ValueError("Updatepaket ist zu groß")
    with zipfile.ZipFile(path) as archiv:
        daten = _manifest(archiv, pruefschluessel=pruefschluessel, basisversion=basisversion)
        _pruefen_und_kopieren(archiv, daten)
        return daten


def discover():
    found = []
    for path in downloads().glob("*.zip"):
        try:
            found.append((inspect(path), path))
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            if path.name.startswith("FelxiSuite"):
                logging.getLogger(__name__).debug("Patch %s: %s", path.name, exc)
    return max(found, key=lambda x: gh.version(x[0]["version"]), default=None)


def prepare(path, erwartet=None, *, installationsordner=None, basisversion=None,
            datenprofile=None, programm_pid=None):
    from core.storage import DEFAULT_DATA_DIR, data_dir

    path = Path(path).absolute()
    root = Path(installationsordner or gh.ROOT).resolve()
    profile = list(datenprofile) if datenprofile is not None else [data_dir(), DEFAULT_DATA_DIR]
    profile = [str(Path(pfad).resolve()) for pfad in profile]
    arbeitsbasis = root / ".felxi-updates"
    if arbeitsbasis.resolve() != arbeitsbasis:
        raise ValueError("Das Update-Arbeitsverzeichnis darf nicht umgeleitet sein.")
    arbeitsbasis.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="update-", dir=arbeitsbasis))
    try:
        # Der Snapshot bindet das Manifest, die entpackten Dateien und den
        # späteren Löschabgleich an genau dieselben Archivbytes.
        snapshot = work / "update.zip"
        with path.open("rb") as source, snapshot.open("xb") as output:
            if os.fstat(source.fileno()).st_size > MAX_PAKET:
                raise ValueError("Updatepaket ist zu groß")
            archive_hash = _hash_stream(source, output)
        with zipfile.ZipFile(snapshot) as archiv:
            daten = _manifest(archiv, basisversion=basisversion)
            if erwartet is not None and daten != erwartet:
                raise ValueError("Updatepaket wurde seit der Bestätigung verändert")
            _pruefen_und_kopieren(archiv, daten, work / "payload")
        snapshot.unlink()
        shutil.copy2(Path(__file__).with_name("update_worker.py"), work / "worker.py")
        shutil.copy2(Path(__file__).with_name("update_sicherung.py"), work / "update_sicherung.py")
        shutil.copy2(Path(__file__).with_name("update_signatur.py"), work / "update_signatur.py")
        shutil.copy2(Path(__file__).with_name("update_retirement.py"), work / "update_retirement.py")
        shutil.copy2(Path(__file__).with_name("profilsperre.py"), work / "profilsperre.py")
        (work / "signed-manifest.json").write_text(json.dumps(daten), encoding="utf-8")
        plan = {
            "root": str(root), "data_dirs": sorted(set(profile)),
            "active_data_dir": profile[0] if profile else None, "journal_version": 1,
            "files": list(daten["files"]), "file_hashes": daten["files"],
            "retired": daten.get("retired", {}),
            "pid": os.getpid() if programm_pid is None else programm_pid, "python": sys.executable,
            "version": daten["version"], "notes": daten.get("notes", ""),
            "archive": str(path), "archive_hash": archive_hash,
            "downloads": str(downloads().resolve()),
        }
        (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    except BaseException:
        shutil.rmtree(work)
        raise
    return work


def launch(work):
    subprocess.Popen([sys.executable, str(work / "worker.py"), str(work)],
                     cwd=str(gh.ROOT), start_new_session=True)


def bestaetige_start(marker, dialog):
    """Prüft die migrierte aktive Datenbank und Kernimporte beim sichtbaren Login."""
    import sqlite3
    from contextlib import closing

    from app import BelegApp
    from core import database
    from core.release_readme import installiere_patch_dokumentation

    marker = Path(marker)
    plan = json.loads((marker.parent / "plan.json").read_text(encoding="utf-8"))
    if plan["version"] != gh.VERSION or not dialog.isVisible():
        raise RuntimeError("Update-Startprüfung läuft in einem unerwarteten Zustand")
    if not callable(BelegApp) or database.migration_required():
        raise RuntimeError("Kernmodule oder Datenbank wurden nicht initialisiert")
    database.initialize()
    db = Path(database.db_path()).resolve()
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite-Integritätsprüfung fehlgeschlagen")
        if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("SQLite enthält ungültige Datenverknüpfungen")
        for query in ("SELECT 1 FROM documents LIMIT 0", "SELECT 1 FROM products LIMIT 0",
                      "SELECT 1 FROM customers LIMIT 0"):
            conn.execute(query)
    if "root" in plan:
        try:
            installiere_patch_dokumentation(plan["root"], plan.get("files", ()), gh.VERSION)
        except (OSError, ValueError):
            logging.getLogger(__name__).exception("Update-Dokumentation konnte nicht übernommen werden")
    marker.touch(exist_ok=False)
