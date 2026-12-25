"""Konfigurierbare Folgeregeln fuer Auftraege und deren Dokumente.

Ein Storno/Abbruch ist ein eigenstaendiger Nachweis; er wird nie
stillschweigend als Folge des Loeschens seines Auftrags entfernt.
"""

ABBRUCH_MODI = ('stornieren', 'behalten', 'entwuerfe_loeschen')
LOESCH_MODI = ('behalten', 'entwuerfe', 'alle_erlaubten')
NACHWEIS_TYPEN = frozenset(('Storno', 'Abbruch', 'Quittung'))


def ist_entwurf(record):
    return bool(record.get('entwurf') or record.get('status') == 'entwurf')


def abbruch_aktion(record, modus, stornierbar):
    """'behalten', 'loeschen' (Entwurf) oder 'stornieren' (regulaer)."""
    if record.get('typ') in NACHWEIS_TYPEN or record.get('status') in ('storniert', 'abgebrochen'):
        return 'behalten'
    if modus not in ABBRUCH_MODI:
        modus = 'stornieren'
    if modus == 'behalten':
        return 'behalten'
    if ist_entwurf(record):
        return 'loeschen'
    if modus == 'stornieren' and stornierbar(record.get('typ', '')):
        return 'stornieren'
    return 'behalten'  # Keine illegalen Scheinstornos auf nicht stornierbaren Typen


def beim_loeschen_entfernen(record, modus, storno_pflicht):
    """Nur Entwuerfe bzw. rechtlich loeschbare Dok. duerfen kaskadieren."""
    if record.get('typ') in NACHWEIS_TYPEN:
        return False
    if modus == 'entwuerfe':
        return ist_entwurf(record)
    if modus == 'alle_erlaubten':
        return (ist_entwurf(record) or record.get('status') in ('storniert', 'abgebrochen')
                or not storno_pflicht(record.get('typ', '')))
    return False


def storno_auswahl_aufteilen(records, stornierbar):
    """Auftraege gehen in den Abbruch, selektierte Kinder nur genau einmal.

    Ergebnis: (bestellungen, stornierbare_einzelbelege, gesperrte_einzelbelege).
    """
    offen = [r for r in records if r.get('typ') not in ('Storno', 'Abbruch')
             and r.get('status') not in ('storniert', 'abgebrochen')]
    bestellungen = [r for r in offen if r.get('typ') == 'Bestellung']
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    index = firmenindex()
    kinder = [r for r in offen if r.get('typ') != 'Bestellung' and not any(
        b.get('rechnungsnummer') and b.get('rechnungsnummer') == r.get('bestellnr')
        and gleiche_firma(b, r, index) for b in bestellungen)]
    recs = [r for r in kinder if stornierbar(r.get('typ', ''))]
    gesperrt = [r for r in kinder if not stornierbar(r.get('typ', ''))]
    return bestellungen, recs, gesperrt
