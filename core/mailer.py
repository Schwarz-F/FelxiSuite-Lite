"""Outlook-/E-Mail-Anbindung und Mail-Vorlagen."""
import os
import json
import subprocess
import urllib.parse
import webbrowser
import tempfile
from collections import defaultdict

from core.storage import IS_WINDOWS, IS_MAC
from core import storage as _S
from core.berechnung import primary_konto

DEFAULT_MAIL_TEMPLATES = {
    "Rechnung": {
        "betreff": "Rechnung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie die Rechnung {nummer} vom {datum} über {betrag} EUR. "
                 "{zahlungsaufforderung}{zahlungshinweis}\n\n"
                 "Vielen Dank für Ihren Auftrag. Bei Fragen stehen wir Ihnen gerne zur "
                 "Verfügung.\n\nMit freundlichen Grüßen\n{firma}")},
    "Reiseplanung": {
        "betreff": "Ihre Reiseplanung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie die Reiseplanung {nummer} vom {datum} "
                 "mit den Reise- und Hoteloptionen im PDF.\n\n"
                 "Bitte prüfen Sie die Vorschläge und teilen Sie uns mit, "
                 "ob die Planung für Sie passt, Sie absagen möchten oder "
                 "Änderungswünsche haben. Bei mehreren Hotels nennen Sie "
                 "bitte Ihre bevorzugte Option.\n\n"
                 "Alle Preise und Verfügbarkeiten sind unverbindlich; "
                 "mit einer Rückmeldung wird keine Buchung ausgelöst.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Quittung": {
        "betreff": "Ihre Quittung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "vielen Dank für Ihren Einkauf. Anbei erhalten Sie Ihre Quittung {nummer} "
                 "vom {datum} über {betrag} EUR.\n\n"
                 "Wir freuen uns, Sie bald wieder begrüßen zu dürfen.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Kassenbon": {
        "betreff": "Ihr Beleg {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "vielen Dank für Ihren Einkauf. Anbei erhalten Sie Ihren Beleg {nummer} "
                 "vom {datum} über {betrag} EUR.\n\n"
                 "Wir freuen uns, Sie bald wieder begrüßen zu dürfen.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Anforderung": {
        "betreff": "Zahlungsanforderung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie die Zahlungsanforderung {nummer} vom {datum} über "
                 "{betrag} EUR. Bitte begleichen Sie den Betrag bis zum {faellig}."
                 "{zahlungshinweis}\n\n"
                 "Bei Fragen stehen wir Ihnen gerne zur Verfügung.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Storno": {
        "betreff": "Stornorechnung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie die Stornorechnung {nummer} zum Beleg {storno_fuer} "
                 "vom {datum}. Der ursprüngliche Beleg wurde vollständig storniert, alle "
                 "Positionen wurden gegengebucht.\n\n"
                 "Bereits geleistete Zahlungen werden selbstverständlich erstattet bzw. "
                 "verrechnet.\n\nBei Fragen stehen wir Ihnen gerne zur Verfügung.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Mahnung": {
        "betreff": "{stufe}. Mahnung zur Rechnung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "trotz Fälligkeit konnten wir zur Rechnung {nummer} noch keinen "
                 "vollständigen Zahlungseingang feststellen. Anbei erhalten Sie die "
                 "{stufe}. Mahnung.\n\n"
                 "Bitte begleichen Sie den offenen Betrag {mahnforderung} bis zum "
                 "{faellig}.{zahlungshinweis}\n\n"
                 "Sollte sich Ihre Zahlung mit dieser E-Mail überschnitten haben, "
                 "betrachten Sie diese Nachricht bitte als gegenstandslos.\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
        "Lieferschein": {
        "betreff": "Lieferschein {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie den Lieferschein {nummer} vom {datum}"
                 "{bestellbezug}. Bitte prüfen Sie die Lieferung auf "
                 "Vollständigkeit.\n\nMit freundlichen Grüßen\n{firma}")},
    "Gutschein": {
        "betreff": "Ihr Gutschein {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie Ihren Gutschein {nummer} über {betrag} "
                 "EUR. Der Gutschein ist drei Jahre gültig und bei uns "
                 "einlösbar.\n\nViel Freude damit!\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
    "Bestellung": {
        "betreff": "Ihre Bestellung {nummer} – {firma}",
        "text": ("{anrede}\n\n"
                 "vielen Dank für Ihre Bestellung {nummer} vom {datum} über "
                 "{betrag} EUR. Anbei erhalten Sie die zugehörigen "
                 "Unterlagen.\n\nMit freundlichen Grüßen\n{firma}")},
    "Bestellung_Komplett": {
        "betreff": "Ihre Bestellung {nummer} – alle Unterlagen – {firma}",
        "text": ("{anrede}\n\n"
                 "anbei erhalten Sie sämtliche Dokumente zu Ihrer "
                 "Bestellung {nummer} ({dokumente}).\n\n"
                 "Mit freundlichen Grüßen\n{firma}")},
}


# Upgrade a byte-identical old stock mail on read, not individually authored
# templates. Previously the stock invoice always demanded the gross amount.
ALT_RECHNUNGS_MAILTEXT = DEFAULT_MAIL_TEMPLATES["Rechnung"]["text"].replace(
    "{zahlungsaufforderung}", "Bitte begleichen Sie den Betrag bis zum {faellig}.")


def rechnung_mailtext_normalisieren(typ, text):
    return DEFAULT_MAIL_TEMPLATES["Rechnung"]["text"] if (
        typ == "Rechnung" and text == ALT_RECHNUNGS_MAILTEXT) else text


def load_mail_overrides():
    t = {}
    saved = _S.load_document(_S.MAIL_PATH, {})
    for k, v in (saved.items() if isinstance(saved, dict) else ()):
        if isinstance(k, str) and isinstance(v, dict):
            # Ein aus alten Versionen wortgleich gespeichertes Rechnungs-
            # Template ist keine echte Reiseplanungs-Vorlage. Nur diesen
            # eindeutigen Altfall reparieren; frei verfasste Texte bewahren.
            if k == "Reiseplanung" and v.get("text") in (DEFAULT_MAIL_TEMPLATES["Rechnung"]["text"], ALT_RECHNUNGS_MAILTEXT):
                continue
            # Auch frei konfigurierte Typen und Auftragsarten erhalten
            # eine persistente Vorlage. Frühere Versionen warfen die
            # unbekannten Schlüssel beim nächsten Start stillschweigend weg.
            t.setdefault(k, {}).update({x: str(v.get(x, ""))
                for x in ("betreff", "text", "html", "absender", "reply_to",
                          "empfaengerregel", "anlage", "antwortmodus", "ausloeser")
                if x in v})
    return t


def load_mail_templates():
    templates = {k: dict(v) for k, v in DEFAULT_MAIL_TEMPLATES.items()}
    for key, override in load_mail_overrides().items():
        templates.setdefault(key, {}).update(override)
    return templates


def save_mail_templates(t):
    _S.save_document(_S.MAIL_PATH, t)


MAIL_TEMPLATES = load_mail_templates()


import mimetypes
from email.message import EmailMessage
def _write_eml(to, subject, body, attachments=None, *, html_body=None,
               reply_to="", anhang_erforderlich=False):
    msg = EmailMessage()
    msg["To"] = to or ""
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["X-Unsent"] = "1"
    msg.set_content(body)
    if html_body is not None:
        msg.add_alternative(html_body, subtype='html')
    for att in attachments or []:
        if att and (anhang_erforderlich or os.path.isfile(att)):
            ctype, _ = mimetypes.guess_type(att)
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            with open(att, "rb") as f:
                msg.add_attachment(f.read(), maintype=maintype,
                                   subtype=subtype,
                                   filename=os.path.basename(att))
    fd, path = tempfile.mkstemp(suffix=".eml")
    with os.fdopen(fd, "wb") as f:
        f.write(bytes(msg))
    return path

def open_outlook_mail(to, subject, body, attachment=None, attachments=None, *,
                      html_body=None, anhang_erforderlich=False,
                      absender="", reply_to="", mailto_erlaubt=True):
    alle = [a for a in ([attachment] if attachment else [])
            + list(attachments or []) if a]
    if anhang_erforderlich and (not alle or not all(os.path.isfile(pfad) for pfad in alle)):
        return False, 'Der Pflichtanhang fehlt.'

    def eml_schreiben():
        return _write_eml(to, subject, body, alle, html_body=html_body,
                          reply_to=reply_to, anhang_erforderlich=anhang_erforderlich)

    konto_hinweis = (" Bitte das gewünschte Absenderkonto im Mailprogramm prüfen."
                     if absender else "")
    if IS_WINDOWS:
        try:
            import win32com.client
            try:
                outlook = win32com.client.GetActiveObject("Outlook.Application")
            except Exception:
                outlook = win32com.client.Dispatch("Outlook.Application")
            mail = outlook.CreateItem(0)
            if absender:
                konten = outlook.Session.Accounts
                konto = next((k for k in konten
                              if str(k.SmtpAddress).casefold() == absender.casefold()), None)
                if konto is None:
                    raise ValueError("Das gewünschte Outlook-Konto ist nicht verfügbar.")
                mail.SendUsingAccount = konto
            if reply_to:
                mail.ReplyRecipients.Add(reply_to)
            mail.To = to or ""
            mail.Subject = subject
            if html_body is None:
                mail.Body = body
            else:
                mail.HTMLBody = html_body
            for att in alle:
                if att and (anhang_erforderlich or os.path.isfile(att)):
                    mail.Attachments.Add(os.path.abspath(att))
            mail.Display(False)
            return True, None
        except Exception:
            pass  # klassisches Outlook fehlt / "New Outlook" ohne COM
    elif IS_MAC:
        def _osascript(quelltext, timeout=20):
            return subprocess.run(
                ["osascript", "-e", quelltext],
                capture_output=True, text=True, timeout=timeout)

        # Outlook erkennen: klassisches Office-365-Outlook
        # (com.microsoft.Outlook) UND das Mac-App-Store-/"Neue"-Outlook
        # (com.microsoft.Outlook.ForMac) – beide Namen lauten
        # "Microsoft Outlook", unterscheiden sich aber in der
        # Automatisierbarkeit.
        gefunden = None
        for bundle_id in ("com.microsoft.Outlook",
                          "com.microsoft.Outlook.ForMac"):
            try:
                check = _osascript(
                    f'id of application id "{bundle_id}"', timeout=8)
            except Exception:
                check = None
            if check is not None and check.returncode == 0 \
                    and check.stdout.strip():
                gefunden = bundle_id
                break
        if gefunden is None:
            try:
                check = _osascript('id of application "Microsoft Outlook"',
                                   timeout=8)
                if check.returncode == 0 and check.stdout.strip():
                    gefunden = "com.microsoft.Outlook"
            except Exception:
                pass

        if gefunden == "com.microsoft.Outlook.ForMac":
            # "Neues" Outlook (App Store) hat kein AppleScript-Framing:
            # Entwurf als .eml-Datei direkt an Outlook übergeben
            # (öffnet als Nachricht inkl. Anhang).
            try:
                eml = eml_schreiben()
                open_ok = subprocess.run(
                    ["open", "-b", gefunden, eml],
                    capture_output=True, text=True, timeout=20)
                if open_ok.returncode == 0:
                    return True, (
                        "Neues Outlook (App Store) unterstützt keine "
                        "Automatisierung – der Entwurf inkl. Anhang "
                        "wurde in Outlook geöffnet. Bitte prüfen und "
                        "versenden." + konto_hinweis)
            except Exception:
                pass
        elif gefunden and html_body is None and not (absender or reply_to):
            # Klassisches Outlook: voller AppleScript-Support
            def _esc(text):
                return str(text or "").replace("\\", "\\\\") \
                    .replace('"', '\\"')
            anhang_zeilen = ""
            for att in alle:
                if att and (anhang_erforderlich or os.path.isfile(att)):
                    anhang_zeilen += (
                        "make new attachment at end of attachments "
                        "of theMsg with properties {file: POSIX file "
                        f'"{_esc(os.path.abspath(att))}"}}\n')
            skript = (
                'tell application "Microsoft Outlook"\n'
                'set theMsg to make new outgoing message with '
                'properties {subject:"' + _esc(subject) + '", '
                'content:"' + _esc(body) + '"}\n'
                + (f'make new recipient at the end of to recipients of theMsg '
                   f'with properties {{email address:{{address:"{_esc(to)}"}}}}\n'
                   if to else '')
                + anhang_zeilen
                + "open theMsg\nactivate\nend tell")
            try:
                result = _osascript(skript)
                if result.returncode == 0:
                    return True, None
            except Exception:
                pass
    # Fallback 1: EML-Entwurf MIT Anhang – auf dem Mac bevorzugt an
    # Outlook übergeben (funktioniert auch mit dem App-Store-Outlook),
    # sonst Standard-Mailprogramm
    try:
        eml = eml_schreiben()
        if IS_WINDOWS:
            os.startfile(eml)
        elif IS_MAC:
            geoeffnet = False
            for ziel in ("-b com.microsoft.Outlook.ForMac",
                         "-b com.microsoft.Outlook"):
                flags = ziel.split(" ", 1)
                try:
                    if subprocess.run(
                            ["open"] + flags + [eml],
                            capture_output=True, text=True,
                            timeout=20).returncode == 0:
                        geoeffnet = True
                        break
                except Exception:
                    continue
            if not geoeffnet:
                if subprocess.run(["open", eml]).returncode != 0:
                    raise OSError("Mailprogramm konnte nicht geöffnet werden.")
        else:
            if subprocess.run(["xdg-open", eml]).returncode != 0:
                raise OSError("Mailprogramm konnte nicht geöffnet werden.")
        return True, ("Outlook-Automatisierung nicht verfügbar (evtl. 'Neues "
                      "Outlook'). Entwurf inkl. Anhang wurde im Standard-"
                      "Mailprogramm geöffnet." + konto_hinweis)
    except Exception:
        pass
    if anhang_erforderlich:
        return False, 'Der E-Mail-Entwurf mit Pflichtanhang konnte nicht geöffnet werden.'
    if reply_to or absender or not mailto_erlaubt:
        return False, 'Der E-Mail-Entwurf konnte nicht geöffnet werden.'
    # Fallback 2: mailto (ohne Anhang)
    url = (f"mailto:{urllib.parse.quote(to or '')}"
           f"?subject={urllib.parse.quote(subject)}&body={urllib.parse.quote(body)}")
    webbrowser.open(url)
    return False, "Nur mailto-Fallback möglich (ohne Anhang)."

ALLGEMEINE_MAILVORLAGE = {
    "betreff": "{typ} {nummer} – {firma}",
    "text": "{anrede}\n\nanbei erhalten Sie {typ} {nummer} vom {datum}.\n\nMit freundlichen Grüßen\n{firma}",
}


def email_felder(rec, mahn_stufe=None):
    empf = rec.get("empfaenger") or {}
    name = empf.get("name", "").strip()
    anrede = f"Sehr geehrte(r) {name}," if name else "Sehr geehrte Damen und Herren,"
    zahl_hint = ""
    zahlung = rec.get("zahlung") or {}
    methoden = zahlung.get("methoden") or []
    firma = rec.get("firma_snapshot") if not methoden or "Überweisung" in methoden else None
    prim = primary_konto(zahlung, firma)
    zahlungsaufforderung = ""
    if rec.get("typ") == "Rechnung" and not mahn_stufe:
        from decimal import Decimal, InvalidOperation
        from core.beleg_regeln import ist_eingang
        if ist_eingang(rec):
            zahlungsaufforderung = "Dieses Dokument enthält keine Zahlungsaufforderung an Sie."
            prim = None
        else:
            try:
                offen = (Decimal(str(rec["gesamtbetrag"])) -
                         Decimal(str(rec.get("bezahlter_betrag", 0) or 0))).quantize(Decimal("0.01"))
                if not offen.is_finite():
                    raise InvalidOperation
                if offen > 0:
                    zahlungsaufforderung = (f"Bitte begleichen Sie den offenen Betrag von {offen:.2f} EUR "
                                            f"bis zum {rec.get('faellig') or 'angegebenen Zahlungstermin'}.")
                elif offen < 0:
                    zahlungsaufforderung = (f"Die Rechnung weist ein Guthaben von {-offen:.2f} EUR aus. "
                                            "Es ist keine weitere Zahlung erforderlich.")
                    prim = None
                else:
                    zahlungsaufforderung = "Die Rechnung ist ausgeglichen. Es ist keine weitere Zahlung erforderlich."
                    prim = None
            except (KeyError, InvalidOperation, ValueError, TypeError):
                zahlungsaufforderung = "Bitte beachten Sie die Angaben auf der Rechnung."
                prim = None
    if prim and prim.get("iban"):
        zahl_hint = (f"\n\nBankverbindung: {prim.get('bezeichnung', 'Konto')} – "
                     f"IBAN {prim['iban']}"
                     + (f", BIC {prim['bic']}" if prim.get("bic") else "")
                     + f"\nVerwendungszweck: {rec.get('typ', 'Beleg')} "
                       f"{rec.get('rechnungsnummer', '')}")
    return {
        "anrede": anrede,
        "name": name,
        "nummer": rec.get("rechnungsnummer", ""),
        "typ": rec.get("typ", ""),
        "datum": rec.get("datum", ""),
        "faellig": rec.get("faellig") or "umgehend",
        "betrag": f"{rec.get('gesamtbetrag', 0.0):.2f}",
        "offen": f"{rec.get('gesamtbetrag', 0.0) - rec.get('bezahlter_betrag', 0.0):.2f}",
        "firma": rec.get("firma_snapshot", {}).get("name", ""),
        "zahlungshinweis": zahl_hint,
        "zahlungsaufforderung": zahlungsaufforderung,
        "stufe": str(mahn_stufe or ""),
        "storno_fuer": rec.get("storno_fuer", ""),
        "bestellbezug": (f" zur Bestellung {rec.get('bestellnr')}"
                         if rec.get("bestellnr") else ""),
        "dokumente": rec.get("_dokumente_liste", ""),
        "bearbeiter": rec.get("bearbeiter") or rec.get("ersteller") or "",
    }


def email_preset_for_record(rec, mahn_stufe=None):
    """Betreff und Text für die älteren Aufrufer rendern."""
    typ = "Mahnung" if mahn_stufe else rec.get("typ", "Rechnung")
    art = str(rec.get("auftragsart") or "")
    tpl = ((MAIL_TEMPLATES.get("auftrag:" + art) if art else None)
           or MAIL_TEMPLATES.get(typ)
           or DEFAULT_MAIL_TEMPLATES.get(typ)
           or ALLGEMEINE_MAILVORLAGE)
    ctx = defaultdict(str, email_felder(rec, mahn_stufe))
    if typ == "Mahnung":
        ctx["mahnforderung"] = f"von {ctx['offen']} EUR"
    try:
        subject = tpl.get("betreff", "").format_map(ctx)
        body = rechnung_mailtext_normalisieren(typ, tpl.get("text", "")).format_map(ctx)
    except Exception:
        subject = f"{typ} {ctx['nummer']} – {ctx['firma']}"
        body = (f"{ctx['anrede']}\n\nanbei erhalten Sie {typ} {ctx['nummer']}.\n\n"
                f"Mit freundlichen Grüßen\n{ctx['firma']}")
    return subject, body
