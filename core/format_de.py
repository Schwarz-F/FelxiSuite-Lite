"""Qt-freie deutsche Formatierungshelfer für UI, Tabellen und Exporte."""
import re

def fmt_eur(n):
    """1.191,20 € (deutsche Notation)."""
    try:
        neg = float(n) < 0
        v = abs(float(n))
    except (TypeError, ValueError):
        return "0,00 €"
    ganz, komma = f"{v:.2f}".split(".")
    ganz = re.sub(r"\B(?=(\d{3})+(?!\d))", ".", ganz)
    return ("-" if neg else "") + f"{ganz},{komma} €"

