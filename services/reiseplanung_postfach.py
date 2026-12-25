"""Read-only, non-binding Reiseplanung replies. Never creates a contract."""
import imaplib
import re
import ssl
from email import policy
from email.errors import HeaderParseError
from email.parser import BytesParser

from core import reisevertrag, storage
from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from core.reise_rueckmeldung import RUECKMELDUNGEN
from services.https_zertifikate import verifizierter_kontext
from services.reisevertrag_postfach import _ankunft, _ok

LIMIT = 100
_REF = r'[A-Za-z0-9][A-Za-z0-9._/-]{0,79}'
_SUBJECT = re.compile(
    rf'(?:(?:re|aw|sv):\s*)*Reiseplanung\s+({_REF})\s+[-–—]\s+'
    '(' + '|'.join(map(re.escape, RUECKMELDUNGEN.values())) + ')', re.IGNORECASE)
_MAX_PREVIEW = 6000


def _planungen(profil):
    index = firmenprofil_index(storage.load_profiles())
    planungen = {}
    for rec in storage.load_belege():
        if rec.get('typ') != 'Reiseplanung' or beleg_profilname(rec, index) != profil['profil_name']:
            continue
        nummer = str(rec.get('rechnungsnummer') or '').strip()
        if not re.fullmatch(_REF, nummer):
            continue
        adresse = str((rec.get('empfaenger') or {}).get('email') or '').strip().casefold()
        if adresse:
            planungen.setdefault(nummer.casefold(), set()).add(adresse)
    return planungen


def _kopf(roh, *, klaerung=False):
    try:
        msg = BytesParser(policy=policy.default).parsebytes(roh, headersonly=True)
        if msg.defects or any(len(msg.get_all(feld, [])) != 1 for feld in ('Subject', 'From')):
            return None
        if str(msg.get('Auto-Submitted') or 'no').strip().casefold() != 'no':
            return None
        subject, sender = msg['Subject'], msg['From']
        if subject.defects or sender.defects:
            return None
        match = _SUBJECT.fullmatch(str(subject).strip())
        adressen = sender.addresses
        if len(adressen) != 1:
            return None
        if match:
            nummer, art = match.groups()
            kanonisch = next(w for w in RUECKMELDUNGEN.values() if w.casefold() == art.casefold())
        elif klaerung and (hinweis := re.search(
                rf'\bReiseplanung\b(?:\s+({_REF})(?=$|\s|:))?', str(subject), re.IGNORECASE)):
            nummer, kanonisch = hinweis[1] or "", "Rückfrage"
        else:
            return None
        adresse = adressen[0].addr_spec
        message_id = msg.get_all('Message-ID', ())
        return nummer, kanonisch, adresse, str(message_id[0]).strip()[:255] if len(message_id) == 1 else ''
    except (HeaderParseError, ValueError, TypeError, UnicodeError, IndexError):
        return None


def _zuordnen(roh, planungen):
    kopf = _kopf(roh)
    if kopf is None:
        return None
    nummer, art, adresse, _ = kopf
    if nummer.casefold() not in planungen:
        return None
    erwartete = planungen[nummer.casefold()]
    if erwartete is None or adresse.casefold() in erwartete:
        return nummer, art, adresse
    return None


def _vorschau(roh):
    try:
        msg = BytesParser(policy=policy.default).parsebytes(roh)
        teil = msg.get_body(preferencelist=('plain', 'html'))
        if teil is None or teil.is_attachment():
            return ''
        text = teil.get_content()
        if not isinstance(text, str):
            return ''
        if teil.get_content_subtype() == 'html':
            parser = reisevertrag._HtmlMailText()
            parser.feed(text)
            parser.close()
            text = ''.join(parser.teile)
        text = ''.join(zeichen for zeichen in text if zeichen in '\n\t' or zeichen.isprintable()).strip()
        return text[:_MAX_PREVIEW] + ('\n\n[Vorschau gekürzt]' if len(text) > _MAX_PREVIEW else '')
    except (ValueError, TypeError, LookupError, UnicodeError):
        return ''


def rueckmeldungen_abrufen(profil, *, suchnummer='', imap_factory=imaplib.IMAP4_SSL, transport=None):
    suchnummer = suchnummer.strip()
    if suchnummer:
        # Explicit mailbox lookup for old or external plans. No association
        # with a local record and no claim that the sender was verified.
        if not re.fullmatch(_REF, suchnummer):
            raise ValueError('Bitte eine gültige Reiseplanungsnummer eingeben, z. B. RP-123.')
        planungen = {suchnummer.casefold(): None}
        suche = f'"Reiseplanung {suchnummer}"'
    else:
        planungen = _planungen(profil)
        if not planungen:
            return [], False, False
        suche = '"Reiseplanung"'
    zeilen, begrenzt, _, _ = (transport or imap_reiseplanung)(
        profil, suche, lambda roh: _zuordnen(roh, planungen), imap_factory=imap_factory)
    return [(uid, *treffer, zeit, text) for uid, treffer, zeit, text in zeilen], begrenzt, True


def imap_reiseplanung(profil, suche, klassifizieren, *, imap_factory=imaplib.IMAP4_SSL,
                      uidvalidity_noetig=False, suchfeld='SUBJECT'):
    datenprofil = storage.data_dir()
    konfig = reisevertrag.postfach(profil)
    passwort = reisevertrag.postfach_passwort(profil) if konfig else ''
    if not konfig or not passwort:
        raise ValueError('Für dieses Unternehmen ist kein IMAP-Postfach mit Passwort eingerichtet.')
    if storage.data_dir() != datenprofil:
        raise RuntimeError('Das Datenprofil wurde gewechselt. Bitte erneut abrufen.')
    ergebnis = []
    validity = None
    try:
        with imap_factory(konfig['host'], konfig['port'],
                          ssl_context=verifizierter_kontext(), timeout=15) as imap:
            try:
                _ok(imap.login(konfig['benutzer'], passwort))
            except imaplib.IMAP4.abort:
                raise
            except (imaplib.IMAP4.error, RuntimeError, UnicodeError):
                raise RuntimeError('IMAP-Anmeldung fehlgeschlagen. Bitte Postfach, Zugangsdaten '
                                   'und gegebenenfalls das App-Passwort prüfen.') from None
            _ok(imap.select('INBOX', readonly=True))
            if uidvalidity_noetig:
                _, daten = imap.response('UIDVALIDITY')
                if not daten or not daten[0] or not daten[0].isdigit():
                    raise RuntimeError('Das Postfach meldet keine gültige IMAP-UIDVALIDITY.')
                validity = int(daten[0])
            liste = _ok(imap.uid('search', None, 'UNDELETED', suchfeld, suche))
            uids = sorted({int(wert) for zeile in liste if zeile for wert in zeile.split()
                           if wert.isdigit()}, reverse=True)
            teilmenge = uids[:LIMIT]
            if teilmenge:
                suchmenge = ','.join(map(str, teilmenge))
                felder = '(UID RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT AUTO-SUBMITTED MESSAGE-ID)])'
                header = _ok(imap.uid('fetch', suchmenge, felder))
                for position, eintrag in enumerate(header):
                    if not isinstance(eintrag, tuple) or len(eintrag) != 2:
                        continue
                    meta, roh = eintrag
                    # IMAP attribute order is server-dependent; UID can follow the literal.
                    if position + 1 < len(header) and isinstance(header[position + 1], bytes):
                        meta += b' ' + header[position + 1]
                    uid = re.search(rb'\bUID (\d+)', meta)
                    laenge = re.search(rb'\bRFC822\.SIZE (\d+)', meta)
                    if not uid or int(uid[1]) not in teilmenge or len(roh) > reisevertrag.MAX_MAIL_BYTES:
                        continue
                    treffer = klassifizieren(roh)
                    if not treffer:
                        continue
                    vorschau = ''
                    if laenge and int(laenge[1]) <= reisevertrag.MAX_MAIL_BYTES:
                        if storage.data_dir() != datenprofil:
                            raise RuntimeError('Das Datenprofil wurde gewechselt. Bitte erneut abrufen.')
                        daten = _ok(imap.uid('fetch', uid[1].decode('ascii'), '(BODY.PEEK[])'))
                        raw = next((t[1] for t in daten if isinstance(t, tuple)), b'')
                        if len(raw) <= reisevertrag.MAX_MAIL_BYTES and klassifizieren(raw) == treffer:
                            vorschau = _vorschau(raw)
                        elif raw:
                            continue
                    ergebnis.append((int(uid[1]), treffer, _ankunft(meta), vorschau))
    except ssl.SSLCertVerificationError:
        raise RuntimeError('Das Zertifikat des IMAP-Servers konnte nicht geprüft werden.') from None
    except (OSError, imaplib.IMAP4.error):
        raise RuntimeError('Der IMAP-Abruf ist fehlgeschlagen. Bitte Netzwerk, Server und Port prüfen.') from None
    if storage.data_dir() != datenprofil or reisevertrag.postfach(profil) != konfig:
        raise RuntimeError('Datenprofil oder Postfach wurden gewechselt. Bitte erneut abrufen.')
    return sorted(ergebnis, key=lambda x: x[0], reverse=True), len(uids) > LIMIT, validity, konfig
