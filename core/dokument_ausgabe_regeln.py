"""Gemeinsame Ausgaberegel für Dokumenttyp, Formular und PDF-Engine.

Word-Ausgaben behalten ihre eigene Gestaltung. Ausgabetypen mit ReportLab-
Briefköpfen dürfen das Rendering einer Word-Vorlage nicht überschreiben.
"""

def word_vorlage(cfg):
    cfg = cfg or {}
    return str(cfg.get('pdf_engine') or 'reportlab').lower() == 'word'


def ausgabetyp_erlaubt(cfg):
    cfg = cfg or {}
    return not cfg.get('bon_only', False) and not word_vorlage(cfg)


def formular_bereich_sichtbar(bereich, cfg):
    if bereich == 'ausgabe':
        return ausgabetyp_erlaubt(cfg)
    return True


def format_vorwahlen():
    """Ausgabetypen aus derselben versionierten Bibliothek wie im Belegeditor.

    Die alten Einträge bleiben als Legacy-Ausgaben erhalten. Die Funktion
    enthält keine Qt-Abhängigkeit und kann in jeder Formularvorschau genutzt werden.
    """
    result = ['Digital']
    try:
        from documents.layouts import UMSCHLAGE
        result.extend(f"Brief ({item['label']})" for item in UMSCHLAGE.values())
    except (ImportError, AttributeError):
        pass
    try:
        from pathlib import Path
        from core.storage import data_dir
        from integrations.reportlab_designer.vendor.output_formats import Ausgabetypen
        library = Ausgabetypen(Path(data_dir()) / 'vorlagen' / 'ausgabetypen')
        library.defaults()
        for entry in library.liste():
            name = str(entry.get('name') or '').strip()
            if name and name not in result:
                result.append(name)
    except (ImportError, OSError, ValueError, KeyError):
        # Eine beschädigte, optionale Bibliothek darf den Typen-Editor
        # nicht unbenutzbar machen; Altformate bleiben erreichbar.
        pass
    return result


def original_pdf_erlaubt(record):
    """Native Original-PDFs gehören nur zu regulären A4-Belegen."""
    record = record or {}
    typ = str(record.get("typ") or "").casefold()
    return not (record.get("kasse") or record.get("bon_only")
                or typ.startswith(("kasse","tse"))
                or typ in ("z-bon","z-bericht","kassenabschluss","kassenstorno","kassenrechnung"))
