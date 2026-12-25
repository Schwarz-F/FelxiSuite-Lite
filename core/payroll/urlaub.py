"""Urlaub: Anspruch (anteilig), Übertrag, genommene Tage, Restsaldo.

Anträge (urlaubsantraege in personal.json):
    id, persnr, von (JJJJ-MM-TT), bis (JJJJ-MM-TT),
    typ (urlaub|krank|ueberstundenabbau|unbezahlt|sonstige),
    halbe_tage (bool), status (beantragt|genehmigt|abgelehnt|storniert)
"""
from datetime import date, datetime, timedelta

TYP_URLAUB = "urlaub"
TYP_KRANK = "krank"

STATUS_BEANTRAGT = "beantragt"
STATUS_GENEHMIGT = "genehmigt"
STATUS_ABGELEHNT = "abgelehnt"
STATUS_STORNIERT = "storniert"


def _datum(v):
    s = str(v or "")[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def arbeitstage_im_zeitraum(von, bis, arbeitstage=5, feiertag_liste=()):
    """Werktage (ohne Feiertage) zwischen von und bis inklusive."""
    d1, d2 = _datum(von), _datum(bis)
    if not d1 or not d2 or d2 < d1:
        return 0
    feiertage = {f["datum"] if isinstance(f, dict) else str(f)[:10]
                 for f in (feiertag_liste or ())}
    tage = 0
    d = d1
    while d <= d2:
        if d.weekday() < arbeitstage and d.isoformat() not in feiertage:
            tage += 1
        d += timedelta(days=1)
    return tage


def antrag_tage(antrag, arbeitstage=5, feiertag_liste=()):
    """Anzahl Urlaubstage eines Antrags (halbe Tage berücksichtigt)."""
    tage = arbeitstage_im_zeitraum(antrag.get("von"), antrag.get("bis"),
                                   arbeitstage, feiertag_liste)
    if tage and antrag.get("halbe_tage"):
        # halbe Tage: nur der Starttag zählt halb
        tage = round(tage - 0.5, 1)
    return tage


def anteiliger_anspruch(jahresanspruch, jahr, eintritt=None, austritt=None,
                        arbeitstage=5):
    """Urlaubsanspruch anteilig nach Eintritts-/Austrittsmonat
    (BUrlG §3/§4: Vollmonate; erst ab 6 Monaten voller Anspruch
    wird hier vereinfacht als anteilig je Monat gerechnet)."""
    try:
        anspruch = float(jahresanspruch)
    except (TypeError, ValueError):
        return 0.0
    e = _datum(eintritt) if eintritt else None
    a = _datum(austritt) if austritt else None
    j_start = date(jahr, 1, 1)
    j_ende = date(jahr, 12, 31)
    beginn = max(j_start, e) if e else j_start
    ende = min(j_ende, a) if a else j_ende
    if ende < beginn:
        return 0.0
    volle_monate = (ende.year - beginn.year) * 12 + (ende.month - beginn.month) + 1
    volle_monate = max(0, min(12, volle_monate))
    return round(anspruch * volle_monate / 12.0, 1)


def urlaubssaldo(jahr, mitarbeiter, antraege, vorheriger_uebertrag=0.0,
                 arbeitstage=5, feiertag_liste=()):
    """Jahresübersicht für einen Mitarbeiter.

    Rückgabe: dict mit anspruch, uebertrag, verfuegbar, beantragt,
    genehmigt, genommen (genehmigt und vergangen), rest.
    """
    persnr = mitarbeiter.get("persnr")
    anspruch = anteiliger_anspruch(
        mitarbeiter.get("urlaubsanspruch", 24), jahr,
        mitarbeiter.get("eintritt"), mitarbeiter.get("austritt"),
        arbeitstage)
    try:
        anspruch += float(vorheriger_uebertrag)
    except (TypeError, ValueError):
        pass
    heute = date.today()
    jahresbeginn, jahresende = date(jahr, 1, 1), date(jahr, 12, 31)
    zahlen = {"beantragt": 0.0, "genehmigt": 0.0, "genommen": 0.0}
    def tage_im_fenster(a, ende):
        von, bis = _datum(a.get("von")), _datum(a.get("bis"))
        if not von or not bis:
            return 0.0
        start, stop = max(von, jahresbeginn), min(bis, ende)
        if start > stop:
            return 0.0
        # Halber Starttag gehört nur in das Fenster, das ihn enthält.
        t = arbeitstage_im_zeitraum(start, stop, arbeitstage, feiertag_liste)
        if start == von and a.get("halbe_tage") and arbeitstage_im_zeitraum(von, von, arbeitstage, feiertag_liste):
            t -= 0.5
        return t
    for a in antraege:
        if str(a.get("persnr")) != str(persnr) or a.get("typ") != TYP_URLAUB:
            continue
        status = a.get("status", STATUS_BEANTRAGT)
        if status == STATUS_BEANTRAGT:
            zahlen["beantragt"] += tage_im_fenster(a, jahresende)
        elif status == STATUS_GENEHMIGT:
            zahlen["genehmigt"] += tage_im_fenster(a, jahresende)
            zahlen["genommen"] += tage_im_fenster(a, min(jahresende, heute))
    rest = round(anspruch - zahlen["genehmigt"], 1)
    verfuegbar = round(rest - zahlen["beantragt"], 1)
    return {
        "jahr": jahr,
        "anspruch": anspruch,
        "uebertrag": round(float(vorheriger_uebertrag or 0), 1),
        "verfuegbar": verfuegbar,
        **zahlen,
        "rest": rest,
    }
