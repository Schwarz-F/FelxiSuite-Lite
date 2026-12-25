"""Eindeutige kalendarische Stornofristen aus Hotelangebotsbedingungen."""
from datetime import date
import re

_MONATE = {
    "jan": 1, "januar": 1, "january": 1, "feb": 2, "februar": 2, "february": 2,
    "mär": 3, "märz": 3, "mrz": 3, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "mai": 5, "may": 5, "jun": 6, "juni": 6, "june": 6, "jul": 7, "juli": 7,
    "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oktober": 10, "oct": 10, "october": 10, "nov": 11,
    "november": 11, "dez": 12, "dezember": 12, "dec": 12, "december": 12,
}
_DATUM = (r"(?P<datum>20\d{2}-\d{2}-\d{2}|\d{1,2}\.\s*\d{1,2}\.\s*20\d{2}"
          r"|\d{1,2}\.?\s+[^\W\d_]+\.?\s+20\d{2}"
          r"|[^\W\d_]+\.?\s+\d{1,2},?\s+20\d{2})(?!\d)")
_KONTEXT = re.compile(
    r"(?P<ausdruck>(?:kostenlos(?:e)?\s+|kostenfrei(?:e)?\s+)?"
    r"(?:stornierbar|stornierung|stornofrist(?:\s+laut\s+ausdruck)?"
    r"|free\s+cancellation|cancellable|cancel\s+for\s+free))"
    r"\s*:?\s*(?:bis(?:\s+(?:zum|einschließlich))?|(?:up\s+to|until))"
    r"\s*:?[\s\u00a0]+" + _DATUM, re.IGNORECASE)


def _iso(wert):
    try:
        if "-" in wert:
            return date.fromisoformat(wert).isoformat()
        teile = [t for t in re.split(r"[\s.,]+", wert) if t]
        a, b, j = teile
        if a.isdigit():
            tag, monat = int(a), int(b) if b.isdigit() else _MONATE[b.casefold()]
        else:
            tag, monat = int(b), _MONATE[a.casefold()]
        return date(int(j), monat, tag).isoformat()
    except (ValueError, KeyError):
        return ""


def stornofrist(text):
    """Nur klare Bis-Fristen übernehmen, nicht Abreisetage oder Mehrfachtarife."""
    fristen = set()
    for treffer in _KONTEXT.finditer(str(text or "")[:20_000]):
        vorher = str(text or "")[max(0, treffer.start() - 24):treffer.start()]
        if re.search(r"\b(?:nicht|keine?|not|no)\s+(?:mehr\s+)?$", vorher, re.I):
            continue
        if wert := _iso(treffer["datum"]):
            fristen.add(wert)
    return next(iter(fristen)) if len(fristen) == 1 else ""
