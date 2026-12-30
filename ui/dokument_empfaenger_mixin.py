"""Kunden-, Empfänger- und Referenzlogik des Dokumenteditors."""
from sqlite3 import Error as SQLiteFehler

from PySide6.QtWidgets import QDialog, QMessageBox
from application.kunden_service import KundenService
from core import kunden_scope
from core.kunden_adresse import adressfelder
from core.record_operations import DatensatzKonflikt
from core.storage import load_kunden, load_profiles
from repositories.kunden_repository import KundenRepository


_KUNDENFELDER = ("name", "adresse_zeilen", "email", "telefon")


def _kundenfeld(kunde, feld):
    if feld == "adresse_zeilen":
        return [zeile.strip() for zeile in (kunde.get(feld) or []) if zeile.strip()]
    return str(kunde.get(feld) or "").strip()



class DokumentEmpfaengerMixin:

    def _rechnung_ist_eingang(self):
        if self.typ not in ("Rechnung", "Eingangsrechnung"):
            return False
        if getattr(self, "_import_modus", False):
            selector = getattr(self, "import_richtung", None)
            return selector is not None and selector.currentData() == "eingang"
        selector = getattr(self, "rechnung_richtung", None)
        return self.typ == "Eingangsrechnung" or (selector is not None and selector.currentData() == "eingang")

    def _empfaenger_quelle_aktualisieren(self, *, wechsel=False):
        from PySide6.QtCore import QSignalBlocker
        if not hasattr(self,"e_kundennr"):
            return
        quelle = "lieferanten" if self._rechnung_ist_eingang() else (self.cfg or {}).get("formular_empfaenger_quelle", "kunden")
        if quelle not in ("kunden","mitarbeiter","lieferanten","unternehmen"):quelle="kunden"
        alt = getattr(self,"_empfaenger_quelle",None)
        self._empfaenger_quelle = quelle
        if wechsel and alt != quelle:
            # Never keep a selected customer ID as a supplier, or vice versa.
            self._empfaenger_auswahl_id="";self._lieferant_auswahl=None
            self._kunden_stamm_basis=None;self._kunden_stamm_ausgewaehlt=False
            for feld in (self.name_combo,self.e_kundennr,self.t_adresse,self.e_email,self.e_telefon):
                with QSignalBlocker(feld):
                    if feld is self.name_combo:feld.setEditText("")
                    else:feld.clear()
        text=self.name_combo.currentText()
        with QSignalBlocker(self.name_combo):
            self.name_combo.clear();self.name_combo.addItem("");self.name_combo.setEditText(text)
            self._kunden_namen_geladen=False
        if quelle!="kunden":self._kunden_stamm_basis=None
        # The save button sits in a nested horizontal actions widget, not in
        # a QFormLayout row. setRowVisible(button) emits Invalid widget.
        self.b_kundendaten_speichern.setVisible(quelle=="kunden")
        form=self.gb_e.layout();row=self._empfaenger_nummern_row
        form.setRowVisible(row,quelle!="unternehmen" and self.typ!="Reisekostenabrechnung")
        label=form.labelForField(row)
        if label is not None:label.setText({"kunden":"Kundennr:","mitarbeiter":"Personalnr:","lieferanten":"Lieferantennr:","unternehmen":"Firmenprofil:"}[quelle])
        self.e_kundennr.setPlaceholderText({"unternehmen":"Firmenprofil eingeben und EINGABE drücken, um zu suchen","lieferanten":"Lieferantennr eingeben und EINGABE drücken, um zu suchen"}.get(quelle,"Nummer eingeben und EINGABE drücken, um zu suchen"))
        self.name_combo.setToolTip("Lieferant auswählen" if quelle=="lieferanten" else "Empfänger auswählen")

    def _lieferant_profil(self):
        rec=self.rec or {}
        return rec.get("unternehmen_profil") or self._aktives_unternehmen()

    def _sichtbare_lieferanten(self):
        if getattr(self,"_is_server_draft",False):return []
        from core.storage import load_lieferanten_auswahl
        session=getattr(self.app,"session",None)
        if session is not None and not session.darf("tab_warenwirtschaft"):
            return []
        return load_lieferanten_auswahl(self._lieferant_profil())

    def _lieferant_uebernehmen(self,lieferant):
        from core.formular_quellen import empfaenger_aus_datensatz
        k=empfaenger_aus_datensatz("lieferanten",lieferant)
        if lieferant.get("adresse_zeilen"):
            k["adresse_zeilen"]=lieferant["adresse_zeilen"] if isinstance(lieferant["adresse_zeilen"],list) else str(lieferant["adresse_zeilen"]).splitlines()
        elif lieferant.get("name2"):
            k["adresse_zeilen"]=[str(lieferant["name2"]),*k["adresse_zeilen"]]
        nr=str(lieferant.get("lieferantennr") or "")
        self._empfaenger_auswahl_id=str(lieferant.get("id") or "")
        self._lieferant_auswahl={"name":k["name"],"lieferantennr":nr,"objekt_id":self._empfaenger_auswahl_id,
            "lieferant_quelle":str(lieferant.get("quelle_bereich") or "lieferanten"),
            "lieferant_quelle_id":str(lieferant.get("quelle_id") or lieferant.get("id") or ""),
            "ustid":str(lieferant.get("ust_id") or lieferant.get("ustid") or "")}
        self._kunde_uebernehmen(k)
        if self._rechnung_ist_eingang() and self.rec is None:
            tage=lieferant.get("zahlungsziel_tage")
            if type(tage) in (int,float) and 0<=tage<=3650 and int(tage)==tage:
                self.e_zahlungsziel.setText(str(int(tage)))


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
        self._kunden_stamm_ausgewaehlt = self._empfaenger_quelle == "kunden"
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
        # Der Initial-Snapshot eines Dokuments ist noch keine Kundenauswahl.
        # Nur eine explizite Picker-/Suchauswahl (auch bei Altkunden ohne UUID)
        # oder eine gespeicherte eindeutige Kunden-ID darf Stammdaten ändern.
        ausgewaehlt = bool(basis and basis.get("kundennr") and
                          (basis.get("objekt_id") or getattr(self, "_kunden_stamm_ausgewaehlt", False)))
        if not ausgewaehlt:
            self._empfaenger_als_kunde_anlegen(empfaenger, titel)
            return
        if not nummer or nummer != basis["kundennr"]:
            QMessageBox.information(self, titel, "Die Kundennummer wurde geändert. Bitte den Kunden erneut auswählen.")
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


    def _empfaenger_als_kunde_anlegen(self, empfaenger, titel):
        """Neuen Kunden mit atomar vergebener Nummer aus freien Eingaben anlegen."""
        try:
            profil = kunden_scope.profilname(self._aktives_unternehmen())
            profile = load_profiles()
            if profile and not any(kunden_scope.profilname(p) == profil for p in profile):
                raise ValueError("Bitte vor dem Anlegen ein Unternehmen auswählen.")
            rec = getattr(self, "rec", None) or {}
            if rec.get("unternehmen_profil") or rec.get("firma_snapshot"):
                from core.firmen_snapshot import beleg_profilname, firmenprofil_index
                dokumentprofil = beleg_profilname(rec, firmenprofil_index(profile))
                if dokumentprofil and dokumentprofil != profil:
                    raise ValueError("Bitte zuerst das Unternehmen dieses Dokuments auswählen.")
            daten = {feld: empfaenger[feld] for feld in _KUNDENFELDER}
            daten.update(adressfelder(daten["adresse_zeilen"], {}))
            daten.update(kundennr="", kundentyp="Privat", unternehmen_profil=profil,
                         unternehmensuebergreifend=False, archiviert=False)
            # Die eingegebene/importierte Kundennummer und Objekt-ID werden
            # absichtlich nicht übernommen. KundenService vergibt die nächste
            # freie, auch historisch geschützte Nummer in seiner Transaktion.
            service = KundenService(KundenRepository(), session=getattr(self.app, "session", None))
            kunde = service.speichern(daten)
        except (ValueError, PermissionError, DatensatzKonflikt, SQLiteFehler) as exc:
            QMessageBox.warning(self, titel, str(exc))
            return
        self._kunde_uebernehmen(kunde)
        # Den neuen Namen im bereits geladenen Auswahlmodell ergänzen.
        if self.name_combo.findText(kunde["name"]) < 0 and getattr(self, "_kunden_namen_geladen", False):
            self.name_combo.addItem(kunde["name"])
        refresh = getattr(self.app, "refresh_kunden_view", None)
        if refresh is not None:
            refresh()
        QMessageBox.information(self, titel, f'Kunde mit Kundennummer {kunde["kundennr"]} angelegt.')


    def _kunde_laden(self, name):
        if getattr(self, "_empfaenger_quelle", "kunden") == "lieferanten":
            matches=[l for l in self._sichtbare_lieferanten() if str(l.get("name") or "").casefold()==str(name or "").strip().casefold()]
            if len(matches)==1:self._lieferant_uebernehmen(matches[0])
            return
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
        if quelle=="lieferanten":
            matches=[l for l in self._sichtbare_lieferanten() if str(l.get("lieferantennr") or "").casefold()==nr.casefold()]
            if len(matches)==1:self._lieferant_uebernehmen(matches[0])
            else:QMessageBox.information(self,"Lieferant","Kein eindeutiger Lieferant gefunden. Bitte die Lieferantenauswahl verwenden.")
            return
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
        if quelle=="lieferanten":
            from ww_lieferanten import LieferantAuswahlDialog
            session=getattr(self.app,"session",None)
            if session is not None and not session.darf("tab_warenwirtschaft"):
                QMessageBox.warning(host,"Lieferant auswählen","Keine Berechtigung für Lieferanten.");return
            dlg=LieferantAuswahlDialog(host,profil=self._lieferant_profil())
            if dlg.exec()==QDialog.Accepted and dlg.gewaehlt:self._lieferant_uebernehmen(dlg.gewaehlt)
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

