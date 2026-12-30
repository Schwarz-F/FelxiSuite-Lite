"""Personaldialoge (aus dem Personal-Hauptmodul extrahiert).

Der bisherige Import ``from personal import MitarbeiterFormDialog`` bleibt
über Reexport erhalten. Qt und Datenzugriff werden separat bezogen.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox,
    QTabWidget, QTextEdit, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)
from ui.formular_zeitfelder import DatumIsoFeld, UhrzeitFeld
from ui.placeholder_images import set_placeholder
from core import auth as _auth
from core import storage as _S
from core.firmenprofile import profilnamen as _profilnamen
from core.payroll import daten as _daten
from core.payroll import feiertage as _ft
from core.payroll import dienstplan as _plan
from core.payroll import zeitregeln as _zeit



# ================================================================ Dialoge
class KontoZuweisungDialog(QDialog):
    """Minimaler Dialog: Software-Konto einem Mitarbeiter zuordnen
    (oder lösen). Beidseitig gespiegelt über core.auth.zuordnung_setzen."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Software-Konto zuweisen")
        self.ergebnis = None
        form = QFormLayout(self)
        self.cb_ma = QComboBox()
        for m in parent._aktive():
            self.cb_ma.addItem(m.get("name", m["persnr"]), m["persnr"])
        self.cb_login = QComboBox()
        self.cb_login.addItem("— kein Konto —", "")
        for b in _auth.load_benutzer():
            if b.get("aktiv", True):
                self.cb_login.addItem(
                    f"{b.get('login')} ({b.get('name', '')})".strip(),
                    b.get("login"))
        # Vorbelegung: vorhandene Zuordnung des gewählten Mitarbeiters
        def _vorbelegen():
            persnr = self.cb_ma.currentData()
            if not persnr:
                return
            login = _auth.login_fuer_mitarbeiter(persnr)
            i = self.cb_login.findData(login or "")
            self.cb_login.setCurrentIndex(i if i >= 0 else 0)
        _vorbelegen()
        self.cb_ma.currentIndexChanged.connect(lambda *_: _vorbelegen())
        form.addRow("Mitarbeiter:", self.cb_ma)
        form.addRow("Software-Konto:", self.cb_login)
        hint = QLabel("Ein Mitarbeiter kann nur EIN Konto haben. Mit "
                      "'— kein Konto —' wird die Zuordnung gelöst.")
        hint.setStyleSheet("color:#8a8a8a; font-size:11px;")
        hint.setWordWrap(True)
        form.addRow(hint)
        row = QHBoxLayout()
        b_ok = QPushButton("Zuweisen")
        b_ok.clicked.connect(self._ok)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_abbruch)
        row.addWidget(b_ok)
        form.addRow(row)

    def _ok(self):
        if not self.cb_ma.currentData():
            return QMessageBox.information(self, "Konto",
                                           "Mitarbeiter wählen.")
        self.ergebnis = (self.cb_ma.currentData(),
                         self.cb_login.currentData() or "")
        self.accept()


class ZeitBuchungDialog(QDialog):
    def __init__(self, parent, eintrag):
        super().__init__(parent)
        self.setWindowTitle("Zeitbuchung bearbeiten")
        self.ergebnis = None
        form = QFormLayout(self)
        self.cb_ma = QComboBox()
        for m in parent._aktive():
            self.cb_ma.addItem(m.get("name", m["persnr"]), m["persnr"])
        idx = self.cb_ma.findData(eintrag.get("persnr"))
        if idx >= 0:
            self.cb_ma.setCurrentIndex(idx)
        self.e_datum = DatumIsoFeld()
        self.e_datum.setText(eintrag.get("datum", ""))
        self.e_von = UhrzeitFeld()
        self.e_von.setText(eintrag.get("von", ""))
        self.e_bis = UhrzeitFeld()
        self.e_bis.setText(eintrag.get("bis", ""))
        self.sp_pause = QSpinBox()
        self.sp_pause.setRange(0, 600)
        self.sp_pause.setValue(int(eintrag.get("pause_min") or 0))
        self.cb_typ = QComboBox()
        self.cb_typ.addItems(["arbeit", "urlaub", "krank",
                              "ueberstundenabbau", "sonstige"])
        self.cb_typ.setCurrentText(eintrag.get("typ") or "arbeit")
        form.addRow("Mitarbeiter:", self.cb_ma)
        form.addRow("Datum:", self.e_datum)
        form.addRow("Von:", self.e_von)
        form.addRow("Bis:", self.e_bis)
        form.addRow("Pause:", self.sp_pause)
        form.addRow("Typ:", self.cb_typ)
        row = QHBoxLayout()
        b_ok = QPushButton("OK")
        b_ok.clicked.connect(self._ok)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_ok)
        row.addWidget(b_abbruch)
        form.addRow(row)

    def _ok(self):
        self.ergebnis = {
            "persnr": self.cb_ma.currentData(), "datum": self.e_datum.text().strip(),
            "von": self.e_von.text().strip(), "bis": self.e_bis.text().strip(),
            "pause_min": self.sp_pause.value(),
            "typ": self.cb_typ.currentText()}
        self.accept()


class SchichtDialog(QDialog):
    def __init__(self, parent, schicht, jahr, kw, wochentag):
        super().__init__(parent)
        self.setWindowTitle(f"Schicht KW{kw} – {_plan.TAGE[wochentag]}")
        self.ergebnis = None
        form = QFormLayout(self)
        self.e_von = UhrzeitFeld()
        self.e_von.setText(schicht.get("von", "") if schicht else "")
        self.e_bis = UhrzeitFeld()
        self.e_bis.setText(schicht.get("bis", "") if schicht else "")
        self.sp_pause = QSpinBox()
        self.sp_pause.setRange(0, 600)
        self.sp_pause.setValue(int((schicht or {}).get("pause_min") or 0))
        self.sp_stunden = QDoubleSpinBox()
        self.sp_stunden.setRange(0, 24)
        self.sp_stunden.setDecimals(2)
        self.sp_stunden.setSpecialValueText("automatisch")
        if schicht and schicht.get("geplante_stunden") is not None:
            self.sp_stunden.setValue(float(schicht["geplante_stunden"]))
        self.e_notiz = QLineEdit((schicht or {}).get("notiz", ""))
        form.addRow("Von (HH:MM):", self.e_von)
        form.addRow("Bis (HH:MM):", self.e_bis)
        form.addRow("Pause:", self.sp_pause)
        form.addRow("Geplante Std.:", self.sp_stunden)
        form.addRow("Notiz:", self.e_notiz)
        row = QHBoxLayout()
        b_ok = QPushButton("OK")
        b_ok.clicked.connect(self._ok)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._loeschen)
        b_del.setVisible(bool(schicht))
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_ok)
        row.addWidget(b_del)
        row.addWidget(b_abbruch)
        form.addRow(row)

    def _ok(self):
        self.ergebnis = {
            "von": self.e_von.text().strip(), "bis": self.e_bis.text().strip(),
            "pause_min": self.sp_pause.value(),
            "geplante_stunden": self.sp_stunden.value() or None,
            "notiz": self.e_notiz.text().strip()}
        self.accept()

    def _loeschen(self):
        self.ergebnis = None
        self.accept()


class WocheKopierenDialog(QDialog):
    def __init__(self, parent, jahr, kw):
        super().__init__(parent)
        self.ergebnis = None
        form = QFormLayout(self)
        self.sp_q_jahr = QSpinBox()
        self.sp_q_jahr.setRange(2000, 2100)
        self.sp_q_jahr.setValue(jahr)
        self.sp_q_kw = QSpinBox()
        self.sp_q_kw.setRange(1, 53)
        self.sp_q_kw.setValue(kw)
        self.sp_z_jahr = QSpinBox()
        self.sp_z_jahr.setRange(2000, 2100)
        self.sp_z_jahr.setValue(jahr)
        self.sp_z_kw = QSpinBox()
        self.sp_z_kw.setRange(1, 53)
        self.sp_z_kw.setValue(kw + 1)
        form.addRow("Quelle – Jahr:", self.sp_q_jahr)
        form.addRow("Quelle – KW:", self.sp_q_kw)
        form.addRow("Ziel – Jahr:", self.sp_z_jahr)
        form.addRow("Ziel – KW:", self.sp_z_kw)
        row = QHBoxLayout()
        b_ok = QPushButton("Kopieren")
        b_ok.clicked.connect(self._ok)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_ok)
        row.addWidget(b_abbruch)
        form.addRow(row)

    def _ok(self):
        self.ergebnis = {"quell_jahr": self.sp_q_jahr.value(),
                         "quell_kw": self.sp_q_kw.value(),
                         "ziel_jahr": self.sp_z_jahr.value(),
                         "ziel_kw": self.sp_z_kw.value()}
        self.accept()


class FeiertagDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.ergebnis = None
        form = QFormLayout(self)
        self.e_datum = DatumIsoFeld()
        self.e_datum.setText(date.today().isoformat())
        self.e_name = QLineEdit("Betriebsfeiertag")
        form.addRow("Datum:", self.e_datum)
        form.addRow("Name:", self.e_name)
        row = QHBoxLayout()
        b_ok = QPushButton("OK")
        b_ok.clicked.connect(self._ok)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_ok)
        row.addWidget(b_abbruch)
        form.addRow(row)

    def _ok(self):
        self.ergebnis = {"datum": self.e_datum.text().strip(),
                         "name": self.e_name.text().strip() or "Betriebsfeiertag"}
        self.accept()


class EntgeltartDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.ergebnis = None
        form = QFormLayout(self)
        self.e_key = QLineEdit()
        self.e_bez = QLineEdit()
        self.cb_richtung = QComboBox()
        self.cb_richtung.addItems(["entgelt", "abzug"])
        self.cb_steuer = QCheckBox("steuerpflichtig")
        self.cb_steuer.setChecked(True)
        self.cb_sv = QCheckBox("SV-pflichtig")
        self.cb_sv.setChecked(True)
        self.cb_laufend = QCheckBox("laufend (sonst Einmalzahlung)")
        self.cb_laufend.setChecked(True)
        form.addRow("Key:", self.e_key)
        form.addRow("Bezeichnung:", self.e_bez)
        form.addRow("Richtung:", self.cb_richtung)
        form.addRow("", self.cb_steuer)
        form.addRow("", self.cb_sv)
        form.addRow("", self.cb_laufend)
        row = QHBoxLayout()
        b_ok = QPushButton("OK")
        b_ok.clicked.connect(self._ok)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addWidget(b_ok)
        row.addWidget(b_abbruch)
        form.addRow(row)

    def _ok(self):
        key = self.e_key.text().strip()
        if not key or not self.e_bez.text().strip():
            return QMessageBox.information(self, "Entgeltart",
                                           "Key und Bezeichnung angeben.")
        self.ergebnis = {"key": key, "bezeichnung": self.e_bez.text().strip(),
                         "richtung": self.cb_richtung.currentText(),
                         "steuerpflichtig": self.cb_steuer.isChecked(),
                         "sv_pflichtig": self.cb_sv.isChecked(),
                         "laufend": self.cb_laufend.isChecked(),
                         "berechnungsart": "betrag"}
        self.accept()


class MitarbeiterFormDialog(QDialog):
    """Anlegen/Bearbeiten eines Mitarbeiters: Foto + komplettes Formular
    (Stamm-, Payroll-, SV-, BG- und Bankdaten) in einem Dialog."""

    def __init__(self, parent, m=None, *, server_company=None):
        super().__init__(parent)
        self._server_company=server_company
        if server_company is not None:
            self._build_server_master(m);return
        self._persnr_original = (m or {}).get("persnr", "")
        self.konto_wahl = ""                # gewähltes Login (nach OK)
        self.setWindowTitle("Mitarbeiter anlegen" if not m
                            else f"Mitarbeiter bearbeiten: "
                                 f"{m.get('name') or m.get('persnr', '')}")
        self.resize(1020, 700)
        v = QVBoxLayout(self)
        haupt = QHBoxLayout()
        # Das Formular hat inzwischen 26 Zeilen (u. a. die frueher nicht
        # eintragbaren DATEV-Vordruckfelder) – rollbar, damit es auch auf
        # kleinen Bildschirmen vollstaendig erreichbar bleibt (Design-
        # Richtlinie: hohe Formulare nie blind hoeher resize'n).
        from ui.responsive_forms import form_scroll
        schieber_innen = QWidget()
        haupt.setContentsMargins(8, 8, 8, 0)
        schieber_innen.setLayout(haupt)
        schieber = form_scroll(schieber_innen, rahmen=False)
        # Sachlich gruppierte Personal-Registerkarten anstelle einer
        # einzigen, überlangen Stammdaten-Maske und eines Eigenschaften-Tabs.
        self.editor_tabs = QTabWidget()
        self.editor_tabs.addTab(schieber, "Persönlich")
        v.addWidget(self.editor_tabs, 1)

        # ---- Foto-Panel (links) ----
        foto_col = QVBoxLayout()
        self.lbl_foto = QLabel("Kein Foto")
        self.lbl_foto.setFixedSize(150, 190)
        self.lbl_foto.setAlignment(Qt.AlignCenter)
        self.lbl_foto.setScaledContents(False)
        self.lbl_foto.setStyleSheet(
            "QLabel { border: 1px solid #3a3a3a; background: #262626; }")
        set_placeholder(self.lbl_foto, "person_placeholder.svg")
        foto_col.addWidget(self.lbl_foto)
        b_foto = QPushButton("Foto wählen …")
        b_foto.setProperty("class", "secondary")
        b_foto.clicked.connect(self._foto_waehlen)
        foto_col.addWidget(b_foto)
        self.b_foto_weg = QPushButton("Foto entfernen")
        self.b_foto_weg.setProperty("class", "secondary")
        self.b_foto_weg.clicked.connect(self._foto_entfernen)
        foto_col.addWidget(self.b_foto_weg)
        foto_col.addStretch()
        haupt.addLayout(foto_col)
        self._foto_temp = None             # neue Datei (Quellpfad)
        self._foto_geloescht = False

        # ---- Formular (rechts) ----
        gb = QGroupBox("Persönliche Daten")
        haupt.addWidget(gb, 1, Qt.AlignTop)
        form = QGridLayout(gb)
        form.setColumnMinimumWidth(1, 180)
        form.setColumnMinimumWidth(3, 180)
        form.setColumnStretch(1, 3)
        form.setColumnStretch(3, 3)
        self._personal_formulare = [(0, 6, form)]

        def fachregister(titel, start, ende):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(8, 8, 8, 0)
            gruppe = QGroupBox(titel)
            g = QGridLayout(gruppe)
            g.setColumnStretch(1, 3)
            g.setColumnStretch(3, 3)
            g.setHorizontalSpacing(12)
            from ui.responsive_forms import DETAIL_FELDABSTAND
            g.setVerticalSpacing(DETAIL_FELDABSTAND)
            page_layout.addWidget(gruppe)
            page_layout.addStretch()
            self.editor_tabs.addTab(form_scroll(page, rahmen=False, detail=True), titel)
            self._personal_formulare.append((start, ende, g))
            return g

        fachregister("Beschäftigung", 7, 10)
        fachregister("Steuern", 11, 13)
        fachregister("Sozialversicherung", 14, 17)
        fachregister("Bankdaten", 18, 19)
        fachregister("Berufsgenossenschaft", 20, 21)
        datev_form = fachregister("Entgelt & DATEV", 22, 25)
        sonstiges_form = fachregister("Notizen & Zugang", 26, 27)
        self.e_persnr = QLineEdit()
        self.e_persnr.setReadOnly(True)
        self.e_vorname = QLineEdit()
        self.e_nachname = QLineEdit()
        self.e_anrede = QComboBox()
        self.e_anrede.addItems(["", "Herr", "Frau", "Divers"])
        self.e_geburt = DatumIsoFeld()
        self.e_adresse = QLineEdit()
        self.e_telefon = QLineEdit()
        self.e_email = QLineEdit()
        self.e_eintritt = DatumIsoFeld()
        self.e_austritt = DatumIsoFeld()
        self.cb_aktiv = QCheckBox("aktiv")
        self.cb_aktiv.setChecked(True)
        self.e_position = QLineEdit()
        self.e_abteilung = QLineEdit()
        self.e_unternehmen = QComboBox()
        self.e_unternehmen.setEditable(False)
        self.e_unternehmen.setToolTip("Jeder Mitarbeiter gehört genau einem Unternehmen/Firmenprofil.")
        self.e_unternehmen.addItem("— aktuelles Unternehmen —", "")
        for _profilname in _profilnamen():
            self.e_unternehmen.addItem(_profilname, _profilname)
        self.az_modell = QComboBox()
        self.az_modell.addItems(["Vollzeit", "Teilzeit", "Minijob",
                                 "Ausbildung", "Freelance"])
        self.lohnart = QComboBox()
        self.lohnart.addItems(["Stundenlohn", "Monatsgehalt"])
        self.e_satz = QDoubleSpinBox()
        self.e_satz.setRange(0, 999999)
        self.e_satz.setDecimals(2)
        self.e_wochenstunden = QDoubleSpinBox()
        self.e_wochenstunden.setRange(0, 60)
        self.e_wochenstunden.setValue(40)
        self.e_urlaub = QSpinBox()
        self.e_urlaub.setRange(0, 60)
        self.e_urlaub.setValue(24)
        # ---- Steuer ----
        self.e_steuerid = QLineEdit()
        self.e_steuerid.setPlaceholderText(
            "11-stellige Steuer-Identifikationsnummer")
        self.cb_stkl = QComboBox()
        self.cb_stkl.addItems(["1", "2", "3", "4", "5", "6"])
        self.e_kinder = QDoubleSpinBox()
        self.e_kinder.setRange(0, 10)
        self.e_kinder.setDecimals(1)
        self.cb_kirche = QComboBox()
        self.cb_kirche.addItems(["", "evangelisch", "katholisch", "sonstige"])
        self.cb_bundesland = QComboBox()
        self.cb_bundesland.addItems(_ft._BUNDESLAENDER)
        self.cb_bundesland.setCurrentText("Nordrhein-Westfalen")
        # ---- SV ----
        self.e_svnr = QLineEdit()
        self.e_svnr.setPlaceholderText("nn jjmmtt b nnn p")
        self.e_kasse = QLineEdit()
        self.e_kasse.setPlaceholderText("Betriebsnr. der Krankenkasse")
        self.e_kvz = QDoubleSpinBox()
        self.e_kvz.setRange(0, 10)
        self.e_kvz.setDecimals(2)
        self.e_kvz.setValue(2.9)
        self.cb_pvz = QCheckBox("kinderlos")
        self.cb_pvz.setToolTip("PV-Zuschlag +0,6 % (kinderlos ab 23)")
        self.e_pva = QSpinBox()
        self.e_pva.setRange(0, 10)
        self.cb_sachsen = QCheckBox("Sachsen")
        self.cb_sachsen.setToolTip("PV-Aufteilung Sachsen (+0,5 % AN-Anteil)")
        self.cb_krv = QCheckBox("rentenversichert")
        self.cb_krv.setToolTip("Sonst: rentenversicherungsfrei")
        # PAP: KRV = 0 (pflichtversichert) bildet die Renten-Vorsorgepauschale,
        # KRV = 1 nicht (VSPR = 0) -> hoehere Lohnsteuer. Die Checkbox ist
        # standardmaessig UNMARKIERT, waehrend ergebnis() sie ausnahmslos
        # schreibt – ohne diese Vorbelegung haette JEDE neue Anlage
        # krv = 1 (rentenversicherungsfrei) erhalten und die Vorsorgepauschale
        # gefehlt. entspricht MITARBEITER_STANDARD["krv"] = 0.
        self.cb_krv.setChecked(True)
        # SV-Modus: "" = automatische Klassifizierung nach beitragspflichtigem
        # Monatsentgelt, sonst Erzwingung von minijob/midijob/normal.
        self.cb_sv_modus = QComboBox()
        self.cb_sv_modus.addItem("— automatisch —", "")
        self.cb_sv_modus.addItem("Minijob (pauschal)", "minijob")
        self.cb_sv_modus.addItem("Midijob (Übergangsbereich)", "midijob")
        self.cb_sv_modus.addItem("Normal (voll)", "normal")
        self.cb_sv_modus.setToolTip(
            "Automatisch = Klassifizierung nach dem regelmaessig\n"
            "erwarteten Monatsentgelt (Sollstunden x Satz) gem.\n"
            "§ 17a / § 20 Abs. 2a SGB IV (vorausschauende Betrachtung).\n"
            "Festlegung erzwingt den Modus, z. B. wenn die\n"
            "Regelarbeitszeit nicht in den Stammdaten steht.")
        self.cb_kv_erm = QCheckBox("KV ermäßigt")
        self.cb_kv_erm.setToolTip(
            "Ermäßigter KV-Satz 14,0 % statt 14,6 % (§ 243 SGB V)")
        self.e_pva.setToolTip("Anzahl der Kinder unter 25 (PV-Kennung 1–5)")
        # ---- DATEV-Vordruck LOGN16 – Felder ohne bisherige Eingabe ----
        self.e_faktor = QDoubleSpinBox()
        self.e_faktor.setRange(0, 9.999)
        self.e_faktor.setDecimals(3)
        self.e_faktor.setSingleStep(0.001)
        self.e_faktor.setSpecialValueText("—")
        self.e_faktor.setToolTip(
            "Lohnsteuer-Faktor (Steuerklasse IV mit Faktor).\n"
            "0 = kein Faktor, das Vordruckfeld bleibt leer.")
        self.cb_pv_marker = QComboBox()
        self.cb_pv_marker.addItem("— automatisch —", None)
        for _text in ("E", "1", "2", "3", "4", "5", "— leer —"):
            self.cb_pv_marker.addItem(
                _text if _text != "— leer —" else "(leer)",
                "" if _text == "— leer —" else _text)
        self.cb_pv_marker.setToolTip(
            "PV-Kennung der Sozialversicherungs-Spalte:\n"
            "1–5 = Anzahl der Kinder, E = Elterneigenschaft nachgewiesen\n"
            "ohne Anzahl, leer = keine Kennung.\n"
            "„automatisch“ leitet den Wert aus PV-Kinder und kinderlos ab.")
        self.cb_dba = QCheckBox("DBA")
        self.cb_dba.setToolTip(
            "Doppelbesteuerungsabkommen (Kopffeld des Vordrucks)")
        self.cb_mfb = QCheckBox("Mehrfachbeschäftigung")
        self.cb_mfb.setToolTip(
            "MFB: Mehrfachbeschäftigung (Kopffeld des Vordrucks)")
        self.e_pgrs = QLineEdit()
        self.e_pgrs.setPlaceholderText("101")
        self.e_pgrs.setMaxLength(6)
        self.e_pgrs.setToolTip(
            "Personengruppenschlüssel (PGRS) der Sozialversicherung")
        self.e_bgrs = QLineEdit()
        self.e_bgrs.setPlaceholderText("1110")
        self.e_bgrs.setMaxLength(6)
        self.e_bgrs.setToolTip("Beitragsgruppenschlüssel (BGRS), 4-stellig")
        self.e_uml = QLineEdit()
        self.e_uml.setMaxLength(2)
        self.e_uml.setPlaceholderText("1")
        self.e_uml.setToolTip(
            "Umlage-Kennung der Spalte „Um.“ des DATEV-Vordrucks\n"
            "(DATEV: abweichende Umlage je Mitarbeiter).")
        self.e_uebertrag_vj = QSpinBox()
        self.e_uebertrag_vj.setRange(0, 60)
        self.e_uebertrag_vj.setSpecialValueText("—")
        self.e_uebertrag_vj.setToolTip(
            "Vorjahres-Resturlaub in Tagen – Vordruckfeld „VJ Url. üb.“")
        # ---- Entgeltbescheinigung: Rest-/Auszahlungsbetraege ----
        for _name in ("e_zuksich", "e_pfand", "e_darlehen", "e_kug"):
            _feld = QDoubleSpinBox()
            _feld.setRange(0, 999999)
            _feld.setDecimals(2)
            _feld.setSpecialValueText("—")
            setattr(self, _name, _feld)
        self.e_zuksich.setToolTip(
            "Betrag des Entgeltbescheinigungs-Feldes\n"
            "„P. verst. Zuk.sich.“")
        self.e_pfand.setToolTip("Verbleibende Pfändung (Restbetrag)")
        self.e_darlehen.setToolTip("Verbleibendes Darlehen (Restbetrag)")
        self.e_kug.setToolTip("Ausgezahltes Kurzarbeitergeld")
        # ---- BG ----
        self.e_bg_name = QLineEdit()
        self.e_bg_betrnr = QLineEdit()
        self.e_bg_gts = QLineEdit()
        self.e_bg_satz = QDoubleSpinBox()
        self.e_bg_satz.setRange(0, 1000)
        self.e_bg_satz.setDecimals(2)
        self.e_bg_satz.setSpecialValueText("—")
        # ---- Bank/Notizen ----
        self.e_iban = QLineEdit()
        self.e_bic = QLineEdit()
        self.e_bankname = QLineEdit()
        self.e_notizen = QTextEdit()
        self.e_notizen.setMaximumHeight(60)
        self.cb_freibetrag = QDoubleSpinBox()
        self.cb_freibetrag.setRange(0, 100000)
        self.cb_freibetrag.setDecimals(2)
        # ---- Software-Konto (Anmeldung & Stempeluhr) ----
        self.cb_konto = QComboBox()
        self.cb_konto.addItem("— kein Konto —", "")
        for b in _auth.load_benutzer():
            if b.get("aktiv", True):
                self.cb_konto.addItem(
                    f"{b.get('login')} ({b.get('name', '')})".strip(),
                    b.get("login"))

        def add(zeile, spalte, label, widget, breite=1):
            for start, ende, g in self._personal_formulare:
                if start <= zeile <= ende:
                    r = zeile - start
                    g.addWidget(QLabel(label), r, spalte)
                    g.addWidget(widget, r, spalte + 1, 1, breite)
                    return
            raise ValueError(f"Kein Personal-Register für Formularzeile {zeile}")

        add(0, 0, "Personalnummer:", self.e_persnr)
        add(0, 2, "Anrede:", self.e_anrede)
        add(1, 0, "Vorname:", self.e_vorname)
        add(1, 2, "Nachname:", self.e_nachname)
        add(2, 0, "Geburtsdatum:", self.e_geburt)
        add(2, 2, "Telefon:", self.e_telefon)
        add(3, 0, "Adresse:", self.e_adresse, 3)
        add(4, 0, "E-Mail:", self.e_email, 3)
        add(5, 0, "Eintritt:", self.e_eintritt)
        add(5, 2, "Austritt:", self.e_austritt)
        add(6, 0, "Position:", self.e_position)
        add(6, 2, "Abteilung:", self.e_abteilung)
        add(7, 0, "Unternehmen:", self.e_unternehmen)
        add(7, 2, "Arbeitszeit:", self.az_modell)
        add(8, 0, "Status:", self.cb_aktiv)
        add(8, 2, "Lohnart:", self.lohnart)
        add(9, 0, "Satz (€):", self.e_satz)
        add(9, 2, "Wochenstunden:", self.e_wochenstunden)
        add(10, 0, "Urlaubstage/Jahr:", self.e_urlaub)
        add(11, 0, "Steuer-ID:", self.e_steuerid)
        add(11, 2, "Steuerklasse:", self.cb_stkl)
        add(12, 0, "Kinderfrb. (Anz.):", self.e_kinder)
        add(12, 2, "Kirchensteuer:", self.cb_kirche)
        add(13, 0, "Bundesland:", self.cb_bundesland)
        add(13, 2, "LSt-Frb. (Jahr):", self.cb_freibetrag)
        add(14, 0, "SV-Nummer:", self.e_svnr)
        add(14, 2, "KK (Betr.-Nr.):", self.e_kasse)
        add(15, 0, "Zusatzbeitrag (%):", self.e_kvz)
        add(15, 2, "PV-Kinder (Anz.):", self.e_pva)
        add(16, 0, "KV ermäßigt:", self.cb_kv_erm)
        add(16, 2, "LSt-Faktor:", self.e_faktor)
        add(17, 0, "PV-Kennung:", self.cb_pv_marker)
        add(17, 2, "Umlage (Um.):", self.e_uml)
        add(18, 0, "IBAN:", self.e_iban)
        add(18, 2, "BIC:", self.e_bic)
        add(19, 0, "Bankname:", self.e_bankname, 3)
        add(20, 0, "BG-Name:", self.e_bg_name)
        add(20, 2, "BG-Betriebsnummer:", self.e_bg_betrnr)
        add(21, 0, "Gefahrtarifstelle:", self.e_bg_gts)
        add(21, 2, "BG-Satz (‰):", self.e_bg_satz)
        # Kopf- und Entgeltbescheinigungs-Felder des DATEV-Vordrucks
        # LOGN16 – sie waren bisher nirgends eintragbar.
        add(22, 0, "Personengruppe (PGRS):", self.e_pgrs)
        add(22, 2, "Beitragsgruppe (BGRS):", self.e_bgrs)
        add(23, 0, "Übertrag VJ (Tage):", self.e_uebertrag_vj)
        add(23, 2, "P. verst. Zuk.sich. (€):", self.e_zuksich)
        add(24, 0, "Pfändung Rest (€):", self.e_pfand)
        add(24, 2, "Darlehen Rest (€):", self.e_darlehen)
        add(25, 0, "KUG-Auszahlung (€):", self.e_kug)
        add(25, 2, "SV-Modus:", self.cb_sv_modus)
        # Die Zeile 3 wird von KUG (Spalte 1) und SV-Modus (Spalte 3)
        # belegt! Die Merkmale dort einzusetzen überlagerte die Eingaben.
        # Eigene, über beide Formularhälften reichende Merkmale-Zeile.
        merkmale = QGroupBox("Merkmale")
        flags = QGridLayout(merkmale)
        flags.setContentsMargins(10, 8, 10, 8)
        flags.setHorizontalSpacing(24)
        flags.setVerticalSpacing(5)
        for pos, checkbox in enumerate((self.cb_pvz, self.cb_sachsen,
                                        self.cb_krv, self.cb_dba, self.cb_mfb)):
            flags.addWidget(checkbox, pos // 3, pos % 3)
        datev_form.addWidget(merkmale, 4, 0, 1, 4)
        sonstiges_form.addWidget(QLabel("Notizen:"), 0, 0)
        sonstiges_form.addWidget(self.e_notizen, 0, 1, 1, 3)
        sonstiges_form.addWidget(QLabel("Software-Konto:"), 1, 0)
        sonstiges_form.addWidget(self.cb_konto, 1, 1, 1, 3)
        from ui.stammdaten_eigenschaften import EigenschaftenBereich
        self.eigenschaften = EigenschaftenBereich("personal", self)
        # Erweiterte Daten sind im Personalbereich immer erreichbar, ohne
        # separaten Modus-Switcher im Mitarbeiterformular.
        self.eigenschaften.einbetten(self.editor_tabs, "Notizen & Zugang")
        self.eigenschaften.set_modus("erweitert")

        row = QHBoxLayout()
        b_ok = QPushButton("Speichern")
        b_ok.clicked.connect(self._speichern)
        b_abbr = QPushButton("Abbrechen")
        b_abbr.setProperty("class", "secondary")
        b_abbr.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(b_abbr)
        row.addWidget(b_ok)
        v.addLayout(row)
        if m:
            self.eigenschaften.laden(m.get("formular_werte"))
            self._fuellen(m)
            self._foto_anzeigen(_daten.foto_pfad(m.get("persnr")))

    # ------------------------------------------------------------ Foto
    def _foto_anzeigen(self, pfad):
        """Foto in das quadratische Label passen (proportional)."""
        pm = QPixmap(pfad) if pfad else QPixmap()
        if pm.isNull():
            set_placeholder(self.lbl_foto, "person_placeholder.svg")
            return
        self.lbl_foto.setText("")
        self.lbl_foto.setPixmap(pm.scaled(
            self.lbl_foto.size(), Qt.KeepAspectRatio,
            Qt.SmoothTransformation))

    def _foto_waehlen(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "Mitarbeiterfoto wählen", "",
            "Bilder (*.jpg *.jpeg *.png *.bmp)")
        if not pfad:
            return
        pm = QPixmap(pfad)
        if pm.isNull():
            return QMessageBox.warning(self, "Foto",
                                       "Datei konnte nicht gelesen werden.")
        self._foto_temp = pfad
        self._foto_geloescht = False
        self._foto_anzeigen(pfad)

    def _foto_entfernen(self):
        self._foto_temp = None
        self._foto_geloescht = True
        self._foto_anzeigen(None)

    # ------------------------------------------------------------ Füllung
    def _fuellen(self, m):
        self.e_persnr.setText(m.get("persnr", ""))
        self.e_vorname.setText(m.get("vorname", ""))
        self.e_nachname.setText(m.get("nachname", ""))
        self.e_anrede.setCurrentText(m.get("anrede", ""))
        self.e_geburt.setText(m.get("geburtsdatum", ""))
        self.e_adresse.setText(m.get("adresse", ""))
        self.e_telefon.setText(m.get("telefon", ""))
        self.e_email.setText(m.get("email", ""))
        self.e_eintritt.setText(m.get("eintritt", ""))
        self.e_austritt.setText(m.get("austritt", ""))
        self.cb_aktiv.setChecked(m.get("aktiv", True))
        self.e_position.setText(m.get("position", ""))
        self.e_abteilung.setText(m.get("abteilung", ""))
        idx = self.e_unternehmen.findData(m.get("unternehmen_profil", ""))
        self.e_unternehmen.setCurrentIndex(idx if idx >= 0 else 0)
        self.az_modell.setCurrentText(m.get("arbeitszeitmodell", "Vollzeit"))
        self.lohnart.setCurrentText(m.get("lohnart", "Stundenlohn"))
        self.e_satz.setValue(float(m.get("satz") or 0))
        self.e_wochenstunden.setValue(float(m.get("wochenstunden") or 40))
        self.e_urlaub.setValue(int(m.get("urlaubsanspruch") or 24))
        self.e_steuerid.setText(m.get("steuer_id", ""))
        self.cb_stkl.setCurrentText(str(m.get("steuerklasse") or 1))
        self.e_kinder.setValue(float(m.get("kinderfreibetraege") or 0))
        self.cb_kirche.setCurrentText(m.get("kirchensteuer", ""))
        self.cb_bundesland.setCurrentText(
            m.get("bundesland") or "Nordrhein-Westfalen")
        self.cb_freibetrag.setValue(float(m.get("elstam_freibetrag") or 0))
        self.e_svnr.setText(m.get("sv_nr", ""))
        self.e_kasse.setText(m.get("krankenkasse", ""))
        # Beide Key-Varianten lesen: Altdateien fuehren nur
        # 'kv_zusatzbeitrag', das Formular schreibt den anderen.
        _kvz = m.get("krankenkasse_zusatzbeitrag")
        if _kvz is None:
            _kvz = m.get("kv_zusatzbeitrag")
        self.e_kvz.setValue(float(_kvz) if _kvz is not None else 2.9)
        self.cb_pvz.setChecked(int(m.get("pvz") or 0) == 1)
        self.e_pva.setValue(int(m.get("pva") or 0))
        self.cb_sachsen.setChecked(int(m.get("pvs") or 0) == 1)
        self.cb_krv.setChecked(int(m.get("krv") or 0) == 0)
        self.cb_sv_modus.setCurrentIndex(max(
            0, self.cb_sv_modus.findData(m.get("beschaeftigungsart") or "")))
        self.e_bg_name.setText(m.get("bg_name", ""))
        self.e_bg_betrnr.setText(m.get("bg_betriebsnummer", ""))
        self.e_bg_gts.setText(m.get("bg_gefahrtarifstelle", ""))
        satz = m.get("bg_beitragssatz_promille")
        self.e_bg_satz.setValue(float(satz) if satz is not None else 0)
        self.e_iban.setText(m.get("iban", ""))
        self.e_bic.setText(m.get("bic", ""))
        self.e_bankname.setText(m.get("bankname", ""))
        # ---- DATEV-Vordruck LOGN16 + Entgeltbescheinigung ----
        self.cb_kv_erm.setChecked(int(m.get("kv_ermaessigt") or 0) == 1)
        self.e_faktor.setValue(float(m.get("steuerfaktor") or 0))
        self.cb_dba.setChecked(int(m.get("dba") or 0) == 1)
        self.cb_mfb.setChecked(int(m.get("mfb") or 0) == 1)
        self.e_pgrs.setText(str(m.get("personengruppe") or ""))
        self.e_bgrs.setText(str(m.get("beitragsgruppe") or ""))
        self.e_uml.setText(str(m.get("uml") or ""))
        self.e_uebertrag_vj.setValue(int(m.get("urlaubsuebertrag_vj") or 0))
        # pv_marker: None = automatisch ableiten, "" = erzwungen leer
        _marker = m.get("pv_marker")
        self.cb_pv_marker.setCurrentIndex(
            0 if _marker is None else max(0, self.cb_pv_marker.findData(
                _marker)))
        for _key, _feld in (("p_verst_zuk_sich", self.e_zuksich),
                            ("pfand_rest", self.e_pfand),
                            ("darlehen_rest", self.e_darlehen),
                            ("kug_auszahlung", self.e_kug)):
            _feld.setValue(float(m.get(_key) or 0))
        self.e_notizen.setPlainText(m.get("notizen", ""))
        idx = self.cb_konto.findData(_auth.login_fuer_mitarbeiter(
            m.get("persnr", "")))
        self.cb_konto.setCurrentIndex(max(0, idx))

    def _build_server_master(self,m):
        self.setWindowTitle("Mitarbeiter anlegen" if not m else "Mitarbeiter bearbeiten")
        self.resize(760,460);v=QVBoxLayout(self);self.editor_tabs=QTabWidget();v.addWidget(self.editor_tabs,1)
        data=m["data"] if m else {};self.e_persnr=QLineEdit(m["persnr"] if m else "Wird zentral vergeben");self.e_persnr.setReadOnly(True)
        self.e_vorname=QLineEdit(data.get("vorname",""));self.e_nachname=QLineEdit(data.get("nachname",""))
        self.e_anrede=QComboBox();self.e_anrede.addItems(["","Herr","Frau","Divers"]);self.e_anrede.setCurrentText(data.get("anrede",""))
        self.e_position=QLineEdit(data.get("position",""));self.e_abteilung=QLineEdit(data.get("abteilung",""))
        self.e_telefon=QLineEdit(data.get("telefon",""));self.e_email=QLineEdit(data.get("email",""))
        self.cb_aktiv=QCheckBox("aktiv");self.cb_aktiv.setChecked(data.get("aktiv",True))
        self.e_unternehmen=QLineEdit(self._server_company);self.e_unternehmen.setReadOnly(True)
        from ui.responsive_forms import form_scroll,DETAIL_FELDABSTAND
        for titel,gruppen,rows in (("Persönlich","Persönliche Daten",[("Pers.-Nr.",self.e_persnr),("Anrede",self.e_anrede),("Vorname",self.e_vorname),("Nachname",self.e_nachname),("Diensttelefon",self.e_telefon),("Dienstliche E-Mail",self.e_email)]),("Beschäftigung","Beschäftigung",[("Unternehmen",self.e_unternehmen),("Position",self.e_position),("Abteilung",self.e_abteilung),("Status",self.cb_aktiv)])):
            page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(8,8,8,0);group=QGroupBox(gruppen);form=QFormLayout(group);form.setVerticalSpacing(DETAIL_FELDABSTAND)
            for label,widget in rows:form.addRow(label+":",widget)
            layout.addWidget(group);layout.addStretch();self.editor_tabs.addTab(form_scroll(page,rahmen=False,detail=True),titel)
        buttons=QHBoxLayout();buttons.addStretch();cancel=QPushButton("Abbrechen");cancel.clicked.connect(self.reject);save=QPushButton("Speichern");save.clicked.connect(self._speichern);buttons.addWidget(cancel);buttons.addWidget(save);v.addLayout(buttons)

    def ergebnis(self):
        """Formularinhalt als Mitarbeiter-Dict."""
        if getattr(self,"_server_company",None) is not None:
            from services.server_personal_master import normalize
            return normalize({"vorname":self.e_vorname.text(),"nachname":self.e_nachname.text(),"anrede":self.e_anrede.currentText(),"position":self.e_position.text(),"abteilung":self.e_abteilung.text(),"telefon":self.e_telefon.text(),"email":self.e_email.text(),"aktiv":self.cb_aktiv.isChecked()})
        m = {"persnr": self.e_persnr.text().strip() or _daten.next_persnr()}
        if self.e_nachname.text().strip() or self.e_vorname.text().strip():
            m["vorname"] = self.e_vorname.text().strip()
            m["nachname"] = self.e_nachname.text().strip()
            m["name"] = f"{m['vorname']} {m['nachname']}".strip()
        for key, widget in (("anrede", self.e_anrede),
                            ("geburtsdatum", self.e_geburt),
                            ("adresse", self.e_adresse),
                            ("telefon", self.e_telefon),
                            ("email", self.e_email),
                            ("eintritt", self.e_eintritt),
                            ("austritt", self.e_austritt),
                            ("position", self.e_position),
                            ("abteilung", self.e_abteilung),
                            ("steuer_id", self.e_steuerid),
                            ("sv_nr", self.e_svnr),
                            ("krankenkasse", self.e_kasse),
                            ("bg_name", self.e_bg_name),
                            ("bg_betriebsnummer", self.e_bg_betrnr),
                            ("bg_gefahrtarifstelle", self.e_bg_gts),
                            ("iban", self.e_iban),
                            ("bic", self.e_bic),
                            ("bankname", self.e_bankname)):
            m[key] = widget.text().strip() if hasattr(widget, "text") \
                else widget.currentText()
        m["aktiv"] = self.cb_aktiv.isChecked()
        m["unternehmen_profil"] = str(self.e_unternehmen.currentData() or self.e_unternehmen.currentText() or "").strip()
        if m["unternehmen_profil"] == "— aktuelles Unternehmen —":
            m["unternehmen_profil"] = ""
        m["arbeitszeitmodell"] = self.az_modell.currentText()
        m["lohnart"] = self.lohnart.currentText()
        m["satz"] = self.e_satz.value()
        m["wochenstunden"] = self.e_wochenstunden.value()
        m["urlaubsanspruch"] = self.e_urlaub.value()
        m["steuerklasse"] = int(self.cb_stkl.currentText())
        m["kinderfreibetraege"] = self.e_kinder.value()
        m["kirchensteuer"] = self.cb_kirche.currentText()
        m["bundesland"] = self.cb_bundesland.currentText()
        m["elstam_freibetrag"] = self.cb_freibetrag.value()
        m["krankenkasse_zusatzbeitrag"] = self.e_kvz.value()
        m["pvz"] = 1 if self.cb_pvz.isChecked() else 0
        m["pva"] = self.e_pva.value()
        m["pvs"] = 1 if self.cb_sachsen.isChecked() else 0
        m["krv"] = 0 if self.cb_krv.isChecked() else 1
        if self.e_bg_satz.value() > 0:
            m["bg_beitragssatz_promille"] = self.e_bg_satz.value()
        # ---- DATEV-Vordruck LOGN16 + Entgeltbescheinigung ----
        # Diese Keys MUSS das Formular selbst schreiben: _ma_bearbeiten
        # ersetzt den Datensatz vollstaendig – ein fehlender Key wuerde
        # sonst auf den Standard zurueckfallen und vorhandene Werte loeschen.
        _std = _daten.MITARBEITER_STANDARD
        # "" = automatische Klassifizierung (minijob/midijob/nach Entgelt)
        m["beschaeftigungsart"] = self.cb_sv_modus.currentData() or ""
        m["kv_ermaessigt"] = 1 if self.cb_kv_erm.isChecked() else 0
        m["steuerfaktor"] = self.e_faktor.value()
        m["dba"] = 1 if self.cb_dba.isChecked() else 0
        m["mfb"] = 1 if self.cb_mfb.isChecked() else 0
        m["personengruppe"] = self.e_pgrs.text().strip() \
            or _std["personengruppe"]
        m["beitragsgruppe"] = self.e_bgrs.text().strip() \
            or _std["beitragsgruppe"]
        m["uml"] = self.e_uml.text().strip() or _std["uml"]
        m["urlaubsuebertrag_vj"] = float(self.e_uebertrag_vj.value())
        # None = automatisch, "" = erzwungen leer
        m["pv_marker"] = self.cb_pv_marker.currentData()
        m["p_verst_zuk_sich"] = self.e_zuksich.value()
        m["pfand_rest"] = self.e_pfand.value()
        m["darlehen_rest"] = self.e_darlehen.value()
        m["kug_auszahlung"] = self.e_kug.value()
        # Beide Key-Varianten fuehren (alte Ablagen und die DATEV-Leser
        # verwenden unterschiedliche Namen) – synchron halten.
        m["kv_zusatzbeitrag"] = m["krankenkasse_zusatzbeitrag"]
        m["notizen"] = self.e_notizen.toPlainText()
        m["formular_werte"] = self.eigenschaften.werte()
        return _daten.normalisiere_mitarbeiter(m)

    def _speichern(self):
        if getattr(self,"_server_company",None) is not None:
            try:self.ergebnis()
            except (ValueError,UnicodeError) as exc:return QMessageBox.warning(self,"Mitarbeiter",str(exc))
            self.accept();return
        try:
            self.eigenschaften.werte()
        except ValueError as exc:
            self.editor_tabs.setCurrentIndex(0)
            return QMessageBox.warning(self, "Eigenschaften", str(exc))
        if not (self.e_nachname.text().strip()
                or self.e_vorname.text().strip()):
            return QMessageBox.information(self, "Mitarbeiter",
                                           "Vor- oder Nachname angeben.")
        iban = self.e_iban.text().strip()
        if not _daten.iban_gueltig(iban):
            return QMessageBox.warning(
                self, "Mitarbeiter",
                f"Die IBAN „{iban}“ ist nicht gültig "
                f"({len(iban.replace(' ', ''))} Zeichen).\n"
                "Eine IBAN besteht aus 15 bis 34 Zeichen "
                "(2 Buchstaben Land + 2 Ziffern + Prüfziffer) und muss "
                "die Modulo-97-Prüfsumme erfüllen.\n"
                "Bitte die vollständige IBAN des Auszahlungskontos "
                "eintragen.")
        self.e_persnr.setText("")   # Neu: Perso-Nr. beim Speichern vergeben
        # Gewähltes Software-Konto merken; die Zuordnung (Spiegel in
        # Benutzer- UND Mitarbeiter-Daten) passiert NACH dem Speichern
        # des Mitarbeiters in _ma_neu/_ma_bearbeiten (sonst fehlt der
        # Spiegel, weil die Pers.-Nr./Datensatz noch nicht existiert).
        self.konto_wahl = self.cb_konto.currentData() or ""
        self.accept()


class MitarbeiterDetailDialog(QDialog):
    """Detailansicht: Stammdaten + Zeitkonto + Abrechnungen + Audit."""

    def __init__(self, parent, m):
        super().__init__(parent)
        self.setWindowTitle(f"Mitarbeiter: {m.get('name', m['persnr'])}")
        self.resize(860, 620)
        v = QVBoxLayout(self)
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        # ---- Stammdaten (Kurzfassung, mit Foto) ----
        stammtab = QWidget()
        sh = QHBoxLayout(stammtab)
        foto_lbl = QLabel()
        foto_lbl.setFixedSize(130, 165)
        foto_lbl.setAlignment(Qt.AlignCenter)
        foto_lbl.setStyleSheet(
            "QLabel { border: 1px solid #3a3a3a; background: #262626; }")
        pm = QPixmap(_daten.foto_pfad(m.get("persnr")))
        if not pm.isNull():
            foto_lbl.setPixmap(pm.scaled(
                foto_lbl.size(), Qt.KeepAspectRatio,
                Qt.SmoothTransformation))
        else:
            set_placeholder(foto_lbl, "person_placeholder.svg")
        sh.addWidget(foto_lbl, 0, Qt.AlignTop)
        sv = QFormLayout()
        sh.addLayout(sv, 1)
        for lbl, val in (("Personalnummer", m.get("persnr")),
                         ("Name", m.get("name")),
                         ("Adresse", m.get("adresse")),
                         ("E-Mail", m.get("email")),
                         ("Eintritt", m.get("eintritt")),
                         ("Austritt", m.get("austritt")),
                         ("Steuer-ID", m.get("steuer_id")),
                         ("Steuerklasse", m.get("steuerklasse")),
                         ("SV-Nr.", m.get("sv_nr")),
                         ("Krankenkasse", m.get("krankenkasse")),
                         ("IBAN", m.get("iban")),
                         ("Bankname", m.get("bankname")),
                         ("BG", m.get("bg_name")),
                         ("Status", "aktiv" if m.get("aktiv", True)
                          else "inaktiv")):
            sv.addRow(f"{lbl}:", QLabel(str(val or "—")))
        tabs.addTab(stammtab, "Stammdaten")

        # ---- Zeitkonto ----
        zeittab = QWidget()
        zv = QVBoxLayout(zeittab)
        ztree = QTreeWidget()
        ztree.setColumnCount(6)
        ztree.setHeaderLabels(["Datum", "Von", "Bis", "Pause",
                               "Netto (Std.)", "Typ"])
        zeiten = [z for z in _daten.load_zeiten()
                  if str(z.get("persnr")) == str(m["persnr"])]
        for z in sorted(zeiten, key=lambda x: str(x.get("datum")), reverse=True)[:300]:
            ztree.addTopLevelItem(QTreeWidgetItem([
                z.get("datum", ""), z.get("von", ""), z.get("bis") or "—",
                f"{z.get('pause_min', 0)}",
                f"{_zeit.netto_stunden(z):g}", z.get("typ") or "arbeit"]))
        zv.addWidget(ztree)
        tabs.addTab(zeittab, "Zeitkonto")

        # ---- Abrechnungen ----
        lohntab = QWidget()
        lv = QVBoxLayout(lohntab)
        ltree = QTreeWidget()
        ltree.setColumnCount(5)
        ltree.setHeaderLabels(["Monat", "Brutto", "Netto", "LSt", "SV-AN"])
        for l in _daten.load_laeufe():
            for a in l.get("abrechnungen", []):
                if str(a.get("persnr")) != str(m["persnr"]):
                    continue
                ltree.addTopLevelItem(QTreeWidgetItem([
                    a.get("monat", ""), f"{a['brutto']:.2f}",
                    f"{a['netto']:.2f}",
                    f"{a.get('steuer', {}).get('lohnsteuer', 0):.2f}",
                    f"{a.get('sv', {}).get('sv_an', 0):.2f}"]))
        lv.addWidget(ltree)
        tabs.addTab(lohntab, "Abrechnungen")

        # ---- Änderungshistorie ----
        audittab = QWidget()
        av = QVBoxLayout(audittab)
        atree = QTreeWidget()
        atree.setColumnCount(2)
        atree.setHeaderLabels(["Zeit", "Änderung"])
        for e in _daten.load_audit(limit=100, persnr=m["persnr"]):
            atree.addTopLevelItem(QTreeWidgetItem([e.get("zeit", ""),
                                                   e.get("beschreibung", "")]))
        av.addWidget(atree)
        tabs.addTab(audittab, "Änderungshistorie")

        row = QHBoxLayout()
        b_close = QPushButton("Schließen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self.accept)
        row.addStretch()
        row.addWidget(b_close)
        v.addLayout(row)
