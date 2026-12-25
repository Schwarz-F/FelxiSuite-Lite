"""Neu erzeugte offene Kassenrabatte nach Korbänderungen steuerlich neu verteilen."""
from core.berechnung import brutto_summe,nachlass_positionen


def neu_verteilen(items):
    # Ein Prozent- oder Euro-Rabatt bleibt wie bisher nach Anwendung ein
    # fester Bruttobetrag. Bei späteren Mengen-/Tarifänderungen kann er nie
    # mehr als den verfügbaren Warenkorb reduzieren.
    gruppen={};basis=[]
    for item in items:
        key=item.get("pos_rabatt_id")
        if not key:basis.append(item);continue
        gruppen.setdefault(key,item)
    if not gruppen:return
    for key,vorlage in gruppen.items():
        betrag=min(float(vorlage["pos_rabatt_betrag"]),max(0.,brutto_summe(basis)))
        if betrag>0:
            basis.extend(nachlass_positionen(basis,betrag,vorlage["name"],vorlage.get("beschreibung","Preisnachlass"),
                pos_rabatt_id=key,pos_rabatt_betrag=vorlage["pos_rabatt_betrag"]))
    items[:]=basis
