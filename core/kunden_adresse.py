"""Adresszeilen und Stammdatenfelder für Kunden."""
import re


LAENDER = ["Deutschland", "Österreich", "Schweiz", "Niederlande",
           "Belgien", "Frankreich", "Polen", "Sonstiges"]


def adresszeilen(name2, strasse, plz, ort, land, *, adresszusatz=""):
    def clean(value):
        return str(value or "").strip()
    plz_ort = " ".join(teil for teil in map(clean, (plz, ort)) if teil)
    zeilen = [zeile for zeile in map(clean, (name2, strasse, adresszusatz, plz_ort)) if zeile]
    land = clean(land)
    if land and land != "Deutschland":
        zeilen.append(land)
    return zeilen


def adressfelder(zeilen, vorher):
    """Die üblichen Adresszeilen für das Stammdatenformular aufteilen."""
    rest = [zeile.strip() for zeile in zeilen if zeile.strip()]
    laender = {land.casefold() for land in LAENDER}
    laender.add(str(vorher.get("land") or "").casefold())
    land = rest.pop() if rest and rest[-1].casefold() in laender else "Deutschland"
    plz, ort = "", ""
    for index in range(len(rest) - 1, -1, -1):
        zeile = rest[index]
        treffer = re.fullmatch(r"((?:[A-Za-z]{1,3}-?)?\d[\w-]*)(?:\s+(\D.*))?", zeile)
        if treffer and (index or len(rest) == 1):
            plz, ort = treffer[1], treffer[2] or ""
        elif index == len(rest) - 1 and zeile == vorher.get("ort"):
            ort = zeile
        else:
            continue
        if index + 1 < len(rest):
            land = rest[index + 1]
        rest = rest[:index]
        break
    if len(rest) >= 2 and not vorher.get("name2") and not (plz or ort):
        ort = rest.pop()
    zusatz = str(vorher.get("adresszusatz") or "").strip()
    adresszusatz = {}
    strasse_alt = str(vorher.get("strasse") or "").strip()
    if zusatz and len(rest) >= 2 and rest[-1] == zusatz:
        adresszusatz["adresszusatz"] = rest.pop()
    elif strasse_alt and len(rest) >= 2 and rest[-2] == strasse_alt and (plz or ort):
        adresszusatz["adresszusatz"] = rest.pop()
    elif zusatz and strasse_alt and rest and rest[-1] == strasse_alt and (plz or ort):
        adresszusatz["adresszusatz"] = ""
    strasse = rest.pop() if rest else ""
    return dict(name2=" ".join(rest), strasse=strasse, plz=plz, ort=ort, land=land, **adresszusatz)
