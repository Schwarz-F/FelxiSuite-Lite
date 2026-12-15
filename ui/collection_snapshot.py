"""Versionsgeprüfter Lesesnapshot für wiederholte Tabellenfilter.

Der Cache gehört ausschließlich dem jeweiligen UI-Widget. Kein globaler
Datenbestand, keine geänderte Schreib- oder SQLite-Transaktionslogik.
"""
from core import storage


def geladene_liste(besitzer, attribut, pfad, loader):
    """Lese Liste nur erneut, wenn die persistierten Daten geändert wurden.

    Bei Datenverzeichniswechsel, externen SQLite-Commits oder lokalen
    Schreiboperationen veraltet der Snapshot automatisch. Keine Cache-
    Nutzung bei nicht verwalteten Pfaden. Rückgabe bleibt eine Python-Liste.
    """
    version = storage.collection_revision(pfad)
    if version is not None:
        vorher = getattr(besitzer, attribut, None)
        if vorher is not None and vorher[0] == version:
            return vorher[1]
    liste = loader()
    if version is not None:
        # Ein zwischenzeitlicher Commit darf nicht für den alten Stand
        # unter einem neuen Versionsschlüssel gespeichert werden.
        danach = storage.collection_revision(pfad)
        if danach == version:
            setattr(besitzer, attribut, (version, liste))
        else:
            setattr(besitzer, attribut, None)
    return liste


def suchtexte_fuer_liste(besitzer, attribut, eintraege, text_aus_eintrag):
    """Suchtexte eines unveraenderten Lesesnapshots nur einmal aufbereiten.

    Der Eintragslisten-Verweis haelt den Snapshot lebendig und invalidiert den
    Cache automatisch, sobald ``geladene_liste`` eine neue Liste liefert.
    Nichts wird in die Datenbank oder in die Originaldatensaetze geschrieben.
    Ohne aktive Suche sollte der Aufrufer diesen Index nicht erzeugen.
    """
    cache = getattr(besitzer, attribut, None)
    if cache is not None and cache[0] is eintraege:
        return cache[1]
    texte = [str(text_aus_eintrag(eintrag)).lower() for eintrag in eintraege]
    setattr(besitzer, attribut, (eintraege, texte))
    return texte
