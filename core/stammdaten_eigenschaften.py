"""Konfigurierbare eigene Eigenschaften für Kunden und Artikel.

Die Definitionen werden wie die Dokument-/Auftragsformulare im zentralen
SQLite-Datenspeicher abgelegt. Die Werte liegen direkt in den jeweiligen
Kunden-/Artikel-Datensätzen als ``formular_werte``; bestehende unbekannte
Werte werden beim Ändern der Feldkonfiguration nicht verworfen.
"""
import copy
import os

from core import storage
from core.formular_schema import TYPEN, validiere_felder, form_werte, feld_sichtbar

ZIELE = ("kunden", "firmen", "personal", "artikel", "lieferanten")
MODI = ("beide", "einfach", "erweitert")
FELDTYPEN = tuple(t for t in TYPEN if t != "Datensatz-Auswahl") + ("Verknüpfung",)
STANDARD_TAB = "Eigenschaften"


def _path():
    # Logischer Dokumentname: storage.load_document/save_document greifen
    # ausschließlich auf SQLite zu, es wird keine JSON-Datei angelegt.
    return os.path.join(storage.data_dir(), "stammdaten_eigenschaften.json")


def standard():
    return {"tabs": [STANDARD_TAB], "felder": []}


def validiere(konfiguration, ziel="kunden"):
    if not isinstance(konfiguration, dict):
        raise ValueError("Ungültige Eigenschaftskonfiguration")
    tabs = konfiguration.get("tabs", [STANDARD_TAB])
    if not isinstance(tabs, list) or not tabs or len(tabs) > 20:
        raise ValueError("Bitte 1 bis 20 Registerkarten anlegen")
    names = []
    for name in tabs:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
            raise ValueError("Registerkarten benötigen einen gültigen Namen (max. 60 Zeichen)")
        if name.strip() in names:
            raise ValueError("Registerkarten dürfen nicht doppelt vorkommen")
        names.append(name.strip())
    felder = konfiguration.get("felder", [])
    if not isinstance(felder, list) or len(felder) > 200:
        raise ValueError("Maximal 200 eigene Eigenschaften möglich")
    if any(not isinstance(f, dict) or f.get("typ", "Text") not in FELDTYPEN for f in felder):
        raise ValueError("Nicht unterstützter Eigenschaftstyp")
    tab_modus = konfiguration.get("tab_modus") or {}
    if not isinstance(tab_modus, dict) or any(
            key not in names or value not in MODI for key, value in tab_modus.items()):
        raise ValueError("Ungültige Anzeigeeinstellung für Registerkarte")
    if any(f.get("modus", "beide") not in MODI for f in felder):
        raise ValueError("Ungültige Anzeigeeinstellung für Eigenschaft")
    # Identisch zu den Dokument-/Auftragsfeldern: Schlüssel, Pflichtfelder,
    # Optionen, bedingte Sichtbarkeit, sichere Summen und Word-Variablen.
    # Stammdatenverknuepfungen sind Referenzen, nicht ungesicherte
    # Listen von kopierten Datensaetzen.
    vorlage = [({**f, 'typ': 'Text'} if f.get('typ') == 'Verknüpfung' else f)
               for f in felder]
    normalisiert = validiere_felder(vorlage, [{"titel": n, "bereiche": []} for n in names])
    for feld, original in zip(normalisiert, felder):
        if original.get('typ') == 'Verknüpfung':
            from core.stammdaten_bereiche import alle
            quelle = str(original.get('quelle', ''))
            if quelle not in dict(alle()):
                raise ValueError('Unbekannter Bereich für die Verknüpfung')
            mapping = original.get('zuordnungen') or {}
            if not isinstance(mapping, dict) or len(mapping) > 40 or any(
                not isinstance(a, str) or not isinstance(b, str) or
                not a or not b or len(a) > 80 or len(b) > 80
                for a, b in mapping.items()):
                raise ValueError('Ungültige Spaltenzuordnung')
            # Die Verknuepfung selbst ist kein beschreibbares Zielfeld.
            # Native Stammdatenfelder sind dagegen vollwertige Mapping-Ziele.
            from core.stammdaten_feldkatalog import system_felder
            ziel_felder = ({f['key'] for f in felder if f['key'] != original['key']}
                           | {f['key'] for f in system_felder(ziel)})
            if any(ziel not in ziel_felder for ziel in mapping.values()):
                raise ValueError('Zuordnung zu unbekanntem Zielfeld')
            feld.update(typ='Verknüpfung', quelle=quelle, zuordnungen=dict(mapping))
        # Eine Ja/Nein-Eigenschaft darf einen Datensatz in einem anderen
        # Stammdatenbereich als REFERENZ freigeben (keine Kopie).
        if 'freigabe' in original:
            regel = original['freigabe']
            if regel is not None:
                if original.get('typ') != 'Ja/Nein':
                    raise ValueError('Bereichsfreigabe benötigt ein Ja/Nein-Feld')
                from core.stammdaten_bereiche import alle
                ziel = regel.get('ziel') if isinstance(regel, dict) else None
                mapping = regel.get('zuordnungen', {}) if isinstance(regel, dict) else None
                if ziel not in dict(alle()) or not isinstance(mapping, dict) or len(mapping) > 25:
                    raise ValueError('Ungültige Bereichsfreigabe')
                from core.stammdaten_freigaben import pruefe_mapping
                pruefe_mapping(mapping)
                feld['freigabe'] = {'ziel': ziel, 'zuordnungen': dict(mapping)}
            else:
                feld['freigabe'] = None
        # Im generischen Formulardesigner nicht benötigte Metadaten
        # werden dort entfernt. Für Stammdaten separat beibehalten.
        if "modus" in original:
            feld["modus"] = original["modus"]
    result = {"tabs": names, "felder": normalisiert}
    # Bedingungen gelten auch für echte/native Registerkarten, nicht nur
    # für Benutzerregister. Die Regeln sind Daten – niemals Python-Code.
    if "tab_sichtbar_wenn" in konfiguration:
        from core.sichtbarkeitsregeln import regel_gueltig
        from core.stammdaten_feldkatalog import native_register, system_felder
        rules = konfiguration['tab_sichtbar_wenn']
        allowed_tabs = set(names) | set(native_register(ziel))
        source_fields = ({f['key']: f['typ'] for f in felder}
                         | {f['key']: f['typ'] for f in system_felder(ziel)})
        if not isinstance(rules, dict) or len(rules) > 40:
            raise ValueError('Ungültige Register-Bedingungen')
        validated = {}
        for tab, rule in rules.items():
            if tab not in allowed_tabs or not regel_gueltig(rule):
                raise ValueError('Ungültige Anzeigeregel für Register: ' + str(tab))
            if rule and (rule['feld'] not in source_fields or
                         source_fields[rule['feld']] not in ('Auswahl', 'Ja/Nein')):
                raise ValueError('Registerregel benötigt ein Auswahl- oder Ja/Nein-Feld')
            if rule:
                validated[tab] = dict(rule)
        result['tab_sichtbar_wenn'] = validated
    filter_keys = konfiguration.get("filter", [])
    if not isinstance(filter_keys, list) or len(filter_keys) > 20:
        raise ValueError("Maximal 20 Filter sind erlaubt")
    if len(set(filter_keys)) != len(filter_keys):
        raise ValueError("Filter dürfen nicht doppelt vorkommen")
    known = {f["key"] for f in felder}
    if any(not isinstance(key, str) or key not in known for key in filter_keys):
        # Systemfelder in den nativen Bereichen werden separat verifiziert.
        from core.stammdaten_feldkatalog import ist_systemfeld
        if any(key not in known and not ist_systemfeld(ziel, key) for key in filter_keys):
            raise ValueError("Filter verweist auf ein unbekanntes Feld")
    if "filter" in konfiguration:
        result["filter"] = filter_keys
    # Native Felder sind ein integraler Bestandteil derselben Oberfläche.
    # Nur Präsentationsmetadaten werden überschrieben, nie die stabilen IDs
    # oder Datentypen des bereits verwendeten Fachmodells.
    if "system_felder" in konfiguration:
        from core.stammdaten_feldkatalog import ist_systemfeld
        native = konfiguration["system_felder"]
        if not isinstance(native, dict):
            raise ValueError("Ungültige Systemfeld-Konfiguration")
        for key, value in native.items():
            if not isinstance(value, dict) or not any(
                ist_systemfeld(ziel, key) for ziel in ZIELE
            ):
                raise ValueError("Unbekanntes Systemfeld: " + str(key))
            if (not str(value.get("label", "")).strip()
                    or len(str(value["label"])) > 100
                    or value.get("tab") not in names
                    or value.get("modus", "beide") not in MODI):
                raise ValueError("Ungültige Systemfeld-Einstellung: " + key)
        from core.stammdaten_feldkatalog import system_felder
        system_types = {f['key']:f['typ'] for area in ZIELE for f in system_felder(area)}
        overrides = {}
        for key,value in native.items():
            entry = {'label':str(value['label']).strip(), 'tab':value['tab'],
                     'modus':value.get('modus','beide')}
            if 'freigabe' in value:
                regel=value['freigabe']
                from core.stammdaten_bereiche import alle
                if system_types[key] != 'Ja/Nein' or (regel is not None and (
                    not isinstance(regel,dict) or regel.get('ziel') not in dict(alle()))):
                    raise ValueError('Ungültige Freigabe für Systemfeld')
                if regel is not None:
                    from core.stammdaten_freigaben import pruefe_mapping
                    pruefe_mapping(regel.get('zuordnungen',{}))
                    regel={'ziel':regel['ziel'], 'zuordnungen':dict(regel.get('zuordnungen',{}))}
                entry['freigabe']=regel
            if 'sichtbar_wenn' in value:
                from core.sichtbarkeitsregeln import regel_gueltig
                regel = value['sichtbar_wenn']
                if not regel_gueltig(regel):
                    raise ValueError('Ungültige Bedingung für Systemfeld: ' + key)
                entry['sichtbar_wenn'] = dict(regel)
            overrides[key]=entry
        result['system_felder']=overrides
    if "tab_modus" in konfiguration:
        result["tab_modus"] = {name: tab_modus[name] for name in names
                               if name in tab_modus}
    return result


def laden(ziel):
    if ziel not in ZIELE:
        from core.stammdaten_bereiche import laden as eigene_bereiche
        if ziel not in {e["id"] for e in eigene_bereiche()}:
            raise ValueError("Unbekannter Stammdatentyp")
    daten = storage.load_document(_path(), {})
    cfg = (daten.get(ziel) if isinstance(daten, dict) else None) or standard()
    return validiere(copy.deepcopy(cfg), ziel=ziel)


def speichern(ziel, cfg):
    if ziel not in ZIELE:
        from core.stammdaten_bereiche import laden as eigene_bereiche
        if ziel not in {e["id"] for e in eigene_bereiche()}:
            raise ValueError("Unbekannter Stammdatentyp")
    cfg = validiere(cfg, ziel=ziel)
    from core.stammdaten_feldkatalog import editor_konfiguration
    merged = editor_konfiguration(ziel, cfg)
    if any((f.get('freigabe') or {}).get('ziel') == ziel
           for f in merged['felder'] if isinstance(f.get('freigabe'), dict)):
        raise ValueError('Freigabe in denselben Stammdatenbereich ist nicht zulässig')
    if cfg.get("system_felder"):
        from core.stammdaten_feldkatalog import ist_systemfeld
        if any(not ist_systemfeld(ziel, key) for key in cfg["system_felder"]):
            raise ValueError("Systemfelder dürfen nicht zwischen Stammdatenbereichen übertragen werden")
    # Beide Definitionen teilen sich ein SQLite-Dokument, werden aber
    # getrennt aktualisiert. Andere Konfigurationen bleiben erhalten.
    with storage.transaction():
        daten = storage.load_document(_path(), {})
        if not isinstance(daten, dict):
            raise ValueError("Defekte Eigenschaftskonfiguration in der Datenbank")
        daten[ziel] = cfg
        storage.save_document(_path(), daten)
    return copy.deepcopy(cfg)


def modus_sichtbar(sichtbarkeit, modus):
    """Eine Einstellung 'beide' wird in beiden Ansichten angezeigt."""
    return modus == "alle" or sichtbarkeit in (None, "beide", modus)


def sichtbare_felder(konfiguration, modus="einfach"):
    cfg = validiere(konfiguration)
    return [f for f in cfg["felder"]
            if modus_sichtbar(cfg.get("tab_modus", {}).get(f["tab"]), modus)
            and modus_sichtbar(f.get("modus"), modus)]


def vereine_werte(konfiguration, bisher, rohwerte, modus=None):
    """Validieren/konvertieren, ohne gelöschte/alte Variablen zu verlieren.

    Bei der erneuten Bearbeitung eines Datensatzes werden nur noch definierte
    Eigenschaften überschrieben, andere gespeicherte Informationen bleiben.
    """
    # Bei Angabe der Ansicht: nur sichtbare Felder validieren. Versteckte
    # Pflichtfelder blockieren den einfachen Modus nicht und alte Werte
    # werden nicht zurückgesetzt. Ohne Ansicht gilt Altverhalten.
    felder = (sichtbare_felder(konfiguration, modus) if modus
              else validiere(konfiguration)["felder"])
    rohwerte = dict(rohwerte or {})
    bisher = dict(bisher) if isinstance(bisher, dict) else {}
    for f in felder:
        key = f["key"]
        wert = rohwerte.get(key, f.get("standard", ""))
        if not feld_sichtbar(f, rohwerte):
            continue  # versteckte Eigenschaften behalten ihren alten Wert
        if f["pflicht"] and f["typ"] != "Summe" and (
                wert is None or (not isinstance(wert, bool) and not str(wert).strip())):
            raise ValueError(f"Bitte das Pflichtfeld ‚{f['label']}‘ ausfüllen.")
        if f["typ"] in ("Zahl", "Betrag") and str(wert or "").strip():
            try:
                float(str(wert).strip().replace(" ", "").replace(",", "."))
            except (ValueError, TypeError):
                raise ValueError(f"‚{f['label']}‘ muss eine gültige Zahl sein.") from None
    konvertiert = form_werte(felder, rohwerte)
    for f in felder:
        if feld_sichtbar(f, rohwerte):
            bisher[f["key"]] = konvertiert[f["key"]]
    return bisher
