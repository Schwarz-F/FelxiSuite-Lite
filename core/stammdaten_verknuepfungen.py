"""Bereichsuebergreifende Datensatzverknuepfungen ueber stabile IDs."""
from core import storage


def bereiche():
    from core.stammdaten_bereiche import alle
    return alle()


def datensaetze(bereich):
    if bereich == 'kunden': return storage.load_kunden()
    if bereich == 'firmen': return storage.load_profiles()
    if bereich == 'lieferanten': return storage.load_lieferanten()
    if bereich == 'artikel': return storage.load_artikelstamm()
    if bereich == 'personal':
        from core.payroll.daten import load_mitarbeiter
        return load_mitarbeiter()
    from core.stammdaten_bereiche import datensaetze as eigene
    from core.stammdaten_freigaben import virtuelle_datensaetze
    result=eigene(bereich)
    return result+virtuelle_datensaetze(bereich,vorhanden=result)


def referenz(bereich, rec):
    feld = {'kunden':'kundennr', 'firmen':'profil_name', 'lieferanten':'lieferantennr',
            'artikel':'artikelnr', 'personal':'persnr'}.get(bereich, 'id')
    return str(rec.get('id') or rec.get(feld) or '')


def titel(bereich, rec):
    werte = rec.get('formular_werte') or {}
    for feld in ('name','profil_name','vorname','kennzeichen','bezeichnung'):
        value = rec.get(feld) or werte.get(feld)
        if value: return str(value)
    return next((str(v) for v in werte.values() if isinstance(v,str) and v), referenz(bereich,rec))


def auswahl(bereich):
    return [(referenz(bereich,rec),titel(bereich,rec),rec)
        for rec in datensaetze(bereich)
        if isinstance(rec,dict) and referenz(bereich,rec)]


def hole(bereich, ident):
    return next((rec for ref,_,rec in auswahl(bereich) if ref == str(ident)),None)


def mapping_anwenden(rec, mapping):
    werte = rec.get('formular_werte') or {}
    return {ziel:rec.get(quelle, werte.get(quelle,'')) for quelle,ziel in mapping.items()}
