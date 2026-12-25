TABLE_PAGE_INSET = 9


def tabellen_seitenrand(layout, *, oben=None, unten=None, rahmen=0):
    # Die Auftragsliste setzt die Kante; abweichende Werkzeugleisten behalten
    # ihre bisherigen vertikalen Abstaende. Ein aeusserer Rahmen zaehlt mit.
    alt = layout.contentsMargins()
    seitlich = max(0, TABLE_PAGE_INSET - rahmen)
    layout.setContentsMargins(seitlich, alt.top() if oben is None else oben,
                             seitlich, alt.bottom() if unten is None else unten)
