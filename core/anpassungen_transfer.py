"""Portabler Austausch von Sortware-Anpassungen (ohne Geschäfts- oder TSE-Daten).

Exportiert die vom Benutzer konfigurierbaren Dokumenttypen, Vorlagen,
Layouts, Formulare, Themes, Workflows, Ribbon- und sonstigen UI-Einstellungen
als geprüftes ZIP. Die SQLite-Datenbank wird NIEMALS als Ganzes übertragen.
Ausgestellte Dokumente, Zahlungen, Kontaktdaten, Benutzer, Zugangsdaten und
TSE-Zustände bleiben unberührt.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from core import storage, database

FORMAT = "sortware-anpassungen"
VERSION = 1
MAX_ANZAHL = 4000
MAX_DATEI = 100 * 1024 * 1024
MAX_GESAMT = 500 * 1024 * 1024

# Ausschließlich echte Anpassungsdateien – niemals fachliche Daten oder
# Backend-Zustände (insbesondere keine TSE-Simulation / TSE-Journale).
DOKUMENTE = frozenset({
    "settings", "ui_state", "ui_layout", "dokumenttypen",
    "auftragstypen", "word_layouts", "workflows", "design",
    "mail_vorlagen", "dashboards", "stammdaten_eigenschaften",
    "stammdaten_bereiche", "tabellen_layout", "tabellen_filter",
    "ribbon", "tastatur", "ansichten", "dokument_design",
})
# Selbst definierte Themes sind ebenfalls SQLite-Dokumente.
DOKUMENT_ORDNER = frozenset({"themes"})
DATEI_ORDNER = frozenset({
    "word_templates", "docx_vorlagen", "vorlagen", "themes",
    "templates", "layouts", "dokument_vorlagen",
})
DATEI_ENDUNGEN = frozenset({
    ".docx", ".dotx", ".pdf", ".png", ".jpg", ".jpeg",
    ".webp", ".svg", ".json", ".qss", ".css", ".txt",
})
PORTABEL = "__SORTWARE_PROFIL__/"


def _config_erlaubt(key: str) -> bool:
    teile = key.split("/")
    if len(teile) == 1:
        return key in DOKUMENTE
    return (len(teile) == 2 and teile[0] in DOKUMENT_ORDNER
            and not teile[1].lower().endswith(".json")
            and teile[1] not in ("", ".", ".."))


def _relativ(rel: str) -> PurePosixPath:
    if not isinstance(rel, str) or "\\" in rel or "\x00" in rel:
        raise ValueError("Ungültiger Dateiname im Anpassungsarchiv")
    path = PurePosixPath(rel)
    if (path.is_absolute() or not path.parts or
            any(part in (".", "..", "") for part in rel.split("/")) or
            any(":" in part for part in path.parts)):
        raise ValueError("Unsicherer Archivpfad: " + rel)
    return path


def _datei_erlaubt(rel: str) -> bool:
    try:
        p = _relativ(rel)
    except ValueError:
        return False
    return (len(p.parts) >= 2 and p.parts[0] in DATEI_ORDNER
            and p.suffix.lower() in DATEI_ENDUNGEN
            and all(not part.startswith(".") for part in p.parts))


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pfade_portabel(wert, ursprung: Path):
    """Profilinterne absolute Vorlagenpfade mitnehmen, ohne fremde Pfade
    auf dem Zielrechner zu überschreiben."""
    if isinstance(wert, dict):
        return {k: _pfade_portabel(v, ursprung) for k, v in wert.items()}
    if isinstance(wert, list):
        return [_pfade_portabel(v, ursprung) for v in wert]
    if isinstance(wert, str):
        for sep in (os.sep, "\\", "/"):
            prefix = str(ursprung).rstrip("/\\") + sep
            if wert.startswith(prefix):
                rel = wert[len(prefix):].replace("\\", "/")
                if _datei_erlaubt(rel):
                    return PORTABEL + rel
    return wert


def _pfade_lokal(wert, ziel: Path):
    if isinstance(wert, dict):
        return {k: _pfade_lokal(v, ziel) for k, v in wert.items()}
    if isinstance(wert, list):
        return [_pfade_lokal(v, ziel) for v in wert]
    if isinstance(wert, str) and wert.startswith(PORTABEL):
        rel = wert[len(PORTABEL):]
        if not _datei_erlaubt(rel):
            raise ValueError("Unsichere Vorlagenreferenz")
        return str(ziel.joinpath(*_relativ(rel).parts))
    return wert


def _settings_ohne_tse(daten):
    if not isinstance(daten, dict):
        raise ValueError("Ungültige Einstellungen")
    # TSE-Backend/Controller und seine Simulation werden auch beim
    # Import nicht umkonfiguriert; Secrets niemals übertragen.
    from core.secrets_store import SECRET_NAMES
    return {k: v for k, v in daten.items()
            if k not in SECRET_NAMES and not str(k).lower().startswith("tse_")}


def _konfigurationen(root: Path):
    database.initialize()
    con = database._connection()
    namen = [row[0] for row in con.execute(
        "SELECT path FROM data_documents ORDER BY path")]
    for key in namen:
        if not _config_erlaubt(key):
            continue
        data = storage.load_document(str(root / (key + ".json")), None)
        if data is None:
            continue
        if key == "settings":
            data = _settings_ohne_tse(data)
        yield key, _pfade_portabel(data, root)


def _ressourcen(root: Path):
    for directory in sorted(DATEI_ORDNER):
        basis = root / directory
        if not basis.is_dir() or basis.is_symlink():
            continue
        for pfad in sorted(basis.rglob("*")):
            if not pfad.is_file() or pfad.is_symlink():
                continue
            rel = pfad.relative_to(root).as_posix()
            if _datei_erlaubt(rel):
                yield rel, pfad


def exportieren(ziel: str | Path) -> dict:
    """Paket vollständig erstellen; Ziel erst nach erfolgreicher Prüfung ersetzen."""
    root = Path(storage.data_dir()).resolve()
    dest = Path(ziel).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = list(_konfigurationen(root))
    ressourcen = list(_ressourcen(root))
    if len(rows) + len(ressourcen) > MAX_ANZAHL:
        raise ValueError("Zu viele Vorlagendateien für ein Paket")
    if sum(p.stat().st_size for _, p in ressourcen) > MAX_GESAMT:
        raise ValueError("Die Vorlagendateien überschreiten 500 MB")
    fd, tmp = tempfile.mkstemp(prefix=".sortware-anpassungen-", suffix=".zip", dir=dest.parent)
    os.close(fd)
    try:
        eintraege = {}
        with ZipFile(tmp, "w", ZIP_DEFLATED) as z:
            for key, value in rows:
                path = f"konfiguration/{key}.json"
                content = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")
                z.writestr(path, content)
                eintraege[path] = _hash(content)
            for relative, quellpfad in ressourcen:
                if quellpfad.stat().st_size > MAX_DATEI:
                    raise ValueError("Vorlagendatei überschreitet 100 MB: " + relative)
                content = quellpfad.read_bytes()
                path = f"dateien/{relative}"
                z.writestr(path, content)
                eintraege[path] = _hash(content)
            manifest = {"format": FORMAT, "version": VERSION,
                        "erstellt_utc": datetime.now(timezone.utc).isoformat(),
                        "konfigurationen": len(rows), "vorlagendateien": len(ressourcen),
                        "eintraege_sha256": eintraege,
                        "hinweis": "Keine ausgestellten Belege, persönlichen Geschäftsdaten, Secrets oder TSE-Zustände"}
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        pruefen(tmp)
        os.replace(tmp, dest)
        return {"konfigurationen": len(rows), "vorlagendateien": len(ressourcen),
                "pfad": str(dest)}
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def pruefen(quelle: str | Path) -> dict:
    """Strukturelle Prüfung und SHA-256 jedes Eintrags vor dem Import."""
    with ZipFile(quelle) as z:
        namen = z.namelist()
        if len(namen) > MAX_ANZAHL + 1 or len(namen) != len(set(namen)):
            raise ValueError("Ungültige oder doppelte Archiveinträge")
        if "manifest.json" not in namen:
            raise ValueError("Kein Sortware-Anpassungspaket (manifest.json fehlt)")
        meta_info = z.getinfo("manifest.json")
        if meta_info.file_size > 1024 * 1024:
            raise ValueError("Manifest zu groß")
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
            raise ValueError("Inkompatibles Anpassungspaket")
        hashes = manifest.get("eintraege_sha256")
        if not isinstance(hashes, dict) or set(namen) != set(hashes) | {"manifest.json"}:
            raise ValueError("Paket enthält nicht deklarierte oder fehlende Dateien")
        total = 0
        for name in namen:
            if name == "manifest.json":
                continue
            rel = _relativ(name)
            if rel.parts[0] == "konfiguration":
                key = "/".join(rel.parts[1:])
                if not key.endswith(".json") or not _config_erlaubt(key[:-5]):
                    raise ValueError("Unzulässige Konfiguration: " + name)
            elif rel.parts[0] == "dateien":
                if not _datei_erlaubt("/".join(rel.parts[1:])):
                    raise ValueError("Unzulässige Vorlagendatei: " + name)
            else:
                raise ValueError("Unbekannter Archivbereich: " + name)
            info = z.getinfo(name)
            if info.is_dir() or info.file_size > MAX_DATEI:
                raise ValueError("Ungültige Eintragsgröße: " + name)
            total += info.file_size
            if total > MAX_GESAMT:
                raise ValueError("Archiv ist zu groß")
            if _hash(z.read(name)) != hashes[name]:
                raise ValueError("Prüfsumme stimmt nicht: " + name)
            if rel.parts[0] == "konfiguration":
                json.loads(z.read(name))
        return {"konfigurationen": manifest.get("konfigurationen", 0),
                "vorlagendateien": manifest.get("vorlagendateien", 0),
                "erstellt_utc": manifest.get("erstellt_utc", "")}


def importieren(quelle: str | Path) -> dict:
    """Validiert, sichert den bisherigen Stand und schreibt transaktional.

    Im Fehlerfall werden geänderte Vorlagendateien zurückgestellt und
    die DB-Transaktion verworfen. Fremde Geschäftsdaten werden nie berührt.
    """
    pruefen(quelle)
    root = Path(storage.data_dir()).resolve()
    with ZipFile(quelle) as z:
        configs = {}
        files = {}
        for name in z.namelist():
            if name.startswith("konfiguration/"):
                key = name[len("konfiguration/"):-5]
                data = json.loads(z.read(name))
                if key == "settings":
                    data = _settings_ohne_tse(data)
                configs[key] = _pfade_lokal(data, root)
            elif name.startswith("dateien/"):
                relative = name[len("dateien/"):]
                files[relative] = z.read(name)

    # Vor Überschreiben immer ein eigenes, wieder importierbares Backup.
    # Das Backup liegt außerhalb der erlaubten Ressourcenordner und wird
    # daher nicht versehentlich in spätere Pakete übernommen.
    backup_dir = root / "anpassungen_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / ("vor_import_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f") + ".zip")
    exportieren(backup)

    with tempfile.TemporaryDirectory(prefix="sortware-anpassungen-") as tmp:
        cache = Path(tmp)
        # Alle Dateien vor dem ersten Commit sicher vorbereiten.
        originals = {}
        for relative, content in files.items():
            parts = _relativ(relative).parts
            dest = root.joinpath(*parts)
            if not dest.resolve().is_relative_to(root):
                raise ValueError("Vorlagendatei außerhalb des Datenprofils")
            if dest.exists() and not dest.is_file():
                raise ValueError("Ziel ist keine Datei: " + relative)
            if dest.is_symlink():
                raise ValueError("Symbolische Links sind nicht zulässig")
            originals[dest] = dest.read_bytes() if dest.exists() else None
        kopiert = []
        try:
            with storage.transaction():
                for relative, content in files.items():
                    dest = root.joinpath(*_relativ(relative).parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp_name = tempfile.mkstemp(prefix=".anpassungen-", dir=dest.parent)
                    try:
                        with os.fdopen(fd, "wb") as handle:
                            handle.write(content)
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(temp_name, dest)
                    finally:
                        if os.path.exists(temp_name):
                            os.unlink(temp_name)
                    kopiert.append(dest)
                for key, data in configs.items():
                    path = root / (key + ".json")
                    if key == "settings":
                        previous = storage.load_document(str(path), {})
                        if not isinstance(previous, dict):
                            previous = {}
                        # TSE-Konfiguration und Keyring-Secrets explizit
                        # unverändert lassen; alte Reiseauftragsarten entfernen.
                        previous.update(data)
                        previous["auftragsarten"] = [
                            a for a in previous.get("auftragsarten", [])
                            if a not in ("Reiseplanung", "Reiseauftrag")]
                        data = previous
                    storage.save_document(str(path), data)
        except BaseException:
            for dest in reversed(kopiert):
                original = originals[dest]
                if original is None:
                    dest.unlink(missing_ok=True)
                else:
                    dest.write_bytes(original)
            raise
    try:
        from core.doktypen import cache_leeren
        cache_leeren()
    except ImportError:
        pass
    return {"konfigurationen": len(configs), "vorlagendateien": len(files),
            "sicherung": str(backup)}
