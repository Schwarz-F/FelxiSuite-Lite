"""Dokumentation der fest eingebauten Fachfilter im Dateneditor.

Diese Filter gehören zur Qt-Implementierung ihrer Fachseiten und sind
keine dynamischen Feldfilter aus ``cfg['filter']``. Der Dateneditor zeigt
sie nur an; er ändert weder ihre Funktion noch die fachlichen Daten.
"""

_FACHFILTER = {
    'kunden': (
        ('Unternehmen', 'Kunden nach zugeordnetem Unternehmen filtern'),
        ('Status (aktiv/archiviert)', 'Archivierte, aktive oder alle Kunden anzeigen'),
    ),
    'personal': (
        ('Mitarbeiterstatus', 'Aktive, inaktive oder alle Mitarbeiter'),
        ('Abteilung', 'Mitarbeiter nach Abteilung filtern'),
    ),
    'artikel': (
        ('Suche', 'Artikel in der Artikelliste suchen'),
    ),
    'lieferanten': (
        ('Suche', 'Lieferantenliste durchsuchen'),
    ),
}


def eingebaute_filter(ziel):
    """(Anzeigename, Beschreibung) der vorhandenen Fachfilter."""
    return tuple(_FACHFILTER.get(ziel, ()))
