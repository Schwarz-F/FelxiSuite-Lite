#!/usr/bin/env python3
"""
Einstellungen als Untertab-Container:
- Allgemein:         Betriebsmodus + Etiketten-/Bondrucker (wie bisher)
- Personalisierung:  Dokument-Design + Outlook-Vorlagen (umgezogen aus
                     dem früheren Haupttab 'Personalisierung')
(Der frühere 'Boneditor'-Untertab ist entfallen – der vollständige
 Bondesigner lebt jetzt im Haupttab 'Bondruck'.)
"""
import os
import json
import platform
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QCheckBox, QGroupBox, QPushButton, QComboBox,
                               QMessageBox, QFormLayout, QLineEdit,
                               QTabWidget, QListWidget, QInputDialog,
                               QPlainTextEdit)

from ui.sizing import wrap_in_scroll

from core import storage as _S
from core import secrets_store as _secrets
_SECRET_NAMES = _secrets.SECRET_NAMES
DATA_DIR = _S.data_dir()  # Alt-Tests können DATA_DIR überschreiben
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")

from ui.literal_tabs import LiteralTabWidget as QTabWidget


def _settings_pfad():
    if SETTINGS_PATH != _INITIAL_SETTINGS_PATH:
        return SETTINGS_PATH
    return os.path.join(DATA_DIR if DATA_DIR != _INITIAL_DATA_DIR else _S.data_dir(), "settings.json")

_INITIAL_DATA_DIR = DATA_DIR
_INITIAL_SETTINGS_PATH = SETTINGS_PATH

DEFAULT_SPRACHE = "zpl" if platform.system() == "Darwin" else "epl"
DEFAULT = {"rechnungen": True, "kasse": True, "warenwirtschaft": True,
           "personal": True, "bondruck": False,
           "kommunikation": True, "dokumentvorlagen": True,
           "etikettendrucker": "", "etikett_drucker": "",
           "etikett_sprache": "epl", "etikett_medium": "luecke",
           "etikett_breite_mm": 50.0, "etikett_hoehe_mm": 30.0,
           "etikett_abstand_mm": 3.0, "etikett_offset_mm": 0.0,
           "etikett_oben_mm": 0.0,
           "etikett_dpi": 203, "etikett_geschwindigkeit": 3,
           "etikett_dichte": 8, "etikett_vorschub_mm": 2.0,
           "logo_auf_bon": True,
           "qr_auf_bon": True,
           "drucker_sprache": DEFAULT_SPRACHE,
           # Bonprofil: unabhängig vom Etikettendrucker.
           "bon_geschwindigkeit": 2,
           "bon_abrissmodus": "manuell",  # manuell|peel (nur kompatible ZPL-Geräte)
           "bon_kopien": 1,
           "bon_oben_dots": 8,
           "bon_vorschub_abriss_dots": 0,
           # A4-Dokumentdruck (Rechnungen/Belege): Standarddrucker (''
           # = Systemstandard) und optional Druckdialog (Standard: aus,
           # es wird direkt auf den Standarddrucker gedruckt)
           "a4_drucker": "", "a4_druck_dialog": False,
           # Darstellung: Ansichtsmodus der Navigation (sidebar | ribbon)
           "ansicht_modus": "sidebar",
           "auftraege_getrennte_tabs": False,
           # NEU: Papier & Druck
           "papier_breite_mm": 48, "rand_links_dots": 10,
           "rand_unten_dots": 16, "druck_dichte": 8,
           "logo_skalierung": 60, "qr_skalierung": 50,
           "logo_dither": True, "zeilenabstand": 0,
           "zahlungsmethoden": ["Bar", "PayPal", "Überweisung",
                                "SEPA-Lastschrift", "Andere"],
           "mwst_saetze": [19, 7, 0],
           # Auftragsarten (im Editor 'Neuer Auftrag' wählbar; der Typ
           # 'Abonnement' erhält automatisch die Intervall-Felder)
           "auftragsarten": ["Bestellung", "Auftrag", "Abonnement"],
           # Zahlungsbedingungen (Vorbelegung neuer Dokumente/Mahnungen)
           "skonto_aktiv": False, "skonto_prozent": 2.0,
           "skonto_tage": 14,
           "mahn_frist_tage": 7, "mahn_gebuehr": 5.0,
           # Per-Mahnstufe: eigene Frist/Gebühr (Stufe 1-3); fehlt ein
           # Wert, fällt die Stufe auf die Basiswerte zurück
           "mahn_frist_tage_1": 7, "mahn_frist_tage_2": 10,
           "mahn_frist_tage_3": 14,
           "mahn_gebuehr_1": 5.0, "mahn_gebuehr_2": 10.0,
           "mahn_gebuehr_3": 15.0,
           "abo_intervalle": ["monatlich", "quartalsweise",
                              "halbjährlich", "jährlich"],
           "paketdienste": ["DHL", "DPD", "Hermes", "UPS", "GLS",
                            "FedEx", "Spedition", "Selbstabholung"],
           # Artikelverwaltung: Lagerort (Name), in den neue Artikel
           # eingebucht werden bzw. auf den sich Bestandsänderungen
           # beziehen (siehe Allgemein-Untertab)
           "artikel_standard_lagerort": "Hauptlager",
           # Ribbon: Band-Konfiguration (None = Standard aus ui/ribbon.py);
           # Aufbau: {Tabtitel: [{key, label, icon, size, enabled_key}, ...]}
           "ribbon_config": None,
           # Ribbon: redundante Aktionen im ausgeklappten Band ausblenden
           "ribbon_redundanz": True,
           # Ribbon: Bandhöhe ('normal' | 'kompakt')
           "ribbon_hoehe": "normal",
           "ribbon_automatik": True,
           "ribbon_darstellung": "symbole",
           # Darstellung: Name des aktiven Themes ('' = Standard-Farbwelt)
           "theme_aktiv": "",
           "fensterglas_modus": "aus",
           "fensterglas_inhalt": "ausgewogen",
           "fensterglas_macos_modus": "aus",
           "fensterglas_macos_inhalt": "ausgewogen",
           "theme_vorlage": "standard",
           # Ausgabe-Vorbelegung im Editor ('Digital' oder 'Brief (…)')
           "ausgabe_vorbelegung": "Digital",
           # Nach-Erstellung-Dialog (Dokumente/Aufträge): Voreinstellungen
           # der Checkboxen; 'ueberspringen' = Dialog gar nicht zeigen
           "pos_belegmail_modus": "manuell",
           "nach_erstellung_email": True,
           "nach_erstellung_pdf": False,
           "nach_erstellung_druck": False,
           "nach_erstellung_ueberspringen": False,
           # Optionaler SE-API-Entwicklungscontroller; niemals zertifiziert.
           "tse_backend": "legacy"
}
KEIN_DRUCKER = "(keine Drucker gefunden)"
SPRACHEN = [("EPL2  (Zebra LP 2824)", "epl"),
            ("ZPL  (Zebra LP 2824 Plus)", "zpl")]

# 'Personalisierung' ist KEIN Haupttab mehr (jetzt Untertab hier)
MODUL_TABS = {
    "Aufträge": {"rechnungen", "kasse"},
    "Finanzen": {"rechnungen", "kasse"},
    "Dokumente": {"rechnungen", "kasse"},
    "Kunden": {"rechnungen", "kasse", "warenwirtschaft"},
    "Import / Export": {"rechnungen", "warenwirtschaft"},
    "Kasse": {"kasse"},
    "Kassenverwaltung": {"kasse"},
    # Artikelverwaltung ist KEIN eigener Haupttab mehr: Sie läuft als
    # Unterseite 'Artikel' im Umschalter Simpel/Erweitert des Moduls
    # Warenwirtschaft. Die Sichtbarkeit bleibt die der früheren
    # Artikelverwaltung (irgendein der drei Bereiche aktiv), damit
    # Bestandsnutzer ohne WWS-Modul weiterhin beim Artikel-Stamm sind.
    "Warenwirtschaft": {"rechnungen", "kasse", "warenwirtschaft"},
    "Reports": {"rechnungen", "kasse", "warenwirtschaft"},
    "Bondruck": {"bondruck"},
    "Personal": {"personal"},
    "Kommunikation": {"kommunikation"},
    "Dokumente & Vorlagen": {"dokumentvorlagen"}
}
IMMER_SICHTBAR = {"Dashboard", "Firma & Logo", "Einstellungen"}
BETRIEBSMODULE = ("rechnungen", "kasse", "warenwirtschaft",
                  "personal", "bondruck", "kommunikation", "dokumentvorlagen")


def modul_aktiv(modul, einstellungen=None):
    """Neue Schalter erhalten ihren historischen Sichtbarkeitswert."""
    if einstellungen is None:
        einstellungen = load_settings(include_secrets=False)
    if modul == "dokumentvorlagen" and modul not in einstellungen:
        return bool(einstellungen.get("rechnungen", True))
    return bool(einstellungen.get(modul, DEFAULT.get(modul, False)))

# ---------------------------------------------------------------- Migrations
# Einmalige Korrektur der Band-Zuordnung: Seiten, die in einer früheren
# Version KEIN Band hatten, wurden im Ribbon-Editor automatisch als
# 'aus' gespeichert (Auto-Erkennung 'Titel MIT Einträgen = Band').
# Sobald das Band existiert, muss dieser automatische Stand korrigiert
# werden - sonst bliebe die Seite für ALLE Bestandsinstallationen
# dauerhaft bandlos, obwohl sie inzwischen ein Band hat. Danach gilt
# wieder der Nutzerstand (ein späteres Abhählen bleibt also erhalten).
RIBBON_BANDS_STAND = 1
BAND_NACHGEZUEGEN = ("Lieferanten",)


def _migriere_ribbon_baender(s):
    """{ribbon_tabs}-Stand für neu eingeführte Bänder nachziehen.
    True = Einstellungen müssen gespeichert werden."""
    if s.get("ribbon_bands_stand", 0) >= RIBBON_BANDS_STAND:
        return False
    s["ribbon_bands_stand"] = RIBBON_BANDS_STAND
    roh = s.get("ribbon_tabs")
    if isinstance(roh, dict):
        for titel in BAND_NACHGEZUEGEN:
            if roh.get(titel) is False:
                roh[titel] = True
    return True


def load_settings(*, include_secrets=True):
    """Einstellungen laden. Ohne Secrets kein langsamer OS-Schlüsselbundzugriff.

    UI-/Formular- und Modusabfragen sollten ``include_secrets=False``
    verwenden; integrationsspezifische Aufrufer behalten den Default.
    """
    s = dict(DEFAULT)
    roh = _S.load_document(_settings_pfad(), None)
    if roh is not None:
        if isinstance(roh, dict):
            # Einmalige Migration alter API-Secrets aus JSON/SQLite in
            # den Betriebssystem-Schlüsselbund. Bei fehlendem Backend
            # bleibt die Altkopie zur Wiederherstellung erhalten.
            legacy_secrets = {k: roh[k] for k in _SECRET_NAMES if roh.get(k)}
            if legacy_secrets:
                for k, value in legacy_secrets.items():
                    _secrets.set_secret(k, value)
                roh = {k: v for k, v in roh.items() if k not in _SECRET_NAMES}
                _S.save_document(_settings_pfad(), roh)
            # Migration auf DER ROHDATEI schreiben (nur die tatsächlich
            # gespeicherten Schlüssel - kein Voll-Dump der Defaults).
            if _migriere_ribbon_baender(roh):
                save_settings(roh)
            s.update(roh)
            # Vorlagen waren bisher an Rechnungen gekoppelt, Kommunikation
            # ohne Modulschalter sichtbar. Bestehende Profile nicht oeffnen.
            if "dokumentvorlagen" not in roh:
                s["dokumentvorlagen"] = bool(s.get("rechnungen", True))
    # Historischer Tabellen-Rueckschalter ist ersatzlos entfallen.
    s.pop("tabellen_modern", None)
    # Reiseplanung ist ausschließlich ein Dokumenttyp. Alte Profile
    # dürfen die frühere Auftragsart behalten, aber nicht mehr anbieten.
    s["auftragsarten"] = [name for name in s.get("auftragsarten", [])
                           if name not in ("Reiseplanung", "Reiseauftrag")]
    if include_secrets:
        for secret in _SECRET_NAMES:
            s[secret] = _secrets.get_secret(secret)
    return s


def update_ribbon_presentation(mode):
    _S.update_scalar_fields(_settings_pfad(), {
        "ribbon_automatik": False,
        "ribbon_darstellung": mode,
    })


def save_settings(s):
    cleaned = dict(s)
    cleaned.pop("tabellen_modern", None)
    # Vor dem Datenbank-Commit sichern, damit bei fehlendem OS-Keyring
    # niemals versehentlich ein Secret im Klartext abgelegt wird.
    for secret in _SECRET_NAMES:
        if secret in cleaned:
            value = cleaned.pop(secret)
            # Beim Wechsel der WWS-Ansicht/Kundenoberfläche sind die
            # Geheimnisse unverändert: ein Keyring-SET konnte unter
            # Windows mehrere Sekunden blockieren. Nur echte Änderungen
            # schreiben (inklusive Löschen eines vorher gesetzten Wertes).
            if str(value or "") != str(_secrets.get_secret(secret) or ""):
                _secrets.set_secret(secret, value)
    _S.save_document(_settings_pfad(), cleaned)


# ---------------------------------------------------------------- UI-State
# Rein kosmetischer Zustand (zuletzt gewählte Unterseiten je Modul) in
# einer EIGENEN Datei, damit er die Nutzereinstellungen nicht berührt.


def ui_state_pfad():
    """Pfad der UI-State-Datei (DATA_DIR zur Laufzeit, damit Tests/
    Smoke-Tests durch Umhängen von settings.DATA_DIR isolieren)."""
    return os.path.join(DATA_DIR if DATA_DIR != _INITIAL_DATA_DIR else _S.data_dir(), "ui_state.json")


def load_ui_state():
    """Gespeicherten UI-Zustand laden (fehlt/kaputt -> {})."""
    d = _S.load_document(ui_state_pfad(), {})
    return d if isinstance(d, dict) else {}


def save_ui_state(d):
    """UI-Zustand persistieren (Fehler still, ist nur Kosmetik)."""
    try:
        _S.save_document(ui_state_pfad(), d)
    except Exception:
        pass


def reset_ui_state():
    """Gesamten UI-Zustand löschen (Fenstergeometrie, zuletzt gewählte
    Unterseiten) -> beim nächsten Start gilt wieder der Default."""
    try:
        _S.remove_document(ui_state_pfad())
    except FileNotFoundError:
        pass
    except Exception:
        # Konnte nicht gelöscht werden -> zumindest leeren
        save_ui_state({})


def _list_printers():
    printers, fehler = [], []
    try:
        from PySide6.QtPrintSupport import QPrinterInfo
        printers.extend(QPrinterInfo.availablePrinterNames())
    except ImportError as exc:
        fehler.append(f"QtPrintSupport: {exc}")
    if platform.system() == "Windows":
        try:
            import win32print
            flags = (win32print.PRINTER_ENUM_LOCAL
                     | win32print.PRINTER_ENUM_CONNECTIONS)
            printers.extend(p[2] for p in win32print.EnumPrinters(flags))
        except Exception as exc:
            fehler.append(str(exc))
    else:
        try:
            out = subprocess.check_output(["lpstat", "-e"], text=True,
                                          stderr=subprocess.DEVNULL)
            printers.extend(l.strip() for l in out.splitlines() if l.strip())
        except Exception as exc:
            fehler.append(f"lpstat -e: {exc}")
    gesehen = set()
    unique = [p for p in printers if not (p in gesehen or gesehen.add(p))]
    if unique:
        return unique, None
    return [], (" | ".join(fehler) or "Keine Drucker gefunden.")


class AllgemeinPanel(QWidget):
    """Betriebsmodus + Drucker (Inhalt des früheren SettingsTab)."""

    def __init__(self, app, owner):
        super().__init__()
        self.app = app
        self.owner = owner          # SettingsTab (hält self.settings)
        outer = QVBoxLayout(self)

        gb = QGroupBox("Betriebsmodus der Anwendung")
        v = QVBoxLayout(gb)
        gb.setToolTip("Module ändern die Arbeitsbereiche, nicht die vorhandenen Daten oder Benutzerrechte.")
        self.cb_re = QCheckBox("Aufträge & Rechnungen")
        self.cb_re.setToolTip("Belege, Mahnwesen, Verträge und Reiseplanung in Aufträge. "
                              "Die Kasse behält ihre zugehörigen Belege.")
        self.cb_ka = QCheckBox("Kassensystem")
        self.cb_ka.setToolTip("Kasse, Kassenverwaltung, Sammelgruppen und Terminals")
        self.cb_ww = QCheckBox("Warenwirtschaft")
        self.cb_ww.setToolTip("Lager, Wareneingang/-ausgang und Lieferscheine; "
                              "Artikelstamm bleibt für Aufträge und Kasse verfügbar.")
        self.cb_pn = QCheckBox("Personal")
        self.cb_pn.setToolTip("Mitarbeiterportal, Zeiterfassung, Dienstplan und Lohnabrechnung")
        self.cb_bd = QCheckBox("Bondruck")
        self.cb_bd.setToolTip("Freie Bons und Parktickets; Kassenbons gehören zur Kasse.")
        self.cb_mail = QCheckBox("Kommunikation & E-Mail")
        self.cb_mail.setToolTip("Nativer Mailclient, Kundenpost und Reise-Rückmeldungen. "
                                "Externe Outlook-Entwürfe bleiben bei erlaubten Aktionen möglich.")
        self.cb_vorlagen = QCheckBox("Dokumente & Vorlagen")
        self.cb_vorlagen.setToolTip("Konfiguration von Dokumenttypen, Ausgaben, "
                                    "ReportLab-Designvorlagen und Personalisierung.")
        s = self.owner.settings
        self.module_checkboxen = dict(zip(BETRIEBSMODULE, (
            self.cb_re, self.cb_ka, self.cb_ww, self.cb_pn, self.cb_bd,
            self.cb_mail, self.cb_vorlagen)))
        for modul, cb in self.module_checkboxen.items():
            cb.setChecked(modul_aktiv(modul, s))
            v.addWidget(cb)
        outer.addWidget(gb)

        # ---- Nach-Erstellung (Dokumente/Aufträge) konfigurieren ----
        # Was der Dialog nach dem Erstellen vorschlägt — bei Brief-
        # Ausgabe kommt die Druck-Option hinzu. 'Dialog überspringen'
        # unterdrückt den Dialog ganz (Voreinstellungen gelten dann
        # nicht; es passiert nichts).
        gb_ne = QGroupBox("Nach dem Erstellen von Dokumenten/Aufträgen")
        v_ne = QVBoxLayout(gb_ne)
        v_ne.addWidget(QLabel(
            "Voreinstellungen des Nach-Erstellung-Dialogs (Dokumente "
            "senden / PDF öffnen / bei Brief-Ausgabe drucken)."))
        self.ne_email = QCheckBox("'E-Mail senden' vorselektieren")
        self.ne_pdf = QCheckBox("'PDF öffnen' vorselektieren")
        self.ne_druck = QCheckBox("'Jetzt drucken' vorselektieren "
                                  "(bei Brief-Ausgabe)")
        self.ne_skip = QCheckBox("Dialog überspringen (nichts tun)")
        self.ne_email.setChecked(
            s.get("nach_erstellung_email", True))
        self.ne_pdf.setChecked(s.get("nach_erstellung_pdf", False))
        self.ne_druck.setChecked(s.get("nach_erstellung_druck", False))
        self.ne_skip.setChecked(
            s.get("nach_erstellung_ueberspringen", False))
        for cb in (self.ne_email, self.ne_pdf, self.ne_druck, self.ne_skip):
            v_ne.addWidget(cb)
        ausgabe_zeile = QHBoxLayout()
        ausgabe_zeile.addWidget(QLabel("Ausgabe im Editor vorbelegen:"))
        self.ne_ausgabe = QComboBox()
        self.ne_ausgabe.addItem("Digital")
        try:
            from documents.layouts import UMSCHLAGE as _U
            for _k, _u in _U.items():
                self.ne_ausgabe.addItem(f"Brief ({_u['label']})")
        except Exception:
            pass
        _vorwahl = s.get("ausgabe_vorbelegung", "Digital")
        _idx = self.ne_ausgabe.findText(_vorwahl)
        if _idx >= 0:
            self.ne_ausgabe.setCurrentIndex(_idx)
        ausgabe_zeile.addWidget(self.ne_ausgabe)
        ausgabe_zeile.addStretch()
        v_ne.addLayout(ausgabe_zeile)
        gb_ne.setParent(self)
        gb_ne.hide()  # Per-document/order options live in Dokumente & Vorlagen.

        gb_kassenmail = QGroupBox("Kasse · Beleg per E-Mail")
        kassenmail = QFormLayout(gb_kassenmail)
        self.pos_belegmail = QComboBox()
        for text, modus in (
            ("Nicht anbieten", "aus"),
            ("Manuell über Kassenoptionen", "manuell"),
            ("Vorschau nach abgeschlossenem Verkauf öffnen", "nach_verkauf"),
        ):
            self.pos_belegmail.addItem(text, modus)
        self.pos_belegmail.setToolTip(
            "Nutzt die gemeinsame Mailvorschau und das eingerichtete Mailprogramm. "
            "Es wird nie automatisch eine E-Mail versendet.")
        self._pos_belegmail_laden(s)
        kassenmail.addRow("Rechnung oder Quittung:", self.pos_belegmail)
        outer.addWidget(gb_kassenmail)

        gb3 = QGroupBox("Darstellung")
        v3 = QVBoxLayout(gb3)
        h_modus = QHBoxLayout()
        h_modus.addWidget(QLabel("Ansichtsmodus:"))
        self.modus_combo = QComboBox()
        self.modus_combo.addItem("Sidebar (linke Navigation)", "sidebar")
        self.modus_combo.addItem("Top-Ribbon (Menüband)", "ribbon")
        self.modus_combo.addItem("Browser (Launcher und Arbeits-Tabs)", "browser")
        self.modus_combo.addItem("Rahmenlos (Ribbon + Fenster-Buttons)",
                                 "frameless")
        idx_m = self.modus_combo.findData(
            s.get("ansicht_modus", "sidebar"))
        self.modus_combo.setCurrentIndex(max(0, idx_m))
        h_modus.addWidget(self.modus_combo)
        h_modus.addStretch()
        v3.addLayout(h_modus)
        self.cb_auftraege_getrennt = QCheckBox("Aufträge: Finanzen und Dokumente in getrennten Tabs anzeigen")
        self.cb_auftraege_getrennt.setChecked(s.get("auftraege_getrennte_tabs", False))
        v3.addWidget(self.cb_auftraege_getrennt)
        h_reset = QHBoxLayout()
        self.b_darstellung_reset = QPushButton("Darstellung zurücksetzen")
        self.b_darstellung_reset.setProperty("class", "secondary")
        self.b_darstellung_reset.setToolTip(
            "Fenstergröße/-position und zuletzt gewählte Unterseiten "
            "löschen – alles startet wieder im Auslieferungszustand.")
        self.b_darstellung_reset.clicked.connect(
            self._darstellung_zuruecksetzen)
        h_reset.addWidget(self.b_darstellung_reset)
        h_reset.addStretch()
        v3.addLayout(h_reset)
        outer.addWidget(gb3)

        # Artikelverwaltung: Standard-Einbuchort (nur Artikelverwaltung)
        gb_aw = QGroupBox("Artikelverwaltung – Standard-Lagerort")
        v_aw = QVBoxLayout(gb_aw)
        h_ort = QHBoxLayout()
        h_ort.addWidget(QLabel(
            "Lagerort für neue Artikel und Bestandsänderungen:"))
        self.aw_ort_combo = QComboBox()
        self.aw_ort_combo.setMinimumWidth(220)
        self._fill_aw_orte()
        h_ort.addWidget(self.aw_ort_combo)
        h_ort.addStretch()
        v_aw.addLayout(h_ort)
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(self.aw_ort_combo, "Legt den Buchungsort für neue Artikel und Bestandsänderungen fest. "
                     "In der Artikelverwaltung bleibt der Gesamtbestand über alle Lagerorte sichtbar.")
        outer.addWidget(gb_aw)

        row = QHBoxLayout()
        b = QPushButton("Übernehmen && speichern")
        b.clicked.connect(self.uebernehmen)
        row.addWidget(b)
        row.addStretch()
        outer.addLayout(row)
        outer.addStretch()

    def _pos_belegmail_laden(self, daten):
        index = self.pos_belegmail.findData(daten.get("pos_belegmail_modus", "manuell"))
        self.pos_belegmail.setCurrentIndex(index if index >= 0 else self.pos_belegmail.findData("manuell"))

    def _darstellung_zuruecksetzen(self):
        """UI-State (Fenstergeometrie, zuletzt gewählte Unterseiten)
        löschen und die laufende Ansicht auf die Defaults setzen."""
        antwort = QMessageBox.question(
            self, "Darstellung zurücksetzen",
            "Gespeicherte Fenstergröße/-position und die zuletzt "
            "gewählten Unterseiten werden gelöscht. Die übrigen "
            "Einstellungen bleiben unverändert.\n\nJetzt zurücksetzen?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if antwort != QMessageBox.Yes:
            return
        from settings import reset_ui_state
        reset_ui_state()

        # Fenster live auf die Boot-Defaults zurücksetzen
        app = self.app
        if not app.isMaximized():
            from ui.sizing import fit_to_screen
            fit_to_screen(app, 1400, 940, min_w=1000, min_h=640)
            app.setMinimumSize(560, 420)

        # Shells live auf Unterseiten-Default (erste Seite) setzen
        for shell in (getattr(app, "tabs", None),):
            if shell is None:
                continue
            for i in range(shell.count()):
                p = getattr(shell, "_pages", [{}])[i]
                sub = p.get("sub")
                if sub and sub.get("items"):
                    it0 = sub["items"][0]
                    shell._show_subpage(p, it0["widget"], it0["title"])

        QMessageBox.information(
            self, "Darstellung zurücksetzen",
            "Die Darstellung wurde zurückgesetzt. Fenstergröße und "
            "Unterseiten starten ab jetzt wieder im Standard.")

    def _fill_aw_orte(self):
        """Lagerorte für den Standard-Einbuchort der Artikelverwaltung
        laden (lazy Import, um Zyklen beim App-Start zu vermeiden)."""
        try:
            from warenwirtschaft import load_lagerorte
            orte = load_lagerorte()
        except Exception:
            orte = []
        self.aw_ort_combo.clear()
        for o in orte:
            self.aw_ort_combo.addItem(o.get("name", ""), o.get("id"))
        name = self.owner.settings.get("artikel_standard_lagerort", "")
        idx = self.aw_ort_combo.findText(name)
        self.aw_ort_combo.setCurrentIndex(idx if idx >= 0 else 0)
        # Nach-Erstellung-Voreinstellungen beim Refresh nachziehen
        s = self.owner.settings
        self._pos_belegmail_laden(s)
        self.ne_email.setChecked(s.get("nach_erstellung_email", True))
        self.ne_pdf.setChecked(s.get("nach_erstellung_pdf", False))
        self.ne_druck.setChecked(s.get("nach_erstellung_druck", False))
        self.ne_skip.setChecked(
            s.get("nach_erstellung_ueberspringen", False))
        idx_a = self.ne_ausgabe.findText(
            s.get("ausgabe_vorbelegung", "Digital"))
        if idx_a >= 0:
            self.ne_ausgabe.setCurrentIndex(idx_a)

    def uebernehmen(self):
        requested_mode = self.modus_combo.currentData() or 'sidebar'
        shell = getattr(self.app, 'tabs', None)
        if (getattr(shell, 'is_browser', False)
                and requested_mode != getattr(self.app, '_ansicht_modus', None)
                and not shell.close_documents()):
            return
        # Drucker-Settings (etikettendrucker, logo_auf_bon, qr_auf_bon,
        # drucker_sprache) speichert BondruckerPanel._save() — die Widgets
        # wurden dorthin umgezogen.
        self.owner.settings.update({
            **{modul: cb.isChecked() for modul, cb in self.module_checkboxen.items()},
            "auftraege_getrennte_tabs": self.cb_auftraege_getrennt.isChecked(),
            "ansicht_modus": self.modus_combo.currentData() or "sidebar",
            "artikel_standard_lagerort":
                self.aw_ort_combo.currentText().strip() or "Hauptlager",
            "pos_belegmail_modus": self.pos_belegmail.currentData() or "manuell",
            "nach_erstellung_email": self.ne_email.isChecked(),
            "nach_erstellung_pdf": self.ne_pdf.isChecked(),
            "nach_erstellung_druck": self.ne_druck.isChecked(),
            "nach_erstellung_ueberspringen": self.ne_skip.isChecked(),
            "ausgabe_vorbelegung": self.ne_ausgabe.currentText(),
        })
        save_settings(self.owner.settings)
        if getattr(self.app, "uebersicht_tab", None) is not None:
            self.app._belegansicht_anwenden()
        self.owner.apply_mode()
        # Ansichtsmodus geändert? -> Shell live tauschen (app._switch_shell)
        modus = self.owner.settings.get("ansicht_modus", "sidebar")
        if modus != getattr(self.app, "_ansicht_modus", modus):
            self.app._switch_shell(modus)
            self.app.settings_tab.apply_mode()
            QMessageBox.information(
                self, "Einstellungen",
                "Einstellungen übernommen – Ansicht umgeschaltet."
                + ("\n\nRahmenlos: Fenster per Topbar verschieben "
                   "(Doppelklick = maximieren), an den Rändern "
                   "in der Größe ändern und wie gewohnt an Bildschirm-"
                   "ränder andocken (Aero-Snap, Win+Pfeiltasten); "
                   "Schließen/Minimieren/Maximieren rechts oben."
                   if modus == "frameless" else ""))
            return
        QMessageBox.information(self, "Einstellungen",
                                "Einstellungen übernommen.")


class SettingsTab(QWidget):
    """NEU: Container mit Untertabs Allgemein / Firma & Logo /
    Bondrucker & Papier / Dokumenttypen / Personalisierung /
    Benutzer & Rechte. Die Schnittstelle (settings, apply_mode)
    bleibt für app.py unverändert."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.settings = load_settings(include_secrets=False)
        outer = QVBoxLayout(self)
        self.sub = QTabWidget()
        outer.addWidget(self.sub)
        from ui.deferred_panel import DeferredPanel
        # Daten-Designer war beim Start bislang vollständig geladen,
        # obwohl Einstellungen noch nicht besucht wurden. Erst beim
        # Anzeigen die teure Formular-/Tabellenvorschau aufbauen.
        def baue_daten():
            from ui.stammdaten_daten_panel import StammdatenDatenPanel
            return StammdatenDatenPanel(app, self)
        self.daten = DeferredPanel(baue_daten, "Daten", self)
        self.daten._no_outer_scroll = True  # auch nach Ribbon-_subpages
        # Absichtlich NICHT scrollen: der Formulardesigner nutzt die volle
        # verfügbare Fläche wie Dokumente & Vorlagen.
        self.sub.addTab(self.daten, "Daten")
        # Die separate Unterseite "Datenpflege" entfällt. Die bisherige
        # Auftragsbereinigung bleibt im Ribbon "Einstellungen → Daten".
        self.auftrags_datenpflege = None

        # Zahlungsbedingungen direkt hinter 'Firma & Logo'
        self.zahlungsbedingungen = ZahlungsbedingungenPanel(app)
        idx_zb = self.sub.addTab(wrap_in_scroll(self.zahlungsbedingungen),
                                 "Zahlungsbedingungen")

        self.allgemein = AllgemeinPanel(app, self)
        idx_allg = self.sub.addTab(wrap_in_scroll(self.allgemein), "Allgemein")

        # Auftragstypen sind in den Tab 'Dokumente & Vorlagen' umgezogen
        # (tabs/dokumente_tab.py, Untertab 'Auftragstypen').

        # Dokumenttypen + PDF-Design sind in den eigenen Tab
        # 'Dokumente & Vorlagen' umgezogen (tabs/dokumente_tab.py).

        # Firma & Logo
        from tabs.firma_tab import FirmaTab
        self.firma = FirmaTab(app)
        self.sub.addTab(self.firma, "Firma & Logo")
        self.bondrucker = BondruckerPanel(app, self)
        idx_bond = self.sub.addTab(wrap_in_scroll(self.bondrucker),
                                   "Druckereinstellungen")
        # Reihenfolge wird nach dem Aufbau aller Unterseiten zentral gesetzt.

        # TSE-Regeln der Dokumenttypen: gemeinsame Registry mit Dokumente & Vorlagen.
        def baue_tse():
            from ui.tse_einstellungen import TSEEinstellungen
            return TSEEinstellungen(app, self)
        self.tse = DeferredPanel(baue_tse, "TSE", self)
        self.sub.addTab(wrap_in_scroll(self.tse), "TSE")

        # SumUp-Kartenterminals (Cloud API) konfigurieren
        def baue_sumup():
            from tabs.sumup_panel import SumUpPanel
            return SumUpPanel(app)
        self.sumup = DeferredPanel(baue_sumup, "SumUp-Terminals", self)
        self.sub.addTab(wrap_in_scroll(self.sumup), "SumUp-Terminals")
        self.benutzer = None
        session = getattr(app, "session", None)
        if session is None or (callable(getattr(session, "darf", None))
                               and session.darf("akt_benutzer_verwalten")):
            try:
                def baue_benutzer():
                    from tabs.benutzer_panel import BenutzerRechtePanel
                    return BenutzerRechtePanel(app)
                self.benutzer = DeferredPanel(baue_benutzer, "Benutzer & Rechte", self)
                self.sub.addTab(wrap_in_scroll(self.benutzer),
                                "Benutzer & Rechte")
            except ImportError as exc:
                print(f"Benutzerverwaltung nicht ladbar: {exc}")

        # Ribbon-Editor (Aktionen, Icons, Größe je Tab)
        try:
            def baue_ribbon():
                from ui.ribbon_editor import RibbonEditorPanel
                return RibbonEditorPanel(app, self)
            self.ribbon_editor = DeferredPanel(baue_ribbon, "Ribbon", self)
            self.sub.addTab(wrap_in_scroll(self.ribbon_editor), "Ribbon")
        except ImportError as exc:
            print(f"Ribbon-Editor nicht ladbar: {exc}")

        # Tastatur-Belegung (inkl. Kasse-POS-Shortcuts)
        try:
            def baue_tastatur():
                from ui.tastatur import TastaturPanel
                return TastaturPanel(app)
            self.tastatur = DeferredPanel(baue_tastatur, "Tastatur", self)
            self.sub.addTab(wrap_in_scroll(self.tastatur), "Tastatur")
        except ImportError as exc:
            print(f"Tastatur-Panel nicht ladbar: {exc}")

        # Darstellung: Farben, Verläufe, Transparenz, Themes
        try:
            def baue_darstellung():
                from ui.darstellung_panel import DarstellungPanel
                return DarstellungPanel(app, self)
            self.darstellung = DeferredPanel(baue_darstellung, "Darstellung", self)
            self.sub.addTab(self.darstellung, "Darstellung")
        except ImportError as exc:
            print(f"Darstellungs-Panel nicht ladbar: {exc}")

        # Komplettes, übertragbares Konfigurationspaket inkl. aller
        # benutzerdefinierten Dokumentlayouts und Vorlagen.
        from ui.anpassungen_panel import AnpassungenPanel
        self.anpassungen = AnpassungenPanel(app, self)
        self.sub.addTab(wrap_in_scroll(self.anpassungen), "Import / Export")
        from ui.github_update_panel import UpdatePanel
        self.updates = UpdatePanel(app)
        self.sub.addTab(wrap_in_scroll(self.updates), "Softwareupdates")

        def baue_zugangsdaten():
            from ui.zugangsdaten_panel import ZugangsdatenPanel
            return ZugangsdatenPanel(app)
        self.zugangsdaten = None
        session = getattr(app, "session", None)
        if session and session.darf("akt_tokens_verwalten"):
            self.zugangsdaten = DeferredPanel(baue_zugangsdaten, "Zugangsdaten", self)
            self.sub.addTab(wrap_in_scroll(self.zugangsdaten), "Zugangsdaten")
        self._register_sortieren()

    def _register_sortieren(self):
        """Verbindliche, nachvollziehbare Reihenfolge der Einstellungen."""
        ordnung = ("Allgemein", "Zahlungsbedingungen", "Druckereinstellungen",
                   "Firma & Logo", "Daten", "TSE", "SumUp-Terminals",
                   "Benutzer & Rechte", "Darstellung", "Ribbon", "Tastatur",
                   "Import / Export", "Softwareupdates", "Zugangsdaten")
        bar = self.sub.tabBar()
        for ziel, name in enumerate(ordnung):
            index = next((i for i in range(self.sub.count())
                          if self.sub.tabText(i) == name), -1)
            if index >= 0 and index != ziel:
                bar.moveTab(index, ziel)
        self.sub.setCurrentIndex(0)

    def daten_ribbon_aktion(self, aktion):
        """Kontextaktionen auch bei verzögert geladenem Daten-Editor."""
        if aktion == "auftraege_loeschen":
            if self.auftrags_datenpflege is None:
                self.auftrags_datenpflege = AuftragsDatenpflegePanel(self.app)
            return self.auftrags_datenpflege.alle_auftraege_loeschen()
        panel = self.daten.ensure_loaded()
        if panel is not None:
            return panel.ribbon_aktion(aktion)

    def apply_mode(self):
        tabs = self.app.tabs
        # Eine einzige Quelle fuer Module + Sessionrechte + Designregeln.
        # Das alte Verfahren konnte gesperrte Tabs beim Speichern einblenden.
        anwenden = getattr(self.app, "_apply_rights_to_tabs_for", None)
        if callable(anwenden):
            anwenden(tabs)
        else:
            for i in range(tabs.count()):
                titel = tabs.tabText(i).replace("&&", "&")
                benoetigt = MODUL_TABS.get(titel)
                sichtbar = titel in IMMER_SICHTBAR or benoetigt is None or any(
                    modul_aktiv(m, self.settings) for m in benoetigt)
                tabs.setTabVisible(i, sichtbar)
        drucker = self.settings.get("etikettendrucker", "")
        if hasattr(self.app, "_belegansicht_anwenden"):
            self.app._belegansicht_anwenden()
        if drucker and hasattr(self.app, "kb_printer_combo"):
            if self.app.kb_printer_combo.findText(drucker) < 0:
                self.app.kb_printer_combo.addItem(drucker)
            self.app.kb_printer_combo.setCurrentText(drucker)


def __getattr__(name):
    """Rückwärtskompatibilität: AuftragstypenPanel lebt jetzt in
    tabs/dokumente_tab.py (Tab 'Dokumente & Vorlagen')."""
    if name == "AuftragstypenPanel":
        from tabs.dokumente_tab import AuftragstypenPanel
        return AuftragstypenPanel
    raise AttributeError(name)


class AuftragsDatenpflegePanel(QWidget):
    """Explizite, gesicherte Massenlöschung der reinen Auftragsbelege."""

    BESTAETIGUNG = "AUFTRÄGE LÖSCHEN"

    def __init__(self, app):
        super().__init__()
        self.app = app
        outer = QVBoxLayout(self)
        gb = QGroupBox("Aufträge – Massenbereinigung")
        inner = QVBoxLayout(gb)
        hinweis = QLabel(
            "Nur Aufträge/Bestellungen werden gelöscht. Rechnungen, "
            "Quittungen, Lieferscheine und andere Folgedokumente bleiben "
            "erhalten. Das ist kein Storno und führt keine Lagerkorrektur "
            "durch. Bereits ausgestellte Geschäftsunterlagen dürfen nur "
            "unter Beachtung der Aufbewahrungspflichten gelöscht werden. "
            "Vor jeder Änderung erstellt FelxiSuite Lite eine vollständige "
            "SQLite-Datenbanksicherung.")
        hinweis.setWordWrap(True)
        inner.addWidget(hinweis)
        self.b_leeren = QPushButton("Alle Aufträge löschen …")
        self.b_leeren.setProperty("class", "danger")
        self.b_leeren.clicked.connect(self.alle_auftraege_loeschen)
        inner.addWidget(self.b_leeren)
        outer.addWidget(gb)
        outer.addStretch(1)

    def alle_auftraege_loeschen(self):
        # Auch bei direktem Methodenaufruf muss die Massenlöschung
        # dieselben Rechte verlangen wie die Ribbon-Aktion.
        from application.berechtigungen import FachlicheBerechtigung
        try:
            rechte = FachlicheBerechtigung(
                getattr(self.app, "session", None), session_erforderlich=True)
            rechte.erfordern("tab_einstellungen")
            rechte.erfordern("akt_loeschen")
        except (PermissionError, ValueError) as exc:
            QMessageBox.warning(self, "Nicht erlaubt", str(exc))
            return
        from core.storage import load_belege, save_belege, data_dir
        from core.auftrags_bereinigung import auftraege_entfernen
        from core.database import backup_database
        from datetime import datetime
        from pathlib import Path

        alle = load_belege()
        rest, auftraege = auftraege_entfernen(alle)
        if not auftraege:
            QMessageBox.information(self, "Aufträge löschen",
                                    "Es sind keine Aufträge vorhanden.")
            return
        anzahl = len(auftraege)
        if QMessageBox.warning(
                self, "Alle Aufträge löschen",
                f"{anzahl} Auftrag/Aufträge dauerhaft entfernen?\n\n"
                "Zugehörige Rechnungen und andere Belege bleiben "
                "bestehen. Vorher wird die gesamte Datenbank gesichert.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        text, ok = QInputDialog.getText(
            self, "Löschen bestätigen",
            f"Zur endgültigen Löschung von {anzahl} Aufträgen exakt "
            f"{self.BESTAETIGUNG} eingeben:")
        if not ok or text.strip() != self.BESTAETIGUNG:
            return
        try:
            backup = (Path(data_dir()) / "sicherungen" /
                      ("auftraege_vor_loeschung_" +
                       datetime.now().strftime("%Y%m%d_%H%M%S_%f") +
                       ".sqlite3"))
            from core.auftrags_bereinigung import gesicherte_auftragsbereinigung
            rest, entfernt = gesicherte_auftragsbereinigung(backup, erwartet=anzahl)
        except Exception as exc:
            QMessageBox.critical(
                self, "Aufträge nicht gelöscht",
                f"Die Bereinigung konnte nicht abgeschlossen werden:\n{exc}\n"
                "Die ursprüngliche Datenbanksicherung wurde nicht verändert.")
            return
        # Arbeitsspeicher erst NACH erfolgreichem Speichern aktualisieren.
        self.app.belege_records = rest
        for name in ("refresh_belege_view", "refresh_auftraege_view",
                     "refresh_dokumente_view", "refresh_kunden_view"):
            callback = getattr(self.app, name, None)
            if callable(callback):
                try:
                    callback()
                except Exception:
                    pass
        QMessageBox.information(
            self, "Aufträge gelöscht",
            f"{entfernt} Auftrag/Aufträge entfernt.\n\nSicherung: {backup}\n\n"
            "Andere Belegarten wurden nicht gelöscht.")


class ZahlungsbedingungenPanel(QWidget):
    """NEU: Untertab 'Zahlungsbedingungen' – Standard-Skonto für neue
    Rechnungen sowie Standardwerte für Mahnfrist und Mahngebühr. Die
    Werte sind Vorbelegungen und bleiben pro Vorgang änderbar."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        s = load_settings(include_secrets=False)
        outer = QVBoxLayout(self)

        gb_sk = QGroupBox("Skonto (Vorbelegung neuer Rechnungen)")
        fsk = QFormLayout(gb_sk)
        self.cb_skonto = QCheckBox("Bei neuen Rechnungen vorausgewählt")
        self.cb_skonto.setChecked(bool(s.get("skonto_aktiv")))
        self.e_skonto_prozent = QLineEdit(
            f"{float(s.get('skonto_prozent', 2) or 0):g}")
        self.e_skonto_prozent.setFixedWidth(80)
        self.e_skonto_tage = QLineEdit(
            str(int(s.get("skonto_tage", 14) or 14)))
        self.e_skonto_tage.setFixedWidth(80)
        fsk.addRow("", self.cb_skonto)
        fsk.addRow("Skonto (%):", self.e_skonto_prozent)
        fsk.addRow("Zahlbar innerhalb (Tage):", self.e_skonto_tage)
        outer.addWidget(gb_sk)

        gb_m = QGroupBox("Mahnwesen (Vorbelegung je Mahnstufe)")
        fm = QFormLayout(gb_m)
        self.e_mahn_frist = QLineEdit(
            str(int(s.get("mahn_frist_tage", 7) or 7)))
        self.e_mahn_frist.setFixedWidth(80)
        self.e_mahn_gebuehr = QLineEdit(
            f"{float(s.get('mahn_gebuehr', 5) or 0):.2f}")
        self.e_mahn_gebuehr.setFixedWidth(80)
        fm.addRow("Basis – Zahlungsfrist (Tage):", self.e_mahn_frist)
        fm.addRow("Basis – Mahngebühr (EUR):", self.e_mahn_gebuehr)

        # ---- Per-Stufe: Frist + Gebühr für 1./2./3. Mahnung ----
        self.mahn_stufen_felder = {}
        labels = {1: "1. Mahnung (Zahlungserinnerung)",
                  2: "2. Mahnung",
                  3: "3. Mahnung (Letzte Mahnung)"}
        for stufe in (1, 2, 3):
            frist_key = f"mahn_frist_tage_{stufe}"
            geb_key = f"mahn_gebuehr_{stufe}"
            e_frist = QLineEdit(str(int(
                s.get(frist_key, s.get("mahn_frist_tage", 7) or 7))))
            e_frist.setFixedWidth(80)
            geb_basis = float(s.get("mahn_gebuehr", 5) or 0)
            e_geb = QLineEdit(f"{float(s.get(geb_key, geb_basis)):.2f}")
            e_geb.setFixedWidth(80)
            hbox = QHBoxLayout()
            hbox.addWidget(QLabel("Frist (Tage):"))
            hbox.addWidget(e_frist)
            hbox.addWidget(QLabel("Gebühr (EUR):"))
            hbox.addWidget(e_geb)
            holder = QWidget()
            holder.setLayout(hbox)
            fm.addRow(labels[stufe] + ":", holder)
            self.mahn_stufen_felder[stufe] = (e_frist, e_geb)
        outer.addWidget(gb_m)

        row = QHBoxLayout()
        b = QPushButton("Speichern")
        b.clicked.connect(self._speichern)
        row.addWidget(b)
        row.addStretch()
        outer.addLayout(row)
        from ui.bedienhinweise import als_kurzinfo
        for feld in (self.cb_skonto, self.e_skonto_prozent, self.e_skonto_tage,
                     self.e_mahn_frist, self.e_mahn_gebuehr,
                     *(feld for paar in self.mahn_stufen_felder.values() for feld in paar)):
            als_kurzinfo(feld, "Nur eine Vorbelegung. Der Wert kann pro Vorgang geändert werden.")
        outer.addStretch()

    def _speichern(self):
        try:
            prozent = float(self.e_skonto_prozent.text()
                            .replace(",", "."))
            tage = int(self.e_skonto_tage.text())
            frist = int(self.e_mahn_frist.text())
            gebuehr = float(self.e_mahn_gebuehr.text()
                            .replace(",", "."))
        except ValueError:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Bitte gültige Zahlen eingeben.")
        if not 0 <= prozent <= 100:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Skonto: 0–100 % erlaubt.")
        if tage < 1 or frist < 1:
            return QMessageBox.warning(
                self, "Zahlungsbedingungen",
                "Tage müssen mindestens 1 sein.")
        if gebuehr < 0:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Mahngebühr darf nicht negativ "
                                       "sein.")
        stufen = {}
        for stufe, (e_frist, e_geb) in self.mahn_stufen_felder.items():
            try:
                s_frist = int(e_frist.text())
                s_geb = float(e_geb.text().replace(",", "."))
            except ValueError:
                return QMessageBox.warning(
                    self, "Zahlungsbedingungen",
                    f"Bitte gültige Werte für die {stufe}. Mahnung "
                    "eingeben.")
            if s_frist < 1 or s_geb < 0:
                return QMessageBox.warning(
                    self, "Zahlungsbedingungen",
                    f"{stufe}. Mahnung: Frist ≥ 1 Tag, Gebühr ≥ 0 EUR.")
            stufen[stufe] = (s_frist, s_geb)
        s = load_settings()
        s.update({"skonto_aktiv": self.cb_skonto.isChecked(),
                  "skonto_prozent": prozent, "skonto_tage": tage,
                  "mahn_frist_tage": frist,
                  "mahn_gebuehr": round(gebuehr, 2)})
        for stufe, (s_frist, s_geb) in stufen.items():
            s[f"mahn_frist_tage_{stufe}"] = s_frist
            s[f"mahn_gebuehr_{stufe}"] = round(s_geb, 2)
        save_settings(s)
        QMessageBox.information(self, "Zahlungsbedingungen",
                                "Standardwerte gespeichert.")


class BondruckerPanel(QWidget):
    """Untertab 'Druckereinstellungen' – ALLE Druckeinstellungen an einem
    Ort: Bondrucker (Thermodrucker + Druckersprache + Bon-Optionen),
    A4-Dokumentdruck (Standarddrucker, Druckdialog ja/nein) und
    Papier/Druckbild des Bondruckers."""

    def __init__(self, app, owner):
        super().__init__()
        self.app, self.owner = app, owner
        s = owner.settings
        outer = QVBoxLayout(self)

        # A4 und Bondrucker getrennt und in der Reihenfolge der Verwendung.
        gb_a4 = QGroupBox("A4-Dokumentdruck")
        form_a4 = self._druckerformular(gb_a4)
        self.a4_combo = QComboBox()
        self.a4_combo.setMinimumWidth(300)
        self._fill_a4_drucker()
        form_a4.addRow("Drucker:", self._geraetezeile(
            self.a4_combo, self._fill_a4_drucker, "A4-Druckerliste aktualisieren"))
        self.a4_combo.setToolTip("Leere Auswahl verwendet den System-Standarddrucker.")
        self.cb_a4_dialog = QCheckBox("Druckdialog vor dem Drucken anzeigen")
        self.cb_a4_dialog.setChecked(bool(s.get("a4_druck_dialog", False)))
        form_a4.addRow(self.cb_a4_dialog)
        outer.addWidget(gb_a4)

        gb_d = QGroupBox("Bondruck")
        v_d = self._druckerformular(gb_d)
        self.printer_combo = QComboBox()
        self.printer_combo.setMinimumWidth(300)
        self._fill_printers()
        v_d.addRow("Drucker:", self._geraetezeile(
            self.printer_combo, self._fill_printers, "Bondruckerliste aktualisieren"))
        self.sprache_combo = QComboBox()
        for text, wert in SPRACHEN:
            self.sprache_combo.addItem(text, userData=wert)
        idx = self.sprache_combo.findData(
            s.get("drucker_sprache", DEFAULT_SPRACHE))
        self.sprache_combo.setCurrentIndex(max(0, idx))
        self.sprache_combo.setToolTip("Befehlssprache des Geräts; ändert nicht den Betriebssystem-Treiber.")
        v_d.addRow("Befehlssprache:", self.sprache_combo)
        self.cb_logo = QCheckBox("Logo auf Bons und Etiketten drucken")
        self.cb_logo.setChecked(s.get("logo_auf_bon", True))
        self.cb_logo.setToolTip("Die Logo-Option wird von Bon- und Etikettendruck gemeinsam verwendet.")
        v_d.addRow(self.cb_logo)
        self.cb_qr = QCheckBox("Girocode auf Bons bei Überweisung")
        self.cb_qr.setChecked(s.get("qr_auf_bon", True))
        v_d.addRow(self.cb_qr)

        # Getrennte Druckerprofile: derselbe physische Drucker darf in
        # beiden Comboboxen gewählt werden, die Befehlssprachen bleiben
        # jedoch unabhängig. ESC/POS unterstützt nur Endlosrollen.
        etikett = QGroupBox("Etikettendruck")
        el = self._druckerformular(etikett)
        self.etikett_combo = QComboBox()
        self._fill_etikett_printers()
        el.addRow("Drucker:", self._geraetezeile(
            self.etikett_combo, self._fill_etikett_printers, "Etikettendruckerliste aktualisieren"))
        self.etikett_combo.setToolTip("Derselbe physische Drucker ist in mehreren Profilen möglich.")
        self.etikett_sprache = QComboBox()
        for text, key in (("EPL2 (Labeldrucker)", "epl"),
                          ("ZPL II (Labeldrucker)", "zpl"),
                          ("ESC/POS (Bondrucker / Endlospapier)", "escpos")):
            self.etikett_sprache.addItem(text, key)
        self.etikett_sprache.setCurrentIndex(max(0, self.etikett_sprache.findData(
            s.get("etikett_sprache", "epl"))))
        self.etikett_sprache.setToolTip("Befehlssprache des Geräts; ändert nicht den Betriebssystem-Treiber.")
        el.addRow("Befehlssprache:", self.etikett_sprache)
        self.etikett_medium = QComboBox()
        for text, key in (("Endlospapier (ohne Sensor)", "endlos"),
                          ("Etiketten mit Lücke (GAP)", "luecke"),
                          ("Etiketten mit Schwarzmarke (MARK)", "marke")):
            self.etikett_medium.addItem(text, key)
        self.etikett_medium.setCurrentIndex(max(0, self.etikett_medium.findData(
            s.get("etikett_medium", "luecke"))))
        el.addRow("Medium / Sensor:", self.etikett_medium)
        self.etikett_fields = {}
        from core.etikettendruck import DEFAULT_ETIKETT
        for key, title in (("etikett_breite_mm", "Papierbreite (mm)"),
                           ("etikett_hoehe_mm", "Etikettenhöhe (mm)"),
                           ("etikett_abstand_mm", "Lücke / Marke (mm)"),
                           ("etikett_offset_mm", "Horiz. Versatz (mm)"),
                           ("etikett_oben_mm", "Oberer Freiraum (mm)"),
                           ("etikett_dpi", "Druckauflösung (dpi)"),
                           ("etikett_geschwindigkeit", "Geschwindigkeit (1–8)"),
                           ("etikett_dichte", "Druckdichte (0–15)"),
                           ("etikett_vorschub_mm", "Endlos-Vorschub (mm)")):
            field = QLineEdit(str(s.get(key, DEFAULT_ETIKETT[key])))
            field.setMaximumWidth(100)
            el.addRow(title + ":", field)
            self.etikett_fields[key] = field
        self.etikett_sprache.currentIndexChanged.connect(self._etikett_modus_aktualisieren)
        self.etikett_medium.currentIndexChanged.connect(self._etikett_modus_aktualisieren)
        self._etikett_modus_aktualisieren()
        hinweis = QLabel("Nur eine passende Druckersprache wählen! Ein reiner ESC/POS-Bondrucker "
                         "kann EPL/ZPL nicht interpretieren. Falsche Befehle können langen "
                         "Papiervorschub und blinkende Fehleranzeigen verursachen.")
        hinweis.setWordWrap(True)
        el.addRow(hinweis)
        form = v_d

        def spin(key, lo, hi, default):
            e = QLineEdit(str(s.get(key, default)))
            e.setFixedWidth(70)
            e.setProperty("range", (lo, hi))
            return e

        self.e_breite = spin("papier_breite_mm", 20, 120, 48)
        self.e_rand_l = spin("rand_links_dots", 0, 60, 10)
        self.e_rand_u = spin("rand_unten_dots", 0, 120, 16)
        self.e_dichte = spin("druck_dichte", 0, 15, 8)
        self.e_logo = spin("logo_skalierung", 10, 100, 60)
        self.e_qr = spin("qr_skalierung", 20, 100, 50)
        self.e_zeile = spin("zeilenabstand", 0, 20, 0)
        self.e_bon_speed = spin("bon_geschwindigkeit", 1, 6, 2)
        self.e_bon_copies = spin("bon_kopien", 1, 10, 1)
        self.e_bon_top = spin("bon_oben_dots", 0, 150, 8)
        self.e_bon_tear = spin("bon_vorschub_abriss_dots", 0, 120, 0)
        self.bon_abrissmodus = QComboBox()
        self.bon_abrissmodus.addItem("Manuelles Abreißen / Endlosrolle", "manuell")
        self.bon_abrissmodus.addItem("Peel-Off (nur ZPL-Etikettengerät)", "peel")
        self.bon_abrissmodus.setCurrentIndex(max(0, self.bon_abrissmodus.findData(
            s.get("bon_abrissmodus", "manuell"))))
        form.addRow("Geschwindigkeit (1–6):", self.e_bon_speed)
        form.addRow("Bon-Kopien (1–10):", self.e_bon_copies)
        form.addRow("Oberer Freiraum (Dots):", self.e_bon_top)
        form.addRow("Vorschub zum Abreißen (Dots):", self.e_bon_tear)
        form.addRow("Medienausgabe:", self.bon_abrissmodus)
        bon_warn = QLabel("Kein automatischer Cutter-Befehl: Nur für den Drucker "
                          "unterstützte Modi wählen. Erst Testbon drucken.")
        bon_warn.setWordWrap(True)
        form.addRow(bon_warn)
        self.cb_dither = QCheckBox("Logo mit Graustufen-Rasterung drucken "
                                   "(Dithering, empfohlen)")
        self.cb_dither.setChecked(bool(s.get("logo_dither", True)))
        form.addRow("Papierbreite (mm):", self.e_breite)
        form.addRow("Rand links (Dots):", self.e_rand_l)
        form.addRow("Vorschub unten (Dots):", self.e_rand_u)
        form.addRow("Druckdichte (0–15):", self.e_dichte)
        form.addRow("Logo-Breite (% Papier):", self.e_logo)
        form.addRow("Girocode-Breite (% Papier):", self.e_qr)
        form.addRow("Zusatz-Zeilenabstand (Dots):", self.e_zeile)
        form.addRow(self.cb_dither)
        b_test = QPushButton("Testbon drucken")
        b_test.setProperty("class", "secondary")
        b_test.clicked.connect(self._testdruck)
        v_d.addRow("", b_test)
        b_et = QPushButton("Testetikett drucken (1 Exemplar)")
        b_et.setProperty("class", "secondary")
        b_et.clicked.connect(self._testetikett)
        el.addRow("", b_et)

        outer.addWidget(gb_d)
        outer.addWidget(etikett)
        row = QHBoxLayout()
        b = QPushButton("Speichern")
        b.clicked.connect(self._save)
        row.addWidget(b)
        row.addStretch()
        outer.addLayout(row)
        outer.addStretch()

    @staticmethod
    def _druckerformular(box):
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return form

    @staticmethod
    def _geraetezeile(combo, laden, hilfe):
        from PySide6.QtCore import QSize
        from ui.shell import svg_icon

        button = QPushButton()
        button.setObjectName("druckerlisteAktualisieren")
        button.setProperty("class", "secondary")
        button.setFixedSize(32, 30)
        button.setStyleSheet("QPushButton#druckerlisteAktualisieren { padding: 0px; }")
        button.setIcon(svg_icon('<path d="M20 5v5h-5M20 10a8 8 0 1 0-1.6 8.2"/>',
                                combo.palette().text().color().name(), size=18))
        button.setIconSize(QSize(18, 18))
        button.setToolTip(hilfe)
        button.setAccessibleName(hilfe)

        def aktualisieren():
            bisher = combo.currentText()
            laden()
            if bisher and bisher != KEIN_DRUCKER and combo.findText(bisher) < 0:
                combo.addItem(bisher)
                combo.setItemData(combo.count() - 1, "Derzeit nicht in der System-Druckerliste.", Qt.ToolTipRole)
            if bisher != KEIN_DRUCKER and combo.findText(bisher) >= 0:
                combo.setCurrentText(bisher)

        button.clicked.connect(aktualisieren)
        row = QHBoxLayout()
        row.addWidget(combo, 1)
        row.addWidget(button)
        return row

    def _fill_printers(self):
        """Bondrucker-Combo füllen (Druckerliste vom System)."""
        current = self.printer_combo.currentText() \
            or self.owner.settings.get("etikettendrucker", "")
        self.printer_combo.clear()
        printers, fehler = _list_printers()
        if printers:
            self.printer_combo.addItem("")
            self.printer_combo.addItems(printers)
        else:
            self.printer_combo.addItem(KEIN_DRUCKER)
            if fehler:
                QMessageBox.warning(self, "Druckererkennung", fehler)
        if current and current != KEIN_DRUCKER:
            idx = self.printer_combo.findText(current)
            if idx >= 0:
                self.printer_combo.setCurrentIndex(idx)

    def _fill_etikett_printers(self):
        current = (self.etikett_combo.currentText()
                   if self.etikett_combo.count() else "") or self.owner.settings.get("etikett_drucker", "")
        names, _ = _list_printers()
        self.etikett_combo.clear()
        self.etikett_combo.addItem("")
        self.etikett_combo.addItems(names)
        if current and self.etikett_combo.findText(current) < 0:
            self.etikett_combo.addItem(current)
        self.etikett_combo.setCurrentText(current)

    def _etikett_modus_aktualisieren(self, *_):
        escpos = self.etikett_sprache.currentData() == "escpos"
        if escpos:
            index = self.etikett_medium.findData("endlos")
            self.etikett_medium.setCurrentIndex(index)
        self.etikett_medium.setEnabled(not escpos)
        for key in ("etikett_hoehe_mm", "etikett_abstand_mm"):
            if hasattr(self, "etikett_fields"):
                self.etikett_fields[key].setEnabled(not escpos)

    def _fill_a4_drucker(self):
        """A4-Standarddrucker-Combo füllen (Eintrag '' = Systemstandard)."""
        current = self.a4_combo.currentText() \
            or self.owner.settings.get("a4_drucker", "")
        self.a4_combo.clear()
        self.a4_combo.addItem("")
        self.a4_combo.setItemData(0, "System-Standarddrucker verwenden",
                                  Qt.ToolTipRole)
        printers, _fehler = _list_printers()
        self.a4_combo.addItems(printers)
        if current:
            idx = self.a4_combo.findText(current)
            if idx >= 0:
                self.a4_combo.setCurrentIndex(idx)

    def _save(self, quiet=False):
        try:
            for key, e in (("papier_breite_mm", self.e_breite),
                           ("rand_links_dots", self.e_rand_l),
                           ("rand_unten_dots", self.e_rand_u),
                           ("druck_dichte", self.e_dichte),
                           ("logo_skalierung", self.e_logo),
                           ("qr_skalierung", self.e_qr),
                           ("zeilenabstand", self.e_zeile),
                           ("bon_geschwindigkeit", self.e_bon_speed),
                           ("bon_kopien", self.e_bon_copies),
                           ("bon_oben_dots", self.e_bon_top),
                           ("bon_vorschub_abriss_dots", self.e_bon_tear)):
                lo, hi = e.property("range")
                v = float(e.text().replace(",", "."))
                if not lo <= v <= hi:
                    raise ValueError(f"{key}: {lo}–{hi} erlaubt.")
                self.owner.settings[key] = v
        except ValueError as exc:
            QMessageBox.warning(self, "Eingabe", str(exc))
            return False
        from core.etikettendruck import profil
        try:
            cfg = {key: w.text().replace(",", ".") for key, w in
                   self.etikett_fields.items()}
            cfg["etikett_sprache"] = self.etikett_sprache.currentData()
            cfg["etikett_medium"] = self.etikett_medium.currentData()
            cfg = profil(cfg)
        except ValueError as exc:
            QMessageBox.warning(self, "Etikettenprofil", str(exc))
            return False
        for key in self.etikett_fields:
            self.owner.settings[key] = cfg[key]
        self.owner.settings["etikett_drucker"] = self.etikett_combo.currentText()
        self.owner.settings["etikett_sprache"] = cfg["etikett_sprache"]
        self.owner.settings["etikett_medium"] = cfg["etikett_medium"]
        drucker = self.printer_combo.currentText()
        if drucker == KEIN_DRUCKER:
            drucker = ""
        self.owner.settings.update({
            "bon_abrissmodus": self.bon_abrissmodus.currentData(),
            "etikettendrucker": drucker,
            "drucker_sprache": self.sprache_combo.currentData()
            or DEFAULT_SPRACHE,
            "logo_auf_bon": self.cb_logo.isChecked(),
            "qr_auf_bon": self.cb_qr.isChecked(),
            "a4_drucker": self.a4_combo.currentText().strip(),
            "a4_druck_dialog": self.cb_a4_dialog.isChecked(),
            "logo_dither": self.cb_dither.isChecked(),
        })
        if (self.owner.settings["bon_abrissmodus"] == "peel"
                and self.owner.settings["drucker_sprache"] != "zpl"):
            QMessageBox.warning(self, "Bonprofil", "Peel-Off wird nur durch ZPL unterstützt.")
            return False
        save_settings(self.owner.settings)
        # Bondrucker live in die App syncen (kb_printer_combo)
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "_sync_bon_drucker"):
            try:
                app._sync_bon_drucker()
            except Exception:
                pass
        if not quiet:
            QMessageBox.information(self, "Druckereinstellungen",
                                    "Druckeinstellungen gespeichert.")
        return True

    def _testetikett(self):
        """Genau ein Etikett, kein Dauerjob. Erst Vorschau/Profil prüfen."""
        if not self._save(quiet=True):
            return
        printer = self.owner.settings.get("etikett_drucker", "")
        if not printer:
            return QMessageBox.warning(self, "Testetikett",
                                       "Bitte Etikettendrucker auswählen.")
        from core.etikettendruck import etiketten_bytes
        from core.drucker import send_raw_windows, send_raw_cups
        try:
            data = etiketten_bytes("Testetikett FelxiSuite Lite", 9.90, "TEST-001",
                                   settings=self.owner.settings)
            if platform.system() == "Windows":
                send_raw_windows(printer, data)
            else:
                send_raw_cups(printer, data)
            QMessageBox.information(self, "Testetikett",
                                    "Ein Testetikett wurde an den Drucker gesendet. "
                                    "Wenn Vorschub oder Ausrichtung nicht stimmen, "
                                    "Sensor/Abstand/Offset in den Einstellungen prüfen.")
        except Exception as exc:
            QMessageBox.critical(self, "Testetikett", str(exc))

    def _testdruck(self):
        if not self._save(quiet=True):
            return
        from bon.builder import build_custom_bon_bytes
        from bon.metrics import amount_line
        from core.drucker import send_raw_windows, send_raw_cups
        drucker = self.owner.settings.get("etikettendrucker", "")
        if not drucker:
            return QMessageBox.warning(self, "Testdruck",
                                       "Kein Bondrucker gewählt "
                                       "(Druckereinstellungen).")
        instr = [("text", "TESTDRUCK", 3), ("spacer", 6), ("line",),
                 ("spacer", 14), ("text", "0123456789" * 4, 1),
                 ("text", amount_line("GESAMT:", "100.00 EUR", 3), 3),
                 ("text", amount_line("Rechtsbuendig-Test:",
                                      "9999.99 EUR", 1), 1)]
        try:
            data = build_custom_bon_bytes(instr)
            if platform.system() == "Windows":
                send_raw_windows(drucker, data)
            else:
                send_raw_cups(drucker, data)
        except Exception as exc:
            QMessageBox.critical(self, "Druckfehler", str(exc))
