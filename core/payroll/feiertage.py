"""Feiertagskalender: gesetzliche Feiertage je Bundesland (berechnet,
kein Datensatz nötig) + nutzerdefinierte Zusatztage aus personal.json.

Bewegliche Feiertage aus der Osterformel: Karfreitag (-2), Ostermontag
(+1), Himmelfahrt (+39), Pfingstmontag (+50), Fronleichnam (+60,
regional). Buß- und Bettag (Sachsen) = 11 Tage vor dem 1. Advent.
Einträge mit "(betriebsfrei)" sind KEINE gesetzlichen Feiertage und
sind bei der Soll-/Feiertagsrechnung zu filtern.
"""
from datetime import date, timedelta

# Feste Feiertage (bundesweit)
_FEST = {
    "01-01": "Neujahr",
    "05-01": "Tag der Arbeit",
    "10-03": "Tag der Deutschen Einheit",
    "12-25": "1. Weihnachtstag",
    "12-26": "2. Weihnachtstag",
}

_BUNDESLAENDER = [
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen",
    "Hamburg", "Hessen", "Mecklenburg-Vorpommern", "Niedersachsen",
    "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland", "Sachsen",
    "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
]

# Land -> zusätzliche feste regionale Feiertage (MM-TT). Bewegliche
# (Fronleichnam, Buß- und Bettag) kommen separat. Nur wirklich
# gesetzliche Feiertage; 12-24/12-31 sind betriebsfrei, kein Feiertag.
_REGIONAL = {
    "Baden-Württemberg": ["01-06", "11-01"],
    "Bayern": ["01-06", "08-15", "10-31", "11-01"],
    "Berlin": ["03-08"],
    "Brandenburg": ["10-31"],
    "Bremen": ["10-31", "12-24", "12-31"],
    "Hamburg": ["10-31"],
    "Hessen": [],
    "Mecklenburg-Vorpommern": ["10-31"],
    "Niedersachsen": ["10-31", "12-24", "12-31"],
    "Nordrhein-Westfalen": ["11-01"],
    "Rheinland-Pfalz": ["11-01"],
    "Saarland": ["08-15", "11-01"],
    "Sachsen": ["10-31", "12-24", "12-31"],
    "Sachsen-Anhalt": ["01-06", "10-31"],
    "Schleswig-Holstein": ["10-31", "12-24", "12-31"],
    "Thüringen": ["10-31"],
}

_REGIONAL_NAMEN = {
    "01-06": "Heilige Drei Könige",
    "03-08": "Internationaler Frauentag",
    "08-15": "Mariä Himmelfahrt",
    "10-31": "Reformationstag",
    "11-01": "Allerheiligen",
    "12-24": "Heiligabend (betriebsfrei)",
    "12-31": "Silvester (betriebsfrei)",
}

# Bundesländer mit Fronleichnam (je nach Land gesetzlich)
_FRONLEICHNAM = ["Baden-Württemberg", "Bayern", "Hessen",
                 "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland"]


def ostern(jahr):
    """Gauß'sche Osterformel (Gregorianisch, Anonymous-Method M/J)."""
    a = jahr % 19
    b, c = divmod(jahr, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    m_val = h + l - 7 * m + 114
    monat, tag = divmod(m_val, 31)
    return date(jahr, monat, tag + 1)


def _erster_advent(jahr):
    """1. Advent: der Sonntag zwischen 27.11. und 3.12."""
    d = date(jahr, 12, 3)
    while d.weekday() != 6:
        d -= timedelta(days=1)
    return d


def feiertage(jahr, bundesland="Nordrhein-Westfalen", zusatz=()):
    """Alle Feiertage eines Jahres als {'datum': str ISO, 'name': str}.
    `zusatz`: nutzerdefinierte Einträge ({datum:'JJJJ-MM-TT', name})"""
    ergebnis = {}
    o = ostern(jahr)
    karfreitag = o - timedelta(days=2)
    ostermontag = o + timedelta(days=1)
    himmelfahrt = o + timedelta(days=39)
    pfingstmontag = o + timedelta(days=50)
    for d, name in ((karfreitag, "Karfreitag"), (ostermontag, "Ostermontag"),
                    (himmelfahrt, "Christi Himmelfahrt"),
                    (pfingstmontag, "Pfingstmontag")):
        ergebnis[d.isoformat()] = name
    for mm_tt, name in _FEST.items():
        ergebnis[f"{jahr}-{mm_tt}"] = name
    if bundesland in _FRONLEICHNAM:
        ergebnis[(o + timedelta(days=60)).isoformat()] = "Fronleichnam"
    if bundesland == "Sachsen":
        ergebnis[(_erster_advent(jahr) - timedelta(days=11)).isoformat()] = \
            "Buß- und Bettag"
    for mm_tt in _REGIONAL.get(bundesland, []):
        ergebnis.setdefault(f"{jahr}-{mm_tt}", _REGIONAL_NAMEN.get(mm_tt, mm_tt))
    for z in zusatz or ():
        d = str(z.get("datum", ""))[:10] if isinstance(z, dict) else str(z)[:10]
        name = (z.get("name") if isinstance(z, dict) else None) or "Betriebsfeiertag"
        if d:
            ergebnis.setdefault(d, name)
    return [{"datum": k, "name": v} for k, v in sorted(ergebnis.items())]


def ist_feiertag(datum, bundesland="Nordrhein-Westfalen", zusatz=()):
    d = datum if isinstance(datum, str) else datum.isoformat()
    jahr = int(d[:4])
    return any(f["datum"] == d for f in feiertage(jahr, bundesland, zusatz))
