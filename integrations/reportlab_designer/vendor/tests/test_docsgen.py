"""Tests für die KI-Dokumentation (app.docsgen)."""
import json
from pathlib import Path

from app.docsgen import BUNDLE_FORMAT, docs_bundle, docs_markdown, slugify
from app.spec import load_spec

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "alle_elemente.json"


def example_spec():
    return load_spec(json.loads(EXAMPLE.read_text(encoding="utf-8")))


def test_markdown_covers_document():
    md = docs_markdown(example_spec())
    assert md.startswith("# Dokumentation:")
    for chapter in ("## 1. Überblick", "## 5. Aufbau (Story-Baum)",
                    "## 6. Seiten-Dekorationen", "## 7. Platzhalter",
                    "## 9. JSON-Spezifikation",
                    "## 10. Element-Referenz"):
        assert chapter in md, chapter


def test_markdown_lists_every_story_element():
    spec = example_spec()
    md = docs_markdown(spec)
    for node in spec.story:
        assert f"`{node.type}`" in md


def test_markdown_contains_full_python_source():
    md = docs_markdown(example_spec())
    assert "```python" in md
    assert "def make_story" in md


def test_markdown_reports_validation_warnings():
    spec = load_spec({"story": [{"type": "paragraph",
                                 "props": {"text": "Seite {page}"}}]})
    md = docs_markdown(spec)
    assert "Hinweise der Validierung" in md
    assert "{page}" in md


def test_bundle_structure():
    bundle = docs_bundle(example_spec())
    assert bundle["format"] == BUNDLE_FORMAT
    for key in ("document", "summary", "styles", "story", "decorations",
                "warnings", "spec_json", "reference", "reference_notes",
                "json_schema", "code"):
        assert key in bundle, key
    assert bundle["summary"]["elements_total"] == 31
    assert bundle["summary"]["by_type"]["heading"] == 5
    assert bundle["document"]["page"]["size"] == "A4"
    assert bundle["warnings"] == []


def test_bundle_is_json_serialisable_and_props_documented():
    bundle = docs_bundle(example_spec())
    text = json.dumps(bundle, ensure_ascii=False)
    assert len(text) > 10000

    def find(nodes, wanted):
        for n in nodes:
            if n["type"] == wanted:
                return n
            hit = find(n["children"], wanted)
            if hit:
                return hit
        return None

    heading = find(bundle["story"], "heading")
    keys = {p["key"] for p in heading["props"]}
    assert {"text", "level"} <= keys
    text_prop = next(p for p in heading["props"] if p["key"] == "text")
    assert text_prop["label"] == "Text"
    assert text_prop["default"]  # Standardwert aus dem Katalog


def test_reference_documents_all_element_types():
    from app.registry import DECORATION_ELEMENTS, _STORY_ELEMENTS
    md = docs_markdown(example_spec())
    for e in _STORY_ELEMENTS + DECORATION_ELEMENTS:
        assert f"`{e['type']}`" in md


def test_slugify():
    assert slugify("Mein Bericht 2026") == "mein-bericht-2026"
    assert slugify("") == "dokument"
