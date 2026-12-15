"""Dokumentationserzeugung für ein konkretes Dokument.

Für jede Spezifikation entstehen zwei Artefakte:

1. **Markdown** (``docs_markdown``) – lesbar für Menschen *und* für
   KI-Coding-Bots: Aufbau, Stile, Elementbaum mit allen Eigenschaften,
   Platzhalter, Validierung, das generierte ReportLab-Skript und die
   JSON-Spezifikation zum Mitkopieren.
2. **JSON-Bundle** (``docs_bundle``) – dieselbe Information strukturiert,
   inklusive Referenz aller verfügbaren Elementtypen aus ``app.registry``.

Der Katalog aus ``app.registry`` ist die einzige Quelle für Labels,
Hilfetexte und Standardwerte – die Dokumentation erfindet dazu nichts
Eigenes, damit UI, Renderer und Doku immer dasselbe behaupten.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any, Optional

from .codegen import generate_code
from .registry import (BUILTIN_STYLES, DECORATION_BY_TYPE, ELEMENT_BY_TYPE,
                       GROUPS)
from .spec import DocumentSpec, Node, load_spec, page_size_points

BUNDLE_FORMAT = "reportlab-designer-docs/1.0"

# ------------------------------------------------------------------ Hilfen


def slugify(name: str) -> str:
    """Dateisicherer Name für Dokumentdateien."""
    out = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return out or "dokument"


def _fmt(value: Any) -> str:
    """Wert für Tabellen/Markdown lesbar darstellen."""
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, float):
        text = f"{value:.4f}".rstrip("0").rstrip(".")
        return text or "0"
    if isinstance(value, str):
        return value.replace("\n", " ⏎ ").strip() or "–"
    if isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= 90 else text[:87] + "…"
    return str(value)


def _code(value: Any) -> str:
    """Wert als Inline-Code."""
    text = str(_fmt(value)).replace("`", "'")
    return f"`{text}`"


def _cell(value: Any) -> str:
    """Wert in einer Markdown-Tabellenzelle (Pipe escapen)."""
    return _fmt(value).replace("|", "\\|")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _short_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _props_of(descriptor: dict) -> dict:
    """Prop-Deskriptoren nach Schlüssel indexieren."""
    return {p["key"]: p for p in descriptor.get("props", [])}


def _resolve_props(descriptor: dict, node: Node) -> list:
    """Alle Eigenschaften eines Knotens: Wert, Standard, Hilfe, Gruppe."""
    known = _props_of(descriptor)
    rows = []
    for key, value in node.props.items():
        meta = known.get(key, {})
        rows.append({
            "key": key,
            "label": meta.get("label", key),
            "group": meta.get("group", "Weitere"),
            "value": value,
            "default": meta.get("default"),
            "type": meta.get("type", "text"),
            "help": meta.get("help", ""),
            "known": key in known,
        })
    # Nicht gesetzte, aber mögliche Eigenschaften auflisten (nur Experten-Teil)
    for key, meta in known.items():
        if key in node.props:
            continue
        rows.append({
            "key": key,
            "label": meta.get("label", key),
            "group": meta.get("group", "Weitere"),
            "value": None,
            "default": meta.get("default"),
            "type": meta.get("type", "text"),
            "help": meta.get("help", ""),
            "known": True,
            "unset": True,
        })
    return rows


def _tree_json(nodes: list, context: str = "story") -> list:
    """Knotenbaum mit Label/Hilfe aus dem Katalog."""
    out = []
    for node in nodes:
        catalog = ELEMENT_BY_TYPE if context == "story" else DECORATION_BY_TYPE
        descriptor = catalog.get(node.type, {})
        out.append({
            "id": node.id,
            "type": node.type,
            "label": descriptor.get("label", node.type),
            "summary": descriptor.get("summary", ""),
            "doc": descriptor.get("doc", ""),
            "style": node.style,
            "children_allowed": descriptor.get("children", "none"),
            "props": _resolve_props(descriptor, node),
            "children": _tree_json(node.children, context),
        })
    return out


def _count_types(nodes: list, counter: Optional[dict] = None) -> dict:
    counter = counter if counter is not None else {}
    for node in nodes:
        counter[node.type] = counter.get(node.type, 0) + 1
        if node.children:
            _count_types(node.children, counter)
    return counter


def _walk(nodes: list, depth: int = 0):
    for node in nodes:
        yield depth, node
        yield from _walk(node.children, depth + 1)


def _outline(spec: DocumentSpec) -> list:
    """Gliederung aus Überschriften/Outline-Ebenen (für Bots relevant)."""
    items = []
    for node in spec.story:
        if node.type == "heading":
            level = int(node.props.get("level", 0) or 0)
            items.append({"level": level + 1,
                          "text": str(node.props.get("text", "")),
                          "type": "heading"})
        elif node.type == "paragraph":
            outline = node.props.get("outlineLevel")
            if isinstance(outline, int) and outline >= 0:
                items.append({"level": outline + 1,
                              "text": str(node.props.get("text", "")),
                              "type": "paragraph"})
    return items


# ------------------------------------------------------------- JSON-Bundle


def docs_bundle(spec: DocumentSpec, warnings: Optional[list] = None,
                include_code: bool = True, include_schema: bool = True) -> dict:
    """Strukturiertes Dokumentations-Bundle für die API und KI-Bots."""
    from .registry import (ALIGN_OPTIONS, DEFAULT_STYLE_DEFS, GROUPS,
                           STYLE_PROPS, TABLE_COMMANDS, registry)
    from .render import validate

    spec = load_spec(spec)
    warnings = list(warnings) if warnings is not None else validate(spec)
    width, height = page_size_points(spec.page.size, spec.page.orientation)

    style_rows = []
    for name, definition in sorted(spec.styles.items()):
        used = [node.id for _depth, node in _walk(spec.story)
                if node.style == name]
        style_rows.append({
            "name": name,
            "parent": definition.get("parent", "Normal"),
            "values": {k: v for k, v in definition.items() if v not in (None, "")},
            "used_by": used,
        })

    bundle = {
        "format": BUNDLE_FORMAT,
        "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        "document": {
            "name": spec.name,
            "version": spec.version,
            "meta": spec.meta.model_dump(exclude_none=True),
            "page": {
                "size": spec.page.size,
                "orientation": spec.page.orientation,
                "width_pt": width,
                "height_pt": height,
                "margins": spec.page.margins.model_dump(),
                "columns": spec.page.columns,
                "gutter": spec.page.gutter,
                "satzspiegel_pt": {
                    "width": width - spec.page.margins.length("left")
                             - spec.page.margins.length("right"),
                    "height": height - spec.page.margins.length("top")
                              - spec.page.margins.length("bottom"),
                },
            },
            "build": spec.build.model_dump(exclude_none=True),
            "fonts": [f.model_dump() for f in spec.fonts],
        },
        "summary": {
            "elements_total": sum(1 for _ in _walk(spec.story)),
            "by_type": _count_types(spec.story),
            "decorations_total": sum(len(g) for g in
                                     (spec.decorations.all, spec.decorations.first,
                                      spec.decorations.later)),
            "styles": sorted(spec.styles),
            "outline": _outline(spec),
        },
        "styles": style_rows,
        "story": _tree_json(spec.story),
        "decorations": {
            group: _tree_json(nodes, context="decoration")
            for group, nodes in spec.decorations.groups()
        },
        "warnings": warnings,
        "spec_json": json.loads(spec.model_dump_json()),
        "reference": registry(spec.styles),
        "reference_notes": {
            "placeholders": _placeholder_docs(),
            "table_commands": TABLE_COMMANDS,
            "style_props": STYLE_PROPS,
            "style_defaults": DEFAULT_STYLE_DEFS,
            "builtin_styles": BUILTIN_STYLES,
            "groups": GROUPS,
            "align_options": ALIGN_OPTIONS,
        },
    }
    if include_schema:
        from .spec import json_schema
        bundle["json_schema"] = json_schema()
    if include_code:
        bundle["code"] = generate_code(spec)
        bundle["code_file"] = f"{slugify(spec.name)}.py"
    return bundle


def _placeholder_docs() -> list:
    """Dokumentation der Platzhalter (Text *und* Koordinaten)."""
    return [
        {"key": "{page}", "where": "Dekorationen, Seitenzahl-Elemente",
         "doc": "Aktuelle Seitennummer (1-basiert)."},
        {"key": "{pages}", "where": "Dekorationen, Seitenzahl-Elemente",
         "doc": "Gesamtseitenzahl – erfordert den Zweidurchlauf (Standard)."},
        {"key": "{title}", "where": "Texte, Positionen",
         "doc": "Titel aus den PDF-Metadaten."},
        {"key": "{author}", "where": "Texte, Positionen", "doc": "Autor aus den Metadaten."},
        {"key": "{subject}", "where": "Texte, Positionen", "doc": "Betreff aus den Metadaten."},
        {"key": "{date}", "where": "Texte, Positionen", "doc": "Bau-Datum, TT.MM.JJJJ."},
        {"key": "{time}", "where": "Texte, Positionen", "doc": "Bau-Uhrzeit inkl. „Uhr“."},
        {"key": "{page_w}", "where": "Positionen",
         "doc": "Seitenbreite in Punkten – Basis für Rechnungen."},
        {"key": "{page_h}", "where": "Positionen",
         "doc": "Seitenhöhe in Punkten, z. B. „{page_h} - 12mm“."},
        {"key": "{margin_left}", "where": "Positionen", "doc": "Linker Rand in Punkten."},
        {"key": "{margin_right}", "where": "Positionen", "doc": "Rechter Rand in Punkten."},
        {"key": "{margin_top}", "where": "Positionen", "doc": "Oberer Rand in Punkten."},
        {"key": "{margin_bottom}", "where": "Positionen", "doc": "Unterer Rand in Punkten."},
    ]


# ---------------------------------------------------------------- Markdown


def _md_headings_table(nodes: list) -> list:
    """(Reserviert) Zeilen für eine Gliederungstabelle."""
    return [{"id": n.id, "text": n.props.get("text", "")}
            for n in spec_story_iter(nodes) if n.type == "heading"]


def spec_story_iter(nodes: list):
    """Reihenflacher Durchlauf über den Story-Baum."""
    for node in nodes:
        yield node
        yield from spec_story_iter(node.children)


def _md_props_table(rows: list) -> str:
    lines = ["| Eigenschaft | Wert | Standard | Hilfe |",
             "|---|---|---|---|"]
    for row in rows:
        if row.get("unset"):
            continue
        value = "*(nicht gesetzt)*" if row["value"] in (None, "") else _code(row["value"])
        default = _code(row["default"]) if row["default"] not in (None, "") else "–"
        help_ = _cell(row["help"]) or "–"
        label = f"**{row['label']}**<br>`{row['key']}`"
        if not row["known"]:
            label += " ⚠︎ unbekannt"
        lines.append(f"| {label} | {value} | {default} | {help_} |")
    return "\n".join(lines)


def _md_node(node: Node, descriptor: dict, index: str, context: str) -> str:
    out = []
    title = descriptor.get("label", node.type)
    out.append(f"#### {index} {title} `{node.type}`")
    out.append("")
    if descriptor.get("doc"):
        out.append(descriptor["doc"])
        out.append("")
    meta = [f"ID `{node.id}`"]
    if node.style:
        meta.append(f"Stil **{node.style}**")
    if descriptor.get("children") != "none":
        meta.append("kann Kind-Elemente enthalten")
    out.append(" · ".join(meta))
    out.append("")
    rows = _resolve_props(descriptor, node)
    set_rows = [r for r in rows if not r.get("unset")]
    if set_rows:
        out.append(_md_props_table(set_rows))
        out.append("")
    if node.children:
        out.append(f"Kind-Elemente ({len(node.children)}):")
        out.append("")
        for i, child in enumerate(node.children, 1):
            child_desc = (ELEMENT_BY_TYPE if context == "story"
                          else DECORATION_BY_TYPE).get(child.type, {})
            out.append(_md_node(child, child_desc, f"{index}.{i}", context))
    return "\n".join(out)


def _md_tree(nodes: list, context: str = "story") -> str:
    catalog = ELEMENT_BY_TYPE if context == "story" else DECORATION_BY_TYPE
    parts = []
    for i, node in enumerate(nodes, 1):
        parts.append(_md_node(node, catalog.get(node.type, {}), str(i), context))
    return "\n".join(parts)


def _md_styles(spec: DocumentSpec) -> str:
    if not spec.styles:
        return ("_Keine eigenen Stile definiert – es gelten die "
                "ReportLab-Standardstile (Normal, Heading1 …)._")
    lines = ["| Stil | Erbt von | Werte |",
             "|---|---|---|"]
    for name, definition in sorted(spec.styles.items()):
        values = ", ".join(f"{k}={_fmt(v)}" for k, v in definition.items()
                           if k != "parent" and v not in (None, ""))
        lines.append(f"| **{name}** | `{definition.get('parent', 'Normal')}` | "
                     f"{_cell(values) or '–'} |")
    return "\n".join(lines)


def _md_reference() -> str:
    """Alle Elementtypen aus dem Katalog – die Syntax-Referenz für Bots."""
    from .registry import DECORATION_ELEMENTS, GROUPS, _STORY_ELEMENTS

    parts = []
    order = [g["key"] for g in GROUPS] + ["deko"]
    labels = {g["key"]: g["label"] for g in GROUPS}
    labels["deko"] = "Seitendekorationen"

    def collect(group: str, items: list):
        return [e for e in items if e["group"] == group]

    for group in order:
        items = collect(group, _STORY_ELEMENTS) if group != "deko" \
            else DECORATION_ELEMENTS
        if not items:
            continue
        if group == "deko":
            parts.append("### Seitendekorationen")
            parts.append("")
            parts.append("Absolute Position, Gruppen `all` / `first` / `later`.")
            parts.append("")
        else:
            parts.append(f"### {labels[group]}")
            parts.append("")
        for e in items:
            parts.append(f"#### `{e['type']}` – {e['label']}")
            parts.append("")
            parts.append(e["doc"])
            parts.append("")
            parts.append(f"*Kinder: {e['children']} · Beispiel: "
                         f"`{{\"type\": \"{e['type']}\"}}`*")
            parts.append("")
            if e["props"]:
                parts.append("| Eigenschaft | Typ | Standard | Hilfe |")
                parts.append("|---|---|---|---|")
                for p in e["props"]:
                    default = _code(p["default"]) if p["default"] not in (None, "") else "–"
                    opts = ""
                    if p.get("options"):
                        opts = " Werte: " + ", ".join(
                            f"`{_fmt(o['value'])}`" for o in p["options"][:12])
                    parts.append(f"| `{p['key']}` | {p['type']} | {default} | "
                                 f"{_cell(p['help'])}{_cell(opts)} |")
                parts.append("")
    return "\n".join(parts)


def docs_markdown(spec: DocumentSpec, warnings: Optional[list] = None,
                  include_code: bool = True) -> str:
    """Komplette Markdown-Dokumentation eines Dokuments."""
    spec = load_spec(spec)
    bundle = docs_bundle(spec, warnings=warnings, include_code=False,
                         include_schema=False)
    page = bundle["document"]["page"]
    doc = bundle["document"]
    out: list[str] = []

    out.append(f"# Dokumentation: {spec.name}")
    out.append("")
    out.append(f"> Erzeugt am {bundle['generated']} aus der Spezifikation "
               f"`{spec.name}` (Format {bundle['format']}). Diese Datei ist "
               f"für KI-Coding-Bots und Entwickler:innen geschrieben: Sie "
               f"enthält Aufbau, alle Eigenschaften mit Werten, die "
               f"ReportLab-Entsprechungen und den vollständigen Quellcode.")
    out.append("")

    # ---------------------------------------------------------- 1 Überblick
    out.append("## 1. Überblick")
    out.append("")
    out.append("| Feld | Wert |")
    out.append("|---|---|")
    out.append(f"| Dokument | **{spec.name}** |")
    out.append(f"| Format-Version | `{spec.version}` |")
    out.append(f"| Titel (PDF) | {_cell(doc['meta'].get('title')) or '–'} |")
    out.append(f"| Autor | {_cell(doc['meta'].get('author')) or '–'} |")
    out.append(f"| Betreff | {_cell(doc['meta'].get('subject')) or '–'} |")
    out.append(f"| Seiten | `{page['size']}` "
               f"{'Querformat' if page['orientation'].startswith('land') else 'Hochformat'} "
               f"= {page['width_pt']:.0f} × {page['height_pt']:.0f} pt |")
    out.append(f"| Satzspiegel | {page['satzspiegel_pt']['width']:.0f} × "
               f"{page['satzspiegel_pt']['height']:.0f} pt |")
    out.append(f"| Spalten | {page['columns']} "
               f"(Rainen {spec.page.gutter}) |")
    out.append(f"| Elemente im Fluss | {bundle['summary']['elements_total']} |")
    out.append(f"| Seitendekorationen | {bundle['summary']['decorations_total']} |")
    out.append(f"| Eigene Stile | {len(spec.styles)} |")
    out.append(f"| Baueinstellungen | Kompression "
               f"{'an' if spec.build.compression else 'aus'}, PDF {spec.build.pdf_version}, "
               f"TOC {'an' if spec.build.toc else 'aus'}"
               + (", **verschlüsselt**" if spec.build.user_password else "") + " |")
    out.append("")

    counts = bundle["summary"]["by_type"]
    if counts:
        out.append("**Elementtypen:** " + ", ".join(
            f"`{t}` × {c}" for t, c in sorted(counts.items(), key=lambda kv: -kv[1])))
        out.append("")

    if bundle["warnings"]:
        out.append("### Hinweise der Validierung")
        out.append("")
        for w in bundle["warnings"]:
            out.append(f"- ⚠︎ {w}")
        out.append("")
    else:
        out.append("✅ Keine Validierungshinweise.")
        out.append("")

    # --------------------------------------------------------- 2 Gliederung
    outline = bundle["summary"]["outline"]
    if outline:
        out.append("## 2. Gliederung / Lesezeichen")
        out.append("")
        for item in outline:
            out.append(f"- {'  ' * (item['level'] - 1)}**H{item['level']}** "
                       f"{item['text']}")
        out.append("")
        out.append("Diese Einträge landen in der PDF-Gliederung und – wenn "
                   "`build.toc` aktiv ist – im Inhaltsverzeichnis.")
        out.append("")

    # -------------------------------------------------------- 3 Seitenlayout
    out.append("## 3. Seitenlayout und Baueinstellungen")
    out.append("")
    out.append("```json")
    out.append(_json({"page": spec.page.model_dump(),
                      "build": spec.build.model_dump(),
                      "meta": spec.meta.model_dump(),
                      "fonts": [f.model_dump() for f in spec.fonts]}))
    out.append("```")
    out.append("")

    # ------------------------------------------------------------- 4 Stile
    out.append("## 4. Stile")
    out.append("")
    out.append(_md_styles(spec))
    out.append("")
    if spec.styles:
        out.append("Stil-Referenz (alle einstellbaren Attribute) siehe "
                   "Abschnitt 10 – Abschnitte „Stil-Eigenschaften“.")
        out.append("")

    # ------------------------------------------------------- 5 Story-Baum
    out.append("## 5. Aufbau (Story-Baum)")
    out.append("")
    if spec.story:
        out.append(_md_tree(spec.story))
    else:
        out.append("_Das Dokument enthält keine Fluss-Elemente._")
    out.append("")

    # -------------------------------------------------- 6 Dekorationen
    out.append("## 6. Seiten-Dekorationen")
    out.append("")
    any_deco = False
    for group, nodes in spec.decorations.groups():
        if not nodes:
            continue
        any_deco = True
        label = {"all": "Jede Seite", "first": "Erste Seite",
                 "later": "Folgeseiten"}[group]
        out.append(f"### Gruppe „{label}“ (`{group}`)")
        out.append("")
        out.append(_md_tree(nodes, context="decoration"))
        out.append("")
    if not any_deco:
        out.append("_Keine Kopf-/Fußzeilen oder sonstigen Seitenelemente._")
        out.append("")

    # -------------------------------------------------- 7 Platzhalter
    out.append("## 7. Platzhalter und Koordinaten")
    out.append("")
    out.append("| Platzhalter | Wo | Bedeutung |")
    out.append("|---|---|---|")
    for p in _placeholder_docs():
        out.append(f"| `{p['key']}` | {_cell(p['where'])} | {p['doc']} |")
    out.append("")
    out.append("Positionen sind Ausdrücke in Punkten: Zahlen, Einheiten "
               "(`pt`, `mm`, `cm`, `in`), Platzhalter und die vier "
               "Rechenoperatoren, z. B. `{page_h} - 12mm`, "
               "`({page_w} - 60mm) / 2`.")
    out.append("")

    # ------------------------------------------------------------ 8 Code
    if include_code:
        out.append("## 8. Komplettes ReportLab-Skript")
        out.append("")
        out.append("Eigenständig lauffähig (`pip install reportlab`), "
                   "erzeugt exakt dieses PDF:")
        out.append("")
        out.append(f"```python\n{generate_code(spec)}\n```")
        out.append("")

    # ------------------------------------------------------------ 9 JSON
    out.append("## 9. JSON-Spezifikation")
    out.append("")
    out.append("Zentrales Austauschformat (Designers, Renderer, Codegen):")
    out.append("")
    out.append("```json")
    out.append(_json(json.loads(spec.model_dump_json())))
    out.append("```")
    out.append("")

    # -------------------------------------------------------- 10 Referenz
    out.append("## 10. Element-Referenz (voller ReportLab-Umfang)")
    out.append("")
    out.append("Alle verfügbaren Elementtypen mit Eigenschaften, Typen und "
               "Standardwerten – Grundlage für das Anlegen neuer Elemente "
               "in dieser Spezifikation.")
    out.append("")
    out.append(_md_reference())
    out.append("")

    # ---------------------------------------------- 11 ReportLab-Know-how
    out.append("## 11. Hintergrund: ReportLab-Mapping")
    out.append("")
    out.append(_md_reportlab_notes())
    out.append("")

    return "\n".join(out).rstrip() + "\n"


def _md_reportlab_notes() -> str:
    """Kompakte Übersetzung Designer-Konzepte → ReportLab-API."""
    rows = [
        ("Absatz", "platypus.Paragraph", "Markup: `<b>`, `<i>`, `<u>`, "
         "`<font color=… size=…>`, `<super>`, `<sub>`, `<br/>`, `<link href=…>`"),
        ("Überschrift", "Paragraph mit Heading1…Heading6-Style",
         "`outline_level` erzeugt Lesezeichen/TOC"),
        ("Tabelle", "platypus.Table + TableStyle",
         "Bereiche als `[zeile, spalte]` – Inhaltswerte zählen ab 0"),
        ("Bild", "platypus.Image", "Datei, URL oder `data:image/…;base64,`"),
        ("Zeichnung", "graphics.shapes.Drawing", "Punktkoordinaten (1/72 Zoll)"),
        ("Diagramm", "graphics.charts.*Chart", "Daten als Reihen-Liste, "
         "`categories` als Achsenbeschriftung"),
        ("Seitenumbruch", "platypus.PageBreak", "harter Bruch"),
        ("Spaltenwechsel", "platypus.FrameBreak", "nur bei Spaltenlayout"),
        ("Inhaltsverzeichnis", "platypus.TableOfContents",
         "erfordert `doc.multiBuild` – automatisch aktiv"),
        ("Seitenzahl", "DynamicText-Flowable / Canvas-Aufruf",
         "`{page}`/`{pages}` werden im Zweidurchlauf aufgelöst"),
        ("Seitendekoration", "`onPage`-Callback der PageTemplate",
         "absolute Koordinaten, `canvas.saveState()`/`restoreState()`"),
        ("Verschlüsselung", "StandardEncryption(user, ownerPassword=…)",
         "`user_password`, `owner_password`, `can_print` …"),
        ("PDF-Version", "`Canvas(pdfVersion=(1, 7))`", "über `canvasmaker`"),
        ("Kompression", "`pageCompression=1`", "FlateDecode für Inhaltsströme"),
        ("Eigene Klassen", "beliebige Flowable-Klasse",
         "Element `raw_flowable` mit `import` + `expression`"),
    ]
    lines = ["| Konzept | ReportLab-Klasse/Funktion | Hinweis |",
             "|---|---|---|"]
    for a, b, c in rows:
        lines.append(f"| {a} | `{b}` | {c} |")
    lines.append("")
    lines.append("**Stile** sind `ParagraphStyle`-Objekte mit `parent`-Kette; "
                 "**Einzugs- und Abstandswerte** in Style-Definitionen sind "
                 "immer Punkte, in Element-Eigenschaften erlauben Längen "
                 "Einheiten (`mm`, `cm`, `in`, `pt`).")
    return "\n".join(lines)


# ----------------------------------------------------------------- Export


def docs_markdown_file(spec: DocumentSpec) -> tuple:
    """(Dateiname, Inhalt) für die Markdown-Dokumentation."""
    spec = load_spec(spec)
    return f"{slugify(spec.name)}.md", docs_markdown(spec)


def docs_bundle_file(spec: DocumentSpec) -> tuple:
    """(Dateiname, Inhalt) für das JSON-Dokumentations-Bundle."""
    spec = load_spec(spec)
    return f"{slugify(spec.name)}.docs.json", json.dumps(
        docs_bundle(spec), ensure_ascii=False, indent=2)
