"""Regeln und Vorschautexte für vorgangsbezogene Mailentwürfe."""

from email.headerregistry import Address
from email.errors import HeaderParseError
from html import escape
from html.parser import HTMLParser
from string import Formatter

from core.mailer import (ALLGEMEINE_MAILVORLAGE, DEFAULT_MAIL_TEMPLATES,
                         email_felder, load_mail_overrides, rechnung_mailtext_normalisieren)


VORGABEN = {
    "html": "", "absender": "", "reply_to": "", "empfaengerregel": "beleg",
    "anlage": "pdf", "antwortmodus": "normal", "ausloeser": "alle",
}
MAIL_FELDER = {
    "anrede": "Anrede", "name": "Empfänger", "nummer": "Belegnummer",
    "typ": "Dokumenttyp", "datum": "Belegdatum", "faellig": "Fälligkeit",
    "betrag": "Betrag", "offen": "Offener Betrag", "firma": "Firma",
    "zahlungshinweis": "Zahlungsinformationen", "zahlungsaufforderung": "Zahlungsstatus und Aufforderung", "stufe": "Mahnstufe",
    "storno_fuer": "Ausgangsbeleg", "bestellbezug": "Auftragsbezug",
    "dokumente": "Enthaltene Dokumente", "bearbeiter": "Issuer",
    "mahnnummer": "Mahnnummer", "mahnforderung": "Forderung der Mahnstufe",
}
REGEL_NAMEN = {
    "betreff": "Betreff", "text": "Nachrichtentext", "html": "HTML",
    "absender": "Absenderkonto", "reply_to": "Antwortadresse",
    "empfaengerregel": "Empfängerregel", "anlage": "Anhang",
    "antwortmodus": "Antwortmodus", "ausloeser": "Auslöser",
}


def gemeinsamer_entwurf_aktiv(typ, cfg=None):
    from core.doktypen import DEFAULTS

    return typ in ("Rechnung", "Mahnung", "Bestellung") or (
        typ and typ not in DEFAULTS and typ != "Kassenbon"
        and not (cfg or {}).get("system") and not (cfg or {}).get("bon_only"))


def adresse_pruefen(wert):
    """Genau eine Adresse. Leerwerte behandelt der jeweilige Aufrufer."""
    adresse = str(wert or "").strip()
    if not adresse:
        return ""
    try:
        geparst = Address(addr_spec=adresse)
        if geparst.username and geparst.domain and not any(c.isspace() for c in adresse):
            return geparst.addr_spec
    except (HeaderParseError, ValueError):
        pass
    raise ValueError("Bitte genau eine gültige E-Mail-Adresse eingeben.")


def regeln_fuer(typ, *, firma=None, auftragsart="", vorlagen=None):
    if vorlagen is None:
        vorlagen = load_mail_overrides()
    werte = {**VORGABEN, **ALLGEMEINE_MAILVORLAGE, **DEFAULT_MAIL_TEMPLATES.get(typ, {})}
    quellen = dict.fromkeys(werte, "Programmstandard")
    bestellregeln = vorlagen.get("Bestellung") if typ == "Bestellung_Komplett" else None
    bestelloptionen = ({feld: bestellregeln[feld] for feld in VORGABEN.keys() & bestellregeln.keys()
                        if feld not in ("html", "anlage")} if isinstance(bestellregeln, dict) else None)
    for quelle, ebene in (
        ("Firmenvorgabe", (firma or {}).get("mail_vorgaben")),
        ("Dokumenttyp Bestellung", bestelloptionen),
        ("Dokumenttyp", vorlagen.get(typ)),
        ("Auftragsart", vorlagen.get("auftrag:" + auftragsart) if auftragsart else None),
    ):
        if isinstance(ebene, dict):
            for feld in werte.keys() & ebene.keys():
                werte[feld] = ebene[feld]
                quellen[feld] = quelle
    if typ == "Mahnung":
        for feld in ("text", "html"):
            werte[feld] = werte[feld].replace("von {offen} EUR", "{mahnforderung}")
    return werte, quellen


class _MailHtml(HTMLParser):
    """Nur Formatierung ohne Ressourcen, Links oder ausführbare Inhalte."""

    tags = {"p", "br", "strong", "b", "em", "i", "u", "ul", "ol", "li", "blockquote"}

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags or attrs:
            raise ValueError(f"HTML-Element <{tag}> oder seine Attribute sind in der Mailvorlage nicht erlaubt.")

    def handle_endtag(self, tag):
        self.handle_starttag(tag, [])

    def handle_decl(self, decl):
        raise ValueError("HTML-Deklarationen sind in der Mailvorlage nicht erlaubt.")


def _rendern(vorlage, felder, fehlend, *, html=False):
    teile = []
    for text, feld, formatierung, konvertierung in Formatter().parse(vorlage):
        teile.append(text)
        if feld is None:
            continue
        if feld not in MAIL_FELDER or formatierung or konvertierung:
            raise ValueError(f"Unbekannter oder nicht erlaubter Platzhalter: {{{feld}}}")
        wert = felder.get(feld)
        if not wert:
            fehlend.add(feld)
        teile.append(escape(str(wert or "")) if html else str(wert or ""))
    return "".join(teile)


def nachricht_rendern(regeln, record, *, mahn_stufe=None, zusatz=None):
    felder = {**email_felder(record, mahn_stufe), **(zusatz or {})}
    fehlend = set()
    betreff = _rendern(regeln["betreff"], felder, fehlend)
    if not betreff.strip() or "\r" in betreff or "\n" in betreff:
        raise ValueError("Der E-Mail-Betreff muss eine nicht leere Zeile sein.")
    text = _rendern(rechnung_mailtext_normalisieren(record.get("typ"), regeln["text"]), felder, fehlend)
    html = None
    if regeln["html"]:
        html = _rendern(regeln["html"], felder, fehlend, html=True)
        parser = _MailHtml()
        parser.feed(html)
        parser.close()
    return betreff, text, html, sorted(fehlend)


def beispielbeleg(typ):
    return {
        "typ": typ, "rechnungsnummer": "DEMO-104", "datum": "15.01.2027",
        "faellig": "29.01.2027", "bearbeiter": "Alex Beispiel", "gesamtbetrag": 119,
        "empfaenger": {"name": "Musterkunde", "email": "kunde@example.invalid"},
        "firma_snapshot": {"name": "Musterfirma"},
    }
