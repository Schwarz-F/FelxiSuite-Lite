"""Sichere, vom Benutzer explizit gestartete Aktualisierung von System-DOCX.

Bewusst getrennt vom bisherigen »Zurücksetzen«:
* vor einer Änderung Sicherungsarchiv erzeugen;
* tatsächlich vorrangige Word-Typvorlagen erkennen;
* anschließend die aktuelle mitgelieferte Systemvorlage ins Datenprofil übernehmen;
* keine originalen externen/alten DOCX-Dateien löschen.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile


def _fingerprint(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def systemvorlage_status(name):
    """Nur lesende Prüfung; überschriebene Vorlage / Typzuordnungen erkennen."""
    from core.storage import data_dir
    from documents.layouts import KNOWN_VORLAGEN, _SYSTEM_VORLAGEN
    from core.doktypen import load_doktypen

    if name not in KNOWN_VORLAGEN:
        raise ValueError("Für eigene Vorlagen gibt es keine mitgelieferte Systemversion.")
    safe = re.sub(r"[^\w-]+", "_", str(name)).strip("_")
    system = Path(_SYSTEM_VORLAGEN) / (safe + ".docx")
    if not system.is_file():
        raise FileNotFoundError(f"Mitgelieferte Word-Vorlage fehlt: {name}")
    override = Path(data_dir()) / "word_templates" / "layouts" / (safe + ".docx")
    typ_zuordnungen = {}
    for typ, cfg in load_doktypen().items():
        if not isinstance(cfg, dict):
            continue
        if cfg.get("pdf_engine", "word") != "word" or cfg.get("word_layout") != name:
            continue
        alt = str(cfg.get("docx_vorlage") or "").strip()
        if alt:
            typ_zuordnungen[typ] = alt

    override_abweichend = override.is_file() and _fingerprint(override) != _fingerprint(system)
    return {
        "name": name,
        "system": str(system),
        "datenkopie": str(override),
        "datenkopie_abweichend": override_abweichend,
        "vorhandene_datenkopie": override.is_file(),
        "typ_zuordnungen": typ_zuordnungen,
        "aktuell": not override_abweichend and not typ_zuordnungen,
    }


def systemvorlage_aktualisieren(name):
    """Aktualisierung nach expliziter UI-Bestätigung, gibt Sicherungspfad zurück.

    Beim ersten Anwenden werden die vom System bevorzugten, alten Typ-DOCX-
    Zuordnungen gelöscht (nicht die Dateien). Vorher erhält der Benutzer eine
    Sicherung als ZIP inklusive Zuordnungsmetadaten.
    """
    from core.storage import data_dir
    from core.doktypen import load_doktypen, save_doktypen

    status = systemvorlage_status(name)
    if status["aktuell"]:
        return {"aktualisiert": False, "sicherung": "", "typen": []}

    root = Path(data_dir())
    system = Path(status["system"])
    override = Path(status["datenkopie"])
    original_typen = load_doktypen()
    typen = {k: dict(v) if isinstance(v, dict) else v for k, v in original_typen.items()}
    ids = list(status["typ_zuordnungen"])

    backup_dir = root / "vorlagen_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    zeit = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup = backup_dir / f"{name}_{zeit}.zip"
    # Backup auch von Typ-Vorlagen außerhalb des Datenprofils. Externe
    # Quelldateien werden niemals geändert oder gelöscht.
    try:
        with zipfile.ZipFile(backup, "x", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("zuordnungen.json", json.dumps({
                "vorlage": name,
                "systemversion": str(system),
                "datensatz_zuordnungen": status["typ_zuordnungen"],
                "datenkopie_vorher": status["vorhandene_datenkopie"],
            }, indent=2, ensure_ascii=False))
            if override.is_file():
                z.write(override, "vorlagen/layout-kopie.docx")
            for i, (typ, pfad) in enumerate(status["typ_zuordnungen"].items(), 1):
                file = Path(pfad)
                if file.is_file() and file.suffix.lower() == ".docx":
                    z.write(file, f"typen/{i:03d}_alte_vorlage.docx")
    except Exception:
        backup.unlink(missing_ok=True)
        raise

    override.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".sortware_vorlage_", suffix=".docx",
                                dir=str(override.parent))
    os.close(fd)
    try:
        shutil.copyfile(system, temp)
        os.replace(temp, override)
        for typ in ids:
            if typ in typen and isinstance(typen[typ], dict):
                typen[typ]["docx_vorlage"] = ""
        if ids:
            save_doktypen(typen)
    except Exception:
        Path(temp).unlink(missing_ok=True)
        # Rollback der überschriebenen Datenkopie, falls sie vorher existierte.
        fd, herstel = tempfile.mkstemp(prefix=".sortware_rollback_", suffix=".docx",
                                        dir=str(override.parent))
        os.close(fd)
        try:
            if status["vorhandene_datenkopie"]:
                with zipfile.ZipFile(backup) as z, z.open("vorlagen/layout-kopie.docx") as source, \
                        open(herstel, "wb") as out:
                    shutil.copyfileobj(source, out)
                os.replace(herstel, override)
            else:
                override.unlink(missing_ok=True)
        finally:
            Path(herstel).unlink(missing_ok=True)
        raise
    return {"aktualisiert": True, "sicherung": str(backup), "typen": ids}
