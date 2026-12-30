"""Dynamische Freigaberegeln für Stammdaten ohne Datensatzduplikate.

Eine Ja/Nein-Eigenschaft im Quellbereich kann Datensätze zusätzlich in
anderen Stammdatenbereichen ALS REFERENZ auswählbar machen. Gemappte Werte
werden beim Lesen aus der Quelle erzeugt; die Ursprungsdaten bleiben an
einer Stelle. Das ist bewusst kein Hintergrundsync kopierter Datensätze.
"""
import re

_KEY = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]{0,79}$')
_VERBOTEN = {'id', 'version', 'kundennr', 'artikelnr', 'persnr',
              'quelle_firma', 'quelle_bereich', 'quelle_id'}
# Ohne separate Sichtberechtigungsprüfung keine unkontrollierte
# Freigabe hochsensibler Daten zwischen Stammdatenbereichen.
_VERTRAULICHE_QUELLEN = {'passwort', 'password', 'passwort_hash', 'token',
                        'steuer_id', 'sv_nr', 'iban', 'bic', 'bankname',
                        'geburtsdatum', 'konten', 'kreditkarte', 'login'}


def pruefe_mapping(mapping):
    if not isinstance(mapping, dict) or len(mapping) > 25:
        raise ValueError('Ungültige Feldzuordnung')
    for quelle, ziel in mapping.items():
        if not isinstance(quelle, str) or not isinstance(ziel, str) or not _KEY.fullmatch(quelle) or not _KEY.fullmatch(ziel) or ziel in _VERBOTEN or quelle in _VERTRAULICHE_QUELLEN:
            raise ValueError('Ungültige oder geschützte Zielspalte in Feldzuordnung')
    return dict(mapping)


def _quelle_laden(bereich):
    from core import storage
    if bereich == 'firmen': return storage.load_profiles()
    if bereich == 'kunden': return storage.load_kunden()
    if bereich == 'artikel': return storage.load_artikelstamm()
    if bereich == 'personal':
        from core.payroll.daten import load_mitarbeiter
        return load_mitarbeiter()
    if bereich == 'lieferanten':
        # Nicht load_lieferanten() verwenden: Diese ruft selbst den
        # Freigabedienst auf. Nur ursprüngliche Lieferanten sind Quelle.
        return storage.load_eigene_lieferanten()
    from core.stammdaten_bereiche import datensaetze
    return datensaetze(bereich)


def _ursprung_id(bereich, rec):
    feld = {'firmen': 'profil_name', 'kunden': 'kundennr',
            'artikel': 'artikelnr', 'personal': 'persnr',
            'lieferanten': 'lieferantennr'}.get(bereich, 'id')
    return str(rec.get('id') or rec.get(feld) or '')


def _wert(rec, key):
    return rec.get(key, (rec.get('formular_werte') or {}).get(key))


def _aktiv(value):
    if isinstance(value, str):
        return value.strip().casefold() not in ('', '0', 'false', 'nein', 'no', 'off', 'aus')
    return bool(value)


LIEFERANTEN_EIGENSCHAFTEN = frozenset((
    'web','zahlungsziel_tage','skonto_prozent','skonto_tage','lieferkonditionen','notizen','status'))


def firmen_lieferadresse(rec):
    """Native Adressaufteilung mit verlustfreier Bearbeitbarkeitspruefung."""
    from core.kunden_adresse import adressfelder, adresszeilen
    zeilen = rec.get('adresse_zeilen') or []
    if not isinstance(zeilen, list) or not all(isinstance(z, str) for z in zeilen):
        return {}, False
    original = [z.strip() for z in zeilen if z.strip()]
    felder = adressfelder(original, rec)
    feldwerte = {k: felder.get(k, '') for k in ('name2','strasse','adresszusatz','plz','ort','land')}
    rueck = adresszeilen(feldwerte['name2'], feldwerte['strasse'], feldwerte['plz'], feldwerte['ort'],
                         feldwerte['land'], adresszusatz=feldwerte['adresszusatz'])
    if original and original[-1] == 'Deutschland' and feldwerte['land'] == 'Deutschland':
        rueck.append('Deutschland')
    return feldwerte, rueck == original


def virtuelle_datensaetze(ziel, *, vorhanden=()):
    """Gültige referenzierte Datensätze für einen Zielbereich.

    Keine Schreiboperation und kein zweiter persistierter Datensatz.
    """
    from core.stammdaten_bereiche import alle
    from core.stammdaten_eigenschaften import laden
    from core.stammdaten_feldkatalog import editor_konfiguration
    belegte_ids = {str(x.get('id')) for x in vorhanden if isinstance(x, dict)}
    ergebnis = []
    for quellbereich, _name in alle():
        if quellbereich == ziel:
            continue
        cfg = editor_konfiguration(quellbereich, laden(quellbereich))
        regel_felder = [(f['key'], f['freigabe']) for f in cfg.get('felder', [])
                        if f.get('typ') == 'Ja/Nein' and isinstance(f.get('freigabe'), dict)
                        and f['freigabe'].get('ziel') == ziel]
        if not regel_felder:
            continue
        quellen = _quelle_laden(quellbereich)
        kunden_ids = {}
        if quellbereich in ('kunden','firmen') and ziel == 'lieferanten':
            from collections import Counter
            kunden_ids = Counter(_ursprung_id(quellbereich, r) for r in quellen if isinstance(r, dict))
        for rec in quellen:
            if not isinstance(rec, dict):
                continue
            ursprung = _ursprung_id(quellbereich, rec)
            if not ursprung:
                continue
            if quellbereich in ('kunden','firmen') and ziel == 'lieferanten':
                # Archivierte oder nicht eindeutig identifizierbare Quellen
                # sind keine aktuell auswählbaren Lieferanten.
                if rec.get('archiviert') or kunden_ids.get(ursprung) != 1:
                    continue
            ident = ('firma:' if quellbereich == 'firmen' else quellbereich + ':') + ursprung
            if ident in belegte_ids:
                continue
            for key, regel in regel_felder:
                if not _aktiv(_wert(rec, key)):
                    continue
                if quellbereich == 'kunden' and key == 'kann_als_lieferant' and rec.get(key) is not True:
                    continue
                mapping = pruefe_mapping(regel.get('zuordnungen', {}))
                mapped = {dst: _wert(rec, src) for src, dst in mapping.items()}
                if quellbereich == 'kunden' and ziel == 'lieferanten':
                    # Die kundenseitige alte Adresszeilenform wird beim Lesen
                    # wie im Kundeneditor aufgeteilt. Es werden nur die
                    # bewusst gemappten Werte weitergegeben.
                    from core.kunden_adresse import adressfelder
                    source = rec
                    zeilen = rec.get('adresse_zeilen')
                    if (isinstance(zeilen, list) and all(isinstance(z, str) for z in zeilen)
                            and zeilen and not any(rec.get(k) for k in ('name2','strasse','plz','ort'))):
                        source = {**rec, **adressfelder(zeilen, rec)}
                    mapped = {dst: _wert(source, src) for src, dst in mapping.items()}
                    mapped = {dst: '' if val is None else val for dst, val in mapped.items()}
                titel = str(rec.get('name') or rec.get('profil_name') or
                    (rec.get('formular_werte') or {}).get('name') or ursprung)
                result = {'id': ident, 'name': titel, 'status': 'Aktiv',
                          'quelle_bereich': quellbereich, 'quelle_id': ursprung,
                          'formular_werte': dict(mapped)}
                result.update(mapped)
                if quellbereich == 'kunden' and ziel == 'lieferanten':
                    # Nur Auswahlbereich/Referenz-Metadaten, keine Kopie
                    # von kundenbezogenen Konditionen/Bankdaten.
                    result.update(unternehmen_profil=rec.get('unternehmen_profil') or '',
                                  unternehmensuebergreifend=bool(rec.get('unternehmensuebergreifend')))
                if quellbereich == 'firmen':
                    anschrift=rec.get('adresse_zeilen') or []
                    result.update(quelle_firma=ursprung,
                        firmenprofil=rec.get('profil_name', ''),
                        lieferantennr='F-'+ursprung[:10],
                        strasse=(anschrift[0] if isinstance(anschrift, list) and anschrift else ''),
                        telefon=mapped.get('telefon', rec.get('telefon','')),
                        email=mapped.get('email',rec.get('email','')))
                    if ziel == 'lieferanten':
                        adresse, _ = firmen_lieferadresse(rec)
                        for feld, wert in adresse.items():
                            if feld not in mapped:result[feld] = wert
                        for feld, wert in mapped.items():
                            if feld in adresse:result[feld] = wert
                if ziel == 'lieferanten' and quellbereich in ('kunden','firmen') and key == 'kann_als_lieferant':
                    # ECC/Kreditoren-Konditionen gehoeren zum selben
                    # Ursprungsdatensatz, aber niemals zu Kunden-Verkaufskonditionen.
                    extra = rec.get('lieferanten_eigenschaften')
                    if isinstance(extra,dict):
                        for feld in LIEFERANTEN_EIGENSCHAFTEN & set(extra) - set(mapped):
                            result[feld] = extra[feld]
                if ziel == 'lieferanten' and not result.get('lieferantennr'):
                    # Stabile Auswahl auch ohne explizites Nummern-Mapping.
                    import hashlib
                    result['lieferantennr'] = 'REF-' + hashlib.sha256(
                        ident.encode('utf-8')).hexdigest()[:16]
                ergebnis.append(result)
                belegte_ids.add(ident)
                break
    return ergebnis
