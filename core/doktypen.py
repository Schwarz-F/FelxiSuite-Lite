"""Dokumenttyp-Registry – neue Dokumenttypen OHNE Codeänderung.

Jeder Typ ist vollständig über JSON konfigurierbar:
- prefix/genus/nummernkreis  -> eigene Beleg-IDs pro Typ
- standalone/mit_auftrag     -> wo der Typ erstellt werden darf
- zahlung, faellig_tage, lagerabzug, status_neu, zaehlt_betrag,
  gilt_als_bezahlt           -> Verhalten im Editor/Storage
- word_layout, pdf_titel, intro_text, unterschrift, preise_anzeigen
                             -> DOCX-Vorlage und Anzeigeoptionen
- editor_felder             -> welche Felder im Dokument-Editor sichtbar
                              sind (positionen/text/zahlung/bemerkung/
                              pdf_optionen/adresse_email_telefon)
- bon_druck                  -> reduzierter Bon möglich
System-Typen (system=True) sind nicht löschbar, aber anpassbar.
"""
import os
import time
import json
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar

import core.storage as _S     # dynamische Datenpfade (Datenablage-Feature)


# Geteilte Helfer fuer Registry + Dokumenttyp-Editor: fuegt fehlende
# Basis-Schluessel hinzu, ohne vom Anwender gesetzte Werte zu loeschen.
def _ensure_defaults(daten):
    """Fehlende Basis-Schluessel ergaenzen (Bestand schuetzen).
    Liefert True, wenn wirklich etwas ergaenzt wurde - frueher wurde
    hier das (truthy) Dict zurueckgegeben, wodurch jeder load_doktypen-
    Aufruf einen unnoetigen Schreibvorgang ausloeste."""
    geaendert = False
    for name in list(daten):
        if not isinstance(daten[name], dict):
            continue
        voll = _voll(daten[name])
        if voll != daten[name]:
            daten[name] = voll
            geaendert = True
    return geaendert


# ------------------------------------------------------ Word-Vorlagen (.docx)
# Je Dokumenttyp kann eine selbst in Word erstellte Datei als Vorlage
# hinterlegt werden (Platzhalter: {{nummer}}, {{empfaenger.name}},
# {{item.menge}} …). Beim Erstellen wird die Vorlage gefüllt —
# 'In Word öffnen' und die PDF-Erstellung nutzen sie beide.

def _vorlagen_dir():
    return os.path.join(_data_dir(), "word_templates", "types")


def docx_vorlage_pfad(typ):
    """Gespeicherter Pfad der Word-Vorlage des Typs — '' wenn keine
    hinterlegt ist oder die Datei nicht mehr existiert."""
    import os
    p = doktyp(typ).get("docx_vorlage", "")
    if p and os.path.exists(p):
        alt_dir = os.path.join(_data_dir(), "docx_vorlagen")
        if os.path.dirname(os.path.abspath(p)) == os.path.abspath(alt_dir):
            safe = "".join(c if c.isalnum() or c in "_-" else "_"
                           for c in str(typ))
            ziel = os.path.join(_vorlagen_dir(), safe + ".docx")
            if not os.path.exists(ziel):
                import shutil
                os.makedirs(_vorlagen_dir(), exist_ok=True)
                shutil.copyfile(p, ziel)
            daten = load_doktypen()
            if typ in daten:
                daten[typ]["docx_vorlage"] = ziel
                save_doktypen(daten)
            return ziel
        return p
    if typ == "Reisekostenabrechnung" and doktyp(typ).get("word_layout") == "reisekostenabrechnung":
        # Native Word-Vorlage gehört zum global registrierten Layout.
        from documents.layouts import word_template_path
        return word_template_path("reisekostenabrechnung")
    return ""


def docx_vorlage_setzen(typ, quell_pfad):
    """Word-Vorlage (.docx) für den Typ ins Datenverzeichnis kopieren
    und in der Registry eintragen. Rückgabe: gespeicherter Pfad."""
    import os
    import shutil
    os.makedirs(_vorlagen_dir(), exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "_-" else "_"
                   for c in str(typ))
    ziel = os.path.join(_vorlagen_dir(), safe + ".docx")
    shutil.copyfile(quell_pfad, ziel)
    daten = load_doktypen()
    cfg = daten.get(typ)
    if cfg is None:
        raise KeyError(typ)
    cfg["docx_vorlage"] = ziel
    save_doktypen(daten)
    return ziel


def docx_vorlage_entfernen(typ):
    """Word-Vorlage-Zuordnung lösen (Datei bleibt auf Disk liegen)."""
    daten = load_doktypen()
    cfg = daten.get(typ)
    if cfg is None:
        return
    cfg["docx_vorlage"] = ""
    save_doktypen(daten)


# ------------------------------------------------ Ausgabe-Engine (parallel)
# Beide Wege bleiben nutzbar: 'word' baut die DOCX und konvertiert sie
# (Vollbild, Word-Roundtrip möglich), 'reportlab' rendert das PDF
# direkt ohne Word/LibreOffice. Die Wahl steckt JE Dokumenttyp — ein
# Mix ist damit möglich (Rechnung in Word, Lieferschein reportlab …).
ENGINES = (("word", "Word (DOCX → PDF)"),
           ("reportlab", "reportlab (direkt als PDF)"))
_ENGINE_LABELS = dict(ENGINES)


def pdf_engine_fuer(typ):
    """Ausgabe-Engine eines Typs: 'word' (Standard) oder 'reportlab'."""
    engine = str(doktyp(typ).get("pdf_engine") or "reportlab").lower()
    return "reportlab" if engine.startswith("reportlab") else "word"


def pdf_engine_setzen(typ, engine):
    """Ausgabe-Engine für einen Typ speichern ('word'|'reportlab')."""
    engine = "reportlab" if str(engine).lower().startswith("reportlab") \
        else "word"
    daten = load_doktypen()
    cfg = daten.get(typ)
    if cfg is None:
        raise KeyError(typ)
    cfg["pdf_engine"] = engine
    save_doktypen(daten)
    return engine


def pdf_engine_label(engine):
    """Anzeigename einer Engine ('Word (DOCX → PDF)' usw.)."""
    key = "reportlab" if str(engine or "").lower().startswith("reportlab") \
        else "word"
    return _ENGINE_LABELS[key]


def engine_fuer_layout(layout):
    """Alle Engines, die eine Layout-Vorlage aktuell verwenden — für die
    Vorlagen-Liste in 'Design & Vorlagen' (Klammer-Zusatz)."""
    aktiv = set()
    for typ in load_doktypen():
        cfg = doktyp(typ)
        if (cfg.get("word_layout") or "standard") == (layout or "standard"):
            aktiv.add(pdf_engine_fuer(typ))
    return tuple(e for e, _ in ENGINES if e in aktiv)

# Pfade dynamisch je Zugriff: folgt dem umschaltbaren Datenverzeichnis.
# doktypen.PATH / doktypen.DATA_DIR bleiben lesbar (PEP 562) UND
# patch-bar (Tests/Smoke setzen echte Modul-Attribute, die Vorrang
# vor dem dynamischen Pfad haben).
def _data_dir():
    return globals().get("DATA_DIR") or getattr(_S, "DATA_DIR")


def _path():
    return globals().get("PATH") or getattr(_S, "DOKTYPEN_PATH")


def __getattr__(name):
    if name == "PATH":
        return _path()
    if name == "DATA_DIR":
        return _data_dir()
    raise AttributeError(f"modul 'doktypen' hat kein Attribut {name!r}")

_BASIS = {"system": False, "intern": False, "prefix": "X", "genus": "f",
          "nummernkreis": "zeitstempel",     # zeitstempel|fortlaufend|lieferschein|gutschein
          "standalone": True, "mit_auftrag": True,
          "zahlung": "optional",             # pflicht|optional|keine
          "faellig_tage": None, "lagerabzug": False,
          "zaehlt_betrag": True, "gilt_als_bezahlt": False,
          "status_neu": "ausgestellt",
          "word_layout": "standard",       # Schlüssel der DOCX-Vorlage
          "pdf_titel": "", "intro_text": "",
          "unterschrift": False, "preise_anzeigen": True,
          "bon_druck": True,
          "email_rechnung_anlage": "normal",  # normal|xrechnung|zugferd
          "tse_erforderlich": False,       # Dokumenttyp: TSE-Signierung erforderlich (nicht bloß QR/Text)
          "bon_only": False,  # vollständig ohne DOCX/PDF, mit Formularvariablen
          "ocr_anhaenge": False,  # Nutzerbestätigung für jedes OCR-Ergebnis
          "formular_anhaenge_aktiv": True,
          "formular_pflicht_standard": [],
          "zahlungs_detail_regeln": {},
          "rabatt_erlaubt": False,           # Rabatt im Editor an/abwählbar
          "stornierbar": False,              # Stornorechnung auf diesem Typ
          "storno_bon_automatisch": False,   # Aus Sicherheitsgründen zunächst aus
          "storno_pdf_automatisch": False,   # Word-Konvertierung nur auf Wunsch
          "storno_pflicht": True,            # Vor dem Löschen Storno nötig
          "auftrag_abbruch_unterdokumente": "stornieren",  # oder behalten / entwuerfe_loeschen
          "auftrag_loeschen_unterdokumente": "behalten",    # oder entwuerfe / alle_erlaubten
          "beleg_richtung": "ausgang",       # ausgang (Debitor) | eingang (Kreditor)
          "bearbeiten_storno_pflicht": False,
          "aenderungsdokument_erstellen": False,
          "aenderungsdokument_typ": "",
          "aktiv": True,                     # Typ überhaupt freigegeben
          "gueltig_fuer": "alle",             # alle|ware|dienstleistung
          "folgetypen": [],                   # aus diesem Typ erstellbare Typen
          # Welche Felder der Dokument-Editor anbietet (Default = alle;
          # 'positionen' aus -> Freitext-Block statt Positionstabelle)
          "editor_felder": ["positionen", "text", "zahlung", "bemerkung",
                            "pdf_optionen"],
           # Hinweis: die frühere Freigabe-Checkbox 'word_bearbeitbar'
           # wurde entfernt – ob in Word gearbeitet werden kann, folgt
           # ausschließlich aus der gewählten Vorlage/Ausgabe.
           "formular_empfaenger": True, # Empfängerblock optional, Allgemein bleibt Pflicht
           "docx_vorlage": "",           # eigene Word-Datei (.docx) als Vorlage
           "pdf_engine": "reportlab"}    # ReportLab Standard; Word bleibt auswählbar

def _native_reisekosten():
    from core.formular_schema import beispiel_reisekosten
    tabs, felder = beispiel_reisekosten()
    return {"system": True, "prefix": "RK", "genus": "f",
            "pdf_titel": "Reisekostenabrechnung", "word_layout": "reisekostenabrechnung",
            "standalone": True, "mit_auftrag": True, "zahlung": "keine",
            "ocr_anhaenge": True, "_reise_formular_upgrade_v2": True,
            "zaehlt_betrag": True, "gilt_als_bezahlt": False,
            "faellig_tage": None, "status_neu": "zu bezahlen",
            "nummernkreis": "fortlaufend",
            "editor_felder": ["bemerkung"], "formular_empfaenger": False, "formular_tabs": tabs,
            "formular_felder": felder}


DEFAULTS = {
    "Dienstleistungsvertrag": {"system": True, "art": "vertrag", "prefix": "DL",
                               "standalone": False, "mit_auftrag": False,
                               "zahlung": "keine", "zaehlt_betrag": False,
                               "bon_druck": False, "pdf_titel": "Dienstleistungsvertrag",
                               "word_layout": "dienstleistungsvertrag"},
    "Rechnungskorrektur": {"system": True, "prefix": "RKOR", "intern": True,
                            "standalone": False, "mit_auftrag": False,
                            "nummernkreis": "fortlaufend", "pdf_titel": "Rechnungskorrektur",
                            "zaehlt_betrag": False, "zahlung": "keine", "lagerabzug": False,
                            "stornierbar": False, "storno_pflicht": False,
                            "status_neu": "ausgestellt", "bearbeiten_storno_pflicht": False},
    "Reisekostenabrechnung": _native_reisekosten(),
    "Rechnung": {"system": True, "prefix": "R", "zahlung": "pflicht",
                 "word_layout": "rechnung_kompakt",
                 "bearbeiten_storno_pflicht": False,
                 "aenderungsdokument_erstellen": True,
                 "aenderungsdokument_typ": "Rechnungskorrektur",
                 "faellig_tage": 14, "lagerabzug": True,
                 "status_neu": "ausstehend", "pdf_titel": "Rechnung",
                 "rabatt_erlaubt": True, "stornierbar": True,
                 "nummernkreis": "fortlaufend",
                 "folgetypen": ["Lieferschein", "Storno", "Gutschein",
                                "Mahnung"]},
    "Anforderung": {"system": True, "prefix": "A", "zahlung": "pflicht",
                    "faellig_tage": 14, "status_neu": "ausstehend",
                    "pdf_titel": "Anforderung", "rabatt_erlaubt": True,
                    "nummernkreis": "fortlaufend",
                    "folgetypen": ["Rechnung"]},
    "Sammelübersicht": {"system": True, "prefix": "SUE", "standalone": False, "pdf_engine": "reportlab",
                         "mit_auftrag": False, "zahlung": "keine", "zaehlt_betrag": False,
                         "storno_pflicht": False, "bon_druck": False, "formular_anhaenge_aktiv": False,
                         "word_layout": "uebersicht", "pdf_titel": "Sammelübersicht – keine zusätzliche Rechnung"},
    "Quittung": {"system": True, "prefix": "Q", "genus": "f",
                 "mit_auftrag": False, "zahlung": "keine",
                 "gilt_als_bezahlt": True, "word_layout": "quittung",
                 "pdf_titel": "Quittung", "unterschrift": True,
                 "editor_felder": ["text", "bemerkung", "pdf_optionen"]},
    # Kassenbon/Storno/Abbruch: sensible interne Belege — keine
    # Word-Bearbeitung (Gate je Typ, im Dokumenttypen-Tab änderbar).
    "Lieferschein": {"system": True, "prefix": "L", "genus": "m",
                     "mit_auftrag": False, "nummernkreis": "lieferschein",
                     "zahlung": "keine", "zaehlt_betrag": False,
                     "lagerabzug": False, "word_layout": "lieferschein",
                     "pdf_titel": "Lieferschein", "preise_anzeigen": False,
                     "unterschrift": True,
                     "gueltig_fuer": "ware",
                     "folgetypen": ["Rechnung"]},
    # Leistungsnachweis: das 'Lieferschein'-Äquivalent für Dienst-
    # leistungen (gleicher Aushang-Stil, eigener Titel/Präfix); Rechnung
    # wird im Workflow darauf ausgestellt.
    "Leistungsnachweis": {"system": True, "prefix": "LN", "genus": "m",
                          "mit_auftrag": False,
                          "nummernkreis": "fortlaufend",
                          "zahlung": "keine", "zaehlt_betrag": False,
                          "lagerabzug": False,
                          "word_layout": "lieferschein",
                          "pdf_titel": "Leistungsnachweis",
                          "preise_anzeigen": False, "unterschrift": True,
                          "gueltig_fuer": "dienstleistung",
                          "folgetypen": ["Rechnung"]},
    # Angebot: vorgeschaltetes Verkaufs-Dokument; die Bestellung folgt
    # per Workflow (Annahme) — das ANGEBOT wird über 'bestellung_fuer'
    # der Bestellung zugeordnet.
    "Angebot": {"system": True, "prefix": "AN", "genus": "m",
                "standalone": True, "mit_auftrag": True,
                "zahlung": "keine", "zaehlt_betrag": False,
                "nummernkreis": "fortlaufend", "word_layout": "angebot",
                "pdf_titel": "Angebot",
                "gueltig_fuer": "alle",
                "folgetypen": ["Bestellung", "Rechnung"]},
    "Gutschein": {"system": True, "prefix": "G", "genus": "m",
                  "nummernkreis": "gutschein", "word_layout": "gutschein",
                  "pdf_titel": "Gutschein"},
    # Freier Regelbrief (DIN 5008, documents/templates) — eigenständiger Typ
    # neben der Vorlage 'brief', die auch Bestellbestätigung/Mahnung
    # nutzen. Kein Zahlungsteil, Beträge optional, eigenes Präfix.
    "Brief": {"system": True, "prefix": "BR", "genus": "m",
              "zahlung": "keine", "zaehlt_betrag": False,
              "nummernkreis": "fortlaufend", "word_layout": "brief",
              "pdf_titel": "Brief", "editor_felder": ["positionen",
                                                     "text", "bemerkung",
                                                     "pdf_optionen"]},
    "Bestellbestätigung": {"system": True, "prefix": "BB",
                           "standalone": False, "zahlung": "keine",
                           "zaehlt_betrag": False, "word_layout": "brief",
                           "pdf_titel": "Bestellbestätigung",
                           "intro_text": "hiermit bestätigen wir den "
                                         "Eingang Ihres Auftrags. Die "
                                         "folgenden Positionen wurden "
                                         "erfasst:"},
    "Bestellung": {"system": True, "intern": True, "prefix": "B",
                   "word_layout": "uebersicht",
                   "pdf_titel": "Bestellungsübersicht",
                   "rabatt_erlaubt": True,
                   "folgetypen": ["Lieferschein", "Rechnung",
                                  "Bestellbestätigung"]},
    "Mahnung": {"system": True, "prefix": "MA", "genus": "f",
                "bearbeiten_storno_pflicht": True,
                "zahlung": "keine", "zaehlt_betrag": False,
                "word_layout": "brief", "pdf_titel": "Mahnung",
                "stornierbar": True,
                "intro_text": "Trotz Fälligkeit konnten wir noch keinen "
                              "vollständigen Zahlungseingang feststellen. "
                              "Bitte begleichen Sie den offenen Betrag "
                              "umgehend."},
    "Storno": {"system": True, "intern": True, "prefix": "S",
               "pdf_titel": "Stornorechnung"},
    "Abbruch": {"system": True, "intern": True, "prefix": "AB",
                "pdf_titel": "Abbruchbericht"},
}


from core.reiseplanung import reiseplanung_cfg
DEFAULTS["Reiseplanung"] = {**reiseplanung_cfg(), "prefix": "RP", "standalone": True,
                            "mit_auftrag": True, "zaehlt_betrag": False, "storno_pflicht": False}


def _voll(cfg):
    d = deepcopy(_BASIS)
    cfg = deepcopy(cfg or {})
    if "word_layout" not in cfg and "pdf_vorlage" in cfg:
        cfg["word_layout"] = cfg["pdf_vorlage"] or "standard"
    cfg.pop("pdf_vorlage", None)
    d.update(cfg)
    return d


_VERSION = 15       # Migrationen neuer Flags (rabatt_erlaubt, stornierbar,
                    # aktiv, folgetypen, nummernkreis fortlaufend,
                    # editor_felder, word_layout/editor_felder-Restaurierung,
                    # storno_pflicht, gueltig_fuer, neue Typen
                    # Angebot/Leistungsnachweis, Kassenbon nicht mehr intern;
                    # v14 entfernt die Freigabe-Checkbox 'word_bearbeitbar')


_cache = None    # (PATH, mtime_ns, size) -> geladene Registry;
                  # verhindert Disk-I/O pro Baum-Knoten (Load-Tempo).
_registry_revision = 0
# Nur fuer einen synchronen, lesenden UI-Renderdurchlauf. ContextVar vermeidet
# das Durchreichen von Registries durch dutzende unveraenderte Methoden.
_registry_snapshot = ContextVar("sortware_doktypen_snapshot", default=None)


@contextmanager
def dokumenttypen_lesesnapshot():
    """Ein Registry-Ladevorgang fuer einen zusammenhaengenden UI-Renderlauf.

    Nur fuer lesenden Code verwenden: die innerhalb dieses Kontextes von
    doktyp() gelieferten Konfigurationsobjekte werden nicht kopiert und
    duerfen NICHT veraendert werden. Ausserhalb bleibt die defensive
    Kopiersemantik von doktyp() erhalten. Save/Profilwechsel invalidieren
    selbst ein noch aktives Snapshot sofort.
    """
    daten = load_doktypen()
    token = _registry_snapshot.set((_datei_signatur(), _registry_revision, daten))
    try:
        yield
    finally:
        _registry_snapshot.reset(token)



def cache_leeren():
    """Zwischenspeicher verwerfen (nach Verzeichniswechsel/externen
    Aenderungen an dokumenttypen.json)."""
    global _cache, _registry_revision
    _cache = None
    _registry_revision += 1
    # Beim Profilwechsel niemals auf einen von älteren Tools/Tests
    # festgehaltenen Pfad zum vorherigen Datenprofil zurückgreifen.
    globals().pop("PATH", None)
    globals().pop("DATA_DIR", None)


def _datei_signatur():
    p = _path()
    # SQLite ist die einzige Datenquelle: kein Dateistempel mehr.
    # Auf Caching per Dateisignatur verzichten, damit Profil-/UI-Wechsel
    # keine veralteten Einstellungen liefern.
    return (p, None, None)


def load_doktypen():
    global _cache
    import time
    sig = _datei_signatur()
    # Kurzer In-Prozess-Lesecache: der Dokumenteditor fragt beim Aufbau
    # dieselbe Registry vielfach ab. Jede SQLite-Abfrage samt Reparatur-
    # prüfung pro Feld machte „Neues Dokument“ unnötig langsam.
    # Cache gilt nur für wenige Millisekunden derselben UI-Operation;
    # save_doktypen invalidiert ihn sofort. Profilwechsel ändert sig.
    jetzt = time.monotonic()
    if (_cache and len(_cache) == 3 and _cache[0] == sig
            and jetzt - _cache[2] < 0.35):
        return deepcopy(_cache[1])
    daten = _S.load_document(_path(), {})
    version = daten.pop("_version", None)
    # "Kassenbon" ist kein Dokumenttyp mehr. Historische Records und deren
    # Bon-Designs bleiben unverändert im Beleg-/Kassenspeicher erhalten.
    ehemaliger_kassenbon = daten.pop("Kassenbon", None)
    # Selbstheilung: System-Typen ergänzen, fehlende Felder auffüllen
    geaendert = ehemaliger_kassenbon is not None
    from core.system_dokumenttypen import kombinieren
    system_defaults = kombinieren(DEFAULTS)
    system_defaults.pop("Kassenbon", None)
    vertrag = "Dienstleistungsvertrag"
    if isinstance(daten.get(vertrag), dict) and daten[vertrag].get("art") != "vertrag":
        vorgabe = system_defaults.pop(vertrag)
        if not any(cfg.get("art") == "vertrag" and cfg.get("word_layout") == "dienstleistungsvertrag"
                   for cfg in daten.values() if isinstance(cfg, dict)):
            name, nummer = f"{vertrag} (Vertrag)", 2
            while name in daten:
                name = f"{vertrag} (Vertrag {nummer})"
                nummer += 1
            system_defaults[name] = vorgabe
    # Former separate invoice direction / amendment entries are no longer
    # selectable types. Historical records are never changed or deleted.
    former_correction = daten.pop("Änderungsrechnung", None)
    if isinstance(former_correction, dict):
        geaendert = True
        replacement = daten.setdefault(
            'Rechnungskorrektur', _voll(system_defaults['Rechnungskorrektur']))
        # Transfer user templates and custom fields without clobbering an
        # already customized replacement type. No historical record changes.
        base = _voll(system_defaults['Rechnungskorrektur'])
        for key in ('docx_vorlage', 'word_layout', 'pdf_engine', 'formular_tabs',
                    'formular_felder', 'reportlab_vorlage', 'pdf_vorlage_id'):
            previous_value = former_correction.get(key)
            if previous_value not in (None, '', [], {}):
                if replacement.get(key) in (None, '', [], {}, base.get(key)):
                    replacement[key] = deepcopy(previous_value)
        replacement.update(system=True, intern=True, aktiv=True,
                           zaehlt_betrag=False, storno_pflicht=True,
                           pdf_titel='Rechnungskorrektur')
    elif former_correction is not None:
        geaendert = True
    if daten.pop("Eingangsrechnung", None) is not None:
        geaendert = True
    # Before this change, invoice editing could generate a cancellation and
    # replacement. A formal correction is now always recorded without an
    # automatic full cancellation. Only run the forced migration once.
    invoice = daten.get("Rechnung")
    if isinstance(invoice, dict) and not invoice.get("_rechnung_kompakt_standard"):
        if invoice.get("word_layout", invoice.get("pdf_vorlage")) in (None, "", "standard"):
            invoice["word_layout"] = "rechnung_kompakt"
        invoice["_rechnung_kompakt_standard"] = True
        geaendert = True
    if isinstance(invoice, dict) and not invoice.get("_rechnungskorrektur_r81"):
        invoice.update(bearbeiten_storno_pflicht=False,
                       aenderungsdokument_erstellen=True,
                       aenderungsdokument_typ="Rechnungskorrektur",
                       _rechnungskorrektur_r81=True)
        geaendert = True
    for name, cfg in system_defaults.items():
        if name not in daten:
            daten[name] = _voll(cfg)
            geaendert = True
    for cfg in daten.values():
        if isinstance(cfg, dict) and "bearbeiten_storno_pflicht" not in cfg:
            cfg["bearbeiten_storno_pflicht"] = bool(cfg.get("stornierbar", False))
            geaendert = True
    geaendert = _ensure_defaults(daten) or geaendert
    from core.reiseoptionen import ergaenze_fotofelder, ergaenze_hoteloptionen_v9
    from core.reisezusatzleistungen import ergaenze_zusatzleistungen, ergaenze_reisegesamtpreis
    from core.reisevertrag_formular import ergaenze_vertragsformular
    for name, config in daten.items():
        if isinstance(config, dict):
            geaendert = ergaenze_fotofelder(config) or geaendert
            geaendert = ergaenze_zusatzleistungen(config) or geaendert
            geaendert = ergaenze_reisegesamtpreis(
                config, standard_reiseplanung=(name == "Reiseplanung")) or geaendert
            geaendert = ergaenze_hoteloptionen_v9(config) or geaendert
            geaendert = ergaenze_vertragsformular(config) or geaendert
    # Ein früher angelegter Reisekosten-Typ kann noch die leeren generischen
    # Standard-Tabs (Positionen/Weitere Angaben) besitzen. Nur eindeutig
    # veraltete Konfigurationen einmalig reparieren, individuelle Einstellungen
    # behalten. Die vorherige Fassung bleibt im Profil-Metadatum gesichert.
    reise_alt = daten.get("Reisekostenabrechnung")
    if isinstance(reise_alt, dict):
        from core.formular_reparatur import repariere_reisekosten_layout
        reise_neu, repariert = repariere_reisekosten_layout(reise_alt)
        if repariert:
            reise_neu["_reise_layout_vor_reparatur_v3"] = {
                "formular_tabs": reise_alt.get("formular_tabs"),
                "formular_felder": reise_alt.get("formular_felder"),
                "formular_empfaenger": reise_alt.get("formular_empfaenger"),
            }
            daten["Reisekostenabrechnung"] = reise_neu
            geaendert = True

    # Existing travel-expense forms receive the new standard fields ONCE.
    # Afterwards every field remains user-customisable (including deletion or
    # opting out of sensitive banking mappings), not forcibly re-added.
    reise = daten.get("Reisekostenabrechnung")
    if isinstance(reise, dict):
        if not reise.get("_reise_kosten_workflow_v10"):
            reise["zaehlt_betrag"] = True
            reise["gilt_als_bezahlt"] = False
            reise["faellig_tage"] = None
            reise["status_neu"] = "zu bezahlen"
            reise["_reise_kosten_workflow_v10"] = True
            geaendert = True
        if "ocr_anhaenge" not in reise:
            reise["ocr_anhaenge"] = True
            geaendert = True
        if not reise.get("_reise_formular_upgrade_v2"):
            from core.formular_schema import beispiel_reisekosten
            _, neue_felder = beispiel_reisekosten()
            current = reise.get("formular_felder")
            if isinstance(current, list):
                keys = {f.get("key") for f in current}
                available = {t.get("titel") for t in (reise.get("formular_tabs") or [])}
                for field in neue_felder:
                    if field["key"] not in keys and field["tab"] in available:
                        current.append(field)
                        keys.add(field["key"])
                        geaendert = True
                for field in current:
                    if (field.get("key") != "mitarbeiter.auswahl" or
                            field.get("typ") != "Datensatz-Auswahl" or
                            field.get("quelle") != "mitarbeiter" or
                            "bankdaten_erlaubt" in field):
                        continue
                    maps = dict(field.get("zuordnungen") or {})
                    if not all(maps.get(k) == v for k, v in (
                            ("name", "mitarbeiter.name"),
                            ("persnr", "mitarbeiter.personalnummer"))):
                        continue
                    for src in ("iban", "bic", "bankname"):
                        if "mitarbeiter." + src not in keys:
                            maps.setdefault(src, "mitarbeiter." + src)
                    field["bankdaten_erlaubt"] = True
                    field["zuordnungen"] = maps
                    field["anzeigen_felder"] = list(dict.fromkeys([
                        *(field.get("anzeigen_felder") or ["persnr", "abteilung"]),
                        "iban", "bic", "bankname"]))
                    field["editierbare_quellfelder"] = list(dict.fromkeys([
                        *(field.get("editierbare_quellfelder") or []), "persnr"]))
                    geaendert = True
                reise["_reise_formular_upgrade_v2"] = True
                geaendert = True
    if isinstance(reise, dict) and not reise.get("system"):
        reise["system"] = True
        geaendert = True
    # Die früher als Beispiel hinterlegte DOCX ist nun eine feste Systemvorlage.
    # Individuell gewählte Layouts und alte DOCX-Dateien nicht überschreiben.
    if isinstance(reise, dict) and reise.get("word_layout") in ("", "standard") \
            and not reise.get("docx_vorlage"):
        reise["word_layout"] = "reisekostenabrechnung"
        geaendert = True
    # Migration: bei neuen Versionen Flags der Systemtypen übernehmen
    if version != _VERSION:
        # v15: Einmaliger Umstieg aller bestehenden Typen auf ReportLab.
        # Spätere individuelle Word-Auswahl bleibt erhalten, weil dieser
        # Block nur bei älteren Registry-Versionen ausgeführt wird.
        if not isinstance(version, int) or version < 15:
            for cfg in daten.values():
                if isinstance(cfg, dict):
                    cfg["pdf_engine"] = "reportlab"
                    geaendert = True
        for name, cfg in DEFAULTS.items():
            if name in daten and daten[name].get("system"):
                for flag in ("rabatt_erlaubt", "stornierbar",
                             "storno_pflicht",
                             "aktiv", "folgetypen", "nummernkreis",
                             "word_layout", "editor_felder",
                             "intern"):
                    if flag in cfg:
                        daten[name][flag] = (list(cfg[flag])
                                             if isinstance(cfg[flag], list)
                                             else cfg[flag])
                        geaendert = True
        # v14: Freigabe-Checkbox 'word_bearbeitbar' entfällt – die
        # Entscheidung 'In Word öffnen' hängt jetzt nur noch an der
        # gewählten Vorlage (Ausgabe-Engine des Typs). Alte Einträge
        # werden bereinigt, damit keine toten Werte zurückbleiben.
        for cfg in daten.values():
            if isinstance(cfg, dict) and "word_bearbeitbar" in cfg:
                cfg.pop("word_bearbeitbar", None)
                geaendert = True
        # Altbestand: Das Angebot hatte zwischenzeitlich kein eigenes
        # Word-Layout und lief auf 'brief' — auf die eigene Vorlage
        # umstellen (Nutzer, die bewusst 'brief' gewählt haben, können
        # es im Dokumenttypen-Editor zurückstellen).
        ang = daten.get("Angebot")
        if ang is not None and ang.get("word_layout") == "brief":
            ang["word_layout"] = "angebot"
            geaendert = True
        geaendert = True
    # Quittung: Freitext statt Positionstabelle (Dankes-/Empfangstext);
    # Systemtypen erhalten editor_felder nach, sofern noch nicht gesetzt
    for name, cfg in DEFAULTS.items():
        if name in daten and daten[name].get("system") \
                and "editor_felder" not in daten[name] \
                and "editor_felder" in cfg:
            daten[name]["editor_felder"] = list(cfg["editor_felder"])
            geaendert = True
    for name, cfg in daten.items():
        if not name.strip() and isinstance(cfg, dict) and cfg.get("aktiv", True):
            cfg["aktiv"] = False
            geaendert = True
    if geaendert:
        speichern = dict(daten)
        speichern["_version"] = _VERSION
        save_doktypen(speichern, _migration=True)
        sig = _datei_signatur()      # Signatur nach dem Self-Heal-Schreiben
    _cache = (sig, deepcopy(daten), time.monotonic())
    return daten


def save_doktypen(daten, *, _migration=False):
    global _cache, _registry_revision
    os.makedirs(_data_dir(), exist_ok=True)
    speichern = deepcopy(daten)
    legacy = _S.load_document(_path(), {})
    for name, cfg in speichern.items():
        if not name.strip():
            if name not in legacy:
                raise ValueError("Dokumenttyp benötigt eine Bezeichnung")
            if isinstance(cfg, dict):
                cfg["aktiv"] = False
    speichern.pop("Eingangsrechnung", None)
    speichern.pop("Änderungsrechnung", None)
    speichern.pop("Kassenbon", None)
    if isinstance(speichern.get("Rechnung"), dict):
        speichern["Rechnung"].update(
            bearbeiten_storno_pflicht=False,
            aenderungsdokument_erstellen=True,
            aenderungsdokument_typ="Rechnungskorrektur")
    if not _migration:
        neu = _registry_fehler(speichern) - _registry_fehler(legacy)
        if neu:
            raise ValueError("\n".join(sorted(neu)))
    speichern["_version"] = _VERSION
    _S.save_document(_path(), speichern)
    # Fremde Aufrufer können alte/unvollständige Konfigurationen speichern.
    # Der nächste Lesezugriff MUSS daher zuerst die Registry-Migrationen und
    # Selbstheilung durchlaufen, bevor erneut kurzzeitig gecacht werden darf.
    _cache = None
    _registry_revision += 1


def _registry_fehler(daten):
    fehler = set()
    namen = {}
    ids = {}
    gueltige_typen = {key for key, cfg in daten.items()
                     if isinstance(cfg, dict) and key.strip()}
    for name, cfg in daten.items():
        if name == "_version":
            continue
        if not isinstance(cfg, dict):
            fehler.add(f"Ungültige Konfiguration für Dokumenttyp {name!r}")
            continue
        normalisiert = name.strip().casefold()
        if not normalisiert:
            continue
        namen.setdefault(normalisiert, []).append(name)
        typ_id = str(cfg.get("id") or "").strip()
        if typ_id:
            ids.setdefault(typ_id, []).append(name)
        folge = cfg.get("folgetypen") or []
        if not isinstance(folge, list):
            fehler.add(f"Folgetypen für {name!r} müssen eine Liste sein")
        else:
            for ziel in folge:
                if not isinstance(ziel, str) or ziel not in gueltige_typen:
                    fehler.add(f"Unbekannter Folgetyp {ziel!r} für {name!r}")
    for gruppen, bezeichnung in ((namen, "Bezeichnung"), (ids, "ID")):
        for typen in gruppen.values():
            if len(typen) > 1:
                fehler.add(f"Doppelte Dokumenttyp-{bezeichnung} für {', '.join(sorted(typen))}")
    return fehler


def doktyp(name):
    """Konfiguration eines Typs; unbekannte Typen -> Basiswerte."""
    snapshot = _registry_snapshot.get()
    if (snapshot is not None and snapshot[1] == _registry_revision
            and snapshot[0] == _datei_signatur()):
        return snapshot[2].get(name) or _voll({"pdf_titel": name or ""})
    return load_doktypen().get(name) or _voll({"pdf_titel": name or ""})


def editor_feld_aktiv(typ, feld):
    """True, wenn das Editor-Feld für den Typ angezeigt wird.
    Felder: positionen, text, zahlung, bemerkung, pdf_optionen,
    adresse_email_telefon. Fehlt der Key im Typ (alte Konfiguration),
    gilt das Feld als aktiv."""
    felder = doktyp(typ).get("editor_felder")
    if not isinstance(felder, list) or not felder:
        return True
    return feld in felder


def word_bearbeitbar(typ):
    """True, wenn Dokumente dieses Typs 'In Word öffnen' anbieten.

    Die frühere, frei konfigurierbare Freigabe-Checkbox wurde
    entfernt: Es zählt allein die Ausgabe-Engine des Typs — bei
    'reportlab' entsteht das PDF direkt, eine Word-Bearbeitung käme
    nie im Dokument an. Unbekannte Typen: erlaubt (Basiswert)."""
    cfg = load_doktypen().get(typ)
    if cfg is None:
        return True
    return not cfg.get("bon_only", False) and not str(
        cfg.get("pdf_engine") or "word").lower().startswith("reportlab")


def word_verbot_grund(typ):
    """Klartext-Grund, warum 'In Word öffnen' für diesen Typ gesperrt
    ist — '' = erlaubt. Zeigt bei reportlab-Ausgabe den richtigen Weg
    (Vorlage umstellen) statt eines Einstellungs-Hinweises, der nicht
    greift."""
    if word_bearbeitbar(typ):
        return ""
    if doktyp(typ).get("bon_only"):
        return "Dieser Dokumenttyp ist ein reiner Bon ohne Word-/PDF-Vorlage."
    if pdf_engine_fuer(typ) == "reportlab":
        return (f"Der Dokumenttyp '{typ}' wird über reportlab "
                "ausgegeben — das PDF entsteht direkt, ohne Word.\n"
                "Um in Word zu arbeiten: Dokumente & Vorlagen → "
                "Dokumenttypen → Tab 'PDF & Editor' → bei 'Vorlage' die "
                "Variante '(... ) (Word)' wählen — das ändert die "
                "Ausgabe dieses Typs.")
    return (f"Der Dokumenttyp '{typ}' erlaubt keine Word-Bearbeitung.")


def ist_aktiv(typ):
    """True für neue Dokumente; historische POS-Typen bleiben lesbar."""
    if typ == "Kassenbon":
        # Bestehende K-Bons werden nicht migriert oder gelöscht, aber neue
        # Verkäufe erstellen ausschließlich Quittungen.
        return False
    cfg = load_doktypen().get(typ)
    return isinstance(cfg, dict) and bool(cfg.get("aktiv", True))


def folgetypen(typ):
    """Aus Dokumenten dieses Typs erstellbare Folgetypen."""
    cfg = load_doktypen().get(typ) or {}
    liste = cfg.get("folgetypen") or []
    return [t for t in liste if t in load_doktypen() and ist_aktiv(t)]


def ist_intern(typ):
    """True, wenn der Typ intern ist (taucht nicht in der
    Bestellungsübersicht / ihren Unterdokumenten auf)."""
    return bool(doktyp(typ).get("intern"))


def stornierbar(typ):
    """True, wenn auf Dokumenten dieses Typs eine Stornorechnung
    ausgestellt werden darf (konfigurierbar je Typ; Standard:
    Rechnung und Mahnung)."""
    return bool(doktyp(typ).get("stornierbar"))


def storno_pdf_automatisch(typ):
    """Automatische PDF-Erstellung beim Storno, standardmäßig AUS.

    Maßgeblich ist immer die Konfiguration des Original-Dokumenttyps,
    nicht die des erzeugten Storno-Belegs.
    """
    return bool(doktyp(typ).get("storno_pdf_automatisch", False))


def storno_bon_automatisch(typ):
    """Stornobon nur nach expliziter Aktivierung pro Original-Dokumenttyp.

    Insbesondere gilt für alte Daten/Typen ohne Flag immer False.
    """
    return bool(doktyp(typ).get("storno_bon_automatisch", False))


def storno_pflicht(typ):
    """True, wenn Dokumente dieses Typs vor dem Löschen erst storniert
    werden müssen (konfigurierbar je Typ). Default True = sicheres
    Verhalten; Ausnahmen (Quittungen etc.) pro Typ abschaltbar.
    Entwürfe und bereits stornierte/abgebrochene Belege sind von der
    Pflicht ausgenommen."""
    cfg = doktyp(typ)
    if typ in ("Rechnungskorrektur", "Änderungsrechnung") and not cfg.get("stornierbar"):
        return False
    return bool(cfg.get("storno_pflicht", True))


def stornierbare_typen():
    """Alle Typen, auf denen Storno möglich ist (für Anzeigen)."""
    return sorted(name for name, cfg in load_doktypen().items()
                  if cfg.get("stornierbar"))


def erstellbare_typen(mit_auftrag=False):
    """Typen für den 'Neues Dokument'-Dialog, kontextabhängig.
    Interne UND deaktivierte (aktiv=False) Typen werden ausgeblendet."""
    out = []
    for name, cfg in load_doktypen().items():
        # Bestellung ist ein Auftrag und darf auch bei alten Profilen,
        # die den internen Registry-Schalter deaktiviert haben, nicht im
        # Dialog „Neues Dokument“ erscheinen.
        if name in ("Bestellung", "Kassenbon") or cfg.get("art") == "vertrag":
            continue
        if cfg.get("intern") or not cfg.get("aktiv", True):
            continue
        if mit_auftrag and not cfg.get("mit_auftrag"):
            continue
        if not mit_auftrag and not cfg.get("standalone"):
            continue
        out.append(name)
    return sorted(out)


def default_folgetypen():
    """Sinnvolle Vorbelegungen der Folgetypen für Systemtypen."""
    return {
        "Rechnung": ["Lieferschein", "Storno", "Gutschein", "Mahnung"],
        "Quittung": ["Storno"],
        "Anforderung": ["Rechnung"],
        "Bestellung": ["Lieferschein", "Rechnung", "Bestellbestätigung"],
    }
