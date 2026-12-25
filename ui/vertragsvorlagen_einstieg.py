"""Gemeinsamer Einstieg in Firmenvorlagen aus Aufträgen und Dokumenttypen."""
from PySide6.QtWidgets import QInputDialog, QMessageBox

DIENST = "Dienstleistungsvertrag"
REISE = "Reisevertrag"


def reportlab_vertragsvorlage_oeffnen(app, profil, parent, *, typ=None):
    """Öffnet ausschließlich eine Firmenvorlage, keine bereits ausgegebene PDF-Fassung."""
    session = getattr(app, "session", None)
    if session is not None and not session.darf("akt_vertraege_vorlage"):
        return False
    if not profil:
        QMessageBox.information(parent, "Vertragsvorlage", "Bitte zuerst ein Unternehmen auswählen.")
        return False
    if typ not in (DIENST, REISE):
        firma = profil["profil_name"]
        typ, ok = QInputDialog.getItem(parent, "Vertragslayout in ReportLab",
                                      f"Vorlage für {firma}", (DIENST, REISE), 0, False)
        if not ok or typ not in (DIENST, REISE):
            return False
    from integrations.reportlab_designer.launcher import starten
    from services import vertragsakte
    try:
        aufloesen = vertragsakte.reisevorlage_fuer if typ == REISE else vertragsakte.vorlage_fuer
        bibliothek, vorlage = aufloesen(profil, anlegen=True)
        starten(vorlage["meta"]["id"], bibliothek.root)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        QMessageBox.warning(parent, "Vertragslayout in ReportLab", str(exc))
        return False
    return True
