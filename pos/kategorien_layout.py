"""Breitenberechnung für die kompakte Kategorienleiste der Kasse.

Ohne Qt-Abhängigkeit testbar. Die Bar belegt höchstens die tatsächliche
Tab-Breite; bei Platzmangel darf QTabBar die eingebauten Pfeile anzeigen.
"""


def kategorie_breite(inhaltsbreite: int, verfuegbare_breite: int) -> int:
    """Verhindert eine überbreite/leere Leiste und Splitter-Mindestbreiten."""
    return min(max(0, int(inhaltsbreite)), max(0, int(verfuegbare_breite)))
