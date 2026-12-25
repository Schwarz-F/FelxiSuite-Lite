"""Historischer python -m desktop Aufruf; leitet zur nativen Anwendung."""
import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[4]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))
from integrations.reportlab_designer.native.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
