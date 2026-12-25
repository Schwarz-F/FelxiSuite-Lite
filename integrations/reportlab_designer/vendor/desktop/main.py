"""Kompatibilitätseinstieg für den vollständig nativen Dokumenteditor."""
from pathlib import Path
import sys

# Auch alte Aufrufe aus dem Vendor-Verzeichnis verwenden den Projekt-Namespace.
_root = str(Path(__file__).resolve().parents[4])
if _root not in sys.path:
    sys.path.insert(0, _root)

from integrations.reportlab_designer.native.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
