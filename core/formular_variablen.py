"""Schnelle Vorschläge für Formularfeld-Variablen aus registrierten DOCX-Vorlagen.

Keine Qt-Abhängigkeit. Es werden nur noch nicht belegte, vom Renderer
nicht reservierte Platzhalter angeboten. Benutzer können frei schreiben.
"""
from functools import lru_cache
from pathlib import Path
import difflib
import re


@lru_cache(maxsize=48)
def _lesen(pfad, mtime_ns, size):
    from core.formular_schema import unbekannte_variablen
    return tuple(unbekannte_variablen(pfad))


def freie_word_variablen(vorlage, engine, belegte=()):
    if engine != "word":
        return []
    try:
        from documents.layouts import word_template_path
        pfad = word_template_path(str(vorlage or "standard"))
        if not pfad:
            return []
        quelle = Path(pfad)
        info = quelle.stat()
        used = set(belegte)
        return [key for key in _lesen(str(quelle), info.st_mtime_ns, info.st_size)
                if key not in used]
    except (OSError, ValueError, KeyError, RuntimeError):
        return []


def passende_variablen(label, freie):
    """Relevante Platzhalter zuerst; Originalnamen bleiben unverändert."""
    cleaned = re.sub(r"[^\w]+", " ", (label or "").casefold()).strip()
    worte = cleaned.split()
    def punkt(name):
        segmente = name.casefold().replace("_", " ").replace(".", " ")
        tags = segmente.split()
        treffer = sum(1 for wort in worte if wort in tags)
        aehnlich = difflib.SequenceMatcher(None, cleaned, segmente).ratio() if cleaned else 0
        return (-treffer, -aehnlich, name)
    return sorted(set(freie), key=punkt)
