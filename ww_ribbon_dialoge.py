"""Ribbon-Dialoge für das erweiterte Warenwirtschafts-Band.

Alle Gruppen des Bestand-Bands (Artikel / Lager / Einkauf / Struktur /
Automatik / Daten) öffnen eigene Fenster:

- ArtikelDuplizierenDialog   Artikel inkl. Eigenschaften kopieren
- PreiseDialog               EK/VK einzeln oder für alle (Faktor)
- KorrekturDialog            Bestandskorrektur je Artikel/Lagerort
- InventurDialog             Zählung -> Differenz-Buchung
- ChargeMhdDialog            Chargen-/MHD-Buchung (FEFO)
- HistorieDialog             Audit-Trail eines Artikels (GoBD)
- BestellungDialog           Neue EK-Bestellung mit Positionen
- BestelluebersichtDialog    Bestellungen verwalten / Wareneingang
- BundleDialog               Bundle = Stückliste (Komponenten)
- KiVorschlaegeDialog        KI-Vorschläge für Meldebestand
- ImportDialog / ExportDialog  Artikel-CSV Import/Export

Import-Richtung: dieses Modul importiert aus warenwirtschaft.py
(Bestands-/Journal-API). warenwirtschaft.py importiert dieses Modul
nur LAZY in den Delegate-Methoden -> kein Zirkelimport.
"""
from PySide6.QtCore import Qt, QDate
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QFormLayout, QLabel, QLineEdit, QPushButton,
                               QComboBox, QCheckBox, QGroupBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView,
                               QAbstractItemView, QMessageBox, QDoubleSpinBox,
                               QSpinBox, QPlainTextEdit, QFileDialog,
                               QDateEdit, QWidget, QTableWidget, QTableWidgetItem)

from core.storage import (load_artikelstamm, save_artikelstamm,
                          next_artikelnr_in, load_lieferanten,
                          load_bestellungen, save_bestellungen,
                          next_ek_bestellnr_in)
from warenwirtschaft import (load_artikel, save_artikel, journal_eintrag,
                             load_journal, load_lagerorte, hauptlager_id,
                             artikel_an_ort, set_bestand_am_ort, _aktueller_benutzer)
from ui.sizing import editable_columns, fit_to_screen
from application.lagerbewegung_service import LagerbewegungService
from core import storage as _lager_storage

KI_LIEFERZEIT_TAGE = 14
KI_SICHERHEITSFAKTOR = 1.5


# ------------------------------------------------------------------ Helfer
def _f(text, default=0.0):
    """Zahl-Text -> float (Komma erlaubt)."""
    try:
        return float(str(text).replace(",", ".").strip())
    except (TypeError, ValueError):
        return default


def _finde_artikel(name, stamm=None):
    """Artikel über Name ODER Artikelnr finden."""
    stamm = stamm if stamm is not None else load_artikel()
    n = (name or "").strip().lower()
    return next((a for a in stamm
                 if a.get("name", "").lower() == n
                 or a.get("artikelnr", "").lower() == n), None)


def _artikel_combo(parent, prefill=None):
    """Editierbare Artikel-Auswahl (Name + Art.-Nr.)."""
    combo = QComboBox()
    combo.setEditable(True)
    combo.setMinimumWidth(240)
    for a in load_artikel():
        combo.addItem(f"{a.get('name', '')}", a.get("name", ""))
    if prefill:
        combo.setCurrentText(prefill)
    return combo


def _ist_beschafft(a):
    """True, wenn der Artikel bestandsgeführt ist."""
    return a.get("bestand") is not None


class _DialogBasis(QDialog):
    """Gemeinsame Basis: Titel, Größe, Journalbaum unten."""

    def __init__(self, host, titel, breite=720, hoehe=560):
        super().__init__(host)
        self.host = host
        self.setWindowTitle(titel)
        self.setModal(True)
        fit_to_screen(self, breite, hoehe, min_w=520, min_h=420)
        self.v = QVBoxLayout(self)

    def journal_baum(self, headers, filter_typ=None, filter_text=None):
        self.v.addWidget(QLabel("Letzte Buchungen:"))
        self.jt = QTreeWidget()
        self.jt.setColumnCount(len(headers))
        self.jt.setHeaderLabels(headers)
        self.jt.setRootIsDecorated(False)
        self.jt.setAlternatingRowColors(True)
        editable_columns(self.jt)
        self.v.addWidget(self.jt, 1)
        self._jt_typ = filter_typ
        self._jt_text = filter_text
        self.journal_refresh()

    def journal_refresh(self):
        if not hasattr(self, "jt"):
            return
        t = self.jt
        t.setSortingEnabled(False)
        t.clear()
        for e in reversed(load_journal()[-300:]):
            if self._jt_typ and e.get("typ") != self._jt_typ:
                continue
            if self._jt_text:
                text = self._jt_text(e)
                if text and text not in (e.get("artikel", ""),
                                         e.get("info", "")):
                    continue
            t.addTopLevelItem(QTreeWidgetItem([
                e.get("zeit", ""), e.get("typ", ""), e.get("artikel", ""),
                f"{e.get('menge', 0):g}", e.get("lagerort", ""),
                e.get("info", "")]))
        t.setSortingEnabled(True)

    def unten(self, nur_schliessen=True):
        """Fußzeile: Schließen (+ optional zurückgegebene Buttons)."""
        brow = QHBoxLayout()
        brow.addStretch()
        bc = QPushButton("Schließen")
        bc.setProperty("class", "secondary")
        bc.clicked.connect(self.accept)
        brow.addWidget(bc)
        self.v.addLayout(brow)

    def extern_refresh(self):
        for name in ("refresh", "refresh_bestand"):
            fn = getattr(self.host, name, None)
            if callable(fn):
                fn()


# ------------------------------------------------------- 1. Duplizieren
class ArtikelDuplizierenDialog(_DialogBasis):
    """Artikel inkl. aller Eigenschaften kopieren (neue Art.-Nr.)."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Artikel duplizieren", 620, 380)
        gb = QGroupBox("Quell- und Zielartikel")
        f = QFormLayout(gb)
        self.c_quelle = _artikel_combo(self, vorwahl)
        f.addRow("Artikel:", self.c_quelle)
        self.e_name = QLineEdit()
        f.addRow("Neue Bezeichnung:", self.e_name)
        self.e_nr = QLineEdit(next_artikelnr_in(load_artikel()))
        f.addRow("Neue Art.-Nr.:", self.e_nr)
        self.cb_bestand = QCheckBox("Bestand mitkopieren (sonst 0)")
        self.cb_bestand.setChecked(False)
        f.addRow("", self.cb_bestand)
        self.v.addWidget(gb)

        b = QPushButton("Duplizieren")
        b.clicked.connect(self._duplizieren)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(b)
        self.v.addLayout(row)
        self.unten()

        self.c_quelle.currentTextChanged.connect(self._prefill)
        if vorwahl:
            self._prefill(vorwahl)

    def _prefill(self, *_):
        a = _finde_artikel(self.c_quelle.currentText())
        if a:
            self.e_name.setText(f"{a.get('name', '')} (Kopie)")

    def _duplizieren(self):
        quelle = _finde_artikel(self.c_quelle.currentText())
        name = self.e_name.text().strip()
        if not quelle or not name:
            return QMessageBox.warning(
                self, "Duplizieren", "Artikel und neue Bezeichnung angeben.")
        stamm = load_artikel()
        nr = self.e_nr.text().strip() or next_artikelnr_in(stamm)
        kopie = dict(quelle)
        kopie.pop("id", None)
        kopie["name"] = name
        kopie["artikelnr"] = nr
        kopie["bestand"] = (quelle.get("bestand") if self.cb_bestand
                            and quelle.get("bestand") is not None else 0.0)
        if isinstance(quelle.get("bestand_orte"), dict) and self.cb_bestand:
            kopie["bestand_orte"] = dict(quelle["bestand_orte"])
        else:
            kopie["bestand_orte"] = ({k: 0.0 for k in
                                      quelle["bestand_orte"]}
                                     if isinstance(
                                         quelle.get("bestand_orte"), dict)
                                     else {})
        import uuid
        kopie["id"] = uuid.uuid4().hex
        stamm.append(kopie)
        save_artikel(stamm)
        journal_eintrag("Duplizieren", name, 0.0, 0.0,
                        f"Kopie von '{quelle.get('name', '')}' "
                        f"(Art.-Nr. {nr})")
        self.extern_refresh()
        QMessageBox.information(
            self, "Duplizieren",
            f"Artikel '{name}' ({nr}) angelegt.")
        self.accept()


# ----------------------------------------------------------- 2. Preise
class PreiseDialog(_DialogBasis):
    """EK/VK-Preise pflegen: einzelner Artikel oder Faktor für alle."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Preise pflegen", 820, 580)
        gb = QGroupBox("Methode")
        h = QHBoxLayout(gb)
        self.cb_alle = QCheckBox("Alle/filtrierte Artikel (Faktor %)")
        self.cb_alle.setChecked(bool(vorwahl) is False)
        h.addWidget(self.cb_alle)
        h.addWidget(QLabel("EK-Faktor:"))
        self.sp_ek = QDoubleSpinBox()
        self.sp_ek.setRange(0, 1000)
        self.sp_ek.setDecimals(1)
        self.sp_ek.setSuffix(" %")
        self.sp_ek.setValue(100.0)
        h.addWidget(self.sp_ek)
        h.addWidget(QLabel("VK-Faktor:"))
        self.sp_vk = QDoubleSpinBox()
        self.sp_vk.setRange(0, 1000)
        self.sp_vk.setDecimals(1)
        self.sp_vk.setSuffix(" %")
        self.sp_vk.setValue(100.0)
        h.addWidget(self.sp_vk)
        h.addWidget(QLabel("Kategorie:"))
        self.c_kat = QComboBox()
        kats = sorted({a.get("kategorie", "") for a in load_artikel()
                       if a.get("kategorie")})
        self.c_kat.addItem("(alle)")
        self.c_kat.addItems(kats)
        h.addWidget(self.c_kat)
        self.v.addWidget(gb)

        row = QHBoxLayout()
        row.addWidget(QLabel("Artikel:"))
        self.c_art = _artikel_combo(self, vorwahl)
        row.addWidget(self.c_art, 1)
        self.v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Artikel", "Art.-Nr.", "EK alt",
                                   "EK neu", "VK alt", "VK neu"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeToContents)
        self.v.addWidget(self.tree, 1)

        row2 = QHBoxLayout()
        b_akt = QPushButton("Vorschau berechnen")
        b_akt.setProperty("class", "secondary")
        b_akt.clicked.connect(self._vorschau)
        row2.addWidget(b_akt)
        row2.addStretch()
        b_ok = QPushButton("Preise übernehmen")
        b_ok.clicked.connect(self._uebernehmen)
        row2.addWidget(b_ok)
        self.v.addLayout(row2)
        self.unten()

        self.c_art.currentTextChanged.connect(
            lambda *_: self._vorschau() if not self.cb_alle.isChecked()
            else None)
        self.cb_alle.toggled.connect(self._vorschau)
        self.sp_ek.valueChanged.connect(self._vorschau)
        self.sp_vk.valueChanged.connect(self._vorschau)
        self.c_kat.currentIndexChanged.connect(self._vorschau)
        self._vorschau()

    def _treffer(self):
        stamm = load_artikel()
        if self.cb_alle.isChecked():
            kat = self.c_kat.currentText()
            return [a for a in stamm
                    if kat in ("(alle)", "") or a.get("kategorie") == kat]
        a = _finde_artikel(self.c_art.currentText(), stamm)
        return [a] if a else []

    def _neu(self, alt, faktor):
        return round(alt * faktor / 100.0, 2) if faktor != 100.0 else alt

    def _vorschau(self):
        ek_f = self.sp_ek.value()
        vk_f = self.sp_vk.value()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for a in self._treffer():
            ek_n = self._neu(a.get("ek_preis", 0.0) or 0.0, ek_f)
            vk_n = self._neu(a.get("vk_preis", 0.0) or 0.0, vk_f)
            node = QTreeWidgetItem([
                a.get("name", ""), a.get("artikelnr", ""),
                f"{a.get('ek_preis', 0) or 0:.2f} €",
                f"{ek_n:.2f} €", f"{a.get('vk_preis', 0) or 0:.2f} €",
                f"{vk_n:.2f} €"])
            if (abs(ek_n - (a.get("ek_preis", 0) or 0)) > 0.004
                    or abs(vk_n - (a.get("vk_preis", 0) or 0)) > 0.004):
                for c in (3, 5):
                    node.setForeground(c, QColor("#4caf7d"))
            node.setData(0, Qt.UserRole, a.get("id", ""))
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    def _uebernehmen(self):
        ek_f = self.sp_ek.value()
        vk_f = self.sp_vk.value()
        stamm = load_artikel()
        ids = {self.tree.topLevelItem(i).data(0, Qt.UserRole)
               for i in range(self.tree.topLevelItemCount())}
        n = 0
        for a in stamm:
            if a.get("id") not in ids:
                continue
            ek_n = self._neu(a.get("ek_preis", 0.0) or 0.0, ek_f)
            vk_n = self._neu(a.get("vk_preis", 0.0) or 0.0, vk_f)
            if (abs(ek_n - (a.get("ek_preis", 0) or 0)) > 0.004
                    or abs(vk_n - (a.get("vk_preis", 0) or 0)) > 0.004):
                alt = f"EK {a.get('ek_preis', 0) or 0:.2f}/" \
                      f"VK {a.get('vk_preis', 0) or 0:.2f}"
                a["ek_preis"], a["vk_preis"] = ek_n, vk_n
                journal_eintrag(
                    "Preisänderung", a.get("name", ""), 0.0, 0.0,
                    f"{alt} -> EK {ek_n:.2f}/VK {vk_n:.2f} "
                    f"(Faktor {ek_f:g}%/{vk_f:g}%)")
                n += 1
        save_artikel(stamm)
        self.extern_refresh()
        QMessageBox.information(self, "Preise",
                                f"{n} Artikel aktualisiert.")
        self._vorschau()


# -------------------------------------------------------- 3. Korrektur
class KorrekturDialog(_DialogBasis):
    """Bestandskorrektur: Ist-Bestand je Artikel/Lagerort setzen."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Bestandskorrektur", 660, 480)
        gb = QGroupBox("Korrektur buchen")
        f = QFormLayout(gb)
        self.c_art = _artikel_combo(self, vorwahl)
        self.c_art.currentTextChanged.connect(self._aktuell)
        f.addRow("Artikel:", self.c_art)
        self.c_ort = QComboBox()
        for o in load_lagerorte():
            self.c_ort.addItem(o["name"], o["id"])
        self.c_ort.currentIndexChanged.connect(self._aktuell)
        f.addRow("Lagerort:", self.c_ort)
        self.lbl_ist = QLabel("")
        f.addRow("Bestand aktuell:", self.lbl_ist)
        self.d_ist = QDoubleSpinBox()
        self.d_ist.setRange(0, 1e6)
        self.d_ist.setDecimals(8)
        f.addRow("Neuer Ist-Bestand:", self.d_ist)
        self.e_grund = QLineEdit()
        self.e_grund.setPlaceholderText(
            "Grund (GoBD-pflichtig), z. B. Bruch, Diebstahl, Zählfehler")
        f.addRow("Grund:", self.e_grund)
        self.v.addWidget(gb)

        b = QPushButton("Korrektur buchen")
        b.clicked.connect(self._buchen)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(b)
        self.v.addLayout(row)
        self.journal_baum(["Zeitpunkt", "Typ", "Artikel", "Menge",
                           "Lagerort", "Info"], filter_typ="Korrektur")
        self.unten()
        self._aktuell()

    def _aktuell(self, *_):
        self._zaehlstand = None
        a = _finde_artikel(self.c_art.currentText())
        if not a or not _ist_beschafft(a):
            self.lbl_ist.setText("unbegrenzt / nicht bestandsgeführt")
            return
        qty = artikel_an_ort(a, self.c_ort.currentData())
        self._zaehlstand = (a["name"], a.get("id"), self.c_ort.currentData(), qty or 0)
        self.lbl_ist.setText(f"{qty if qty is not None else 0:g}")
        self.d_ist.setValue(qty if qty is not None else 0)

    def _buchen(self):
        if self._zaehlstand is None:
            return QMessageBox.warning(self, "Korrektur", "Artikel ist nicht bestandsgeführt.")
        name, ident, ort, soll = self._zaehlstand
        ist = self.d_ist.value()
        grund = self.e_grund.text().strip()
        try:
            gebucht = LagerbewegungService().zaehlung_buchen(
                name, ort, soll, ist, typ="Korrektur", grund=grund,
                artikel_id=ident, benutzer=_aktueller_benutzer())
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Korrektur", str(exc))
        if not gebucht:
            return QMessageBox.information(self, "Korrektur", "Ist-Bestand weicht nicht ab.")
        self.extern_refresh()
        self.journal_refresh()
        self._aktuell()
        QMessageBox.information(self, "Korrektur", f"{name} korrigiert ({soll:g} -> {ist:g}).")


# --------------------------------------------------------- 4. Inventur
class InventurDialog(_DialogBasis):
    """Inventur: Ist-Mengen erfassen, Differenzen als Buchung."""

    def __init__(self, host):
        super().__init__(host, "Inventur durchführen", 860, 620)
        row = QHBoxLayout()
        row.addWidget(QLabel("Lagerort:"))
        self.c_ort = QComboBox()
        for o in load_lagerorte():
            self.c_ort.addItem(o["name"], o["id"])
        self.c_ort.currentIndexChanged.connect(self._fuellen)
        row.addWidget(self.c_ort)
        row.addWidget(QLabel("Suchen:"))
        self.e_suche = QLineEdit()
        self.e_suche.textChanged.connect(self._filter)
        row.addWidget(self.e_suche, 1)
        self.v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Artikel", "Art.-Nr.", "Soll",
                                   "Ist (Zählung)", "Differenz"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeToContents)
        self.tree.itemChanged.connect(self._zelle)
        self.v.addWidget(self.tree, 1)

        row2 = QHBoxLayout()
        b_alle = QPushButton("Alle Ist = Soll (Differenz 0)")
        b_alle.setProperty("class", "secondary")
        b_alle.clicked.connect(self._alle_gleich)
        row2.addWidget(b_alle)
        row2.addWidget(QLabel("Grund:"))
        self.e_grund = QLineEdit("Jahresinventur")
        row2.addWidget(self.e_grund, 1)
        b_ok = QPushButton("Differenzen buchen")
        b_ok.clicked.connect(self._buchen)
        row2.addWidget(b_ok)
        self.v.addLayout(row2)
        self.unten()
        self._fuellen()

    def _soll(self, a):
        if not _ist_beschafft(a):
            return None
        ort = self.c_ort.currentData()
        return artikel_an_ort(a, ort) if ort != "all" \
            else (a.get("bestand") or 0)

    def _fuellen(self, *_):
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        ort = self.c_ort.currentData()
        for a in load_artikel():
            soll = self._soll(a)
            if soll is None:
                continue
            node = QTreeWidgetItem([
                a.get("name", ""), a.get("artikelnr", ""),
                str(soll), str(soll), "0"])
            node.setData(0, Qt.UserRole, a.get("id", ""))
            node.setData(0, Qt.UserRole + 1, (a.get("name", ""), soll))
            node.setFlags(node.flags() | Qt.ItemIsEditable)
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)
        self.tree.blockSignals(False)

    def _filter(self, q):
        q = (q or "").strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            it.setHidden(bool(q) and q not in it.text(0).lower()
                         and q not in it.text(1).lower())

    def _zelle(self, item, col):
        if col != 3:
            return
        try:
            ist = _f(item.text(3))
            soll = _f(item.text(2))
        except Exception:
            return
        item.setText(4, f"{ist - soll:g}")
        item.setForeground(4, QColor("#e0a35c" if abs(ist - soll) > 0.0001
                                     else "#8a8a8a"))

    def _alle_gleich(self):
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            it.setText(3, it.text(2))
            it.setText(4, "0")
        self.tree.blockSignals(False)

    def _buchen(self):
        ort = self.c_ort.currentData()
        grund = self.e_grund.text().strip() or "Inventur"
        n = 0
        service = LagerbewegungService()
        try:
            with _lager_storage.transaction():
                for i in range(self.tree.topLevelItemCount()):
                    it = self.tree.topLevelItem(i)
                    name, soll = it.data(0, Qt.UserRole + 1)
                    ist = float(it.text(3).replace(",", ".").strip())
                    # Ungezählte bzw. unveränderte Zeilen sind keine Korrektur.
                    if ist == soll:
                        continue
                    n += service.zaehlung_buchen(name, ort, soll, ist,
                                                 grund=grund, artikel_id=it.data(0, Qt.UserRole),
                                                 benutzer=_aktueller_benutzer())
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Inventur", str(exc))
        self.extern_refresh()
        self._fuellen()
        QMessageBox.information(self, "Inventur", f"{n} Differenzbuchungen verbucht (Audit-Trail im Journal).")


# --------------------------------------------------------- 5. Charge/MHD
class ChargeMhdDialog(_DialogBasis):
    """Chargen-/MHD-Buchung: Ein- und Ausgang mit Charge + MHD."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Charge/MHD buchen", 720, 560)
        gb = QGroupBox("Chargenbuchung (FEFO: älteste MHD zuerst ausbuchen)")
        f = QFormLayout(gb)
        self.c_art = _artikel_combo(self, vorwahl)
        f.addRow("Artikel:", self.c_art)
        self.c_ort = QComboBox()
        for o in load_lagerorte():
            self.c_ort.addItem(o["name"], o["id"])
        f.addRow("Lagerort:", self.c_ort)
        self.c_typ = QComboBox()
        self.c_typ.addItems(["Zugang (Charge anlegen)",
                             "Abgang (Charge verbrauchen)"])
        f.addRow("Vorgang:", self.c_typ)
        self.d_menge = QDoubleSpinBox()
        self.d_menge.setRange(0.01, 1e6)
        self.d_menge.setDecimals(2)
        self.d_menge.setValue(1.0)
        f.addRow("Menge:", self.d_menge)
        self.e_charge = QLineEdit()
        self.e_charge.setPlaceholderText("z. B. CH-2408")
        f.addRow("Chargen-Nr.:", self.e_charge)
        self.dt_mhd = QDateEdit(QDate.currentDate().addMonths(12))
        self.dt_mhd.setCalendarPopup(True)
        self.dt_mhd.setDisplayFormat("dd.MM.yyyy")
        f.addRow("MHD:", self.dt_mhd)
        self.v.addWidget(gb)

        b = QPushButton("Chargenbuchung speichern")
        b.clicked.connect(self._buchen)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(b)
        self.v.addLayout(row)
        self.journal_baum(["Zeitpunkt", "Typ", "Artikel", "Menge",
                           "Lagerort", "Info"], filter_typ="Charge/MHD")
        self.unten()

    def _buchen(self):
        stamm = load_artikel()
        a = _finde_artikel(self.c_art.currentText(), stamm)
        if not a:
            return QMessageBox.warning(self, "Charge/MHD",
                                       "Artikel nicht gefunden.")
        menge = self.d_menge.value()
        charge = self.e_charge.text().strip() or "(ohne Nr.)"
        mhd = self.dt_mhd.date().toString("dd.MM.yyyy")
        ort_id = self.c_ort.currentData()
        ort_name = self.c_ort.currentText()
        info = f"Charge {charge} · MHD {mhd}"
        if self.c_typ.currentIndex() == 0:          # Zugang
            if not _ist_beschafft(a):
                return QMessageBox.warning(
                    self, "Charge/MHD",
                    "Artikel ist nicht bestandsgeführt.")
            set_bestand_am_ort(a, ort_id,
                               (artikel_an_ort(a, ort_id) or 0) + menge)
            save_artikel(stamm)
            journal_eintrag("Charge/MHD", a.get("name", ""), menge,
                            menge * (a.get("ek_preis", 0) or 0),
                            info, lagerort=ort_name)
        else:                                        # Abgang
            vorh = artikel_an_ort(a, ort_id) if _ist_beschafft(a) else None
            if vorh is None or vorh < menge:
                return QMessageBox.warning(
                    self, "Charge/MHD",
                    f"Nur {vorh if vorh is not None else 0:g} am "
                    f"Lagerort verfügbar.")
            set_bestand_am_ort(a, ort_id, vorh - menge)
            save_artikel(stamm)
            journal_eintrag("Charge/MHD", a.get("name", ""), -menge,
                            -menge * (a.get("vk_preis", 0) or 0),
                            info, lagerort=ort_name)
        self.extern_refresh()
        self.journal_refresh()
        QMessageBox.information(self, "Charge/MHD",
                                f"Chargenbuchung verbucht: {info}.")


# ---------------------------------------------------------- 6. Historie
class HistorieDialog(_DialogBasis):
    """Audit-Trail eines Artikels (alle Journal-Bewegungen)."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Artikel-Historie (Audit-Trail)", 900, 620)
        row = QHBoxLayout()
        row.addWidget(QLabel("Artikel:"))
        self.c_art = _artikel_combo(self, vorwahl)
        self.c_art.currentTextChanged.connect(self._fuellen)
        row.addWidget(self.c_art, 1)
        self.lbl_bestand = QLabel("")
        row.addWidget(self.lbl_bestand)
        self.v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Zeitpunkt", "Vorgang", "Menge",
                                   "Bestand neu", "Benutzer", "Referenz"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            5, QHeaderView.Stretch)
        self.v.addWidget(self.tree, 1)
        self.v.addWidget(QLabel(
            "Lückenloser Audit-Trail (GoBD): jede Bestandsänderung mit "
            "Zeitpunkt, Benutzer, Grund und Belegreferenz – Einträge "
            "unveränderbar."))
        self.unten()
        self._fuellen()

    def _fuellen(self, *_):
        a = _finde_artikel(self.c_art.currentText())
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        if not a:
            self.lbl_bestand.setText("")
            return
        if not _ist_beschafft(a):
            self.lbl_bestand.setText("Bestand: ∞ (unbegrenzt)")
            bestand = None
        else:
            bestand = a.get("bestand") or 0
            self.lbl_bestand.setText(f"Bestand aktuell: {bestand:g}")
        name = a.get("name", "")
        eintraege = [e for e in load_journal()
                     if e.get("artikel") == name]
        # 'Bestand neu' rückwärts vom aktuellen Bestand rekonstruieren
        bestand_neu = {}
        lauf = bestand
        if lauf is not None:
            for e in reversed(eintraege):
                bestand_neu[id(e)] = lauf
                lauf -= e.get("menge", 0) or 0
        for e in eintraege:
            menge = e.get("menge", 0) or 0
            node = QTreeWidgetItem([
                e.get("zeit", ""), e.get("typ", ""),
                f"{menge:g}" if menge else "-",
                "-" if bestand is None
                else f"{bestand_neu[id(e)]:g}",
                e.get("benutzer", "System"),
                e.get("info", "") or e.get("lagerort", "")])
            if menge > 0:
                node.setForeground(2, QColor("#4caf7d"))
            elif menge < 0:
                node.setForeground(2, QColor("#e05c5c"))
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)


# --------------------------------------------------------- 7. Bestellung
class BestellungDialog(_DialogBasis):
    """Neue EK-Bestellung: Lieferant + Positionen, optional direkt als
    Wareneingang buchen."""

    def __init__(self, host):
        super().__init__(host, "Bestellung anlegen", 860, 640)
        gb = QGroupBox("Bestellung")
        f = QFormLayout(gb)
        krow = QHBoxLayout()
        self.e_lieferant = QLineEdit()
        self.e_lieferant.setReadOnly(True)
        self.e_lieferant.setPlaceholderText("Lieferant wählen …")
        krow.addWidget(self.e_lieferant, 1)
        b_waehl = QPushButton("Lieferant wählen …")
        b_waehl.setProperty("class", "secondary")
        b_waehl.clicked.connect(self._lieferant_waehlen)
        krow.addWidget(b_waehl)
        self._lieferant = None
        f.addRow("Lieferant:", krow)
        self.e_nr = QLineEdit(
            next_ek_bestellnr_in(load_bestellungen()))
        f.addRow("Bestell-Nr.:", self.e_nr)
        self.e_notiz = QLineEdit()
        f.addRow("Notiz:", self.e_notiz)
        self.v.addWidget(gb)

        gb2 = QGroupBox("Positionen")
        v2 = QVBoxLayout(gb2)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Artikel:"))
        self.c_art = _artikel_combo(self)
        prow.addWidget(self.c_art, 1)
        prow.addWidget(QLabel("Menge:"))
        self.d_menge = QDoubleSpinBox()
        self.d_menge.setRange(0.01, 1e6)
        self.d_menge.setValue(1.0)
        prow.addWidget(self.d_menge)
        prow.addWidget(QLabel("EK (€):"))
        self.d_ek = QDoubleSpinBox()
        self.d_ek.setRange(0, 1e7)
        self.d_ek.setDecimals(2)
        prow.addWidget(self.d_ek)
        b_add = QPushButton("Hinzufügen")
        b_add.setProperty("class", "secondary")
        b_add.clicked.connect(self._add_pos)
        prow.addWidget(b_add)
        v2.addLayout(prow)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Artikel", "Menge", "EK", "Gesamt"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.Stretch)
        v2.addWidget(self.tree, 1)
        b_del = QPushButton("Ausgewählte Position entfernen")
        b_del.setProperty("class", "ghost")
        b_del.clicked.connect(self._del_pos)
        v2.addWidget(b_del)
        self.v.addWidget(gb2, 1)

        row = QHBoxLayout()
        b_speichern = QPushButton("Bestellung speichern (offen)")
        b_speichern.setProperty("class", "secondary")
        b_speichern.clicked.connect(lambda: self._speichern(False))
        row.addWidget(b_speichern)
        b_liefern = QPushButton("Speichern & als Wareneingang buchen")
        b_liefern.clicked.connect(lambda: self._speichern(True))
        row.addWidget(b_liefern)
        row.addStretch()
        self.v.addLayout(row)
        self.unten()

    def _lieferant_waehlen(self):
        from ww_lieferanten import LieferantAuswahlDialog
        dlg = LieferantAuswahlDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.gewaehlt:
            self._lieferant = dlg.gewaehlt
            self.e_lieferant.setText(
                f"{self._lieferant.get('lieferantennr', '')} · "
                f"{self._lieferant.get('name', '')}")

    def _add_pos(self):
        a = _finde_artikel(self.c_art.currentText())
        if not a:
            return QMessageBox.warning(self, "Bestellung",
                                       "Artikel wählen.")
        menge = self.d_menge.value()
        ek = self.d_ek.value() or (a.get("ek_preis", 0) or 0)
        node = QTreeWidgetItem([a.get("name", ""), f"{menge:g}",
                                f"{ek:.2f} €", f"{menge * ek:.2f} €"])
        node.setData(0, Qt.UserRole, a.get("name", ""))
        self.tree.addTopLevelItem(node)
        self.d_menge.setValue(1.0)

    def _del_pos(self):
        sel = self.tree.selectedItems()
        for it in sel:
            self.tree.takeTopLevelItem(
                self.tree.indexOfTopLevelItem(it))

    def _positionen(self):
        pos = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            pos.append({"artikel": it.data(0, Qt.UserRole)
                        or it.text(0),
                        "menge": _f(it.text(1)),
                        "ek": _f(it.text(2))})
        return pos

    def _speichern(self, gleich_liefern):
        if not self._lieferant:
            return QMessageBox.warning(self, "Bestellung",
                                       "Bitte einen Lieferanten wählen.")
        pos = self._positionen()
        if not pos:
            return QMessageBox.warning(self, "Bestellung",
                                       "Mindestens eine Position hinzufügen.")
        import uuid
        from datetime import datetime
        best = {
            "id": uuid.uuid4().hex,
            "bestellnr": self.e_nr.text().strip()
            or next_ek_bestellnr_in(load_bestellungen()),
            "datum": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "lieferant": self._lieferant.get("name", ""),
            "lieferantennr": self._lieferant.get("lieferantennr", ""),
            "notiz": self.e_notiz.text().strip(),
            "positionen": pos,
            "status": "offen",
        }
        from core import storage as _store
        from core.bestellabgleich import buche_bestellung
        try:
            with _store.transaction():
                alle = load_bestellungen()
                alle.append(best)
                save_bestellungen(alle)
                if gleich_liefern:
                    buche_bestellung(best["id"],
                                    {i: p["menge"] for i, p in enumerate(pos)})
                journal_eintrag("Bestellung", "", 0.0,
                                sum(p["menge"] * p["ek"] for p in pos),
                                f"{best['bestellnr']} · "
                                f"{best['lieferant']} · {len(pos)} Positionen")
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Bestellung", str(exc))
        self.extern_refresh()
        QMessageBox.information(
            self, "Bestellung",
            f"Bestellung {best['bestellnr']} gespeichert"
            + (" und Wareneingang gebucht." if gleich_liefern
               else " (Status: offen)."))
        self.accept()

    @staticmethod
    def _wareneingang_buchen(best, quiet=False):
        """Positionen einer Bestellung einbuchen (Hauptlager)."""
        stamm = load_artikel()
        ort_id = hauptlager_id()
        for p in best.get("positionen", []):
            a = next((x for x in stamm
                      if x.get("name") == p.get("artikel")), None)
            if not a or not _ist_beschafft(a):
                continue
            if p.get("ek"):
                a["ek_preis"] = p["ek"]
            set_bestand_am_ort(a, ort_id,
                               (artikel_an_ort(a, ort_id) or 0)
                               + (p.get("menge", 0) or 0))
            journal_eintrag("Eingang", a.get("name", ""),
                            p.get("menge", 0),
                            (p.get("menge", 0) or 0)
                            * (p.get("ek", 0) or 0),
                            f"Bestellung {best.get('bestellnr', '')} · "
                            f"{best.get('lieferant', '')}",
                            lagerort="Hauptlager")
        save_artikel(stamm)
        if not quiet:
            from warenwirtschaft import WarenwirtschaftTab
            host = getattr(WarenwirtschaftTab, "_app_ref", None)
            if host:
                wws = getattr(host, "wws_tab", None)
                if wws:
                    wws.refresh_bestand()


# -------------------------------------------------- 8. Bestellübersicht
class BestelluebersichtDialog(_DialogBasis):
    """EK-Bestellungen verwalten: offen/geliefert, Wareneingang, löschen."""

    def __init__(self, host):
        super().__init__(host, "Bestellübersicht (Einkauf)", 900, 600)
        row = QHBoxLayout()
        self.cb_offen = QCheckBox("Nur offene")
        self.cb_offen.setChecked(True)
        self.cb_offen.toggled.connect(self._fuellen)
        row.addWidget(self.cb_offen)
        row.addStretch()
        b_eingang = QPushButton("Wareneingang buchen")
        b_eingang.clicked.connect(self._eingang)
        row.addWidget(b_eingang)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "ghost")
        b_del.clicked.connect(self._loeschen)
        row.addWidget(b_del)
        self.v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Bestell-Nr.", "Datum", "Lieferant",
                                   "Positionen", "Wert", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            2, QHeaderView.Stretch)
        self.tree.itemSelectionChanged.connect(self._sel)
        self.tree.itemDoubleClicked.connect(lambda *_: self._details())
        self.v.addWidget(self.tree, 1)
        b_detail = QPushButton("Bestellung ansehen / Liefermengen abgleichen …")
        b_detail.clicked.connect(self._details)
        self.v.addWidget(b_detail)
        self.unten()
        self._fuellen()

    def _sel_bestellung(self):
        sel = self.tree.selectedItems()
        if not sel:
            return None
        nr = sel[0].text(0)
        return next((b for b in load_bestellungen()
                     if b.get("bestellnr") == nr), None)

    def _sel(self):
        pass

    def _details(self):
        best = self._sel_bestellung()
        if not best:
            return QMessageBox.information(self, "Bestellung", "Bitte eine Bestellung markieren.")
        BestellAbgleichDialog(self, best.get("id")).exec()
        self.extern_refresh()
        self._fuellen()

    def _fuellen(self, *_):
        nur_offen = self.cb_offen.isChecked()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for b in load_bestellungen():
            if nur_offen and b.get("status") not in ("offen", "teilgeliefert"):
                continue
            wert = sum((p.get("menge", 0) or 0) * (p.get("ek", 0) or 0)
                       for p in b.get("positionen", []))
            node = QTreeWidgetItem([
                b.get("bestellnr", ""), b.get("datum", ""),
                b.get("lieferant", ""),
                f"{len(b.get('positionen', []))}",
                f"{wert:.2f} €", b.get("status", "offen")])
            if b.get("status") == "geliefert":
                node.setForeground(5, QColor("#4caf7d"))
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    def _eingang(self):
        best = self._sel_bestellung()
        if not best:
            return QMessageBox.information(
                self, "Bestellübersicht",
                "Bitte eine Bestellung wählen.")
        if best.get("status") == "geliefert":
            return QMessageBox.information(
                self, "Bestellübersicht",
                "Diese Bestellung ist bereits geliefert.")
        self._details()

    def _loeschen(self):
        best = self._sel_bestellung()
        if not best:
            return QMessageBox.information(
                self, "Bestellübersicht",
                "Bitte eine Bestellung wählen.")
        if QMessageBox.question(
                self, "Löschen",
                f"Bestellung {best.get('bestellnr', '')} löschen?"
                ) != QMessageBox.Yes:
            return
        alle = load_bestellungen()
        save_bestellungen([b for b in alle
                           if b.get("id") != best.get("id")])
        self._fuellen()



class BestellAbgleichDialog(_DialogBasis):
    """Positionsweiser Vergleich bestellt/geliefert/offen + Teillieferung."""

    def __init__(self, host, bestell_id):
        super().__init__(host, "Bestellung – Lieferabgleich", 950, 620)
        self.bestell_id = bestell_id
        self._laden()
        self.unten()

    def _laden(self):
        from core.bestellabgleich import bestellt_und_geliefert
        best = next((b for b in load_bestellungen() if b.get("id") == self.bestell_id), None)
        if best is None:
            self.v.addWidget(QLabel("Bestellung nicht gefunden."))
            return
        self.bestellung = best
        self.v.addWidget(QLabel(
            f"Bestell-Nr.: {best.get('bestellnr','')}   |   "
            f"Lieferant: {best.get('lieferant','')}   |   "
            f"Status: {best.get('status','offen')}"))
        self.v.addWidget(QLabel("Bestellt / bereits eingegangen / offen. "
                                "Unter 'Jetzt buchen' die tatsächlich gelieferte Menge eingeben."))
        self.table = QTableWidget(len(best.get("positionen", [])), 6)
        self.table.setHorizontalHeaderLabels([
            "Artikel", "Bestellt", "Eingegangen", "Noch offen", "Einzel-EK", "Jetzt buchen"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._inputs = []
        for i, pos in enumerate(best.get("positionen", [])):
            bestellt, erhalten = bestellt_und_geliefert(best, pos)
            offen = max(0.0, bestellt - erhalten)
            cols = [pos.get("artikel", ""), f"{bestellt:g}", f"{erhalten:g}",
                    f"{offen:g}", f"{float(pos.get('ek') or 0):.2f} €"]
            for col, val in enumerate(cols):
                item = QTableWidgetItem(val)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if col > 0:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, col, item)
            qty = QDoubleSpinBox()
            qty.setDecimals(3)
            qty.setMaximum(offen)
            qty.setValue(0.0)
            qty.setEnabled(offen > 0)
            self.table.setCellWidget(i, 5, qty)
            self._inputs.append(qty)
        self.v.addWidget(self.table, 1)
        actions = QHBoxLayout()
        actions.addWidget(QLabel("Lagerort:"))
        self.lagerort = QComboBox()
        from warenwirtschaft import load_lagerorte
        for loc in load_lagerorte():
            self.lagerort.addItem(loc.get("name", "Hauptlager"), loc.get("id", "hl"))
        if self.lagerort.count() == 0:
            self.lagerort.addItem("Hauptlager", "hl")
        actions.addWidget(self.lagerort)
        actions.addStretch()
        b = QPushButton("Ausgewählten Wareneingang buchen")
        b.clicked.connect(self._buchen)
        actions.addWidget(b)
        self.v.addLayout(actions)

    def _buchen(self):
        from core.bestellabgleich import buche_bestellung
        mengen = {i: spin.value() for i, spin in enumerate(self._inputs)
                  if spin.value() > 0}
        try:
            result = buche_bestellung(self.bestell_id, mengen,
                                      self.lagerort.currentData(),
                                      self.lagerort.currentText(),erwartet=self.bestellung)
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Wareneingang", str(exc))
            return
        self.extern_refresh()
        QMessageBox.information(self, "Wareneingang",
            f"{result.get('bestellnr', '')}: Wareneingang verbucht. "
            f"Neuer Status: {result.get('status', '')}.")
        self.accept()


# ------------------------------------------------------------- 9. Bundle
class BundleDialog(_DialogBasis):
    """Bundle = Stückliste: Komponenten eines Set-Artikels pflegen."""

    def __init__(self, host, vorwahl=None):
        super().__init__(host, "Bundle / Stückliste pflegen", 820, 620)
        row = QHBoxLayout()
        row.addWidget(QLabel("Bundle-Artikel:"))
        self.c_art = _artikel_combo(self, vorwahl)
        self.c_art.currentTextChanged.connect(self._laden)
        row.addWidget(self.c_art, 1)
        self.lbl_verfuegbar = QLabel("")
        row.addWidget(self.lbl_verfuegbar)
        self.v.addLayout(row)

        gb = QGroupBox("Komponenten (Menge pro Bundle)")
        v2 = QVBoxLayout(gb)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Artikel:"))
        self.c_komp = _artikel_combo(self)
        prow.addWidget(self.c_komp, 1)
        prow.addWidget(QLabel("Menge:"))
        self.d_menge = QDoubleSpinBox()
        self.d_menge.setRange(0.01, 1e6)
        self.d_menge.setValue(1.0)
        prow.addWidget(self.d_menge)
        b_add = QPushButton("Hinzufügen")
        b_add.setProperty("class", "secondary")
        b_add.clicked.connect(self._add)
        prow.addWidget(b_add)
        v2.addLayout(prow)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Komponente", "Menge / Bundle",
                                   "Komponenten-Bestand",
                                   "Mögliche Bundles"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.tree.itemChanged.connect(self._berechnen)
        v2.addWidget(self.tree, 1)
        b_del = QPushButton("Ausgewählte Komponente entfernen")
        b_del.setProperty("class", "ghost")
        b_del.clicked.connect(self._del)
        v2.addWidget(b_del)
        self.v.addWidget(gb, 1)
        self.v.addWidget(QLabel(
            "Bundles sind Stücklisten: der verfügbare Bestand ergibt "
            "sich aus den Komponenten. Beim Verkauf eines Bundles werden "
            "die Komponenten abgebucht."))
        row2 = QHBoxLayout()
        row2.addStretch()
        b_ok = QPushButton("Stückliste speichern")
        b_ok.clicked.connect(self._speichern)
        row2.addWidget(b_ok)
        self.v.addLayout(row2)
        self.unten()
        self._laden()

    def _laden(self, *_):
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        a = _finde_artikel(self.c_art.currentText())
        if a:
            for k in (a.get("komponenten") or []):
                node = QTreeWidgetItem([
                    k.get("artikel", ""), f"{k.get('menge', 1):g}",
                    "", ""])
                self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)
        self.tree.blockSignals(False)
        self._berechnen()

    def _add(self):
        k = _finde_artikel(self.c_komp.currentText())
        if not k:
            return QMessageBox.warning(self, "Bundle",
                                       "Komponente wählen.")
        name = self.c_komp.currentText().strip()
        if any(self.tree.topLevelItem(i).text(0) == name
               for i in range(self.tree.topLevelItemCount())):
            return QMessageBox.information(
                self, "Bundle", "Komponente ist schon in der Liste.")
        node = QTreeWidgetItem([k.get("name", ""),
                                f"{self.d_menge.value():g}", "", ""])
        self.tree.addTopLevelItem(node)
        self._berechnen()

    def _del(self):
        for it in self.tree.selectedItems():
            self.tree.takeTopLevelItem(
                self.tree.indexOfTopLevelItem(it))
        self._berechnen()

    def _berechnen(self, *_):
        self.tree.blockSignals(True)
        moeglich = None
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            k = _finde_artikel(it.text(0))
            menge = _f(it.text(1), 1) or 1
            bestand = (k.get("bestand") or 0) if k and _ist_beschafft(k) \
                else None
            it.setText(2, "∞" if bestand is None else f"{bestand:g}")
            if bestand is None:
                it.setText(3, "∞")
            else:
                m = int(bestand // menge) if menge > 0 else 0
                it.setText(3, f"{m}")
                moeglich = m if moeglich is None else min(moeglich, m)
        self.tree.blockSignals(False)
        self.lbl_verfuegbar.setText(
            f"Mögliche Bundles: {moeglich if moeglich is not None else '∞'}")

    def _speichern(self):
        stamm = load_artikel()
        a = next((x for x in stamm
                  if x.get("name", "").lower()
                  == self.c_art.currentText().strip().lower()), None)
        if not a:
            return QMessageBox.warning(self, "Bundle",
                                       "Bundle-Artikel nicht gefunden.")
        komponenten = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            komponenten.append({"artikel": it.text(0),
                                "menge": _f(it.text(1), 1)})
        a["komponenten"] = komponenten
        a["ist_bundle"] = bool(komponenten)
        save_artikel(stamm)
        journal_eintrag("Stückliste", a.get("name", ""), 0.0, 0.0,
                        f"Stückliste gespeichert: "
                        f"{len(komponenten)} Komponenten")
        self.extern_refresh()
        QMessageBox.information(
            self, "Bundle",
            f"Stückliste für '{a.get('name', '')}' gespeichert.")


# ------------------------------------------------------ 10. KI-Vorschläge
class KiVorschlaegeDialog(_DialogBasis):
    """Meldebestand-Vorschläge aus Verkaufsbewegungen (90 Tage)."""

    def __init__(self, host):
        super().__init__(host, "KI-Vorschläge: Meldebestand", 900, 620)
        self.v.addWidget(QLabel(
            "Vorschlag = Ø-Verkauf pro Tag (letzte 90 Tage) × "
            f"Lieferzeit {KI_LIEFERZEIT_TAGE} Tage × Sicherheitsfaktor "
            f"{KI_SICHERHEITSFAKTOR:g}, mindestens 1."))
        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(["übernehmen", "Artikel", "Bestand",
                                   "Meldebestand", "Verkauft (90 T)",
                                   "Ø / Tag", "Vorschlag"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.header().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.v.addWidget(self.tree, 1)
        row = QHBoxLayout()
        row.addStretch()
        b_ok = QPushButton("Vorschläge übernehmen")
        b_ok.clicked.connect(self._uebernehmen)
        row.addWidget(b_ok)
        self.v.addLayout(row)
        self.unten()
        self._fuellen()

    def _verkauf_90(self, name):
        import re
        eintraege = [e for e in load_journal()
                     if e.get("artikel") == name
                     and e.get("typ") in ("Ausgang", "Verkauf")]
        menge = sum(abs(e.get("menge", 0) or 0) for e in eintraege)
        return menge

    def _fuellen(self, *_):
        import re
        from datetime import datetime
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for a in load_artikel():
            if not _ist_beschafft(a):
                continue
            verkauft = self._verkauf_90(a.get("name", ""))
            if verkauft <= 0:
                continue
            taeglich = verkauft / 90.0
            vorschlag = max(
                1.0, round(taeglich * KI_LIEFERZEIT_TAGE
                           * KI_SICHERHEITSFAKTOR, 0))
            akt = a.get("meldebestand") if a.get("meldebestand") \
                is not None else (a.get("min_bestand") or 0)
            node = QTreeWidgetItem([
                "✔" if abs((akt or 0) - vorschlag) > 0.5 else "—",
                a.get("name", ""), f"{a.get('bestand') or 0:g}",
                f"{akt or 0:g}", f"{verkauft:g}",
                f"{taeglich:.2f}", f"{vorschlag:g}"])
            node.setData(0, Qt.UserRole, a.get("id", ""))
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    def _uebernehmen(self):
        stamm = load_artikel()
        n = 0
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.text(0) != "✔":
                continue
            a = next((x for x in stamm
                      if x.get("id") == it.data(0, Qt.UserRole)), None)
            if not a:
                continue
            vorschlag = _f(it.text(6))
            a["meldebestand"] = vorschlag
            if not a.get("min_bestand"):
                a["min_bestand"] = vorschlag
            journal_eintrag("KI-Vorschlag", a.get("name", ""), 0.0, 0.0,
                            f"Meldebestand gesetzt: {vorschlag:g}")
            n += 1
        save_artikel(stamm)
        self.extern_refresh()
        self._fuellen()
        QMessageBox.information(
            self, "KI-Vorschläge",
            f"{n} Meldebestände aktualisiert.")


# ------------------------------------------------------------- 11. Import
class ImportDialog(_DialogBasis):
    """Artikel aus CSV importieren (Trennzeichen ; oder ,)."""

    SPALTEN = ["name", "artikelnr", "ean", "kategorie", "einheit", "ek_preis",
               "vk_preis", "mwst", "bestand", "min_bestand", "meldebestand",
               "stellplatz", "beschreibung"]

    def __init__(self, host):
        super().__init__(host, "Artikel importieren (CSV)", 860, 620)
        row = QHBoxLayout()
        self.e_pfad = QLineEdit()
        self.e_pfad.setPlaceholderText("CSV-Datei wählen …")
        row.addWidget(self.e_pfad, 1)
        b_waehl = QPushButton("Datei wählen …")
        b_waehl.setProperty("class", "secondary")
        b_waehl.clicked.connect(self._waehlen)
        row.addWidget(b_waehl)
        self.v.addLayout(row)
        self.cb_update = QCheckBox(
            "Bestehende Artikel (gleicher Name/Art.-Nr.) aktualisieren")
        self.cb_update.setChecked(True)
        self.v.addWidget(self.cb_update)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Name", "Art.-Nr.", "EK", "VK",
                                   "Bestand", "Kategorie"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.v.addWidget(self.tree, 1)
        row2 = QHBoxLayout()
        self.lbl_status = QLabel("")
        row2.addWidget(self.lbl_status)
        row2.addStretch()
        b_ok = QPushButton("Import starten")
        b_ok.clicked.connect(self._import)
        row2.addWidget(b_ok)
        self.v.addLayout(row2)
        self.unten()
        self._zeilen = []

    def _waehlen(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "CSV öffnen", "", "CSV (*.csv);;Alle Dateien (*)")
        if not pfad:
            return
        self.e_pfad.setText(pfad)
        self._parsen(pfad)

    def _parsen(self, pfad):
        import csv
        self._zeilen = []
        self.tree.clear()
        try:
            with open(pfad, encoding="utf-8-sig", newline="") as f:
                sample = f.read(4096)
                f.seek(0)
                delim = ";" if sample.count(";") > sample.count(",") else ","
                leser = csv.DictReader(f, delimiter=delim)
                for r in leser:
                    norm = {(k or "").strip().lower(): (v or "").strip()
                            for k, v in r.items()}
                    self._zeilen.append(norm)
        except Exception as exc:
            return QMessageBox.warning(self, "Import",
                                       f"Datei nicht lesbar: {exc}")
        for z in self._zeilen[:100]:
            self.tree.addTopLevelItem(QTreeWidgetItem([
                z.get("name", ""), z.get("artikelnr", ""),
                z.get("ek_preis", ""), z.get("vk_preis", ""),
                z.get("bestand", ""), z.get("kategorie", "")]))
        self.lbl_status.setText(
            f"{len(self._zeilen)} Zeilen erkannt "
            f"(Trennzeichen '{';' if sample.count(';') > sample.count(',') else ','}').")

    def _import(self):
        if not self._zeilen:
            return QMessageBox.warning(
                self, "Import", "Zuerst eine CSV-Datei wählen.")
        stamm = load_artikel()
        neu, upd = 0, 0
        for z in self._zeilen:
            name = z.get("name", "").strip()
            if not name:
                continue
            a = next((x for x in stamm
                      if x.get("name", "").lower() == name.lower()
                      or (z.get("artikelnr")
                          and x.get("artikelnr") == z["artikelnr"])), None)
            if a and self.cb_update.isChecked():
                for f in self.SPALTEN:
                    if f in ("name",):
                        continue
                    if z.get(f) != "":
                        self._setze(a, f, z[f])
                upd += 1
            elif a is None:
                a = {"id": __import__("uuid").uuid4().hex, "name": name,
                     "beschreibung": "", "ek_preis": 0.0, "vk_preis": 0.0,
                     "mwst": 19.0, "bestand": 0.0, "pos_sichtbar": True,
                     "artikelnr": next_artikelnr_in(stamm)}
                for f in self.SPALTEN:
                    if f != "name" and z.get(f) != "":
                        self._setze(a, f, z[f])
                stamm.append(a)
                neu += 1
        save_artikel(stamm)
        journal_eintrag("Import", "", 0.0, 0.0,
                        f"CSV-Import: {neu} neu, {upd} aktualisiert")
        self.extern_refresh()
        QMessageBox.information(
            self, "Import",
            f"{neu} Artikel angelegt, {upd} aktualisiert.")

    @staticmethod
    def _setze(a, feld, wert):
        if feld in ("ek_preis", "vk_preis", "mwst", "bestand",
                    "min_bestand", "meldebestand"):
            a[feld] = _f(wert, a.get(feld, 0))
        else:
            a[feld] = wert


# ------------------------------------------------------------- 12. Export
class ExportDialog(_DialogBasis):
    """Artikelstamm als CSV exportieren."""

    FELDER = ["artikelnr", "name", "ean", "kategorie", "einheit",
              "ek_preis", "vk_preis", "mwst", "bestand", "min_bestand",
              "meldebestand", "maximalbestand", "stellplatz", "beschreibung"]

    def __init__(self, host):
        super().__init__(host, "Artikel exportieren (CSV)", 640, 260)
        f = QFormLayout()
        self.e_pfad = QLineEdit()
        self.e_pfad.setPlaceholderText("Ziel-CSV …")
        f.addRow("Datei:", self.e_pfad)
        b_waehl = QPushButton("Ziel wählen …")
        b_waehl.clicked.connect(self._waehlen)
        f.addRow("", b_waehl)
        self.cb_alle_felder = QCheckBox(
            "Alle Felder (inkl. Lager-Parameter/Logistik)")
        self.cb_alle_felder.setChecked(True)
        f.addRow("", self.cb_alle_felder)
        self.v.addLayout(f)
        row = QHBoxLayout()
        row.addStretch()
        b_ok = QPushButton("Export starten")
        b_ok.clicked.connect(self._export)
        row.addWidget(b_ok)
        self.v.addLayout(row)
        self.unten()

    def _waehlen(self):
        pfad, _ = QFileDialog.getSaveFileName(
            self, "CSV speichern", "artikel_export.csv", "CSV (*.csv)")
        if pfad:
            self.e_pfad.setText(pfad)

    def _export(self):
        pfad = self.e_pfad.text().strip()
        if not pfad:
            return QMessageBox.warning(self, "Export",
                                       "Zieldatei wählen.")
        import csv
        felder = list(self.FELDER)
        if self.cb_alle_felder.isChecked():
            felder += ["gewicht", "hs_code", "ursprungsland",
                       "gefahr_gutklasse", "gefahrenklasse", "mhd",
                       "chargenpflicht", "aktiv", "warengruppe"]
        n = 0
        with open(pfad, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(felder)
            for a in load_artikel():
                w.writerow([a.get(feld, "") for feld in felder])
                n += 1
        journal_eintrag("Export", "", 0.0, 0.0,
                        f"CSV-Export: {n} Artikel -> {pfad}")
        QMessageBox.information(
            self, "Export", f"{n} Artikel exportiert nach:\n{pfad}")
        self.accept()
