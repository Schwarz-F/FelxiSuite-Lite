"""Zeitregeln: Arbeitszeiten aus Buchungen, Pausen, Überstunden, Saldo.

Reine Logik (keine UI). Zeiteinträge (dicts) enthalten:
    persnr, datum (JJJJ-MM-TT), von (HH:MM), bis (HH:MM),
    pause_min (int), typ (arbeit|urlaub|krank|ueberstundenabbau|sonstige),
    id (optional), gelten (optional: Datum des Typs = datum)
Altbestand (personal.py-Stempeluhr) nutzt kommen/gehen als
"TT.MM.JJJJ HH:MM:SS" – die Migration in daten.py normalisiert darauf.
"""
from datetime import datetime, timedelta, date

TYP_ARBEIT = "arbeit"
TYP_URLAUB = "urlaub"
TYP_KRANK = "krank"
TYP_UEB_ABB = "ueberstundenabbau"
TYP_SONSTIGE = "sonstige"

TYPEN = [TYP_ARBEIT, TYP_URLAUB, TYP_KRANK, TYP_UEB_ABB, TYP_SONSTIGE]


def _parse(val):
    """Robustes Parsen: 'HH:MM', 'HH:MM:SS', 'TT.MM.JJJJ HH:MM[:SS]'."""
    if isinstance(val, (datetime, date)):
        return val
    s = str(val or "").strip()
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def netto_stunden(eintrag):
    """Netto-Arbeitsstunden eines Eintrags (von/bis minus Pause,
    Schichten über Mitternacht korrekt)."""
    von = _parse(eintrag.get("von") or eintrag.get("kommen"))
    bis = _parse(eintrag.get("bis") or eintrag.get("gehen"))
    if not von or not bis:
        return 0.0
    if eintrag.get("bis_datum") and eintrag.get("datum"):
        try:
            von = datetime.combine(date.fromisoformat(eintrag["datum"]), von.time())
            bis = datetime.combine(date.fromisoformat(eintrag["bis_datum"]), bis.time())
        except (ValueError, TypeError, AttributeError):
            return 0.0
        if bis < von:
            return 0.0
    d = bis - von
    if d.total_seconds() < 0:          # über Mitternacht
        d += timedelta(days=1)
    pause = float(eintrag.get("pause_min") or 0)
    return max(0.0, round(d.total_seconds() / 3600 - pause / 60, 2))


def tag_leistet_stunden(zeiten, datum_s):
    """Arbeitsstunden eines Tags (nur Typ 'arbeit')."""
    return round(sum(netto_stunden(z) for z in zeiten
                     if _tag(z) == datum_s
                     and (z.get("typ") or TYP_ARBEIT) == TYP_ARBEIT), 2)


def _tag(z):
    """Datum eines Zeiteintrags als 'JJJJ-MM-TT'."""
    for k in ("datum", "tag"):
        if z.get(k):
            return str(z[k])[:10]
    von = _parse(z.get("von") or z.get("kommen"))
    return von.strftime("%Y-%m-%d") if von else ""


def sollstunden_pro_tag(wochenstunden, arbeitstage=5):
    """Tägliches Soll aus Wochenstunden."""
    return round(float(wochenstunden) / max(1, arbeitstage), 2)


def monatssoll_stunden(wochenstunden, jahr, monat, feiertage=(), urlaubstage=0,
                       arbeitstage=5):
    """Sollstunden eines Monats: Werktage minus Feiertage minus Urlaub,
    mal Tages-Soll."""
    erster = date(jahr, monat, 1)
    if monat == 12:
        naechster = date(jahr + 1, 1, 1)
    else:
        naechster = date(jahr, monat + 1, 1)
    tage = (naechster - erster).days
    werktage = 0
    feiertage_set = {str(f)[:10] for f in feiertage}
    for i in range(tage):
        d = erster + timedelta(days=i)
        if d.weekday() < arbeitstage and d.strftime("%Y-%m-%d") not in feiertage_set:
            werktage += 1
    effektive = max(0, werktage - int(urlaubstage))
    return round(effektive * sollstunden_pro_tag(wochenstunden, arbeitstage), 2)


def ist_stunden_im_monat(zeiten, persnr, jahr, monat, nur_arbeit=True):
    """Ist-Arbeitsstunden eines Mitarbeiters im Monat."""
    praefix = f"{jahr:04d}-{monat:02d}"
    gesamt = 0.0
    for z in zeiten:
        if str(z.get("persnr")) != str(persnr):
            continue
        tag = _tag(z)
        if not tag.startswith(praefix):
            continue
        typ = z.get("typ") or TYP_ARBEIT
        if nur_arbeit and typ != TYP_ARBEIT:
            continue
        gesamt += netto_stunden(z)
    return round(gesamt, 2)


def ueberstunden_im_monat(zeiten, persnr, jahr, monat, wochenstunden,
                          feiertage=(), arbeitstage=5):
    """Überstunden (Ist - Soll) für einen Monat; inkl. Abbau-Stunden."""
    ist = ist_stunden_im_monat(zeiten, persnr, jahr, monat)
    urlaub = sum(1 for z in zeiten
                 if str(z.get("persnr")) == str(persnr)
                 and _tag(z).startswith(f"{jahr:04d}-{monat:02d}")
                 and z.get("typ") == TYP_URLAUB)
    soll = monatssoll_stunden(wochenstunden, jahr, monat, feiertage, urlaub,
                              arbeitstage)
    return round(ist - soll, 2)


def saldo_ueberstunden(zeiten, persnr, wochenstunden, feiertage=(),
                       arbeitstage=5, monate=None):
    """Überstunden-Saldo über alle erfassten Monate (älteste zuerst)."""
    monate = monate or set()
    for z in zeiten:
        if str(z.get("persnr")) == str(persnr):
            tag = _tag(z)
            if tag[:7]:
                monate.add(tag[:7])
    sald = 0.0
    for ym in sorted(monate):
        jahr, monat = int(ym[:4]), int(ym[5:7])
        sald += ueberstunden_im_monat(zeiten, persnr, jahr, monat,
                                      wochenstunden, feiertage, arbeitstage)
    return round(sald, 2)


def runde_zeitregeln(stunden, rundung_min=5):
    """Rundungsregel (Parameter): auf n Minuten runden (Standard 5)."""
    faktor = 60.0 / max(1, rundung_min)
    return round(round(stunden * faktor) / faktor, 2)
