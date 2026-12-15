"""Feld*definitionen* für den eigenständigen Designer exportieren.

Nur beim Öffnen des Designers; kein Laden beim normalen Sortware-Start.
Es werden niemals Personal- oder Kundendatensätze, Passwörter oder Werte
exportiert. Die Render-Engine erhält weiterhin nur den Beleg-Kontext.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

_KEY = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,79}$")


def felddefinitionen():
    from core.stammdaten_eigenschaften import laden
    out = {}
    for gruppe, ziel in (("kunde", "kunden"), ("firma", "firmen")):
        cfg = laden(ziel)
        fields = []
        for entry in cfg.get("felder") or []:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "")
            if not _KEY.fullmatch(key) or key.startswith("_"):
                continue
            fields.append({"key": key, "label": str(entry.get("label") or key)[:80]})
        out[gruppe] = fields[:200]
    # Nur Felddefinitionen (niemals gespeicherte Eingabewerte) aus den
    # Dokumenttypen bereitstellen. Eigene Text- und Bildvariablen sind
    # dadurch im visuellen ReportLab Designer auswählbar.
    try:
        from core.doktypen import load_doktypen
        custom = {}
        for cfg in load_doktypen().values():
            for feld in (cfg.get("formular_felder") or []):
                key = str(feld.get("key") or "")
                if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", key) and len(key) <= 90:
                    custom.setdefault(key, {"key": key,
                        "label": str(feld.get("label") or key)[:80],
                        "typ": feld.get("typ") or "Text"})
        out["custom"] = list(custom.values())[:300]
    except (OSError, ValueError, TypeError):
        out["custom"] = []
    # Include the actual Word vocabulary, including imported layouts. Read
    # template definitions only; never inspect saved employee/customer records.
    from .vendor.word_fields import word_felder
    word = {entry["key"]: entry for entry in word_felder()}
    for field in out["custom"]:
        key = field["key"]
        if "." in key:
            word[key] = {"key":key, "label":field["label"], "category":key.rsplit(".",1)[0]}
    from documents.layouts import registrierte_vorlagen, word_template_path
    from zipfile import ZipFile, BadZipFile
    from xml.etree import ElementTree
    for name in registrierte_vorlagen("word"):
        try:
            with ZipFile(word_template_path(name)) as archive:
                for part in archive.namelist():
                    if not re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", part):
                        continue
                    root = ElementTree.fromstring(archive.read(part))
                    text = "".join(root.itertext())
                    for key in re.findall(r"\{\{\s*[#/]?\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\}\}", text):
                        if key == "items":
                            continue
                        word.setdefault(key, {"key":key, "label":key.rsplit(".",1)[-1].replace("_"," ").capitalize(),
                                              "category":key.rsplit(".",1)[0] if "." in key else "word_beleg"})
        except (OSError, ValueError, TypeError, BadZipFile, ElementTree.ParseError):
            continue
    out["word"] = list(word.values())
    return out


def exportieren(ablage):
    """Feld-Metadaten atomar ablegen, bevor ein Designer-Fenster startet."""
    root = Path(ablage)
    root.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(felddefinitionen(), ensure_ascii=False)
    fd, name = tempfile.mkstemp(prefix=".felder-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, root / "feldkatalog.json")
    finally:
        if os.path.exists(name):
            os.unlink(name)
