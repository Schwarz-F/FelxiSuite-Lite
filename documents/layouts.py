"""Verzeichnis und Registrierung eingebauter sowie eigener DOCX-Layouts."""
import os
import json
import re
import shutil

import core.storage as _S


def _data_dir():
    return getattr(_S, "DATA_DIR")


VORLAGEN_PATH = os.path.join(_data_dir(), "word_layouts.json")
_SYSTEM_VORLAGEN = os.path.join(os.path.dirname(__file__), "templates")

# Bekannte Vorlagen mit Beschreibung (Anzeige im Vorlagen-Tab)
KNOWN_VORLAGEN = {
    "reiseplanung": "Reiseplanung mit Hoteloptionen",
    "standard":    "Standarddokument",
    "rechnung_kompakt": "Rechnung",
    "lieferschein": "Lieferschein",
    "gutschein":   "Gutschein",
    "quittung":    "Quittung / Spendenquittung",
    "brief":       "Brief / Bestellbestätigung / Mahnung",
    "uebersicht":  "Bestellungsübersicht",
    "auftrag":     "Auftragsdokument",
    "abonnement":  "Abonnement",
    "abbruch":     "Abbruchbericht",
    "angebot":     "Angebot",
    "reisekostenabrechnung": "Reisekostenabrechnung (Systemvorlage)",
}

# Stabile Schlüssel bleiben technisch unverändert. Nur die UI-Namen werden
# vereinheitlicht (Engine und Status werden separat angezeigt).
_VORLAGEN_ANZEIGENAMEN = {
    "reiseplanung": "Reiseplanung – Hotelvergleich",
    "standard": "Standardbeleg",
    "rechnung_kompakt": "Rechnung",
    "lieferschein": "Lieferschein",
    "gutschein": "Gutschein",
    "quittung": "Quittung / Spendenquittung",
    "brief": "Brief / Mahnung / Bestellbestätigung",
    "uebersicht": "Bestellung (Übersicht)",
    "auftrag": "Auftrag",
    "abonnement": "Abonnement",
    "abbruch": "Abbruchbericht",
    "angebot": "Angebot",
    "reisekostenabrechnung": "Reisekostenabrechnung",
}


def vorlagen_anzeigename(key, fallback=None):
    """Lesbare Beschriftung unabhängig vom stabilen Layoutschlüssel."""
    return _VORLAGEN_ANZEIGENAMEN.get(str(key), fallback if fallback is not None else str(key))


def registrierte_vorlagen(engine="word"):
    """Nur tatsächlich vorhandene/unterstützte Vorlagen anbieten.

    Alle Pfade bleiben intern; die Oberfläche arbeitet ausschließlich mit
    stabilen Schlüsseln. Die DOCX-Liste umfasst auch importierte Vorlagen.
    ReportLab bietet die eingebauten Renderer an (keine erfundenen Layouts).
    """
    engine = str(engine or "word").lower()
    if engine == "reportlab":
        layouts = registrierte_vorlagen("word")
        from services.docx_reportlab_import import layout_registry
        layouts.update({key: ("Import: " + str(val.get("titel") or key))
                        for key, val in layout_registry().items()})
        return layouts
    namen = {key: vorlagen_anzeigename(key, title) for key, title in KNOWN_VORLAGEN.items()
             if word_template_path(key)}
    for name in load_overrides():
        if name not in namen and word_template_path(name):
            namen[name] = name
    return namen


def word_vorlage_importieren(pfad, name):
    """Importierte DOCX-Vorlage zentral im aktiven Datenprofil registrieren.

    Der Quellpfad wird niemals in einer Dokumenttyp-Konfiguration gespeichert.
    """
    from pathlib import Path
    import zipfile
    name = str(name).strip()
    if not name or len(name) > 80 or name in KNOWN_VORLAGEN:
        raise ValueError("Bitte einen neuen, eindeutigen Vorlagennamen angeben.")
    safe = re.sub(r"[^\w-]+", "_", name, flags=re.UNICODE).strip("_")
    if not safe or word_template_path(safe) or safe in load_overrides():
        raise ValueError("Eine Vorlage mit diesem Namen existiert bereits.")
    src = Path(pfad).resolve(strict=True)
    if not src.is_file() or src.suffix.lower() != ".docx":
        raise ValueError("Nur bestehende DOCX-Dateien können importiert werden.")
    with zipfile.ZipFile(src) as archive:
        if "word/document.xml" not in archive.namelist():
            raise ValueError("Die Datei ist keine gültige Word-Vorlage.")
    target_dir = Path(_data_dir()) / "word_templates" / "layouts"
    target_dir.mkdir(parents=True, exist_ok=True)
    ziel = target_dir / (safe + ".docx")
    # Exklusiv erstellen: keine bestehende Vorlage still überschreiben.
    with src.open("rb") as infile, ziel.open("xb") as outfile:
        shutil.copyfileobj(infile, outfile)
    try:
        registry = load_overrides()
        registry[safe] = design_fuer("standard")
        save_overrides(registry)
    except Exception:
        ziel.unlink(missing_ok=True)
        raise
    return safe


UMSCHLAGE = {
    "din-lang": {"label": "DIN lang (Fenster links)", "top": 45.0,
                 "h": 40.0, "rueckzeile": False},
    "c6-5": {"label": "C6/5 (Fenster oben)", "top": 50.0,
             "h": 40.0, "rueckzeile": False},
    "c5": {"label": "C5 (Fenster oben)", "top": 55.0,
           "h": 45.0, "rueckzeile": True},
    "c4": {"label": "C4 (Fenster oben)", "top": 55.0,
           "h": 45.0, "rueckzeile": True},
    "ohne-fenster": {"label": "Brief ohne Fenster (Etikett)",
                     "top": 0.0, "h": 0.0, "rueckzeile": False,
                     "fenster": False},
}


def word_template_path(name):
    """DOCX-Datei einer System- oder eigenen Word-Vorlage."""
    if not name:
        name = "standard"
    safe = re.sub(r"[^\w-]+", "_", str(name), flags=re.UNICODE).strip("_")
    benutzer_dir = os.path.join(_data_dir(), "word_templates", "layouts")
    benutzer = os.path.join(benutzer_dir, safe + ".docx")
    if os.path.isfile(benutzer):
        if name == 'rechnung_kompakt':
            # Refresh only byte-identical copies of the old built-in compact
            # invoice. Custom user templates must never be overwritten.
            import hashlib
            from pathlib import Path
            previous = {
                'cc71424a6f9f9e537a3187c8e1bd6b3bb08b9c49d88802bf05ef23512f0eb50f',
            }
            if hashlib.sha256(Path(benutzer).read_bytes()).hexdigest() in previous:
                shutil.copy2(benutzer, benutzer + '.abstand-alt.bak')
                shutil.copyfile(os.path.join(_SYSTEM_VORLAGEN, safe + '.docx'), benutzer)
        if name == 'reiseplanung':
            # Upgrade only a byte-identical copy of the previous built-in.
            # Individually designed copies retain their own layout.
            import hashlib
            from pathlib import Path
            previous_versions = {
                '33b5b6e1dd133e0a8e3f8b668ee1383463b64cf927bca64cd991b643e3c4371f',
                # R75/R76: first travel proposal with prose hotel blocks.
                '1f536d0975ca6c11da79620292a02556b6e394b62217a33def44341e5b6444be',
            }
            if hashlib.sha256(Path(benutzer).read_bytes()).hexdigest() in previous_versions:
                shutil.copy2(benutzer, benutzer + '.reisevergleich-alt.bak')
                shutil.copyfile(os.path.join(_SYSTEM_VORLAGEN, safe + '.docx'), benutzer)
        return benutzer
    system = os.path.join(_SYSTEM_VORLAGEN, safe + ".docx")
    return system if name in KNOWN_VORLAGEN and os.path.isfile(system) else ""


def bearbeitbare_word_vorlage(name):
    """Sicherstellen, dass eine Vorlage im Benutzer-Datenordner editierbar ist."""
    pfad = word_template_path(name)
    if not pfad:
        raise FileNotFoundError(f"DOCX-Vorlage '{name}' fehlt")
    benutzer_dir = os.path.join(_data_dir(), "word_templates", "layouts")
    if os.path.dirname(os.path.abspath(pfad)) != os.path.abspath(benutzer_dir):
        os.makedirs(benutzer_dir, exist_ok=True)
        safe = re.sub(r"[^\w-]+", "_", str(name), flags=re.UNICODE).strip("_")
        ziel = os.path.join(benutzer_dir, safe + ".docx")
        shutil.copyfile(pfad, ziel)
        return ziel
    return pfad


def load_overrides():
    data_dir = _data_dir()
    pfad = os.path.join(data_dir, "word_layouts.json")
    legacy_pfad = os.path.join(data_dir, "pdf_vorlagen.json")
    migrieren = False
    if not _S.document_exists(pfad) and _S.document_exists(legacy_pfad):
        pfad = legacy_pfad
        migrieren = True
    if _S.document_exists(pfad):
        try:
            data = _S.load_document(pfad, {})
            if isinstance(data, dict):
                if migrieren:
                    # Alte eigene Designs werden zu editierbaren DOCX-Kopien.
                    for name in data:
                        if name in KNOWN_VORLAGEN:
                            continue
                        safe = re.sub(r"[^\w-]+", "_", str(name),
                                      flags=re.UNICODE).strip("_")
                        benutzer = os.path.join(data_dir, "word_templates", "layouts")
                        ziel = os.path.join(benutzer,
                                            safe + ".docx")
                        if not os.path.exists(ziel):
                            quelle = os.path.join(_SYSTEM_VORLAGEN,
                                                  "standard.docx")
                            if os.path.isfile(quelle):
                                os.makedirs(benutzer,
                                            exist_ok=True)
                                shutil.copyfile(quelle, ziel)
                    save_overrides(data)
                return data
        except Exception:
            pass
    return {}


def save_overrides(data):
    data_dir = _data_dir()
    os.makedirs(data_dir, exist_ok=True)
    _S.save_document(os.path.join(data_dir, "word_layouts.json"), data)


def design_fuer(name=None):
    """Design-Dict für eine Vorlage: globale Werte + Overrides der
    Vorlage. Ohne Namen (oder unbekannt) das globale Design. Ein
    aktives scoped_design-Override (Live-Vorschau) hat Vorrang."""
    from documents.settings import load_design
    d = load_design()
    if name:
        ov = load_overrides().get(name)
        if isinstance(ov, dict):
            d.update(ov)
    scoped = _scoped_fuer(name)
    if scoped:
        d.update(scoped)
    return d


# ---- Scoped Override (Live-Vorschau im Word-Layout-Editor) ----------------
_SCOPED = None


class scoped_design:
    """Context-Manager: innerhalb des Blocks liefert design_fuer(name)
    das mit 'override' gemergte Design – die DOCX-Builder verwenden
    damit z. B. die ungespeicherten Formularwerte der Live-Vorschau,
    ohne etwas auf Disk zu schreiben."""

    def __init__(self, name, override):
        self._name = name
        self._ov = dict(override or {})

    def __enter__(self):
        global _SCOPED
        _SCOPED = (self._name, self._ov)
        return self

    def __exit__(self, *exc):
        global _SCOPED
        _SCOPED = None
        return False


def _scoped_fuer(name):
    """Intern: aktives Scoped-Override für 'name' (oder None)."""
    if _SCOPED is None:
        return None
    scope_name, ov = _SCOPED
    return ov if (scope_name is None or scope_name == name) else None


def reset_vorlage(name):
    data = load_overrides()
    data.pop(name, None)
    save_overrides(data)


def neue_vorlage(name, basis="standard"):
    """Eigene bearbeitbare DOCX-Kopie eines bestehenden Word-Layouts."""
    data = load_overrides()
    if name in KNOWN_VORLAGEN or name in data or word_template_path(name):
        raise ValueError("Existiert bereits")
    quelle = word_template_path(basis)
    if not quelle:
        raise FileNotFoundError(f"DOCX-Vorlage '{basis}' fehlt")
    os.makedirs(os.path.join(_data_dir(), "word_templates", "layouts"), exist_ok=True)
    safe = re.sub(r"[^\w-]+", "_", str(name), flags=re.UNICODE).strip("_")
    shutil.copyfile(quelle, os.path.join(_data_dir(), "word_templates",
                                         "layouts",
                                         safe + ".docx"))
    data[name] = design_fuer(basis)
    save_overrides(data)


def eigene_vorlage_entfernen(name):
    """Benutzerdefinierte DOCX-Vorlage samt Design-Override löschen."""
    if name in KNOWN_VORLAGEN:
        raise ValueError("System-Vorlagen können nicht gelöscht werden")
    p = word_template_path(name)
    if p:
        os.remove(p)
    data = load_overrides()
    data.pop(name, None)
    save_overrides(data)


def system_vorlage_zuruecksetzen(name):
    """Eigene Änderungen an einem eingebauten DOCX-Layout verwerfen."""
    if name not in KNOWN_VORLAGEN:
        return
    safe = re.sub(r"[^\w-]+", "_", str(name), flags=re.UNICODE).strip("_")
    p = os.path.join(_data_dir(), "word_templates", "layouts",
                     safe + ".docx")
    if os.path.isfile(p):
        os.remove(p)
