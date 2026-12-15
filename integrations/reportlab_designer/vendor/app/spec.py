"""Datenmodell der Dokument-Spezifikation (JSON-Format).

Das JSON-Spec ist die zentrale Austauschform des Designers:

- Die Oberfläche (static/) baut es per Drag & Drop zusammen.
- ``app.render`` erzeugt daraus ein PDF mit dem vollen ReportLab-Umfang.
- ``app.codegen`` erzeugt daraus ein eigenständiges ReportLab-Python-Skript.
- ``app.docsgen`` erzeugt daraus die Dokumentation für Menschen **und**
  für KI-Coding-Bots (Struktur, Eigenschaften, Beispiele, Quellcode).

Alle Maße werden in Punkten (1 pt = 1/72 Zoll) gerechnet; Eingaben
dürfen Einheiten tragen (``12``, ``12pt``, ``12mm``, ``2.5cm``, ``1in``).
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from reportlab.lib import pagesizes as _pagesize
from reportlab.lib.units import cm, inch, mm

# ------------------------------------------------------------------ Fehler


class SpecError(ValueError):
    """Fachlicher Fehler mit deutscher Meldung für Oberfläche und API."""


# ------------------------------------------------------------- Einheiten

_LENGTH_RE = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*(pt|mm|cm|in|px)?\s*$", re.I)
_UNIT_FACTORS = {"pt": 1.0, "px": 1.0, "mm": mm, "cm": cm, "in": inch}


def parse_length(value: Any, default: Optional[float] = None) -> Optional[float]:
    """Längenangabe in Punkte umrechnen. Zahl = Punkte, Text mit Einheit."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise SpecError(f"Längenangabe '{value}' ist ungültig.")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = _LENGTH_RE.match(value.replace(" ", ""))
        if not m:
            raise SpecError(
                f"Längenangabe '{value}' nicht verstanden. "
                f"Möglich: 12, 12pt, 12mm, 2.5cm, 1in"
            )
        num = float(m.group(1).replace(",", "."))
        unit = (m.group(2) or "pt").lower()
        return num * _UNIT_FACTORS[unit]
    raise SpecError(f"Längenangabe '{value}' nicht verstanden.")


def parse_length_list(value: Any, default: Optional[list] = None) -> Optional[list]:
    """Liste von Längen: JSON-Array oder Text ``12mm; 40mm; 10%``."""
    if value is None or value == "":
        return default
    if isinstance(value, (list, tuple)):
        return [parse_length(v) for v in value]
    if isinstance(value, str):
        parts = [p for p in (value.split(";") if ";" in value else value.split(",")) if p.strip()]
        return [parse_length(p) for p in parts]
    raise SpecError(f"Längenliste '{value}' nicht verstanden.")


def table_row_heights(value, row_count):
    """Use automatic heights where older templates have no row setting."""
    heights = parse_length_list(value)
    if not heights:
        return None
    return (heights + [None] * max(0, row_count - len(heights)))[:row_count]


def parse_number(value: Any, default: Optional[float] = None) -> Optional[float]:
    """Zahl oder deutsch formatierter Text (``12,5``) als float."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise SpecError(f"Zahl '{value}' ist ungültig.")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            if "," in text and "." in text:      # „1.234,5“
                text = text.replace(".", "").replace(",", ".")
            elif "," in text:                    # „12,5“
                text = text.replace(",", ".")
            return float(text)
        except ValueError:
            raise SpecError(f"Zahl '{value}' nicht verstanden.") from None
    raise SpecError(f"Zahl '{value}' nicht verstanden.")


def as_bool(value: Any, default: bool = False) -> bool:
    """Wahrheitswert aus JSON-/Formulardaten."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "ja", "yes", "on", "x")
    return bool(value)


# ------------------------------------------------------- Platzhalter/Text

_PLACEHOLDER_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}", re.I)


def substitution_context(spec: "DocumentSpec", page: int = 1,
                         pages: Optional[int] = None,
                         width: float = 0.0, height: float = 0.0) -> dict:
    """Werte für {page}, {pages}, {title} … in Texten und Koordinaten."""
    now = _dt.datetime.now()
    return {
        "page": page,
        "pages": pages if pages else "?",
        "title": spec.meta.title or "Dokument",
        "author": spec.meta.author or "",
        "subject": spec.meta.subject or "",
        "date": now.strftime("%d.%m.%Y"),
        "time": now.strftime("%H:%M Uhr"),
        "datetime": now.strftime("%d.%m.%Y %H:%M Uhr"),
        "page_w": width,
        "page_h": height,
        "margin_left": spec.page.margins.length("left"),
        "margin_right": spec.page.margins.length("right"),
        "margin_top": spec.page.margins.length("top"),
        "margin_bottom": spec.page.margins.length("bottom"),
    }


def substitute(text: str, ctx: dict) -> str:
    """{platzhalter} im Text ersetzen; unbekannte Platzhalter bleiben stehen."""
    if not text or "{" not in text:
        return text

    def _rep(m: re.Match) -> str:
        key = m.group(1).lower()
        if key in ctx:
            val = ctx[key]
            if isinstance(val, float):
                return f"{val:.2f}".rstrip("0").rstrip(".")
            return str(val)
        return m.group(0)

    return _PLACEHOLDER_RE.sub(_rep, str(text))


_EVAL_SAFE_NAMES = {"min": min, "max": max, "abs": abs, "round": round,
                    "mm": mm, "cm": cm, "in": inch, "pt": 1.0}


def eval_position(expr: Any, ctx: dict) -> float:
    """Koordinaten-Ausdruck auswerten: ``"{page_h} - 12mm"``, ``"center"``.

    Erlaubt sind Zahlen, Einheiten (mm/cm/in/pt), die Platzhalter aus
    ``ctx`` und die vier Rechenoperationen – sonst nichts.
    """
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        return float(expr)
    if expr is None or expr == "":
        return 0.0
    text = str(expr)
    # Platzhalter durch Werte ersetzen
    for key, val in ctx.items():
        text = text.replace("{" + key + "}", repr(float(val) if isinstance(val, (int, float)) else val))
    # Einheiten als Multiplikation: 12mm -> (12*mm)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(mm|cm|in|pt)\b", r"(\1*\2)", text, flags=re.I)
    allowed = {**_EVAL_SAFE_NAMES}
    try:
        result = eval(text, {"__builtins__": {}}, allowed)  # noqa: S307 – eingeschränkte Umgebung
    except Exception as exc:
        raise SpecError(f"Position '{expr}' nicht auswertbar: {exc}") from None
    if not isinstance(result, (int, float)):
        raise SpecError(f"Position '{expr}' ergibt keine Zahl.")
    return float(result)


# ------------------------------------------------------------ Seitengrößen

PAGE_SIZES = {
    "A0": _pagesize.A0, "A1": _pagesize.A1, "A2": _pagesize.A2, "A3": _pagesize.A3,
    "A4": _pagesize.A4, "A5": _pagesize.A5, "A6": _pagesize.A6, "B4": _pagesize.B4,
    "B5": _pagesize.B5, "letter": _pagesize.LETTER, "legal": _pagesize.LEGAL,
    "tabloid": _pagesize.TABLOID, "ledger": _pagesize.LEDGER,
    "halfletter": _pagesize.HALF_LETTER, "elevenseventeen": _pagesize.ELEVENSEVENTEEN,
}


def page_size_points(size: str, orientation: str = "portrait") -> tuple:
    """Seitengröße als (breite, höhere) in Punkten."""
    key = str(size or "A4")
    if key not in PAGE_SIZES:
        raise SpecError(f"Seitengröße '{key}' unbekannt. Möglich: "
                        + ", ".join(sorted(PAGE_SIZES)))
    w, h = PAGE_SIZES[key]
    if str(orientation).lower().startswith("land"):
        return (max(w, h), min(w, h))
    return (min(w, h), max(w, h))


# ------------------------------------------------------------ Pydantic-Modelle


class Meta(BaseModel):
    """PDF-Eigenschaften (Dokumentinfo)."""
    model_config = ConfigDict(extra="ignore")

    title: str = ""
    author: str = ""
    subject: str = ""
    keywords: str = ""
    creator: str = "ReportLab Document Designer"


class Margins(BaseModel):
    """Seitenränder, Standard wie ReportLab-Sinne: außen genug Luft."""
    model_config = ConfigDict(extra="ignore")

    top: Any = "20mm"
    right: Any = "15mm"
    bottom: Any = "20mm"
    left: Any = "15mm"

    def length(self, side: str) -> float:
        return parse_length(getattr(self, side), 0.0) or 0.0


class PageSetup(BaseModel):
    """Seitenaufbau: Größe, Ausrichtung, Ränder, Spaltenraster."""
    model_config = ConfigDict(extra="ignore")

    size: str = "A4"
    orientation: str = "portrait"
    margins: Margins = Field(default_factory=Margins)
    columns: int = 1
    gutter: Any = "6mm"

    def points(self) -> tuple:
        return page_size_points(self.size, self.orientation)


class BuildOptions(BaseModel):
    """Baueinstellungen: Kompression, PDF-Version, Verschlüsselung, Inhaltsverzeichnis."""
    model_config = ConfigDict(extra="ignore")

    compression: bool = True
    pdf_version: str = "1.7"
    toc: bool = False
    show_boundaries: bool = False
    invariant: bool = False
    user_password: str = ""
    owner_password: str = ""
    can_print: bool = True
    can_modify: bool = True
    can_copy: bool = True
    can_annotate: bool = True


class FontRegistration(BaseModel):
    """Registrierung einer Schriftdatei (TTF/OTF) für den ReportLab-Laufzeitumlauf."""
    model_config = ConfigDict(extra="ignore")

    name: str
    file: str
    bold: str = ""
    italic: str = ""
    bold_italic: str = ""


class Node(BaseModel):
    """Knoten im Story-Baum – auch für Dekorations-Elemente verwendet."""
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    type: str
    style: Optional[str] = None
    props: dict[str, Any] = Field(default_factory=dict)
    children: list["Node"] = Field(default_factory=list)


class PageDecorations(BaseModel):
    """Seitendekoration (Kopf/Fuß) – absolut positionierte Zeichnungen."""
    model_config = ConfigDict(extra="ignore")

    all: list[Node] = Field(default_factory=list)
    first: list[Node] = Field(default_factory=list)
    later: list[Node] = Field(default_factory=list)

    def groups(self) -> list:
        """Benannte Gruppen in Reihenfolge der Zeichnung."""
        return [("all", self.all), ("first", self.first), ("later", self.later)]


class DocumentSpec(BaseModel):
    """Vollständige Dokument-Spezifikation."""
    model_config = ConfigDict(extra="ignore")

    version: str = "1.0"
    name: str = "Ohne Namen"
    meta: Meta = Field(default_factory=Meta)
    page: PageSetup = Field(default_factory=PageSetup)
    build: BuildOptions = Field(default_factory=BuildOptions)
    fonts: list[FontRegistration] = Field(default_factory=list)
    styles: dict[str, dict] = Field(default_factory=dict)
    decorations: PageDecorations = Field(default_factory=PageDecorations)
    story: list[Node] = Field(default_factory=list)

    @field_validator("story", mode="after")
    @classmethod
    def _check_story(cls, nodes: list[Node]) -> list[Node]:
        _assign_ids(nodes)
        _check_types(nodes)
        return nodes

    @field_validator("decorations", mode="after")
    @classmethod
    def _check_decos(cls, deco: PageDecorations) -> PageDecorations:
        for group in (deco.all, deco.first, deco.later):
            _assign_ids(group)
            _check_types(group, context="decoration")
        return deco


def _assign_ids(nodes: list[Node], prefix: str = "n") -> None:
    """Fehlende Knoten-IDs ergänzen (stabile Schlüssel für die Oberfläche)."""
    counter = [0]
    seen: set[str] = set()

    def walk(items: list[Node]) -> None:
        for n in items:
            counter[0] += 1
            if not n.id or n.id in seen:
                n.id = f"{prefix}{counter[0]:04d}"
            seen.add(n.id)
            if n.children:
                walk(n.children)

    walk(nodes)


def _check_types(nodes: list[Node], context: str = "story") -> None:
    """Bekannte Elementtypen prüfen (Import erst hier, kein Zyklus)."""
    from .registry import ELEMENT_TYPES, DECORATION_TYPES

    known = ELEMENT_TYPES if context == "story" else DECORATION_TYPES
    for n in nodes:
        if n.type not in known:
            raise SpecError(
                f"Unbekannter Elementtyp '{n.type}'. Möglich: "
                + ", ".join(sorted(known))
            )
        _check_types(n.children, context="story" if n.type == "word_band" else context) if n.children else None


def load_spec(data: Any) -> DocumentSpec:
    """Beliebigen JSON-Inhalt in eine gültige Spezifikation übersetzen."""
    if isinstance(data, DocumentSpec):
        return data
    if isinstance(data, str):
        import json
        try:
            data = json.loads(data)
        except Exception as exc:
            raise SpecError(f"JSON nicht lesbar: {exc}") from None
    if not isinstance(data, dict):
        raise SpecError("Die Spezifikation muss ein JSON-Objekt sein.")
    try:
        return DocumentSpec.model_validate(data)
    except Exception as exc:
        raise SpecError(str(exc)) from None


def json_schema() -> dict:
    """JSON Schema der Spezifikation – Grundlage der KI-Dokumentation."""
    return DocumentSpec.model_json_schema()
