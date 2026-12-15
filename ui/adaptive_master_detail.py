"""Responsives Master/Detail-Splitter-Verhalten für Verwaltungsansichten.

Die Auswahlliste bleibt bei wenig Breite oben; Details darunter. Bei
breiten Fenstern wird die vertraute nebeneinanderliegende Ansicht
verwendet. Beide Ausrichtungen behalten unabhängig die vom Anwender
gezogenen Größen, soweit diese unter den Mindestgrößen möglich sind.
"""
from PySide6.QtCore import Qt


def splitter_ausrichtung_anpassen(splitter, breite, *, grenze=1100):
    """Ausrichtung ändern, ohne Detailauswahl oder Benutzergrößen zu verlieren.

    Rückgabe: True, wenn eine Änderung stattgefunden hat.
    """
    ziel = Qt.Vertical if breite < grenze else Qt.Horizontal
    vorher = splitter.orientation()
    if vorher == ziel:
        return False
    cache = getattr(splitter, '_adaptive_groessen', {})
    alte_groessen = splitter.sizes()
    if len(alte_groessen) == 2 and all(n > 0 for n in alte_groessen):
        cache[vorher] = alte_groessen
    splitter._adaptive_groessen = cache
    splitter.setOrientation(ziel)
    verfuegbar = max(1, splitter.height() if ziel == Qt.Vertical else splitter.width())
    gespeichert = cache.get(ziel)
    if gespeichert and sum(gespeichert) > 0:
        anteil = gespeichert[0] / sum(gespeichert)
    else:
        anteil = 0.48 if ziel == Qt.Vertical else 0.55
    splitter.setSizes([round(verfuegbar * anteil),
                       round(verfuegbar * (1 - anteil))])
    return True
