"""Unterscheidung der neuen POS-Quittungen von Zahlungsquittungen.

Historische Kassenbons bleiben unter ihrem alten Typ abrufbar.
Neue POS-Belege verwenden den Dokumenttyp »Quittung« und dessen PDF-Vorlage.
Das POS-Kassenobjekt kennzeichnet die thermische Bon-Ausgabe.
"""


def ist_pos_bon(record):
    """Echte POS-Bons (neu und historisch), keine normalen Zahlungsquittungen."""
    if not isinstance(record, dict):
        return False
    typ = record.get("typ")
    return typ == "Kassenbon" or (typ == "Quittung" and
        isinstance(record.get("kasse"), dict) and
        record["kasse"].get("bon_nr") is not None)


def ist_pos_quittung(record):
    return isinstance(record, dict) and record.get("typ") == "Quittung" and ist_pos_bon(record)
