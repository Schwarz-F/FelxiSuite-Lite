"""Vertragsakten als eigene Zeilen im Auftragsbaum, ohne Finanzbelege zu erzeugen."""
from datetime import date

from PySide6.QtCore import Qt
from core.doktypen import doktyp

VERTRAGSROLLE = Qt.ItemDataRole.UserRole + 24
VERTRAGSSTATUS = ("Ausgegeben", "Manueller Nachweis", "Angenommen",
                  "Abgelaufen", "Annahme ausstehend")


def ist_vertragsbeleg(record):
    from core.vertragstypen import vertragsart_fuer_beleg
    return bool(vertragsart_fuer_beleg(record))


def _zeilendatum(wert):
    try:
        tag = date.fromisoformat((wert or "")[:10])
    except ValueError:
        return "", 0
    return tag.strftime("%d.%m.%Y"), tag.isoformat()


class UebersichtVertraege:
    def _vertraege_erlaubt(self, *, erstellen=False):
        if self.bereich != "finanzen":
            return False
        session = getattr(self.app, "session", None)
        return session is None or (
            session.darf("tab_uebersicht") and session.darf("tab_vertraege")
            and (not erstellen or session.darf("akt_vertraege_entwurf")))

    def im_vertragsbereich(self):
        return self.konto_filter.currentData() == "vertraege" and self._vertraege_erlaubt()

    def vertragsansicht_oeffnen(self):
        if not self._vertraege_erlaubt():
            return None
        index = self.konto_filter.findData("vertraege")
        if index < 0:
            return None
        if not self.im_vertragsbereich():
            self.konto_filter.setCurrentIndex(index)
        else:
            self.refresh()
        return self._vertragsbereich

    def _vorgangsart_gewechselt(self):
        self.refresh()

    def _vertragsprofile(self, firma_filter):
        from core.storage import load_profiles
        if firma_filter == "verwaist":
            return ()
        if firma_filter == "aktuell":
            picker = getattr(getattr(self.app, "tabs", None), "company_pick", None)
            name = picker.currentText() if picker is not None else ""
            return tuple(p for p in load_profiles() if p["profil_name"] == name)
        if str(firma_filter).startswith("firma:"):
            name = firma_filter.removeprefix("firma:")
            return tuple(p for p in load_profiles() if p["profil_name"] == name)
        return load_profiles()

    def _vertragszeilen_laden(self, suche, firma_filter, status_filter):
        self._vertragszeilen = {}
        self._legacy_vertragszeile = None
        if not self._vertraege_erlaubt() or self.konto_filter.currentData() not in ("alle", "vertraege"):
            return ()
        from services import vertragsakte as dienst
        from ui.vertraege_tab import VertraegeTab

        def aufnehmen(profil, art, ident, stand, nummer, typ, kunde, status, frist, zeit):
            if status_filter not in ("Alle", status) and not (
                    status_filter == "Ausgestellt" and status == "Ausgegeben"):
                return
            name = profil["profil_name"]
            if suche and suche.casefold() not in f"{nummer} {typ} {kunde} {name}".casefold():
                return
            key = (name, art, ident)
            datum, datum_sort = _zeilendatum(zeit)
            node = self._belegbaum_item([nummer, typ, kunde, name, datum,
                                         "", "", "", "", "", status, frist], sortable=True)
            node.setData(0, VERTRAGSROLLE, key)
            if datum_sort:
                node.setData(4, Qt.ItemDataRole.UserRole, datum_sort + " ")
            self._vertragszeilen[key] = (profil, stand, node)

        for profil in self._vertragsprofile(firma_filter):
            for ident, akte in dienst.akten(profil).items():
                entwurf = akte.get("entwurf")
                fassungen = akte.get("fassungen") or ()
                stand = entwurf or (fassungen[-1] if fassungen else {})
                status = ("Entwurf" if entwurf else "Manueller Nachweis"
                          if stand.get("nachweise") else "Ausgegeben")
                kunde = (stand.get("werte") or {}).get("auftraggeber") or ""
                verlauf = akte.get("verlauf") or ()
                zeit = stand.get("ausgegeben") or (verlauf[-1].get("zeit") if verlauf else "")
                aufnehmen(profil, "dienst", ident, akte, akte.get("nummer", ""),
                          akte.get("typ") or "Dienstleistungsvertrag", kunde, status,
                          VertraegeTab._naechste_frist(dienst.fristen(akte)), zeit)
            for ident, fassungen in dienst.reiseakten(profil).items():
                if not fassungen:
                    continue
                stand = fassungen[-1]
                aufnehmen(profil, "reise", ident, fassungen, stand.get("nummer", ""),
                          "Reisevertrag", stand.get("kunde", ""), dienst.reise_status(stand),
                          VertraegeTab._naechste_frist(dienst.reisefristen(stand)),
                          stand.get("erstellt_utc"))
        return tuple(daten[2] for daten in self._vertragszeilen.values())

    def _vertragsbaum_planungskontext(self, vertragsknoten):
        if self.konto_filter.currentData() != "alle" or not vertragsknoten:
            return ()
        from core.firmen_snapshot import beleg_profilname, firmenprofil_index
        index = firmenprofil_index(self._vertragsprofile("alle"))
        quellen = set()
        for node in vertragsknoten:
            key = node.data(0, VERTRAGSROLLE)
            if key[1] == "reise":
                _, fassungen, _ = self._vertragszeilen[key]
                if fassungen and (quelle := fassungen[-1].get("beleg_id")):
                    quellen.add((key[0], str(quelle)))
        if not quellen:
            return ()
        treffer = {}
        for record in self.app.belege_records:
            if record.get("typ") == "Reiseplanung" and record.get("id") is not None:
                key = (beleg_profilname(record, index), str(record["id"]))
                if key in quellen:
                    treffer[key] = None if key in treffer else record
        return tuple(record for record in treffer.values() if record is not None)

    def _vertragsbaum_beziehungen(self, entries, vertragsknoten):
        """Eindeutige Beziehungen sichtbarer Zeilen derselben Firma."""
        if not self._vertraege_erlaubt() or self.konto_filter.currentData() != "alle":
            return {}, {}
        from core.reisevertrag import firmen_id
        from core.firmen_snapshot import beleg_profilname, firmenprofil_index

        profile = self._vertragsprofile("alle")
        index = firmenprofil_index(profile)
        def belegfirma(record):
            return beleg_profilname(record, index)

        def eindeutig(index, key, node):
            index[key] = None if key in index else node

        planungen, vertraege, planung_eltern, vertrag_eltern = {}, {}, {}, {}
        belege = [(entry.daten, node) for entry, node in entries if entry.art == "beleg"]
        ohne_normalen_parent = {id(node) for entry, node in entries
                                if entry.art == "beleg" and entry.parent_objekt is None}
        for record, node in belege:
            if id(node) in ohne_normalen_parent and record.get("typ") == "Reiseplanung" and record.get("id") is not None:
                if firma := belegfirma(record):
                    eindeutig(planungen, (firma, str(record["id"])), node)
        for node in vertragsknoten:
            name, art, ident = node.data(0, VERTRAGSROLLE)
            profil, stand, _ = self._vertragszeilen[(name, art, ident)]
            eindeutig(vertraege, (name, firmen_id(profil), art, str(ident)), node)
            if art == "reise" and stand:
                quelle = stand[-1].get("beleg_id")
                if quelle and (parent := planungen.get((name, str(quelle)))) is not None:
                    planung_eltern[id(node)] = parent
        profil_ids = {p["profil_name"]: firmen_id(p) for p in profile}
        for record, node in belege:
            if not (record.get("id") is not None and ist_vertragsbeleg(record)):
                continue
            firma = belegfirma(record)
            if firma in profil_ids and id(node) in ohne_normalen_parent:
                eindeutig(vertraege, (firma, profil_ids[firma], "beleg", str(record["id"])), node)
            if record.get("typ") == "Reisevertrag" and (quelle := record.get("reiseplanung_id")):
                if (parent := planungen.get((firma, str(quelle)))) is not None:
                    planung_eltern[id(node)] = parent
        for record, node in belege:
            link = record.get("vertragsbezug")
            # Schutz gegen zyklische oder unvollständige Altverknüpfungen.
            if not isinstance(link, dict) or record.get("typ") == "Reiseplanung" or ist_vertragsbeleg(record):
                continue
            key = (belegfirma(record), str(link.get("firma") or ""),
                   str(link.get("art") or ""), str(link.get("akte") or ""))
            if (parent := vertraege.get(key)) is not None:
                vertrag_eltern[id(node)] = parent
        return planung_eltern, vertrag_eltern

    def _vertragsauswahl(self):
        if not self._vertraege_erlaubt():
            return None
        count = getattr(self.tree, "selectedItemCount", None)
        if count and count() != 1:
            return None
        items = self.tree.selectedItems()
        return items[0].data(0, VERTRAGSROLLE) if len(items) == 1 else None

    def _vertragszeile_auswahl(self):
        key = self._vertragsauswahl()
        if key or not self._vertraege_erlaubt():
            return key
        node = self.tree.currentItem()
        count = getattr(self.tree, "selectedItemCount", None)
        if node is None or count and count() != 1:
            return None
        if self._legacy_vertragszeile and self._legacy_vertragszeile[2] is node:
            return ("", "beleg", self._legacy_vertragszeile[1]["id"])
        belege = self._get_selected_belege(quiet=True)
        if len(belege) == 1 and ist_vertragsbeleg(belege[0]):
            record = belege[0]
            firma = self._beleg_profil(record)
            profile = self._vertragsprofile("firma:" + firma) if firma else ()
            self._legacy_vertragszeile = ((profile[0] if profile else None), record, node)
            return ("", "beleg", record["id"])
        return None

    def _vertragszeile_daten(self, key):
        if key and key[1] == "beleg":
            return self._legacy_vertragszeile
        return self._vertragszeilen.get(key)

    def _reisevertrag_als_auftragsvorlage(self, beleg=None):
        """Reiseart vorbelegen, den Ursprungsbeleg nur bei eindeutiger Zuordnung übergeben."""
        if not self._vertraege_erlaubt(erstellen=True):
            return False, None
        if beleg and beleg.get("typ") == "Reiseplanung":
            return True, beleg
        key = self._vertragszeile_auswahl()
        daten = self._vertragszeile_daten(key)
        if not daten:
            return False, None
        profil, stand, zeile = daten
        if key[1] == "reise":
            quelle = (stand[-1] if stand else {}).get("beleg_id")
        elif key[1] == "beleg" and zeile.text(1) == "Reisevertrag":
            quelle = stand.get("reiseplanung_id")
        else:
            return False, None
        if not quelle or not profil:
            return True, None
        name = profil["profil_name"]
        treffer = [r for r in self.app.belege_records if r.get("typ") == "Reiseplanung"
                   and str(r.get("id")) == str(quelle) and self._beleg_profil(r) == name]
        return True, treffer[0] if len(treffer) == 1 else None

    def _vertragsfolge_oeffnen(self, typ=None):
        """Normaler Neu-Befehl, optional aus genau einem markierten Vertrag."""
        kontext_item = getattr(self, "_kontext_item", None)
        key = (kontext_item.data(0, VERTRAGSROLLE)
               if kontext_item is not None else self._vertragszeile_auswahl())
        if not key and kontext_item is not None and kontext_item in self.tree.selectedItems():
            key = self._vertragszeile_auswahl()
        daten = self._vertragszeile_daten(key)
        if not (key and daten and self._vertraege_erlaubt()):
            return False
        from PySide6.QtWidgets import QMessageBox
        from services.vertragsfolgen import dokumenttypen, vorbereiten
        from ui.dokument_editor import DokumentEditor

        profil, stand, zeile = daten
        aktuell = self._vertragsprofile("aktuell")
        if profil and (not aktuell or aktuell[0]["profil_name"] != profil["profil_name"]):
            QMessageBox.information(self, "Neuer Vorgang",
                f"Der Vertrag gehört zu „{profil['profil_name']}“. Bitte zuerst dieses Unternehmen "
                "oben auswählen und dann den Neu-Befehl erneut verwenden.")
            return True
        _, art, ident = key
        akte = stand if art == "dienst" else None
        beleg = stand if art == "beleg" else None
        fassung = None
        if art == "dienst" and not akte.get("entwurf"):
            fassung = next(iter(reversed(akte.get("fassungen", ()))), None)
        elif art == "reise":
            fassung = next(iter(reversed(stand or ())), None)
        try:
            typen = [t for t in dokumenttypen() if t != "Bestellung"]
            if typ is None:
                if not typen:
                    raise ValueError("Keine geeigneten Dokumenttypen eingerichtet.")
                typ = "Rechnung" if "Rechnung" in typen else typen[0]
            kontext, vorlage = vorbereiten(profil, art, ident, typ, fassung, beleg, akte=akte)
        except ValueError as exc:
            QMessageBox.information(self, "Neuer Vorgang", str(exc))
            return True

        kontext["anzeige_vertragsnummer"] = zeile.text(0)
        dialog = DokumentEditor(self.app, typ, parent=self, vorlage_record=vorlage,
                                vertrags_folge=kontext)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        return True

    def vertrags_ribbon_kontext(self):
        return bool(self._vertragszeile_auswahl())

    def vertrags_ribbon_widget(self):
        key = self._vertragszeile_auswahl()
        if self._vertragszeile_daten(key):
            if key != self._vertrags_widget_schluessel:
                self._vertragsdetail_aktualisieren()
            return self._vertragsbereich
        return None

    def _vertragsdetail_aktualisieren(self, *, nach_refresh=False):
        if not hasattr(self, "_vertragszeilen"):
            return
        key = self._vertragszeile_auswahl()
        eintrag = self._vertragszeile_daten(key)
        if eintrag:
            if self._vertragsbereich is None:
                from ui.vertraege_tab import VertraegeTab
                self._vertragsbereich = VertraegeTab(self.app, nur_akte=True)
                self._vertragsbereich.setParent(self)
                self._vertragsbereich.hide()
                self._vertragsbereich.geaendert.connect(self.refresh)
            if key != self._vertrags_widget_schluessel or nach_refresh:
                self._vertragswidget_befuellen(self._vertragsbereich, key, eintrag, sichtbar=False)
                self._vertrags_widget_schluessel = key
        elif self._vertrags_widget_schluessel is not None:
            self._vertrags_widget_schluessel = None
            self._vertragsbereich.akte_setzen(None, sichtbar=False)
        getattr(self.app, "_ribbon_buttons_aktualisieren", lambda: None)()

    @staticmethod
    def _vertragswidget_befuellen(widget, key, eintrag, *, sichtbar):
        profil, stand, node = eintrag
        _, art, ident = key
        widget.akte_setzen(profil, art, ident, nummer=node.text(0), status=node.text(10),
                           akte=stand if art == "dienst" else None,
                           reise=stand if art == "reise" else None,
                           altdokument=stand if art == "beleg" else None, sichtbar=sichtbar)

    def vertragsvorlage_verfuegbar(self):
        # Die Firmenvorlage ist ein fester Ribbon-Eintrag, kein Filtermodus.
        return self._vertraege_erlaubt()

    def _vertragsvorlagen_ziel(self):
        from ui.vertragsvorlagen_einstieg import DIENST, REISE
        key = self._vertragszeile_auswahl()
        eintrag = self._vertragszeile_daten(key)
        profil = eintrag[0] if eintrag else None
        if profil is None:
            profile = self._vertragsprofile("aktuell")
            profil = profile[0] if profile else None
        typ = (DIENST if key and key[1] == "dienst" else
               REISE if key and (key[1] == "reise" or eintrag and eintrag[2].text(1) == REISE) else None)
        return profil, typ

    def vertragsvorlage_gestalten(self):
        if not self.vertragsvorlage_verfuegbar():
            return
        from ui.vertragsgestaltung_dialog import VertragsgestaltungDialog
        from ui.vertragsvorlagen_einstieg import REISE, reportlab_vertragsvorlage_oeffnen
        from PySide6.QtWidgets import QMessageBox
        session = getattr(self.app, "session", None)
        if session is not None and not session.darf("akt_vertraege_vorlage"):
            return
        profil, typ = self._vertragsvorlagen_ziel()
        if not profil:
            QMessageBox.information(self, "Vertragsvorlage", "Bitte zuerst ein Unternehmen auswählen.")
            return
        if typ == REISE:
            reportlab_vertragsvorlage_oeffnen(self.app, profil, self, typ=typ)
            return
        try:
            VertragsgestaltungDialog(self.app, profil, self).exec()
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsvorlage", str(exc))

    def vertragsvorlage_reportlab(self):
        if self.vertragsvorlage_verfuegbar():
            from ui.vertragsvorlagen_einstieg import reportlab_vertragsvorlage_oeffnen
            profil, typ = self._vertragsvorlagen_ziel()
            return reportlab_vertragsvorlage_oeffnen(self.app, profil, self, typ=typ)
        return False

    def vertragsakte_oeffnen(self):
        if key := self._vertragszeile_auswahl():
            self._vertragszeile_oeffnen(key)

    def _vertragszeile_oeffnen(self, key):
        eintrag = self._vertragszeile_daten(key)
        if not eintrag or not self._vertraege_erlaubt():
            return
        _, stand, node = eintrag
        self.tree.setCurrentItem(node)
        if key[1] == "beleg":
            from ui.vorschau_dialog import VorschauDialog
            dialog = VorschauDialog(self.app, stand, self)
            dialog.exec()
            dialog.deleteLater()
        else:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout
            from ui.vertraege_tab import VertraegeTab
            dialog = QDialog(self)
            dialog.setWindowTitle(f"Vertragsakte · {node.text(0)}")
            dialog.resize(780, 560)
            layout = QVBoxLayout(dialog)
            akte = VertraegeTab(self.app, nur_akte=True)
            layout.addWidget(akte, 1)
            self._vertragswidget_befuellen(akte, key, eintrag, sichtbar=True)
            akte.aktionsbereich.show()
            schliessen = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            schliessen.rejected.connect(dialog.reject)
            layout.addWidget(schliessen)
            dialog.exec()
            dialog.deleteLater()
        self.refresh()

    def _reisefassung_anzeigen(self, version):
        self.refresh()
        quelle = version.get("beleg_id") or version.get("nummer")
        treffer = [wert[2] for key, wert in self._vertragszeilen.items()
                   if key[1] == "reise" and str(key[2]) == str(quelle)]
        if len(treffer) == 1:
            node = treffer[0]
            parent = node.parent()
            while parent is not None:
                self.tree.set_item_expanded(parent, True)
                parent = parent.parent()
            self.tree.setCurrentItem(node)

    def _neu_erstellten_vertrag_anzeigen(self, ident):
        self.refresh()
        for key, eintrag in self._vertragszeilen.items():
            if key[1:] == ("dienst", ident):
                node = eintrag[2]
                if node.parent() is not None:
                    self.tree.set_item_expanded(node.parent(), True)
                self.tree.setCurrentItem(node)
                break
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, "Vertragsentwurf gespeichert",
                                    "Der Entwurf ist gespeichert. Ändere bei Bedarf die aktuellen Filter, "
                                    "um ihn in Aufträge zu sehen.")
