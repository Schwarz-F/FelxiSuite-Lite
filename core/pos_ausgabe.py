"""Ausgabetyp-Snapshot für neue POS-Belege ohne Qt-Abhängigkeit."""
from pathlib import Path


def ausgabe_fuer_pos(typ):
    from core.doktypen import doktyp
    cfg = doktyp(typ)
    if cfg.get("bon_only") or cfg.get("pdf_engine") == "word":
        return {}
    ident = cfg.get("ausgabetyp_standard")
    if ident is None:
        try:
            from settings import load_settings
            ident = load_settings(include_secrets=False).get("ausgabe_vorbelegung", "Digital")
        except Exception:
            ident = "Digital"
    if ident in ("Digital", "digital", ""):
        return {"art": "digital"}
    try:
        from core.storage import data_dir
        from integrations.reportlab_designer.vendor.output_formats import Ausgabetypen, output_choice
        library = Ausgabetypen(Path(data_dir()) / "vorlagen" / "ausgabetypen")
        library.defaults()
        for meta in library.liste():
            if ident in (meta["id"], meta["name"]):
                return output_choice(library.hole(meta["id"]))
    except (OSError, ValueError, KeyError):
        pass  # Kein Totalausfall des POS bei defekter Ausgabetyp-Bibliothek.
    # Standard-Briefoptionen aus der alten, globalen Combo nicht verlieren.
    if isinstance(ident, str) and ident.startswith("Brief ("):
        import re
        key = "din-lang"
        m = re.search(r"\b(C6/5|C5|C4|DIN lang)\b", ident, re.I)
        if m:
            key = {"c6/5": "c6-5", "c5": "c5", "c4": "c4",
                   "din lang": "din-lang"}.get(m.group(1).lower(), "din-lang")
        if "ohne Fenster" in ident:
            key = "ohne-fenster"
        return {"art": "brief", "umschlag": key}
    return {"art": "digital"}
