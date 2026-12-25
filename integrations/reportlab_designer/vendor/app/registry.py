"""Element-, Stil- und Dekorationskatalog des Designers.

Dieses Modul ist die **einzige Wahrheit** für

1. die Bausteine-Palette und den Eigenschaften-Editor der Oberfläche
   (``GET /api/registry``),
2. die Validierung der Spezifikation (``app.spec``),
3. die KI-/Entwickler-Dokumentation (``app.docsgen``).

Jeder Eintrag enthält Typ, Beschriftung, Icon, Dokumentationstext und die
Eigenschaften mit Typ, Standardwert und Hilfe – daraus generiert die
Oberfläche automatisch Formulare, ohne selbst Elemente zu kennen.
"""
from __future__ import annotations

from typing import Any, Optional

# ------------------------------------------------------------------ Hilfen


def prop(key: str, label: str, type_: str, default: Any = None, help_: str = "",
         group: str = "Inhalt", **kw) -> dict:
    """Eigenschaftsdeskriptor anlegen (wird direkt an die Oberfläche gegeben)."""
    d = {"key": key, "label": label, "type": type_, "default": default,
         "help": help_, "group": group}
    d.update(kw)
    return d


def element(type_: str, label: str, group: str, icon: str, doc: str,
            props: list[dict], children: str = "none",
            defaults: Optional[dict] = None, summary: str = "") -> dict:
    """Elementtyp-Deskriptor anlegen."""
    return {
        "type": type_, "label": label, "group": group, "icon": icon,
        "doc": doc, "props": props, "children": children,
        "defaults": defaults or {}, "summary": summary or label,
    }


# ------------------------------------------------------------- Gruppen

GROUPS = [
    {"key": "text", "label": "Text & Struktur"},
    {"key": "tabellen", "label": "Tabellen"},
    {"key": "medien", "label": "Medien & Grafik"},
    {"key": "diagramme", "label": "Diagramme"},
    {"key": "seiten", "label": "Seitenlogik"},
    {"key": "erweitert", "label": "Erweitert"},
]

# ------------------------------------------------------ Standard-Schriften

STANDARD_FONTS = [
    "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique",
    "Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic",
    "Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique",
    "Symbol", "ZapfDingbats",
]

ALIGN_OPTIONS = [
    {"value": "", "label": "aus Stil"},
    {"value": "left", "label": "linksbündig"},
    {"value": "center", "label": "zentriert"},
    {"value": "right", "label": "rechtsbündig"},
    {"value": "justify", "label": "Blocksatz"},
]

ALIGN_STRICT_OPTIONS = [o for o in ALIGN_OPTIONS if o["value"] != ""]

# --------------------------------------------------- Tabellen-Stilbefehle

def _cmds(*pairs: tuple) -> list:
    """TableStyle-Befehle als Auswahlliste mit deutscher Hilfe."""
    return [{"value": name, "label": name, "help": help_} for name, help_ in pairs]


TABLE_COMMANDS = _cmds(
    ("BACKGROUND", "Hintergrundfläche füllen"),
    ("TEXTCOLOR", "Textfarbe setzen"),
    ("GRID", "Vollständiges Gitter mit Stärke und Farbe"),
    ("BOX", "Rahmen um den gesamten Bereich"),
    ("INNERGRID", "Nur die Innenlinien"),
    ("LINEABOVE", "Linie oberhalb des Bereichs"),
    ("LINEBELOW", "Linie unterhalb des Bereichs"),
    ("LINEBEFORE", "Linie links vom Bereich"),
    ("LINEAFTER", "Linie rechts vom Bereich"),
    ("ALIGN", "Textausrichtung (LEFT/CENTER/RIGHT)"),
    ("VALIGN", "Vertikale Ausrichtung (TOP/MIDDLE/BOTTOM)"),
    ("FONTNAME", "Schriftart setzen"),
    ("FONTSIZE", "Schriftgröße setzen"),
    ("LEADING", "Zeilenhöhe setzen"),
    ("TOPPADDING", "Innenabstand oben"),
    ("BOTTOMPADDING", "Innenabstand unten"),
    ("LEFTPADDING", "Innenabstand links"),
    ("RIGHTPADDING", "Innenabstand rechts"),
    ("ROWBACKGROUNDS", "Wechselnde Zeilenhintergründe"),
    ("SPAN", "Zellen zu einer Fläche verbinden"),
    ("NOSPLIT", "Bereich nicht über Seiten umbrechen"),
)

# ------------------------------------------------------------ Dekorationen

DECORATION_ELEMENTS = [
    element(
        'document_header', 'Kopfzeile', 'deko', 'i_text',
        'Automatischer Seitenkopf. Briefkopf und Empfängerposition folgen der Ausgabeart. '
        'Bearbeitbar sind nur die enthaltenen Daten; die Anschrift steht auf der ersten Seite.',
        [prop('company_text', 'Firmenangaben', 'textarea', '<b>{{firma.name}}</b><br/>{{firma.adresse}}'),
         prop('recipient_text', 'Empfänger', 'textarea', '{{kunde.name}}<br/>{{kunde.adresse}}'),
         prop('details_text', 'Beleginformationen', 'textarea', '{{beleg.nummer_label}}: {{beleg.nummer}}<br/>Datum: {{beleg.datum}}<br/>Issuer: {{beleg.bearbeiter}}'),
         prop('sender_text', 'Rücksendeangabe', 'text', '{{firma.name}} · {{firma.adresse}}'),
         prop('show_logo', 'Firmenlogo anzeigen', 'bool', True)],
        defaults={'props': {'sortwareImageId': 'firma.logo', 'file': ''}},
        summary='Automatische Kopfzeile'),
    element(
        "din_address", "DIN-5008-Anschriftfeld", "deko", "i_text",
        "Brief-Fensteranschrift mit festen DIN-5008-Maßen (85 × 45 mm). "
        "Form B: ab 45 mm Blattoberkante, Form A: ab 27 mm; "
        "Empfängerzone ab 62,7 bzw. 44,7 mm. "
        "Nur auf der ERSTEN Seite verwenden; keine Skalierung.",
        [
            prop("form", "Briefbogen", "select", "B", group="DIN 5008",
                 options=[{"value":"B","label":"Form B (45 mm)"},
                          {"value":"A","label":"Form A (27 mm)"}]),
            prop("sender", "Rücksendeangabe", "text", "{{firma.name}} · {{firma.adresse}}",
                 "Absenderzeile, bleibt oberhalb der Empfängerzone."),
            prop("recipient_name", "Empfängername", "text", "{{kunde.name}}"),
            prop("recipient_address", "Empfängeradresse", "textarea", "{{kunde.adresse}}",
                 "Straße, PLZ und Ort. Trennung durch Zeilenumbruch oder Komma."),
            prop("showGuide", "Fensterkontur zur Kontrolle", "bool", False,
                 "Nur zur Kontrolle aktivieren; würde sonst mitgedruckt."),
        ],
        defaults={"props": {"form":"B", "sender":"{{firma.name}} · {{firma.adresse}}",
                            "recipient_name":"{{kunde.name}}",
                            "recipient_address":"{{kunde.adresse}}", "showGuide":False}},
        summary="DIN-Fensteranschrift 85 × 45 mm",
    ),
    element(
        "text", "Text", "deko", "i_text",
        "Beliebiger Text an absoluter Position (Kopf-/Fußzeile, Stempel, "
        "Laufnummer). Platzhalter: {page}, {pages}, {title}, {date}, {time}.",
        [
            prop("text", "Text", "text", "Kopfzeile", "Text mit Platzhaltern wie {title} oder {page}."),
            prop("x", "Position X", "length", "15mm",
                 "Abstand von links. Bei Ausrichtung „rechts“ von rechts, "
                 "bei „mitte“ von der Mitte.", group="Position"),
            prop("y", "Position Y", "length", "{page_h} - 12mm",
                 "Höhe von unten. Erlaubt auch Rechnungen wie {page_h} - 12mm.", group="Position"),
            prop("align", "Ausrichtung", "select", "left",
                 "links = von x nach rechts, rechts = von x nach links, mitte = zentriert auf x.",
                 group="Position", options=ALIGN_STRICT_OPTIONS),
            prop("font", "Schrift", "font", "Helvetica", group="Darstellung"),
            prop("size", "Größe", "number", 9, group="Darstellung", min=1, max=200, step=0.5),
            prop("color", "Farbe", "color", "#8a8a8a", group="Darstellung"),
            prop("rotation", "Drehung (Grad)", "number", 0, "0 = waagerecht.",
                 group="Darstellung", min=-360, max=360, step=1),
        ],
        defaults={"props": {"text": "Kopfzeile", "y": "{page_h} - 12mm"}},
        summary="Text auf der Seite",
    ),
    element(
        "line", "Linie", "deko", "i_line",
        "Trennlinie oder Rahmenlinie mit Start- und Endpunkt.",
        [
            prop("x1", "Von X", "length", "15mm", group="Position"),
            prop("y1", "Von Y", "length", "{page_h} - 14mm", group="Position"),
            prop("x2", "Bis X", "length", "{page_w} - 15mm", group="Position"),
            prop("y2", "Bis Y", "length", "{page_h} - 14mm", group="Position"),
            prop("color", "Farbe", "color", "#3c3c3c", group="Darstellung"),
            prop("thickness", "Stärke", "number", 0.5, group="Darstellung", min=0, max=50, step=0.1),
            prop("dash", "Strichmuster", "text", "",
                 "z. B. „2 2“ für gestrichelt, leer = durchgezogen.", group="Darstellung"),
        ],
        defaults={"props": {}},
        summary="Linie",
    ),
    element(
        "rect", "Rechteck", "deko", "i_rect",
        "Flächiges Rechteck – Rahmen, Farbfläche, Markierung.",
        [
            prop("x", "X", "length", "15mm", group="Position"),
            prop("y", "Y", "length", "{page_h} - 40mm", group="Position"),
            prop("width", "Breite", "length", "40mm", group="Position"),
            prop("height", "Höhe", "length", "20mm", group="Position"),
            prop("fill", "Füllung", "color", "", "Leer = transparent.", group="Darstellung"),
            prop("stroke", "Rahmen", "color", "#3c3c3c", "Leer = kein Rahmen.", group="Darstellung"),
            prop("thickness", "Rahmenstärke", "number", 0.5, group="Darstellung", min=0, max=50, step=0.1),
            prop("radius", "Eckenradius", "number", 0, group="Darstellung", min=0, max=100, step=1),
        ],
        summary="Rechteck",
    ),
    element(
        "image", "Bild", "deko", "i_image",
        "Bild (Datei, URL oder base64) an absoluter Position, z. B. Logo.",
        [
            prop("file", "Bildquelle", "file", "",
                 "Dateipfad, http(s)-URL oder data:image/…;base64,.",),
            prop("x", "X", "length", "15mm", group="Position"),
            prop("y", "Y", "length", "{page_h} - 20mm", group="Position"),
            prop("width", "Breite", "length", "30mm", group="Position"),
            prop("height", "Höhe", "length", "", "Leer = Proportion erhalten.", group="Position"),
        ],
        summary="Bild/Logo",
    ),
    element(
        "page_number", "Seitennummer", "deko", "i_pagenum",
        "Seitenzahl an absoluter Position, z. B. „Seite 3 von 12“.",
        [
            prop("text", "Text", "text", "Seite {page} von {pages}",
                 "Platzhalter {page} = aktuelle Seite, {pages} = Gesamtseiten."),
            prop("x", "Position X", "length", "15mm", group="Position"),
            prop("y", "Position Y", "length", "10mm", group="Position"),
            prop("align", "Ausrichtung", "select", "left", group="Position",
                 options=ALIGN_STRICT_OPTIONS),
            prop("font", "Schrift", "font", "Helvetica", group="Darstellung"),
            prop("size", "Größe", "number", 9, group="Darstellung", min=1, max=200, step=0.5),
            prop("color", "Farbe", "color", "#8a8a8a", group="Darstellung"),
        ],
        summary="Seite X von Y",
    ),
    element(
        "code", "Canvas-Code", "deko", "i_code",
        "Freies Python auf dem Canvas – volle ReportLab-Zeichen-API für "
        "diese Seite (z. B. Stempel, Wasserzeichen, Balken). "
        "Variablen: canvas, doc, page, pages, width, height, mm, cm, colors.",
        [
            prop("python", "Python-Code", "code",
                 'canvas.saveState()\ncanvas.setFont("Helvetica-Bold", 48)\n'
                 'canvas.setFillColorRGB(0.9, 0.9, 0.9)\ncanvas.drawCentredString(width / 2, height / 2, "ENTWURF")\ncanvas.restoreState()',
                 "Wird für jede Seite once ausgeführt.", rows=10),
        ],
        summary="Eigenes Canvas-Python",
    ),
]

# ------------------------------------------------------------- Elemente

_STORY_ELEMENTS = [
    # ---------------------------------------------------------------- Text
    element(
        "paragraph", "Absatz", "text", "i_paragraph",
        "Fließtext mit dem kompletten ReportLab-Auszeichnungsmarkup: "
        "<b>fett</b>, <i>kursiv</i>, <u>unterstrichen</u>, "
        "<font color='#217346'>Farbe</font>, <font size='16'>Größe</font>, "
        "<super>hoch</super>/<sub>tief</sub>, <br/>, "
        "<link href='https://…'>Link</link>, interne Ziele über <a name='…'/>.",
        [
            prop("text", "Text", "textarea", "Neuer Absatz",
                 "ReportLab-Markup erlaubt; Platzhalter {title}, {date} funktionieren.", rows=5),
            prop("style", "Stil", "style", "Normal", "Absatz-Stil aus dem Stil-Reiter."),
            prop("align", "Ausrichtung", "select", "", "Überschreibt die Ausrichtung des Stils.",
                 group="Darstellung", options=ALIGN_OPTIONS),
            prop("bulletText", "Aufzählungszeichen", "text",
                 "", "Erzeugt eine Aufzählungszeile, z. B. „•“ oder „a)“.", group="Darstellung"),
            prop("linkURL", "Verweisziel", "text",
                 "", "Wenn gesetzt, ist der ganze Absatz ein Link "
                     "(https://… oder #anker).", group="Verknüpfung"),
            prop("keepWithNext", "Mit nächstem halten", "bool", False,
                 "Absatz nicht von der Überschrift darunter trennen.", group="Layout"),
            prop("outlineLevel", "Gliederungsebene", "select", -1,
                 "Ab 0: erzeugt Lesezeichen/Outline und – bei aktivem "
                 "Inhaltsverzeichnis – einen TOC-Eintrag.", group="Gliederung",
                 options=[{"value": -1, "label": "keine"},
                          {"value": 0, "label": "Ebene 1"}, {"value": 1, "label": "Ebene 2"},
                          {"value": 2, "label": "Ebene 3"}, {"value": 3, "label": "Ebene 4"},
                          {"value": 4, "label": "Ebene 5"}]),
            prop("bookmarkName", "Lesezeichen-Name", "text", "",
                 "Eigener Anker für interne Links (#name).", group="Gliederung"),
        ],
        summary="Fließtext",
    ),
    element(
        "heading", "Überschrift", "text", "i_heading",
        "Überschrift aus dem Stil-Set Heading1…Heading6. Erzeugt automatisch "
        "ein Lesezeichen in der PDF-Gliederung und, wenn das "
        "Inhaltsverzeichnis aktiv ist, einen Eintrag darin.",
        [
            prop("text", "Text", "text", "Neue Überschrift", rows=2),
            prop("level", "Ebene", "select", 0, "Bestimmt Stil Heading1…Heading6 und Outline-Tiefe.",
                 options=[{"value": i, "label": f"Ebene {i+1} – Heading{i+1}"} for i in range(6)]),
            prop("style", "Stil", "style", "", "Leer = passender Heading-Stil zur Ebene."),
            prop("toc", "Ins Inhaltsverzeichnis", "bool", True, group="Gliederung"),
            prop("keepWithNext", "Mit nächstem halten", "bool", True, group="Layout"),
        ],
        defaults={"props": {"text": "Neue Überschrift"}},
        summary="Titel/Überschrift",
    ),
    element(
        "spacer", "Abstand", "text", "i_spacer",
        "Leerraum zwischen zwei Elementen (entspricht reportlab.platypus.Spacer).",
        [
            prop("height", "Höhe", "length", "6mm", "Auch negative Werte erlaubt.", group="Layout"),
        ],
        summary="Leerraum",
    ),
    element(
        "hr", "Trennlinie", "text", "i_hr",
        "Waagerechte Linie über die Satzbreite (reportlab HRFlowable).",
        [
            prop("width", "Breite", "text", "100%", "„100%“, „80%“ oder Länge wie „120mm“.", group="Layout"),
            prop("thickness", "Stärke", "number", 1, group="Darstellung", min=0, max=50, step=0.1),
            prop("color", "Farbe", "color", "#3c3c3c", group="Darstellung"),
            prop("dash", "Strichmuster", "text", "", "z. B. „2 2“ für gestrichelt.", group="Darstellung"),
            prop("lineCap", "Linienenden", "select", "round", group="Darstellung",
                 options=[{"value": "butt", "label": "stumpf"}, {"value": "round", "label": "rund"},
                          {"value": "square", "label": "quadratisch"}]),
            prop("hAlign", "Ausrichtung", "select", "left", group="Layout",
                 options=[{"value": "left", "label": "links"}, {"value": "center", "label": "Mitte"},
                          {"value": "right", "label": "rechts"}]),
            prop("spaceBefore", "Abstand darüber", "length", "2mm", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "3mm", group="Layout"),
        ],
        summary="Linie über die Breite",
    ),
    element(
        "list", "Aufzählung", "text", "i_list",
        "Liste mit Ziffern, Buchstaben oder Punkten (reportlab ListFlowable). "
        "Jeder Punkt darf ReportLab-Markup enthalten.",
        [
            prop("items", "Punkte", "items", ["Erster Punkt", "Zweiter Punkt"],
                 "Eintrag pro Zeile; Markup wie <b>fett</b> erlaubt.", rows=6),
            prop("bulletType", "Zählart", "select", "disc",
                 options=[{"value": "1", "label": "1, 2, 3"}, {"value": "a", "label": "a, b, c"},
                          {"value": "A", "label": "A, B, C"}, {"value": "i", "label": "i, ii, iii"},
                          {"value": "I", "label": "I, II, III"}, {"value": "disc", "label": "Punkt ●"},
                          {"value": "circle", "label": "Kreis ○"}, {"value": "square", "label": "Quadrat ■"}]),
            prop("start", "Startwert", "text", "1", "Erster Zähler, z. B. „3“ oder „a“.", group="Darstellung"),
            prop("bulletFormat", "Format", "text", "%s.", "„%s.“ wird durch die Nummer ersetzt.", group="Darstellung"),
            prop("style", "Stil", "style", "Normal", group="Darstellung"),
            prop("leftIndent", "Einzug", "length", "6mm", group="Layout"),
            prop("bulletFontName", "Zähl-Schrift", "font", "Helvetica", group="Darstellung"),
            prop("bulletFontSize", "Zählgröße", "number", 10, group="Darstellung", min=1, max=100, step=0.5),
            prop("spaceBefore", "Abstand darüber", "length", "2mm", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "3mm", group="Layout"),
        ],
        defaults={"props": {"items": ["Erster Punkt", "Zweiter Punkt"]}},
        summary="Nummerierte/gebullettete Liste",
    ),
    element(
        "preformatted", "Vorformatiert", "text", "i_code",
        "Text mit unveränderten Zeilenumbrüchen (reportlab XPreformatted) – "
        "für Code, Log-Auszüge, ASCII-Tabellen.",
        [
            prop("text", "Text", "textarea", "zeile 1\nzeile 2", rows=6),
            prop("style", "Stil", "style", "Normal", group="Darstellung"),
            prop("dedent", "Einrückung kürzen", "bool", True,
                 "Führende Einrückung aller Zeilen gleichmäßig entfernen.", group="Darstellung"),
            prop("spaceBefore", "Abstand darüber", "length", "0", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "3mm", group="Layout"),
        ],
        summary="Quelltext/Code",
    ),
    element(
        "toc", "Inhaltsverzeichnis", "text", "i_toc",
        "Inhaltsverzeichnis (reportlab TableOfContents) aus allen Elementen "
        "mit Gliederungsebene. Wird per Mehrfachdurchlauf automatisch "
        "auf die richtige Seitenzahl gesetzt.",
        [
            prop("title", "Titel", "text", "Inhalt", group="Inhalt"),
            prop("titleStyle", "Titel-Stil", "style", "Heading1", group="Darstellung"),
            prop("levelStyles", "Ebenen-Stile", "json", ["Normal", "Normal", "Normal"],
                 "Ein Stilname je Ebene (1., 1.1, 1.1.1 …).", group="Darstellung", rows=3),
            prop("levelStylesIndent", "Einzug je Ebene", "length", "6mm", group="Darstellung"),
            prop("dots", "Seitenzahl-Punkte ab", "number", 0,
                 "0 = Punkte für alle Ebenen, 99 = keine Punkte.", group="Darstellung"),
            prop("spaceBefore", "Abstand darüber", "length", "4mm", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "4mm", group="Layout"),
        ],
        summary="Inhaltsverzeichnis",
    ),
    element(
        "page_number", "Seitenzahl (im Fluss)", "text", "i_pagenum",
        "Dynamische Seitenzahl als eigenes Element im Textfluss – z. B. "
        "„Seite {page} von {pages}“ im Fuß über den Satzspiegel.",
        [
            prop("text", "Text", "text", "Seite {page} von {pages}",
                 "{page} = aktuelle Seite, {pages} = Gesamtseitenzahl."),
            prop("style", "Stil", "style", "Normal", group="Darstellung"),
            prop("align", "Ausrichtung", "select", "center", group="Darstellung",
                 options=ALIGN_STRICT_OPTIONS),
        ],
        summary="Seite X von Y",
    ),
    element(
        "signature_block", "Unterschriftsblock", "text", "i_hr",
        "Leere Linien für handschriftliche Unterschriften. Es wird keine digitale Signatur erzeugt.",
        [
            prop("title", "Überschrift", "text", "Unterschriften"),
            prop("fieldCount", "Anzahl Felder", "number", 2, min=1, max=4, step=1),
            prop("label1", "Feld 1", "text", "Auftraggeber"),
            prop("label2", "Feld 2", "text", "Auftragnehmer"),
            prop("label3", "Feld 3", "text", "Weitere Unterschrift"),
            prop("label4", "Feld 4", "text", "Weitere Unterschrift"),
            prop("showDate", "Ort / Datum unter den Feldern anzeigen", "bool", False),
            prop("dateLabel", "Text für Ort / Datum", "text", "Ort, Datum"),
            prop("style", "Stil der Überschrift", "style", "Heading2", group="Darstellung"),
            prop("cellStyle", "Stil der Feldbeschriftung", "style", "Normal", group="Darstellung"),
            prop("layout", "Anordnung", "select", "columns", group="Layout",
                 options=[{"value": "columns", "label": "Nebeneinander"},
                          {"value": "rows", "label": "Untereinander"}]),
            prop("fieldHeight", "Platz über der Linie (pt)", "number", 32, group="Layout", min=15, max=85),
            prop("gap", "Abstand zwischen Feldern (pt)", "number", 24, group="Layout", min=0, max=36),
        ],
        summary="Handschriftliche Unterschriftsfelder",
    ),
    # ------------------------------------------------------------- Layout-Zeilen
    element(
        "columns_row", "Nebeneinander", "text", "i_table",
        "Echte nebeneinanderliegende Layoutspalten mit Drag-and-drop je Spalte. "
        "Absätze, Bilder und Diagramme bleiben eigenständige ReportLab-Bausteine.",
        [
            prop("leftPercent", "Linke Breite (%)", "number", 50, group="Layout", min=15, max=85),
            prop("gutter", "Abstand", "length", "5mm", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "3mm", group="Layout"),
        ], children="block", summary="Zwei unabhängige Spalten",
    ),
    # ------------------------------------------------------------- Tabellen
    element(
        "table", "Tabelle", "tabellen", "i_table",
        "Tabelle mit beliebigen Zellen (reportlab Table). Zellen dürfen "
        "ReportLab-Markup enthalten; Spaltenbreiten, Raster, Kopfzeile und "
        "jeder einzelne TableStyle-Befehl sind einstellbar.",
        [
            prop("data", "Daten", "tabledata",
                 [["Position", "Menge", "Preis"],
                  ["Beratung", "10", "1.200,00"],
                  ["Summe", "", "1.200,00"]],
                 "Zeilen und Spalten; Kopfzeile = erste Zeile.", rows=6, group="Inhalt"),
            prop("cellStyle", "Zellen-Stil", "style", "Normal", "Stil für Textzellen.", group="Darstellung"),
            prop("colWidths", "Spaltenbreiten", "lengthlist", "",
                 "Leer = gleichmäßig. Beispiel: 80mm; 30mm; 40mm", group="Layout"),
            prop("rowHeights", "Zeilenhöhen", "lengthlist", "",
                 "Leer = automatisch.", group="Layout"),
            prop("headerRow", "Kopfzeile betonen", "bool", True,
                 "Erste Zeile farbig und fett.", group="Darstellung"),
            prop("headerColor", "Kopf-Farbe", "color", "#217346", group="Darstellung"),
            prop("headerTextColor", "Kopf-Textfarbe", "color", "#ffffff", group="Darstellung"),
            prop("borders", "Raster", "select", "all",
                 options=[{"value": "all", "label": "alle Linien"},
                          {"value": "horizontal", "label": "nur waagerecht"},
                          {"value": "vertical", "label": "nur senkrecht"},
                          {"value": "outer", "label": "nur Rahmen"},
                          {"value": "none", "label": "kein Raster"}],
                 group="Darstellung"),
            prop("borderColor", "Rasterfarbe", "color", "#c9c9c9", group="Darstellung"),
            prop("borderWidth", "Rasterstärke", "number", 0.5, group="Darstellung", min=0, max=10, step=0.1),
            prop("altRow", "Zebra-Zeilen", "bool", False, group="Darstellung"),
            prop("altColor", "Zebra-Farbe", "color", "#f2f2f2", group="Darstellung"),
            prop("repeatRows", "Kopfzeile wiederholen", "number", 0,
                 "Anzahl der Zeilen, die auf jeder Folgeseite wiederholt werden.", group="Layout",
                 min=0, max=10, step=1),
            prop("hAlign", "Ausrichtung", "select", "left", group="Layout",
                 options=[{"value": "left", "label": "links"}, {"value": "center", "label": "Mitte"},
                          {"value": "right", "label": "rechts"}]),
            prop("splitInRow", "In Zeile umbrechen", "bool", False,
                 "Lange Zellen dürfen mitten in der Zeile umbrechen.", group="Layout"),
            prop("spaceBefore", "Abstand darüber", "length", "2mm", group="Layout"),
            prop("spaceAfter", "Abstand darunter", "length", "4mm", group="Layout"),
            prop("commands", "Zusätzliche Stilbefehle", "commands", [],
                 "Volle Kontrolle über reportlab.platypus.TableStyle – "
                 "Bereich [zeile, spalte] bis [zeile, spalte] plus Werte.",
                 group="Expert:innen", rows=4),
        ],
        summary="Datentabelle",
    ),
    # --------------------------------------------------------- Medien/Grafik
    element(
        "image", "Bild", "medien", "i_image",
        "Bild im Fluss (reportlab Image): Dateipfad, http(s)-URL oder "
        "data:image/…;base64,.",
        [
            prop("file", "Bildquelle", "file", "",
                 "Datei, URL oder base64-Daten.", group="Inhalt"),
            prop("width", "Breite", "length", "80mm", group="Layout"),
            prop("height", "Höhe", "length", "", "Leer = Proportion der Quelle.", group="Layout"),
            prop("preserveAspectRatio", "Proportionen erhalten", "bool", True,
                 "Angepasste Breite/Höhe skaliert ohne Verzerrung.", group="Layout"),
            prop("hAlign", "Ausrichtung", "select", "center", group="Layout",
                 options=[{"value": "left", "label": "links"}, {"value": "center", "label": "Mitte"},
                          {"value": "right", "label": "rechts"}]),
            prop("mask", "Transparenz", "select", "auto", group="Darstellung",
                 options=[{"value": "auto", "label": "automatisch"},
                          {"value": "alpha", "label": "Alpha-Kanal"},
                          {"value": "None", "label": "keine"}]),
            prop("useDPI", "DPI verwenden", "bool", False,
                 "Größe aus DPI-Metadaten der Bilddatei ableiten.", group="Layout"),
        ],
        summary="Bild im Textfluss",
    ),
    element(
        "drawing", "Zeichnung", "medien", "i_shapes",
        "Vektorzeichnung aus Grundformen (reportlab.graphics.shapes) – "
        "Rechtecke, Linien, Kreise, Polygone und Beschriftungen in Punktkoordinaten.",
        [
            prop("width", "Breite", "number", 400, "Punkte (1/72 Zoll).", group="Layout", min=1, max=4000, step=1),
            prop("height", "Höhe", "number", 200, group="Layout", min=1, max=4000, step=1),
            prop("shapes", "Formen", "shapes",
                 [{"type": "rect", "x": 0, "y": 0, "width": 400, "height": 200,
                   "fill": "#f2f2f2", "stroke": "#3c3c3c"},
                  {"type": "line", "x1": 10, "y1": 100, "x2": 390, "y2": 100, "stroke": "#217346"},
                  {"type": "string", "x": 12, "y": 180, "text": "Beschriftung",
                   "font": "Helvetica-Bold", "size": 12, "fill": "#1e1e1e"}],
                 "Liste von Formen: rect, line, circle, polyline, polygon, string.",
                 group="Inhalt", rows=8),
        ],
        summary="Vektorgrafik",
    ),
    # ------------------------------------------------------------ Diagramme
    element(
        "chart_line", "Liniendiagramm", "diagramme", "i_chart_line",
        "Liniendiagramm (reportlab.graphics.charts.linecharts) mit mehreren "
        "Reihen, Kategorien, Legende und Punkten.",
        [
            prop("data", "Daten", "json", [[12, 14, 11, 16], [8, 9, 13, 12]],
                 "Liste von Reihen: [[reihe1], [reihe2]].", rows=4),
            prop("categories", "Kategorien", "json", ["Q1", "Q2", "Q3", "Q4"],
                 "Achsenbeschriftung.", rows=3),
            prop("colors", "Reihenfarben", "json", ["#217346", "#6fbf92"],
                 "Farben je Reihe; leer = ReportLab-Standard.", rows=2, group="Darstellung"),
            prop("title", "Titel", "text", "", group="Darstellung"),
            prop("width", "Breite", "number", 400, group="Layout", min=50, max=2000, step=1),
            prop("height", "Höhe", "number", 200, group="Layout", min=50, max=2000, step=1),
            prop("strokeWidth", "Linienstärke", "number", 1.5, group="Darstellung", min=0, max=20, step=0.5),
            prop("showDots", "Punkte zeigen", "bool", True, group="Darstellung"),
            prop("valueMin", "Minwert Y-Achse", "number", "", "Leer = automatisch.", group="Achsen"),
            prop("valueMax", "Maxwert Y-Achse", "number", "", "Leer = automatisch.", group="Achsen"),
            prop("legend", "Legende", "bool", True, group="Darstellung"),
            prop("grid", "Gitterlinien", "select", "both", group="Achsen",
                 options=[{"value": "both", "label": "beide"},
                          {"value": "horizontal", "label": "waagerecht"},
                          {"value": "vertical", "label": "senkrecht"},
                          {"value": "none", "label": "keine"}]),
        ],
        summary="Linien",
    ),
    element(
        "chart_bar", "Balkendiagramm", "diagramme", "i_chart_bar",
        "Balken-/Säulendiagramm (reportlab.graphics.charts.barcharts) – "
        "gruppiert oder gestapelt, waagerecht oder senkrecht.",
        [
            prop("data", "Daten", "json", [[12, 14, 11, 16], [8, 9, 13, 12]],
                 "Liste von Reihen.", rows=4),
            prop("categories", "Kategorien", "json", ["Q1", "Q2", "Q3", "Q4"], rows=3),
            prop("colors", "Reihenfarben", "json", ["#217346", "#6fbf92"], rows=2, group="Darstellung"),
            prop("stacked", "Gestapelt", "bool", False, group="Darstellung"),
            prop("horizontal", "Waagerecht", "bool", False, "Balken statt Säulen.", group="Darstellung"),
            prop("title", "Titel", "text", "", group="Darstellung"),
            prop("width", "Breite", "number", 400, group="Layout", min=50, max=2000, step=1),
            prop("height", "Höhe", "number", 200, group="Layout", min=50, max=2000, step=1),
            prop("barSpacing", "Abstand", "number", 8, group="Darstellung", min=0, max=60, step=1),
            prop("groupSpacing", "Gruppenabstand", "number", 16, group="Darstellung", min=0, max=60, step=1),
            prop("valueMin", "Minwert", "number", "", group="Achsen"),
            prop("valueMax", "Maxwert", "number", "", group="Achsen"),
            prop("showValueAxis", "Wertachse zeigen", "bool", True, group="Achsen"),
            prop("legend", "Legende", "bool", True, group="Darstellung"),
        ],
        summary="Balken/Säulen",
    ),
    element(
        "chart_pie", "Kreisdiagramm", "diagramme", "i_chart_pie",
        "Kreis-/Donut-Diagramm (reportlab.graphics.charts.piecharts) mit "
        "Beschriftungen, Legende und Anteilsangaben.",
        [
            prop("data", "Werte", "json", [42, 33, 25], "Liste der Anteile.", rows=3),
            prop("labels", "Beschriftungen", "json", ["A", "B", "C"], rows=3),
            prop("colors", "Farben", "json", ["#217346", "#6fbf92", "#d9a441"],
                 "Farbe je Segment.", rows=2, group="Darstellung"),
            prop("width", "Breite", "number", 300, group="Layout", min=50, max=2000, step=1),
            prop("height", "Höhe", "number", 180, group="Layout", min=50, max=2000, step=1),
            prop("startAngle", "Startwinkel", "number", 90, "Grad, 90 = oben beginnend.",
                 group="Darstellung", min=0, max=360, step=1),
            prop("direction", "Richtung", "select", "clockwise", group="Darstellung",
                 options=[{"value": "clockwise", "label": "im Uhrzeigersinn"},
                          {"value": "anticlockwise", "label": "gegen den Uhrzeigersinn"}]),
            prop("labelsInner", "Werte in Segmenten", "bool", False, group="Darstellung"),
            prop("labelsEnabled", "Beschriftungen zeigen", "bool", True, group="Darstellung"),
            prop("legend", "Legende", "bool", True, group="Darstellung"),
            prop("title", "Titel", "text", "", group="Darstellung"),
        ],
        summary="Kreis/Donut",
    ),
    # ----------------------------------------------------------- Seitenlogik
    element(
        "page_break", "Neue Seite", "seiten", "i_pagebreak",
        "Harter Seitenumbruch (reportlab PageBreak) – ab hier beginnt eine "
        "neue Seite. Im Designer wird daraus ein eigenes Blatt.",
        [], summary="Neue Seite",
    ),
    element(
        "cond_page_break", "Seitenumbruch bei Bedarf", "seiten", "i_pagebreak",
        "Nur umblättern, wenn weniger als die angegebene Höhe übrig ist "
        "(reportlab CondPageBreak) – hält Überschrift mit Text zusammen.",
        [
            prop("height", "Benötigte Höhe", "length", "40mm", group="Layout"),
        ],
        summary="Bruch wenn zu wenig Platz",
    ),
    element(
        "next_page_template", "Seitenvorlage wechseln", "seiten", "i_template",
        "Wechselt die Seitenvorlage für die folgenden Seiten "
        "(reportlab NextPageTemplate) – sinnvoll bei eigenem Satzspiegel.",
        [
            prop("name", "Vorlagenname", "text", "main",
                 "Muss zu einer vorhandenen Vorlage passen (Standard: main)."),
        ],
        summary="Vorlage wechseln",
    ),
    element(
        "frame_break", "Spaltenumbruch", "seiten", "i_framebreak",
        "Wechselt in die nächste Spalte/den nächsten Rahmen der Vorlage "
        "(reportlab FrameBreak).",
        [], summary="Nächste Spalte",
    ),
    # ------------------------------------------------------------- Erweitert
    element(
        "keep_together", "Zusammenhalten", "erweitert", "i_keep",
        "Kind-Elemente werden wenn möglich auf einer Seite gehalten "
        "(reportlab KeepTogether) – Karte, Bildunterschrift, kleine Tabelle.",
        [
            prop("spaceAfter", "Abstand darunter", "length", "3mm", group="Layout"),
        ],
        children="block",
        defaults={"props": {}},
        summary="Block zusammenhalten",
    ),
    element(
        "python", "Python-Flowable", "erweitert", "i_python",
        "Freies Python mit vollem ReportLab-Zugriff. Im Modus „Flowable“ "
        "liefert der Ausdruck ein Flowable (z. B. MyWidget()); im Modus "
        "„Anweisungen“ hast du die Liste story zur Verfügung und kannst "
        "alles tun, was reportlab kann.",
        [
            prop("mode", "Modus", "select", "flowable",
                 options=[{"value": "flowable", "label": "Ausdruck → Flowable"},
                          {"value": "statements", "label": "Anweisungen → story"}]),
            prop("code", "Python-Code", "code",
                 "from reportlab.platypus import HRFlowable\nHRFlowable(width='60%', thickness=2, color=colors.HexColor('#217346'))",
                 "Ergebnis des Ausdrucks muss ein Flowable sein (oder eine "
                 "Liste davon).", rows=8),
            prop("description", "Beschreibung", "text", "", "Für die Dokumentation.", group="Doku"),
        ],
        summary="Eigener ReportLab-Code",
    ),
    element(
        "raw_flowable", "Eigenes Flowable (importiert)", "erweitert", "i_python",
        "Instanz einer beliebigen reportlab-Flowable-Klasse aus importierbarem "
        "Code, z. B. „reportlab.platypus.flowables.FlowCutter“ – ohne selbst "
        "den flowable-Lieferschein zu schreiben.",
        [
            prop("import", "Import", "text", "from reportlab.platypus import KeepTogether",
                 "Import-Anweisung für die benutzte Klasse."),
            prop("expression", "Konstruktoraufruf", "code",
                 "MyFlowable()", "Muss ein Flowable liefern.", rows=5),
            prop("description", "Beschreibung", "text", "", group="Doku"),
        ],
        summary="Fremdes Flowable",
    ),
]

DECORATION_ELEMENTS.append(element(
    "word_band", "Word-Kopf-/Fußzeile", "erweitert", "i_text",
    "Formatierte Kopf- oder Fußzeile aus der Word-Vorlage.",
    [prop("x", "Links", "length", "20mm"), prop("y", "Oberkante", "length", "15mm"),
     prop("width", "Breite", "length", "170mm")], summary="Word-Kopf-/Fußzeile"))
ELEMENT_TYPES = {e["type"] for e in _STORY_ELEMENTS}
DECORATION_TYPES = {e["type"] for e in DECORATION_ELEMENTS}
ELEMENT_BY_TYPE = {e["type"]: e for e in _STORY_ELEMENTS}
DECORATION_BY_TYPE = {e["type"]: e for e in DECORATION_ELEMENTS}

# --------------------------------------------------------------- Icons
# Einheitliches Linien-Icon-Set: 24×24, stroke-width 2, runde Enden
# (siehe FelxiSuite-Designrichtlinie, Abschnitt 11).

ICONS = {
    "i_paragraph": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "i_heading": '<path d="M4 6v12M12 6v12M4 12h8"/><path d="M16 10h5M16 14h5"/>',
    "i_spacer": '<path d="M4 7h16M4 17h16"/><path d="M12 7v10" stroke-dasharray="2 3"/>',
    "i_hr": '<path d="M3 12h18"/><path d="M5 7h14M5 17h14" opacity=".45"/>',
    "i_list": '<path d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.5" cy="6" r="1.4"/><circle cx="4.5" cy="12" r="1.4"/><circle cx="4.5" cy="18" r="1.4"/>',
    "i_code": '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13 5l-2 14"/>',
    "i_table": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10M15 10v10"/>',
    "i_image": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10" r="1.6"/><path d="M21 16l-5-5-6 8"/>',
    "i_shapes": '<rect x="3" y="4" width="9" height="7" rx="1"/><circle cx="16.5" cy="16" r="4.5"/>',
    "i_chart_line": '<path d="M4 4v16h16"/><path d="M7 15l4-5 3 3 5-7"/>',
    "i_chart_bar": '<path d="M4 4v16h16"/><rect x="7" y="12" width="3" height="6"/><rect x="12" y="8" width="3" height="10"/><rect x="17" y="10" width="3" height="8"/>',
    "i_chart_pie": '<circle cx="12" cy="12" r="8"/><path d="M12 4v8h8"/>',
    "i_toc": '<path d="M4 6h4M4 12h4M4 18h4"/><path d="M11 6h9M11 12h9M11 18h9"/>',
    "i_pagenum": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 15h8"/><path d="M8 18h5"/>',
    "i_pagebreak": '<rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/><path d="M3 12.5h18" stroke-dasharray="3 3"/>',
    "i_template": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/>',
    "i_framebreak": '<rect x="3" y="4" width="7" height="16" rx="1.5"/><rect x="14" y="4" width="7" height="16" rx="1.5"/><path d="M11.5 10l1.5 2-1.5 2"/>',
    "i_keep": '<path d="M7 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h2M17 4h2a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-2"/><rect x="9" y="8" width="6" height="8" rx="1"/>',
    "i_python": '<path d="M12 3c-3 0-4 1.2-4 3v2h4v1H7c-2 0-3 1.5-3 4s1 4 3 4h1v-2.5c0-1.6 1.3-3 3-3h4c1.5 0 3-1.2 3-3V6c0-1.8-1.6-3-5-3z"/><circle cx="10" cy="6" r=".8"/><path d="M12 21c3 0 4-1.2 4-3v-2h-4v-1h5c2 0 3-1.5 3-4s-1-4-3-4h-1v2.5c0 1.6-1.3 3-3 3H9c-1.5 0-3 1.2-3 3v3c0 1.8 1.6 3 5 3z"/><circle cx="14" cy="18" r=".8"/>',
    "i_rect": '<rect x="4" y="6" width="16" height="12" rx="2"/>',
    "i_text": '<path d="M5 6h14M12 6v13"/><path d="M9 19h6"/>',
    "i_line": '<path d="M4 18L20 6"/><circle cx="4" cy="18" r="1.6"/><circle cx="20" cy="6" r="1.6"/>',
}

# ------------------------------------------------------- Stil-Eigenschaften

STYLE_PROPS = [
    prop("parent", "Über-Stil", "text", "Normal",
         "Name eines vorhandenen Stils, aus dem geerbt wird."),
    prop("fontName", "Schrift", "font", "Helvetica", group="Darstellung"),
    prop("fontSize", "Größe", "number", 11, group="Darstellung", min=1, max=200, step=0.5),
    prop("leading", "Zeilenhöhe", "number", 14, "Abstand von Grundlinie zu Grundlinie.",
         group="Darstellung", min=1, max=300, step=0.5),
    prop("textColor", "Textfarbe", "color", "#1e1e1e", group="Darstellung"),
    prop("alignment", "Ausrichtung", "select", "left", group="Darstellung",
         options=[{"value": "left", "label": "linksbündig"},
                  {"value": "center", "label": "zentriert"},
                  {"value": "right", "label": "rechtsbündig"},
                  {"value": "justify", "label": "Blocksatz"}]),
    prop("spaceBefore", "Abstand darüber", "number", 0, "Punkte.", group="Abstände"),
    prop("spaceAfter", "Abstand darunter", "number", 6, "Punkte.", group="Abstände"),
    prop("leftIndent", "Einzug links", "number", 0, "Punkte.", group="Abstände"),
    prop("rightIndent", "Einzug rechts", "number", 0, "Punkte.", group="Abstände"),
    prop("firstLineIndent", "Einzug 1. Zeile", "number", 0, "Punkte.", group="Abstände"),
    prop("bulletFontName", "Aufzählungs-Schrift", "font", "Helvetica", group="Aufzählung"),
    prop("bulletFontSize", "Aufzählungsgröße", "number", 10, group="Aufzählung", min=1, max=100, step=0.5),
    prop("bulletIndent", "Aufzählungs-Einzug", "number", 18, group="Aufzählung", min=0, max=200, step=1),
    prop("wordWrap", "Zeilenumbruch", "select", "", group="Layout",
         options=[{"value": "", "label": "automatisch"},
                  {"value": "CJK", "label": "CJK (Zeichenweise)"},
                  {"value": "word", "label": "Wortweise"}]),
    prop("backColor", "Hintergrund", "color", "", "Leer = transparent.", group="Darstellung"),
    prop("borderColor", "Rahmenfarbe", "color", "", "Leer = kein Rahmen.", group="Rahmen"),
    prop("borderWidth", "Rahmenstärke", "number", 0, group="Rahmen", min=0, max=40, step=0.5),
    prop("borderPadding", "Rahmenabstand", "number", 0, group="Rahmen", min=0, max=40, step=1),
    prop("borderRadius", "Eckenradius", "number", 0, group="Rahmen", min=0, max=40, step=1),
    prop("underlineWidth", "Unterstrichstärke", "number", "",
         "Leer = Standardschriftstärke.", group="Darstellung"),
    prop("keepWithNext", "Mit nächstem halten", "bool", False, group="Layout"),
    prop("splitLongWords", "Lange Wörter trennen", "bool", True, group="Layout"),
    prop("allowWidows", "Witwen erlauben", "bool", True, group="Layout"),
    prop("allowOrphans", "Waisen erlauben", "bool", True, group="Layout"),
    prop("outline_level", "Gliederungsebene", "number", "",
         "0–5: erzeugt Lesezeichen/TOC-Eintrag für alle Absätze dieses Stils. "
         "Leer = keine.", group="Gliederung"),
    prop("extras", "Weitere Werte (JSON)", "json", {},
         "Beliebige weitere ParagraphStyle-Attribute, z. B. "
         '{"endDots": true, "autoLeading": "max"}.', group="Expert:innen", rows=3),
]

# ----------------------------------------------------- Standard-Dok-Styles

DEFAULT_STYLE_DEFS = {
    "body": {"parent": "Normal", "fontSize": 10, "leading": 14,
             "textColor": "#1e1e1e", "spaceAfter": 6},
    "h1": {"parent": "Heading1", "fontSize": 20, "leading": 24,
           "textColor": "#1e1e1e", "spaceBefore": 12, "spaceAfter": 8,
           "outline_level": 0},
    "h2": {"parent": "Heading2", "fontSize": 15, "leading": 19,
           "textColor": "#217346", "spaceBefore": 10, "spaceAfter": 6,
           "outline_level": 1},
    "note": {"parent": "Normal", "fontSize": 9, "leading": 12,
             "textColor": "#8a8a8a", "spaceAfter": 4},
    "caption": {"parent": "Normal", "fontSize": 9, "leading": 12,
                "alignment": "center", "textColor": "#8a8a8a", "spaceAfter": 8},
    "code": {"parent": "Courier", "fontSize": 9, "leading": 12,
             "backColor": "#f4f4f4", "borderPadding": 6, "spaceAfter": 8},
}


# --------------------------------------------------------------- Export


def registry(spec_styles: Optional[dict] = None) -> dict:
    """Gesamter Katalog für die Oberfläche und die KI-Dokumentation."""
    style_names = sorted(set(BUILTIN_STYLES) | set(spec_styles or {}))
    return {
        "groups": GROUPS,
        "elements": _STORY_ELEMENTS,
        "decorations": DECORATION_ELEMENTS,
        "style_props": STYLE_PROPS,
        "style_names": style_names,
        "fonts": STANDARD_FONTS,
        "icons": ICONS,
        "align_options": ALIGN_OPTIONS,
        "table_commands": TABLE_COMMANDS,
        "page_sizes": ["A4", "A5", "A3", "A6", "B4", "B5", "letter", "legal",
                       "tabloid", "ledger", "halfletter"],
        "placeholders": ["{page}", "{pages}", "{title}", "{author}", "{subject}",
                         "{date}", "{time}", "{page_w}", "{page_h}",
                         "{margin_left}", "{margin_right}", "{margin_top}",
                         "{margin_bottom}"],
        "default_styles": DEFAULT_STYLE_DEFS,
    }


BUILTIN_STYLES = [
    "Normal", "BodyText", "Italic", "Bold", "Title", "Subtitle",
    "Heading1", "Heading2", "Heading3", "Heading4", "Heading5", "Heading6",
    "Bullet", "Definition", "Code", "Quote", "TableHeader", "TableCell",
]
