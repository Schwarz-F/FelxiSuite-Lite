"""Signaturen fuer gleichbleibende Live-Vorlagenvorschauen (ohne Qt).

Der Cache gilt nur fuer *erfolgreich dargestellte* Ergebnisse. Externe
Dateien werden mit Pfad und ns-Mtime/Dateigroesse beruecksichtigt, damit
Word-Speichern und Vorlagenrevisionen ein neues Rendering ausloesen.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def _dateistand(pfad):
    """Beruecksichtigt auch verschwundene oder neu angelegte Dateien."""
    try:
        p = Path(pfad).expanduser().resolve()
        info = p.stat()
        return (str(p), info.st_mtime_ns, info.st_size)
    except (OSError, ValueError, TypeError, RuntimeError):
        return (str(pfad), None, None)


def render_signatur(auftrag):
    """Deterministischer Fingerprint einer Vorlagenvorschau.

    Keine DB-/Qt-Abhaengigkeit und keine globalen, profiluebergreifenden
    Caches: das auftrag-Dict enthaelt bereits das aktuelle Datenprofil.
    """
    engine = auftrag.get("engine")
    dateien = []
    if engine == "word":
        dateien.append(_dateistand(auftrag.get("vorlage")))
    elif engine == "designer":
        bibliothek = Path(auftrag["bibliothek"])
        katalog = bibliothek / "katalog.json"
        dateien.append(_dateistand(katalog))
        # Auch eine extern bearbeitete, aber nicht neu versionierte SPEC
        # soll die Vorschau invalidieren. Fehlerhafte Kataloge werden erst
        # vom eigentlichen Renderer fachlich als solche gemeldet.
        try:
            with katalog.open(encoding="utf-8") as handle:
                daten = json.load(handle)
            info = (daten.get("vorlagen") or {}).get(auftrag["template_id"])
            if isinstance(info, dict):
                revision = int(info["revision"])
                spec = (bibliothek / "versionen" / auftrag["template_id"]
                        / f"v{revision:06d}.json")
                dateien.append(_dateistand(spec))
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass
    # Auch Logo-Dateien, die bei gleicher Pfadangabe bearbeitet werden,
    # duerfen keine unveraenderte Vorschau zurueckgeben.
    for name in ("firma", "design"):
        quelle = auftrag.get(name)
        if not isinstance(quelle, dict):
            continue
        for key, wert in quelle.items():
            if (isinstance(wert, (str, os.PathLike))
                    and ("logo" in key.lower() or "bild" in key.lower())
                    and not str(wert).startswith("data:")):
                dateien.append((key, _dateistand(wert)))
    payload = json.dumps([auftrag, dateien], sort_keys=True,
                         ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
