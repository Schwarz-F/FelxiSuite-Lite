"""Gezieltes Entfernen ausschließlich von Auftrags-Hauptdatensätzen.

Rechnungen, Bons, Lieferscheine, Bestellbestätigungen und weitere
Folgedokumente verbleiben wegen ihrer Dokumentations-/Aufbewahrungspflichten.
Diese Funktion führt weder Storno noch Bestandskorrekturen aus.
"""

AUFTRAGSTYPEN = frozenset(("Bestellung", "Auftrag"))


def ist_auftrag(record):
    return isinstance(record, dict) and record.get("typ") in AUFTRAGSTYPEN


def auftraege_entfernen(records):
    """(uebrige_records, geloeschte_records), Eingabe bleibt unverändert."""
    retained, deleted = [], []
    for record in records:
        (deleted if ist_auftrag(record) else retained).append(record)
    return retained, deleted


def gesicherte_auftragsbereinigung(backup_pfad, *, reader=None, writer=None,
                                  backup=None, erwartet=None):
    """Aufträge erst nach vollständiger SQLite-Sicherung entfernen.

    Keine Bestands-/Finanzbuchung oder Stornierung. Alle anderen Belegtypen
    bleiben unverändert, insbesondere historische Folgedokumente. Bei
    fehlgeschlagener Sicherung wird *kein* Schreibvorgang ausgelöst.
    """
    if reader is None or writer is None:
        from core.storage import load_belege, save_belege
        reader = reader or load_belege
        writer = writer or save_belege
    if backup is None:
        from core.database import backup_database
        backup = backup_database
    current = reader()
    rest, geloeschte = auftraege_entfernen(current)
    if erwartet is not None and len(geloeschte) != erwartet:
        raise RuntimeError("Auftragsbestand hat sich während der Bestätigung geändert")
    if not geloeschte:
        return rest, 0
    backup(backup_pfad)
    writer(rest)
    return rest, len(geloeschte)
