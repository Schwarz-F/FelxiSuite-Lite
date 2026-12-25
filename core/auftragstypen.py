"""Auftragsarten-Registry – Arten für 'Neuer Auftrag' OHNE Codeänderung.

Die NAMEN der Auftragsarten liegen in settings['auftragsarten'] (Reihen-
folge wie im Editor-Auswahlfeld). Diese Registry speichert JEDER Art
ihre Konfiguration (auftragstypen.json):

- wiederkehrend   -> Intervall/Laufzeit-Ende/Abrechnungstag im Editor,
                     automatische Abo-Abrechnung beim Start
- word_layout     -> welche Word-Vorlage das Auftragsdokument nutzt
                     (uebersicht|auftrag|abonnement|standard|brief|...)
- pdf_titel       -> Titel im PDF (leer = Name der Art)
- intro_text      -> Einleitungstext im PDF
- faellig_tage    -> Zahlungsziel-Vorbelegung (None = kein Ziel)
- zahlung         -> pflicht|optional|keine
- rabatt_erlaubt, bon_druck, unterschrift, preise_anzeigen, intern
- status_neu      -> Status nach dem Erstellen

System-Arten (system=True) sind nicht löschbar, aber anpassbar.
"""
import os
import json
from copy import deepcopy

from core import storage as _S
def data_dir():
    return _S.data_dir()

DATA_DIR = os.path.join(os.path.expanduser("~"), ".beleg_generator")
PATH = os.path.join(DATA_DIR, "auftragstypen.json")

_BASIS = {"system": False, "intern": False,
          "wiederkehrend": False,          # Abo-Verhalten (Intervall etc.)
          "word_layout": "uebersicht",     # registrierte Vorlage
          "pdf_engine": "reportlab",       # ReportLab Standard, Word auswählbar
          "pdf_titel": "", "intro_text": "",
          "zahlung": "pflicht", "faellig_tage": None,
          "rabatt_erlaubt": True, "bon_druck": True,
          "unterschrift": False, "preise_anzeigen": True,
          "status_neu": "entwurf", "formular_empfaenger": True,
          "auftrag_kopffelder": {"ausgabe": True, "inhalt": True,
                                 "intervall": True, "abrechnungstag": True}}

DEFAULTS = {
    "Bestellung": {"system": True, "word_layout": "uebersicht",
                   "pdf_titel": "Bestellung", "status_neu": "entwurf"},
    "Auftrag": {"system": True, "word_layout": "auftrag",
                "pdf_titel": "Auftrag", "status_neu": "entwurf"},
    "Abonnement": {"system": True, "wiederkehrend": True,
                   "word_layout": "abonnement", "pdf_titel": "Abonnement",
                   "status_neu": "entwurf"},
}



def _voll(cfg):
    c = deepcopy(_BASIS)
    cfg = deepcopy(cfg or {})
    if "word_layout" not in cfg and "pdf_vorlage" in cfg:
        cfg["word_layout"] = cfg["pdf_vorlage"] or "uebersicht"
    cfg.pop("pdf_vorlage", None)
    c.update(cfg)
    return c


def _pfad():
    """Aktive Registry-Datei (respektiert das zentrale Datenverzeichnis
    aus core.storage — wichtig für Tests/Backups)."""
    return os.path.join(data_dir(), "auftragstypen.json")


def load_auftragstypen():
    daten = {name: _voll(cfg) for name, cfg in DEFAULTS.items()}
    pfad = _pfad()
    gespeichert = _S.load_document(pfad, {})
    if isinstance(gespeichert, dict):
        for name, cfg in gespeichert.items():
            # Ehemalige Reisauftragsarten nicht neu anbieten; gespeicherte
            # Altaufträge werden dadurch NICHT gelöscht oder umgeschrieben.
            if name in ("Reiseplanung", "Reiseauftrag"):
                continue
            from core.reiseoptionen import ergaenze_fotofelder, ergaenze_hoteloptionen_v9
            ergaenze_fotofelder(cfg)
            ergaenze_hoteloptionen_v9(cfg)
            if name in daten:
                daten[name] = _voll({**daten[name], **cfg})
            else:
                daten[name] = _voll(cfg)
    # Frühere Installationen speichern pdf_engine="word" im Profil.
    # Einmal migrieren, danach darf die Person Word erneut wählen.
    geaendert = False
    for name, cfg in daten.items():
        if not cfg.get("_reportlab_standard_v1"):
            cfg["pdf_engine"] = "reportlab"
            cfg["_reportlab_standard_v1"] = True
            geaendert = True
    if geaendert:
        save_auftragstypen(daten)
    return daten


def save_auftragstypen(daten):
    pfad = _pfad()
    _S.save_document(pfad, daten)


def auftragsart_cfg(name, arten=None):
    """Config einer Auftragsart; unbekannte Arten werden beim ersten
    Zugriff registriert (auch die aus settings['auftragsarten'])."""
    daten = load_auftragstypen()
    if name not in daten:
        daten[name] = _voll({"pdf_titel": name, "_reportlab_standard_v1": True})
        save_auftragstypen(daten)
    return daten[name]


def wiederkehrend(name):
    """Hat die Auftragsart Abo-Verhalten (Intervall, Ende,
    Abrechnungstag, automatische Rechnungen)?"""
    if not name:
        return False
    return bool(auftragsart_cfg(name).get("wiederkehrend"))


def auftrag_docx_vorlage_pfad(art):
    """Eigene Word-Datei einer Auftragsart, unabhängig vom Dokumenttyp."""
    pfad = auftragsart_cfg(art).get("docx_vorlage") or ""
    return pfad if os.path.isfile(pfad) else ""


def auftrag_docx_vorlage_setzen(art, quelle):
    """Kopiert die Vorlage dauerhaft in das aktive Datenprofil."""
    import shutil
    if not os.path.isfile(quelle) or not str(quelle).lower().endswith(".docx"):
        raise ValueError("Nur vorhandene Word-Dokumente (.docx) sind erlaubt")
    safe = "".join(c if c.isalnum() or c in "_-" else "_" for c in art)
    zielordner = os.path.join(data_dir(), "word_templates", "orders")
    os.makedirs(zielordner, exist_ok=True)
    ziel = os.path.join(zielordner, safe + ".docx")
    if os.path.abspath(quelle) != os.path.abspath(ziel):
        shutil.copyfile(quelle, ziel)
    daten = load_auftragstypen()
    if art not in daten:
        raise KeyError(art)
    daten[art]["docx_vorlage"] = ziel
    save_auftragstypen(daten)
    return ziel
