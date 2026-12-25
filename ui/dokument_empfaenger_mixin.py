"""Kunden-, Empfänger- und Referenzlogik des Dokumenteditors."""
from sqlite3 import Error as SQLiteFehler

from PySide6.QtWidgets import QDialog, QMessageBox
from application.kunden_service import KundenService
from core import kunden_scope
from core.kunden_adresse import adressfelder
from core.record_operations import DatensatzKonflikt
from core.storage import load_kunden
from repositories.kunden_repository import KundenRepository


_KUNDENFELDER = ("name", "adresse_zeilen", "email", "telefon")


def _kundenfeld(kunde, feld):
    if feld == "adresse_zeilen":
        return [zeile.strip() for zeile in (kunde.get(feld) or []) if zeile.strip()]
    return str(kunde.get(feld) or "").strip()



class DokumentEmpfaengerMixin:

    def _referenz_kunde_laden(self):
        if self.typ != "Rechnung":
            return
        from services.e_rechnung import kaeuferreferenz_aus_profil
        nr = self.e_kundennr.text().strip()
        kunden = []
        if nr and self._empfaenger_quelle == "kunden":
            if self.rec:
                from core.firmen_snapshot import beleg_profilname, firmenprofil_index
                from core.storage import load_profiles
                profil = beleg_profilname(self.rec, firmenprofil_index(load_profiles()))
                quelle = [k for k in load_kunden() if not k.get("unternehmen_profil")
                          or k.get("unternehmen_profil") == profil
                          or k.get("unternehmensuebergreifend")]
            else:
                quelle = self._sichtbare_kunden()
            kunden = [k for k in quelle if str(k.get("kundennr") or "").strip() == nr]
        self._rechnung_kundenreferenz = (
            nr, kaeuferreferenz_aus_profil(kunden[0]) if len(kunden) == 1 else "")
        self._kaeuferreferenz_aktualisieren()


    def _kaeuferreferenzen(self, nummer):
        if self.typ != "Rechnung":
            return "", ""
        if getattr(self, "_import_modus", False):
            richtung = self.import_richtung.currentData() if hasattr(self, "import_richtung") else ""
            if richtung != "ausgang":
                return "", ""
        elif self.rechnung_richtung.currentData() == "eingang":
            return "", ""
        nr, kundenreferenz = getattr(self, "_rechnung_kundenreferenz", ("", ""))
        if self._empfaenger_quelle != "kunden" or nr != self.e_kundennr.text().strip():
            kundenreferenz = ""
        return kundenreferenz, self.bestellnr or nummer


    def _kaeuferreferenz_aktualisieren(self, *_):
        kundenreferenz, ersatzreferenz = self._kaeuferreferenzen(self.e_nummer.text().strip())
        self.rechnungsangaben.referenz.setPlaceholderText(kundenreferenz or ersatzreferenz)


    def _rechnungsangaben_daten(self, nummer):
        kundenreferenz, ersatzreferenz = self._kaeuferreferenzen(nummer)
        return self.rechnungsangaben.daten(kundenreferenz=kundenreferenz, ersatzreferenz=ersatzreferenz)


    def _kunde_uebernehmen(self, k):
        self.name_combo.setEditText(k.get("name", ""))
        self.e_kundennr.setText(k.get("kundennr", ""))
        self.t_adresse.setPlainText("\n".join(k.get("adresse_zeilen", [])))
        self.e_email.setText(k.get("email", ""))
        self.e_telefon.setText(k.get("telefon", ""))
        self._kunden_stamm_basis = None
        if self._empfaenger_quelle == "kunden":
            self._empfaenger_auswahl_id = str(k.get("id") or "")
            self._kunden_stamm_basis = self._empfaenger()
        if getattr(self, "_vertragsanlage", False):
            self._vertrag_empfaenger_name_basis = self._empfaenger()["name"]
        self._referenz_kunde_laden()
        self._update_preview()

    def _kundendaten_speichern(self):
        titel = "Kundendaten speichern"
        if self._empfaenger_quelle != "kunden":
            return
        empfaenger = self._empfaenger()
        basis = getattr(self, "_kunden_stamm_basis", None)
        nummer = empfaenger["kundennr"]
        if not nummer or not basis or nummer != basis["kundennr"]:
            QMessageBox.information(self, titel, "Bitte zuerst einen Kunden auswählen.")
            return
        aenderungen = {
            feld: empfaenger[feld] for feld in _KUNDENFELDER
            if _kundenfeld(empfaenger, feld) != _kundenfeld(basis, feld)
        }
        if not aenderungen:
            QMessageBox.information(self, titel, "Die Empfängerdaten wurden nicht geändert.")
            return
        repository = KundenRepository()
        service = KundenService(repository, session=getattr(self.app, "session", None))
        try:
            kunde, version = repository.hole(nummer)
            if not kunde or not kunden_scope.sichtbar(kunde, aktives_profil=self._aktives_unternehmen()):
                raise ValueError("Der Kunde ist in der aktuellen Firmenauswahl nicht verfügbar.")
            if basis["objekt_id"] and basis["objekt_id"] != str(kunde.get("id") or ""):
                raise DatensatzKonflikt("Die Kundennummer wurde neu vergeben. Bitte den Kunden erneut auswählen.")
            if any(_kundenfeld(kunde, feld) not in (
                    _kundenfeld(basis, feld), _kundenfeld(empfaenger, feld))
                    for feld in aenderungen):
                raise DatensatzKonflikt(
                    "Die betroffenen Kundendaten wurden bereits geändert. "
                    "Bitte den Kunden erneut auswählen und die Änderungen prüfen.")
            if "adresse_zeilen" in aenderungen:
                aenderungen.update(adressfelder(aenderungen["adresse_zeilen"], kunde))
            service.speichern({**kunde, **aenderungen}, original_nummer=nummer, erwartet=version)
        except (ValueError, PermissionError, DatensatzKonflikt, SQLiteFehler) as exc:
            QMessageBox.warning(self, titel, str(exc))
            return
        self._kunden_stamm_basis = empfaenger
        refresh = getattr(self.app, "refresh_kunden_view", None)
        if refresh is not None:
            refresh()
        QMessageBox.information(self, titel, f"Kundendaten für {nummer} gespeichert.")


    def _kunde_laden(self, name):
        if getattr(self, "_empfaenger_quelle", "kunden") != "kunden":
            return
        kunde = next((k for k in self._sichtbare_kunden()
                      if k.get("name", "").lower()
                      == (name or "").strip().lower()), None)
        if kunde:
            self._kunde_uebernehmen(kunde)


    def _kunde_suchen(self):
        """Die ID der konfigurierten Empfängerquelle auflösen."""
        nr = self.e_kundennr.text().strip()
        if not nr:
            return
        quelle = getattr(self, "_empfaenger_quelle", "kunden")
        if quelle != "kunden":
            try:
                from core.formular_quellen import QUELLEN, lade_datensaetze
                cfg = QUELLEN[quelle]
                rec = next((row for row in lade_datensaetze(
                    quelle, getattr(self.app, "session", None))
                    if str(row.get(cfg["id"], "")).casefold() == nr.casefold()), None)
                if rec is not None:
                    from core.formular_quellen import empfaenger_aus_datensatz
                    self._kunde_uebernehmen(empfaenger_aus_datensatz(quelle, rec))
                    self._empfaenger_auswahl_id = nr
                else:
                    QMessageBox.information(self, "Empfänger", "Kein passender Datensatz gefunden.")
            except Exception as exc:
                QMessageBox.warning(self, "Empfängersuche", str(exc))
            return
        kunde = next((k for k in self._sichtbare_kunden()
                      if str(k.get("kundennr", "")).strip().lower()
                      == nr.lower()), None)
        if kunde:
            self._kunde_uebernehmen(kunde)
        else:
            self.app.statusBar().showMessage(
                f"Kein Kunde mit Kundennr '{nr}' gefunden.", 4000)


    def _kunde_waehlen(self, checked=False, *, parent=None):
        host = parent if parent is not None else self
        quelle = getattr(self, "_empfaenger_quelle", "kunden")
        if quelle == "kunden":
            from ui.auswahl_dialoge import KundenAuswahlDialog
            dlg = KundenAuswahlDialog(host, app=self.app)
            if dlg.exec() == QDialog.Accepted and dlg.selected:
                self._kunde_uebernehmen(dlg.selected)
            return
        try:
            from core.formular_quellen import QUELLEN
            from ui.datensatz_auswahl import DatensatzSuche
            cfg = QUELLEN[quelle]
            feld = {"quelle": quelle, "suchfelder": list(cfg["suche"]),
                    "anzeigefeld": cfg["anzeige"]}
            dlg = DatensatzSuche(feld, getattr(self.app, "session", None), host)
            if dlg.exec() != QDialog.Accepted or not dlg.gewaehlt:
                return
            rec = dlg.gewaehlt
            nr_key = cfg["id"]
            from core.formular_quellen import empfaenger_aus_datensatz
            self._kunde_uebernehmen(empfaenger_aus_datensatz(quelle, rec))
            self._empfaenger_auswahl_id = str(rec.get(nr_key) or "")
        except Exception as exc:
            import logging
            logging.exception("Empfängersuche fehlgeschlagen")
            QMessageBox.warning(self, "Empfänger auswählen", str(exc))

