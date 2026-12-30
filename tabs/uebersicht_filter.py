"""Firmen-, Typ-, Such- und Statusfilter der zentralen Belegübersicht.

Die Host-Ansicht stellt die Widgets bereit. Keine Datenmigration oder
Änderung der vorhandenen Filterschnittstellen.
"""
from datetime import datetime
from PySide6.QtCore import QSignalBlocker
from core.firmen_snapshot import beleg_profilname, beleg_unternehmen
from core.beleg_regeln import ist_eingang, ist_finanzbeleg
from core.doktypen import ist_intern
from tabs.uebersicht_baum_darstellung import angebots_status
from tabs.uebersicht_vertraege import ist_vertragsbeleg


def _status_key(label):
    """Filter-Anzeigetext -> interner Status-Key ('Teilweise' -> 'teilweise')."""
    mapping = {"Bezahlt": "bezahlt", "Teilweise": "teilweise",
               "Zu bezahlen": "zu bezahlen", "Ausstehend": "ausstehend", "Ausgestellt": "ausgestellt",
               "Entwurf": "entwurf", "Storniert": "storniert",
               "Abgebrochen": "abgebrochen"}
    return mapping.get(label, label.lower())


class UebersichtFilter:
    def _firmen_namen(self):
        namen = set(getattr(self.app, "firmenprofile", ()))
        for record in self.app.belege_records:
            profil = self._beleg_profil(record)
            if profil:
                namen.add(profil)
            elif not record.get("unternehmen_profil"):
                namen.add(beleg_unternehmen(record))
        return sorted(namen - {""}, key=str.casefold)

    def _firmenfilter_aktualisieren(self, *, refresh_on_reset=True):
        cur = self.firma_combo.currentData() or "alle"
        optionen = [("Alle", "alle"), ("Aktuelles Unternehmen", "aktuell")]
        if any(r.get("unternehmen_profil") and not self._beleg_profil(r)
               for r in self.app.belege_records):
            optionen.append(("Ohne gültiges Firmenprofil", "verwaist"))
        optionen.extend((name, "firma:" + name) for name in self._firmen_namen())
        vorhanden = [(self.firma_combo.itemText(i), self.firma_combo.itemData(i))
                     for i in range(self.firma_combo.count())]
        # Bei unveraenderten Unternehmensprofilen keine Combo loeschen und
        # neu anlegen: verhindert Layoutarbeit und Auswahl-Flackern.
        if vorhanden != optionen:
            with QSignalBlocker(self.firma_combo):
                self.firma_combo.clear()
                for beschriftung, identifier in optionen:
                    self.firma_combo.addItem(beschriftung, identifier)
                self.firma_combo.setCurrentIndex(max(0, self.firma_combo.findData(cur)))
        if refresh_on_reset and (cur != self.firma_combo.currentData() or cur == "aktuell"):
            self.refresh()
        else:
            self.b_unternehmen.setEnabled(
                self._kann_unternehmen_wechseln(self._get_selected_belege(quiet=True)))

    def _beleg_profil(self, rec):
        return beleg_profilname(rec, getattr(self.app, "firmenprofil_index", {}))

    def profil_gewechselt(self):
        if self.firma_combo.currentData() == "aktuell" or getattr(self, "vertrags_ribbon_kontext", lambda: False)():
            self.refresh()

    def _filteroptionen_aktualisieren(self):
        from core.auftragsansicht_config import filter_ids
        available = {
            "alle": "Alle · Debitoren und Kreditoren",
            "ausgang": "Debitoren · Ausgangsrechnungen",
            "eingang": "Kreditoren · Eingangsrechnungen",
            "vertraege": "Verträge",
        }
        previously = self.konto_filter.currentData()
        self.konto_filter.blockSignals(True)
        try:
            self.konto_filter.clear()
            for key in filter_ids():
                self.konto_filter.addItem(available.get(key, key.partition(":")[2]), key)
            if getattr(self, "_vertraege_erlaubt", lambda: False)():
                self.konto_filter.addItem(available["vertraege"], "vertraege")
            index = self.konto_filter.findData(previously)
            self.konto_filter.setCurrentIndex(max(0, index))
        finally:
            self.konto_filter.blockSignals(False)

    def filter_neu_laden(self):
        self._filteroptionen_aktualisieren()
        self.refresh()

    def _matches(self, rec, q, firma_filter, status_filter="Alle", *,
                 getrennt=None):
        richtung = self.konto_filter.currentData() if hasattr(self, "konto_filter") else "alle"
        if richtung == "vertraege" and not ist_vertragsbeleg(rec):
            return False
        if richtung == "eingang" and not ist_eingang(rec):
            return False
        if richtung == "ausgang" and ist_eingang(rec):
            return False
        if str(richtung).startswith("kategorie:"):
            from core.beleg_kategorien import kategorie_fuer_beleg
            if kategorie_fuer_beleg(rec) != richtung.split(":", 1)[1]:
                return False
        if getrennt is None:
            getrennt = self._getrennte_ansicht()
        if getrennt and ist_finanzbeleg(rec) != (self.bereich == "finanzen"):
            if not (getattr(self, "_vertraege_erlaubt", lambda: False)() and ist_vertragsbeleg(rec)):
                return False
        if firma_filter and firma_filter not in ("Alle", "alle"):
            zuordnung = self._beleg_profil(rec)
            if firma_filter == "aktuell":
                picker = getattr(getattr(self.app, "tabs", None), "company_pick", None)
                if not zuordnung or picker is None or zuordnung != picker.currentText():
                    return False
            elif firma_filter == "verwaist":
                if zuordnung or not rec.get("unternehmen_profil"):
                    return False
            else:
                name = firma_filter.removeprefix("firma:")
                if name not in (zuordnung, beleg_unternehmen(rec)):
                    return False
        stand = getattr(self, "_rueckzahlung_anzeige", {}).get(rec.get("id"))
        filter_status = rec.get("status")
        filter_faellig = rec.get("faellig")
        if stand is not None:
            name, _, _, filter_faellig = stand
            filter_status = ("bezahlt" if name == "rueckgezahlt" else
                             "teilweise" if name == "rueckzahlung_teilweise" else "zu bezahlen")
        if status_filter and status_filter != "Alle":
            if status_filter == "Offen":
                # offen = ausstehend/teilweise (Restbetrag > 0)
                if filter_status not in ("ausstehend", "zu bezahlen", "teilweise"):
                    return False
            elif status_filter == "Überfällig":
                if filter_status not in ("ausstehend", "zu bezahlen", "teilweise"):
                    return False
                try:
                    d = datetime.strptime(filter_faellig or "",
                                          "%d.%m.%Y").date()
                except ValueError:
                    return False
                if d >= datetime.now().date():
                    return False
            elif status_filter.startswith("Angebot "):
                # Angebots-Lebenszyklus (offen/angenommen/abgelehnt) —
                # nur Angebots-Belege betreffen den Filter
                if rec.get("typ") != "Angebot":
                    return False
                if angebots_status(rec) != status_filter.split(" ", 1)[1].lower():
                    return False
            elif filter_status != _status_key(status_filter):
                return False
        if not q:
            return True
        empf = rec.get("empfaenger") or {}
        hay = " ".join([
            rec.get("rechnungsnummer", ""), rec.get("typ", ""),
            rec.get("auftragsart", ""),
            rec.get("bestellnr") or "", empf.get("name", ""),
            empf.get("kundennr", ""), empf.get("email", ""),
            "intern" if ist_intern(rec.get("typ", "")) else "",
            beleg_unternehmen(rec),
            rec.get("datum", ""),
            " ".join(i.get("name", "") for i in rec.get("items", []))
        ]).lower()
        return q in hay

    def _getrennte_ansicht(self):
        owner = getattr(self.app, "settings_tab", None)
        cfg = getattr(owner, "settings", None)
        if callable(getattr(cfg, "get", None)):
            return cfg.get("auftraege_getrennte_tabs", False)
        from settings import load_settings
        return load_settings(include_secrets=False).get("auftraege_getrennte_tabs", False)

