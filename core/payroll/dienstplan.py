"""Dienstplan: Wochenraster (Mitarbeiter × Mo–So) als Datenbasis.

Schicht: {id, persnr, jahr, kw, wochentag (0=Mo..6=So), von (HH:MM),
bis (HH:MM), geplante_stunden, notiz}. Anzeige und Dialoge in personal.py.
"""
from datetime import date, timedelta

from core.payroll import daten as _daten
from core.payroll import zeitregeln as _zeit

TAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag",
        "Samstag", "Sonntag"]


def kw_tage(jahr, kw):
    """Datumsliste Mo–So einer Kalenderwoche (ISO)."""
    d = date.fromisocalendar(jahr, kw, 1)
    return [d + timedelta(days=i) for i in range(7)]


def schicht_stunden(schicht):
    v = schicht.get("geplante_stunden")
    if v is not None:
        return round(float(v), 2)
    von, bis = schicht.get("von"), schicht.get("bis")
    if not von or not bis:
        return 0.0
    return _zeit.netto_stunden({"von": von, "bis": bis,
                                "pause_min": schicht.get("pause_min", 0)})


def woche_planen(schichten, persnr_liste, jahr, kw, feiertag_liste=()):
    """Raster: {persnr: [7 Einträge]} mit Schicht oder None (Feiertag markiert)."""
    schichten_kw = [s for s in schichten
                    if int(s.get("jahr", 0)) == jahr and int(s.get("kw", 0)) == kw]
    tage = kw_tage(jahr, kw)
    raster = {}
    for p in persnr_liste:
        zeile = []
        for i, tag in enumerate(tage):
            eintrag = None
            for s in schichten_kw:
                if str(s.get("persnr")) == str(p) \
                        and int(s.get("wochentag", -1)) == i:
                    eintrag = s
                    break
            ist_ft = tag.isoformat() in {
                f["datum"] if isinstance(f, dict) else str(f)[:10]
                for f in (feiertag_liste or ())}
            zeile.append({"schicht": eintrag, "feiertag": ist_ft,
                          "datum": tag.isoformat()})
        raster[p] = zeile
    return raster


def woche_stunden(schichten, persnr, jahr, kw):
    """Geplante Stunden einer Person in einer Woche."""
    return round(sum(schicht_stunden(s) for s in schichten
                     if str(s.get("persnr")) == str(persnr)
                     and int(s.get("jahr", 0)) == jahr
                     and int(s.get("kw", 0)) == kw), 2)


def soll_geplant_differenz(persnr, wochenstunden, schichten, jahr, kw,
                           arbeitstage=5):
    soll = _zeit.sollstunden_pro_tag(wochenstunden, arbeitstage) * arbeitstage
    geplant = woche_stunden(schichten, persnr, jahr, kw)
    return round(geplant - soll, 2)


def woche_kopieren(schichten, quell_jahr, quell_kw, ziel_jahr, ziel_kw,
                   nur_person=None):
    """Kopiert alle Schichten einer Woche in eine andere (neue IDs)."""
    import uuid as _uuid
    neue = []
    for s in schichten:
        if int(s.get("jahr", 0)) != quell_jahr or int(s.get("kw", 0)) != quell_kw:
            continue
        if nur_person and str(s.get("persnr")) != str(nur_person):
            continue
        kopie = dict(s)
        kopie["id"] = _uuid.uuid4().hex[:12]
        kopie["jahr"] = ziel_jahr
        kopie["kw"] = ziel_kw
        neue.append(kopie)
    return neue


def schichten_speichern_anhaengen(neue):
    alle = _daten.load_schichten() + list(neue)
    _daten.save_schichten(alle)
    return alle
