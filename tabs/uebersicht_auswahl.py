"""Belegnavigation, Mehrfachauswahl und Auswahl-abhängige Aktionen.

Diese GUI-Logik bleibt über die bisherige UebersichtTab-Schnittstelle
erreichbar, ohne dass der Haupttab ihre Implementierung besitzen muss.
"""
from PySide6.QtCore import Qt, QSignalBlocker
from core.beleg_regeln import ist_finanzbeleg, ist_eingang


class UebersichtAuswahl:
    def beleg_vorauswaehlen(self, rec_id):
        """Beleg per ID im Baum suchen, auswählen und sichtbar machen
        (Eltern aufklappen, hinscrollen). False, wenn nicht gefunden."""
        def _find(item):
            # Fallback für Sonderknoten ohne ID-Index. Iterativ, damit
            # auch tief geschachtelte Altansichten keinen RecursionError
            # auslösen. Die Kindreihenfolge bleibt wie bisher erhalten.
            stapel = [item]
            while stapel:
                kandidat = stapel.pop()
                if kandidat.data(0, Qt.UserRole) == rec_id:
                    return kandidat
                stapel.extend(kandidat.child(i)
                              for i in range(kandidat.childCount() - 1, -1, -1))
            return None

        # Das Mapping wird bei jedem Baum-Neuaufbau invalidiert.
        # Ein iterativer Fallback bleibt fuer Sonderknoten/Altansichten.
        direkt = getattr(self, '_knoten_nach_id', {}).get(rec_id)
        kandidaten = [direkt] if direkt is not None else []
        if not kandidaten:
            kandidaten = [self.tree.topLevelItem(i)
                          for i in range(self.tree.topLevelItemCount())]
        for kandidat in kandidaten:
            found = kandidat if kandidat is direkt else _find(kandidat)
            if found:
                p = found.parent()
                while p:
                    self.tree.set_item_expanded(p, True)
                    p = p.parent()
                self.tree.clearSelection()
                self.tree.setCurrentItem(found)
                self.tree.scrollToItem(found)
                self._update_buttons()
                return True
        return False

    def neu_erstellten_beleg_auswaehlen(self, rec):
        """Nach Erstellen den neuen Datensatz finden, markieren, anzeigen.

        Ein alter Status-/Such-/Firmenfilter kann den neuen Beleg ausblenden.
        Nur in diesem Fall Filter aufheben, damit die Auswahl sichtbar wird.
        """
        rid = (rec or {}).get("id")
        if not rid:
            return False
        if self._getrennte_ansicht():
            ziel = getattr(self.app, "uebersicht_tab", self) if ist_finanzbeleg(rec) else getattr(self.app, "beleg_dokumente_tab", self)
            if hasattr(self.app, "tabs") and self.app.tabs.currentWidget() is not ziel:
                self.app.tabs.setCurrentIndex(self.app.tabs.indexOf(ziel))
            if ziel is not self:
                return ziel.neu_erstellten_beleg_auswaehlen(rec)
        if self.beleg_vorauswaehlen(rid):
            return True
        for widget, reset in ((self.e_search, lambda w: w.clear()),
                              (self.e_status, lambda w: w.setCurrentIndex(0)),
                              (self.konto_filter, lambda w: w.setCurrentIndex(0)),
                              (self.firma_combo, lambda w: w.setCurrentIndex(0))):
            with QSignalBlocker(widget):
                reset(widget)
        self.refresh()
        return self.beleg_vorauswaehlen(rid)

    def _vorgewaehlte_bestellnr(self):
        sel = self._get_selected_belege(quiet=True)
        if not sel:
            return None
        r = sel[0]
        if r.get("typ") == "Bestellung":
            return r.get("rechnungsnummer")
        return r.get("bestellnr")


    def _schedule_update_buttons(self):
        timer = getattr(self, '_selection_update_timer', None)
        if timer is None:
            self._update_buttons()
            return
        timer.start()

    def _update_buttons(self):
        getattr(self, "_vertragsdetail_aktualisieren", lambda: None)()
        aktuelle_zeile = self.tree.currentItem()
        selection_model = self.tree.selectionModel()
        selected_count = (self.tree.selectedItemCount()
                          if hasattr(self.tree, "selectedItemCount")
                          else len(selection_model.selectedRows(0)) if selection_model is not None else 0)
        # Bei großen Mehrfachauswahlen die UI nicht bei jeder Mausbewegung
        # mit einer vollständigen Datensatzauflösung blockieren. Für die
        # Ribbon-/Aktionssichtbarkeit reicht der aktuelle Fokusbeleg aus;
        # teure Sammelaktionen werden erst bei tatsächlichem Klick ausgewertet.
        if aktuelle_zeile is not None and selected_count > 24:
            rec_id = aktuelle_zeile.data(0, Qt.UserRole)
            records = self.app.belege_records
            index = getattr(self, "_beleg_auswahl_index", None)
            if index is not None and index.aktuell(records, (rec_id,)):
                recs = index.auswahl((rec_id,))[:1]
            else:
                recs = [r for r in records if r.get("id") == rec_id][:1]
        else:
            recs = self._get_selected_belege(quiet=True)
        typ = recs[0].get("typ") if recs else None
        bestellnr = (recs[0].get("bestellnr") or typ == "Bestellung")             if recs else False
        hat_rechnung = typ in ("Rechnung", "Anforderung")
        eingang = bool(recs and ist_eingang(recs[0]))
        hat_rechnung = hat_rechnung or bool(recs and ist_finanzbeleg(recs[0]))
        self.aktion_mahnung.setEnabled(bool(recs) and not eingang and typ in ("Rechnung", "Anforderung"))
        self.aktion_mahnung_storno.setEnabled(bool(recs) and not eingang)
        self.b_unternehmen.setEnabled(False if selected_count > 24 else self._kann_unternehmen_wechseln(recs))
        self.aktion_eingangsmahnung.setEnabled(eingang)
        if not hat_rechnung and recs:
            # Auftrag/Unterdokument gewählt, der Auftrag hat eine
            # Rechnung -> Rechnungs-Tools ebenfalls anzeigen
            nr = (recs[0].get("rechnungsnummer", "")
                  if typ == "Bestellung"
                  else recs[0].get("bestellnr", ""))
            hat_rechnung = bool(nr) and any(
                x.get("bestellnr") == nr
                and x.get("typ") in ("Rechnung", "Anforderung")
                and x.get("status") not in ("storniert", "entwurf")
                for x in self.app.belege_records)
        # Ribbon-Modus mit ausgeklapptem Band: Die Aktionen liegen im
        # Menüband - die Auswahl-Buttons bleiben verborgen (sonst
        # tauchen sie bei jedem Selektionswechsel wieder auf).
        versteckt = bool(getattr(self.app,
                                 "_ribbon_aktions_versteckt",
                                 None) and
                         self.app._ribbon_aktions_versteckt())
        if versteckt:
            self.btn_rechnung.setVisible(False)
            self.btn_bestellung_menu.setVisible(False)
            return
        self.btn_rechnung.setVisible(bool(hat_rechnung))
        self.btn_bestellung_menu.setVisible(bool(bestellnr))

    def _effektive_rechnungen(self, recs):
        """Für die Rechnungs-Tools: die Rechnung/Anforderung selbst, bzw.
        bei einem Auftrag dessen aktive Rechnung als Unterdokument."""
        # Alle ausgewählten Aufträge gemeinsam auflösen. Die letzte aktive
        # Rechnung je Nummer ist weiterhin dieselbe wie in der Belegliste.
        nummern = {r.get("rechnungsnummer", "") for r in recs
                   if r.get("typ") == "Bestellung"}
        rechnung_je_auftrag = {}
        if nummern:
            for x in self.app.belege_records:
                nr = x.get("bestellnr")
                if (nr in nummern and x.get("typ") in ("Rechnung", "Anforderung")
                        and x.get("status") != "storniert" and not x.get("entwurf")):
                    rechnung_je_auftrag[nr] = x
        from core.sammelrechnung import ist_sammelbeleg,historische_sammelbindung
        def zahlbar(r):return not (ist_sammelbeleg(r) or historische_sammelbindung(r,self.app.belege_records))
        out = []
        for r in recs:
            if not zahlbar(r):continue
            if r.get("typ") in ("Rechnung", "Anforderung", "Reisekostenabrechnung") or ist_finanzbeleg(r):
                out.append(r)
            elif r.get("typ") == "Bestellung":
                rechnung = rechnung_je_auftrag.get(r.get("rechnungsnummer", ""))
                if rechnung is not None and zahlbar(rechnung):
                    out.append(rechnung)
        return out

