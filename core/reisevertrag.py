"""Ausgabeversionen und dokumentierte E-Mail-Annahmen für Reiseangebote."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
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


class ReiseangebotsdatenFehlen(ValueError):
    """Fehlende oder ungültige Daten blockieren Ausgabe, nicht Layoutvorschau."""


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


def aerion_postfach_binden(profil, konto):
    """Nur Fachrouting-Metadaten übernehmen; Passwörter verbleiben in Aerion."""
    if konto.get("imap_security") != "tls":
        raise ValueError("Das Reise-Antwortkonto benötigt IMAP mit TLS.")
    adresse=_adresse(konto.get("address"))
    neu={"adresse":adresse,"host":konto["imap_host"],"port":int(konto["imap_port"]),
         "benutzer":konto["username"],"automatisch":True,"aerion":True}
    with storage.transaction():
        daten=_postfach_daten(profil);alt=daten.get("imap") or {}
        # Never strand outstanding offers by changing the reply mailbox.
        vorher=tuple(alt.get(k) for k in ("adresse","host","port","benutzer"))
        nachher=tuple(neu[k] for k in ("adresse","host","port","benutzer"))
        if alt and vorher!=nachher:
            if any(not v.get("annahme") and datetime.fromisoformat(v["endet_utc"])>datetime.now(timezone.utc) for v in angebote(profil)):
                raise ValueError("Offene Reiseangebote verwenden das bisherige Antwortpostfach. Zuerst dieses Konto in Mailkonten einrichten und auswählen.")
            daten.pop("imap_stand",None)
        daten["imap"]=neu
        storage.save_document(_pfad(profil,"-imap"),daten)
    return neu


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


def _angebotsdaten(record, profil, adresse):
    """Gemeinsame Prüfung ohne PDF-Erzeugung oder Änderungen an der Ablage."""
    werte = record.get('formular_werte') or {}
    from core.reisevertrag_formular import VERBINDLICH, pauschalreise_angaben
    fehler = []

    def pruefe(funktion, *args):
        try:
            return funktion(*args)
        except ValueError as exc:
            fehler.append(str(exc))
            return None

    if record.get('typ') != 'Reiseplanung':
        fehler.append('Nur eine Reiseplanung kann als Reisevertrag bereitgestellt werden.')
    if record.get('status') in ('storniert', 'abgebrochen') or record.get('historische_fassung'):
        fehler.append('Stornierte, abgebrochene oder historische Reiseplanungen können nicht neu ausgegeben werden.')
    if werte.get('vertrag.modus') != VERBINDLICH:
        fehler.append('Unter „Allgemein“, direkt unter dem Dokumenttyp, die Angebotsart „Verbindliches Reiseangebot“ wählen.')
    leistung = str(werte.get('vertrag.leistung') or '').strip()
    if not leistung:
        fehler.append('Verbindliche Reiseleistungen und Bedingungen eintragen.')
    try:
        gueltig = datetime.strptime(str(werte.get('vertrag.gueltig_bis') or ''), '%d.%m.%Y').date()
        endet = datetime.combine(gueltig + timedelta(days=1), time.min).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        fehler.append('Ein gültiges Angebotsdatum „Gültig bis“ eintragen.')
        gueltig = endet = None
    if endet is not None and datetime.now(timezone.utc) >= endet:
        fehler.append('Das Angebot ist bereits abgelaufen. Bitte die Angebotsfrist aktualisieren.')

    preis = pruefe(_zahl, werte.get('vertrag.preis'), 'Gesamtpreis')
    waehrung = str(werte.get('vertrag.waehrung') or 'EUR')
    if waehrung not in {'EUR', 'USD', 'GBP', 'CHF', 'CZK'}:
        fehler.append('Eine unterstützte Vertragswährung wählen.')
    modus = werte.get('vertrag.vorauszahlung') or KEINE
    anzahlung, anteil, frist = Decimal(0), None, None
    if modus == VOLL:
        anzahlung = preis
    elif modus == PROZENT:
        anteil = pruefe(_zahl, werte.get('vertrag.anteil'), 'Teilzahlung in Prozent')
        if anteil is not None and anteil >= 100:
            fehler.append('Für eine Teilzahlung bitte weniger als 100 Prozent angeben.')
        elif anteil is not None and preis is not None:
            anzahlung = (preis * anteil / 100).quantize(_MONEY, rounding=ROUND_HALF_UP)
        else:
            anzahlung = None
    elif modus == BETRAG:
        anzahlung = pruefe(_zahl, werte.get('vertrag.festbetrag'), 'Teilzahlung als Festbetrag')
    elif modus != KEINE:
        fehler.append('Eine gültige Vorauszahlungsart wählen.')
    if (modus in (PROZENT, BETRAG) and preis is not None and anzahlung is not None
            and not 0 < anzahlung < preis and not (anteil is not None and anteil >= 100)):
        fehler.append('Die Teilzahlung muss mindestens eine Währungsuntereinheit betragen und unter dem Gesamtpreis liegen.')
    if modus in (VOLL, PROZENT, BETRAG):
        frist = pruefe(_zahl, werte.get('vertrag.zahlungsfrist'), 'Vorauszahlungsfrist')
        if frist is not None:
            if frist != frist.to_integral_value() or not 1 <= frist <= 365:
                fehler.append('Die Vorauszahlungsfrist in ganzen Tagen angeben (1 bis 365).')
            else:
                frist = int(frist)
    pauschal = pruefe(pauschalreise_angaben, werte)
    nummer = str(record.get('rechnungsnummer') or '')
    if not nummer or not record.get('id'):
        fehler.append('Die Reiseplanung zuerst speichern.')
    if profil is None:
        fehler.append('Der Reiseplanung ein gespeichertes Unternehmen zuordnen.')
    elif not adresse:
        fehler.append('Unter Firmenprofil > Mailkonten das Aerion-Antwortkonto für Reiseangebote auswählen.')
    kunde = record.get('empfaenger') or {}
    if not str(kunde.get('name') or '').strip():
        fehler.append('Den Namen des Empfängers eintragen.')
    try:
        _adresse(kunde.get('email'))
    except ValueError:
        fehler.append('Eine gültige E-Mail-Adresse beim Empfänger eintragen.')
    if fehler:
        raise ReiseangebotsdatenFehlen('Für „Reisevertrag aus Reiseplanung“ bitte Folgendes prüfen:\n\n'
                         + '\n'.join('• ' + meldung for meldung in fehler))
    return werte, pauschal, leistung, gueltig, endet, preis, waehrung, modus, anzahlung, anteil, frist, nummer


def _bedingungen(record, profil, adresse):
    (werte, pauschal, leistung, gueltig, endet, preis, waehrung, modus, anzahlung,
     anteil, frist, nummer) = _angebotsdaten(record, profil, adresse)
    kunde = record.get('empfaenger') or {}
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
                reise_snapshot={'formular_werte': copy.deepcopy({
                    k: v for k, v in werte.items() if pauschal or
                    (k != 'vertrag.reiseart' and not k.startswith('vertrag.pauschal.'))}),
                                'ausgabe': copy.deepcopy(record.get('ausgabe') or {})},
                firma_snapshot=firma_snapshot, kunde_snapshot=kunde_snapshot,
                **({'pauschalreise': [{'label': label, 'text': text} for label, text in pauschal]}
                   if pauschal else {}))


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


def vorschau_aus_planung(record, *, issuer=""):
    return bereitstellen(record, speichern=False, issuer=issuer)


def bereitstellen(record, *, speichern=True, vorschau=None, issuer=""):
    """Gleiche Konditionen immer mit demselben Code und exakt derselben PDF ausgeben."""
    profile = storage.load_profiles()
    name = beleg_profilname(record, firmenprofil_index(profile))
    profil = next((p for p in profile if p['profil_name'] == name), None)
    with storage.transaction():
        adresse = postfach(profil).get('adresse') if profil is not None else None
        basis = _bedingungen(record, profil, adresse)
        # New offer author is not the author of the underlying itinerary.
        if isinstance(issuer, str) and issuer.strip():
            basis['issuer'] = issuer.strip()

        daten = _daten(profil)
        jetzt = datetime.now(timezone.utc)
        bisher = daten.setdefault('angebote', [])
        for version in reversed(bisher):
            if all(version.get(k) == wert for k, wert in basis.items()):
                if vorschau is not None and version['pdf_sha256'] != vorschau['pdf_sha256']:
                    raise ValueError('Eine andere Reisefassung wurde inzwischen ausgegeben. Bitte neue Vorschau öffnen.')
                return version
        from services.vertragsakte import reisevorlage_fuer
        _, vorlage = reisevorlage_fuer(profil)
        # Zentrale Designvorlage oder aktive Firmenvariante: schon die
        # erste ausgewählte Fassung ist eine echte ReportLab-Vertragsvorlage.
        digest = hashlib.sha256(json.dumps(
            vorlage["spec"], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        vorlagenstand = [vorlage["meta"]["id"], vorlage["revision"], vorlage.get("basis_id"),
                        vorlage.get("basis_revision"), digest]
        if vorschau is not None:
            if (not speichern or vorschau.get("vorlagenstand") != vorlagenstand
                    or any(vorschau.get(k) != wert for k, wert in basis.items())
                    or not 0 <= (jetzt - datetime.fromisoformat(vorschau['erstellt_utc'])).total_seconds() <= 600):
                raise ValueError('Reiseplanung, Vorlage oder Vorschau ist nicht mehr aktuell. Bitte neue Vorschau öffnen.')
            pdf = angebot_pdf_bytes(vorschau)
            if hashlib.sha256(pdf).hexdigest() != vorschau.get('pdf_sha256'):
                raise ValueError('Die PDF-Vorschau konnte nicht geprüft werden.')
            version = vorschau.copy()
        else:
            version = dict(basis, code=secrets.token_hex(20), erstellt_utc=jetzt.isoformat(),
                           vorlagenstand=vorlagenstand)
            from pdfs.reisevertrag import entwurf_spec
            from integrations.reportlab_designer.vendor.app.render import render_pdf
            from integrations.reportlab_designer.vendor.app.spec import load_spec

            pdf = render_pdf(load_spec(entwurf_spec(vorlage["spec"], version)))
            version['pdf'] = base64.b64encode(pdf).decode('ascii')
            version['pdf_sha256'] = hashlib.sha256(pdf).hexdigest()
        if not speichern:
            return version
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
    # Mailprogramme dürfen die Erklärung umbrechen; Inhalt und Code müssen identisch bleiben.
    if re.sub(r'[ \t\n]+', ' ', text.strip()) != annahmetext(version).replace('\n', ' '):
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
