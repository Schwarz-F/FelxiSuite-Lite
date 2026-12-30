# -*- coding: utf-8 -*-
"""Ribbon-Aktionsregistrierung, getrennt von Hauptfenster und Ribbon-Darstellung.

Die bestehende Zuordnung von Aktionsschlüsseln zu Methoden und Zustands-
Prädikaten ist unverändert. Der Mixin nutzt nur self und Builtins;
GUI-Widgets werden nicht während des Modulimports erzeugt.
"""

class RibbonActionsMixin:
    def _ribbon_actions(self):
        """Aktions-Keys des Ribbon -> Slots. Nicht geladene Module
        liefern None (Buttons erscheinen gedimmt). Slot-fähige Aktionen
        werden zusätzlich gegen die AKTIONS_RECHTE der Session geprüft:
        Ohne Recht bleibt der Band-Button gedimmt (gleiches Verhalten
        wie 'Modul nicht aktiv')."""
        a = {}

        def _bind(key, fn):
            if fn is not None and self._aktion_erlaubt(key):
                a[key] = fn

        # Daten-Designer im verzögert geladenen Einstellungen-Modul.
        # Lambda-Bindung vermeidet, dass der Editor bereits beim Start
        # als teures Widget aufgebaut werden muss.
        if getattr(self, "settings_tab", None) is not None:
            for key in (
                    "feld_neu", "feld_duplizieren", "feld_entfernen",
                    "feld_hoch", "feld_runter", "feld_uebernehmen",
                    "tab_neu", "tab_entfernen", "tab_hoch", "tab_runter",
                    "spaltenwerte", "datensaetze", "auftraege_loeschen",
                    "bereich_neu", "bereich_umbenennen", "bereich_loeschen",
                    "filter_neu", "filter_entfernen",
                    "speichern", "zuruecksetzen"):
                _bind("daten." + key,
                      lambda _checked=False, key=key: self.settings_tab.daten_ribbon_aktion(key))

        firma = getattr(getattr(self, "settings_tab", None), "firma", None)
        if firma is not None:
            _bind("firma.neu", firma.new_profile)
            _bind("firma.bearbeiten", firma.bearbeiten)
            _bind("firma.duplizieren", firma.duplizieren)
            _bind("firma.aktivieren", firma._auswahl_aktivieren)
            _bind("firma.speichern", firma.save_current_as_profile)
            _bind("firma.loeschen", firma.delete_selected_profile)
            a["firma.hat_auswahl"] = lambda: bool(firma._geladenes_profil)
            a["firma.kann_aktivieren"] = lambda: firma.b_aktivieren.isEnabled()
            a["firma.bearbeitet"] = lambda: firma.detail_edit_mode.editing

        # Dynamische Stammdatenbereiche: identische Aktionslogik wie im
        # zentralen Ribbon, keine doppelten Buttons im Seiteninhalt.
        for ident, bereich in (getattr(self, '_stammdaten_extra_tabs', None) or {}).items():
            for suffix, method in (
                ('neu', bereich.neu), ('bearbeiten', bereich.bearbeiten),
                ('speichern', bereich.speichern), ('loeschen', bereich.loeschen),
                ('aktualisieren', bereich.refresh),
                ('spalten', bereich.spalten_oeffnen),
            ):
                _bind(ident+'.'+suffix, method)

        # Dashboard: kein Band (Schnellzugriffe bleiben Original-Buttons
        # auf der Seite) - daher keine Aktions-Keys nötig.

        # Einheitlicher Ribbon für Dokument- und Auftragstypen.
        dtab = getattr(self, "dokumente_tab", None)
        if dtab is not None:
            _bind("dokumente.neu_dokument", lambda: dtab._neu("dokument"))
            _bind("dokumente.neu_auftrag", lambda: dtab._neu("auftrag"))
            _bind("dokumente.bearbeiten", dtab._bearbeiten_aktuell)
            _bind("dokumente.duplizieren", dtab._duplizieren_aktuell)
            _bind("dokumente.loeschen", dtab._loeschen_aktuell)
            _bind("dokumente.design", dtab._design_oeffnen)
            _bind("dokumente.ausgabetypen", dtab._ausgabetypen_oeffnen)
            _bind("dokumente.reportlab_designer", dtab._reportlab_designer_oeffnen)
            _bind("dokumente.systembearbeitung", dtab._systemvorlagen_umschalten)
            a["dokumente.systembearbeitung_aktiv"] = lambda dtab=dtab: bool(
                dtab._systemvorlagen_bearbeiten)
            _bind("dokumente.aktualisieren", dtab.refresh)
            a["dokumente.auswahl"] = lambda: bool(dtab._aktuell)
            a["dokumente.aenderbarer_typ"] = lambda: bool(
                dtab._aktuell and dtab._aktuell[0] != "vertrag")

        # Aufträge (Übersicht)
        ueb = getattr(self, "uebersicht_tab", None)
        if ueb:
            class AktiveBelegansicht:
                def __getattr__(_proxy, name):
                    wert = getattr(self._aktive_belegansicht(), name)
                    if callable(wert):
                        return lambda *args, **kwargs: getattr(self._aktive_belegansicht(), name)(*args, **kwargs)
                    return wert
            ueb = AktiveBelegansicht()
            def _vertragsansicht():
                ansicht = self._aktive_belegansicht()
                return ansicht if ansicht is self.uebersicht_tab else None

            def _vertrag_widget():
                ansicht = _vertragsansicht()
                return getattr(ansicht, "vertrags_ribbon_widget", lambda: None)()

            def _vertrag_kontext():
                ansicht = _vertragsansicht()
                return bool(getattr(ansicht, "vertrags_ribbon_kontext", lambda: False)())

            def _vertrag_in_auswahl():
                if _vertrag_kontext():
                    return True
                ansicht = _vertragsansicht()
                if ansicht is None:
                    return False
                from tabs.uebersicht_vertraege import VERTRAGSROLLE, ist_vertragsbeleg
                baum = getattr(ansicht, "tree", None)
                items = baum.selectedItems() if baum is not None else ()
                if any(item.data(0, VERTRAGSROLLE) for item in items):
                    return True
                return bool(items) and any(ist_vertragsbeleg(record)
                                           for record in self._get_selected_belege(quiet=True))

            def _vertragsrecht(recht):
                session = getattr(self, "session", None)
                return session is None or session.darf(recht)

            def _vertrag_aktion(key):
                widget = _vertrag_widget()
                return (getattr(widget, "vertrags_ribbon_aktionen", {}) or {}).get(key)

            def _vertrag_akt_erlaubt(key):
                rechte = {"entwurf": "akt_vertraege_entwurf", "nachtrag": "akt_vertraege_entwurf",
                          "ausgeben": "akt_vertraege_ausgabe", "nachweis": "akt_vertraege_nachweis",
                          "nachweis_export": "akt_vertraege_nachweis"}
                belegrechte = {"mail": "auftraege.email", "druck": "auftraege.drucken",
                               "export": "auftraege.pdf_export"}
                return (_vertragsrecht("tab_vertraege")
                        and (key not in rechte or _vertragsrecht(rechte[key]))
                        and (key not in belegrechte or self._aktion_erlaubt(belegrechte[key])))

            def _vertrag_aktiv(key):
                aktion = _vertrag_aktion(key)
                return bool(aktion is not None and aktion.isEnabled() and _vertrag_akt_erlaubt(key))

            def _vertrag_ausfuehren(key):
                aktion = _vertrag_aktion(key)
                if aktion is not None and aktion.isEnabled() and _vertrag_akt_erlaubt(key):
                    if hasattr(aktion, "trigger"):
                        aktion.trigger()
                    else:
                        aktion.click()

            def _workflow_aktiv():
                if not self._aktion_erlaubt("auftraege.workflow"):
                    return False
                if _vertrag_in_auswahl():
                    return _vertrag_kontext() and _vertragsrecht("tab_vertraege")
                return bool(self._get_selected_belege(quiet=True))

            def _workflow_ausfuehren():
                if not _workflow_aktiv():
                    return
                if _vertrag_kontext():
                    ansicht = _vertragsansicht()
                    return ansicht.vertragsakte_oeffnen()
                return ueb.workflow_fortschritt()

            a["auftraege.workflow_aktiv"] = _workflow_aktiv

            _bind("auftraege.neues_dokument", lambda: ueb.neues_dokument())
            _bind("auftraege.importieren", ueb.dokument_importieren)
            _bind("auftraege.eingangsmahnung", ueb.eingangsmahnung_erfassen)
            from core.beleg_regeln import ist_eingang
            a["auftraege.ist_kreditor"] = lambda: any(ist_eingang(r) for r in self._get_selected_belege(quiet=True))
            def _gemeinsame_belegaktion(namen, normal, vertrag, normal_aktiv):
                key = "auftraege." + namen

                def aktiv():
                    if _vertrag_in_auswahl():
                        return _vertrag_kontext() and _vertrag_aktiv(vertrag)
                    return self._aktion_erlaubt(key) and bool(normal_aktiv())

                def ausfuehren():
                    if not aktiv():
                        return
                    if _vertrag_kontext():
                        return _vertrag_ausfuehren(vertrag)
                    return normal()

                a[key] = ausfuehren
                a[key + "_kontext_sichtbar"] = lambda: not _vertrag_in_auswahl() or (
                    _vertrag_kontext() and _vertrag_aktiv(vertrag))
                return aktiv

            def _belegauswahl():
                return bool(self._get_selected_belege(quiet=True))

            a["auftraege.einzelbeleg_bearbeitbar"] = _gemeinsame_belegaktion(
                "bearbeiten", ueb.beleg_bearbeiten, "entwurf", ueb._bearbeitbarer_beleg)
            a["auftraege.pdf_export_aktiv"] = _gemeinsame_belegaktion(
                "pdf_export", ueb._pdf_export_aktuell, "export", _belegauswahl)
            a["auftraege.email_aktiv"] = _gemeinsame_belegaktion(
                "email", ueb.email_action, "mail", _belegauswahl)
            def _belegband_aktiv():
                return self.tabs.currentWidget() in (self.uebersicht_tab,getattr(self,"beleg_dokumente_tab",None))
            def _korrespondenz_aktiv():
                if not _belegband_aktiv():return False
                from services import aerion_mail as mail
                from ui.modul_verbindungen import modul_sichtbar
                auswahl=self._get_selected_belege(quiet=True)
                if len(auswahl)!=1:return False
                scope=mail.scope(self)
                return (len(auswahl)==1 and scope is not None and
                        mail.beleg_firma(auswahl[0])==scope.firma and mail.darf(self,"akt_mail_lesen")
                        and modul_sichtbar(self,"Kommunikation"))
            def _korrespondenz():
                from ui.modul_verbindungen import korrespondenz_oeffnen
                if _korrespondenz_aktiv():
                    korrespondenz_oeffnen(self,self._get_selected_belege(quiet=True)[0])
            _bind("auftraege.korrespondenz",_korrespondenz)
            a["auftraege.korrespondenz_aktiv"]=_korrespondenz_aktiv
            def _kunde_oeffnen_aktiv():
                if not _belegband_aktiv():return False
                from ui.modul_verbindungen import kunde_am_vorgang
                auswahl=self._get_selected_belege(quiet=True)
                return len(auswahl)==1 and kunde_am_vorgang(self,auswahl[0]) is not None
            def _kunde_oeffnen():
                from ui.modul_verbindungen import kunde_oeffnen
                if _kunde_oeffnen_aktiv():
                    kunde_oeffnen(self,self._get_selected_belege(quiet=True)[0])
            _bind("auftraege.kunde_oeffnen",_kunde_oeffnen)
            a["auftraege.kunde_oeffnen_aktiv"]=_kunde_oeffnen_aktiv
            def _mailanlagen_ziel():
                if not _belegband_aktiv():return None
                ansicht=_vertragsansicht()
                key=getattr(ansicht,"_vertragsauswahl",lambda:None)()
                if key:
                    return key[1],key[2]
                auswahl=self._get_selected_belege(quiet=True)
                if len(auswahl)==1:return "beleg",auswahl[0].get("id")
                return None
            def _mailanlagen_aktiv():
                ziel=_mailanlagen_ziel()
                if not ziel:return False
                from services import aerion_mail as mail
                # Nur Darstellung anhand der bereits sichtbaren Auswahl.
                # Die tatsächliche Aktion validiert Datensatz/Scope erneut.
                scope=mail.scope(self)
                if scope is None or not mail.darf(self,"akt_mail_lesen"):return False
                session=getattr(self,"session",None)
                if session is not None and not session.darf("tab_uebersicht"):return False
                if ziel[0] in ("dienst","reise"):
                    ansicht=_vertragsansicht()
                    key=getattr(ansicht,"_vertragsauswahl",lambda:None)()
                    return bool(key and key[0]==scope.firma and (session is None or session.darf("tab_vertraege")))
                auswahl=self._get_selected_belege(quiet=True)
                return bool(len(auswahl)==1 and mail.beleg_firma(auswahl[0])==scope.firma)
            def _mailanlagen():
                from ui.akten_mailanlagen import oeffnen
                ziel=_mailanlagen_ziel()
                if ziel:oeffnen(self,*ziel)
            _bind("auftraege.mailanlagen",_mailanlagen)
            a["auftraege.mailanlagen_aktiv"]=_mailanlagen_aktiv
            a["auftraege.drucken_aktiv"] = _gemeinsame_belegaktion(
                "drucken", ueb.drucken_action, "druck", _belegauswahl)
            a["auftraege.standard_lieferschein_aktiv"] = lambda: not _vertrag_in_auswahl()
            a["auftraege.standard_belegaktionen_sichtbar"] = lambda: not _vertrag_in_auswahl()
            _bind("auftraege.neue_bestellung", lambda: ueb.neue_bestellung())
            _bind("auftraege.lieferschein", ueb.lieferung_anlegen)
            _bind("auftraege.workflow", _workflow_ausfuehren)
            _bind("auftraege.bezahlt", ueb.mark_paid)
            _bind("auftraege.teilzahlung", ueb.mark_partial)
            _bind("auftraege.offen", ueb.mark_outstanding)
            _bind("auftraege.mahnung", ueb.create_mahnung)
            _bind("auftraege.mahnung_storno", ueb.mahnung_stornieren)
            _bind("auftraege.bestellung_fertig", ueb.bestellung_fertig)
            _bind("auftraege.bestellung_neu", ueb.bestellung_neu_generieren)
            _bind("auftraege.storno", self.storno_beleg)
            _bind("auftraege.loeschen", ueb.delete_beleg_entry)
            _bind("auftraege.e_rechnung_export", ueb.e_rechnung_exportieren)
            a["auftraege.e_rechnung_auswahl"] = lambda: bool(ueb._e_rechnung_auswahl())
            _bind("auftraege.unternehmen_wechseln", ueb.unternehmen_wechseln)
            a["auftraege.kann_unternehmen_wechseln"] = (
                lambda: ueb._kann_unternehmen_wechseln(
                    self._get_selected_belege(quiet=True)))
            _bind("auftraege.bon_nachdruck",
                  lambda: self.print_bon_for_record() if _bon_vorhanden() else None)
            _bind("auftraege.abo_abbuchen",
                  lambda: self.abonnements_abbuchen())
            _bind("auftraege.abo_abbrechen", self._abo_abbrechen)
            _bind("auftraege.sammelrechnung", ueb.sammelrechnung_erstellen)
            from ui.ribbon import VERTRAGS_VORGANGSFREMDE
            for key in VERTRAGS_VORGANGSFREMDE:
                if key in a:
                    fn = a[key]
                    a[key] = lambda *args, fn=fn, **kwargs: (
                        fn(*args, **kwargs) if not _vertrag_in_auswahl() else None)
            a["auftraege.hat_auswahl"] = lambda: bool(
                self._get_selected_belege(quiet=True))

            # ---- Zustands-Prädikate (sichtbar_key): nur sinnvolle
            # Aktionen im Band zeigen. Alle fragen die GLEICHE Auswahl
            # ab wie die Aktionen selbst (effektive Rechnungen bzw.
            # Auftrags-Kontext).
            effektive = ueb._effektive_rechnungen
            kontext = ueb._bestellung_kontext
            belege = self.belege_records

            def _zahlungsziele():
                from core.beleg_regeln import zahlungsziele
                targets, unklar = zahlungsziele(effektive(self._get_selected_belege(quiet=True)),
                                                 self.belege_records)
                return () if unklar else targets

            def _offen_vorhanden():
                """Bezahlt/Teilzahlung: mind. eine effektive Rechnung
                mit offENEM Restbetrag."""
                for r in _zahlungsziele():
                    if r.get("status") not in ("storniert", "entwurf") \
                            and r.get("gesamtbetrag", 0) \
                            - r.get("bezahlter_betrag", 0) > 0.005:
                        return True
                return False

            def _nicht_offen_vorhanden():
                """'Offen setzen' nur zeigen, wenn etwas zu öffnen ist
                (Restbetrag > 0 oder Status nicht ausstehend)."""
                for r in _zahlungsziele():
                    if r.get("status") != "storniert" and (
                            r.get("status") not in ("ausstehend", "zu bezahlen")
                            or r.get("bezahlter_betrag", 0) > 0):
                        return True
                return False

            def _mahnbar_vorhanden():
                """Mahnung: unbezahlte, nicht stornierte Rechnung/
                Anforderung (gleiche Regel wie create_mahnung_for)."""
                for r in effektive(self._get_selected_belege(quiet=True)):
                    from core.beleg_regeln import ist_eingang
                    if ist_eingang(r):
                        continue
                    if r.get("typ") in ("Rechnung", "Anforderung") \
                            and r.get("status") not in ("bezahlt",
                                                        "storniert"):
                        return True
                return False

            def _aktive_mahnung_vorhanden():
                """Mahnung stornieren: mind. eine nicht stornierte
                Mahnung an der Auswahl."""
                for r in effektive(self._get_selected_belege(quiet=True)):
                    from core.beleg_regeln import ist_eingang
                    if ist_eingang(r):
                        continue
                    if any(m.get("status") != "storniert"
                           for m in r.get("mahnungen", [])):
                        return True
                return False

            def _bon_vorhanden():
                from core.beleg_vorschau_optionen import bondruck_erlaubt
                auswahl = self._get_selected_belege(quiet=True)
                return bool(auswahl and bondruck_erlaubt(auswahl[0]))

            def _bestellung_vorhanden():
                """Lieferung anlegen / Dokumente neu: Auswahl betrifft
                einen Auftrag."""
                best, _docs = kontext()
                return bool(best and best.get("typ") == "Bestellung")

            def _entwurf_auftrag_vorhanden():
                """'Als fertig markieren' nur bei Entwurfs-Aufträgen
                (fertige bringen sonst nur den Hinweis-Dialog)."""
                best, _docs = kontext()
                return bool(best and best.get("typ") == "Bestellung"
                            and (best.get("entwurf")
                                 or best.get("status") == "entwurf"))

            def _stornierbar_vorhanden():
                """'Storno' nur zeigen, wenn die Auswahl wenigstens einen
                Beleg enthält, auf dem eine Stornorechnung möglich wäre
                (Regeln wie storno_beleg)."""
                from core.doktypen import stornierbar as _typ_stornierbar
                for r in self._get_selected_belege(quiet=True):
                    if r.get("typ") not in ("Storno", "Abbruch") \
                            and r.get("status") not in ("storniert",
                                                        "abgebrochen") \
                            and (r.get("typ") == "Bestellung"
                                 or _typ_stornierbar(r.get("typ", ""))):
                        return True
                return False

            def _abo_faellig_vorhanden():
                """'Aborechnungen erstellen' nur, wenn mindestens ein
                gewähltes Abo tatsächlich fällig ist."""
                from datetime import datetime as _dt
                heute = _dt.now().date()
                return any(self._abo_ist_faellig(r, heute)
                           for r in self._get_selected_belege(quiet=True))

            def _abo_aktiv_vorhanden():
                """'Abo abbrechen' nur bei Bestellungen mit aktivem
                Abonnement (gleiche Regel wie _abo_abbrechen)."""
                return any(self._abo_aktiv(r)
                           for r in self._get_selected_belege(quiet=True))

            a["auftraege.offen_vorhanden"] = _offen_vorhanden
            a["auftraege.nicht_offen_vorhanden"] = _nicht_offen_vorhanden
            a["auftraege.mahnbar_vorhanden"] = _mahnbar_vorhanden
            a["auftraege.aktive_mahnung_vorhanden"] = \
                _aktive_mahnung_vorhanden
            a["auftraege.bon_vorhanden"] = _bon_vorhanden
            a["auftraege.bestellung_vorhanden"] = _bestellung_vorhanden
            a["auftraege.entwurf_auftrag_vorhanden"] = \
                _entwurf_auftrag_vorhanden
            a["auftraege.stornierbar_vorhanden"] = _stornierbar_vorhanden
            a["auftraege.abo_faellig_vorhanden"] = _abo_faellig_vorhanden
            a["auftraege.abo_aktiv_vorhanden"] = _abo_aktiv_vorhanden

        # Kunden
        kun = getattr(self, "kunden_tab", None)
        if kun:
            _bind("kunden.neu", kun.neu)
            _bind("kunden.kontaktieren", kun.kontaktieren)
            a["kunden.kontaktierbar"] = lambda:self.tabs.currentWidget() is kun and kun.kontaktierbar()
            def _kundenpost_aktiv():
                if self.tabs.currentWidget() is not kun:return False
                from services import aerion_mail as mail
                from ui.modul_verbindungen import modul_sichtbar
                kunde=kun._kontakt_datensatz()
                if not kunde:return False
                scope=mail.scope(self)
                return bool(kunde and scope and mail.darf(self,"akt_mail_lesen") and
                            modul_sichtbar(self,"Kommunikation") and mail.valid_address(str(kunde.get("email") or "").strip())
                            and (kunde.get("unternehmen_profil")==scope.firma or kunde.get("unternehmensuebergreifend")))
            def _kundenpost():
                from ui.modul_verbindungen import kundenpost_oeffnen
                if _kundenpost_aktiv() and not kundenpost_oeffnen(self,kun._kontakt_datensatz()):
                    self.statusBar().showMessage("Kundenpost nicht verfügbar: Mailkonto oder eindeutige Kundenadresse fehlt.",6000)
            _bind("kunden.korrespondenz",_kundenpost)
            a["kunden.korrespondenz_aktiv"]=_kundenpost_aktiv
            _bind("kunden.ansicht_toggle", lambda kun=kun:
                  kun.ansicht_modus.setCurrentIndex(
                      0 if kun.ansicht_modus.currentData() == 'erweitert' else 1))
            a["kunden.ansicht_aktiv"] = lambda kun=kun: (
                kun.ansicht_modus.currentData() == 'erweitert')
            def _kunden_erweiterung_vorhanden():
                from core.stammdaten_eigenschaften import laden
                try:
                    cfg = laden('kunden')
                    return (any(f.get('modus') == 'erweitert'
                                for f in cfg.get('felder', [])) or
                            'erweitert' in cfg.get('tab_modus', {}).values())
                except (ValueError, OSError):
                    return False
            a["kunden.ansicht_verfuegbar"] = _kunden_erweiterung_vorhanden
            _bind("kunden.speichern", kun.save_kunde)
            _bind("kunden.loeschen", kun.delete_kunde)
            _bind("kunden.duplizieren", kun.duplizieren)
            if hasattr(kun, "kontakt_neu_ribbon"):
                _bind("kunden.kontakt_neu", kun.kontakt_neu_ribbon)
            if hasattr(kun, "kontakt_speichern"):
                _bind("kunden.kontakt_speichern", kun.kontakt_speichern)
            if hasattr(kun, "kontakt_zuordnung_toggle"):
                _bind("kunden.kontakt_zuordnung", kun.kontakt_zuordnung_toggle)
            _bind("kunden.archivieren", kun.archivieren_umschalten)
            if hasattr(kun, "aktuellem_unternehmen_zuordnen"):
                _bind("kunden.zuordnen", kun.aktuellem_unternehmen_zuordnen)
            if hasattr(kun, "freigabe_umschalten"):
                _bind("kunden.freigabe", kun.freigabe_umschalten)
            a["kunden.ist_geteilt"] = lambda kun=kun: (
                bool(getattr(getattr(kun, "e_unternehmen", None), "currentData", lambda: None)() == "__ALLE__"))
            _bind("kunden.notiz_hinzufuegen", kun.notiz_hinzufuegen)
            _bind("kunden.logo", kun.logo_waehlen)
            _bind("kunden.logo_entfernen", kun.logo_entfernen)
            _bind("kunden.datei_oeffnen", kun._datei_oeffnen)
            _bind("kunden.datei_entfernen", kun._datei_entfernen)
            _bind("kunden.filter_archiv", lambda kun=kun: kun.filter_setzen(archiv="archiv"))
            _bind("kunden.filter_geteilt", lambda kun=kun: kun.filter_setzen(freigabe="geteilt"))
            _bind("kunden.filter_geschaeft", lambda kun=kun: kun.filter_setzen(typ="geschaeft"))
            _bind("kunden.filter_privat", lambda kun=kun: kun.filter_setzen(typ="privat"))
            _bind("kunden.filter_aktiv", lambda kun=kun: kun.filter_setzen(archiv="aktiv"))
            _bind("kunden.filter_reset", kun.filter_zuruecksetzen)
            a["kunden.firma_ausgewaehlt"] = lambda kun=kun: (
                bool(kun._kontakt_firma_nummer()))
            a["kunden.kontakt_zuordnung_aktiv"] = lambda kun=kun: (
                kun.b_kontakt_typ.isChecked())
            _bind("kunden.suchen", kun.suche_fokus)
            _bind("kunden.aktualisieren", kun.refresh)
            _bind("kunden.ustid", kun._ustid_pruefen)
            _bind("kunden.datei", kun._datei_hinzufuegen)
            _bind("kunden.historie", kun._historie)
            _bind("kunden.sepa", kun._mandat_erstellen)
            _bind("kunden.mandat_datei", kun._pick_mandat)
            _bind("kunden.mandat_oeffnen", kun._open_mandat)
            a["kunden.kann_speichern"] = lambda kun=kun: (
                kun.detail_host.isVisible() and bool(kun.e_name.text().strip()))
            a["kunden.kann_loeschen"] = lambda kun=kun: (
                bool(kun.tree.selectedItems()) and bool(kun._original_name))

        # Artikelverwaltung
        art = getattr(self, "artikelverwaltung_tab", None)
        if art:
            _bind("artikel.neu", art.neuer_artikel)
            _bind("artikel.speichern", art.save_artikel)
            _bind("artikel.loeschen", art.delete_artikel)
            _bind("artikel.refresh", art.refresh)
            a["artikel.kann_speichern"] = lambda art=art: (
                art.panel.isVisible() and bool(art.e_name.text().strip()))
            a["artikel.kann_loeschen"] = lambda art=art: (
                bool(art.tree.selectedItems()) and bool(art._original_name))
            # Band-Ergänzungen: Bild-Pflege (wo sonst im Formular) und
            # Sprünge in die Historie-/Inventur-Unterseite.
            #
            # Die Bild-Buttons folgen dem enabled_key 'artikel.bild_da'.
            # Ein Klick ändert genau diesen Zustand, OHNE dass ein
            # Selektionssignal fällt (das sonst zuständig ist) - deshalb
            # nach jedem Aufruf den Band-Zustand neu rechnen. Die Methode
            # wird erst im Moment des Klicks geholt: _ribbon_aktionen
            # entsteht vor _ribbon_zustandsquellen, das die Methoden der
            # Artikelverwaltung später umhängt.
            def _bild_aufruf(name):
                def _run():
                    getattr(art, name)()
                    self._ribbon_buttons_aktualisieren()
                return _run

            _bind("artikel.bild", _bild_aufruf("foto_auswaehlen"))
            _bind("artikel.bild_weg", _bild_aufruf("foto_entfernen"))

            def _artikel_untertab(titel):
                for i in range(art.tabs.count()):
                    if art.tabs.tabText(i) == titel:
                        art.tabs.setCurrentIndex(i)
                        return
                print(f"Artikel-Unterseite '{titel}' nicht gefunden.")

            _bind("artikel.historie",
                  lambda: _artikel_untertab("Historie"))
            _bind("artikel.inventur",
                  lambda: _artikel_untertab("Inventur"))
            a["artikel.bild_da"] = lambda: bool(
                getattr(art, "b_foto_weg", None)
                and art.b_foto_weg.isEnabled())

        # Kasse (POS): bewusst OHNE Band - die Touch-Fläche behält
        # ihre Zahl-/Warenkorb-Buttons in der Seite.

        from ui.kv_ribbon import registriere_kassenverwaltung
        registriere_kassenverwaltung(self, a, _bind)

        # WWS-Band aus dem Hauptfenster ausgelagert.
        from ui.wws_actions import registriere_wws_aktionen
        registriere_wws_aktionen(self, a, _bind)

        # Reports/Bondruck/Dokumente & Vorlagen: bewusst OHNE Band -
        # die Seiten steuern sich über ihre eigenen Buttons.

        # Personal: Mitarbeiterstamm im Modul; Zeit/Plan/Abrechnung/
        # Meldewesen über die neuen Band-Gruppen (4 Gruppen × 2 Bänder).
        per = getattr(self, "personal_tab", None)
        if per:
            _bind("personal.neu", per._ma_neu)
            _bind("personal.speichern", per._save_ma)
            _bind("personal.loeschen", per._del_ma)
            _bind("personal.ma_bearbeiten", per._ma_bearbeiten_ribbon)
            _bind("personal.ma_urlaubskonto", per._ma_urlaubskonto_ribbon)
            a["personal.ma_gewaehlt"] = lambda: (
                bool(per.ma_tree.selectedItems()))
            _bind("personal.refresh", per.refresh)
            _bind("personal.portal", lambda: per.ansicht_wechseln(False))
            _bind("personal.portal_hub", per._portal_hub_anzeigen)
            _bind("personal.portal_dashboard", lambda: per._portal_oeffnen(0))
            _bind("personal.portal_dokumente", lambda: per._portal_oeffnen(1))
            _bind("personal.portal_antraege", lambda: per._portal_oeffnen(2))
            _bind("personal.portal_wuensche", lambda: per._portal_oeffnen(3))
            _bind("personal.portal_kommen", lambda: per._stempel_mit_pause("kommen"))
            _bind("personal.portal_pause", per._portal_pause_toggle)
            _bind("personal.portal_gehen", lambda: per._stempel_mit_pause("gehen"))
            _bind("personal.management", per.management_toggle)
            a["personal.management_verfuegbar"] = per._management_ist_erlaubt
            a["personal.management_aktiv"] = lambda: per._management_modus
            a["personal.portal_zeit_erlaubt"] = lambda: per._darf("akt_personal_zeit")
            a["personal.vollzugriff"] = lambda: per._vollzugriff_personal()
            a["personal.alle_unternehmen_aktiv"] = lambda: per._zeige_alle_unternehmen
            _bind("personal.ma_anzeigen", lambda: per.zeige_unterseite("Mitarbeiter"))
            _bind("personal.urlaub_antrag", per._antrag_stellen)
            _bind("personal.urlaub_neu", per._antrag_neu)
            _bind("personal.urlaub_bearbeiten", per._antrag_details)
            _bind("personal.plan_zurueck", per._plan_prev)
            _bind("personal.plan_heute", per._plan_aktuell)
            _bind("personal.plan_weiter", per._plan_next)
            _bind("personal.plan_wunsch_ok", per.plan_wunsch_genehmigen)
            _bind("personal.plan_wunsch_no", per.plan_wunsch_ablehnen)
            _bind("personal.meldungen_anmeldungen", per._meldungen_anmeldungen)
            _bind("personal.meldungen_import", per._elstam_import)
            _bind("personal.param_export", per._param_override)
            _bind("personal.feiertag_neu", per._feiertag_hinzu)
            _bind("personal.entgeltart_neu", per._entgeltart_hinzu)
            _bind("personal.stundenzettel_portal", per.stundenzettel_portal)
            _bind("personal.stundenzettel_management", per.stundenzettel_management)
            _bind("personal.abteilungen", lambda: per.zeige_unterseite("Abteilungen"))
            _bind("personal.abt_neu", per._abteilung_neu_ribbon)
            _bind("personal.abt_leitung", per._abteilung_leitung_ribbon)
            _bind("personal.abt_loeschen", per._abteilung_loeschen_ribbon)
            _bind("personal.toggle_alle_unternehmen", per._toggle_alle_unternehmen)

            _bind("personal.toggle_aktiv", per._toggle_aktiv)
            _bind("personal.konto_zuweisen", per._konto_zuweisen_ribbon)
            _bind("personal.zeit", per._zeit_dialog)
            _bind("personal.lohn", per._lohn_dialog)
            _bind("personal.zeit_kommen", per._zeit_kommen)
            _bind("personal.zeit_gehen", per._zeit_gehen)
            _bind("personal.zeit_buchung", per._zeit_buchung)
            _bind("personal.zeit_buchung_loeschen", per._zeit_buchung_loeschen)
            _bind("personal.urlaub_genehmigen", per._urlaub_genehmigen)
            _bind("personal.urlaub_ablehnen", per._urlaub_ablehnen)
            _bind("personal.plan_schicht", per._plan_schicht)
            _bind("personal.plan_woche_kopieren",
                  per._plan_woche_kopieren_ribbon)
            _bind("personal.lohn_berechnen", per._lohn_berechnen)
            _bind("personal.lohn_plausi", per._lohn_plausi)
            _bind("personal.lohn_freigeben", per._lohn_freigeben)
            _bind("personal.lohn_abschliessen", per._lohn_abschliessen)
            _bind("personal.lohn_pdf", per._lohn_pdf_ribbon)
            _bind("personal.meldungen_export", per._meldungen_export_ribbon)
            _bind("personal.meldungen_jahr", per._meldungen_jahr_ribbon)
            _bind("personal.lst_bescheinigungen", per._lst_bescheinigungen)
            _bind("personal.ueberweisungsliste", per._ueberweisungsliste)

        return a
