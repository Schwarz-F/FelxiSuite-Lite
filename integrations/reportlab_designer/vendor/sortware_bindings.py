"""Sichere Sortware-Datenbindung für editierbare ReportLab-Designer-Layouts.

Keine beliebige Ausdrucksauswertung, keine Datenbankabfrage, kein Import von
Sortware-App oder Qt. Die aufrufende Anwendung liefert bereits autorisierte
Firmen-/Belegdaten; im isolierten Designer werden nur Beispieldaten eingesetzt.
"""
from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
from html import escape
import re

_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*){0,7})\s*\}\}")
_ALLOWED_GROUPS = {"firma", "kunde", "beleg", "position", "custom", "formular"}
_MAX_ROWS = 2000

FIELD_GROUPS = [
    {"key": "firma", "label": "Unternehmen", "fields": [
        ("name", "Firmenname"), ("adresse", "Adresse"), ("strasse", "Straße"),
        ("plz", "PLZ"), ("ort", "Ort"), ("telefon", "Telefon"),
        ("email", "E-Mail"), ("ust_id", "USt-IdNr."), ("iban", "IBAN"),
        ("bic", "BIC"), ("kontakt", "Kontakt") ]},
    {"key": "kunde", "label": "Kunde / Empfänger", "fields": [
        ("name", "Name"), ("kundennr", "Kundennummer"), ("lieferantennr", "Lieferantennummer"),
        ("adresse", "Adresse"), ("strasse", "Straße"), ("plz", "PLZ"),
        ("ort", "Ort"), ("email", "E-Mail"), ("telefon", "Telefon") ]},
    {"key": "beleg", "label": "Beleg", "fields": [
        ("titel", "Titel"), ("betreff", "Betreff (dynamisch)"), ("nummer", "Nummer"), ("nummer_label", "Nummernlabel"),
        ("datum", "Datum"), ("bearbeiter", "Issuer"), ("faellig", "Fällig am"),
        ("typ", "Dokumenttyp"), ("bestellnr", "Bestellnummer"),
        ("gesamt", "Gesamtsumme"), ("bemerkung", "Bemerkung"),
        ("intro_text", "Einleitung"), ("footer_notes", "Fußnotizen"),
        ("zahlung_info", "Zahlungsdetails"), ("anzahlung_aufstellung", "Anzahlungen (Aufstellung)"), ("versand_info", "Versanddetails"),
        ("referenz", "Belegreferenzen"), ("originalbelegnummer", "Original-Rechnungsnummer"), ("originalbelegdatum", "Original-Rechnungsdatum"), ("eingangsdatum", "Eingangsdatum"), ("kostenkategorie", "Kostenkategorie"), ("zahlungsreferenz", "Zahlungsreferenz"), ("eingang_gesamt", "Kreditoren-Brutto"), ("eingang_netto", "Kreditoren-Netto"), ("eingang_mwst", "Kreditoren-MwSt."), ("eingang_offen", "Offene Verbindlichkeit"), ("leistungsinfo", "Lieferung / Leistung") ]},
    {"key": "position", "label": "Belegpositionen (Tabellenspalten)", "fields": [
        ("nr", "Positionsnummer"), ("name", "Bezeichnung"),
        ("leistungsdatum", "Leistungsdatum"), ("beschreibung", "Beschreibung"), ("artikelnr", "Artikelnummer"),
        ("menge", "Menge"), ("einheit", "Einheit"), ("preis", "Einzelpreis"),
        ("mwst", "MwSt. %"), ("gesamt", "Positionssumme"),
        ("preis_fmt", "Einzelpreis formatiert"),
        ("gesamt_fmt", "Positionssumme formatiert"), ("rabatt_fmt", "Positionsrabatt"), ("belastung_fmt", "Originalbelastung und Rabattabzug") ]},
]


_FIELD_KEY = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,79}$")
_CUSTOM_FIELD_KEY = re.compile(r"^[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*$")


def feldkatalog(zusatz=None):
    """Systemfelder und freigegebene *Felddefinitionen* (keine echten Werte).

    Eigene Eigenschaften sind ausschließlich in den übergebenen Datensätzen
    unter `formular_werte` lesbar. Für Tabellen/andere Quellen entsteht
    hierdurch kein neuer Datenbankzugriff oder Berechtigungsweg.
    """
    katalog = [{"key": g["key"], "label": g["label"], "fields": [
        {"key": f"{g['key']}.{key}", "label": name}
        for key, name in g["fields"]]} for g in FIELD_GROUPS]
    for gruppe, entries in (zusatz or {}).items():
        if gruppe not in ("kunde", "firma", "beleg") or not isinstance(entries, list):
            continue
        dest = next(g for g in katalog if g["key"] == gruppe)["fields"]
        for entry in entries[:200]:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "")
            if not _FIELD_KEY.fullmatch(key) or key.startswith("_"):
                continue
            name = str(entry.get("label") or key)[:80]
            field = f"{gruppe}.formular_werte.{key}"
            if not any(x["key"] == field for x in dest):
                dest.append({"key": field, "label": name + " (eigenes Feld)"})
    katalog.append({"key": "custom", "label": "Eigene Dokumentfelder", "fields": [
        {"key": "custom." + str(e.get("key")),
         "label": str(e.get("label") or e.get("key")),
         "typ": str(e.get("typ") or "Text")} for e in
        (zusatz or {}).get("custom", []) if isinstance(e, dict)
        and _CUSTOM_FIELD_KEY.fullmatch(str(e.get("key") or ""))]})
    try:
        from .word_fields import word_felder
    except ImportError:
        from word_fields import word_felder
    for entry in [*word_felder(), *((zusatz or {}).get("word", []))]:
        if not isinstance(entry, dict) or not _CUSTOM_FIELD_KEY.fullmatch(str(entry.get("key") or "")):
            continue
        category = str(entry.get("category") or str(entry["key"]).split(".")[0])
        group = next((g for g in katalog if g["key"] == category), None)
        if group is None:
            group = {"key": category, "label": str(entry.get("categoryLabel") or category), "fields": []}
            katalog.append(group)
        if not any(f["key"] == entry["key"] for g in katalog for f in g["fields"]):
            group["fields"].append({"key":entry["key"], "label":str(entry.get("label") or entry["key"])})
    return katalog


def beispieldaten():
    data = {
        "firma": {"name": "Musterfirma GmbH", "adresse": "Musterstraße 1, 12345 Musterstadt",
                  "strasse": "Musterstraße 1", "plz": "12345", "ort": "Musterstadt",
                  "email": "info@beispiel.invalid", "telefon": "01234 5678",
                  "ust_id": "DE123456789", "iban": "DE00 0000 0000 0000 0000 00", "bic": "MUSTDE00"},
        "kunde": {"name": "Beispielkunde", "kundennr": "K-1001",
                  "adresse": "Kundenweg 9, 54321 Beispielstadt", "strasse": "Kundenweg 9",
                  "plz": "54321", "ort": "Beispielstadt", "email": "kunde@beispiel.invalid"},
        "beleg": {"titel": "Rechnung", "nummer": "RE-2026-001",
                  "nummer_label": "Rechnungs-Nr.", "datum": "18.10.2026",
                  "faellig": "01.11.2026", "typ": "Rechnung", "bestellnr": "A-2026-001",
                  "bearbeiter": "Mia Beispiel",
                  "leistungsdatum": "17.10.2026",
                  "leistungsinfo": "Liefer-/Leistungsdatum: 17.10.2026",
                  "zahlung_zeilen": ["Zahlung: Überweisung", "IBAN: DE00 0000 0000 0000 0000 00"],
                  "gesamt": "128,52 €", "bemerkung": "Vielen Dank für Ihren Auftrag."},
        "positionen": [
            {"nr": 1, "name": "Beratungsleistung", "beschreibung": "Beratung", "menge": 2,
             "einheit": "Std.", "preis": 45.0, "mwst": 19, "gesamt": 90.0},
            {"nr": 2, "name": "Material", "beschreibung": "Material", "menge": 1,
             "einheit": "Stk.", "preis": 18.0, "mwst": 19, "gesamt": 18.0},
        ],
    }
    # Der Editor muss dieselben berechneten/ formatierten Positionswerte
    # erhalten wie eine echte Belegausgabe (preis_fmt, gesamt_fmt usw.).
    ctx = sortware_context(data["firma"], data["kunde"],
                           data["beleg"], data["positionen"])
    ctx["firma"]["logo_b64"] = _demo_logo_base64()
    ctx["images"] = {"zahlung.qr": _demo_girocode()}
    return ctx


def abonnement_demo(context, dokumenttyp):
    if str(dokumenttyp).strip().lower() not in ("abo", "abonnement"):
        return
    context["beleg"].update(typ="Abonnement", titel="Abonnement", nummer_label="Abo-Nr.")
    context["custom"].update({"abo.intervall": "Monatlich", "abo.laufzeit": "12 Monate",
                               "abo.abrechnung": "Zum Monatsbeginn"})


from functools import lru_cache


@lru_cache(maxsize=1)
def _demo_girocode():
    """Non-payable sample QR for positioning in the *template* designer.

    Real document previews always obtain their current EPC QR from the record;
    the example cannot accidentally become a live payment instruction.
    """
    import base64
    from io import BytesIO
    try:
        import qrcode
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                            border=4, box_size=4)
        qr.add_data('SORTWARE – BEISPIELVORSCHAU, KEINE ZAHLUNG')
        qr.make(fit=True)
        buffer = BytesIO()
        qr.make_image(fill_color='black', back_color='white').save(buffer, format='PNG')
        return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
    except ImportError:
        return ''


def _demo_logo_base64():
    """Kleines tatsächliches PNG zur Anzeige im separaten Designer."""
    import base64
    from io import BytesIO
    from PIL import Image as PILImage, ImageDraw
    image = PILImage.new("RGB", (340, 96), "#ffffff")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 337, 93), 12, fill="#196844")
    draw.text((20, 35), "SORTWARE DEMO LOGO", fill="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _obj(v):
    return dict(v) if isinstance(v, dict) else {}


def _decimal(v):
    try:
        return Decimal(str(v or 0).replace(",", "."))
    except (ValueError, InvalidOperation):
        return Decimal(0)


def _adresse(record):
    if not record.get("adresse"):
        zeilen = record.get("adresse_zeilen") or []
        if isinstance(zeilen, list):
            record["adresse"] = ", ".join(str(z) for z in zeilen if z)
    return record


def _textposition(item):
    try:
        preis = _decimal(item.get('preis'))
    except (ValueError, TypeError):
        return False
    return not preis and not item.get('preis_eingegeben') and (
        item.get('leerzeile') or item.get('text') == 'Freitext' or
        (not item.get('aus_lager') and not item.get('artikelnr')))


def sortware_context(firma, kunde, beleg, positionen):
    """Normalisiert die bereits übergebenen, autorisierten Sortware-Daten."""
    f, k, b = _adresse(_obj(firma)), _adresse(_obj(kunde)), _obj(beleg)
    f.setdefault("ust_id", f.get("ustid", ""))
    f.setdefault("kontakt", f.get("kontakt", ""))
    try:
        from .issuer import dokument_issuer
    except ImportError:
        from issuer import dokument_issuer
    b["bearbeiter"] = dokument_issuer(b.get("_word_record") or b, b)
    b.setdefault("nummer_label", "Beleg-Nr.")
    b.setdefault("titel", b.get("typ", "Beleg"))
    b.setdefault("betreff", b.get("titel", "Beleg"))
    b.setdefault("referenz", str(b.get("bestellnr") or ""))
    b.setdefault("zahlung_info", "\n".join(str(v) for v in (b.get("zahlung_zeilen") or [])))
    b.setdefault("versand_info", "")
    rec = b.get("_word_record") or b
    if rec.get("anzahlungen"):
        try:
            from .word_bindings import anzahlungen_druckzeilen
        except ImportError:
            from word_bindings import anzahlungen_druckzeilen
        payrows = anzahlungen_druckzeilen(rec, f"{_decimal(rec.get('bezahlter_betrag')):.2f} EUR")
        b["anzahlung_aufstellung"] = "\n".join(
            " | ".join(x for x in (r["anzahlung.datum"], r["anzahlung.beschreibung"], r["anzahlung.betrag"]) if x)
            for r in payrows)
    else:
        b.setdefault("anzahlung_aufstellung", "")
    custom = b.get("formular_werte") or {}
    if not isinstance(custom, dict):
        custom = {}
    # Benutzervariablen sind immer Dokument-Snapshots, niemals live abgerufene
    # Personen-/Kundendaten. Originalschlüssel können Punkte enthalten.
    result = {"firma": f, "kunde": k, "beleg": b,
              "custom": custom, "formular": custom, "positionen": []}
    positions=positionen or []
    # The server-only renderer passes frozen rows without local rebate links.
    # Local native document presentation uses the shared projection; no local
    # storage import or lookup is needed on the server.
    if any(item.get("doc_rabatt_ziel") or item.get("pos_rabatt_ziel") for item in positions if isinstance(item,dict)):
        from core.dokument_rabatt import druckpositionen
        positions=druckpositionen(positions)
    for ix, item in enumerate(positions[:_MAX_ROWS], 1):
        row = _obj(item)
        if not row:
            continue
        row.setdefault("nr", ix)
        if "gesamt" not in row:
            row["gesamt"] = float(_decimal(row.get("menge")) * _decimal(row.get("preis")))
        for key in ("preis", "gesamt"):
            val = _decimal(row.get(key))
            row.setdefault(key + "_fmt", f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " EUR")
        if row.get("_rabatt_gebunden"):
            row["belastung_fmt"]=f"{row['belastung_brutto']:.2f} EUR\n-{row['rabatt_abzug']:.2f} EUR"
        else:row.setdefault("belastung_fmt",row["gesamt_fmt"])
        # Der ReportLab-Designer erhält dieselben leeren Spalten wie
        # Word, Qt-Tabelle und A4-Builder. Rechenwerte im Record bleiben
        # numerisch und werden nicht verändert.
        if _textposition(row):
            for key in ("nr", "menge", "preis", "mwst", "gesamt", "preis_fmt", "gesamt_fmt", "leistungsdatum", "datum"):
                row[key] = ""
        result["positionen"].append(row)
    return result


def _lookup(path, context, row=None):
    segments = path.split(".")
    if not segments:
        return None
    if segments[0] not in _ALLOWED_GROUPS:
        # Individuelle Sortware-Formularschlüssel können wie im Word-
        # Mapping eigene Gruppen enthalten, z. B. reise.kosten.fahrt.
        # Ausschließlich explizite Snapshot-Werte werden aufgelöst.
        result = (context.get("custom") or {}).get(path)
        return result if isinstance(result, (str, int, float, Decimal, bool)) else None
    gruppe = segments[0]
    if gruppe in ("custom", "formular"):
        result = (context.get("custom") or {}).get(".".join(segments[1:]))
        return result if isinstance(result, (str, int, float, Decimal, bool)) else None
    obj = row if gruppe == "position" else context.get(gruppe, {})
    for index, segment in enumerate(segments[1:], 1):
        if not isinstance(obj, dict) or segment.startswith("_"):
            return None
        if segment == "formular_werte":
            custom = obj.get(segment) or {}
            if isinstance(custom, dict):
                val = custom.get(".".join(segments[index + 1:]))
                return val if isinstance(val, (str, int, float, Decimal, bool)) else None
        obj = obj.get(segment)
    return obj if isinstance(obj, (str, int, float, Decimal, bool)) else None


def _text(value):
    if value is None:
        return ""
    return str(value)


def bind_text(value, context, *, row=None, xml=True):
    """Nur bekannte Datenquellen ersetzen. Werte im ReportLab-XML escapen."""
    if not isinstance(value, str) or "{{" not in value:
        return value
    def replace(match):
        result = _lookup(match.group(1), context, row=row)
        txt = _text(result)
        return escape(txt, quote=True) if xml else txt
    return _PATTERN.sub(replace, value)


def _column_spec(raw, allow_custom=False):
    # "name:Artikel; menge:Menge; preis:EUR" – nur Positionen, keine Ausdrücke.
    choices = {key for key, _ in FIELD_GROUPS[-1]["fields"]}
    cols = []
    if not isinstance(raw, str):
        raw = "name:Artikel;menge:Menge;preis:Einzelpreis;gesamt:Gesamt"
    for part in raw.split(";")[:24]:
        key, _, label = part.strip().partition(":")
        key = key.strip().removeprefix("position.")
        if key not in choices and not (allow_custom and _FIELD_KEY.fullmatch(key)):
            continue
        cols.append((key, (label.strip() or key)[:60]))
    return cols or [("name", "Position"), ("menge", "Menge"), ("preis", "Preis")]


def bild_quelle(ident, context):
    """Nur definierte Bild-IDs auflösen; niemals freie Dateipfade verwenden."""
    ident = str(ident or "").strip()
    if ident == "firma.logo":
        firma = context.get("firma") or {}
        encoded = firma.get("logo_b64")
        if isinstance(encoded, str) and encoded and len(encoded) < 8_000_000:
            ext = str(firma.get("logo_ext") or ".png").lower()
            mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
            return "data:" + mime + ";base64," + encoded
        path = firma.get("logo_path")
        if isinstance(path, str) and path:
            from pathlib import Path
            if Path(path).is_file() and Path(path).stat().st_size <= 5_000_000:
                import base64
                mime = "image/jpeg" if Path(path).suffix.lower() in (".jpg", ".jpeg") else "image/png"
                return "data:" + mime + ";base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii")
    if ident in ("zahlung.qr", "zahlung.paypal_qr", "gutschein.barcode"):
        return (context.get("images") or {}).get(ident, "")
    if (ident.startswith("bild.") and len(ident) <= 120 and _CUSTOM_FIELD_KEY.fullmatch(ident[5:])) or re.fullmatch(r"hotel[1-9][0-9]*\.foto",ident):
        src = (context.get("custom") or {}).get(ident)
        if isinstance(src, str) and src.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")) and len(src) <= 8_000_000:
            return src
    return ""


def bind_spec(spec, context, *, format_erhalten=False):
    """Nichtdestruktive, rekursive Bindung für Text, Dekorationen und Tabellen.

    Systemfelder der Seitennummerierung {page}/{pages} bleiben erhalten.
    Die neue Eigenschaft sortwareRows=positionen macht aus einer gestalteten
    ReportLab-Tabelle eine wiederholbare Positionstabelle mit Seitenumbruch.
    """
    try:
        from .document_header import (upgrade_header, CONTENT_KEYS, prepare_headers,
                                      briefkopf_adresszeilen_binden,
                                       beleginfos_in_dokument, leere_beleginfos_entfernen)
    except ImportError:
        from document_header import (upgrade_header, CONTENT_KEYS, prepare_headers,
                                     briefkopf_adresszeilen_binden,
                                     beleginfos_in_dokument, leere_beleginfos_entfernen)
    spec = upgrade_header(spec)
    try:
        from .output_formats import apply_format
    except ImportError:
        from output_formats import apply_format
    record=(context.get('beleg') or {}).get('_word_record',context.get('beleg') or {})
    if spec.get('_sortware_reiseplanung_template'):
        from pdfs.reisevergleich import reiseplanung_spec
        from services.designer_merge import merge_document_layout
        spec = merge_document_layout(spec, reiseplanung_spec(), reiseplanung_spec(record))
        spec.pop('_sortware_reiseplanung_template', None)
    output = record.get('ausgabe') or {}
    # Document data belong to the template, even when a different output
    # format supplies the letterhead. Legacy format copies are sanitized.
    spec = beleginfos_in_dokument(spec)
    if not format_erhalten:
        spec = apply_format(spec, output)
    briefkopf_adresszeilen_binden(spec, context)
    if spec.get("word_import"):
        try:
            from .word_bindings import binde_word_spec
        except ImportError:
            from word_bindings import binde_word_spec
        result = binde_word_spec(spec, context)
    else:
        result = copy.deepcopy(spec)

    bindings = result.setdefault("_sortwareDocumentBindings", {})
    def mark(node, slot, raw):
        keys=list(dict.fromkeys(_PATTERN.findall(raw))) if isinstance(raw,str) else []
        if keys and node.get("id"):
            bindings.setdefault(node["id"], {})[slot] = keys

    def visit(nodes):
        for node in nodes:
            props = node.get("props") or {}
            for key,val in props.items():
                if key == "data" and isinstance(val,list):
                    for ri,row in enumerate(val):
                        if isinstance(row,list):
                            for ci,cell in enumerate(row):
                                mark(node,f"data:{ri}:{ci}",cell)
                elif isinstance(val,str):
                    mark(node,key,val)
            if node.get('type') == 'document_header':
                record = (context.get('beleg') or {}).get('_word_record', context.get('beleg') or {})
                props['_output'] = copy.deepcopy(record.get('ausgabe') or {})
                # Feste Briefkopf-Logos aus dem Ausgabetyp erhalten; nur eine
                # tatsächlich aufgelöste Stammdaten-Bildquelle hat Vorrang.
                props['file'] = bild_quelle(props.get('sortwareImageId') or '', context) or props.get('file', '')
                for key in CONTENT_KEYS:
                    props[key] = bind_text(props.get(key, ''), context)
            if node.get("type", "").startswith("chart_") and props.get("sortwareChartSource"):
                source = str(props["sortwareChartSource"])
                if source in ("positionen.menge", "positionen.gesamt", "positionen.preis"):
                    field = source.split(".")[1]
                    items = (context.get("positionen") or [])[:12]
                    values = []
                    for item in items:
                        try:
                            values.append(max(0, float(item.get(field) or 0)))
                        except (ValueError, TypeError):
                            values.append(0.0)
                    if node.get("type") == "chart_pie":
                        props["data"] = values
                        props["labels"] = [str(item.get("name") or i+1)[:30] for i, item in enumerate(items)]
                    else:
                        props["data"] = [values]
                        props["categories"] = [str(item.get("name") or i+1)[:30] for i, item in enumerate(items)]
            if node.get("type") == "image" and props.get("sortwareImageId"):
                props["file"] = bild_quelle(props["sortwareImageId"], context)
            if node.get("type") == "table" and props.get("sortwareRows"):
                source = str(props["sortwareRows"])
                # Separate, authorized data source. Never evaluate expressions
                # or fetch a different user/firm's records from a template.
                if source == "positionen":
                    items = context.get("positionen") or []
                    prefix = "position"
                elif re.fullmatch(r"formular\.[A-Za-z_][A-Za-z0-9_]{0,79}", source):
                    items = (context.get("formular") or {}).get(source.partition(".")[2], [])
                    prefix = ""
                else:
                    items, prefix = [], ""
                if not isinstance(items, list):
                    items = []
                cols = _column_spec(props.get("sortwareColumns"), allow_custom=not bool(prefix))
                rows = [[label for _, label in cols]]
                for item_index,item in enumerate(items[:_MAX_ROWS]):
                    if not isinstance(item, dict):
                        continue
                    if prefix:
                        if node.get("id"):
                            for col,(key,_) in enumerate(cols):
                                bindings.setdefault(node["id"],{})[f"data:{len(rows)}:{col}"]=["position."+key+":"+str(item_index)]
                        rows.append([bind_text("{{position." + key + "}}", context, row=item, xml=True)
                                     for key, _ in cols])
                    else:
                        rows.append([escape(str(item.get(key, ""))) for key, _ in cols])
                props["data"] = rows
                props["headerRow"] = True
                props["repeatRows"] = 1
            if node.get("type") == "din_address":
                for field in ("sender", "recipient_name", "recipient_address"):
                    if isinstance(props.get(field), str):
                        props[field] = bind_text(props[field], context, xml=False)
            for key in ("text", "title", "subtitle", "caption"):
                if isinstance(props.get(key), str):
                    props[key] = bind_text(props[key], context)
            # Auch Aufzählungen und beschriftete Vektorzeichnungen nutzen
            # dieselbe Feldauflösung wie normale Textbausteine.
            if node.get("type") == "list" and isinstance(props.get("items"), list):
                props["items"] = [bind_text(item, context) for item in props["items"]]
            if node.get("type") == "drawing" and isinstance(props.get("shapes"), list):
                for shape in props["shapes"]:
                    if isinstance(shape, dict) and isinstance(shape.get("text"), str):
                        shape["text"] = bind_text(shape["text"], context, xml=False)
            # Normale, bereits entworfene Tabellen mit Platzhaltern.
            if node.get("type") == "table" and isinstance(props.get("data"), list):
                props["data"] = [
                    [bind_text(cell, context) for cell in row] if isinstance(row, list) else row
                    for row in props["data"]]
            if isinstance(node.get("children"), list):
                visit(node["children"])

    visit(result.get("story") or [])
    for key in ("all", "first", "later"):
        visit((result.get("decorations") or {}).get(key) or [])
    return prepare_headers(leere_beleginfos_entfernen(result))
