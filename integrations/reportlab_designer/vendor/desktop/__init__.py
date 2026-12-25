"""Historische Desktop-Ressourcen/Icons und Kompatibilitäts-Einstieg.

Der Start führt ausschließlich zum nativen Editor. Die Web-Shell wurde entfernt.
"""
__all__ = ["main"]


def main(argv=None) -> int:
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from integrations.reportlab_designer.native.__main__ import main as native_main
    return native_main(argv)
