"""Adressauswahl aus leseberechtigten Sortware-Stammdaten des Mailmandanten."""
from collections import Counter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QTreeWidgetItem, QDialogButtonBox
from core import storage, kunden_scope, kontakte
from services import aerion_mail as mail
from ui.auswahl_dialoge import _BasisAuswahl


def kontaktliste(app, scope):
    """Ausschließlich zur aktuellen Composer-Firma und Sitzung passende Daten."""
    mail.guard_company(app, scope, "akt_mail_senden")
    firma = scope.firma
    kontaktadressen = {}

    def add(art, name, adresse, organisation=""):
        adresse = str(adresse or "").strip()
        if not mail.valid_address(adresse):
            return
        record = {"art": art, "name": str(name or organisation or adresse),
                  "organisation": str(organisation or ""), "adresse": adresse}
        # Mehrere Namen/Quellen dürfen sichtbar sein; identische Karten nicht.
        key = tuple(str(v).casefold() for v in record.values())
        kontaktadressen[key] = record

    if mail.darf(app, "tab_kunden"):
        alle = storage.load_kunden()
        nummern = Counter(str(k.get("kundennr") or "").strip() for k in alle)
        kunden = [k for k in alle if kunden_scope.sichtbar(k, "aktuell", firma)]
        zuordnung = {str(k["kundennr"]).strip(): k for k in kunden
                     if k.get("kundennr") and nummern[str(k["kundennr"]).strip()] == 1}
        for k in kunden:
            add("Kunde", k.get("name"), k.get("email"))
        for k in kontakte.laden():
            nummer = str(k.get("firma_kundennr") or "").strip()
            if nummer and nummer not in zuordnung:
                continue
            if k.get("archiviert"):
                continue
            add("Kontakt", k.get("name"), k.get("email"),
                zuordnung.get(nummer, {}).get("name", ""))

    if mail.darf(app, "tab_warenwirtschaft") and mail.darf(app, "akt_wws_lieferanten"):
        for l in storage.load_lieferanten():
            # Referenzen auf Fremdunternehmen werden nicht durch das
            # globale Lieferantenregister automatisch zu Mailkontakten.
            if l.get("quelle_bereich") or l.get("quelle_firma"):
                continue
            owner = str(l.get("unternehmen_profil") or "").strip()
            if (owner and owner != firma and not l.get("unternehmensuebergreifend")):
                continue
            if l.get("archiviert") or str(l.get("status", "Aktiv")).casefold() != "aktiv":
                continue
            add("Lieferant", l.get("ansprechpartner"), l.get("email"), l.get("name"))

    if mail.darf(app, "tab_einstellungen"):
        for p in storage.load_profiles():
            if p.get("profil_name") == firma:
                add("Unternehmen", p.get("name") or firma, p.get("email"))

    # Bestehendes benutzerspezifisches Aerion-Adressbuch nicht verlieren.
    try:
        from services import aerion_local as local
        for r in local.records(scope, "contacts") + (local.get(scope, "dav_data", "contacts") or []):
            add("Adressbuch", r.get("name"), r.get("detail"))
    except mail.MailError:
        pass

    return sorted(kontaktadressen.values(),
                  key=lambda r: (r["name"].casefold(), r["art"], r["adresse"].casefold()))


class KontaktAuswahlDialog(_BasisAuswahl):
    """Nativer Suchpicker für eine oder mehrere E-Mail-Adressen."""

    def __init__(self, records, firma, parent=None, *, central=False):
        self._records = records
        super().__init__("Kontakte auswählen · "+firma,
                         ["Name", "E-Mail", "Art", "Organisation"],
                         ["Alle", "Kunde", "Kontakt", "Lieferant", "Unternehmen"]+([] if central else ["Adressbuch"]), parent)
        self.e_search.setPlaceholderText("Name, E-Mail, Organisation suchen …")
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.ok = next(b for b in self.buttons.buttons()
                       if self.buttons.buttonRole(b) == QDialogButtonBox.AcceptRole)
        self.ok.setEnabled(False)
        self.tree.itemSelectionChanged.connect(
            lambda: self.ok.setEnabled(bool(self.tree.selectedItems())))
        self.e_search.setFocus()

    def refresh(self):
        suchwoerter = self.e_search.text().casefold().split()
        filter_art = self.filter_combo.currentText()
        self.tree.clear()
        for r in self._records:
            if filter_art != "Alle" and r["art"] != filter_art:
                continue
            zeile = [r["name"], r["adresse"], r["art"], r["organisation"]]
            if not all(w in " ".join(zeile).casefold() for w in suchwoerter):
                continue
            it = QTreeWidgetItem(zeile)
            it.setData(0, Qt.UserRole, r)
            self.tree.addTopLevelItem(it)

    def _uebernehmen(self):
        selected = self.tree.selectedItems()
        if selected:
            self.selected = [it.data(0, Qt.UserRole) for it in selected]
            self.accept()
