"""Registrierung der Warenwirtschaft-Aktionen im Ribbon.

Aktionen dürfen auch bei leerem Artikelbestand verfügbar bleiben.
Bestandsabhängig sind nur explizite enabled_key-Prädikate.
"""

# Unabhängig von vorhandenem Artikelbestand und Artikelauswahl.
UNABHAENGIGE_WWS_AKTIONEN = frozenset({
    "wws.artikel_neu", "wws.bestellung", "wws.bestell_uebersicht",
    "wws.eingang", "wws.bundle", "wws.ki_vorschlaege",
    "wws.import_csv", "wws.export_csv", "wws.lieferanten",
    "wws.ort_neu", "wws.ls_verwalten", "wws.reports_refresh",
})


def registriere_wws_aktionen(app, a, _bind):
        # Warenwirtschaft: Bestand/Lagerorte im Modul; Buchungen als
        # Buttons mit eigenem Fenster (Umlagerung/Ein-/Ausgang/
        # Lieferschein). Unterseiten entsprechen den RIBBON_GROUPS.
        wws = getattr(app, "wws_tab", None)
        if wws:
            _bind("wws.artikel_neu", wws._artikel_neu_dialog)
            _bind("wws.artikel_bearbeiten", wws._artikel_bearbeiten_dialog)
            _bind("wws.mindestbestand", wws._set_min)
            _bind("wws.etikett", wws._etikett_drucken)
            _bind("wws.foto", wws._artikel_foto)
            _bind("wws.bestand_refresh", wws.refresh_bestand)
            _bind("wws.ort_neu", wws._loc_add)
            _bind("wws.ort_details", wws._loc_save_details)
            _bind("wws.ort_loeschen", wws._loc_remove)
            _bind("wws.transfer", wws._umlagerung_dialog)
            _bind("wws.transfer_refresh", wws.refresh_bestand)
            _bind("wws.eingang", wws._eingang_dialog)
            _bind("wws.ausgang", wws._ausgang_dialog)
            _bind("wws.ls_erstellen", wws._lieferschein_dialog)
            _bind("wws.ls_verwalten", wws._ls_verwalten)
            _bind("wws.reports_refresh", wws.refresh_reports)
            _bind("wws.journal_refresh", wws.refresh_journal)
            # Custom-Reports-Gruppe (Band): gleiche Slots wie die
            # Seiten-Buttons; Prädikat = Report in der Combo gewählt.
            _bind("wws.report_neu", wws._rep_neu)
            _bind("wws.report_bearbeiten", wws._rep_bearbeiten)
            _bind("wws.report_loeschen", wws._rep_loeschen)
            # Erweiterte Band-Gruppen (Artikel/Lager/Einkauf/Struktur/
            # Automatik/Daten) -> Dialoge aus ww_ribbon_dialoge.py.
            _bind("wws.artikel_duplizieren", wws._duplizieren_dialog)
            _bind("wws.preise", wws._preise_dialog)
            _bind("wws.korrektur", wws._korrektur_dialog)
            _bind("wws.inventur", wws._inventur_dialog)
            _bind("wws.charge_mhd", wws._charge_dialog)
            _bind("wws.historie", wws._historie_dialog)
            _bind("wws.bestellung", wws._bestellung_dialog)
            _bind("wws.bestell_uebersicht", wws._bestell_uebersicht_dialog)
            _bind("wws.bundle", wws._bundle_dialog)
            _bind("wws.ki_vorschlaege", wws._ki_dialog)
            _bind("wws.import_csv", wws._import_dialog)
            _bind("wws.export_csv", wws._export_dialog)
            _bind("wws.lieferanten", wws._lieferanten_tab_oeffnen)
            # Unterseiten-Bänder 'WWS-Reports'/'Lagerjournal' ergänzen:
            # 'Anzeigen' fehlte bisher völlig (der Seiten-Button ist
            # '_dyn' und wird beim ausgeklappten Band versteckt - ohne
            # Band-Gegenstück war die Funktion dort nicht erreichbar),
            # ebenso Filter-Reset und die Sprungaktionen.
            _bind("wws.report_anzeigen", wws._rep_ausfuehren)
            _bind("wws.journal_filter", wws._journal_filter_reset)
            _bind("wws.journal_oeffnen", wws._journal_tab_oeffnen)
            _bind("wws.ort_oeffnen", wws._ort_tab_oeffnen)
            a["wws.report_gewaehlt"] = lambda: (
                wws.rep_combo.currentData() is not None)
            a["wws.artikel_gewaehlt"] = lambda: (
                wws._sel_artikel(quiet=True) is not None)
            # Lieferanten: Neuanlage im Band, Bearbeiten/Entfernen im
            # selben Detailformular (auch bei kompakter Popupanzeige).
            lp = getattr(wws, "panel_lieferanten", None)
            if lp:
                _bind("lieferant.neu", lp._neu)
                _bind("lieferant.kontaktieren", lp.kontaktieren)
                a["lieferant.kontaktierbar"] = lambda:app.tabs.tabText(app.tabs.currentIndex()).replace("&&","&")=="Warenwirtschaft" and lp.kontaktierbar()
                _bind("lieferant.bearbeiten", lp._bearbeiten)
                _bind("lieferant.loeschen", lp._loeschen)
                _bind("lieferant.refresh", lp.refresh)
                a["lieferant.gewaehlt"] = lambda lp=lp: bool(
                    lp.tree.selectedItems())

        # Umschalter Simpel/Erweitert (Band-Eintrag des Moduls
        # Warenwirtschaft; der Eintrag wird in JEDEM Bandkörper des
        # Moduls ergänzt - siehe RibbonShell._ansicht_gruppe_einbetten).
        _bind("wws.ansicht_simpel",
              lambda: app._setze_wws_modus("simpel"))
        _bind("wws.ansicht_erweitert",
              lambda: app._setze_wws_modus("erweitert"))
        a["wws.zeige_simpel"] = lambda: app._wws_modus() != "simpel"
        a["wws.zeige_erweitert"] = lambda: app._wws_modus() == "simpel"
        a["wws.erweitert_darf"] = lambda: app._wws_erweitert_erlaubt()

