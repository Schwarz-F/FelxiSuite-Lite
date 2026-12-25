"""Kompatibler Einstieg für die separate native Designer-EXE."""
from pathlib import Path
import sys

# Quellcode-Aufrufe aus dem historischen vendor-Verzeichnis unterstützen;
# in PyInstaller werden die vollständig qualifizierten Pakete gesammelt.
if not getattr(sys, "frozen", False):
    _root = Path(__file__).resolve().parents[3]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from integrations.reportlab_designer.native.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
