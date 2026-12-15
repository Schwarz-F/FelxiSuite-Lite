"""Tests für die FastAPI-Schnittstelle (app.main)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "alle_elemente.json"

client = TestClient(app)


@pytest.fixture(scope="module")
def spec():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_registry_endpoint():
    r = client.get("/api/registry")
    assert r.status_code == 200
    data = r.json()
    assert data["elements"] and data["decorations"]
    assert "icons" in data and "style_props" in data
    # Katalog und Spezifikation müssen zusammenpassen
    types = {e["type"] for e in data["elements"]}
    assert {"paragraph", "table", "chart_bar", "keep_together"} <= types


def test_schema_endpoint():
    r = client.get("/api/schema")
    assert r.status_code == 200
    assert "story" in r.json()["properties"]


def test_examples_endpoint(spec):
    r = client.get("/api/examples")
    assert r.status_code == 200
    assert any(item["file"] == "alle_elemente.json" for item in r.json())
    r = client.get("/api/example", params={"file": "alle_elemente.json"})
    assert r.status_code == 200
    assert r.json()["name"] == spec["name"]


def test_example_traversal_blocked():
    r = client.get("/api/example", params={"file": "../examples/alle_elemente.json"})
    assert r.status_code == 400


def test_validate(spec):
    r = client.post("/api/validate", json={"spec": spec})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["warnings"] == []
    assert body["elements"] == 31
    assert body["pages"] == [595, 842]


def test_validate_rejects_unknown_type():
    r = client.post("/api/validate", json={"spec": {"story": [{"type": "quark"}]}})
    assert r.status_code == 422
    assert "quark" in r.json()["detail"]


def test_render_returns_pdf(spec):
    r = client.post("/api/render", json={"spec": spec})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content[:5] == b"%PDF-"
    assert int(r.headers["x-page-count"]) >= 3


def test_render_reports_errors():
    """Fachlich unmögliche Angaben werden abgelehnt, nicht still überschrieben."""
    r = client.post("/api/render", json={"spec": {"page": {"size": "A99"},
                                                  "story": [{"type": "paragraph"}]}})
    assert r.status_code == 422
    assert "A99" in r.json()["detail"]


def test_code_endpoint(spec):
    r = client.post("/api/code", json={"spec": spec})
    assert r.status_code == 200
    body = r.json()
    assert body["lines"] > 100
    assert body["file"].endswith(".py")
    assert "def make_story" in body["code"]


def test_docs_endpoint_markdown_and_json(spec):
    r = client.post("/api/docs", json={"spec": spec, "format": "both"})
    assert r.status_code == 200
    body = r.json()
    assert body["markdown"].startswith("# Dokumentation:")
    assert body["bundle"]["format"] == "reportlab-designer-docs/1.0"
    assert body["file"].endswith(".md")

    r = client.post("/api/docs", json={"spec": spec, "format": "json",
                                       "include_code": False})
    assert "bundle" in r.json()
    assert "code" not in r.json()["bundle"]


def test_docs_rejects_unknown_format(spec):
    r = client.post("/api/docs", json={"spec": spec, "format": "pdf"})
    assert r.status_code == 400


def test_index_and_static():
    r = client.get("/")
    assert r.status_code == 200
    assert "ReportLab" in r.text
    for asset in ("/static/style.css", "/static/app.js", "/static/native_editor.js", "/static/favicon.png",
                  "/static/vendor/pdfjs/pdf.min.js",
                  "/static/vendor/pdfjs/pdf.worker.min.js"):
        assert client.get(asset).status_code == 200


def test_frontend_vorschau_und_blattzoom():
    """pdf.js statt iframe-PDF-Viewer, Strg+Mausrad skaliert das Blatt."""
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")

    # Vorschau: pdf.js rendert die Seiten, der iframe bleibt Rückfall
    assert "zeigeVorschau" in js and "pdfjsLib" in js
    assert "previewPages" in js and "previewFrame" in js
    assert "/static/vendor/pdfjs/pdf.min.js" in html
    assert 'id="previewPages"' in html

    # Strg+Mausrad: nicht-passiver Wheel-Listener, sonst zoomt Chromium
    # die gesamte Seite (Seitenzoom) statt nur das Blatt zu skalieren.
    assert "addEventListener(\"wheel\"" in js
    assert "{ passive: false }" in js
    assert "ev.preventDefault()" in js
    assert "S.zoom + richtung * .1" in js
