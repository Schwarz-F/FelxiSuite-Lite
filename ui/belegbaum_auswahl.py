"""Stabile, Qt-freie Identität von Belegbaum-Zeilen für UI-Refreshes.

Eine Rechnung und ihre Mahn-Unterzeile teilen sich die Rechnungs-ID.
Die Mahnstufe gehört deshalb zum Zeilenschlüssel. Auch Gruppen und externe
Wawi-Lieferscheine benötigen eigene Schlüssel; reine Zeilennummern sind nach
Sortierung oder Filterwechsel nicht stabil.
"""


def mahnungsidentitaet(mahnung):
    """Unveränderliche Fassung, auch bei erneut vergebener Mahnstufe."""
    return tuple(str(mahnung.get(k) or "") for k in
                 ("stufe", "nummer", "datum", "pdf_pfad", "faellig", "gebuehr"))


def zeilenschluessel(item, user_role):
    identifier = item.data(0, user_role)
    if identifier is not None and identifier != "":
        stufe = item.data(0, user_role + 1)
        key = ("beleg", str(identifier), str(stufe) if stufe is not None else None)
        fassung = item.data(0, user_role + 25) if stufe is not None else None
        return (*key, tuple(fassung)) if fassung is not None else key
    vertrag = item.data(0, user_role + 24)
    if vertrag:
        return ("vertrag", *vertrag)
    gruppe = item.data(0, user_role + 2)
    if gruppe is not None:
        return ("gruppe", str(gruppe))
    wawi_nummer = item.data(0, user_role + 3)
    if wawi_nummer:
        return ("wawi", str(wawi_nummer))
    return None


def auswahl_sichern(tree, user_role):
    """Sichert Selektion und aktuellen Eintrag vor ``tree.clear()``."""
    auswahl = {key for item in tree.selectedItems()
               if (key := zeilenschluessel(item, user_role)) is not None}
    aktuell = tree.currentItem()
    return auswahl, zeilenschluessel(aktuell, user_role) if aktuell is not None else None


def ausklappschluessel(item, user_role):
    """Stabile Identitaet einer aufklappbaren Zeile nach Modell-Reset.

    Die gleiche Rechnungs-ID kann in einer Mahnstufe erneut vorkommen;
    allein die ID wuerde beide Aufklappzustaende vermischen. Fuer
    anonyme Gruppenknoten wird das explizite Gruppierungsfeld benutzt.
    """
    return zeilenschluessel(item, user_role)
