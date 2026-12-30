"""Refresh-Controller für die modellbasierte Belegübersicht.

Verwaltet Aktivierungssignaturen, konservative Zeilen-/Struktur-Deltas und den
vollständigen Neuaufbau. Das Host-Widget stellt Daten, Filter und Qt-Baum bereit.
Keine Änderung am Belegspeicher- oder Dialogformat.
"""
import sys
from datetime import datetime
from time import perf_counter

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from core.doktypen import ist_intern, dokumenttypen_lesesnapshot
from core.vertragstypen import alt_auftragsarten_lesesnapshot
from core.firmen_snapshot import beleg_unternehmen
from core.beleg_hierarchie import firmenindex, gleiche_firma
from core.beleg_regeln import ist_finanzbeleg, anzeigebetrag, rueckzahlungsstaende
from ui.beleg_auswahl_index import BelegAuswahlIndex
from ui.belegbaum_refresh_guard import baum_gebuendelt as _baum_gebuendelt
from ui.belegbaum_signatur import baum_signatur
from ui.belegbaum_update_plan import geaenderte_zeilen
from ui.belegbaum_struktur_plan import struktur_delta
from ui.belegbaum_hierarchie import baum_planen
from ui.belegbaum_auswahl import zeilenschluessel
from ui.belegbaum_zustand import zustand_sichern, zustand_wiederherstellen


def _rechnungen_pro_bestellung(records, nummern=None):
    rechnungen = {}
    for rec in records:
        referenz = rec.get("bestellnr")
        if (referenz
                and rec.get("typ") in ("Rechnung", "Anforderung")
                and rec.get("status") not in ("storniert","abgebrochen","entwurf")
                and not rec.get("entwurf") and not rec.get("historische_fassung")
                and (nummern is None or referenz in nummern)):
            rechnungen.setdefault(referenz, []).append(rec)
    return rechnungen


def _bestellstatus(bestellung, rechnungen, index=None, rueckzahlungen=None):
    status = bestellung.get("status")
    if status in ("storniert", "abgebrochen"):
        return status
    if bestellung.get("entwurf"):
        return "entwurf"
    if index is None:
        index = firmenindex()
    rechnungen = [r for r in rechnungen if gleiche_firma(bestellung,r,index)]
    if rechnungen and all(rec.get("status") == "bezahlt"
            and not (rueckzahlungen or {}).get(rec.get("id"), ("", 0))[1] for rec in rechnungen):
        return "bezahlt"
    return "offen"


class UebersichtBaumRefresh:
    def _aktivierungs_signatur(self):
        """Leichter Datenabgleich ohne teuren Qt-Baum-Neuaufbau.

        Belege werden in der Anwendung auch direkt in-place verändert.
        Daher reicht ein Listen-ID- oder Längenvergleich allein nicht.
        Die Signatur enthält die sichtbaren Felder, Beziehungen, Zahlungen
        und Suchtexte. Echte refresh()-Aufrufe bleiben stets erzwungen.
        """
        records = self.app.belege_records
        wawi_modul = sys.modules.get("warenwirtschaft")
        return baum_signatur(
            records, unternehmen=beleg_unternehmen,
            wawi_version=getattr(wawi_modul, "_lieferscheine_version", 0),
            getrennt=self._getrennte_ansicht(), bereich=self.bereich,
            konto=self.konto_filter.currentData(), firma=self.firma_combo.currentData(),
            status=self.e_status.currentText(), gruppe=self.group_combo.currentText(),
            suche=self.e_search.text(), heute=datetime.now().date())


    def refresh_bei_aktivierung(self):
        """Beim Wiederöffnen nur aktualisieren, wenn Daten verändert wurden."""
        if getattr(self, "_server_draft_source", None) is not None:
            self.refresh()
            return True
        getattr(self, "reise_hinweise_aktualisieren", lambda: None)()
        signatur = None
        if (getattr(self, "_hatte_refresh", False)
                and not getattr(self, "_beleg_refresh_ausstehend", False)):
            signatur = self._aktivierungs_signatur()
            if signatur == getattr(self, "_letzte_aktivierungs_signatur", None):
                self.aktionsleiste.setVisible(not bool(
                    getattr(self.app, "_ribbon_aktions_versteckt", lambda: False)()))
                getattr(self, "_vertragsdetail_aktualisieren", lambda **_: None)()
                return False
        if signatur is None:
            self.refresh()
        else:
            self.refresh(aktuelle_signatur=signatur)
        return True


    def _suche_aktualisieren(self, *_):
        if len(getattr(self.app, 'belege_records', ())) >= 800:
            self._such_timer.start()
        else:
            self.refresh()


    def refresh(self, *_, aktuelle_signatur=None, zahlung_ids=()):
        if getattr(self, "_server_draft_source", None) is not None:
            return self._refresh_server_drafts()
        # Andere Aktionen (Status, Firmenwechsel, Speichern) aktualisieren
        # sofort und machen eine ausstehende Suchaktualisierung überflüssig.
        timer = getattr(self, '_such_timer', None)
        if timer is not None:
            timer.stop()
        # Ein einzelner Neuaufbau rendert oft tausende Eintraege. Ohne
        # Lesesnapshot wuerde jeder Betrag und jede Richtungspruefung die
        # gesamte Dokumenttyp-Registry erneut kopieren/aus SQLite laden.
        with dokumenttypen_lesesnapshot(), alt_auftragsarten_lesesnapshot():
            # Der bisherige Vollrefresh normalisiert alle Finanzbelege vor
            # dem Anzeigen. Auch beim Teilrefresh muss das zuerst geschehen,
            # damit keine noch unnormalisierten Werte gezeigt werden.
            from core.reisekosten_buchung import normalisiere_finanzbeleg
            signatur = aktuelle_signatur
            for record in self.app.belege_records:
                if signatur is None:
                    normalisiere_finanzbeleg(record)
                    continue
                vorher = (record.get("status"), record.get("gesamtbetrag"))
                normalisiere_finanzbeleg(record)
                if vorher != (record.get("status"), record.get("gesamtbetrag")):
                    signatur = None
            # A child payout changes the *parent* status and balance as well.
            # Only a changed projection forces a complete rebuild; unrelated
            # updates keep the existing fast incremental path.
            vorher_rueck = getattr(self, "_rueckzahlung_anzeige", {})
            self._rueckzahlung_anzeige = rueckzahlungsstaende(self.app.belege_records)
            if vorher_rueck != self._rueckzahlung_anzeige:
                result = self._refresh_mit_snapshot()
                self._beleg_refresh_ausstehend = False
                return result
            # Fuer Zeilen- und Struktur-Deltas denselben teuren Snapshot
            # verwenden. Im Vollaufbau wird nach ggf. abgeleitetem
            # Auftragsstatus erneut signiert, da dieser sich aendern kann.
            if (signatur is None and getattr(self, "_hatte_refresh", False)
                    and getattr(self, "_saldo_belege", None) is not None
                    and not self.e_search.text().strip()
                    and self.group_combo.currentText() == "Keine"
                    and self.e_status.currentText() == "Alle"):
                signatur = self._aktivierungs_signatur()
            if not getattr(self, "im_vertragsbereich", lambda: False)() and not getattr(
                    self, "_vertragszeilen", {}) and self._versuche_zeilen_refresh(
                        aktuelle_signatur=signatur, zahlung_ids=zahlung_ids):
                self._beleg_refresh_ausstehend = False
                return
            if not getattr(self, "im_vertragsbereich", lambda: False)() and not getattr(
                    self, "_vertragszeilen", {}) and self._versuche_struktur_refresh(aktuelle_signatur=signatur):
                self._beleg_refresh_ausstehend = False
                return
            result = self._refresh_mit_snapshot()
            self._beleg_refresh_ausstehend = False
            return result


    @staticmethod
    def _saldo_der_belege(records, rueckzahlungen=None):
        records = tuple(records)
        if rueckzahlungen is None:
            rueckzahlungen = rueckzahlungsstaende(records)
        ids = {r.get("id") for r in records}
        offen = 0.0
        for rec in records:
            stand = rueckzahlungen.get(rec.get("id"))
            if stand is not None:
                # The child carries the obligation when visible. If filtered
                # out (e.g. debtor-only), the parent still shows its balance.
                if stand[0] != "rueckzahlung_pruefen" and (not stand[2] or stand[2] not in ids):
                    offen -= float(stand[1])
                continue
            if (rec["status"] not in ("bezahlt", "storniert", "entwurf",
                                       "abgebrochen", "ausgestellt")
                    and rec.get("typ") not in ("Storno", "Bestellung", "Abbruch")
                    and ist_finanzbeleg(rec)):
                offen += anzeigebetrag(
                    rec, rec["gesamtbetrag"] - rec["bezahlter_betrag"])
        return offen


    def _versuche_zeilen_refresh(self, *, aktuelle_signatur=None, zahlung_ids=()):
        """Beträge/Datumswerte direkt auf bestehenden Modellknoten ändern.

        Alles, was Baumstruktur, Statusfilter, Gruppierung oder Mahn-Kinder
        beeinflussen könnte, fällt auf den vollständig getesteten Aufbau
        zurück. Selektion, Scrollposition und aufgeklappte Knoten bleiben
        beim Teilrefresh automatisch erhalten.
        """
        if (not getattr(self, "_hatte_refresh", False)
                or self._saldo_belege is None
                or self.e_search.text().strip()
                or self.group_combo.currentText() != "Keine"
                or self.e_status.currentText() != "Alle"):
            return False
        if aktuelle_signatur is None:
            aktuelle_signatur = self._aktivierungs_signatur()
        ids = geaenderte_zeilen(
            getattr(self, "_letzte_aktivierungs_signatur", None),
            aktuelle_signatur, zahlung_ids=zahlung_ids)
        if ids is None:
            return False
        records = self.app.belege_records
        index = getattr(self, "_beleg_auswahl_index", None)
        index_aktuell = index is not None and index.aktuell(records, ids)
        if index_aktuell:
            belege = {r.get("id"): r for r in index.auswahl(ids)}
        else:
            belege = {r.get("id"): r for r in records}
        # Die Nummern sind nach dem Signaturvergleich eindeutig. Eine
        # geänderte Elternrechnung mit Mahn-Kindern oder die Änderung eines
        # Auftrags erhält sicherheitshalber einen vollständigen Refresh.
        for rid in ids:
            rec = belege[rid]
            if (rid not in self._knoten_nach_id
                    or rec.get("mahnungen")
                    or rec.get("typ") == "Bestellung"):
                return False

        zahlung_ids = set(zahlung_ids)
        bestellnummern = {belege[rid]["bestellnr"] for rid in ids
                         if rid in zahlung_ids and belege[rid].get("bestellnr")
                         and belege[rid].get("typ") in ("Rechnung", "Anforderung")}
        if bestellnummern:
            rechnungen = _rechnungen_pro_bestellung(records, bestellnummern)
            index = firmenindex()
            signatur_zeilen = list(aktuelle_signatur[2])
            bestellungen = []
            for pos, best in enumerate(records):
                nummer = best.get("rechnungsnummer")
                rid = best.get("id")
                if (best.get("typ") != "Bestellung" or nummer not in bestellnummern
                        or rid not in self._knoten_nach_id):
                    continue
                status = _bestellstatus(best, rechnungen.get(nummer, ()), index, getattr(self, "_rueckzahlung_anzeige", {}))
                if status != best.get("status"):
                    best["status"] = status
                    belege[rid] = best
                    bestellungen.append(rid)
                    zeile = signatur_zeilen[pos]
                    signatur_zeilen[pos] = (*zeile[:3], status, *zeile[4:])
            if bestellungen:
                ids = (*ids, *bestellungen)
                aktuelle_signatur = (*aktuelle_signatur[:2], tuple(signatur_zeilen),
                                     *aktuelle_signatur[3:])
        # Bei Copy-on-write können unter derselben stabilen Beleg-ID neue
        # Dictionary-Objekte stehen. Die sichtbaren Saldo-Daten müssen vor
        # dem Anzeigen auf diese *aktuellen* Objekte umgebunden werden;
        # andernfalls zeigt das Modell neue Beträge, der Saldo aber alte.
        geaenderte = set(ids)
        neue_saldo_belege = tuple(
            belege.get(record.get("id"), record)
            if record.get("id") in geaenderte else record
            for record in self._saldo_belege)
        with _baum_gebuendelt(self.tree):
            for rid in ids:
                existing = self._knoten_nach_id[rid]
                # Die aktive Sortierspalte entscheidet, ob ein Resort noetig
                # ist. Eine reine Betragsaenderung soll bei Datumssortierung
                # weder Modellreset noch Scroll-/Selektionswechsel erzeugen.
                sort_vergleich = callable(getattr(self.tree, 'sort_key_for_item', None))
                sort_vorher = self.tree.sort_key_for_item(existing) if sort_vergleich else None
                replacement = self._make_node(belege[rid])
                if hasattr(existing, 'uebernehme_anzeige'):
                    existing.uebernehme_anzeige(replacement)
                else:
                    # Kompatibilitaet fuer spezielle Alt-Widget-Tests.
                    for c in range(12):
                        if existing.text(c) != replacement.text(c):
                            existing.setText(c, replacement.text(c))
                        existing.setForeground(c, replacement.foreground(c))
                        existing.setFont(c, replacement.font(c))
                        existing.setTextAlignment(c, replacement.textAlignment(c))
                    existing.setData(4, Qt.UserRole,
                                     replacement.data(4, Qt.UserRole))
                if sort_vergleich:
                    self.tree.notify_item_changed(
                        existing,
                        sort_key_changed=(sort_vorher != self.tree.sort_key_for_item(existing)))
                else:
                    self.tree.notify_item_changed(existing)
        self._saldo_belege = neue_saldo_belege
        # Bei einem ersetzten Listenobjekt passt der bisherige Auswahlindex
        # nicht mehr; bei In-place-Commits bleiben die Positionen gültig.
        if not index_aktuell:
            self._beleg_auswahl_index = BelegAuswahlIndex(records)
        self.lbl_offen.setText(f"Saldo: {self._saldo_der_belege(neue_saldo_belege, getattr(self, '_rueckzahlung_anzeige', {})):.2f} EUR")
        self._update_buttons()
        self._letzte_aktivierungs_signatur = aktuelle_signatur
        return True


    def _versuche_struktur_refresh(self, *, aktuelle_signatur=None):
        """Unabhaengige Belege ohne kompletten Qt-Baumaufbau ein-/austragen.

        Der sichere Delta-Plan ist rein datenbasiert. Hier werden zusaetzlich
        Qt-Eltern und Kindknoten geprueft, *bevor* der Baum mutiert wird. Jede
        Aenderung an verknuepften Dokumenten, Filtern oder Gruppierungen wird
        weiterhin durch _refresh_mit_snapshot() verarbeitet.
        """
        if (not getattr(self, "_hatte_refresh", False)
                or self._saldo_belege is None
                or self.e_search.text().strip()
                or self.group_combo.currentText() != "Keine"
                or self.e_status.currentText() != "Alle"
                # Ein Entfernen kann die aktive Firmenauswahl auf "Alle"
                # zuruecksetzen; dann muss die ganze Sicht neu gefiltert werden.
                or self.firma_combo.currentData() not in (None, "Alle", "alle")):
            return False
        signatur = (aktuelle_signatur if aktuelle_signatur is not None
                    else self._aktivierungs_signatur())
        delta = struktur_delta(
            getattr(self, "_letzte_aktivierungs_signatur", None), signatur)
        if delta is None:
            return False
        records = self.app.belege_records
        belege = {r.get("id"): r for r in records}
        firma_filter = self.firma_combo.currentData()
        getrennt = self._getrennte_ansicht()

        # Vorab alle Qt-Operationen absichern. Bei versteckten Dokumenten
        # existiert absichtlich kein Baumknoten; ihr Delta ist nur intern.
        zu_entfernen = []
        for identifier in delta.entfernt:
            node = self._knoten_nach_id.get(identifier)
            if node is None:
                continue
            position = self.tree.indexOfTopLevelItem(node)
            if position < 0 or node.childCount():
                return False
            zu_entfernen.append((identifier, node))

        zu_erganzen = []
        for identifier in delta.hinzugefuegt:
            record = belege[identifier]
            if record.get("typ") in ("Reiseplanung", "Reisevertrag") or record.get("vertragsbezug"):
                return False
            if not self._matches(record, "", firma_filter, "Alle",
                                 getrennt=getrennt):
                continue
            if identifier in self._knoten_nach_id:
                return False
            zu_erganzen.append(record)

        vorher_sichtbar = {id(record) for record in self._saldo_belege}
        weitere_sichtbar = {id(record) for record in zu_erganzen}
        # Die sichtbaren Korrektur-Mutterbelege aus dem vorherigen Baum
        # duerfen dabei nicht verlorengehen. Die relative Belegreihenfolge
        # entspricht nach dem Delta weiterhin der app.belege_records-Liste.
        neues_saldo_set = vorher_sichtbar | weitere_sichtbar
        neue_saldo_belege = tuple(
            record for record in records if id(record) in neues_saldo_set)

        with _baum_gebuendelt(self.tree):
            for identifier, node in zu_entfernen:
                position = self.tree.indexOfTopLevelItem(node)
                # takeTopLevelItem entfernt keine verknuepften Elternknoten,
                # denn solche wurden bereits vorab ausgeschlossen.
                self.tree.takeTopLevelItem(position)
                self._knoten_nach_id.pop(identifier, None)
            for record in zu_erganzen:
                self.tree.addTopLevelItem(self._make_node(record))

        self._saldo_belege = neue_saldo_belege
        self._beleg_auswahl_index = BelegAuswahlIndex(records)
        self.lbl_offen.setText(
            f"Saldo: {self._saldo_der_belege(neue_saldo_belege, getattr(self, '_rueckzahlung_anzeige', {})):.2f} EUR")
        self._firmenfilter_aktualisieren(refresh_on_reset=False)
        self._update_buttons()
        self._letzte_aktivierungs_signatur = signatur
        return True


    def _korrektur_rechnungen(self, records):
        """Rechnung per ID, bei Altbelegen über eine eindeutige Nummer finden."""
        rechnungen = [r for r in records if r.get("typ") in ("Rechnung", "Eingangsrechnung")]
        nach_id = {r["id"]: r for r in rechnungen if r.get("id")}
        nach_nummer = {}
        for r in rechnungen:
            if nr := r.get("rechnungsnummer"):
                nach_nummer.setdefault(nr, []).append(r)
        zuordnung = {}
        index = firmenindex()
        for r in records:
            if r.get("typ") not in ("Rechnungskorrektur", "Änderungsrechnung"):
                continue
            mutter = nach_id.get(r.get("aenderung_fuer_id"))
            if mutter is not None:
                if not gleiche_firma(r,mutter,index):
                    continue
            else:
                kandidaten = [k for k in nach_nummer.get(r.get("aenderung_fuer"), [])
                              if gleiche_firma(r,k,index)]
                mutter = kandidaten[0] if len(kandidaten) == 1 else None
            if mutter is not None:
                zuordnung[id(r)] = mutter
        return zuordnung


    def _refresh_mit_snapshot(self):
        start_refresh = perf_counter()
        app = self.app
        # Derselbe Lesesnapshot liefert Mehrfachauswahl ohne jedes Mal
        # wieder die komplette Belegliste nach den Qt-IDs zu durchsuchen.
        self._beleg_auswahl_index = BelegAuswahlIndex(app.belege_records)
        self.ansicht_tabs.hide()
        self.aktionsleiste.setVisible(not bool(getattr(app, "_ribbon_aktions_versteckt", lambda: False)()))

        # QModelIndex und Knoten werden beim Reset ungültig. Nur stabile
        # Identitäten und den obersten sichtbaren Scrollanker behalten.
        vorheriger_zustand = zustand_sichern(self.tree)
        self._hatte_refresh = True

        # Unternehmensfilter aktuell halten
        self._firmenfilter_aktualisieren(refresh_on_reset=False)

        q = self.e_search.text().strip().lower()
        firma_filter = self.firma_combo.currentData()
        status_filter = self.e_status.currentText() \
            if hasattr(self, "e_status") else "Alle"
        mode = self.group_combo.currentText()
        with _baum_gebuendelt(self.tree, reset=True):
            # Veraltete Beleg-ID-Referenzen vor dem Modell-Reset freigeben.
            self._knoten_nach_id.clear()
            self.tree.clear()
            offen = 0.0
            getrennt = self._getrennte_ansicht()
            korrektur_rechnungen = self._korrektur_rechnungen(app.belege_records)
            def passt(record, suche):
                return self._matches(record, suche, firma_filter, status_filter,
                                     getrennt=getrennt)

            vertragsknoten = getattr(self, "_vertragszeilen_laden", lambda *_: ())(
                q, firma_filter, status_filter)
            visible = [r for r in app.belege_records
                       if id(r) not in korrektur_rechnungen and passt(r, q)]
            # Bei getrennter Belegansicht oder einer Suche den passenden
            # sichtbaren Vertragsvorgang mit seiner echten Planungszeile zeigen.
            kontextplanungen = getattr(self, "_vertragsbaum_planungskontext", lambda *_: ())
            sichtbare_ids = {id(r) for r in visible}
            visible.extend(r for r in kontextplanungen(vertragsknoten)
                           if id(r) not in sichtbare_ids and self._matches(
                               r, "", firma_filter, status_filter, getrennt=False))
            sichtbare_rechnungen = {id(r) for r in visible}
            sichtbar_durch_korrektur = set()
            korrekturen = []
            for r in app.belege_records:
                mutter = korrektur_rechnungen.get(id(r))
                if mutter is None:
                    continue
                mutter_id = id(mutter)
                if mutter_id not in sichtbare_rechnungen:
                    if not (q and self._matches(r, q, None, getrennt=False) and passt(mutter, "")):
                        continue
                    if mutter_id not in sichtbar_durch_korrektur:
                        visible.append(mutter)
                        sichtbar_durch_korrektur.add(mutter_id)
                korrekturen.append((r, mutter))
            # Aufbewahren für die reine Betragsaktualisierung ohne Neuaufbau.
            # Das sind dieselben sichtbaren Objekte wie beim Vollrefresh.
            self._saldo_belege = tuple(visible)
            offen = self._saldo_der_belege(visible, getattr(self, "_rueckzahlung_anzeige", {}))

            # Bestellstatus = Zustand der Unterdokumente. Vorher wurde für
            # JEDE Bestellung der komplette Belegbestand durchsucht (O(n²)).
            # Ein einmaliger Index hält den Refresh auch bei großen Datenbeständen
            # auf macOS/Windows schnell, ohne die Geschäftslogik zu ändern.
            bestellungen = [r for r in visible if r.get("typ") == "Bestellung"]
            if bestellungen:
                rechnungen = _rechnungen_pro_bestellung(app.belege_records)
                index = firmenindex()
                for best in bestellungen:
                    best["status"] = _bestellstatus(best, rechnungen.get(best.get("rechnungsnummer"), ()), index, getattr(self, "_rueckzahlung_anzeige", {}))

            # Hierarchieberechnung und Qt-Darstellung sind getrennt. Dadurch
            # lassen sich Belegbeziehungen künftig auch in einem
            # QAbstractItemModel abbilden, ohne die Fachlogik zu duplizieren.
            # Wawi-Daten erst laden, wenn sichtbare Aufträge existieren.
            wawi_ls = []
            if bestellungen:
                try:
                    from warenwirtschaft import load_lieferscheine
                except ImportError:
                    load_lieferscheine = None
                if load_lieferscheine is not None:
                    try:
                        wawi_ls = list(load_lieferscheine())
                    except Exception:
                        wawi_ls = []
            plan = baum_planen(
                visible, korrekturen, gruppierung=mode, ist_intern=ist_intern,
                wawi_lieferscheine=wawi_ls, suche_aktiv=bool(q))
            korrektur_ausklappen = {("beleg", str(rid), None)
                                   for rid in plan.korrektur_eltern if rid}

            group_nodes = {}
            node_by_obj = {}
            entries = []
            # Alle Dokumentknoten vorab erstellen. Elternbelege können in der
            # Datenbankliste hinter ihren Kindern stehen (rechnung_fuer).
            # Eine Qt-Zuordnung wird nicht über potenziell doppelte
            # Rechnungsnummern, sondern über die konkrete Objekt-ID gehalten.
            for eintrag in plan.eintraege:
                if eintrag.art == "wawi":
                    entries.append((eintrag, None))
                    continue
                node = self._make_node(eintrag.daten)
                node_by_obj.setdefault(id(eintrag.daten), node)
                entries.append((eintrag, node))

            def gnode(key):
                if key not in group_nodes:
                    n = self._belegbaum_item([key] + [""] * 11, sortable=True)
                    f = n.font(0); f.setBold(True); n.setFont(0, f)
                    n.setForeground(0, QColor("#6fbf92"))
                    n.setData(0, Qt.UserRole + 2, key)
                    self.tree.addTopLevelItem(n)
                    group_nodes[key] = n
                return group_nodes[key]

            beziehungen = getattr(self, "_vertragsbaum_beziehungen", lambda *_: ({}, {}))
            planung_eltern, vertrag_eltern = beziehungen(entries, vertragsknoten)
            such_weiter_ausklappen = {
                schluessel
                for parent in (*planung_eltern.values(), *vertrag_eltern.values())
                if (schluessel := zeilenschluessel(parent, Qt.UserRole)) is not None
            } if q else set()

            for eintrag, node in entries:
                parent = node_by_obj.get(eintrag.parent_objekt)
                if eintrag.art == "wawi":
                    if parent is None:
                        continue
                    ls = eintrag.daten
                    node = self._belegbaum_item([
                        ls.get("nummer", ""), "Lieferschein (Wawi)",
                        (ls.get("empfaenger") or {}).get("name", ""),
                        parent.text(3), ls.get("datum", "").split(" ")[0],
                        "", "-", "ohne Berechnung", "", "", "Ausgestellt", ""])
                    node.setData(0, Qt.UserRole, None)
                    node.setData(0, Qt.UserRole + 3, ls.get("nummer", ""))
                    for c in range(12):
                        node.setForeground(c, QColor("#6f9fd8"))
                if parent is None and eintrag.art == "beleg":
                    parent = planung_eltern.get(id(node)) or vertrag_eltern.get(id(node))
                if parent is not None:
                    parent.addChild(node)
                elif eintrag.gruppe is not None:
                    gnode(eintrag.gruppe).addChild(node)
                else:
                    self.tree.addTopLevelItem(node)

            for node in vertragsknoten:
                if (parent := planung_eltern.get(id(node))) is not None:
                    parent.addChild(node)
                    continue
                gruppe = node.text(2 if mode == "Empfänger" else 1) if mode in ("Empfänger", "Typ") else ""
                if mode in ("Empfänger", "Typ"):
                    gnode(gruppe or "Ohne Empfänger").addChild(node)
                else:
                    self.tree.addTopLevelItem(node)
            for key, n in group_nodes.items():
                n.setText(0, f"{key} ({n.childCount()})")

        zustand_wiederherstellen(
            self.tree, vorheriger_zustand,
            extra_ausgeklappt=korrektur_ausklappen | such_weiter_ausklappen,
        )
        self.lbl_offen.setText(f"Saldo: {offen:.2f} EUR")
        getattr(self, "_vertragsdetail_aktualisieren", lambda **_: None)(nach_refresh=True)
        self._update_buttons()
        # Nach dem vollständigen Baum-Neuaufbau ist die Signatur gültig;
        # spätere Tabwechsel dürfen die unveränderte Ansicht wiederverwenden.
        self._letzte_aktivierungs_signatur = self._aktivierungs_signatur()
        perf_log = getattr(app, "_perf_log", None)
        if callable(getattr(perf_log, "record", None)):
            perf_log.record("Belegbaum " + ("Dokumente" if self.bereich == "dokumente"
                        else "Auftraege"), (perf_counter() - start_refresh) * 1000,
                            threshold_ms=120)
