"""Fiktiver Dienstleistungsvertrag für den bestehenden ReportLab-Designer."""

from datetime import date
from decimal import Decimal, InvalidOperation


TYP = "vertrag.dienstleistung.prototyp"
TITEL = "Dienstleistungsvertrag (Prototyp)"
FELDER = (
    ("nummer", "Vertragsnummer", "DEMO-DL-001", True),
    ("auftraggeber", "Auftraggeber", "Musterkunde GmbH", True),
    ("auftragnehmer", "Auftragnehmer", "Beispielservice GmbH", True),
    ("leistung", "Leistung", "Einrichtung einer fiktiven Projektablage", True),
    ("beginn", "Beginn", "2027-01-15", True),
    ("ende", "Ende", "2027-02-15", True),
    ("preis", "Preis in EUR", "1250,00", True),
    ("faellig", "Fälligkeit", "2027-03-01", True),
    ("bearbeiter", "Issuer", "Alex Beispiel", False),
)


TITEL_FELD = ("titel", "Vertragstitel", "Individuelle Vereinbarung", False)
VERTRAGSFELDER = FELDER + (TITEL_FELD,)


def beispielwerte():
    return {key: standard for key, _, standard, _ in FELDER}


def reise_beispielwerte():
    demo = {"nummer": "REISE-BEISPIEL", "kunde": "Musterkunde", "preis": "1.250,00 EUR",
            "reiseziel": "Beispielstadt", "reisezeit": "01.–03.03.2027", "reisende": "2 Erwachsene",
            "leistung": "Beispielreise", "gueltig_bis": "15.02.2027",
            "zahlung": "Zahlungsdetails wie vereinbart", "annahmelink": "https://example.invalid/annahme"}
    return {f"reise.{key}": val for key, val in demo.items()}


def katalog(*, mit_titel=False, label="Dienstleistungsvertrag"):
    return {"key": "vertrag", "label": label, "fields": [
        {"key": f"custom.vertrag.{key}", "label": label, "pflicht": pflicht}
        for key, label, _, pflicht in (VERTRAGSFELDER if mit_titel else FELDER)
    ]}


def kontext(werte):
    daten = {key: str(werte.get(key) or "").strip() for key, _, _, _ in FELDER}
    fehlen = [label for key, label, _, pflicht in FELDER if pflicht and not daten[key]]
    if fehlen:
        raise ValueError("Pflichtfelder fehlen: " + ", ".join(fehlen))
    if "titel" in werte:
        daten["titel"] = vertragstitel_pruefen(werte["titel"], erforderlich=True)
    tage = {}
    for key in ("beginn", "ende", "faellig"):
        try:
            tage[key] = date.fromisoformat(daten[key])
        except ValueError as exc:
            raise ValueError("Bitte Beginn, Ende und Fälligkeit als JJJJ-MM-TT eingeben.") from exc
        daten[key] = tage[key].strftime("%d.%m.%Y")
    if tage["ende"] < tage["beginn"]:
        raise ValueError("Das Ende liegt vor dem Vertragsbeginn.")
    try:
        preis = Decimal(daten["preis"].replace(",", "."))
        if not preis.is_finite() or not 0 <= preis <= Decimal("999999999.99") or preis.as_tuple().exponent < -2:
            raise InvalidOperation
    except InvalidOperation as exc:
        raise ValueError("Bitte einen Preis in EUR mit höchstens zwei Nachkommastellen eingeben.") from exc
    daten["preis"] = f"{preis:.2f}".replace(".", ",") + " EUR"
    return {f"vertrag.{key}": wert for key, wert in daten.items()}


def vertragstitel_pruefen(wert, *, erforderlich=False):
    titel = " ".join(str(wert or "").split())
    if not titel and erforderlich:
        raise ValueError("Bitte einen Vertragstitel eingeben.")
    if len(titel) > 160:
        raise ValueError("Der Vertragstitel darf höchstens 160 Zeichen haben.")
    return titel


def kompaktstile():
    return {
        "VertragTitel": {"parent": "Normal", "fontName": "Helvetica-Bold", "fontSize": 17,
                         "leading": 22, "spaceBefore": 0, "spaceAfter": 9, "textColor": "#17212A"},
        "VertragAbschnitt": {"parent": "Normal", "fontName": "Helvetica-Bold", "fontSize": 11.5,
                             "leading": 15, "spaceBefore": 13, "spaceAfter": 4, "textColor": "#203B50"},
        "VertragText": {"parent": "Normal", "fontName": "Helvetica", "fontSize": 10.5,
                        "leading": 15, "spaceAfter": 7, "textColor": "#293542"},
        "VertragDaten": {"parent": "Normal", "fontName": "Helvetica", "fontSize": 10,
                         "leading": 14, "spaceBefore": 0, "spaceAfter": 0, "textColor": "#17212A"},
    }


def _vertragselement(ident, art, text, stil, *, stufe=0):
    return {"id": ident, "type": art,
            "props": {"text": text, "style": stil, **({"level": stufe} if art == "heading" else {})},
            "children": []}


def _datenblock(ident, zeilen):
    def zelle(label, variable):
        return f'<font size="8" color="#41566A"><b>{label}</b></font><br/>{variable}'

    def befehl(art, *werte):
        return {"command": art, "start": [0, 0], "end": [-1, -1], "values": list(werte)}

    return {"id": ident, "type": "table",
            "props": {"data": [[zelle(*paar) if paar else "" for paar in row] for row in zeilen],
                      "headerRow": False, "borders": "horizontal", "borderColor": "#CBD6DE",
                      "borderWidth": 0.6, "cellStyle": "VertragDaten", "splitInRow": True,
                      "spaceBefore": 2, "spaceAfter": 6,
                      "commands": [befehl("BACKGROUND", "#F2F6F9"),
                                   befehl("LEFTPADDING", 10), befehl("RIGHTPADDING", 10),
                                   befehl("TOPPADDING", 5), befehl("BOTTOMPADDING", 5)]},
            "children": []}


def _unterschriftsblock(ident, *, alter_tabellenanker=None):
    props = {"title": "Unterschriften", "fieldCount": 2, "layout": "columns",
             "label1": "Auftraggeber", "label2": "Auftragnehmer",
             "style": "VertragAbschnitt", "cellStyle": "VertragDaten",
             "fieldHeight": 32, "gap": 24}
    if alter_tabellenanker:
        props["_formerSignatureTableId"] = alter_tabellenanker
    return {"id": ident, "type": "signature_block", "children": [], "props": props}


def signaturblock_aus_altbestand(spec):
    """Ersetzt nur den unveränderten werkseitigen Altblock in einer Arbeitskopie."""
    import re
    from copy import deepcopy

    story = spec.get("story") or []
    for index, (heading, table) in enumerate(zip(story, story[1:])):
        ident = heading.get("id")
        match = re.fullmatch(r"vertrag-(\d+)", str(ident or ""))
        if not match:
            continue
        erwartet = _vertragselement(ident, "heading", "Unterschriften", "VertragAbschnitt", stufe=1)
        markiert = deepcopy(erwartet)
        markiert["props"]["vertragUnterschrift"] = True
        if heading not in (erwartet, markiert):
            continue
        tabellen_id = f"vertrag-{int(match.group(1)) + 1}"
        expected_table = {"id": tabellen_id, "type": "table", "children": [],
                          "props": {"data": [["", "", ""], ["Auftraggeber", "", "Auftragnehmer"]],
                                    "colWidths": [None, 24, None], "cellStyle": "VertragDaten", "headerRow": False,
                                    "borders": "none", "rowHeights": [32, None],
                                    "commands": [{"command": "LINEBELOW", "start": [0, col], "end": [0, col],
                                                  "values": [0.6, "#8193A1"]} for col in (0, 2)]}}
        if table != expected_table:
            continue
        result = deepcopy(spec)
        result["story"][index:index + 2] = [_unterschriftsblock(ident, alter_tabellenanker=tabellen_id)]
        return result
    return spec


def modernes_layout(*, reise=False):
    """Reusable editable content and styles, without changing paper or letterhead."""
    titel = "Verbindliches Reiseangebot" if reise else "Dienstleistungsvertrag"
    prefix = "reisevertrag" if reise else "vertrag"
    ns = "reise" if reise else "vertrag"

    def feld(key):
        return "{{custom." + ns + "." + key + "}}"

    story = [_vertragselement(prefix + "-0", "heading", titel, "VertragTitel")]

    def hinzufuegen(art, text, stil, stufe=0):
        story.append(_vertragselement(f"{prefix}-{len(story)}", art, text, stil, stufe=stufe))

    def absatz(text):
        hinzufuegen("paragraph", text, "VertragText")

    def rahmen(zeilen):
        story.append(_datenblock(f"{prefix}-{len(story)}", zeilen))

    def abschnitt(nummer, titel, *absaetze):
        hinzufuegen("heading", f"§ {nummer}  {titel}", "VertragAbschnitt", 1)
        for text in absaetze:
            absatz(text)

    if reise:
        rahmen([[("Angebotsnummer", feld("nummer")), ("Gültig bis", feld("gueltig_bis"))],
                [("Reiseziel", feld("reiseziel")), ("Reisezeitraum", feld("reisezeit"))]])
        abschnitt(1, "Reisende", feld("reisende"))
        abschnitt(2, "Gegenstand des Angebots", feld("leistung"))
        abschnitt(3, "Preis und Zahlung",
                  "<b>Gesamtpreis:</b> " + feld("preis"), feld("zahlung"))
        abschnitt(4, "Annahme des Angebots",
                  '<link href="{{custom.reise.annahmelink}}" color="#154A72"><u>Angebot annehmen</u></link>')
    else:
        rahmen([[("Vertragsnummer", feld("nummer")), ("Issuer", feld("bearbeiter"))]])
        abschnitt(1, "Vertragsparteien", "<b>Auftraggeber:</b> " + feld("auftraggeber"),
                  "<b>Auftragnehmer:</b> " + feld("auftragnehmer"))
        abschnitt(2, "Vereinbarte Leistung", feld("leistung"))
        abschnitt(3, "Zeitraum", feld("beginn") + " bis " + feld("ende"))
        abschnitt(4, "Vergütung und Fälligkeit",
                  "<b>Vergütung:</b> " + feld("preis") + "   |   <b>Fällig am:</b> " + feld("faellig"))
        story.append(_unterschriftsblock(f"{prefix}-{len(story)}"))
    if reise:
        story.insert(2, _vertragselement("reisevertrag-issuer", "paragraph",
                     "Issuer: {{beleg.bearbeiter}}", "VertragText"))
    return {"story": story, "styles": kompaktstile()}


def modernes_layout_uebernehmen(spec, layout):
    from copy import deepcopy

    result = deepcopy(spec)
    result["story"] = deepcopy(layout["story"])
    styles = result.setdefault("styles", {})
    namen = {}
    for basis, stil in layout["styles"].items():
        name, nr = basis, 2
        while name in styles and styles[name] != stil:
            name = f"{basis}_{nr}"
            nr += 1
        styles.setdefault(name, deepcopy(stil))
        namen[basis] = name
    for node in result["story"]:
        for attr in ("style", "cellStyle"):
            key = node["props"].get(attr)
            if key in namen:
                node["props"][attr] = namen[key]
    return result


def startvorlage(*, prototyp=True):
    from .sortware_library import blank_spec

    spec = blank_spec(TITEL if prototyp else "Dienstleistungsvertrag")
    zeilen = (
        ("heading", "Dienstleistungsvertrag"),
        ("paragraph", ("Prototyp mit fiktiven Daten · " if prototyp else "Vertragsnummer: ")
         + "{{custom.vertrag.nummer}}"),
        ("heading", "Vertragsparteien"),
        ("paragraph", "Auftraggeber: {{custom.vertrag.auftraggeber}}"),
        ("paragraph", "Auftragnehmer: {{custom.vertrag.auftragnehmer}}"),
        ("heading", "Leistung und Zeitraum"),
        ("paragraph", "{{custom.vertrag.leistung}}"),
        ("paragraph", "{{custom.vertrag.beginn}} bis {{custom.vertrag.ende}}"),
        ("heading", "Vergütung"),
        ("paragraph", "{{custom.vertrag.preis}} · fällig am {{custom.vertrag.faellig}}"),
        ("paragraph", "Issuer: {{custom.vertrag.bearbeiter}}"),
        ("heading", "Unterschriften"),
        ("paragraph", "Auftraggeber _______________________  Auftragnehmer _______________________"),
    )
    spec["story"] = [{"id": f"vertrag-{index}", "type": art,
                      "props": {"text": text, **({"level": 1} if art == "heading" and index else {})}}
                     for index, (art, text) in enumerate(zeilen)]
    if not prototyp:
        spec = vorlage_mit_briefkopf(modernes_layout_uebernehmen(spec, modernes_layout()))
        header = spec["decorations"]["all"][0]
        header["props"]["recipient_text"] = "{{custom.vertrag.briefempfaenger}}"
    return spec


def vorlage_mit_briefkopf(spec):
    """Compose the same ReportLab output letterhead without modifying the source."""
    try:
        from .document_header import DEFAULTS, upgrade_header
    except ImportError:
        from document_header import DEFAULTS, upgrade_header
    result = upgrade_header(signaturblock_aus_altbestand(spec))
    decorations = result.setdefault("decorations", {})
    if not any(n.get("type") == "document_header" for group in decorations.values() for n in group):
        used = {n.get("id") for group in [*decorations.values(), result.get("story", [])] for n in group}
        ident = "contract-letterhead"
        while ident in used:
            ident += "-1"
        decorations.setdefault("all", []).insert(0, {
            "id": ident, "type": "document_header",
            "props": {**DEFAULTS, "details_text": ""}, "children": [],
        })
    return result


def briefkopf_spec(spec, firma, empfaenger, beleg, *, custom=None):
    from .sortware_bindings import bind_spec, sortware_context

    result = vorlage_mit_briefkopf(spec)
    context = sortware_context(firma, empfaenger, beleg, [])
    if custom is not None:
        context["custom"] = custom
    ausgabe = beleg.get("ausgabe") or {}
    bereits_gestaltet = bool(ausgabe.get("format_id") and ausgabe.get("format_revision") is not None
                             and result.get("_applied_output") == [ausgabe["format_id"], ausgabe["format_revision"]])
    return bind_spec(result, context, format_erhalten=bereits_gestaltet)


def angaben_felder():
    from core.vertragsangaben import DETAIL_FELDER
    return DETAIL_FELDER


def angaben_katalog():
    return {"key": "vertragsangaben", "label": "Vertragsangaben", "fields": [
        {"key": f"custom.vertrag.{key}", "label": label}
        for key, label, _ in angaben_felder()
    ]}


def angaben_kontext(angaben):
    from core.vertragsangaben import bereinigen
    daten = bereinigen(angaben or {})
    return {f"vertrag.{key}": daten.get(key, "") for key, _, _ in angaben_felder()}


_ANGABEN_PREFIX = "sortware-vertragsangabe-"


def angaben_spec(spec, angaben, *, vertragstyp=None):
    """Ergänzt ausgefüllte, einschlägige Angaben, ohne Bestandslayout zu ersetzen."""
    from copy import deepcopy
    from re import compile
    from xml.sax.saxutils import escape
    from core.vertragsangaben import automatisch_im_pdf
    from services.vertragsklauseln import _unterschrift

    daten = angaben_kontext(angaben)
    aktive = {key for key, _, _ in angaben_felder()
              if daten.get("vertrag." + key) and automatisch_im_pdf(key, vertragstyp, angaben)}
    result = deepcopy(spec)
    story = result["story"]
    bewusst_ausgelassen = set(result.get("_vertrag_angaben_ausgelassen") or [])
    marker = compile(r"\{\{\s*custom\.vertrag\.([a-z_]+)\s*\}\}")
    verwendet, vorhandene = set(), set()

    def werte(value):
        if isinstance(value, str):
            verwendet.update(marker.findall(value))
        elif isinstance(value, list):
            for item in value:
                werte(item)
        elif isinstance(value, dict):
            for item in value.values():
                werte(item)

    def visit(nodes):
        for node in nodes:
            vorhandene.add(node.get("id"))
            props = node.get("props") or {}
            # Nur echte Platzierungen des Nutzers unterdrücken eine
            # automatisch ergänzte Zeile mit derselben Quelle.
            if not props.get("vertragAngabe"):
                werte(props)
            visit(node.get("children") or [])

    for nodes in [story, *(result.get("decorations") or {}).values()]:
        visit(nodes)

    def filtern(nodes):
        for node in nodes:
            key = (node.get("props") or {}).get("vertragAngabe")
            if key and (key not in aktive or key in verwendet or key in bewusst_ausgelassen):
                continue
            if node.get("children"):
                node["children"] = list(filtern(node["children"]))
            yield node

    story[:] = list(filtern(story))
    for gruppe, nodes in (result.get("decorations") or {}).items():
        result["decorations"][gruppe] = list(filtern(nodes))

    position = next((i for i, n in enumerate(story) if _unterschrift(n)), len(story))
    for key, label, _ in angaben_felder():
        ident = _ANGABEN_PREFIX + key
        if key not in aktive or ident in vorhandene or key in verwendet or key in bewusst_ausgelassen:
            continue
        props = {"text": "<b>" + escape(label) + ":</b> {{custom.vertrag." + key + "}}",
                 "vertragAngabe": key}
        if "VertragText" in (result.get("styles") or {}):
            props["style"] = "VertragText"
        story.insert(position, {"id": ident, "type": "paragraph", "props": props, "children": []})
        position += 1
    return result


def ausgeblendete_angaben_behalten(spec, bisher, angaben, *, vertragstyp=None):
    """Beim Layoutspeichern nicht sichtbare, gebundene Blöcke unverändert behalten."""
    from copy import deepcopy
    from core.vertragsangaben import automatisch_im_pdf

    vorher = (bisher or {}).get("story") or []
    daten = angaben_kontext(angaben)
    story = spec["story"]
    ids = {n.get("id") for n in story}
    ausgelassen = set(spec.get("_vertrag_angaben_ausgelassen") or [])
    for i, node in reversed(list(enumerate(vorher))):
        props = node.get("props") or {}
        key = props.get("vertragAngabe")
        if (not key or key in ausgelassen or (daten.get("vertrag." + key) and automatisch_im_pdf(key, vertragstyp, angaben))
                or "{{custom.vertrag." + key + "}}" not in str(props.get("text", ""))
                or node.get("id") in ids):
            continue
        anker = next((n.get("id") for n in vorher[i + 1:] if n.get("id") in ids), None)
        position = next((i for i, n in enumerate(story) if n.get("id") == anker), len(story))
        story.insert(position, deepcopy(node))
        ids.add(node["id"])
    return spec


def empfaengerzeilen(kunde, auftraggeber=""):
    """Gleiche echte Adresszeilen für kompakten und Fenster-Briefkopf."""
    kunde = kunde or {}
    name = str(kunde.get("name") or auftraggeber or "").strip()
    adresse = kunde.get("adresse_zeilen") or str(kunde.get("adresse") or "").splitlines()
    if isinstance(adresse, str):
        adresse = adresse.splitlines()
    zeilen = [str(zeile).strip() for zeile in adresse if str(zeile or "").strip()]
    if name and (not zeilen or zeilen[0] != name):
        zeilen.insert(0, name)
    return zeilen


def ausgabe_spec(spec, werte, firma, *, empfaenger=None, ausgabe=None, angaben=None, vertragstyp=None):
    from .sortware_library import spec_pruefen

    kunde = empfaenger or {"name": werte.get("auftraggeber") or ""}
    ausgabe = ausgabe or {}
    custom = kontext(werte) | angaben_kontext(angaben)
    custom["vertrag.briefempfaenger"] = "\n".join(empfaengerzeilen(kunde, werte.get("auftraggeber")))
    return briefkopf_spec(spec_pruefen(angaben_spec(spec, angaben, vertragstyp=vertragstyp)), firma, kunde,
                         {"ausgabe": ausgabe}, custom=custom)


def pdf_bytes(spec, werte, *, firma=None, empfaenger=None, ausgabe=None, angaben=None, vertragstyp=None):
    from .app.render import render_pdf
    from .app.spec import load_spec
    from .sortware_bindings import bind_spec
    from .sortware_library import spec_pruefen

    gebunden = (bind_spec(spec_pruefen(angaben_spec(spec, angaben, vertragstyp=vertragstyp)),
                          {"custom": kontext(werte) | angaben_kontext(angaben)}) if firma is None
                 else ausgabe_spec(spec, werte, firma, empfaenger=empfaenger, ausgabe=ausgabe, angaben=angaben, vertragstyp=vertragstyp))
    return render_pdf(load_spec(gebunden))
