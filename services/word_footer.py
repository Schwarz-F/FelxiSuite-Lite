"""Gemeinsame Aufteilung der Fußtext-Felder für native und Standard-DOCX."""


def footer_texte(rec):
    """(Individuelle Bemerkung, globaler Footer) ohne Verdoppelung.

    Für alte Belege wird footer_notes nur dann zerlegt, wenn kein
    ausdrückliches Bemerkungsfeld hinterlegt wurde.
    """
    bemerkung = str(rec.get("bemerkung", "") or "").strip()
    globaler_footer = str(rec.get("global_footer", "") or "").strip()
    if not bemerkung:
        kombiniert = str(rec.get("footer_notes", "") or "")
        if globaler_footer and kombiniert.rstrip().endswith(globaler_footer):
            bemerkung = kombiniert.rstrip()[:-len(globaler_footer)].strip()
        else:
            bemerkung = kombiniert.strip()
    return bemerkung, globaler_footer
