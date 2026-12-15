"""Gemeinsame, GUI-neutrale Abläufe der Dokument-/Auftragsarten-Editoren."""


def markierten_typ_loeschen(panel, user_role):
    """Kontextmenü-Löschung inklusive Rücksetzen der Editor-Auswahl."""
    items = panel.table.selectedItems()
    if not items:
        return
    panel._edit_name = items[0].data(user_role)
    try:
        panel._loeschen()
    finally:
        if not panel._editor_dialog.isVisible():
            panel._edit_name = None


def bon_design_sicher_entfernen(name):
    """Löschen eines Typs bleibt möglich, wenn der optionale Bondesigner fehlt."""
    try:
        from ui.bon_designer import bon_design_entfernen
        bon_design_entfernen(name)
    except Exception:
        pass
