"""Direkter, nativer Zugriff auf die ReportLab-Fachlogik (ohne HTTP)."""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
from pathlib import Path
import re

from ..vendor import (document_session, output_formats, sortware_bindings,
                      vertrags_demo, vertragsbausteine, word_bindings)
from ..vendor.document_header import (upgrade_header, stock_bearbeiter_field,
                                       unedited_system_doc, beleginfos_in_dokument)
from ..vendor.sortware_library import Bibliothek, blank_spec, spec_pruefen, BLOCKED_ELEMENTS
from ..vendor.app.spec import load_spec
from ..vendor.app.registry import registry
from ..vendor.app.render import render_pdf, validate
from ..vendor.app.codegen import generate_code
from ..vendor.app.docsgen import docs_markdown, docs_bundle


_POSITION_KEYS = {"text": ("x","y"), "page_number": ("x","y"),
                  "line": ("x1","y1","x2","y2"),
                  "rect": ("x","y","width","height"), "image": ("x","y")}
_POS_NAMES = {"mm","cm","inch","pt","px","min","max","round","abs"}
_POS_CALLS = {"min","max","round","abs"}
_POS_AST = (ast.Expression,ast.BinOp,ast.Add,ast.Sub,ast.Mult,ast.Div,
            ast.FloorDiv,ast.Mod,ast.UnaryOp,ast.UAdd,ast.USub,ast.Call,ast.Load,ast.Name,ast.Constant)


def _check_positions(spec):
    """Erlaubt Zahlen-/Einheitenformeln, aber keinen Objektzugriff im Renderer.

    Der historische Renderer wertet Koordinatenausdrücke per eval aus.
    Die native Oberfläche lässt nur die dokumentierten Rechenoperationen
    und Platzhalter passieren; kein Attribut-, Index-, Import- oder Lambda-Code.
    """
    for group in ("all","first","later"):
        for node in (spec.get("decorations") or {}).get(group) or []:
            props=node.get("props") or {}
            for key in _POSITION_KEYS.get(node.get("type"),()):
                value=props.get(key)
                if value in ("",None) or isinstance(value,(int,float)):
                    continue
                try:
                    formula=str(value).strip()
                    if len(formula)>500:
                        raise ValueError()
                    formula=re.sub(r"\{\{[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*\}\}", "1", formula)
                    formula=re.sub(r"\{(?:page|pages|page_w|page_h|margin_left|margin_right|margin_top|margin_bottom)\}", "1", formula)
                    formula=re.sub(r"(\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)\b",
                                   lambda m: "("+m[1]+"*"+("inch" if m[2]=="in" else m[2])+")", formula, flags=re.I)
                    parsed=ast.parse(formula,mode="eval")
                    for part in ast.walk(parsed):
                        if not isinstance(part,_POS_AST):
                            raise ValueError()
                        if isinstance(part,ast.Name) and part.id not in _POS_NAMES:
                            raise ValueError()
                        if isinstance(part,ast.Constant) and (type(part.value) not in (int,float) or not math.isfinite(part.value)):
                            raise ValueError()
                        if isinstance(part,ast.Call) and (not isinstance(part.func,ast.Name) or part.func.id not in _POS_CALLS or part.keywords):
                            raise ValueError()
                except (ValueError,SyntaxError,TypeError,OverflowError):
                    raise ValueError("Position erlaubt nur Zahlen, Einheiten, sichere Rechenformeln und Platzhalter.") from None
    return spec


def _check(spec):
    """Prüfen, ohne Pydantic-Serialisierung (unbekannte JSON-Felder erhalten)."""
    result = spec_pruefen(spec)
    _check_positions(result)
    load_spec(result)
    return result


class NativeSession:
    """Eine autorisierte Bibliotheks-/Dokumentsitzung, keine globale Server-Sitzung."""

    def __init__(self, library=None, template_id=None, document_path=None, spec=None):
        if document_path is not None and (library is not None or template_id is not None or spec is not None):
            raise ValueError("Dokument- und Vorlagenmodus dürfen nicht kombiniert werden.")
        if template_id is not None and library is None:
            raise ValueError("Vorlagenbibliothek fehlt.")
        self.mode = "standalone"
        self.spec = blank_spec("Neues Dokument")
        self.name = self.spec["name"]
        self.revision = 0
        self.host = {}
        self.meta = {}
        self.template_id = None
        self.document_path = None
        self.scope = None
        self._base_dir = None
        self._library_dir = None
        self._selected = {}
        if document_path is not None:
            self.document_path = Path(document_path).expanduser().resolve()
            self.mode = "document"
            self.reload()
        elif library is not None:
            root = Path(library.root if isinstance(library, Bibliothek) else library).expanduser().resolve()
            self.scope = "outputs" if root.name == "ausgabetypen" or isinstance(library, output_formats.Ausgabetypen) else "templates"
            self._base_dir = root.parent / "reportlab_designer" if self.scope == "outputs" else root
            self.mode = "output" if self.scope == "outputs" else "template"
            self._library_dir = root
            if template_id is not None:
                self.select_template(template_id, self.scope)
            else:
                entries = self.templates()
                if entries:
                    self.select_template(entries[0]["id"], self.scope)
        elif spec is not None:
            self.spec = _check(copy.deepcopy(spec))
            self.name = str(self.spec.get("name") or "Dokument")

    @property
    def library(self):
        return self._library(self.scope) if self._base_dir else None

    @property
    def library_dir(self):
        return self._library_dir

    def _library(self, scope=None):
        if self._base_dir is None:
            raise ValueError("Keine Sortware-Vorlagenbibliothek verbunden.")
        scope = scope or self.scope
        if scope == "templates":
            return Bibliothek(self._base_dir)
        if scope == "outputs":
            lib = output_formats.Ausgabetypen(self._base_dir.parent / "ausgabetypen")
            lib.defaults()  # vorhandene Versionen werden nicht überschrieben
            return lib
        raise ValueError("Unbekannter Designerbereich.")

    def _adapt_doc(self, entry, scope):
        spec = copy.deepcopy(entry["spec"])
        if scope == "outputs":
            return output_formats.validate_format(spec)
        meta = entry['meta']
        if (meta.get('word_counterpart') == 'reiseplanung'
                and int(entry['revision']) <= int(meta.get('generated_revision', 1))
                and not spec.get('_sortware_reiseplanung')):
            from ..system_templates import systemvorlage
            from ..standard_layout import ist_standard_reiseplanung
            from documents.layouts import word_template_path
            if ist_standard_reiseplanung(word_template_path('reiseplanung')):
                return beleginfos_in_dokument(systemvorlage('reiseplanung'))
        if entry["meta"].get("dokumenttyp") in (vertrags_demo.TYP, vertragsbausteine.REISE_TYP):
            return vertrags_demo.vorlage_mit_briefkopf(spec)
        from ..standard_layout import gesicherte_systemvorlage_aktualisieren
        adapted = gesicherte_systemvorlage_aktualisieren(entry)
        spec = stock_bearbeiter_field(adapted) if unedited_system_doc({**entry, 'spec': adapted}) else upgrade_header(adapted)
        return beleginfos_in_dokument(spec)

    def select_template(self, id, scope=None):
        lib = self._library(scope)
        scope = scope or self.scope
        entry = lib.hole(str(id))
        spec = _check(self._adapt_doc(entry, scope))
        if self.template_id:
            self._selected[self.scope] = self.template_id
        self.scope = scope
        self.mode = "output" if scope == "outputs" else "template"
        self._library_dir = lib.root
        self.template_id = str(id)
        self._selected[scope] = self.template_id
        self.spec = spec
        self.meta = copy.deepcopy(entry["meta"])
        self.name = self.meta.get("name") or self.spec.get("name", "Dokument")
        self.revision = int(entry["revision"])
        return self.spec

    def templates(self, scope=None):
        if not self._base_dir:
            return []
        scope = scope or self.scope
        lib = self._library(scope)
        entries = lib.liste()
        if scope == "outputs":
            for entry in entries:
                spec = output_formats.validate_format(lib.hole(entry["id"])["spec"])
                fmt = spec["output_format"]
                entry.update(size=spec["page"]["size"], orientation=spec["page"].get("orientation","portrait"),
                             art=fmt["art"], umschlag=fmt.get("umschlag", "din-lang"),
                             builtin_key=fmt.get("builtin_key"))
        return entries

    def switch_scope(self, scope):
        available = self.templates(scope)
        if not available:
            return None
        ids = {e["id"] for e in available}
        ident = self._selected.get(scope)
        return self.select_template(ident if ident in ids else available[0]["id"], scope)

    def systems(self, scope=None):
        return [m for m in self.templates(scope) if m.get("builtin_key")
                or m.get("system_key") or str(m.get("name", "")).startswith("Systemlayout")]

    def new_template(self, name, scope=None, **kwargs):
        name = str(name).strip() or "Neue ReportLab-Vorlage"
        if self.mode == "document":
            raise ValueError("Vorlagenaktionen sind im Dokumentmodus gesperrt.")
        if not self._base_dir:
            self.spec = blank_spec(name)
            self.name, self.revision = name, 0
            return self.spec
        scope = scope or self.scope
        lib = self._library(scope)
        if scope == "outputs":
            spec = output_formats.format_spec(name, art=kwargs.get("art", "digital"),
                                              umschlag=kwargs.get("umschlag", "din-lang"))
            size, orientation, brief_form = kwargs.get("size", "A4"), kwargs.get("orientation", "portrait"), kwargs.get("brief_form", "B")
            if size not in registry()["page_sizes"] or orientation not in ("portrait","landscape") or brief_form not in ("A","B"):
                raise ValueError("Ungültiges Papier- oder Briefbogenformat.")
            spec["page"].update(size=size, orientation=orientation)
            spec["output_format"]["brief_form"] = brief_form
        else:
            spec = blank_spec(name)
        _check(spec)
        meta = lib.anlegen(name, dokumenttyp=kwargs.get("dokumenttyp", ""), spec=spec)
        return self.select_template(meta["id"], scope)

    def load_standalone(self, spec):
        if self.mode != "standalone":
            raise ValueError("Dateiimport im verbundenen Modus nicht erlaubt.")
        self.spec = _check(spec)
        self.name = self.spec.get("name", "Dokument")
        self.revision = 0
        return self.spec

    def save(self, spec):
        clean = _check(spec)
        if self.mode == "document":
            doc = document_session.speichern(self.document_path, clean, self.revision)
            self.revision = int(doc["revision"])
            self.spec = doc["spec"]
            self.name = doc.get("name", self.name)
            self.host = document_session.host_info(self.document_path) or {}
        elif self._base_dir:
            if not self.template_id:
                raise ValueError("Keine Vorlage ausgewählt.")
            if self.mode == "output":
                clean = output_formats.validate_format(clean)
            self.meta = self._library().speichern(self.template_id, clean, erwartet=self.revision)
            self.revision = int(self.meta["revision"])
            self.name = self.meta["name"]
            self.spec = clean
        else:
            self.spec = clean
            self.revision += 1
            self.name = clean.get("name", self.name)
        return self.spec

    def reload(self):
        if self.mode == "document":
            doc = document_session.laden(self.document_path)
            spec = _check(doc["spec"])
            host = document_session.host_info(self.document_path) or {}
            self.spec, self.host = spec, host
            self.name, self.revision = doc.get("name", "Dokument"), int(doc["revision"])
        elif self.template_id:
            self.select_template(self.template_id, self.scope)
        return self.spec

    def request_host_action(self, action):
        if self.mode != "document":
            raise ValueError("Keine verbundene Dokumentsitzung.")
        document_session.host_request(self.document_path, str(action))
        return True

    def field_context(self):
        """Nur demo- bzw. autorisierte Snapshot-Daten nutzen."""
        if self.mode == "document":
            contract = bool(self.host.get("contractClauses"))
            fields = copy.deepcopy(self.host.get("contractFields" if contract else "documentFields") or [])
            if contract:
                return {"groups": ([{"key":"vertrag","label":"Vertragsdaten","fields":fields}] if fields else []),
                        "preview":{},"vertrag":None,"hint":"Gebundener Dokument-Snapshot"}
            groups = {}
            for field in fields:
                section = field.get("section") or ("Vertragsdaten" if contract else "Dokumentdaten")
                groups.setdefault(section, []).append(field)
            return {"groups": [{"key": section, "label": section, "fields": group} for section,group in groups.items()],
                    "preview": {}, "vertrag": None, "hint": "Gebundener Dokument-Snapshot"}
        if self.mode == "standalone":
            return {"groups": [], "preview": {}, "vertrag": None, "hint": ""}
        extra = {}
        fields_file = self._library_dir / "feldkatalog.json"
        if fields_file.is_file() and fields_file.stat().st_size <= 100_000:
            try:
                payload = json.loads(fields_file.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    extra = payload
            except (OSError, ValueError):
                pass
        preview = sortware_bindings.beispieldaten()
        typ = self.meta.get("dokumenttyp") or ""
        eigener = prototype = False
        if self.scope == "templates":
            sortware_bindings.abonnement_demo(preview, typ)
            eigener = typ == "vertrag.auftrag." + hashlib.sha256(b"Eigener Vertrag").hexdigest()
            prototype = typ == vertrags_demo.TYP or typ.startswith("vertrag.auftrag.")
            if prototype:
                werte = vertrags_demo.beispielwerte()
                if eigener:
                    werte["titel"] = vertrags_demo.TITEL_FELD[2]
                preview["custom"].update(vertrags_demo.kontext(werte))
                preview["custom"].update(vertrags_demo.angaben_kontext(None))
                preview["custom"]["vertrag.briefempfaenger"] = preview["kunde"]["adresse"]
        for gruppe in ("firma", "kunde", "beleg", "custom"):
            if not isinstance(extra.get(gruppe), list):
                continue
            for feld in extra[gruppe][:200]:
                key = str(feld.get("key") or "") if isinstance(feld, dict) else ""
                if re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*", key) and len(key) <= 90 and not key.startswith("_"):
                    value = "Demo " + str(feld.get("label") or key)[:60]
                    if gruppe == "custom":
                        preview["custom"][key] = value
                    else:
                        preview[gruppe].setdefault("formular_werte", {})[key] = value
        groups = sortware_bindings.feldkatalog(extra)
        if prototype:
            groups.insert(0, vertrags_demo.katalog(mit_titel=eigener, label="Vertragsdaten" if eigener else "Dienstleistungsvertrag"))
            groups.insert(1, vertrags_demo.angaben_katalog())
            groups.insert(2, {"key":"vertragsbriefkopf", "label":"Vertragsbriefkopf",
                              "fields":[{"key":"custom.vertrag.briefempfaenger","label":"Briefanschrift"}]})
        for group in groups:
            for field in group["fields"]:
                key = field["key"]
                if "." in key and key.split(".")[0] not in {"firma","kunde","empfaenger","beleg","position","item","custom","formular","abo"}:
                    preview["custom"].setdefault(key, "Demo " + field["label"])
        preview["word_values"], preview["word_rows"] = word_bindings._values(preview,{})
        if self.scope == "outputs":
            groups = [{**g,"fields":[f for f in g["fields"] if f["key"] not in ("kunde.kundennr","empfaenger.kundennr")]}
                      for g in groups if g["key"] in ("firma","kunde","empfaenger")]
        authoring = None
        if self.scope == "templates" and typ in (vertrags_demo.TYP, vertragsbausteine.REISE_TYP):
            blocks, fields, defaults = vertragsbausteine.vertragskatalog(typ, self._library())
            if typ == vertragsbausteine.REISE_TYP:
                groups.insert(0, {"key":"reisevertrag","label":"Reisevertrag",
                                  "fields":[{"key":f"custom.reise.{k}", "label":v} for k,v in fields.items()]})
                preview["custom"].update(vertrags_demo.reise_beispielwerte())
            authoring = {"template_id":self.template_id, "reise":typ == vertragsbausteine.REISE_TYP,
                         "bausteine":[{"key":b.key,"label":b.titel,"text":b.text,"default":b.key in defaults} for b in blocks],
                         "felder":[{"key":k,"label":v} for k,v in fields.items()]}
        return {"groups":groups, "preview":preview, "vertrag":authoring,
                "hint":"Blatt und PDF zeigen Beispieldaten. Gespeichert werden ausschließlich dynamische Felder."}

    def fields(self):
        return self.field_context()["groups"]

    def contract_draft(self, bausteine, felder, ersetzen=False, modern=False):
        typ = self.meta.get("dokumenttyp")
        if self.scope != "templates" or typ not in (vertrags_demo.TYP, vertragsbausteine.REISE_TYP):
            raise ValueError("Keine Vertragsvorlage ausgewählt.")
        if modern:
            if not ersetzen:
                raise ValueError("Der moderne Aufbau ersetzt den Vertragstext.")
            return {"template_id":self.template_id, **vertrags_demo.modernes_layout(reise=typ == vertragsbausteine.REISE_TYP)}
        return {"template_id":self.template_id,
                "story":vertragsbausteine.designer_entwurf(typ,self._library(),list(bausteine),list(felder),ersetzen=ersetzen)}

    def registry(self):
        result = copy.deepcopy(registry(self.spec.get("styles",{})))
        # Kein dynamisch ausführbarer Python-Code – auch importierte Vorlagen nicht blind ausführen.
        for zone in ("elements", "decorations"):
            result[zone] = [e for e in result[zone] if e["type"] not in BLOCKED_ELEMENTS]
            for elem in result[zone]:
                elem["props"] = [p for p in elem["props"] if p["key"] not in ("python","expression","imports")]
        if self.mode in ("template", "output"):
            for element in result["elements"]:
                if element["type"] == "image":
                    element["props"].append({"key":"sortwareImageId", "label":"Sortware-Bild-ID","type":"text","default":"",
                                             "group":"Sortware-Daten"})
                if element["type"].startswith("chart_"):
                    element["props"].insert(0, {"key":"sortwareChartSource","label":"Diagrammdaten","type":"select","default":"",
                        "group":"Sortware-Daten","options":[{"value":"","label":"Feste Werte"},
                          {"value":"positionen.menge","label":"Menge je Belegposition"},
                          {"value":"positionen.gesamt","label":"Umsatz je Belegposition"},
                          {"value":"positionen.preis","label":"Einzelpreis je Belegposition"}]})
                if element["type"] == "table":
                    element["props"].extend([
                        {"key":"sortwareRows","label":"Sortware-Datenquelle","type":"select","default":"","options":[
                            {"value":"","label":"Statische Tabelle"},{"value":"positionen","label":"Belegpositionen (automatisch)"}],
                         "group":"Sortware-Daten"},
                        {"key":"sortwareColumns","label":"Spalten (Feld:Titel; …)","type":"text",
                         "default":"name:Artikel;menge:Menge;preis:Preis;gesamt:Gesamt","group":"Sortware-Daten"}])
        return result

    def preview_spec(self, spec):
        spec = _check(spec)
        if spec.get("output_format"):
            ctx = sortware_bindings.beispieldaten()
            ctx["beleg"]["_word_record"] = {"ausgabe":{**spec["output_format"],"format_spec":spec}}
            return _check_positions(sortware_bindings.bind_spec(output_formats.preview_document(spec),ctx))
        if self.mode == "template":
            context = self.field_context()["preview"]
            if spec.get('_sortware_reiseplanung_template'):
                context['beleg']['_word_record'] = {'typ':'Reiseplanung','formular_werte': {
                    'reise.ziel':'Straßburg','reise.beginn':'2027-04-16','reise.ende':'2027-04-18',
                    'reise.reisende':'2','hotel1.name':'Hotel Musterufer','hotel1.gesamtpreis':'258 EUR',
                    'leistung1.art':'Zug','leistung1.titel':'Anreise mit der Bahn',
                }}
            return _check_positions(sortware_bindings.bind_spec(spec, context))
        return spec

    def render_pdf(self, spec):
        return render_pdf(load_spec(self.preview_spec(spec)), ensure_page=True)

    def render_preview(self, spec):
        """The actual PDF and its real drawn element/cell rectangles together."""
        pdf, geometry, _ = self.render_bound_preview(spec)
        return pdf, geometry

    def render_bound_preview(self, spec):
        """One binding snapshot for PDF, geometry and the canvas hit test."""
        bound = self.preview_spec(spec)
        geometry = []
        pdf = render_pdf(load_spec(bound), geometry=geometry, ensure_page=True)
        return pdf, geometry, bound

    def validate(self, spec):
        return validate(load_spec(self.preview_spec(spec)))

    def export_code(self, spec):
        return generate_code(load_spec(_check(spec)))

    def export_docs(self, spec, format="markdown", include_code=True):
        parsed = load_spec(_check(spec))
        fmt = str(format).lower()
        if fmt in ("markdown","md"):
            return docs_markdown(parsed, include_code=include_code)
        if fmt == "json":
            return docs_bundle(parsed, include_code=include_code)
        if fmt == "both":
            return {"markdown":docs_markdown(parsed,include_code=include_code),
                    "bundle":docs_bundle(parsed,include_code=include_code)}
        raise ValueError("Format muss markdown, json oder both sein.")
