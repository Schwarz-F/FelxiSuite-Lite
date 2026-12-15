"""Abteilungen und strikt auf eine Abteilung begrenzte HR-Berechtigungen.

Abteilungsleitung ist eine explizite Zuordnung über die Personalnummer.
Eine allgemeine Personal-/Lohnberechtigung wird dadurch NICHT verliehen.
"""
from __future__ import annotations

from core import storage
from core.payroll import daten


def laden():
    return daten._laden('abteilungen', [])


def speichern(abteilungen):
    """Validierung und transaktionale Speicherung ohne Änderung an TSE-Daten."""
    werte = []
    namen = set()
    personal = {str(m.get('persnr')) for m in daten.load_mitarbeiter()}
    for abt in abteilungen:
        name = str(abt.get('name') or '').strip()
        leiter = str(abt.get('leitung_persnr') or '').strip()
        if not name or name.casefold() in namen:
            raise ValueError('Abteilungsnamen müssen eindeutig und nicht leer sein.')
        if leiter and leiter not in personal:
            raise ValueError(f'Unbekannte Abteilungsleitung: {leiter}')
        namen.add(name.casefold())
        werte.append({'name': name, 'leitung_persnr': leiter})
    with storage.transaction():
        daten._speichern('abteilungen', werte)
        daten.audit('personal', 'Abteilungen verwaltet', {'anzahl': len(werte)})


def leitung_zuweisen(abteilung, persnr):
    """Persist a selected department leader by stable personnel number.

    The UI selection order and duplicate employee display names do not
    determine the saved identity.  The original department entries and other
    leader assignments remain unchanged.
    """
    name = str(abteilung or '').strip()
    ident = str(persnr or '').strip()
    entries = laden()
    if not any(str(e.get('name') or '').strip() == name for e in entries):
        raise ValueError('Bitte zuerst eine vorhandene Abteilung auswählen.')
    if ident and ident not in {str(m.get('persnr') or '') for m in daten.load_mitarbeiter()}:
        raise ValueError('Die ausgewählte Personalnummer existiert nicht mehr.')
    for entry in entries:
        if str(entry.get('name') or '').strip() == name:
            entry['leitung_persnr'] = ident
    speichern(entries)
    return ident


def personalnummer_fuer_session(session):
    if session is None:
        return ''
    from core.auth import mitarbeiter_fuer_login
    mit = mitarbeiter_fuer_login(getattr(session, 'login', '') or '')
    return str((mit or {}).get('persnr') or '')


def geleitete_abteilungen(session, eintraege=None):
    p = personalnummer_fuer_session(session)
    if not p:
        return set()
    return {a['name'] for a in (laden() if eintraege is None else eintraege)
            if str(a.get('leitung_persnr') or '') == p}


def vollzugriff(session):
    """Globale HR-Administration; Abteilungsleiter erhalten das NICHT."""
    return session is None or bool(getattr(session, 'darf', lambda _: False)(
        'akt_personal_stamm'))


def darf_abteilung(session, persnr, mitarbeiter=None):
    if vollzugriff(session):
        return True
    zeilen = daten.load_mitarbeiter() if mitarbeiter is None else mitarbeiter
    person = next((m for m in zeilen if str(m.get('persnr')) == str(persnr)), None)
    return bool(person and person.get('abteilung') in geleitete_abteilungen(session))


def pruefe_abteilung(session, persnr, mitarbeiter=None):
    if not darf_abteilung(session, persnr, mitarbeiter):
        raise PermissionError('Nur Mitarbeitende der eigenen Abteilung dürfen bearbeitet werden.')


def sichtbare_personalnummern(session, mitarbeiter=None):
    zeilen = daten.load_mitarbeiter() if mitarbeiter is None else mitarbeiter
    if vollzugriff(session):
        return {str(m.get('persnr')) for m in zeilen}
    abts = geleitete_abteilungen(session)
    return {str(m.get('persnr')) for m in zeilen if m.get('abteilung') in abts}


def sichern_fuer_abteilungsleiter(session, quelle, aktion, persnr, *args, **kwargs):
    """Geprüfter Service-Einstieg für Zeiten/Anträge/Dienstpläne.

    Prüfung erfolgt auch beim Ändern/Löschen am aktuellen Zieldatensatz.
    Das verhindert eine Umgehung über eine erratene Datensatz-ID.
    """
    from application.personal_buchungen_service import PersonalBuchungsService
    service = PersonalBuchungsService()
    if aktion not in ('anlegen', 'aendern', 'loeschen', 'schicht_setzen'):
        raise ValueError('Nicht unterstützte Abteilungsaktion')
    if quelle not in ('zeiten', 'urlaubsantraege', 'dienstplan'):
        raise ValueError('Nicht unterstützte Datenquelle')
    pruefe_abteilung(session, persnr)
    if aktion in ('aendern', 'loeschen'):
        laden_fn, _, _ = service._io(quelle)
        eintrag = service._find(laden_fn(), args[0])
        if str(eintrag.get('persnr')) != str(persnr):
            raise PermissionError('Der ausgewählte Datensatz gehört nicht zur Abteilung.')
        if aktion == 'aendern' and len(args) > 1 and 'persnr' in args[1]:
            if str(args[1]['persnr']) != str(persnr):
                raise PermissionError('Mitarbeiterwechsel ist nicht zulässig.')
    if aktion == 'anlegen':
        eintrag = dict(args[0])
        if str(eintrag.get('persnr')) != str(persnr):
            raise PermissionError('Mitarbeiterwechsel ist nicht zulässig.')
    if aktion == 'schicht_setzen':
        if str(args[0]) != str(persnr):
            raise PermissionError('Mitarbeiterwechsel ist nicht zulässig.')
    return getattr(service, aktion)(*args, **kwargs)
