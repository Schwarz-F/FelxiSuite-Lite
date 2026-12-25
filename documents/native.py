"""Native DOCX-Bausteine für alle Beleg-Vorlagen.

Alle Vorlagen werden als DOCX erzeugt (python-docx-frei, über die
getesteten OOXML-Primitive aus services/word_export.py) — dieselbe
Datei dient 'In Word öffnen' UND der PDF-Erstellung (Konvertierung
über services/docx2pdf). Damit sind Word-Dokument und PDF immer
deckungsgleich, inklusive individuell in Word vorgenommener
Änderungen.

Vorlagen (Dispatch über baue_beleg_docx):
- standard     -> word_export._body (unverändert übernommen)
- brief        -> DIN-5008-Brief mit Adressfeld-Position je Umschlag
                  (din-lang / c6-5 / c5 / c4 — Geometrie wie documents/templates)
- lieferschein -> Positionen OHNE Preise + Tracking + Empfangsbestätigung
- gutschein    -> Wertbox + Gutschein-Code
- quittung     -> Betrag-Tabelle + (Spenden-)Bestätigung
- auftrag      -> Auftragsbestätigung mit Preisen
- abonnement   -> Abo-Infobox (Intervall/Laufzeit/Abrechnung)
- uebersicht   -> Bestellungsübersicht mit Dokumentenliste
- abbruch      -> Abbruchbericht mit Verlauf

Design (accent, Schriftgrößen, Gitter, Logo-Position/-größe) kommt aus
documents/layouts.design_fuer — dieselbe Quelle wie der klassische
PDF-Renderer, damit die Einstellungen aus dem Design-Tab wirksam sind.
"""
import os
from xml.sax.saxutils import escape

from documents.layouts import design_fuer
from services.word_footer import footer_texte

from services.word_export import (_Bilder, _Raw, _money, _p, _table,
                                  build_record_docx, _body as _standard_body)

__all__ = ["baue_beleg_docx"]

_TWIP_MM = 1440.0 / 25.4          # Twips (20tel Punkt) pro mm
_EMU_CM = 360000


# ------------------------------------------------------------- Helfer

def _hex(farbe, fallback="000000"):
    return str(farbe or fallback).lstrip("#")


def _zeilen_name(it):
    """'Name – Beschreibung' als eine Zeile (wie im PDF)."""
    name = str(it.get("name", ""))
    if it.get("beschreibung"):
        name += f" – {it['beschreibung']}"
    if it.get("leistungsdatum"):
        name += " (" + str(it["leistungsdatum"]) + ")"
    return name


def _teile(items):
    """(Freitext-Items, echte Positionen) — wie in word_export._body."""
    freitext = [it for it in items
                if it.get("text") == "Freitext"
                and str(it.get("beschreibung", "")).strip()]
    pos = [it for it in items if it.get("text") != "Freitext"]
    return freitext, pos


def _din_p(text, bold=False, size=20, color=None, align=None,
           before=0, after=40, italic=False):
    """Absatz mit exaktem before/after-Abstand (Twips) — für die
    millimetergenaue DIN-5008-Positionierung."""
    props = []
    if bold:
        props.append("<w:b/>")
    if italic:
        props.append("<w:i/>")
    if size:
        props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    if color:
        props.append(f'<w:color w:val="{_hex(color)}"/>')
    rpr = f'<w:rPr>{"".join(props)}</w:rPr>' if props else ""
    runs = [f'<w:r>{rpr}<w:t xml:space="preserve">{escape(str(text))}</w:t></w:r>']
    abstand = f'<w:spacing w:before="{int(before)}" w:after="{int(after)}"/>'
    jc = f'<w:jc w:val="{align}"/>' if align else ""
    return f"<w:p><w:pPr>{abstand}{jc}</w:pPr>{''.join(runs)}</w:p>"


def _absatz_block(b, text, **kw):
    """Mehrzeiligen Text als echte Absätze (Enter-Zeilen bleiben
    getrennt — wie im PDF über _absaetze)."""
    for zeile in str(text or "").split("\n"):
        if zeile.strip():
            b.append(_p(zeile, **kw))


def _freitext_absaetze(b, freitext):
    for it in freitext:
        _absatz_block(b, it.get("beschreibung", ""), space_after=160)


def _firma_zeilen(company):
    zeilen = [company.get("name", "")]
    zeilen += list(company.get("adresse_zeilen", []) or [])
    if company.get("kontakt"):
        zeilen.append(company["kontakt"])
    if company.get("ustid"):
        zeilen.append(company["ustid"])
    return "\n".join(z for z in zeilen if z).strip()


def _kopf(b, rec, company, bilder):
    """Kopf: Logo + Firmendaten gemäß Design (Position links/rechts,
    Logogröße) — identisch zu word_export._body."""
    d = design_fuer(rec.get("vorlage_scope") or "standard")
    firma_txt = _firma_zeilen(company) or " "
    logo_w_cm = float(d.get("logo_mm", 40)) / 10.0
    logo_xml = bilder.hinzufuegen(company.get("logo_path"),
                                  max_cm=logo_w_cm) if bilder else ""
    logo_zelle = _p("", bild_xml=logo_xml) if logo_xml else ""
    if d.get("logo_pos", "links") != "rechts":
        b.append(_table([[_Raw(logo_zelle) if logo_zelle else " ",
                          firma_txt]], [45, 55], header=False, border=False))
    else:
        b.append(_table([[firma_txt,
                          _Raw(logo_zelle) if logo_zelle else " "]],
                        [55, 45], header=False, border=False))
    b.append(_p(" ", space_after=200))


def _empfaenger_meta(b, empf, meta, meta_extra=None, rec=None):
    """Titel + zweispaltiger Block Empfänger | Meta (wie word_export._body).
    Der Titel steht linksbündig — nur Gutscheine (Wertbox-Optik)
    zentrieren.

    Die Kundennr steht auf der META-Seite (rechts, unter der Nummer) —
    NICHT im Adressblock links."""
    emp = []
    if empf.get("name"):
        emp.append(empf["name"])
    emp += empf.get("adresse_zeilen", []) or []
    if empf.get("email"):
        emp.append(empf["email"])
    m = list(meta_extra or [])
    if empf.get("kundennr"):
        m.append(f"Kundennr: {empf['kundennr']}")
    if meta.get("nummer"):
        m.insert(0, f"{meta.get('nummer_label', 'Nummer')}: {meta['nummer']}")
    if meta.get("datum"):
        m.insert(1, "Datum: " + meta["datum"])
    if meta.get("bestellnr"):
        m.append(f"{meta.get('bestellnr_label', 'Bestellung')}: "
                 f"{meta['bestellnr']}")
    if meta.get("bearbeiter"):
        m.append("Issuer: " + meta["bearbeiter"])
    if meta.get("leistungsinfo"):
        m.append(meta["leistungsinfo"])
    if meta.get("faellig"):
        m.append("Fällig am: " + meta["faellig"])
    _titel_zentriert = ((rec or {}).get("vorlage_scope") == "gutschein"
                        or meta.get("typ") == "Gutschein")
    b.append(_p(meta.get("titel_kurz") or meta.get("titel") or meta.get("typ") or "Dokument",
                bold=True, size=36,
                align="center" if _titel_zentriert else None))
    b.append(_table([["\n".join(emp) or " ", "\n".join(m) or " "]],
                    [58, 42], header=False, border=False))
    b.append(_p(" ", space_after=140))
    for zeile in meta.get("zahlung_zeilen", []) or []:
        b.append(_p(zeile, size=20))
    intro = str(meta.get("intro_text", "") or "").strip()
    if intro:
        _absatz_block(b, intro, space_after=120)
        b.append(_p(" ", space_after=60))


def _footer_marken(b, rec):
    """Unsichtbare SWFooter-Marken + Bemerkung + globaler Footer —
    identisch zu word_export._body (Roundtrip-Parser verlangt sie)."""
    b.append('<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9001" w:name="SWFooterStart"/>'
             '<w:bookmarkEnd w:id="9001"/></w:p>')
    bem, global_txt = footer_texte(rec)
    if bem:
        _absatz_block(b, bem, size=20, space_after=60)
    b.append('<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9002" w:name="SWFooterGlobalStart"/>'
             '<w:bookmarkEnd w:id="9002"/></w:p>')
    if global_txt:
        _absatz_block(b, global_txt, size=20, space_after=60)


def _unterschrift(b, links="Ort, Datum", rechts="Unterschrift Empfänger",
                  zweispaltig=True):
    if zweispaltig:
        b.append(_p(" ", space_after=240))
        b.append(_table([["_____________________", "_____________________"],
                         [links, rechts]], [50, 50], header=False))
    else:
        b.append(_p(" ", space_after=240))
        b.append(_table([["_______________________", "",
                          "_______________________"],
                         [links, "", rechts]], [40, 20, 40], header=False))


def _tabelle_gitter(rec):
    d = design_fuer(rec.get("vorlage_scope") or "standard")
    return bool(d.get("show_grid", True))


def _summen_zeilen(pos):
    """(netto, mwst, brutto) über alle Positionen (brutto-Verfahren,
    wie word_export._body)."""
    netto = mwst_s = brutto = 0.0
    for it in pos:
        menge = float(it.get("menge", 1) or 0)
        preis = float(it.get("preis", 0) or 0)
        brutto += menge * preis
        netto += menge * preis / (1 + float(it.get("mwst", 0) or 0) / 100)
        mwst_s += brutto - netto
    return netto, mwst_s, brutto


def _pos_mit_preisen(b, rec, pos, bezeichnung="Bezeichnung",
                     gesamt_zeile=True):
    """Positionstabelle mit Preisen + Summen (Auftrag/Abo/Übersicht/
    Quittung/Brief)."""
    if not pos:
        return
    gitter = _tabelle_gitter(rec)
    rows = [["Pos", bezeichnung, "Menge", "Einzelpreis", "Gesamt"]]
    for i, it in enumerate(pos, 1):
        menge = float(it.get("menge", 1) or 0)
        from core.positionen_bearbeitung import ist_textposition
        textzeile = ist_textposition(it)
        rows.append(["" if textzeile else str(i), _zeilen_name(it), "" if textzeile else f"{menge:g}",
                     "" if textzeile else _money(it.get("preis", 0)),
                     "" if textzeile else _money(menge * float(it.get("preis", 0) or 0))])
    if gesamt_zeile:
        brutto = sum(float(it.get("menge", 1) or 0)
                     * float(it.get("preis", 0) or 0) for it in pos)
        rows.append(["", "", "", "Gesamt:", _money(brutto)])
    b.append(_table(rows, [8, 52, 10, 15, 15], header=True, border=gitter))
    b.append(_p(" ", space_after=120))


# ------------------------------------------------------ Spezial-Bodies

def _lieferschein_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    items = rec.get("items") or []
    _kopf(b, rec, company, bilder)
    extra = []
    lief = rec.get("lieferung") or {}
    if lief.get("dienstleister"):
        extra.append(f"Versand: {lief['dienstleister']}")
    if lief.get("tracking_nr"):
        extra.append(f"Tracking: {lief['tracking_nr']}")
    if lief.get("versanddatum"):
        extra.append(f"Versanddatum: {lief['versanddatum']}")
    _empfaenger_meta(b, empf, meta, meta_extra=extra, rec=rec)
    freitext, pos = _teile(items)
    _freitext_absaetze(b, freitext)
    echt = [it for it in pos if float(it.get("preis", 0) or 0) >= 0]
    if echt:
        rows = [["Pos", "Artikel", "Artikelnr", "Menge"]]
        for i, it in enumerate(echt, 1):
            rows.append([str(i), _zeilen_name(it),
                         it.get("artikelnr", "") or "-",
                         f"{float(it.get('menge', 1) or 0):g}"])
        b.append(_table(rows, [10, 60, 18, 12], header=True,
                        border=_tabelle_gitter(rec)))
        b.append(_p(" ", space_after=200))
    b.append(_p("Die Ware wurde vollständig und unbeschädigt erhalten:",
                size=20))
    _unterschrift(b, zweispaltig=False)
    _footer_marken(b, rec)
    return b


def _gutschein_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    items = rec.get("items") or []
    d = design_fuer(rec.get("vorlage_scope") or "gutschein")
    accent = _hex(d.get("accent", "#1e3d2f"))
    _kopf(b, rec, company, bilder)
    wert = sum(float(it.get("menge", 1) or 0)
               * float(it.get("preis", 0) or 0) for it in items)
    b.append(_p("GUTSCHEIN", bold=True, size=36, color=accent))
    b.append(_p(" ", space_after=120))
    # Scanbarer Code128-Barcode des Gutschein-Codes (Einlösung an der
    # Kasse); schlägt er fehl, bleibt der Code als Text stehen.
    _gs_code = (rec.get("gutschein_code") or meta.get("nummer", "")
                or rec.get("rechnungsnummer", ""))
    _barcode_xml = ""
    if _gs_code:
        try:
            from documents.barcode import code128_png
            _p_png = code128_png(_gs_code)
            _barcode_xml = bilder.hinzufuegen(_p_png, max_cm=6.0)
        except Exception:
            _barcode_xml = ""
    box = [
        [_Raw(_din_p(f"{wert:.2f} EUR", bold=True, size=68, color=accent,
                     align="center", after=120))],
        [_Raw(_din_p(f"Gutschein-Nr.: {meta.get('nummer', '')}",
                     bold=True, align="center", after=60))],
        [_Raw(_din_p(meta.get("nummer", ""), align="center", after=60,
                     size=22))],
        [_Raw(_din_p(
            f"Ausgestellt am {meta.get('datum', '')}"
            + (f" für {empf['name']}" if empf.get("name") else ""),
            align="center", after=60))],
        [_Raw(_din_p(
            f"Einlösbar bei {company.get('name', '')}. Keine "
            "Barauszahlung. Gültig 3 Jahre ab Ausstellungsdatum "
            "(§ 195 BGB).", align="center", after=0))],
    ]
    if _barcode_xml:
        box.append([_Raw(_p("", bild_xml=_barcode_xml,
                            align="center", space_after=60))])
    b.append(_table(box, [100], header=False, border=True))
    b.append(_p(" ", space_after=120))
    freitext, pos = _teile(items)
    leistung = "; ".join(_zeilen_name(it) for it in pos if it.get("name"))
    if leistung:
        b.append(_p("Leistung: " + leistung, size=20))
    _freitext_absaetze(b, freitext)
    _footer_marken(b, rec)
    return b


def _quittung_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    items = rec.get("items") or []
    spende = bool(rec.get("spendenquittung"))
    _kopf(b, rec, company, bilder)
    _empfaenger_meta(b, empf, meta, rec=rec)
    if spende:
        b.append(_p("Bestätigung über Geldzuwendungen/Sachzuwendungen im "
                    "Sinne des § 10b des Einkommensteuergesetzes an eine "
                    "der in § 5 Abs. 1 Nr. 9 KStG bezeichneten "
                    "Körperschaften, Personenvereinigungen oder "
                    "Vermögensmassen.", size=20, space_after=120))
    freitext, pos = _teile(items)
    _freitext_absaetze(b, freitext)
    rows = [["Pos", "Bezeichnung", "Menge", "Einzelbetrag", "Betrag"]]
    for i, it in enumerate(pos, 1):
        menge = float(it.get("menge", 1) or 0)
        rows.append([str(i), _zeilen_name(it), f"{menge:g}",
                     _money(it.get("preis", 0)),
                     _money(menge * float(it.get("preis", 0) or 0))])
    gesamt = sum(float(it.get("menge", 1) or 0)
                 * float(it.get("preis", 0) or 0) for it in pos)
    rows.append(["", "", "", "Gesamtbetrag:", _money(gesamt)])
    b.append(_table(rows, [8, 46, 10, 18, 18], header=True,
                    border=_tabelle_gitter(rec)))
    b.append(_p(" ", space_after=120))
    if spende:
        b.append(_p("Es wird bestätigt, dass die Zuwendung nur zur "
                    "Förderung begünstigter Zwecke verwendet wird. Es "
                    "handelt sich nicht um den Verzicht auf Erstattung "
                    "von Aufwendungen.", size=20))
    else:
        b.append(_p(f"Betrag dankend erhalten: {gesamt:.2f} EUR", size=20))
    _unterschrift(b, rechts="Unterschrift Aussteller", zweispaltig=False)
    _footer_marken(b, rec)
    return b


def _auftrag_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    freitext, pos = _teile(rec.get("items") or [])
    _kopf(b, rec, company, bilder)
    _empfaenger_meta(b, empf, meta, rec=rec)
    if not str(meta.get("intro_text", "") or "").strip():
        b.append(_p("hiermit bestätigen wir Ihren Auftrag mit den "
                    "folgenden Positionen:", size=20, space_after=120))
    _freitext_absaetze(b, freitext)
    _pos_mit_preisen(b, rec, pos)
    b.append(_p("Die Ausführung erfolgt nach Auftragsbestätigung. "
                "Änderungen sprechen Sie bitte kurz mit uns ab.",
                size=20, space_after=120))
    _footer_marken(b, rec)
    return b


def _abonnement_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    abo = rec.get("abo") or {}
    freitext, pos = _teile(rec.get("items") or [])
    _kopf(b, rec, company, bilder)
    _empfaenger_meta(b, empf, meta, rec=rec)
    intervall = abo.get("intervall") or "monatlich"
    laufzeit = f"bis {abo['ende']}" if abo.get("ende") else "unbefristet"
    abrechnung = ""
    if abo.get("abrechnung_tag"):
        abrechnung = (f"Abrechnung: jeweils zum "
                      f"{int(abo['abrechnung_tag'])}. des Monats")
        if abo.get("naechste_abrechnung"):
            abrechnung += f" – nächster Termin: {abo['naechste_abrechnung']}"
    info_rows = [[f"Abrechnungsintervall: {intervall}",
                  f"Laufzeit: {laufzeit}"]]
    if abrechnung:
        info_rows.append([abrechnung, ""])
    b.append(_table(info_rows, [50, 50], header=False, border=True))
    b.append(_p(" ", space_after=120))
    b.append(_p("Sie haben folgendes Abonnement abgeschlossen:",
                size=20, space_after=100))
    _freitext_absaetze(b, freitext)
    _pos_mit_preisen(b, rec, pos)
    b.append(_p(f"Die Abrechnung erfolgt {intervall}. Rechnungen werden "
                "automatisch zum jeweiligen Intervall erstellt.",
                size=20, space_after=120))
    _footer_marken(b, rec)
    return b


def _uebersicht_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    freitext, pos = _teile(rec.get("items") or [])
    _kopf(b, rec, company, bilder)
    _empfaenger_meta(b, empf, meta, rec=rec)
    _freitext_absaetze(b, freitext)
    _pos_mit_preisen(b, rec, pos, bezeichnung="Artikel")
    docs = rec.get("dokumente") or []
    if docs:
        b.append(_p("Dokumente zu dieser Bestellung:", bold=True, size=20))
        b.append(_p(" ", space_after=40))
        rows = [["Nummer", "Typ", "Datum", "Betrag", "Status"]]
        for d in docs:
            rows.append([d.get("rechnungsnummer", ""), d.get("typ", ""),
                         d.get("datum", ""),
                         f"{float(d.get('gesamtbetrag', 0) or 0):.2f} EUR",
                         d.get("status", "")])
        b.append(_table(rows, [24, 20, 16, 20, 20], header=True,
                        border=_tabelle_gitter(rec)))
        b.append(_p(" ", space_after=120))
    _footer_marken(b, rec)
    return b


def _abbruch_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    _kopf(b, rec, company, bilder)
    extra = [f"Abbruch am: {meta.get('datum', '')}",
             f"Grund: {rec.get('abbruch_grund') or '-'}"]
    _empfaenger_meta(b, empf, meta, meta_extra=extra, rec=rec)
    docs = rec.get("dokumente") or []
    if docs:
        b.append(_p("Dokumente dieser Bestellung:", bold=True, size=20))
        b.append(_p(" ", space_after=40))
        rows = [["Nummer", "Typ", "Datum", "Betrag", "Status"]]
        for d in docs:
            rows.append([d.get("rechnungsnummer", ""), d.get("typ", ""),
                         d.get("datum", ""),
                         f"{float(d.get('gesamtbetrag', 0) or 0):.2f} EUR",
                         d.get("status", "")])
        b.append(_table(rows, [24, 20, 16, 20, 20], header=True,
                        border=_tabelle_gitter(rec)))
        b.append(_p(" ", space_after=120))
    b.append(_p("Verlauf der Bestellung:", bold=True, size=20))
    b.append(_p(" ", space_after=40))
    verlauf = rec.get("verlauf") or [{"zeit": "-", "text":
                                      "(kein Verlauf aufgezeichnet)"}]
    rows = [["Zeitpunkt", "Vorgang"]]
    for v in verlauf:
        rows.append([v.get("zeit", ""), v.get("text", "")])
    b.append(_table(rows, [25, 75], header=True,
                    border=_tabelle_gitter(rec)))
    _footer_marken(b, rec)
    return b


# ---------------------------------------------------------- DIN-Brief

try:
    from documents.layouts import UMSCHLAGE
except Exception:                       # reportlab optional — Geometrie
    UMSCHLAGE = {                       # bleibt identisch verfügbar
        "din-lang": {"label": "DIN lang (Fenster links)", "top": 45.0,
                     "h": 40.0, "rueckzeile": False},
        "c6-5": {"label": "C6/5 (Fenster oben)", "top": 50.0, "h": 40.0,
                 "rueckzeile": False},
        "c5": {"label": "C5 (Fenster oben)", "top": 55.0, "h": 45.0,
               "rueckzeile": True},
        "c4": {"label": "C4 (Fenster oben)", "top": 55.0, "h": 45.0,
               "rueckzeile": True},
    }

_TOP_RAND_MM = 12.7                    # Brief: schmaler oberer Rand


def _kopf_din(rec, company, bilder, max_h_mm):
    """Briefkopf mit FESTER Höhe (hRule=exact) — Logo/Firmenzeichen
    enden garantiert über dem Adressfeld (DIN 5008 Form B)."""
    d = design_fuer(rec.get("vorlage_scope") or "brief")
    firma_txt = _firma_zeilen(company) or " "
    logo_mm = min(float(d.get("logo_mm", 35)), max_h_mm - 2.0)
    logo_xml = ""
    if company.get("logo_path") and os.path.exists(
            company["logo_path"]) and logo_mm > 1:
        logo_xml = bilder.hinzufuegen(company["logo_path"],
                                      max_cm=logo_mm / 10.0)
    # Ohne Logo: Leerzeichen-String (wird von _table zu einem
    # Absatz) — _Raw nur für echtes Drawing-XML (sonst Zelle ohne
    # w:p -> invalides DOCX, Word verweigert die Konvertierung).
    logo_zelle = _Raw(_p("", bild_xml=logo_xml)) if logo_xml else " "
    if d.get("logo_pos", "links") != "rechts":
        xml = _table([[logo_zelle, firma_txt]], [45, 55],
                     header=False, border=False)
    else:
        xml = _table([[firma_txt, logo_zelle]], [55, 45],
                     header=False, border=False)
    hoehe = int(max(max_h_mm, 6.0) * _TWIP_MM)
    return xml.replace(
        "<w:tr>",
        f'<w:tr><w:trPr><w:trHeight w:val="{hoehe}" w:hRule="exact"/>'
        "</w:trPr>", 1)


def _adressfeld_din(u, empf, company, info_zeilen, spacer_mm):
    """DIN 5008 Form A/B: 85x45 mm postal window, exact Word row heights.

    Fixed table widths and 5mm inset from the 20mm left boundary ensure the
    address starts at 25mm; no customer numbers, blank lines or metadata may
    push the recipient out of the 27.3mm address zone.
    """
    from documents.din_brief import adresszeilen, pruefe_adresse, absenderzeile
    from xml.sax.saxutils import escape as _xml_escape
    lines = pruefe_adresse(adresszeilen(empf))
    sender = absenderzeile(company)
    # The underlying Word page has 20mm left/right margins: content width
    # 170mm. Exactly half of it belongs to the postal address (85mm).
    col = int(round(85 * _TWIP_MM))
    left_indent = int(round(5 * _TWIP_MM))
    right_indent = int(round(2 * _TWIP_MM))
    window_h = float(u.get('h') or 45.0)
    sender_height = int(round(max(8.0, window_h - 27.3) * _TWIP_MM))
    address_height = int(round(27.3 * _TWIP_MM))
    spacer = int(round(max(spacer_mm, 0.1) * _TWIP_MM))

    def p_text(value, *, size=20, bold=False):
        # Explicit 12pt baseline rhythm: 6 lines fit inside 27.3mm.
        rpr = '<w:rPr>' + ('<w:b/>' if bold else '') + f'<w:sz w:val="{size}"/></w:rPr>'
        return ('<w:p><w:pPr><w:spacing w:before="0" w:after="0" '
                'w:line="240" w:lineRule="exact"/></w:pPr>'
                f'<w:r>{rpr}<w:t xml:space="preserve">{_xml_escape(str(value))}'
                '</w:t></w:r></w:p>')

    def cell(content, padding_left=0, padding_top=0):
        return ('<w:tc><w:tcPr><w:tcW w:w="'+str(col)+'" w:type="dxa"/>'
                '<w:tcMar><w:left w:w="'+str(padding_left)+'" w:type="dxa"/>'
                '<w:right w:w="'+str(right_indent)+'" w:type="dxa"/>'
                '<w:top w:w="'+str(padding_top)+'" w:type="dxa"/>'
                '<w:bottom w:w="0" w:type="dxa"/></w:tcMar>'
                '</w:tcPr>'+ (content or p_text(' '))+'</w:tc>')

    def row(height, left, right='', left_pad=0, right_pad=0):
        return ('<w:tr><w:trPr><w:trHeight w:val="'+str(height)+'" '
                'w:hRule="exact"/><w:cantSplit/></w:trPr>'
                + cell(left, left_indent, left_pad)
                + cell(right, right_indent, right_pad) + '</w:tr>')

    sender_xml = p_text(sender[:100], size=14) if sender else p_text(' ')
    address_xml = ''.join(p_text(line, size=20, bold=(i==0))
                          for i, line in enumerate(lines))
    info_xml = ''.join(p_text(z, size=16) for z in info_zeilen[:6])
    # First spacer row: a paragraph in each cell is sufficient, no
    # invisible baseline or cell padding should alter its exact height.
    return ('<w:tbl><w:tblPr><w:tblW w:w="'+str(2*col)+'" w:type="dxa"/>'
            '<w:tblLayout w:type="fixed"/><w:tblInd w:w="0" w:type="dxa"/>'
            '<w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
            '<w:bottom w:w="0" w:type="dxa"/></w:tblCellMar></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="'+str(col)+'"/>'
            '<w:gridCol w:w="'+str(col)+'"/></w:tblGrid>'
            + row(spacer, p_text(' '))
            + row(sender_height, sender_xml, info_xml,
                  left_pad=int(round(1.0 * _TWIP_MM)))
            + row(address_height, address_xml)
            + '</w:tbl>')


def _brief_body(rec, company, bilder):
    b = []
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    items = rec.get("items") or []
    d = design_fuer(rec.get("vorlage_scope") or "brief")
    accent = _hex(d.get("accent", "#1e3d2f"))
    u = UMSCHLAGE.get(rec.get("umschlag") or d.get("brief_umschlag")
                      or "din-lang", UMSCHLAGE["din-lang"])
    if not u.get("fenster", True):
        # Brief OHNE Fenster: Adressfeld läuft im normalen Briefkopf
        # (kein DIN-Fenster-Spacer); das Etikett liefert separat der
        # Nach-Erstellung-Dialog ('Adressetikett (PDF)').
        b.append(_kopf_din(rec, company, bilder, 30.0))
        adr = [empf.get("name", "")]
        adr += [str(z) for z in (empf.get("adresse_zeilen") or [])
                if str(z).strip()]
        b.append(_din_p("\n".join(z for z in adr if z), size=24,
                        after=200))
        b.append(_din_p(meta.get("betreff") or meta.get("titel") or "Brief", bold=True,
                        size=36, color=accent, before=240, after=200))
        if rec.get("anrede"):
            _absatz_block(b, rec["anrede"], space_after=160)
        intro = str(meta.get("intro_text", "") or "").strip()
        if intro:
            _absatz_block(b, intro, space_after=160)
        freitext, pos = _teile(items)
        _freitext_absaetze(b, freitext)
        echt = [it for it in pos if str(it.get("name", "")).strip()]
        if echt:
            rows = [["Pos", "Bezeichnung", "Menge", "Einzelpreis",
                     "MwSt.", "Gesamt"]]
            for i, it in enumerate(echt, 1):
                menge = float(it.get("menge", 1) or 0)
                rows.append([str(i), _zeilen_name(it), f"{menge:g}",
                             _money(it.get("preis", 0)),
                             f"{float(it.get('mwst', 0) or 0):g}%",
                             _money(menge
                                    * float(it.get("preis", 0) or 0))])
            gesamt = sum(float(it.get("menge", 1) or 0)
                         * float(it.get("preis", 0) or 0)
                         for it in echt)
            rows.append(["", "", "", "", "Gesamt:", _money(gesamt)])
            b.append(_table(rows, [8, 40, 10, 15, 9, 18], header=True,
                            border=_tabelle_gitter(rec)))
            b.append(_p(" ", space_after=120))
        if rec.get("pdf_unterschrift", cfg_preise(rec, "unterschrift")):
            _unterschrift(b, zweispaltig=True)
        _footer_marken(b, rec)
        return b

    # DIN 5008 Form B: address field starts exactly 45mm below paper top.
    # Form A is available via explicit design setting. Envelope selection
    # must not silently shift the DIN field; real envelopes require matching
    # manufacturer window dimensions and a print-at-100% calibration.
    from documents.din_brief import geometrie
    g = geometrie(rec.get('brief_form') or d.get('brief_form') or 'B',
                  umschlag=rec.get('umschlag') or 'din-lang')
    kopf_h = max(g.top_mm - 4.0 - _TOP_RAND_MM, 6.0)
    b.append(_kopf_din(rec, company, bilder, kopf_h))
    spacer = max(g.top_mm - _TOP_RAND_MM - kopf_h, 0.1)

    info = []
    if meta.get("nummer"):
        info.append(f"{meta.get('nummer_label', 'Nummer')}: "
                    f"{meta['nummer']}")
    if meta.get("datum"):
        info.append(f"Datum: {meta['datum']}")
    if meta.get("faellig"):
        info.append(f"Fällig bis: {meta['faellig']}")
    if meta.get("bestellnr"):
        info.append(f"Auftrag: {meta['bestellnr']}")
    b.append(_adressfeld_din(u, empf, company, info, spacer))

    b.append(_din_p(meta.get("betreff") or meta.get("titel") or "Brief", bold=True, size=36,
                    color=accent, before=360, after=200))
    if rec.get("anrede"):
        _absatz_block(b, rec["anrede"], space_after=160)
    intro = str(meta.get("intro_text", "") or "").strip()
    if intro:
        _absatz_block(b, intro, space_after=160)

    freitext, pos = _teile(items)
    _freitext_absaetze(b, freitext)

    echt = [it for it in pos if str(it.get("name", "")).strip()]
    if echt:
        if rec.get("pdf_preise", cfg_preise(rec)):
            rows = [["Pos", "Bezeichnung", "Menge", "Einzelpreis",
                     "Gesamt"]]
            for i, it in enumerate(echt, 1):
                menge = float(it.get("menge", 1) or 0)
                rows.append([str(i), _zeilen_name(it), f"{menge:g}",
                             _money(it.get("preis", 0)),
                             _money(menge * float(it.get("preis", 0)
                                                  or 0))])
            gesamt = sum(float(it.get("menge", 1) or 0)
                         * float(it.get("preis", 0) or 0) for it in echt)
            rows.append(["", "", "", "Gesamt:", _money(gesamt)])
            b.append(_table(rows, [8, 52, 10, 15, 15], header=True,
                            border=_tabelle_gitter(rec)))
        else:
            rows = [["Pos", "Bezeichnung", "Menge"]]
            for i, it in enumerate(echt, 1):
                rows.append([str(i), _zeilen_name(it),
                             f"{float(it.get('menge', 1) or 0):g}"])
            b.append(_table(rows, [10, 70, 20], header=True,
                            border=_tabelle_gitter(rec)))
        b.append(_p(" ", space_after=120))

    if rec.get("pdf_unterschrift", cfg_preise(rec, "unterschrift")):
        _unterschrift(b, zweispaltig=True)
    _footer_marken(b, rec)
    return b


def cfg_preise(rec, feld="preise_anzeigen"):
    """Fallback aus der Doktyp-Registry (Record-Override schlägt Typ)."""
    from core.doktypen import doktyp
    cfg = doktyp(rec.get("typ", "Rechnung"))
    if feld == "preise_anzeigen":
        return bool(cfg.get("preise_anzeigen", True))
    return bool(cfg.get("unterschrift", False))


# ------------------------------------------------------------- Dispatch

_BODIES = {
    "lieferschein": _lieferschein_body,
    "gutschein": _gutschein_body,
    "quittung": _quittung_body,
    "auftrag": _auftrag_body,
    "abonnement": _abonnement_body,
    "uebersicht": _uebersicht_body,
    "abbruch": _abbruch_body,
    "brief": _brief_body,
}


def baue_beleg_docx(data, company, path):
    """Beleg-DOCX je Vorlage schreiben. data = Record-Dict wie in
    documents.dispatcher.docx_fuer aufgebaut (inkl. 'vorlage')."""
    vorlage = data.get("vorlage") or "standard"
    body_bauer = _BODIES.get(vorlage, _standard_body)
    if vorlage == "brief":
        data.setdefault("_sect", _BRIEF_SECT)
    build_record_docx(data, company, path, body_bauer=body_bauer)
    return path


# Brief: DIN-5008-Ränder (oben ~12,7 mm Kopfzone, seitlich 20 mm)
_BRIEF_SECT = ('<w:pgSz w:w="11906" w:h="16838"/>'
               '<w:pgMar w:top="720" w:right="1134" w:bottom="1134" '
               'w:left="1134" w:header="708" w:footer="708" '
               'w:gutter="0"/><w:cols w:space="708"/>')
