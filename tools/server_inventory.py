"""Source-only inventory of legacy persistence and external effects.

Never imports application modules or reads profile data. This report is a
migration checklist, not proof that all runtime accesses were discovered.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_ROOTS = ("application", "core", "domain", "documents", "integrations", "pdfs",
             "pos", "repositories", "services", "tabs", "ui", "wws")
TOP_LEVEL = ("app.py", "main.py", "personal.py", "reports.py", "settings.py",
             "warenwirtschaft.py", "ww_lieferanten.py", "ww_ribbon_dialoge.py")
EXCLUDED = {"__pycache__", "tests", "node_modules", ".venv", "venv", "vendor"}
LEGACY = ("core.storage", "core.database", "core.record_operations", "core.normalized_store",
          "core.relational_store", "core.compact_store", "core.domain_store")
EXTERNAL = ("keyring", "smtplib", "imaplib", "httpx", "requests", "subprocess",
            "webbrowser", "socket", "ldap3", "win32com", "core.mailer", "core.sumup",
            "core.github_updates", "services.aerion_local")
WRITERS = ("save", "set_", "setze_", "schreib", "write", "delete", "remove", "append",
           "insert", "update", "ersetze", "entferne", "speicher", "reservier", "next_",
           "transaction", "commit", "execute", "loesch", "persist")
FS = {"open", "write_text", "write_bytes", "unlink", "rename", "replace", "rmdir",
      "mkdir", "makedirs", "rmtree", "copy", "copy2", "copyfile", "move", "touch"}
SCHEDULE = {"QTimer", "singleShot", "startTimer", "timeout.connect"}

def _qualified(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _qualified(node.value) + "." + node.attr
    return ""

def _sources(root):
    for name in TOP_LEVEL:
        file = root / name
        if file.is_file():
            yield file
    for dirname in APP_ROOTS:
        base = root / dirname
        if not base.is_dir():
            continue
        for file in sorted(base.rglob("*.py")):
            if not EXCLUDED.intersection(file.relative_to(base).parts):
                yield file

def inventory(root=ROOT):
    root = Path(root)
    entries, errors = [], []
    total = 0
    for file in _sources(root):
        total += 1
        path = file.relative_to(root).as_posix()
        try:
            tree = ast.parse(file.read_text(encoding="utf-8-sig"), filename=path)
        except (UnicodeError, SyntaxError, OSError) as exc:
            errors.append({"file": path, "error": type(exc).__name__})
            continue
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for imported in node.names:
                    aliases[imported.asname or imported.name.split(".")[0]] = (
                        imported.name if imported.asname else imported.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                for imported in node.names:
                    if imported.name != "*":
                        aliases[imported.asname or imported.name] = node.module + "." + imported.name
                    elif node.module.startswith(LEGACY):
                        entries.append({"file": path, "line": node.lineno,
                                        "category": "dynamic_review", "symbol": node.module + ".*"})
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            raw = _qualified(node.func)
            if not raw:
                continue
            head, sep, tail = raw.partition(".")
            name = aliases.get(head, head) + (sep + tail if sep else "")
            base = name.rsplit(".", 1)[-1]
            category = None
            if name.startswith(LEGACY):
                category = "legacy_write_or_tx" if base.lower().startswith(WRITERS) else "legacy_read_or_review"
            elif name.startswith(EXTERNAL):
                category = "external_effect_review"
            elif base in FS:
                category = "filesystem_review"
            elif base in SCHEDULE or name.endswith(".timeout.connect"):
                category = "scheduler_review"
            elif base in {"getattr", "__import__", "import_module"} and (
                any(_qualified(arg).split(".")[0] in aliases and
                    aliases[_qualified(arg).split(".")[0]].startswith(LEGACY)
                    for arg in node.args)):
                category = "dynamic_review"
            elif base in {"execute", "executemany", "executescript"}:
                category = "sql_or_execution_review"
            if category:
                entries.append({"file": path, "line": node.lineno,
                                "category": category, "symbol": name})
    entries.sort(key=lambda e: (e["file"],e["line"],e["category"],e["symbol"]))
    return {"files_parsed": total-len(errors), "parse_errors": errors,
            "counts": dict(sorted(Counter(e["category"] for e in entries).items())),
            "entries": entries,
            "limitations": ["Static candidates; aliases shadowing, runtime dispatch, native subprocesses and callbacks require manual review.",
                           "Vendor code, tests, historical archive and installed dependencies not scanned.",
                           "A listed candidate is not automatically a writer; names such as open/replace/execute require review."]}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Explicit path for JSON report (source metadata only)")
    args = parser.parse_args(argv)
    result = inventory()
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k != "entries"}, ensure_ascii=False))
    return int(bool(result["parse_errors"]))

if __name__ == "__main__":
    raise SystemExit(main())
