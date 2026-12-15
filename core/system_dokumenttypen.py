"""App-weite *Installationsdefaults* für Dokumenttypen.

Diese Vorlagen liegen absichtlich nicht im SQLite-Benutzerprofil. Eine Änderung
beeinflusst neue Profile/Installationsvorgaben, niemals stillschweigend
bestehende Belege oder individuell angepasste Typen eines Profils.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from copy import deepcopy


def installations_pfad():
    override = os.environ.get("SORTWARE_SYSTEM_DOKUMENTTYPEN")
    return Path(override) if override else Path(__file__).resolve().parents[1] / "system_defaults" / "dokumenttypen.json"


def laden():
    path = installations_pfad()
    if not path.exists():
        return {}
    daten = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(daten, dict) or any(not isinstance(k, str) or not isinstance(v, dict)
                                         for k, v in daten.items()):
        raise ValueError("System-Dokumenttypen: erwartetes Objekt mit Typdefinitionen")
    return deepcopy(daten)


def speichern(daten):
    """Validieren, atomar ablegen und alte Datei im selben Ordner sichern."""
    if not isinstance(daten, dict) or any(not isinstance(k, str) or not k.strip()
                                         or not isinstance(v, dict) for k, v in daten.items()):
        raise ValueError("Ungültige System-Dokumenttypen")
    for name, cfg in daten.items():
        if cfg.get("bon_only") and not cfg.get("bon_druck", True):
            raise ValueError(f"{name}: Nur-Bon-Dokument muss Bon-Druck erlauben")
        if cfg.get("formular_felder") is not None and not isinstance(cfg["formular_felder"], list):
            raise ValueError(f"{name}: formular_felder muss eine Liste sein")
    path = installations_pfad()
    path.parent.mkdir(parents=True, exist_ok=True)
    from shutil import copy2
    import tempfile
    fd, temp = tempfile.mkstemp(prefix="doktypen_", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(daten, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            copy2(path, path.with_suffix(".json.bak"))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return path


def kombinieren(eingebaute):
    """Installationsdefaults überlagern ausschließlich den eingebauten Katalog."""
    basis = deepcopy(eingebaute)
    for name, cfg in laden().items():
        if name in basis:
            basis[name].update(deepcopy(cfg))
        else:
            basis[name] = deepcopy(cfg)
    return basis
