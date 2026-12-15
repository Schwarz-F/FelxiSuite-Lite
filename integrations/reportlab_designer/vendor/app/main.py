"""FastAPI-Backend des ReportLab Document Designers.

Endpunkte
---------
=====================  ====================================================
``GET /api/registry``  Katalog: Elemente, Stile, Icons, Platzhalter
``GET /api/schema``    JSON Schema der Dokument-Spezifikation
``GET /api/examples``  Liste der mitgelieferten Beispieldokumente
``GET /api/example``   ein Beispieldokument als JSON
``POST /api/validate`` Spezifikation prüfen → Warnungen + Kennzahlen
``POST /api/render``   PDF erzeugen (Bytes)
``POST /api/code``     eigenständiges ReportLab-Python-Skript erzeugen
``POST /api/docs``     Markdown-/JSON-Dokumentation für KI-Bots erzeugen
=====================  ====================================================

Alles hängt am JSON-Spec als einzigem Austauschformat. Die Oberfläche in
``app/static/`` ist eine reine Vanilla-JS-Anwendung ohne Build-Schritt.
"""
from __future__ import annotations

import io
import json
import secrets
import time
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .codegen import generate_code
from .docsgen import docs_bundle, docs_markdown
from .registry import registry
from .render import render_pdf, validate
from .spec import SpecError, json_schema, load_spec

# The desktop process imports this as app.main with vendor/ on PYTHONPATH;
# Sortware unit tests may import via the full integrations.* namespace.
try:
    from .. import sortware_library as _sortware_library
    import sys as _sys
    _sys.modules.setdefault('sortware_library', _sortware_library)
except ImportError:
    pass

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
EXAMPLES = ROOT.parent / "examples"

app = FastAPI(title="ReportLab Document Designer",
              version="1.0.0",
              description="Drag-&-Drop-Dokumentendesigner für ReportLab "
                          "mit KI-Dokumentation.")

# Sortware-Bridge ist ausschließlich im von Sortware gestarteten Prozess aktiv.
# Der Token wird NICHT in einer öffentlichen Webdatei abgelegt.
_SORTWARE = {}
_SORTWARE_DOCUMENT = {}


def configure_sortware_document(path: str, token: str) -> None:
    if not path or not token:
        raise ValueError("Dokumentsnapshot und Token erforderlich")
    from pathlib import Path
    snapshot = Path(path).resolve()
    if not snapshot.is_file() or snapshot.suffix.lower() != ".json" or not snapshot.name.startswith("beleg-"):
        raise ValueError("Ungültiger Dokumenteditor-Snapshot")
    _SORTWARE.clear()
    _SORTWARE_DOCUMENT.update(path=str(snapshot), token=str(token))



def configure_sortware(library_dir: str, template_id: str, token: str) -> None:
    if not library_dir or not template_id or not token:
        raise ValueError("Sortware-Bibliothek, Vorlage und Sitzungstoken erforderlich")
    _SORTWARE_DOCUMENT.clear()
    root=Path(library_dir).resolve()
    outputs=root.name=='ausgabetypen'
    initial_scope = 'outputs' if outputs else 'templates'
    _SORTWARE.clear()
    _SORTWARE.update(library_dir=str(root), template_id=str(template_id), token=str(token),
                     base_dir=str(root.parent/'reportlab_designer' if outputs else root),
                     scope=initial_scope,
                     selected_by_scope={initial_scope: str(template_id)})


def _designer_library(scope=None):
    try:
        from ..output_formats import Ausgabetypen
        from ..sortware_library import Bibliothek
    except ImportError:
        from output_formats import Ausgabetypen
        from sortware_library import Bibliothek
    scope=scope or _SORTWARE.get('scope','templates')
    if scope=='outputs':
        library=Ausgabetypen(Path(_SORTWARE.get('base_dir',_SORTWARE['library_dir'])).parent/'ausgabetypen')
        library.defaults()
        return library
    return Bibliothek(_SORTWARE.get('base_dir',_SORTWARE['library_dir']))


def _designer_doc(doc):
    scope = _SORTWARE.get('scope', 'templates')
    if scope == 'templates':
        try:
            from ..document_header import upgrade_header
        except ImportError:
            from document_header import upgrade_header
        doc = {**doc, 'spec': upgrade_header(doc['spec'])}
    return {**doc, 'scope': scope}


def _preview_spec(spec):
    try:
        from ..output_formats import preview_document
        from ..sortware_bindings import bind_spec, beispieldaten
    except ImportError:
        from output_formats import preview_document
        from sortware_bindings import bind_spec, beispieldaten
    if spec.get('output_format'):
        try:
            ctx=beispieldaten()
            ctx['beleg']['_word_record']={'ausgabe':{**spec['output_format'],'format_spec':spec}}
            return bind_spec(preview_document(spec),ctx)
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc)) from None
    return bind_spec(spec, _sortware_feldvorschau()["preview"]) if _SORTWARE else spec


def _sortware_auth(request: Request):
    cfg = _SORTWARE or _SORTWARE_DOCUMENT
    if not cfg or request.headers.get("X-Sortware-Token", "") != cfg["token"]:
        raise HTTPException(status_code=403, detail="Kein Zugriff auf das Sortware-Dokument.")


def _vorlagen_auth(request: Request):
    _sortware_auth(request)
    if not _SORTWARE:
        raise HTTPException(status_code=403, detail="Im Dokument Editor sind Vorlagenverwaltungsaktionen gesperrt.")


def _sortware_sicher(spec):
    if _SORTWARE or _SORTWARE_DOCUMENT:
        from sortware_library import spec_pruefen, VorlagenFehler
        try:
            spec_pruefen(spec)
        except VorlagenFehler as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/api/sortware/context")
def get_sortware_context(request: Request):
    _vorlagen_auth(request)
    from sortware_library import Bibliothek, VorlagenFehler
    try:
        doc = _designer_library().hole(_SORTWARE["template_id"])
    except (VorlagenFehler, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return _designer_doc(doc)


@app.get("/api/sortware/document/context")
def sortware_document_context(request: Request):
    _sortware_auth(request)
    if not _SORTWARE_DOCUMENT:
        raise HTTPException(status_code=403, detail="Kein Dokumenteditor gestartet")
    try:
        from ..document_session import laden, host_info
    except ImportError:  # Desktop läuft mit vendor/ als PYTHONPATH
        from document_session import laden, host_info
    try:
        doc=laden(_SORTWARE_DOCUMENT['path'])
        doc['host']=host_info(_SORTWARE_DOCUMENT['path'])
        return doc
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


class DokumentActionIn(BaseModel):
    action: str


@app.post("/api/sortware/document/action")
def sortware_document_action(payload: DokumentActionIn, request: Request):
    _sortware_auth(request)
    if not _SORTWARE_DOCUMENT:raise HTTPException(status_code=403,detail="Kein Dokumenteditor")
    try:
        from ..document_session import host_request
    except ImportError:
        from document_session import host_request
    try:host_request(_SORTWARE_DOCUMENT['path'],payload.action)
    except (ValueError,OSError) as exc:raise HTTPException(status_code=422,detail=str(exc)) from None
    return {'queued':True}


class DokumentSaveIn(BaseModel):
    spec: dict
    revision: int


@app.post("/api/sortware/document/save")
def sortware_document_save(payload: DokumentSaveIn, request: Request):
    _sortware_auth(request)
    if not _SORTWARE_DOCUMENT:
        raise HTTPException(status_code=403, detail="Kein Dokumenteditor gestartet")
    _sortware_sicher(payload.spec)
    _parse(payload.spec)
    try:
        from ..document_session import speichern
    except ImportError:
        from document_session import speichern
    from sortware_library import Versionskonflikt
    try:
        doc = speichern(_SORTWARE_DOCUMENT['path'], payload.spec, payload.revision)
        return {'revision': doc['revision'], 'updated': doc['updated']}
    except Versionskonflikt as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


class SortwareSaveIn(BaseModel):
    spec: dict
    revision: int


@app.post("/api/sortware/save")
def post_sortware_save(payload: SortwareSaveIn, request: Request):
    _vorlagen_auth(request)
    from sortware_library import Bibliothek, VorlagenFehler, Versionskonflikt
    _sortware_sicher(payload.spec)
    _parse(payload.spec)
    try:
        return _designer_library().speichern(
            _SORTWARE["template_id"], payload.spec, erwartet=payload.revision)
    except Versionskonflikt as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (VorlagenFehler, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


class SortwareNewIn(BaseModel):
    name: str = "Neue ReportLab-Vorlage"
    dokumenttyp: str = ""
    art: str = 'digital'
    umschlag: str = 'din-lang'
    size: str = 'A4'
    orientation: str = 'portrait'
    brief_form: str = 'B'


class SortwareSelectIn(BaseModel):
    template_id: str
    scope: str | None = None


@app.get("/api/sortware/templates")
def sortware_templates(request: Request, scope: str | None = None):
    _vorlagen_auth(request)
    # Der Öffnen-Dialog darf beide Bibliotheken anzeigen, ohne vorher den
    # aktiven Entwurf oder den serverseitigen Designer-Modus zu wechseln.
    if scope not in (None, 'templates', 'outputs'):
        raise HTTPException(status_code=422, detail='Unbekannter Designerbereich.')
    current_scope = scope or _SORTWARE.get('scope', 'templates')
    library = _designer_library(current_scope)
    entries = library.liste()
    if current_scope != 'outputs':
        return entries
    # The output tab lists actual paper formats instead of a meaningless
    # "Ohne Dokumenttyp" placeholder used for ordinary template records.
    for entry in entries:
        spec = library.hole(entry['id'])['spec']
        cfg = spec['output_format']
        entry['size'] = spec['page']['size']
        entry['orientation'] = spec['page'].get('orientation', 'portrait')
        entry['art'] = cfg['art']
        entry['umschlag'] = cfg.get('umschlag', 'din-lang')
        entry['builtin_key'] = cfg.get('builtin_key')
    return entries


class DesignerScopeIn(BaseModel):
    scope: str


@app.post('/api/sortware/scope')
def designer_scope(payload: DesignerScopeIn,request: Request):
    _vorlagen_auth(request)
    if payload.scope not in ('templates','outputs'):
        raise HTTPException(status_code=422,detail='Unbekannter Designerbereich.')
    library=_designer_library(payload.scope)
    entries=library.liste()
    selections = _SORTWARE.setdefault('selected_by_scope', {})
    selections[_SORTWARE['scope']] = _SORTWARE['template_id']
    _SORTWARE['scope']=payload.scope
    _SORTWARE['library_dir']=str(library.root)
    if not entries:
        _SORTWARE['template_id'] = ''
        return {'scope':payload.scope,'empty':True}
    available = {entry['id'] for entry in entries}
    selection = selections.get(payload.scope)
    if selection not in available:
        selection = entries[0]['id']
    selections[payload.scope] = selection
    _SORTWARE['template_id'] = selection
    return _designer_doc(library.hole(selection))


@app.post("/api/sortware/new")
def sortware_new(payload: SortwareNewIn, request: Request):
    _vorlagen_auth(request)
    from sortware_library import Bibliothek, blank_spec, VorlagenFehler
    try:
        name = payload.name.strip() or "Neue ReportLab-Vorlage"
        if _SORTWARE.get('scope')=='outputs':
            try:
                from ..output_formats import format_spec
            except ImportError:
                from output_formats import format_spec
            spec=format_spec(name,art=payload.art,umschlag=payload.umschlag)
            from .registry import registry
            if (payload.size not in registry()['page_sizes'] or
                payload.orientation not in ('portrait','landscape') or
                payload.brief_form not in ('A','B')):
                raise ValueError('Ungültiges Papier- oder Briefbogenformat.')
            spec['page']['size']=payload.size
            spec['page']['orientation']=payload.orientation
            spec['output_format']['brief_form']=payload.brief_form
        else:spec=blank_spec(name)
        library=_designer_library()
        meta = library.anlegen(name, dokumenttyp=payload.dokumenttyp, spec=spec)
        _SORTWARE["template_id"] = meta["id"]
        _SORTWARE.setdefault('selected_by_scope', {})[_SORTWARE['scope']] = meta['id']
        return _designer_doc(library.hole(meta['id']))
    except (VorlagenFehler, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/api/sortware/select")
def sortware_select(payload: SortwareSelectIn, request: Request):
    _vorlagen_auth(request)
    from sortware_library import Bibliothek, VorlagenFehler
    if payload.scope not in (None, 'templates', 'outputs'):
        raise HTTPException(status_code=422, detail='Unbekannter Designerbereich.')
    target = payload.scope or _SORTWARE.get('scope', 'templates')
    try:
        library = _designer_library(target)
        doc = library.hole(payload.template_id)
    except (VorlagenFehler, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    # Erst nach erfolgreichem Finden den Modus umstellen: eine ungültige ID
    # darf den aktiven Designer nicht in einen anderen Bereich versetzen.
    _SORTWARE.setdefault('selected_by_scope', {})[_SORTWARE['scope']] = _SORTWARE['template_id']
    _SORTWARE['scope'] = target
    _SORTWARE['library_dir'] = str(library.root)
    _SORTWARE["template_id"] = payload.template_id
    _SORTWARE['selected_by_scope'][target] = payload.template_id
    return _designer_doc(doc)


@app.get("/api/sortware/systems")
def sortware_systems(request: Request):
    _vorlagen_auth(request)
    from sortware_library import Bibliothek
    if _SORTWARE.get('scope')=='outputs':
        return [m for m in sortware_templates(request) if m.get('builtin_key')]
    return [m for m in Bibliothek(_SORTWARE["library_dir"]).liste()
            if m.get("system_key") or str(m.get("name", "")).startswith("Systemlayout")]


# ------------------------------------------------------------- Datenmodelle


class SpecIn(BaseModel):
    """Eingabe der meisten Endpunkte: die Dokument-Spezifikation."""
    spec: dict = Field(default_factory=dict)


# Temporäre PDF-Vorschau mit zufälligem Einmalticket – kein dauerhaftes
# Ablegen personenbezogener Dokumente auf Platte oder Freigabe ohne Token.
_PDF_PREVIEWS = {}


@app.post("/api/preview/browser")
def create_browser_preview(payload: SpecIn, request: Request):
    if _SORTWARE or _SORTWARE_DOCUMENT:
        _sortware_auth(request)
        _sortware_sicher(payload.spec)
    spec_in = payload.spec
    spec_in = _preview_spec(spec_in)
    try:
        pdf = render_pdf(_parse(spec_in))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)[:250]) from None
    # Maximal 8 Vorschauen und eine Minute Lebensdauer; Abruf verbraucht Ticket.
    now = time.monotonic()
    for key, (expiry, _) in list(_PDF_PREVIEWS.items()):
        if expiry < now:
            _PDF_PREVIEWS.pop(key, None)
    while len(_PDF_PREVIEWS) >= 8:
        _PDF_PREVIEWS.pop(next(iter(_PDF_PREVIEWS)))
    ticket = secrets.token_urlsafe(32)
    _PDF_PREVIEWS[ticket] = (now + 90, pdf)
    return {"url": str(request.base_url).rstrip("/") + "/api/preview/browser/" + ticket}


@app.get("/api/preview/browser/{ticket}")
def open_browser_preview(ticket: str):
    doc = _PDF_PREVIEWS.pop(ticket, None)
    if doc is None or doc[0] < time.monotonic():
        raise HTTPException(status_code=404, detail="Vorschau abgelaufen. Bitte erneut erzeugen.")
    return Response(content=doc[1], media_type="application/pdf",
                    headers={"Content-Disposition":"inline; filename=Sortware_Vorschau.pdf",
                             "Cache-Control":"no-store"})


class DocsIn(BaseModel):
    spec: dict = Field(default_factory=dict)
    format: str = "markdown"          # markdown | json | both
    include_code: bool = True


# ------------------------------------------------------------- Hilfsfunktionen


def _parse(payload: dict):
    """Spezifikation laden, Fachfehler als HTTP 422 übersetzen."""
    try:
        return load_spec(payload)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Exception as exc:  # noqa: BLE001 – Pydantic-Fehlermeldung
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _name_is_safe(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9_\-]+\.json", name or ""))


# ----------------------------------------------------------------- Endpunkte


@app.get("/api/registry")
def get_registry() -> dict:
    """Baustein-Katalog – im integrierten Modus mit dynamischen Tabellen."""
    result = registry()
    if _SORTWARE:
        import copy
        result = copy.deepcopy(result)
        for element in result["elements"]:
            if element["type"] == "image":
                element["props"].append({"key": "sortwareImageId",
                    "label": "Sortware-Bild-ID", "type": "text", "default": "",
                    "help": "Im Bild-Editor grafisch Firmenlogo oder eigenes Bild wählen.",
                    "group": "Sortware-Daten"})
            if element["type"].startswith("chart_"):
                element["props"].insert(0, {"key":"sortwareChartSource", "label":"Diagrammdaten", "type":"select", "default":"",
                    "group":"Sortware-Daten", "options":[
                      {"value":"", "label":"Feste Werte"},
                      {"value":"positionen.menge", "label":"Menge je Belegposition"},
                      {"value":"positionen.gesamt", "label":"Umsatz je Belegposition"},
                      {"value":"positionen.preis", "label":"Einzelpreis je Belegposition"}],
                    "help":"Werte und Kategorien werden im PDF automatisch aus dem Beleg übernommen."})
            if element["type"] == "table":
                element["props"].extend([
                    {"key": "sortwareRows", "label": "Sortware-Datenquelle", "type": "select",
                     "default": "", "options": [
                         {"value": "", "label": "Statische Tabelle"},
                         {"value": "positionen", "label": "Belegpositionen (automatisch)"}],
                     "help": "Automatisch alle Positionen des aktuellen Belegs ausgeben; Kopfzeile wiederholen.",
                     "group": "Sortware-Daten"},
                    {"key": "sortwareColumns", "label": "Spalten (Feld:Titel; …)", "type": "text",
                     "default": "name:Artikel;menge:Menge;preis:Preis;gesamt:Gesamt",
                     "help": "Felder: name, beschreibung, menge, einheit, preis, mwst, gesamt.",
                     "group": "Sortware-Daten"},
                ])
    return result


@app.get("/api/sortware/fields")
def get_sortware_fields(request: Request):
    _sortware_auth(request)
    return _sortware_feldvorschau()


def _sortware_feldvorschau():
    try:
        from ..sortware_bindings import feldkatalog, beispieldaten
    except ImportError:
        from sortware_bindings import feldkatalog, beispieldaten
    # Nur Schlüssel und Anzeigenamen eigener Eigenschaften, keine Werte.
    fields_file = Path(_SORTWARE["library_dir"]) / "feldkatalog.json"
    extra = {}
    if fields_file.is_file() and fields_file.stat().st_size <= 100_000:
        try:
            payload = json.loads(fields_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                extra = payload
        except (OSError, ValueError):
            pass
    preview = beispieldaten()
    # Individuelle Felddefinitionen erhalten ebenfalls harmlose Dummydaten;
    # kein Zugriff auf Kunden-, Personal- oder Firmendatensätze.
    for gruppe in ('firma', 'kunde', 'beleg', 'custom'):
        if not isinstance(extra.get(gruppe), list):
            continue
        for feld in extra[gruppe][:200]:
            key = str((feld or {}).get('key') or '') if isinstance(feld, dict) else ''
            if re.fullmatch(r'[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*', key) and len(key) <= 90 and not key.startswith('_'):
                if gruppe == 'custom':
                    preview['custom'][key] = 'Demo ' + str(feld.get('label') or key)[:60]
                else:
                    preview[gruppe].setdefault('formular_werte', {})[key] = 'Demo ' + str(feld.get('label') or key)[:60]
    groups = feldkatalog(extra)
    for group in groups:
        for field in group["fields"]:
            key = field["key"]
            if "." in key and key.split(".")[0] not in {"firma", "kunde", "empfaenger", "beleg", "position", "item", "custom", "formular"}:
                preview["custom"].setdefault(key, "Demo " + field["label"])
    try:
        from ..word_bindings import _values
    except ImportError:
        from word_bindings import _values
    preview["word_values"],preview["word_rows"] = _values(preview,{})
    return {"groups": groups, "preview": preview,
            "hint": "Blatt und PDF zeigen Beispieldaten. Gespeichert werden ausschließlich die dynamischen Felder."}


@app.get("/api/schema")
def get_schema() -> dict:
    """JSON Schema der Dokument-Spezifikation."""
    return json_schema()


@app.get("/api/examples")
def list_examples() -> list:
    """Alle Beispieldokumente im ``examples/``-Ordner."""
    if not EXAMPLES.is_dir():
        return []
    items = []
    for path in sorted(EXAMPLES.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        items.append({
            "file": path.name,
            "name": data.get("name") or path.stem,
            "title": (data.get("meta") or {}).get("title", ""),
            "elements": _count_elements(data.get("story") or []),
        })
    return items


def _count_elements(nodes: list) -> int:
    return sum(1 + _count_elements(n.get("children") or []) for n in nodes)


@app.get("/api/example")
def get_example(file: str = Query(...)) -> dict:
    """Ein Beispieldokument laden (Dateiname gegen Verzeichnis-Traversal)."""
    if not _name_is_safe(file):
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname.")
    path = EXAMPLES / file
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Beispiel '{file}' nicht gefunden.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Nicht lesbar: {exc}") from None


@app.post("/api/validate")
def post_validate(payload: SpecIn, request: Request) -> dict:
    """Spezifikation prüfen: Warnungen, Kennzahlen, Struktur-Baum."""
    if _SORTWARE or _SORTWARE_DOCUMENT:
        _sortware_auth(request)
        _sortware_sicher(payload.spec)
    spec = _parse(_preview_spec(payload.spec) if payload.spec.get('output_format') else payload.spec)
    warnings = validate(spec)
    return {
        "ok": not warnings,
        "warnings": warnings,
        "counts": _type_counts(spec),
        "pages": [round(p) for p in spec.page.points()],
        "elements": sum(_type_counts(spec).values()),
    }


def _type_counts(spec) -> dict:
    counts: dict = {}

    def walk(nodes) -> None:
        for n in nodes:
            counts[n.type] = counts.get(n.type, 0) + 1
            if n.children:
                walk(n.children)

    walk(spec.story)
    return counts


@app.post("/api/render")
def post_render(payload: SpecIn, request: Request) -> Response:
    """PDF erzeugen (binär). Query ``?inline=1`` liefert es zum Anzeigen."""
    if _SORTWARE or _SORTWARE_DOCUMENT:
        _sortware_auth(request)
        _sortware_sicher(payload.spec)
    spec_input = payload.spec
    spec_input = _preview_spec(spec_input)
    spec = _parse(spec_input)
    try:
        data = render_pdf(spec)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Rendering fehlgeschlagen: {exc}") from None
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", spec.name or "dokument") + ".pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"',
                 "X-Page-Count": str(_page_count(data))},
    )


def _page_count(data: bytes) -> int:
    """Seitenzahl grob aus dem PDF-Objektbaum lesen."""
    try:
        return max(1, len(re.findall(rb"/Type\s*/Page[^s]", data)))
    except Exception:  # noqa: BLE001
        return 0


@app.post("/api/code")
def post_code(payload: SpecIn, request: Request) -> dict:
    """Eigenständiges ReportLab-Python-Skript erzeugen."""
    if _SORTWARE or _SORTWARE_DOCUMENT:
        _sortware_auth(request)
        _sortware_sicher(payload.spec)
    spec = _parse(payload.spec)
    code = generate_code(spec)
    return {"code": code,
            "file": re.sub(r"[^A-Za-z0-9._-]+", "_", (spec.name or "dokument").lower()) + ".py",
            "lines": len(code.splitlines())}


@app.post("/api/docs")
def post_docs(payload: DocsIn, request: Request) -> dict:
    """Dokumentation für KI-Coding-Bots: Markdown und/oder JSON-Bundle."""
    if _SORTWARE or _SORTWARE_DOCUMENT:
        _sortware_auth(request)
        _sortware_sicher(payload.spec)
    spec = _parse(payload.spec)
    fmt = (payload.format or "markdown").lower()
    result: dict[str, Any] = {}
    if fmt in ("markdown", "md", "both"):
        result["markdown"] = docs_markdown(spec, include_code=payload.include_code)
        result["file"] = re.sub(r"[^A-Za-z0-9._-]+", "_",
                                (spec.name or "dokument").lower()) + ".md"
    if fmt in ("json", "both"):
        result["bundle"] = docs_bundle(spec, include_code=payload.include_code)
    if not result:
        raise HTTPException(status_code=400, detail="format muss markdown, json oder both sein.")
    return result


# --------------------------------------------------------------- statische UI


@app.get("/")
def index() -> FileResponse:
    """Startseite der Oberfläche."""
    index_file = STATIC / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Oberfläche nicht gefunden (app/static/index.html).")
    return FileResponse(index_file)


if STATIC.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


def main() -> None:
    """``python -m app.main`` – Server starten.

    ``ws="none"``: Der Designer braucht keine WebSockets, und so hängt der
    Start nicht an einer inkompatiblen ``websockets``-Installation.
    """
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765, ws="none")


if __name__ == "__main__":
    main()
