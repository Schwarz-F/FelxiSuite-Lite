"""Ausgabeversionen und dokumentierte E-Mail-Annahmen für Reiseangebote."""
from __future__ import annotations

import base64
import copy
import hashlib
import os
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email import policy
from email.headerregistry import Address
from email.errors import HeaderParseError
from email.parser import BytesParser
from html.parser import HTMLParser
from urllib.parse import quote

from core import secrets_store, storage
from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from core.reisevertrag_formular import BETRAG, KEINE, PROZENT, VERBINDLICH, VOLL

BETREFF = 'Sortware-Reisevertrag'
MAX_MAIL_BYTES = 512 * 1024
_MONEY = Decimal('0.01')


def aktiv(record):
    return (record.get('typ') == 'Reiseplanung' and
            (record.get('formular_werte') or {}).get('vertrag.modus') == VERBINDLICH)


def firmen_id(profil):
    return str(profil.get('id') or profil.get('uuid') or profil.get('uid') or profil['profil_name'])


def _schluessel(profil):
    return hashlib.sha256(firmen_id(profil).encode('utf-8')).hexdigest()


def _pfad(profil, suffix=''):
    return os.path.join(storage.data_dir(), 'reisevertraege', _schluessel(profil) + suffix + '.json')


def _daten(profil):
    return storage.load_document(_pfad(profil), {})


def _postfach_daten(profil):
    return storage.load_document(_pfad(profil, '-imap'), {})


def _adresse(wert):
    try:
        adresse = Address(addr_spec=str(wert or '').strip())
        if adresse.username and adresse.domain and not any(c.isspace() for c in adresse.addr_spec):
            return adresse.addr_spec
    except (HeaderParseError, TypeError, ValueError):
        pass
    raise ValueError('Bitte eine gültige E-Mail-Adresse eingeben.')


def postfach(profil):
    return _postfach_daten(profil).get('imap') or {}


def postfach_speichern(profil, adresse, host, port, benutzer, passwort, *, automatisch=True):
    adresse = _adresse(adresse)
    host = host.strip()
    if not re.fullmatch(r'[a-zA-Z0-9.-]+', host) or not 1 <= port <= 65535:
        raise ValueError('Bitte IMAP-Server und TLS-Port prüfen.')
    benutzer = benutzer.strip() or adresse
    secret = 'reise_imap_' + _schluessel(profil)
    altes_passwort = None
    try:
        with storage.transaction():
            daten = _postfach_daten(profil)
            vorher = daten.get('imap') or {}
            neu = dict(adresse=adresse, host=host, port=port, benutzer=benutzer,
                       automatisch=bool(automatisch))
            if not passwort and (not vorher or vorher.get('benutzer') != benutzer
                                 or vorher.get('host') != host):
                raise ValueError('Für dieses Postfach ist ein Passwort erforderlich.')
            if any(vorher.get(k) != neu[k] for k in ('adresse', 'host', 'port', 'benutzer')):
                daten.pop('imap_stand', None)
            daten['imap'] = neu
            storage.save_document(_pfad(profil, '-imap'), daten)
            if passwort:
                bisher = secrets_store.get_secret(secret)
                secrets_store.set_secret(secret, passwort)
                altes_passwort = bisher
    except Exception:
        if altes_passwort is not None:
            secrets_store.set_secret(secret, altes_passwort)
        raise


def postfach_passwort(profil):
    return secrets_store.get_secret('reise_imap_' + _schluessel(profil))


def angebote(profil):
    return _daten(profil).get('angebote') or []


def _zahl(wert, label):
    text = str(wert if wert is not None else '').strip()
    if not re.fullmatch(r'[0-9]+(?:[.,][0-9]{1,2})?', text):
        raise ValueError(f'{label} bitte als Zahl mit bis zu zwei Nachkommastellen eingeben.')
    try:
        zahl = Decimal(text.replace(',', '.'))
        if not 0 < zahl <= 999_999_999:
            raise ValueError(f'{label} muss größer als null sein und im zulässigen Bereich liegen.')
        return zahl
    except InvalidOperation as exc:
        raise ValueError(f'{label} ist ungültig.') from exc


def _bedingungen(record, profil, adresse):
    werte = record.get('formular_werte') or {}
    leistung = str(werte.get('vertrag.leistung') or '').strip()
    if not leistung:
        raise ValueError('Bitte die verbindlichen Reiseleistungen und Bedingungen im Vertragsregister angeben.')
    try:
        gueltig = datetime.strptime(str(werte.get('vertrag.gueltig_bis') or ''), '%d.%m.%Y').date()
        endet = datetime.combine(gueltig + timedelta(days=1), time.min).astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValueError('Bitte ein gültiges Angebotsdatum „Gültig bis“ eintragen.') from exc
    preis = _zahl(werte.get('vertrag.preis'), 'Gesamtpreis')
    waehrung = str(werte.get('vertrag.waehrung') or 'EUR')
    if waehrung not in {'EUR', 'USD', 'GBP', 'CHF', 'CZK'}:
        raise ValueError('Bitte eine unterstützte Vertragswährung wählen.')
    modus = werte.get('vertrag.vorauszahlung') or KEINE
    anzahlung, anteil, frist = Decimal(0), None, None
    if modus == VOLL:
        anzahlung = preis
    elif modus == PROZENT:
        anteil = _zahl(werte.get('vertrag.anteil'), 'Teilzahlung in Prozent')
        if anteil >= 100:
            raise ValueError('Für eine Teilzahlung bitte weniger als 100 Prozent angeben.')
        anzahlung = (preis * anteil / 100).quantize(_MONEY, rounding=ROUND_HALF_UP)
    elif modus == BETRAG:
        anzahlung = _zahl(werte.get('vertrag.festbetrag'), 'Teilzahlung als Festbetrag')
    elif modus != KEINE:
        raise ValueError('Bitte eine gültige Vorauszahlungsart wählen.')
    if modus in (PROZENT, BETRAG) and not 0 < anzahlung < preis:
        raise ValueError('Die Teilzahlung muss mindestens eine Währungsuntereinheit betragen und unter dem Gesamtpreis liegen.')
    if anzahlung:
        frist = _zahl(werte.get('vertrag.zahlungsfrist'), 'Vorauszahlungsfrist')
        if frist != frist.to_integral_value() or not 1 <= frist <= 365:
            raise ValueError('Bitte die Vorauszahlungsfrist in ganzen Tagen angeben (1 bis 365).')
        frist = int(frist)
    kunde = record.get('empfaenger') or {}
    nummer = str(record.get('rechnungsnummer') or '')
    if not nummer or not record.get('id'):
        raise ValueError('Bitte die Reiseplanung zuerst speichern.')
    # Die Vertrags-PDF wird bereits bei der Ausstellung vollständig eingefroren.
    # Reiseinhalte, Empfängerdaten und Briefkopf müssen deshalb aus genau dem
    # ausgestellten Beleg stammen, nicht aus einer später geänderten Planung.
    aussteller = record.get('firma_snapshot') or profil
    firma_snapshot = {key: copy.deepcopy(aussteller[key]) for key in (
        'name', 'profil_name', 'adresse_zeilen', 'kontakt', 'logo_b64', 'logo_ext'
    ) if key in aussteller}
    firma_snapshot['name'] = (firma_snapshot.get('name') or profil.get('name')
                              or profil['profil_name'])
    # Ein ausschließlich als lokaler Dateipfad gespeichertes Logo ebenfalls
    # einfrieren; beim Empfänger existiert dieser Pfad nicht.
    if not firma_snapshot.get('logo_b64') and aussteller.get('logo_path'):
        logo = Path(aussteller['logo_path'])
        if logo.suffix.lower() in ('.png', '.jpg', '.jpeg') and logo.is_file() and logo.stat().st_size <= 5_000_000:
            firma_snapshot['logo_b64'] = base64.b64encode(logo.read_bytes()).decode('ascii')
            firma_snapshot['logo_ext'] = logo.suffix.lower()
    if not firma_snapshot.get('adresse_zeilen'):
        firma_snapshot['adresse_zeilen'] = list(profil.get('adresse_zeilen') or [])
    kunde_snapshot = copy.deepcopy(kunde)
    if not kunde_snapshot.get('adresse_zeilen'):
        strasse = str(kunde_snapshot.get('strasse') or '').strip()
        plz_ort = ' '.join(str(kunde_snapshot.get(k) or '').strip() for k in ('plz', 'ort')).strip()
        kunde_snapshot['adresse_zeilen'] = [teil for teil in (strasse, plz_ort) if teil]
    return dict(beleg_id=str(record['id']), nummer=nummer, leistung=leistung,
                gueltig_bis=gueltig.strftime('%d.%m.%Y'), endet_utc=endet.isoformat(),
                preis=f'{preis:.2f}', waehrung=waehrung, modus=modus,
                anzahlung=f'{anzahlung:.2f}', rest=f'{preis-anzahlung:.2f}',
                anteil=str(anteil) if anteil is not None else None, frist=frist,
                firma=firma_snapshot['name'],
                firma_adresse=copy.deepcopy(firma_snapshot.get('adresse_zeilen') or []),
                kunde=str(kunde.get('name') or ''),
                kunde_mail=_adresse(kunde.get('email')), antwortadresse=adresse,
                reise_snapshot={'formular_werte': copy.deepcopy(werte),
                                'ausgabe': copy.deepcopy(record.get('ausgabe') or {})},
                firma_snapshot=firma_snapshot, kunde_snapshot=kunde_snapshot)


def geld(wert, waehrung):
    formatiert = f'{Decimal(wert):,.2f}'.translate(str.maketrans(',.', '.,'))
    return f'{formatiert} {waehrung}'


def zahlungsinfo(angebot):
    if not angebot['frist']:
        return KEINE + '.'
    betrag = geld(angebot['anzahlung'], angebot['waehrung'])
    art = angebot['modus']
    if angebot['anteil']:
        art = f"{str(angebot['anteil']).replace('.', ',')} % des Gesamtpreises"
    return (f"Vorauszahlung {betrag} ({art}), fällig innerhalb von {angebot['frist']} Tagen nach Annahme. "
            f"Restbetrag {geld(angebot['rest'], angebot['waehrung'])}.")


def annahmetext(angebot):
    return '\n'.join([
        'Hiermit nehme ich das Reiseangebot zahlungspflichtig zu den genannten Bedingungen an.',
        f"Annahmecode: {angebot['code']}",
    ])


def annahmelink(angebot):
    betreff = f"{BETREFF} {angebot['code']}"
    body = quote(annahmetext(angebot).replace('\n', '\r\n'), safe='')
    return (f"mailto:{quote(angebot['antwortadresse'], safe='@')}?subject={quote(betreff, safe='')}"
            f"&body={body}")


def angebot_pdf_bytes(angebot):
    return base64.b64decode(angebot['pdf'], validate=True)


def bereitstellen(record):
    """Gleiche Konditionen immer mit demselben Code und exakt derselben PDF ausgeben."""
    profile = storage.load_profiles()
    name = beleg_profilname(record, firmenprofil_index(profile))
    profil = next((p for p in profile if p['profil_name'] == name), None)
    if profil is None:
        raise ValueError('Der Reiseplanung muss ein gespeichertes Unternehmen zugeordnet sein.')
    with storage.transaction():
        daten = _daten(profil)
        adresse = postfach(profil).get('adresse')
        if not adresse:
            raise ValueError('Bitte beim Firmenprofil zuerst das Postfach für Reiseverträge einrichten.')
        basis = _bedingungen(record, profil, adresse)
        jetzt = datetime.now(timezone.utc)
        if jetzt >= datetime.fromisoformat(basis['endet_utc']):
            raise ValueError('Das Angebot ist bereits abgelaufen. Bitte die Angebotsfrist aktualisieren.')
        bisher = daten.setdefault('angebote', [])
        for version in reversed(bisher):
            if all(version.get(k) == wert for k, wert in basis.items()):
                return version
        version = dict(basis, code=secrets.token_hex(20), erstellt_utc=jetzt.isoformat())
        from pdfs.reisevertrag import render_angebot
        pdf = render_angebot(version)
        version['pdf'] = base64.b64encode(pdf).decode('ascii')
        version['pdf_sha256'] = hashlib.sha256(pdf).hexdigest()
        bisher.append(version)
        storage.save_document(_pfad(profil), daten)
        return version


class _HtmlMailText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.teile = []
        self.versteckt = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('head', 'style', 'script'):
            self.versteckt += 1
        elif tag in ('br', 'p', 'div') and not self.versteckt:
            self.teile.append('\n')

    def handle_endtag(self, tag):
        if tag in ('head', 'style', 'script'):
            self.versteckt = max(0, self.versteckt - 1)
        elif tag in ('p', 'div') and not self.versteckt:
            self.teile.append('\n')

    def handle_data(self, data):
        if not self.versteckt:
            self.teile.append(data)


def _annahme_mime(raw, version):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    if msg.defects or len(msg.get_all('From', [])) != 1 or len(msg.get_all('Subject', [])) != 1:
        return None
    if str(msg.get('Auto-Submitted') or 'no').casefold() != 'no':
        return None
    sender = msg['From'].addresses
    if len(sender) != 1 or sender[0].addr_spec.casefold() != version['kunde_mail'].casefold():
        return None
    part = msg.get_body(preferencelist=('plain', 'html'))
    if part is None or part.is_attachment():
        return None
    try:
        text = part.get_content()
        if part.get_content_subtype() == 'html':
            parser = _HtmlMailText()
            parser.feed(text)
            parser.close()
            text = '\n'.join(zeile.strip() for zeile in ''.join(parser.teile).splitlines()
                             if zeile.strip())
    except (LookupError, UnicodeError, KeyError):
        return None
    # Nur die vollständige, unveränderte Erklärung als Annahme übernehmen.
    # Ein standardmäßig abgetrennter Mail-Signaturblock darf folgen.
    text = text.replace('\r\n', '\n').split('\n-- \n', 1)[0]
    if text.strip() != annahmetext(version):
        return None
    return sender[0].addr_spec, str(msg.get('Message-ID') or '')


def antworten_verbuchen(profil, konfig, uidvalidity, antworten):
    """Annahmen und IMAP-Fortschritt gemeinsam speichern. Erneuter Abruf ist idempotent."""
    angenommen = ignoriert = 0
    with storage.transaction():
        postfach_daten = _postfach_daten(profil)
        if postfach_daten.get('imap') != konfig:
            raise ValueError('Das Firmenpostfach wurde während des Abrufs geändert.')
        daten = _daten(profil) if antworten else {}
        versionen = {v['code']: v for v in daten.get('angebote', [])}
        stand = postfach_daten.get('imap_stand') or {}
        last_uid = stand.get('uid', 0) if stand.get('uidvalidity') == uidvalidity else 0
        for uid, ankunft, raw in antworten:
            if uid <= last_uid:
                continue
            last_uid = uid
            if not raw or not ankunft or len(raw) > MAX_MAIL_BYTES:
                ignoriert += 1
                continue
            try:
                kopf = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
                betreff = str(kopf.get('Subject') or '').strip()
            except (HeaderParseError, ValueError, UnicodeError):
                ignoriert += 1
                continue
            code = re.fullmatch(rf'{BETREFF} ([0-9a-f]{{40}})', betreff)
            version = versionen.get(code[1]) if code else None
            if (not version or version['antwortadresse'].casefold() != konfig['adresse'].casefold()
                    or not datetime.fromisoformat(version['erstellt_utc']).replace(microsecond=0) <= ankunft
                    < datetime.fromisoformat(version['endet_utc'])):
                ignoriert += 1
                continue
            if version.get('annahme'):
                continue
            try:
                identitaet = _annahme_mime(raw, version)
            except (HeaderParseError, ValueError, UnicodeError):
                identitaet = None
            if identitaet is None:
                ignoriert += 1
                continue
            sender, mail_id = identitaet
            version['annahme'] = dict(empfangen_utc=ankunft.astimezone(timezone.utc).isoformat(),
                                      absender=sender, message_id=mail_id, uid=uid,
                                      eml=base64.b64encode(raw).decode('ascii'))
            if version['frist']:
                faellig = ankunft.astimezone().date() + timedelta(days=version['frist'])
                version['annahme']['vorauszahlung_faellig'] = faellig.isoformat()
            angenommen += 1
        neu = dict(uidvalidity=uidvalidity, uid=last_uid)
        if angenommen:
            storage.save_document(_pfad(profil), daten)
        if neu != stand:
            postfach_daten['imap_stand'] = neu
            storage.save_document(_pfad(profil, '-imap'), postfach_daten)
    return angenommen, ignoriert


def imap_stand(profil):
    return _postfach_daten(profil).get('imap_stand') or {}
