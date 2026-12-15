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
    pdf = bool(cfg.get("vorschau_pdf", not cfg.get("bon_only", False)))
    bon = bool(cfg.get("vorschau_bon", cfg.get("bon_druck", True)))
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
