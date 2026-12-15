"""Tests für den PDF-Renderer (app.render)."""
import json
from pathlib import Path

import pytest

from app.render import render_pdf, validate
from app.spec import load_spec

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "alle_elemente.json"


def example_spec():
    return load_spec(json.loads(EXAMPLE.read_text(encoding="utf-8")))


def test_render_example_produces_pdf():
    data = render_pdf(example_spec())
    assert data[:5] == b"%PDF-"
    assert len(data) > 5000
    # Lesezeichen/Outline aus der Gliederung
    assert b"/Outlines" in data
    # Seitenkompression (FlateDecode) ist aktiv
    assert b"/FlateDecode" in data


def test_render_minimal_document():
    spec = load_spec({"story": [{"type": "paragraph", "props": {"text": "Hallo"}}]})
    data = render_pdf(spec)
    assert data[:5] == b"%PDF-"


def test_page_count_grows_with_breaks():
    story = [{"type": "paragraph", "props": {"text": "Seite eins"}}]
    one = render_pdf(load_spec({"story": story}))
    two = render_pdf(load_spec({"story": story + [{"type": "page_break"},
                                                  {"type": "paragraph",
                                                   "props": {"text": "Seite zwei"}}]}))
    assert len(two) > len(one)


def test_validate_clean_example():
    assert validate(example_spec()) == []


def test_validate_flags_static_page_placeholder():
    """{page} ist in statischem Fließtext nicht auflösbar – das meldet validate()."""
    spec = load_spec({"story": [{"type": "paragraph",
                                 "props": {"text": "Seite {page}"}}]})
    warnings = validate(spec)
    assert warnings and any("{page}" in w for w in warnings)


def test_validate_warns_on_unknown_style_reference():
    spec = load_spec({"story": [{"type": "paragraph",
                                 "props": {"text": "x", "style": "GibtsNicht"}}]})
    warnings = validate(spec)
    assert warnings


def test_encrypted_build():
    spec = load_spec({
        "build": {"user_password": "geheim", "owner_password": "besitzer"},
        "story": [{"type": "paragraph", "props": {"text": "Geheim"}}],
    })
    data = render_pdf(spec)
    assert b"/Encrypt" in data


def test_validate_warns_on_empty_document():
    spec = load_spec({})
    warnings = validate(spec)
    assert any("keine Elemente" in w for w in warnings)
    assert render_pdf(spec)[:5] == b"%PDF-"
