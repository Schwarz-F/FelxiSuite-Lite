"""Schon benutzte freie DOCX-Typvorlagen in zentrale Vorlage-Namen überführen.

Der Benutzer sieht danach nur noch registrierte Vorlagen. Ursprungsdateien
werden niemals gelöscht oder verändert. Idempotent auch bei Neustart.
"""
import hashlib
import os
import re
from pathlib import Path


def _fingerprint(path):
    h = hashlib.sha256()
    with open(path, "rb") as datei:
        for block in iter(lambda: datei.read(128 * 1024), b""):
            h.update(block)
    return h.digest()


def migriere_alte_word_vorlage(typname, cfg):
    """(neue Konfiguration, geändert), nur wenn gültiger DOCX-Pfad vorliegt.

    ReportLab-Konfigurationen werden nicht verändert. Alte Originale
    bleiben aus Gründen der Datenintegrität immer erhalten.
    """
    cfg = dict(cfg or {})
    pfad = cfg.get("docx_vorlage") or ""
    if cfg.get("pdf_engine", "word") != "word" or not pfad:
        return cfg, False
    quelle = Path(pfad)
    if not quelle.is_file() or quelle.suffix.lower() != ".docx":
        return cfg, False
    from documents.layouts import word_template_path, word_vorlage_importieren
    basis = re.sub(r"[^\w-]+", "_", str(typname), flags=re.UNICODE).strip("_") + "_Altvorlage"
    for i in range(1, 101):
        name = basis if i == 1 else f"{basis}_{i}"
        vorhandene = word_template_path(name)
        if vorhandene:
            if _fingerprint(vorhandene) != _fingerprint(quelle):
                continue
        else:
            name = word_vorlage_importieren(str(quelle), name)
        cfg["word_layout"] = name
        cfg["docx_vorlage"] = ""
        return cfg, True
    raise ValueError("Keine freie Vorlagenkennung für die bisherige Datei gefunden")
