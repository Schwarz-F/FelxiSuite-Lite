"""Zuschlagsberechnung: zeitgenaue Verteilung auf Sam./Son./Feiertag/Nacht.

Die Arbeitszeit wird minutenweise durchlaufen und je Minute geprüft,
welche Zuschläge greifen (kombinierbar, Parameter je Zuschlag). Damit
sind Schichten über Mitternacht korrekt. Parameter (Prozentsätze) kommen
aus `parameter/<Jahr>.json` -> block "zuschlaege" (Fallback: Werte unten,
die den verbreiteten Standardsätzen entsprechen).
"""
from datetime import datetime, timedelta

from core.payroll.zeitregeln import _parse

STANDARD = {
    "samstag": 25.0,
    "sonntag": 50.0,
    "feiertag": 100.0,
    "nacht": 25.0,
    "nacht_beginn": "21:00",
    "nacht_ende": "06:00",
}


def parameter_zuschlaege(p):
    z = dict(STANDARD)
    if p:
        for k in STANDARD:
            if k in p.get("zuschlaege", {}):
                z[k] = p["zuschlaege"][k]
    return z


def _minute_greift(minute, art, feiertags_set):
    """Prüft für eine Minute, ob der Zuschlag `art` greift."""
    if art == "samstag":
        return minute.weekday() == 5
    if art == "sonntag":
        return minute.weekday() == 6
    if art == "feiertag":
        return minute.strftime("%Y-%m-%d") in feiertags_set
    return False


def _nacht_minute(minute, beginn, ende):
    """Nachtzeit 21:00-06:00 (über Mitternacht)."""
    m = minute.hour * 60 + minute.minute
    b = beginn.hour * 60 + beginn.minute
    e = ende.hour * 60 + ende.minute
    if b <= e:
        return b <= m < e
    return m >= b or m < e


def zuschlaege_fuer_eintrag(eintrag, bundesland="Nordrhein-Westfalen",
                            feiertag_liste=(), params=None):
    """Minutenweise Zuschlagsstunden für einen Zeiteintrag.

    Rückgabe: {'samstag': h, 'sonntag': h, 'feiertag': h, 'nacht': h}
    Feiertagsstunden zählen nicht doppelt als Sonntag (Feiertag gewinnt),
    Sonntag gewinnt gegen Samstag.
    """
    von = _parse(eintrag.get("von") or eintrag.get("kommen"))
    bis = _parse(eintrag.get("bis") or eintrag.get("gehen"))
    if not von or not bis:
        return {k: 0.0 for k in ("samstag", "sonntag", "feiertag", "nacht")}
    # Nur Uhrzeit geliefert (strptime-Default 1900)? Dann mit dem
    # Datum des Eintrags kombinieren, sonst ist Wochentag/Feiertag
    # nie korrekt ermittelbar.
    datum_s = str(eintrag.get("datum")
                  or (eintrag.get("von") or eintrag.get("kommen") or ""))[:10]

    def _mit_datum(dt):
        if datum_s and dt.year == 1900:
            for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
                try:
                    basis = datetime.strptime(datum_s, fmt)
                    return basis.replace(hour=dt.hour, minute=dt.minute,
                                         second=dt.second)
                except ValueError:
                    continue
        return dt

    von = _mit_datum(von)
    bis = _mit_datum(bis)
    if (bis - von).total_seconds() < 0:
        bis += timedelta(days=1)
    pause = float(eintrag.get("pause_min") or 0)
    # Pause wird am Ende abgezogen (proportional über die Schicht)
    gesamt_min = int((bis - von).total_seconds() // 60)
    if pause:
        gesamt_min -= int(pause)
    if gesamt_min <= 0:
        return {k: 0.0 for k in ("samstag", "sonntag", "feiertag", "nacht")}

    feiertags_set = {f["datum"] if isinstance(f, dict) else str(f)[:10]
                     for f in (feiertag_liste or ())}
    z = parameter_zuschlaege(params or {})
    nb = datetime.strptime(z["nacht_beginn"], "%H:%M")
    ne = datetime.strptime(z["nacht_ende"], "%H:%M")

    zaeler = {k: 0 for k in ("samstag", "sonntag", "feiertag", "nacht")}
    minute = von.replace(second=0, microsecond=0)
    end_minute = von + timedelta(minutes=gesamt_min)
    while minute < end_minute:
        if _minute_greift(minute, "feiertag", feiertags_set):
            zaeler["feiertag"] += 1
        elif _minute_greift(minute, "sonntag", None):
            zaeler["sonntag"] += 1
        elif _minute_greift(minute, "samstag", None):
            zaeler["samstag"] += 1
        if _nacht_minute(minute, nb, ne):
            zaeler["nacht"] += 1
        minute += timedelta(minutes=1)
    h = 60.0
    return {
        "samstag": round(zaeler["samstag"] / h, 2),
        "sonntag": round(zaeler["sonntag"] / h, 2),
        "feiertag": round(zaeler["feiertag"] / h, 2),
        "nacht": round(zaeler["nacht"] / h, 2),
    }


def zuschlags_zuschlag_euro(stunden, stundensatz, prozent):
    """Zuschlags-Eurobetrag für n Stunden."""
    return round(float(stunden) * float(stundensatz) * float(prozent) / 100.0, 2)


def gesamt_zuschlag_euro(zuschlag_stunden, stundensatz, params=None):
    """Summe aller Zuschlags-Eurobeträge eines Eintrags."""
    z = parameter_zuschlaege(params or {})
    total = 0.0
    for art in ("samstag", "sonntag", "feiertag", "nacht"):
        total += zuschlags_zuschlag_euro(zuschlag_stunden.get(art, 0.0),
                                         stundensatz, z[art])
    return round(total, 2)


# ---------------------------------------------------------------------------
# Aufteilung von Zuschlägen nach Steuer- und Beitragsrecht
#
# Das DATEV-Muster weist die Zuschlagszeilen als St=F (steuerfrei) und
# SV=F (beitragsfrei) aus. Damit Ausweis und Berechnung dieselbe Grundlage
# haben, müssen zwei Grenzen getrennt geprüft werden:
#
# § 3b EStG  – steuerfrei sind nur Sonntags-, Feiertags- und
#              Nachtzuschläge und nur bis zu einem Prozentsatz des
#              Grundlohns (50 / 125–150 / 25 bzw. 40 %). SAMSTAGS-
#              Zuschläge sind in § 3b nicht begünstigt, also steuerpflichtig.
#
# SvEV § 1 Abs. 1 Nr. 1 – laufende steuerfreie Zuschläge zählen nicht zum
#              Arbeitsentgelt; ausgenommen sind SFN-Zuschläge, soweit der
#              Grundlohn mehr als 25,00 EUR je Stunde beträgt. Ein Grund-
#              lohn von z. B. 24,00 EUR/Std macht den Nachtzuschlag damit
#              volständig beitragsfrei.
# ---------------------------------------------------------------------------
SVEV_GRUNDLOHN_STD = 25.0

STEUERFREI_MAX = {
    "nacht": 40.0,          # 25 %, ab 0–4 Uhr begonnen 40 %
    "sonntag": 50.0,
    "feiertag": 150.0,      # 125 %, an Silvester ab 14 Uhr bis 150 %
    "samstag": 0.0,         # § 3b kennt keinen Samstagszuschlag
}

SFN_ARTEN = ("nacht", "sonntag", "feiertag")


def verteile(betrag, stunden, params=None):
    """Zuschlags-Betrag auf die Zuschlagsarten aufteilen.

    `stunden` ist das {Art: Stunden}-Dict der Position (siehe
    `zuschlaege_fuer_eintrag`). Gewichtet wird nach dem Euro-Anteil je
    Art (Stunden x Prozentsatz): Nacht kostet 25 %, Sonntag 50 % und
    Feiertag 100 % des Grundlohns - rein stundenproportional würden
    Nacht- und Feiertagszuschläge gegeneinander verschoben. Die Summe
    entspricht exakt dem Positionsbetrag (Rundungsdifferenz auf den
    größten Posten). Liefert {} wenn keine Stunden bekannt sind.
    """
    stunden = stunden or {}
    z = parameter_zuschlaege(params or {})
    gew = {art: float(h or 0) * float(z.get(art) or 0)
           for art, h in stunden.items() if float(h or 0) > 0}
    ges = sum(gew.values())
    if ges <= 0:                     # ohne Prozentsätze: stundenproportional
        gew = {art: float(h or 0) for art, h in stunden.items()
               if float(h or 0) > 0}
        ges = sum(gew.values())
    if ges <= 0:
        return {}
    betrag = round(float(betrag or 0), 2)
    out = {art: round(betrag * w / ges, 2) for art, w in gew.items()}
    diff = round(betrag - sum(out.values()), 2)
    if diff:
        groesster = max(out, key=lambda k: out[k])
        out[groesster] = round(out[groesster] + diff, 2)
    return out


def steuerfreier_betrag(betr_je_art, params=None):
    """§ 3b EStG: steuerfreier Anteil eines Zuschlags (Dict Art -> Euro)."""
    z = parameter_zuschlaege(params or {})
    total = 0.0
    for art, b in (betr_je_art or {}).items():
        p = float(z.get(art) or 0)
        if p <= 0 or not b:
            continue
        total += float(b) * min(p, STEUERFREI_MAX.get(art, 0.0)) / p
    return round(total, 2)


def beitragsfreier_betrag(betr_je_art, stundensatz):
    """SvEV § 1 Abs. 1 Nr. 1: beitragsfreier Anteil (Dict Art -> Euro).

    Nur SFN-Zuschläge sind begünstigt, und nur bis zu 25,00 EUR/Std
    Grundlohn. Höherer Grundlohn macht den übersteigenden Teil sv-pflichtig.
    """
    satz = float(stundensatz or 0)
    if satz <= 0:
        return 0.0
    faktor = min(min(satz, SVEV_GRUNDLOHN_STD) / satz, 1.0)
    return round(sum(float(b) for art, b in (betr_je_art or {}).items()
                     if art in SFN_ARTEN and b) * faktor, 2)
