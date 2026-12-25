"""Nur lesender IMAP-TLS-Abruf der vorbereiteten Annahme-Antworten."""
import imaplib
import logging
import re
import socket
import ssl
from email.utils import parsedate_to_datetime
from sqlite3 import Error as SQLiteError

from core import reisevertrag, storage
from services.https_zertifikate import verifizierter_kontext

_ABRUFLIMIT = 40


def automatische_antworten_abrufen(datenprofil, aerion_quellen=None):
    if storage.data_dir() != datenprofil:
        return
    for profil in storage.load_profiles():
        if storage.data_dir() != datenprofil:
            return
        if reisevertrag.postfach(profil).get('automatisch'):
            try:
                quelle = (aerion_quellen or {}).get(profil.get("profil_name"))
                if quelle is None:
                    antworten_abrufen(profil)
                elif quelle is not False:
                    antworten_abrufen(profil, transport=quelle)
            except (ValueError, RuntimeError, OSError, SQLiteError):
                logging.getLogger(__name__).info('Automatischer IMAP-Abruf fehlgeschlagen')


def _ok(result):
    status, daten = result
    if status != 'OK':
        raise RuntimeError('Das IMAP-Postfach hat die Abfrage abgelehnt.')
    return daten


def _ankunft(metadata):
    match = re.search(rb'INTERNALDATE "(\s*\d{1,2})-([A-Za-z]{3})-(\d{4}) ([^"]+)"', metadata)
    if not match:
        return None
    try:
        wert = parsedate_to_datetime(b' '.join(match.groups()).decode('ascii'))
        return wert if wert.tzinfo else None
    except (UnicodeError, ValueError):
        return None


def antworten_abrufen(profil, *, imap_factory=imaplib.IMAP4_SSL, transport=None):
    datenprofil = storage.data_dir()
    konfig = reisevertrag.postfach(profil)
    if transport is not None:
        uidvalidity, antworten, weitere = transport(reisevertrag.imap_stand(profil))
        if storage.data_dir() != datenprofil or reisevertrag.postfach(profil) != konfig:
            raise RuntimeError("Das Datenprofil oder Postfach hat sich geändert.")
        angenommen, ignoriert = reisevertrag.antworten_verbuchen(profil, konfig, uidvalidity, antworten)
        return angenommen, ignoriert, weitere
    passwort = reisevertrag.postfach_passwort(profil) if konfig else ''
    if not konfig or not passwort:
        raise ValueError('Für dieses Unternehmen ist kein IMAP-Postfach mit Passwort eingerichtet.')
    stand = reisevertrag.imap_stand(profil)
    if storage.data_dir() != datenprofil:
        raise RuntimeError('Das Datenprofil wurde vor dem IMAP-Abruf gewechselt.')
    antworten = []
    try:
        with imap_factory(konfig['host'], konfig['port'],
                          ssl_context=verifizierter_kontext(), timeout=15) as imap:
            try:
                status, _ = imap.login(konfig['benutzer'], passwort)
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error:
                status = 'NO'
            except UnicodeError:
                raise RuntimeError('Die IMAP-Zugangsdaten enthalten Zeichen, die der Server bei dieser Anmeldung nicht unterstützt. Bitte ein App-Passwort verwenden.') from None
            if status != 'OK':
                meldung = 'Der IMAP-Server ist erreichbar, hat aber die Anmeldung abgelehnt.'
                if konfig['host'].lower().rstrip('.') == 'imap.gmx.net':
                    meldung += (' In GMX den POP3-/IMAP-Zugriff erlauben und die vollständige '
                                'GMX-Adresse als Benutzernamen verwenden. Bei Zwei-Faktor-Anmeldung '
                                'ein GMX-App-Passwort in Sortware speichern.')
                else:
                    meldung += ' Bitte IMAP-Freigabe, Benutzername und gegebenenfalls App-Passwort prüfen.'
                raise RuntimeError(meldung)
            _ok(imap.select('INBOX', readonly=True))
            _, validity = imap.response('UIDVALIDITY')
            if not validity or not validity[0] or not validity[0].isdigit():
                raise RuntimeError('Das Postfach meldet keine gültige IMAP-UIDVALIDITY.')
            uidvalidity = validity[0].decode('ascii')
            letzte = stand.get('uid', 0) if stand.get('uidvalidity') == uidvalidity else 0
            liste = _ok(imap.uid('search', None, 'UID', f'{letzte+1}:*',
                                 'SUBJECT', f'"{reisevertrag.BETREFF}"'))
            uids = sorted({int(wert) for zeile in liste if zeile for wert in zeile.split()
                           if wert.isdigit() and int(wert) > letzte})
            for uid in uids[:_ABRUFLIMIT]:
                meta = _ok(imap.uid('fetch', str(uid), '(RFC822.SIZE INTERNALDATE)'))
                metadata = b' '.join(m for m in meta if isinstance(m, bytes))
                groesse = re.search(rb'RFC822\.SIZE (\d+)', metadata)
                ankunft = _ankunft(metadata)
                if not groesse or not ankunft or int(groesse[1]) > reisevertrag.MAX_MAIL_BYTES:
                    antworten.append((uid, ankunft, b''))
                    continue
                daten = _ok(imap.uid('fetch', str(uid), '(BODY.PEEK[])'))
                raw = next((teil[1] for teil in daten if isinstance(teil, tuple)), b'')
                antworten.append((uid, ankunft, raw))
    except socket.gaierror:
        raise RuntimeError('Der IMAP-Servername konnte nicht aufgelöst werden. Bitte Servername und Netzwerk prüfen.') from None
    except ssl.SSLCertVerificationError as exc:
        grund = getattr(exc, 'verify_message', '')
        meldung = 'Das Zertifikat des IMAP-Servers konnte nicht geprüft werden.'
        if grund:
            meldung += f'\n\nZertifikatsprüfung ({konfig["host"]}): {grund}'
        raise RuntimeError(meldung) from None
    except ssl.SSLError:
        raise RuntimeError('Die verschlüsselte IMAP-Verbindung konnte nicht aufgebaut werden. Bitte den Port für direktes SSL/TLS prüfen (meist 993).') from None
    except TimeoutError:
        raise RuntimeError('Der IMAP-Server antwortet nicht rechtzeitig. Bitte Server, Port und Netzwerk prüfen.') from None
    except (OSError, imaplib.IMAP4.abort):
        raise RuntimeError('Die IMAP-Verbindung konnte nicht aufgebaut werden oder wurde unterbrochen. Bitte Server, Port und Netzwerk prüfen.') from None
    except imaplib.IMAP4.error:
        raise RuntimeError('Der IMAP-Server hat den Postfachabruf abgelehnt.') from None
    if storage.data_dir() != datenprofil:
        raise RuntimeError('Das Datenprofil wurde während des IMAP-Abrufs gewechselt.')
    angenommen, ignoriert = reisevertrag.antworten_verbuchen(profil, konfig, uidvalidity, antworten)
    return angenommen, ignoriert, len(uids) > _ABRUFLIMIT
