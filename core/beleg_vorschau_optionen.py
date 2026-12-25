"""Eine Quelle für Dokumenttyp-Vorschauoptionen, unabhängig von Qt.

``vorschau_pdf``/``vorschau_bon`` erlauben die Ansicht (nicht die Ausgabe).
``vorschau_standard`` wählt den Doppel-Klick-Modus, sofern verfügbar.
"""

def vorschau_optionen(record, cfg=None):
    if not isinstance(record, dict):
        record = {}
    typ = record.get("typ") or ""
    if cfg is None:
        from core.doktypen import doktyp
        cfg = doktyp("Quittung" if typ == "Kassenbon" else typ)
    cfg = cfg or {}
    from core.pos_quittung import ist_pos_bon
    if record.get("bon_only") or cfg.get("bon_only"):
        return {"pdf": False, "bon": True, "standard": "bon"}
    bon_erlaubt = cfg.get("bon_druck", True) or ist_pos_bon(record)
    if not bon_erlaubt:
        return {"pdf": True, "bon": False, "standard": "pdf"}
    pdf = bool(cfg.get("vorschau_pdf", True))
    bon = bool(cfg.get("vorschau_bon", True))
    if typ == "Kassenbon":
        # Historische Bon-Belege behalten ihre bewährte Erstansicht, soweit
        # keine andere Standardansicht ausdrücklich gespeichert wurde.
        standard = cfg.get("vorschau_standard") or "bon"
    else:
        standard = cfg.get("vorschau_standard") or ("bon" if not pdf else "pdf")
    if not (pdf or bon):
        pdf = not cfg.get("bon_only", False)
        bon = not pdf
    if standard == "bon" and not bon:
        standard = "pdf"
    elif standard == "pdf" and not pdf:
        standard = "bon"
    return {"pdf": pdf, "bon": bon, "standard": standard}


def bondruck_erlaubt(record, cfg=None):
    """Gemeinsame Grenze fuer manuellen Bondruck, Ribbon und Seitenmenue."""
    from core.pos_quittung import ist_pos_bon
    if not record:
        return False
    typ = record.get("typ", "")
    if typ == "Storno" or ist_pos_bon(record) or record.get("bon_only"):
        return True
    if cfg is None:
        from core.doktypen import doktyp
        cfg = doktyp(typ)
    return bool(cfg.get("bon_only") or cfg.get("bon_druck", True))
