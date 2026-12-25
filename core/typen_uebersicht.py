"""Gemeinsame *Ansicht* auf Dokument- und Auftragstypen.

Die zwei bestehenden Registries bleiben getrennt und migrationskompatibel.
"""
from core.doktypen import load_doktypen
from core.auftragstypen import load_auftragstypen


def typenzeilen(filter_typ="alle", suche=""):
    filter_typ = str(filter_typ or "alle").lower()
    suche = str(suche or "").casefold().strip()
    zeilen = []
    if filter_typ in ("alle", "dokument", "vertrag"):
        for name, cfg in load_doktypen().items():
            art = "vertrag" if cfg.get("art") == "vertrag" else "dokument"
            if filter_typ in ("alle", "dokument") or filter_typ == art:
                zeilen.append({"name": name, "kategorie": "dokument", "art": art, "cfg": cfg})
    if filter_typ in ("alle", "auftrag"):
        gespeicherte = load_auftragstypen()
        try:
            from settings import load_settings
            from core.auftragstypen import auftragsart_cfg
            for name in load_settings().get("auftragsarten") or []:
                if name not in gespeicherte:
                    # Alte Auftragstypen können bisher ausschließlich in
                    # settings['auftragsarten'] gespeichert worden sein.
                    gespeicherte[name] = {"pdf_titel": name}
        except (OSError, ValueError, TypeError, ImportError):
            pass
        for name, cfg in gespeicherte.items():
            zeilen.append({"name": name, "kategorie": "auftrag", "art": "auftrag", "cfg": cfg})
    if suche:
        zeilen = [z for z in zeilen if suche in z["name"].casefold()
                  or suche in str(z["cfg"].get("pdf_titel", "")).casefold()]
    return sorted(zeilen, key=lambda z: (z["name"].casefold(), z["kategorie"]))
