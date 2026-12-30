"""Pure shared contract clause validation, exact native data shape."""
import re

MAX_ANZAHL = 34
MAX_TITEL = 160
MAX_TEXT = 8000
MAX_ABSAETZE = 210
_ABSATZTRENNER = re.compile(r"\n[ \t]*\n+")
PRAEFIX = "sortware-entwurfsklausel-"
_ID = re.compile(r"[0-9a-f]{32}\Z")

def pruefen(klauseln, *, vollstaendig=True):
    """Prüft eigene Daten und übernimmt eine optionale Dokumentposition."""
    if not isinstance(klauseln, list) or len(klauseln) > MAX_ANZAHL:
        raise ValueError(f"Bitte höchstens {MAX_ANZAHL} Klauseln eintragen.")
    ergebnis, ids, absaetze = [], set(), 0
    for pos, klausel in enumerate(klauseln, 1):
        if not isinstance(klausel, dict):
            raise ValueError(f"Klausel {pos} ist ungültig.")
        ident, titel, text = (klausel.get(k) for k in ("id", "titel", "text"))
        if not isinstance(ident, str) or not _ID.fullmatch(ident) or ident in ids:
            raise ValueError(f"Klausel {pos} hat keine eindeutige Kennung.")
        if not isinstance(titel, str) or not isinstance(text, str):
            raise ValueError(f"Bitte Überschrift und Text für Klausel {pos} eintragen.")
        titel = titel.strip()
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if (len(titel) > MAX_TITEL or len(text) > MAX_TEXT or not all(c.isprintable() for c in titel)
                or any(not c.isprintable() and c not in "\n\t" for c in text)):
            raise ValueError(f"Klausel {pos}: Überschrift maximal {MAX_TITEL}, Text maximal {MAX_TEXT} Zeichen.")
        if vollstaendig and (not titel or not text):
            raise ValueError(f"Bitte in Klausel {pos} eine Überschrift und den Klauseltext eintragen.")
        absaetze += sum(bool(t.strip()) for t in _ABSATZTRENNER.split(text))
        if absaetze > MAX_ABSAETZE:
            raise ValueError(f"Bitte insgesamt höchstens {MAX_ABSAETZE} Klauselabsätze eintragen.")
        eintrag = {"id": ident, "titel": titel, "text": text}
        if "vor" in klausel:
            vor = klausel["vor"]
            if (not isinstance(vor, str) or not vor or len(vor) > 160
                    or not vor.isprintable() or ist_klauselknoten(vor)):
                raise ValueError(f"Klausel {pos}: ungültige Dokumentposition.")
            eintrag["vor"] = vor
        ergebnis.append(eintrag)
        ids.add(ident)
    return ergebnis


def ist_klauselknoten(ident):
    return isinstance(ident, str) and ident.startswith(PRAEFIX)


