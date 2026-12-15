"""Tests für Einheiten, Positionen und das Dokument-Spec."""
import pytest

from app.spec import (SpecError, DocumentSpec, eval_position, load_spec,
                      page_size_points, parse_length, parse_length_list,
                      parse_number, substitute, substitution_context)


def test_parse_length_units():
    assert parse_length(12) == 12.0
    assert parse_length("12pt") == 12.0
    assert round(parse_length("10mm"), 2) == 28.35
    assert round(parse_length("1cm"), 1) == 28.3
    assert parse_length("1in") == 72.0
    assert parse_length("", 7) == 7
    with pytest.raises(SpecError):
        parse_length("zwölf mm")


def test_parse_number_german():
    assert parse_number("12,5") == 12.5
    assert parse_number("1.234,5") == 1234.5
    assert parse_number(3) == 3.0
    with pytest.raises(SpecError):
        parse_number("viertel")


def test_parse_length_list():
    assert parse_length_list("80mm; 30mm; 40mm") == pytest.approx(
        [226.77, 85.04, 113.39], abs=0.01)
    assert parse_length_list([10, "5mm"]) == pytest.approx([10.0, 14.17], abs=0.01)


def test_page_sizes():
    w, h = page_size_points("A4")
    assert (round(w), round(h)) == (595, 842)
    w, h = page_size_points("A4", "landscape")
    assert (round(w), round(h)) == (842, 595)
    with pytest.raises(SpecError):
        page_size_points("A99")


def test_eval_position_with_placeholders_and_units():
    ctx = substitution_context(load_spec({}), page=3, pages=9,
                               width=595, height=842)
    assert eval_position(12, ctx) == 12.0
    assert eval_position("10mm", ctx) == pytest.approx(28.35, abs=0.01)
    assert eval_position("{page_h} - 12mm", ctx) == pytest.approx(
        842 - 12 * 2.8346456693, abs=.01)
    assert eval_position("({page_w} - 60mm) / 2", ctx) > 0
    assert eval_position(None, ctx) == 0.0
    with pytest.raises(SpecError):
        eval_position("{page_h} -", ctx)


def test_substitute_placeholders():
    spec = load_spec({"meta": {"title": "Bericht"}})
    ctx = substitution_context(spec, page=2, pages=7)
    assert substitute("Seite {page} von {pages}", ctx) == "Seite 2 von 7"
    assert substitute("{title}", ctx) == "Bericht"
    assert substitute("{unbekannt}", ctx) == "{unbekannt}"
    assert substitute("statischer Text", ctx) == "statischer Text"


def test_unknown_element_type_rejected():
    with pytest.raises(SpecError):
        load_spec({"story": [{"type": "gibtEsNicht"}]})


def test_ids_are_assigned():
    spec = load_spec({"story": [{"type": "paragraph"}, {"type": "heading"}]})
    ids = [n.id for n in spec.story]
    assert all(ids) and len(set(ids)) == 2


def test_json_schema_roundtrip():
    from app.spec import json_schema
    schema = json_schema()
    assert schema["title"] == "DocumentSpec"
    assert "story" in schema["properties"]
    assert "page" in schema["properties"]
