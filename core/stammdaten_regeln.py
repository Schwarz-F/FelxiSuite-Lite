"""Reine Validierungsregeln für Artikel- und Kundenstammdaten.

Bisher ersetzten die Formulare beim Speichern mit gleichem Namen
unbemerkt einen anderen Eintrag. Ein Konflikt muss vor dem Schreiben
sichtbar sein, ohne fremde Datensätze zu verändern.
"""


def fremder_name_vorhanden(eintraege, neuer_name, alter_name=None):
    """True, wenn ein ANDERER Datensatz bereits diesen Namen trägt.

    Vergleiche sind zur UI-Suche passend ohne Groß-/Kleinschreibung.
    Nur der namentlich referenzierte bestehende Datensatz ist ausgenommen.
    """
    ziel = str(neuer_name or "").strip().casefold()
    alt = str(alter_name or "").strip().casefold() if alter_name else None
    if not ziel:
        return False
    return any(
        str(e.get("name") or "").strip().casefold() == ziel
        and (alt is None or str(e.get("name") or "").strip().casefold() != alt)
        for e in eintraege if isinstance(e, dict)
    )
