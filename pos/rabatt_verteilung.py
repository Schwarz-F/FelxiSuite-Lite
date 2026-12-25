"""Offene Kassenrabatte positions- und steuergenau neu verteilen."""
from core.berechnung import brutto_summe, nachlass_positionen, nachlass_betrag
import uuid


def rabattfaehig(item):
    return (not item.get("pos_rabatt_id") and not item.get("gutschein_neu")
            and not item.get("gutschein_einloesung") and item.get("preis", 0) > 0
            and item.get("menge", 0) > 0)


def positionsrest(items, item):
    """Verbleibender Bruttobetrag der konkreten Position vor Belegrabatt."""
    key = item.get("pos_position_id")
    basis = [item] + ([e for e in items if e.get("pos_rabatt_ziel") == key] if key else [])
    return max(0., brutto_summe(basis))


def positionsnachlaesse(items, item):
    """Eindeutig zugeordnete interne Nachlasszeilen dieser Verkaufsposition."""
    key = item.get("pos_position_id")
    if not key:
        return []
    if sum(e.get("pos_position_id") == key and rabattfaehig(e) for e in items) != 1:
        return []
    return [e for e in items if e.get("pos_rabatt_ziel") == key
            and e.get("pos_rabatt_id") and e.get("preis", 0) < 0]


def positionsrabatt_setzen(items, index, wert, einheit):
    """Einen bestehenden Positionsrabatt ersetzen; null entfernt nur diesen."""
    ziel = items[index]
    if not rabattfaehig(ziel):
        raise ValueError("Diese Position ist nicht rabattfaehig.")
    betrag = nachlass_betrag(brutto_summe([ziel]), wert, einheit) if wert != 0 else 0
    alte = positionsnachlaesse(items, ziel)
    key = ziel.get("pos_position_id")
    if key and sum(e.get("pos_position_id") == key and rabattfaehig(e) for e in items) != 1:
        raise ValueError("Die Position ist nicht eindeutig zugeordnet.")
    if betrag:
        key = ziel.setdefault("pos_position_id", uuid.uuid4().hex)
        name = f"Rabatt {ziel['name']} ({wert:g}%)" if einheit == "%" else f"Rabatt {ziel['name']}"
        neue = nachlass_positionen([ziel], betrag, name,
            pos_rabatt_id=uuid.uuid4().hex, pos_rabatt_ziel=key,
            pos_rabatt_betrag=betrag)
    else:
        neue = []
    items[:] = [e for e in items if not any(e is a for a in alte)] + neue


def neu_verteilen(items):
    # Wie der Belegrabatt wird der bei Eingabe ermittelte Nachlass als fester
    # Centbetrag gespeichert. Positionsnachlaesse bleiben an genau dieser Ware.
    gruppen={};basis=[]
    for item in items:
        key=item.get("pos_rabatt_id")
        if not key:
            basis.append(item)
            continue
        gruppen.setdefault(key,item)
    if not gruppen:return
    # Erst Positionsrabatte, dann anteilige Belegrabatte. Sonst wuerde bei
    # verschiedenen Steuersaetzen ein Positionsrabatt auf andere Ware wandern.
    for key, vorlage in gruppen.items():
        ziel = vorlage.get("pos_rabatt_ziel")
        if not ziel:
            continue
        ziele = [e for e in basis if e.get("pos_position_id") == ziel and rabattfaehig(e)]
        if len(ziele) != 1:
            continue
        rest = positionsrest(basis, ziele[0])
        betrag = min(float(vorlage["pos_rabatt_betrag"]), rest)
        if betrag > 0:
            basis.extend(nachlass_positionen([ziele[0]], betrag, vorlage["name"],
                vorlage.get("beschreibung", "Preisnachlass"),
                pos_rabatt_id=key, pos_rabatt_ziel=ziel,
                pos_rabatt_betrag=vorlage["pos_rabatt_betrag"]))
    for key,vorlage in gruppen.items():
        if vorlage.get("pos_rabatt_ziel"):
            continue
        betrag=min(float(vorlage["pos_rabatt_betrag"]),max(0.,brutto_summe(basis)))
        if betrag>0:
            basis.extend(nachlass_positionen(basis,betrag,vorlage["name"],vorlage.get("beschreibung","Preisnachlass"),
                pos_rabatt_id=key,pos_rabatt_betrag=vorlage["pos_rabatt_betrag"]
            ))
    items[:]=basis
