"""Persistente, vom Nutzer angelegte Stammdatenbereiche.

Die vier fachlich festen Bereiche bleiben unangetastet. Freie Bereiche
besitzen eigene Formulare, Filter und Datensätze im bestehenden SQLite-Store.
"""
import os
import uuid
from copy import deepcopy
from core import storage

DOKUMENT = 'eigene_stammdaten_bereiche.json'


def _konfig_pfad():
    return os.path.join(storage.data_dir(), DOKUMENT)
STANDARD = ('kunden', 'firmen', 'personal', 'artikel', 'lieferanten')


def laden():
    raw = storage.load_document(_konfig_pfad(), [])
    if not isinstance(raw, list):
        raise ValueError('Ungültige Stammdatenbereich-Konfiguration')
    return deepcopy(raw)


def alle():
    return [('kunden','Kunden'), ('firmen','Firmen'),
            ('personal','Personal'), ('artikel','Artikel'), ('lieferanten','Lieferanten')] + [
        (x['id'], x['name']) for x in laden()]


def anlegen(name):
    name = str(name).strip()
    if not name or len(name) > 50:
        raise ValueError('Bereichsname: 1 bis 50 Zeichen erforderlich')
    if name.casefold() in [x.casefold() for _,x in alle()]:
        raise ValueError('Ein Stammdatenbereich mit diesem Namen existiert bereits')
    ident = 'frei_' + uuid.uuid4().hex[:16]
    with storage.transaction():
        items = laden()
        if len(items) >= 20:
            raise ValueError('Maximal 20 eigene Stammdatenbereiche')
        items.append({'id':ident, 'name':name})
        storage.save_document(_konfig_pfad(), items)
        # Ein neuer Bereich erhält bereits eine echte Stammdaten-Registerseite.
        from core.stammdaten_eigenschaften import speichern as formular_speichern
        formular_speichern(ident, {'tabs':['Stammdaten'], 'felder':[], 'filter':[]})
    return ident


def umbenennen(ident, name):
    name = str(name).strip()
    if not name or len(name)>50 or ident in STANDARD:
        raise ValueError('Ungültiger Bereichsname')
    with storage.transaction():
        items = laden()
        target = next((x for x in items if x['id']==ident),None)
        if target is None:
            raise ValueError('Bereich nicht gefunden')
        if any(x['id']!=ident and x['name'].casefold()==name.casefold() for x in items):
            raise ValueError('Name bereits vergeben')
        target['name']=name
        storage.save_document(_konfig_pfad(),items)


def daten_dokument(ident):
    if ident not in {x['id'] for x in laden()}:
        raise ValueError('Unbekannter eigener Stammdatenbereich')
    return os.path.join(storage.data_dir(), 'stammdaten_records_' + ident + '.json')


def datensaetze(ident):
    daten = storage.load_document(daten_dokument(ident), [])
    if not isinstance(daten, list):
        raise ValueError('Defekte Stammdatensätze')
    return deepcopy(daten)


def schreiben(ident, record, expected_version=None):
    """Einzeländerung mit Versionsschutz innerhalb einer SQLite-Transaktion."""
    with storage.transaction():
        name = daten_dokument(ident)
        daten = storage.load_document(name, [])
        if not isinstance(daten,list):
            raise ValueError('Ungültiger Stammdatenbestand')
        rec = deepcopy(record)
        rec_id = rec.get('id') or uuid.uuid4().hex
        index = next((i for i,x in enumerate(daten) if x.get('id')==rec_id),None)
        if index is None:
            if expected_version not in (None,0):
                raise ValueError('Datensatz existiert nicht mehr')
            rec['version'] = 1
            rec['id'] = rec_id
            daten.append(rec)
        else:
            old = daten[index]
            if expected_version is None or old.get('version',1) != expected_version:
                raise ValueError('Datensatz wurde inzwischen an anderer Stelle geändert. Bitte neu laden.')
            rec['id'] = rec_id
            rec['version'] = expected_version+1
            daten[index] = rec
        storage.save_document(name,daten)
    return deepcopy(rec)


def entfernen(ident, rec_id, expected_version):
    with storage.transaction():
        name = daten_dokument(ident)
        daten = storage.load_document(name, [])
        old = next((x for x in daten if x.get('id')==rec_id),None)
        if old is None or old.get('version',1) != expected_version:
            raise ValueError('Datensatz geändert oder bereits entfernt')
        storage.save_document(name,[x for x in daten if x.get('id')!=rec_id])


def verwendungen(ident):
    """Andere Stammdatenkonfigurationen, die von einem Bereich abhängen."""
    entries = laden()
    if ident not in {e['id'] for e in entries}:
        raise ValueError('Unbekannter eigener Stammdatenbereich')
    cfg_path = os.path.join(storage.data_dir(), 'stammdaten_eigenschaften.json')
    konfigur = storage.load_document(cfg_path, {})
    if not isinstance(konfigur, dict):
        raise ValueError('Defekte Eigenschaftskonfiguration')
    verwendete = []
    for area, cfg in konfigur.items():
        if area == ident or not isinstance(cfg, dict):
            continue
        for feld in list(cfg.get('felder') or []) + list((cfg.get('system_felder') or {}).values()):
            if not isinstance(feld, dict):
                continue
            if feld.get('typ') == 'Verknüpfung' and feld.get('quelle') == ident:
                verwendete.append(f'{area}: Verknüpfung „{feld.get("label", feld.get("key", "?"))}“')
            frei = feld.get('freigabe')
            if isinstance(frei, dict) and frei.get('ziel') == ident:
                verwendete.append(f'{area}: Freigabe „{feld.get("label", feld.get("key", "?"))}“')
    return verwendete


def loeschen(ident):
    """Eigenen Bereich inkl. Datensätze/Definition in einer Transaktion löschen.

    Vor der Änderung wird das gesamte aktive SQLite-Profil gesichert.
    Standardbereiche und von anderen Formularen referenzierte Bereiche
    können nicht gelöscht werden.
    """
    if ident in STANDARD:
        raise ValueError('Systembereiche dürfen nicht gelöscht werden')
    if ident not in {e['id'] for e in laden()}:
        raise ValueError('Unbekannter eigener Stammdatenbereich')
    refs = verwendungen(ident)
    if refs:
        raise ValueError('Bereich wird in anderen Formularen verwendet: ' + ', '.join(refs[:5]))
    from datetime import datetime
    from pathlib import Path
    from core.database import backup_database
    backup = Path(storage.data_dir()) / 'migration_backups' / (
        'vor_bereichloeschung_' + ident + '_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.sqlite3')
    backup_database(backup)
    config_path = os.path.join(storage.data_dir(), 'stammdaten_eigenschaften.json')
    with storage.transaction():
        # Zweite Prüfung unter Schreibsperre, bevor fremde Daten verschwinden.
        if verwendungen(ident):
            raise ValueError('Bereich wird inzwischen von anderen Feldern verwendet')
        items = laden()
        if not any(e['id'] == ident for e in items):
            raise ValueError('Bereich wurde bereits entfernt')
        cfg = storage.load_document(config_path, {})
        if not isinstance(cfg, dict):
            raise ValueError('Defekte Eigenschaftskonfiguration')
        cfg.pop(ident, None)
        storage.save_document(config_path, cfg)
        storage.remove_document(daten_dokument(ident))
        storage.save_document(_konfig_pfad(), [e for e in items if e['id'] != ident])
    return str(backup)
