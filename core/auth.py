"""Benutzer, Gruppen, Berechtigungen + LDAP/AD-Anbindung.
Lokale Benutzer werden mit PBKDF2-SHA256 gehasht in personal.json abgelegt."""
import os
import json
import hashlib
import secrets
import hmac
import ssl
import tempfile
from datetime import datetime
from pathlib import Path

from core import storage as _S
from core.storage import _load, _save

# Pfad muss bei Profilwechsel dynamisch ausgewertet werden.
def _personal_path():
    return _S.PERSONAL_PATH

# Alle in der App vergebbaren Rechte (Key -> Anzeigename).
# Tab-Rechte steuern die Sichtbarkeit, Aktions-Rechte einzelne Funktionen
# (gedimmt im Band bzw. blockiert in den Seiten).
PERMISSIONS = [
    ("tab_uebersicht",        "Tab: Aufträge"),
    ("tab_kunden",            "Tab: Kunden"),
    ("tab_artikel",           "Tab: Artikelverwaltung"),
    ("tab_kasse",             "Tab: Kasse"),
    ("tab_kassenverwaltung",  "Tab: Kassenverwaltung"),
    ("tab_warenwirtschaft",   "Tab: Warenwirtschaft"),
    ("tab_reports",           "Tab: Reports"),
    ("tab_bondruck",          "Tab: Bondruck"),
    ("tab_personal",          "Tab: Personalverwaltung"),
    ("tab_einstellungen",     "Tab: Einstellungen"),
    ("akt_dokument_erstellen","Aktion: Dokumente erstellen"),
    ("akt_storno",            "Aktion: Stornieren"),
    ("akt_loeschen",          "Aktion: Löschen"),
    ("akt_mahnung",           "Aktion: Mahnungen"),
    ("akt_kasse_abschluss",   "Aktion: Z-Bericht / Abschluss"),
    ("akt_lohn",              "Aktion: Lohnabrechnung einsehen/erstellen"),
    ("akt_benutzer_verwalten","Aktion: Benutzer/Gruppen verwalten"),
    ("akt_systemvorlagen_bearbeiten", "Aktion: Systemvorlagen bearbeiten"),
    # --- Feingranulare Ribbon-Aktions-Rechte (NEU; Key = Prefix des
    # Aktions-Keys, z. B. 'wws.transfer' deckt wws.transfer_refresh mit
    # ab. Sie schalten die einzelnen Band-Buttons frei.)
    ("akt_auftraege_neu",     "Aktion: Neue Dokumente/Aufträge/Lieferscheine"),
    ("akt_auftraege_status",  "Aktion: Belegstatus (bezahlt/offen/Teilzahlung)"),
    ("akt_auftraege_drucken", "Aktion: Drucken/PDF/Bon-Nachdruck/E-Mail"),
    ("akt_auftraege_abo",     "Aktion: Abonnements (abbuchen/abbrechen)"),
    ("akt_auftraege_bestellung", "Aktion: Bestellungen (fertig/neu generieren)"),
    ("akt_auftraege_workflow", "Aktion: Workflow-Fortschritt"),
    ("akt_kunden_bearbeiten", "Aktion: Kunden anlegen/speichern"),
    ("akt_kunden_loeschen",   "Aktion: Kunden löschen"),
    ("akt_kunden_sepa",       "Aktion: SEPA-Mandat/Historie"),
    ("akt_artikel_bearbeiten", "Aktion: Artikel anlegen/speichern"),
    ("akt_artikel_loeschen",  "Aktion: Artikel löschen"),
    ("akt_kv_oeffnen",        "Aktion: Kasse öffnen (KV)"),
    ("akt_kv_bewegung",       "Aktion: Einlage/Entnahme (KV)"),
    ("akt_kv_gruppen",        "Aktion: Sammelgruppen verwalten (KV)"),
    ("akt_kv_terminals",      "Aktion: Terminals verwalten (KV)"),
    ("akt_kv_profile",        "Aktion: Kartenterminal-Profile (KV)"),
    ("akt_kv_export",         "Aktion: Kassenbuch Export/Prüfung (KV)"),
    ("akt_wws_buchungen",     "Aktion: WWS-Buchungen (Umlagerung/Ein-/Ausgang/Lieferschein)"),
    ("akt_wws_artikel",       "Aktion: WWS-Artikel (anlegen/bearbeiten/Foto/Etikett)"),
    ("akt_wws_mindestbestand", "Aktion: WWS-Mindestbestand setzen"),
    ("akt_wws_lagerorte",     "Aktion: WWS-Lagerorte verwalten"),
    ("akt_wws_reports",       "Aktion: WWS-Custom-Reports verwalten"),
    ("akt_wws_lieferanten",   "Aktion: WWS-Lieferanten anlegen/bearbeiten/löschen"),
    ("akt_personal_stamm",    "Aktion: Mitarbeiterstamm bearbeiten"),
    ("akt_personal_zeit",     "Aktion: Zeitbuchungen"),
    ("akt_personal_urlaub",   "Aktion: Urlaub genehmigen/ablehnen"),
    ("akt_personal_plan",     "Aktion: Dienstplan bearbeiten"),
    ("akt_personal_meldungen", "Aktion: Meldewesen exportieren"),
    ("akt_github_release", "Aktion: GitHub-Releases veröffentlichen"),
    ("akt_update_installieren", "Aktion: Softwareupdates installieren"),
    ("akt_personal_bescheinigungen", "Aktion: Bescheinigungen/Überweisungsliste"),
]
ALL_PERMISSION_KEYS = [k for k, _ in PERMISSIONS]

# Ribbon-Aktions-Keys -> Rechte-Key. ALLE Band-Aktionen sind damit
# rechte-gesteuert: Ohne Rechte-Key bleibt der Band-Button gedimmt
# ('Modul nicht aktiv'-Stil). "bereits bestehende" Rechte gemappt:
# akt_storno/loeschen/mahnung/... decken die entsprechenden Band-Keys.
AKTIONS_RECHTE = {
    # Einstellungen → Daten: echte Rechte auch im kontextsensitiven Ribbon.
    "daten.feld_neu": "tab_einstellungen",
    "daten.feld_duplizieren": "tab_einstellungen",
    "daten.feld_entfernen": "tab_einstellungen",
    "daten.feld_hoch": "tab_einstellungen",
    "daten.feld_runter": "tab_einstellungen",
    "daten.feld_uebernehmen": "tab_einstellungen",
    "daten.bereich_neu": "tab_einstellungen",
    "daten.bereich_umbenennen": "tab_einstellungen",
    "daten.bereich_loeschen": "akt_loeschen",
    "daten.filter_neu": "tab_einstellungen",
    "daten.filter_entfernen": "tab_einstellungen",
    "daten.tab_neu": "tab_einstellungen",
    "daten.tab_entfernen": "tab_einstellungen",
    "daten.tab_hoch": "tab_einstellungen",
    "daten.tab_runter": "tab_einstellungen",
    "daten.speichern": "tab_einstellungen",
    "daten.zuruecksetzen": "tab_einstellungen",
    "daten.spaltenwerte": "akt_loeschen",
    "daten.datensaetze": "akt_loeschen",
    "daten.auftraege_loeschen": "akt_loeschen",
    # Verwaltung von Dokument- und Auftragstypen im gemeinsamen Ribbon.
    # Die gleichen Rechte wie die zentrale Konfiguration sind erforderlich;
    # unbekannte Band-Aktionen würden sonst auch für Administratoren
    # grundsätzlich deaktiviert bleiben (Default-Deny).
    "dokumente.neu_dokument": "tab_einstellungen",
    "dokumente.neu_auftrag": "tab_einstellungen",
    "dokumente.bearbeiten": "tab_einstellungen",
    "dokumente.duplizieren": "tab_einstellungen",
    "dokumente.loeschen": "tab_einstellungen",
    "dokumente.design": "tab_einstellungen",
    "dokumente.ausgabetypen": "tab_einstellungen",
    "dokumente.reportlab_designer": "tab_einstellungen",
    "dokumente.aktualisieren": "tab_einstellungen",
    "dokumente.systembearbeitung": "akt_systemvorlagen_bearbeiten",
    # Aufträge
    "auftraege.neues_dokument": "akt_auftraege_neu",
    "auftraege.importieren": "akt_auftraege_neu",
    "auftraege.eingangsmahnung": "akt_mahnung",
    "auftraege.neue_bestellung": "akt_auftraege_neu",
    "auftraege.lieferschein": "akt_auftraege_neu",
    "auftraege.bezahlt": "akt_auftraege_status",
    "auftraege.teilzahlung": "akt_auftraege_status",
    "auftraege.offen": "akt_auftraege_status",
    "auftraege.drucken": "akt_auftraege_drucken",
    "auftraege.pdf_export": "akt_auftraege_drucken",
    "auftraege.e_rechnung_export": "akt_auftraege_drucken",
    "auftraege.bearbeiten": "akt_auftraege_neu",
    "auftraege.unternehmen_wechseln": "akt_auftraege_neu",
    "auftraege.bon_nachdruck": "akt_auftraege_drucken",
    "auftraege.email": "akt_auftraege_drucken",
    "auftraege.abo_abbuchen": "akt_auftraege_abo",
    "auftraege.abo_abbrechen": "akt_auftraege_abo",
    "auftraege.bestellung_fertig": "akt_auftraege_bestellung",
    "auftraege.bestellung_neu": "akt_auftraege_bestellung",
    "auftraege.workflow": "akt_auftraege_workflow",
    "auftraege.storno": "akt_storno",
    "auftraege.loeschen": "akt_loeschen",
    "auftraege.sammelrechnung": "akt_auftraege_neu",
    "auftraege.mahnung": "akt_mahnung",
    "auftraege.mahnung_storno": "akt_mahnung",
    # Kunden
    "kunden.archivieren": "akt_kunden_bearbeiten",
    "kunden.zuordnen": "akt_kunden_bearbeiten",
    "kunden.freigabe": "akt_kunden_bearbeiten",
    "kunden.notiz_hinzufuegen": "akt_kunden_bearbeiten",
    "kunden.logo": "akt_kunden_bearbeiten",
    "kunden.logo_entfernen": "akt_kunden_bearbeiten",
    "kunden.datei_oeffnen": "tab_kunden",
    "kunden.datei_entfernen": "akt_kunden_bearbeiten",
    "kunden.filter_archiv": "tab_kunden",
    "kunden.filter_geteilt": "tab_kunden",
    "kunden.filter_geschaeft": "tab_kunden",
    "kunden.filter_privat": "tab_kunden",
    "kunden.filter_aktiv": "tab_kunden",
    "kunden.filter_reset": "tab_kunden",
    "kunden.kontakt_neu": "akt_kunden_bearbeiten",
    "kunden.kontakt_speichern": "akt_kunden_bearbeiten",
    "kunden.kontakt_zuordnung": "akt_kunden_bearbeiten",
    "kunden.neu": "akt_kunden_bearbeiten",
    "kunden.speichern": "akt_kunden_bearbeiten",
    "kunden.loeschen": "akt_kunden_loeschen",
    "kunden.historie": "akt_kunden_sepa",
    "kunden.sepa": "akt_kunden_sepa",
    "kunden.mandat_datei": "akt_kunden_bearbeiten",
    "kunden.mandat_oeffnen": "tab_kunden",
    "kunden.duplizieren": "akt_kunden_bearbeiten",
    "kunden.suchen": "akt_kunden_bearbeiten",
    "kunden.aktualisieren": "akt_kunden_bearbeiten",
    "kunden.ustid": "akt_kunden_bearbeiten",
    "kunden.datei": "akt_kunden_bearbeiten",
    # Artikel
    "artikel.neu": "akt_artikel_bearbeiten",
    "artikel.speichern": "akt_artikel_bearbeiten",
    "artikel.loeschen": "akt_artikel_loeschen",
    "artikel.refresh": "akt_artikel_bearbeiten",
    "artikel.bild": "akt_artikel_bearbeiten",
    "artikel.bild_weg": "akt_artikel_bearbeiten",
    "artikel.historie": "akt_artikel_bearbeiten",
    "artikel.inventur": "akt_artikel_bearbeiten",
    # Kassenverwaltung
    "kv.oeffnen": "akt_kv_oeffnen",
    "kv.einlage": "akt_kv_bewegung",
    "kv.entnahme": "akt_kv_bewegung",
    "kv.zbericht": "akt_kasse_abschluss",
    "kv.gruppe_anlegen": "akt_kv_gruppen",
    "kv.gruppe_abrechnen": "akt_kv_gruppen",
    "kv.gruppe_aendern": "akt_kv_gruppen",
    "kv.gruppe_loeschen": "akt_kv_gruppen",
    "kv.terminal_toggle": "akt_kv_terminals",
    "kv.terminal_log": "akt_kv_terminals",
    "kv.profil_neu": "akt_kv_profile",
    "kv.profil_speichern": "akt_kv_profile",
    "kv.profil_loeschen": "akt_kv_profile",
    "kv.kb_verify": "akt_kv_export",
    "kv.kb_xlsx": "akt_kv_export",
    "kv.kb_csv": "akt_kv_export",
    # Warenwirtschaft
    "wws.transfer": "akt_wws_buchungen",
    "wws.eingang": "akt_wws_buchungen",
    "wws.ausgang": "akt_wws_buchungen",
    "wws.ls_erstellen": "akt_wws_buchungen",
    "wws.ls_verwalten": "akt_wws_buchungen",
    "wws.artikel_neu": "akt_wws_artikel",
    "wws.artikel_bearbeiten": "akt_wws_artikel",
    "wws.foto": "akt_wws_artikel",
    "wws.etikett": "akt_wws_artikel",
    "wws.mindestbestand": "akt_wws_mindestbestand",
    "wws.ort_neu": "akt_wws_lagerorte",
    "wws.ort_details": "akt_wws_lagerorte",
    "wws.ort_loeschen": "akt_wws_lagerorte",
    "wws.report_neu": "akt_wws_reports",
    "wws.report_bearbeiten": "akt_wws_reports",
    "wws.report_loeschen": "akt_wws_reports",
    # Erweiterte WWS-Ribbonaktionen: ohne diese Zuordnung liefert
    # Session.darf_aktion() IMMER False (default deny), selbst für Admins.
    # Die Rechte sind rollenabhängig, NICHT artikelbestandsabhängig.
    "wws.bestellung": "akt_wws_buchungen",
    "wws.bestell_uebersicht": "akt_wws_buchungen",
    "wws.lieferanten": "akt_wws_lieferanten",
    "wws.bundle": "akt_wws_artikel",
    "wws.ki_vorschlaege": "akt_wws_artikel",
    "wws.import_csv": "akt_wws_artikel",
    "wws.export_csv": "akt_wws_artikel",
    "wws.artikel_duplizieren": "akt_wws_artikel",
    "wws.preise": "akt_wws_artikel",
    "wws.korrektur": "akt_wws_buchungen",
    "wws.inventur": "akt_wws_buchungen",
    "wws.charge_mhd": "akt_wws_buchungen",
    "wws.historie": "akt_wws_artikel",
    "wws.report_anzeigen": "akt_wws_reports",
    "wws.journal_filter": "akt_wws_reports",
    "wws.journal_oeffnen": "akt_wws_reports",
    "wws.ort_oeffnen": "akt_wws_lagerorte",
    "wws.reports_refresh": "akt_wws_reports",
    "wws.journal_refresh": "akt_wws_reports",
    "wws.bestand_refresh": "akt_wws_artikel",
    "wws.transfer_refresh": "akt_wws_buchungen",
    "wws.ansicht_simpel": "tab_warenwirtschaft",
    "wws.ansicht_erweitert": "tab_warenwirtschaft",
    # Lieferanten (Unterseite der Warenwirtschaft; eigenes Band)
    "lieferant.neu": "akt_wws_lieferanten",
    "lieferant.bearbeiten": "akt_wws_lieferanten",
    "lieferant.loeschen": "akt_wws_lieferanten",
    # Portal-Navigation benötigt nur die Erlaubnis für das Personalmodul.
    # Unbekannte Aktionen bleiben gesperrt (Session.darf_aktion ist default-deny).
    "personal.portal": "tab_personal",
    "personal.portal_hub": "tab_personal",
    "personal.portal_dashboard": "tab_personal",
    "personal.portal_dokumente": "tab_personal",
    "personal.portal_antraege": "tab_personal",
    "personal.portal_wuensche": "tab_personal",
    "personal.stundenzettel_portal": "tab_personal",
    "personal.stundenzettel_management": "akt_personal_zeit",
    "personal.management": "tab_personal",  # zusätzliche Prüfung in _management_ist_erlaubt
    "personal.refresh": "tab_personal",
    "personal.portal_kommen": "akt_personal_zeit",
    "personal.portal_pause": "akt_personal_zeit",
    "personal.portal_gehen": "akt_personal_zeit",
    "personal.ma_anzeigen": "akt_personal_stamm",
    "personal.toggle_alle_unternehmen": "akt_personal_stamm",
    "personal.toggle_aktiv": "akt_personal_stamm",
    "personal.urlaub_antrag": "akt_personal_urlaub",
    "personal.urlaub_neu": "akt_personal_urlaub",
    "personal.urlaub_bearbeiten": "akt_personal_urlaub",
    "personal.abteilungen": "akt_personal_plan",
    "personal.abt_neu": "akt_personal_stamm",
    "personal.abt_leitung": "akt_personal_stamm",
    "personal.abt_loeschen": "akt_personal_stamm",
    "personal.plan_zurueck": "akt_personal_plan",
    "personal.plan_heute": "akt_personal_plan",
    "personal.plan_weiter": "akt_personal_plan",
    "personal.plan_wunsch_ok": "akt_personal_plan",
    "personal.plan_wunsch_no": "akt_personal_plan",
    "personal.meldungen_anmeldungen": "akt_personal_meldungen",
    "personal.meldungen_import": "akt_personal_meldungen",
    "personal.param_export": "akt_lohn",
    "personal.feiertag_neu": "akt_personal_stamm",
    "personal.entgeltart_neu": "akt_lohn",
    # Personal
    "personal.neu": "akt_personal_stamm",
    "personal.speichern": "akt_personal_stamm",
    "personal.loeschen": "akt_loeschen",
    "personal.ma_bearbeiten": "akt_personal_stamm",
    "personal.ma_urlaubskonto": "akt_personal_stamm",
    "personal.konto_zuweisen": "akt_personal_stamm",
    "personal.zeit": "akt_personal_zeit",
    "personal.zeit_kommen": "akt_personal_zeit",
    "personal.zeit_gehen": "akt_personal_zeit",
    "personal.zeit_buchung": "akt_personal_zeit",
    "personal.zeit_buchung_loeschen": "akt_personal_zeit",
    "personal.urlaub_genehmigen": "akt_personal_urlaub",
    "personal.urlaub_ablehnen": "akt_personal_urlaub",
    "personal.plan_schicht": "akt_personal_plan",
    "personal.plan_woche_kopieren": "akt_personal_plan",
    "personal.lohn": "akt_lohn",
    "personal.lohn_berechnen": "akt_lohn",
    "personal.lohn_plausi": "akt_lohn",
    "personal.lohn_freigeben": "akt_lohn",
    "personal.lohn_abschliessen": "akt_lohn",
    "personal.lohn_pdf": "akt_lohn",
    "personal.meldungen_export": "akt_personal_meldungen",
    "personal.meldungen_jahr": "akt_personal_meldungen",
    "personal.lst_bescheinigungen": "akt_personal_bescheinigungen",
    "personal.ueberweisungsliste": "akt_personal_bescheinigungen",
}

# Kategorie-Baum für den Rechte-Tab: (Kategorie, [(Key, Label), ...]) -
# Keys wie in PERMISSIONS; der UI-Baum zeigt Kategorien als Ordner.
# Struktur: JEDES Modul liegt komplett in EINEM Ordner (inkl. seines
# tab_*-Rechts) - ein Klick auf den Ordner gibt damit ALLE Rechte des
# Moduls auf einmal (tri-state im Rechte-Baum).
RECHTE_KATEGORIEN = [
    ("Aufträge & Belege",
     ["tab_uebersicht", "akt_dokument_erstellen", "akt_auftraege_neu",
      "akt_auftraege_status", "akt_auftraege_drucken",
      "akt_auftraege_abo", "akt_auftraege_bestellung",
      "akt_auftraege_workflow", "akt_storno", "akt_loeschen",
      "akt_mahnung"]),
    ("Kasse & Kassenverwaltung",
     ["tab_kasse", "tab_kassenverwaltung", "akt_kv_oeffnen",
      "akt_kv_bewegung", "akt_kasse_abschluss", "akt_kv_gruppen",
      "akt_kv_terminals", "akt_kv_profile", "akt_kv_export"]),
    ("Kunden",
     ["tab_kunden", "akt_kunden_bearbeiten", "akt_kunden_loeschen",
      "akt_kunden_sepa"]),
    ("Artikel & Warenwirtschaft",
     ["tab_artikel", "tab_warenwirtschaft", "akt_artikel_bearbeiten",
      "akt_artikel_loeschen", "akt_wws_buchungen", "akt_wws_artikel",
      "akt_wws_mindestbestand", "akt_wws_lagerorte",
      "akt_wws_reports", "akt_wws_lieferanten"]),
    ("Reports & Bondruck", ["tab_reports", "tab_bondruck"]),
    ("Personal",
     ["tab_personal", "akt_personal_stamm", "akt_personal_zeit",
      "akt_personal_urlaub", "akt_personal_plan",
      "akt_personal_meldungen", "akt_personal_bescheinigungen",
      "akt_lohn"]),
    ("Einstellungen & Admin",
     ["tab_einstellungen", "akt_benutzer_verwalten", "akt_systemvorlagen_bearbeiten",
      "akt_update_installieren", "akt_github_release"]),
]

# Konsistenz-Wächte: Alle Rechte müssen genau EINEM Ordner zugeordnet
# sein (sonst fallen sie im UI unter den Tisch).
assert sorted(k for _kat, keys in RECHTE_KATEGORIEN for k in keys) \
    == sorted(ALL_PERMISSION_KEYS), \
    "RECHTE_KATEGORIEN und PERMISSIONS müssen deckungsgleich sein"

# Rechte, die nur 'admin' unabhängig von Gruppen IMMER besitzt
# (Schutz kritischer Bereiche auch bei fehlkonfigurierten Gruppen).
ADMIN_IMMER = {"akt_benutzer_verwalten", "tab_einstellungen",
               "akt_systemvorlagen_bearbeiten", "akt_update_installieren"}

DEFAULT_GRUPPEN = {
    "Administratoren": {"rechte": list(ALL_PERMISSION_KEYS), "ad_gruppe": ""},
    "Kasse":           {"rechte": ["tab_kasse", "tab_uebersicht",
                                   "akt_auftraege_neu",
                                   "akt_auftraege_status"], "ad_gruppe": ""},
    "Buchhaltung":     {"rechte": ["tab_uebersicht", "tab_kunden", "tab_reports",
                                   "akt_dokument_erstellen", "akt_mahnung",
                                   "akt_auftraege_neu", "akt_auftraege_status",
                                   "akt_auftraege_drucken",
                                   "akt_kunden_bearbeiten",
                                   "akt_kunden_sepa"],
                        "ad_gruppe": ""},
}


# ---------------------------------------------------------------- Passwörter
def _hash_pw(passwort, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", passwort.encode("utf-8"),
                            bytes.fromhex(salt), 120_000).hex()
    return salt, h


def check_pw(passwort, salt, hashwert):
    return hmac.compare_digest(_hash_pw(passwort, salt)[1], hashwert)


# ---------------------------------------------------------------- Storage
def load_benutzer():
    return _load(_personal_path(), "benutzer", [])

def save_benutzer(b):
    _save(_personal_path(), "benutzer", b)

# Neugedachte Rechte (z. B. feingranulare 'akt_auftraege_*'-Schlüssel)
# werden in bereits gespeicherten Gruppen-Konfigurationen NACHGETRAGEN.
# Sonst bleiben Band-Buttons dauerhaft gedimmt, obwohl der Nutzer volle
# Rechte hat („gesamtes Band nicht nutzbar"). Einmal-Migration über die
# Marker-Variable in personal.json; Rechte werden dabei nur ergänzt,
# nie entzogen. Gruppen mit eigenem Namen (nicht in DEFAULT_GRUPPEN)
# bleiben unangetastet.
# Stand 2: 'akt_wws_lieferanten' (neues Band der Unterseite Lieferanten)
# wurde zu den Default-Rechten der Administratoren-Gruppe ergänzt.
RECHTE_MIGRATIONSSTAND = 3


def load_gruppen_cfg():
    g = _load(_personal_path(), "gruppen", {})
    if not g:
        g = json.loads(json.dumps(DEFAULT_GRUPPEN))
        _save(_personal_path(), "gruppen", g)
    elif _load(_personal_path(), "rechte_migrationsstand", 0) < RECHTE_MIGRATIONSSTAND:
        with _S.transaction():
            g = _load(_personal_path(), "gruppen", {})
            if _migriere_gruppen_rechte(g):
                save_gruppen_cfg(g)
    return g


def _migriere_gruppen_rechte(g):
    """Fehlende Default-Rechte in gespeicherten Gruppen ergänzen."""
    stand = _load(_personal_path(), "rechte_migrationsstand", 0)
    if stand >= RECHTE_MIGRATIONSSTAND:
        return False
    geaendert = False
    if stand < 2:
        for name, standard in DEFAULT_GRUPPEN.items():
            eintrag = g.get(name)
            if not isinstance(eintrag, dict):
                continue
            vorhanden = set(eintrag.get("rechte", []))
            ergaenz = [k for k in standard.get("rechte", []) if k not in vorhanden
                       and k != "akt_update_installieren"]
            if ergaenz:
                eintrag["rechte"] = list(eintrag.get("rechte", [])) + ergaenz
                geaendert = True
    for eintrag in g.values():
        if not isinstance(eintrag, dict):
            continue
        rechte = eintrag.get("rechte") or []
        if "akt_github_release" in rechte and "akt_update_installieren" not in rechte:
            eintrag["rechte"] = [*rechte, "akt_update_installieren"]
            geaendert = True
    _save(_personal_path(), "rechte_migrationsstand", RECHTE_MIGRATIONSSTAND)
    return geaendert


def save_gruppen_cfg(g):
    _save(_personal_path(), "gruppen", g)

def load_ldap_cfg():
    return _load(_personal_path(), "ldap", {
        "aktiv": False, "server": "", "port": 389, "use_ssl": False,
        "base_dn": "", "bind_user_template": "{login}@firma.local",
        "gruppen_attribut": "memberOf"})

def save_ldap_cfg(c):
    _save(_personal_path(), "ldap", c)


def ensure_admin():
    """Erstanmeldung: zufälliges Einmalpasswort, niemals admin/admin.

    Das Passwort wird nur beim Erzeugen in einer lokal geschützten
    Einrichtungsdatei abgelegt; diese muss der Betreiber danach löschen.
    """
    setup_path = Path(_S.data_dir()) / "ADMIN_ERSTEINRICHTUNG.txt"
    with _S.transaction():
        if load_benutzer():
            return
        kennwort = secrets.token_urlsafe(24)
        salt, h = _hash_pw(kennwort)
        fd, vorlaeufig = tempfile.mkstemp(prefix=".admin-einrichtung-", dir=setup_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write("FelxiSuite Lite – Ersteinrichtung\n"
                          "Benutzer: admin\n"
                          f"Einmalpasswort: {kennwort}\n"
                          "Nach der Einrichtung dieses Passwort ändern und diese Datei löschen.\n")
                out.flush()
                os.fsync(out.fileno())
            # Bei einer Unterbrechung vor dem Commit kann der nächste Start
            # eine verwaiste Datei ersetzen. Der DB-Schreiblock serialisiert
            # die Einrichtung auch zwischen mehreren Prozessen.
            os.replace(vorlaeufig, setup_path)
            save_benutzer([{"login": "admin", "name": "Administrator",
                            "salt": salt, "hash": h, "aktiv": True,
                            "gruppen": ["Administratoren"], "quelle": "lokal",
                            "passwortwechsel_erforderlich": True}])
        finally:
            Path(vorlaeufig).unlink(missing_ok=True)
    return str(setup_path)


# ------------------------------------------------- Mitarbeiter <-> Konto
# Zuordnung (Feld 'mitarbeiter' = Pers.-Nr. im Benutzer-Dict; das
# Mitarbeiter-Objekt trägt den Login gespiegelt im Feld 'login').


def mitarbeiter_fuer_login(login):
    """Mitarbeiter-Record, der einem Login zugeordnet ist (oder None)."""
    login = str(login or "").lower()
    if not login:
        return None
    from core.payroll import daten as _daten
    personal = _daten.load_mitarbeiter()
    for m in personal:
        if str(m.get("login", "")).casefold() == login.casefold():
            return m
    # Older migrated databases can contain the authoritative account-side
    # link before the mirrored employee.login was filled. This is an exact
    # login-to-personnel mapping, not a name or department guess.
    account = next((b for b in load_benutzer()
                    if str(b.get('login') or '').casefold() == login.casefold()), None)
    linked = str((account or {}).get('mitarbeiter') or '')
    if linked:
        return next((m for m in personal if str(m.get('persnr')) == linked), None)
    return None


def login_fuer_mitarbeiter(persnr):
    """Login, dem eine Personalnummer zugeordnet ist (oder '')."""
    if not persnr:
        return ""
    for b in load_benutzer():
        if str(b.get("mitarbeiter", "")) == str(persnr):
            return b.get("login", "")
    return ""


def zuordnung_setzen(login, persnr):
    """Login <-> Personalnummer zuordnen (beidseitig gespiegelt).
    persnr='' hebt die Zuordnung des Logins auf; ein Mitarbeiter kann
    nur EIN Konto haben (alte Zuordnungen werden gelöst)."""
    benutzer = load_benutzer()
    # alte Zuordnung dieses Logins lösen
    for b in benutzer:
        if b.get("login") == login:
            alt = b.get("mitarbeiter", "")
            b["mitarbeiter"] = str(persnr or "")
            if alt and alt != str(persnr or ""):
                _login_im_mitarbeiter_loeschen(alt)
        elif persnr and str(b.get("mitarbeiter", "")) == str(persnr):
            # Mitarbeiter war anderem Konto zugeordnet -> dort lösen
            b["mitarbeiter"] = ""
    save_benutzer(benutzer)
    if persnr:
        _login_im_mitarbeiter_setzen(str(persnr), login)
    else:
        # zusätzlich eventuell gespiegelten Eintrag räumen
        from core.payroll import daten as _daten
        for m in _daten.load_mitarbeiter():
            if str(m.get("login", "")).lower() == str(login).lower():
                liste = _daten.load_mitarbeiter()
                for x in liste:
                    if x.get("persnr") == m.get("persnr"):
                        x["login"] = ""
                _daten.save_mitarbeiter(liste)
                break


def _login_im_mitarbeiter_setzen(persnr, login):
    from core.payroll import daten as _daten
    liste = _daten.load_mitarbeiter()
    gefunden = False
    for m in liste:
        if str(m.get("persnr")) == str(persnr):
            m["login"] = login
            gefunden = True
    if gefunden:
        _daten.save_mitarbeiter(liste)


def _login_im_mitarbeiter_loeschen(persnr):
    from core.payroll import daten as _daten
    liste = _daten.load_mitarbeiter()
    gefunden = False
    for m in liste:
        if str(m.get("persnr")) == str(persnr):
            m["login"] = ""
            gefunden = True
    if gefunden:
        _daten.save_mitarbeiter(liste)


# ---------------------------------------------------------------- Login
class Session:
    """Aktuelle Anmeldung – wird an app gehängt (app.session)."""
    def __init__(self, login, name, rechte, quelle):
        self.login, self.name = login, name
        self.rechte = set(rechte)
        if login == "admin":
            # Schutz vor fehlkonfigurierten Gruppen: Der eingebaute
            # Admin besitzt die kritischen Rechte immer.
            self.rechte |= set(ADMIN_IMMER)
        self.quelle = quelle
        self.angemeldet_um = datetime.now()

    def darf(self, recht):
        return recht in self.rechte

    def darf_aktion(self, aktions_key):
        """Unbekannte Aktionen werden nicht stillschweigend autorisiert.
        UI-Prädikate müssen getrennt von Berechtigungen behandelt werden."""
        recht = AKTIONS_RECHTE.get(aktions_key)
        return False if recht is None else recht in self.rechte


def _rechte_fuer_gruppen(gruppen_namen):
    cfg = load_gruppen_cfg()
    rechte = set()
    for g in gruppen_namen:
        rechte |= set(cfg.get(g, {}).get("rechte", []))
    return rechte


def passwortwechsel_noetig(login):
    """Flag für vom System erzeugtes einmaliges Erstpasswort."""
    return any(str(b.get("login", "")).lower() == str(login).lower()
               and b.get("passwortwechsel_erforderlich")
               for b in load_benutzer())


def passwort_aendern(login, neues_passwort):
    """Beim ersten Login ein individuelles ausreichend langes Passwort setzen."""
    if not isinstance(neues_passwort, str) or len(neues_passwort) < 12:
        raise ValueError("Mindestens 12 Zeichen für das neue Passwort erforderlich.")
    with _S.transaction():
        users = load_benutzer()
        u = next((x for x in users if x.get("login", "").lower() == login.lower()), None)
        if u is None:
            raise ValueError("Benutzer nicht gefunden.")
        if check_pw(neues_passwort, u["salt"], u["hash"]):
            raise ValueError("Das neue Passwort muss sich vom alten unterscheiden.")
        salt, h = _hash_pw(neues_passwort)
        u.update(salt=salt, hash=h, passwortwechsel_erforderlich=False)
        save_benutzer(users)
    return True


def login_lokal(login, passwort):
    u = next((b for b in load_benutzer()
              if b["login"].lower() == login.lower() and b.get("aktiv")), None)
    if not u or not check_pw(passwort, u["salt"], u["hash"]):
        return None
    return Session(u["login"], u.get("name", u["login"]),
                   _rechte_fuer_gruppen(u.get("gruppen", [])), "lokal")


def login_ldap(login, passwort):
    """AD/LDAP-Bind; AD-Gruppen werden über 'ad_gruppe' der lokalen
    Gruppen auf App-Rechte gemappt."""
    cfg = load_ldap_cfg()
    if not cfg.get("aktiv"):
        return None
    try:
        from ldap3 import Server, Connection, Tls, NONE, AUTO_BIND_NO_TLS, AUTO_BIND_TLS_BEFORE_BIND
        from ldap3.utils.conv import escape_filter_chars
    except ImportError:
        return None
    try:
        ldaps = bool(cfg.get("use_ssl"))
        tls = Tls(validate=ssl.CERT_REQUIRED)
        server = Server(cfg["server"], port=int(cfg.get("port", 636 if ldaps else 389)),
                        use_ssl=ldaps, tls=tls, get_info=NONE, connect_timeout=5)
        bind_dn = cfg["bind_user_template"].format(login=login)
        conn = Connection(server, user=bind_dn, password=passwort,
                          auto_bind=AUTO_BIND_NO_TLS if ldaps else AUTO_BIND_TLS_BEFORE_BIND,
                          receive_timeout=10)
        conn.search(cfg["base_dn"],
                    f"(|(sAMAccountName={escape_filter_chars(login)})(uid={escape_filter_chars(login)}))",
                    attributes=["displayName", cfg.get("gruppen_attribut",
                                                       "memberOf")])
        name, ad_gruppen = login, []
        if conn.entries:
            e = conn.entries[0]
            name = str(getattr(e, "displayName", login)) or login
            raw = e[cfg.get("gruppen_attribut", "memberOf")].values or []
            # CN aus DN extrahieren: CN=Verkauf,OU=... -> "Verkauf"
            ad_gruppen = [dn.split(",")[0].split("=", 1)[-1] for dn in raw]
        conn.unbind()
        # AD-Gruppen -> App-Gruppen mappen
        app_gruppen = [gname for gname, g in load_gruppen_cfg().items()
                       if g.get("ad_gruppe") and g["ad_gruppe"] in ad_gruppen]
        if not app_gruppen:
            return None          # keine berechtigte AD-Gruppe
        return Session(login, name, _rechte_fuer_gruppen(app_gruppen), "ldap")
    except Exception:
        return None


def authenticate(login, passwort):
    """Erst LDAP (falls aktiv), dann lokale Benutzer."""
    return login_ldap(login, passwort) or login_lokal(login, passwort)


# --- Lokale Sperrbildschirm-PIN (nur für die bereits angemeldete Sitzung) ---
def pin_vorhanden(login):
    return any(u.get("login", "").casefold() == str(login).casefold()
               and u.get("aktiv") and u.get("pin_hash")
               for u in load_benutzer())


def pin_einrichten(login, pin, passwort):
    """Eine PIN darf nur nach Re-Authentifizierung eingerichtet werden."""
    if not (str(pin).isdigit() and 4 <= len(pin) <= 10):
        raise ValueError("Die PIN muss aus 4–10 Ziffern bestehen.")
    from core.auth import login_lokal
    if login_lokal(login, passwort) is None:
        raise ValueError("Das Benutzerpasswort ist nicht korrekt.")
    users = load_benutzer()
    for user in users:
        if user.get("login", "").casefold() == str(login).casefold() and user.get("aktiv"):
            user["pin_salt"], user["pin_hash"] = _hash_pw(pin)
            save_benutzer(users)
            return
    raise ValueError("Benutzer nicht gefunden.")


def pin_pruefen(login, pin):
    user = next((u for u in load_benutzer()
                 if u.get("login", "").casefold() == str(login).casefold()
                 and u.get("aktiv")), None)
    return bool(user and user.get("pin_salt") and user.get("pin_hash")
                and check_pw(str(pin), user["pin_salt"], user["pin_hash"]))
