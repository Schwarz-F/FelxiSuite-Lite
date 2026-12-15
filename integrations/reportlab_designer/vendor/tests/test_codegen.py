"""Tests für den Codegenerator (app.codegen) – Roundtrip gegen ReportLab."""
import json
import py_compile
import subprocess
import sys
from pathlib import Path

from app.codegen import generate_code
from app.render import render_pdf
from app.spec import load_spec

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "alle_elemente.json"


def example_spec():
    return load_spec(json.loads(EXAMPLE.read_text(encoding="utf-8")))


def test_generated_code_is_valid_python(tmp_path):
    code = generate_code(example_spec())
    target = tmp_path / "generated.py"
    target.write_text(code, encoding="utf-8")
    py_compile.compile(str(target), doraise=True)   # Syntaxfehler -> Fehler


def test_generated_script_builds_pdf(tmp_path):
    """Das erzeugte Skript muss eigenständig laufen und ein PDF schreiben."""
    spec = example_spec()
    script = tmp_path / "doc.py"
    out = tmp_path / "out.pdf"
    script.write_text(generate_code(spec), encoding="utf-8")

    proc = subprocess.run([sys.executable, str(script), str(out)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    data = out.read_bytes()
    assert data[:5] == b"%PDF-"
    # Renderer und Skript müssen dieselbe Seitenzahl liefern
    import re
    count = lambda b: len(re.findall(rb"/Type\s*/Page[^s]", b))
    assert count(data) == count(render_pdf(spec))


def test_generated_code_contains_key_ingredients():
    spec = example_spec()
    code = generate_code(spec)
    assert "def make_styles" in code
    assert "def make_story" in code
    assert "def build" in code
    assert "__main__" in code
    # Eigene Importe wandern in den Modulkopf, nicht in die Funktion
    assert "from reportlab.platypus import" in code


def test_generated_code_is_deterministic():
    code1 = generate_code(example_spec())
    code2 = generate_code(example_spec())
    assert code1 == code2


def test_hoisted_imports_land_on_module_level():
    spec = load_spec({"story": [
        {"type": "raw_flowable",
         "props": {"import": "from reportlab.platypus.flowables import FlowCutter",
                   "expression": "FlowCutter()"}},
    ]})
    code = generate_code(spec)
    head, _, tail = code.partition("def make_story")
    imp = "from reportlab.platypus.flowables import FlowCutter"
    assert imp in head
    # Im Funktionskörper darf nur der Hinweis-Kommentar stehen, kein Import –
    # sonst wäre der Name zur lokalen Variablen und andere Brücken brechen.
    executable = [l for l in tail.splitlines()
                  if l.strip().startswith(("import ", "from ")) and imp in l]
    assert executable == []
