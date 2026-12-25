"""Isolierte ReportLab-Dokumentsitzung für genau einen Vertragsentwurf."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
import json
import re
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from integrations.reportlab_designer.beleg_context import aktualisiere_auto_felder
from integrations.reportlab_designer.vendor import vertrags_demo
from integrations.reportlab_designer.vendor.document_header import beleginfos_in_dokument
from integrations.reportlab_designer.vendor.output_formats import apply_format
from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec, sortware_context
from services import vertragsklauseln


_BINDING_PROPS = ("text", "title", "subtitle", "caption", "file", "data", "items", "labels", "categories",
                  "company_text", "recipient_text", "details_text", "sender_text")


def _knoten(spec):
    nodes = {}
    def visit(items):
        for node in items or []:
            if node.get("id"):
                nodes[node["id"]] = node.get("props") or {}
            visit(node.get("children"))
    visit(spec.get("story"))
    for group in (spec.get("decorations") or {}).values():
        visit(group)
    return nodes


def _teilkontext(werte):
    """Echte Formularwerte, fehlende Eingaben als Gedankenstrich, keine Demo-Daten."""
    try:
        return vertrags_demo.kontext(werte)
    except ValueError:
        daten = {}
        for key, *_ in vertrags_demo.VERTRAGSFELDER:
            if key == "titel" and key not in werte:
                continue
            value = str(werte.get(key) or "").strip()
            if key in ("beginn", "ende", "faellig"):
                try:
                    value = date.fromisoformat(value).strftime("%d.%m.%Y")
                except ValueError:
                    pass
            elif key == "preis" and value:
                try:
                    preis = Decimal(value.replace(",", "."))
                    if preis.is_finite() and 0 <= preis <= Decimal("999999999.99") and preis.as_tuple().exponent >= -2:
                        value = f"{preis:.2f}".replace(".", ",") + " EUR"
                except InvalidOperation:
                    pass
            daten["vertrag." + key] = value or "—"
        return daten


class VertragsdokumentDesignerMixin:
    def _vertragseditor_vorbereiten(self):
        self._vertragsdokument_spec = None
        self._vertragseditor_prozess = None
        self._vertragseditor_pfad = None
        self._vertragseditor_temp = None
        self._vertragseditor_problem = False
        self._vertragseditor_daten_fokus = False
        self._vertragseditor_timer = QTimer(self)
        self._vertragseditor_timer.setInterval(350)
        self._vertragseditor_timer.timeout.connect(self._vertragseditor_pruefen)
        self.finished.connect(self._vertragseditor_schliessen)

    def _vertrags_entwurfsspec_oder_vorlage(self, vorlage):
        override = self._vertragsdokument_spec
        if not override:
            return vorlage
        raw = deepcopy(override)
        ausgabe = self._vertragsausgabe_wahl() or self._vertragsprofil_start.get("ausgabe") or {}
        marker = [ausgabe.get("format_id"), ausgabe.get("format_revision")] if ausgabe.get("format_spec") else None
        if marker != raw.get("_applied_output"):
            # Bei explizit geänderter Ausgabe äußeren Ausgabetyp neu wählen;
            # der individuell bearbeitete Vertragsinhalt bleibt bestehen.
            quelle = vertrags_demo.vorlage_mit_briefkopf(vorlage)
            raw["page"] = deepcopy(quelle["page"])
            for gruppe in ("all", "first", "later"):
                bisher = raw.setdefault("decorations", {}).get(gruppe, [])
                eigene = [n for n in bisher if n.get("type") not in ("document_header", "din_address")
                          and not str(n.get("id", "")).startswith("output_")]
                kopf = [n for n in quelle.get("decorations", {}).get(gruppe, [])
                        if n.get("type") in ("document_header", "din_address")]
                raw["decorations"][gruppe] = deepcopy(kopf) + eigene
            raw.pop("_applied_output", None)
        return raw

    def _vertragseditor_komponieren(self):
        from services import vertragsakte
        profil = self._vertragsprofil_start
        _, vorlage = vertragsakte.vorlage_fuer(profil, vertragstyp=getattr(self, "_vertragstyp_name", lambda: "Dienstleistungsvertrag")())
        raw = self._vertrags_entwurfsspec_oder_vorlage(vorlage["spec"])
        raw = beleginfos_in_dokument(vertrags_demo.vorlage_mit_briefkopf(raw))
        ausgabe = dict(self._vertragsausgabe_wahl() or profil.get("ausgabe") or {})
        if ausgabe.get("format_spec") and raw.get("_applied_output") != [
                ausgabe.get("format_id"), ausgabe.get("format_revision")]:
            raw = apply_format(raw, ausgabe)
        ausgabe.pop("format_spec", None)
        werte = self._vertragswerte()
        kunde = self._vertrags_empfaenger_snapshot or {"name": werte.get("auftraggeber") or ""}
        context = sortware_context(profil, kunde, {"ausgabe": ausgabe}, [])
        context["custom"] = dict(_teilkontext(werte))
        context["custom"]["vertrag.briefempfaenger"] = "\n".join(vertrags_demo.empfaengerzeilen(kunde, werte.get("auftraggeber")))
        # Nur die vom Klausel-Editor unterstützten Felder bleiben bindbar.
        raw = vertragsklauseln.einsetzen(raw, self._vertragsklauseln_daten())
        angaben = self._vertragsangaben_daten()
        raw = vertrags_demo.angaben_spec(raw, angaben, vertragstyp=self._vertragstyp_name())
        context["custom"].update(vertrags_demo.angaben_kontext(angaben))
        return raw, bind_spec(raw, context)

    def _vertragsdokument_bearbeiten(self):
        from services import vertragsakte
        if not self._vertragsanlage_erlaubt():
            QMessageBox.warning(self, "Dokumenteditor", "Die Berechtigung zur Vertragsbearbeitung fehlt.")
            return
        if not self._vertragsprofil_start or self._vertragsprofil_start != self._vertragsprofil():
            QMessageBox.warning(self, "Dokumenteditor",
                "Das Unternehmensprofil hat gewechselt oder ist nicht verfügbar. Öffne den Auftrag bitte erneut.")
            return

        if self._vertragseditor_prozess is not None and self._vertragseditor_prozess.poll() is None:
            QMessageBox.information(self, "Dokumenteditor", "Der Dokumenteditor für diesen Entwurf ist bereits geöffnet.")
            return
        try:
            from integrations.reportlab_designer.document_session import neu
            from integrations.reportlab_designer.vendor.document_session import host_configure
            from integrations.reportlab_designer.launcher import dokument_starten
            if not self._vertragseditor_pruefen(vorschau=False) and self._vertragseditor_pfad:
                # Nach beendetem Designer dieselbe noch nicht übernommene Revision öffnen.
                self._vertragseditor_prozess = dokument_starten(self._vertragseditor_pfad)
                if self._vertragseditor_prozess is not None:
                    from ui.embedded_designer import install_designer
                    install_designer(self, self._vertragseditor_pfad, contract=True)
                self._vertragseditor_timer.start()
                return
            self._vertragseditor_schliessen()
            self._vertragseditor_ungebunden, self._vertragseditor_gebunden = self._vertragseditor_komponieren()
            self._vertragseditor_bindestand = vertragsakte.vertrag_editor_bindestand(
                self._vertragswerte(), self._vertrags_empfaenger_snapshot)
            basis = self._vertragseditor_ungebunden.get("_vertrag_editor_bindestand")
            if basis and basis != self._vertragseditor_bindestand:
                QMessageBox.information(self, "Geänderte Vertragsdaten",
                    "Passe im Dokumenteditor auch die individuell bearbeiteten Vertragsdaten an. "
                    "Der Entwurf kann erst danach wieder mit diesem Layout gespeichert werden.")
            self._vertragseditor_temp = TemporaryDirectory(prefix="felxi-vertragseditor-", ignore_cleanup_errors=True)
            self._vertragseditor_pfad = neu(self._vertragseditor_temp.name, self._vertragseditor_gebunden,
                name=getattr(self, "_vertragstyp_name", lambda: "Dienstleistungsvertrag")() + " " + self._vertragswerte().get("nummer", ""))
            host_configure(self._vertragseditor_pfad, self._vertragswerte().get("nummer", ""),
                           self._vertragseditor_tabs(), embedded=True, contract_clauses=True,
                           contract_fields=self._vertragseditor_feldinfo(),
                           contract_bindings=self._vertragseditor_bindings(self._vertragseditor_ungebunden))
            self._vertragseditor_formstand = self._vertragseditor_datenstand()
            self._vertragseditor_klauselstand = vertragsklauseln.entnehmen(self._vertragseditor_gebunden)
            self._vertragseditor_revision = 1
            self._vertragseditor_prozess = dokument_starten(self._vertragseditor_pfad)
            if self._vertragseditor_prozess is not None:
                from ui.embedded_designer import install_designer
                install_designer(self, self._vertragseditor_pfad, contract=True)
            self._vertragseditor_timer.start()
        except (ImportError, OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            self._vertragseditor_schliessen()
            QMessageBox.warning(self, "Dokumenteditor", "Der Dokumenteditor konnte nicht geöffnet werden.\n" + str(exc))

    def _vertragseditor_tabs(self):
        return [self.form_tabs.tabText(i) for i in range(self.form_tabs.count())
                if self.form_tabs.isTabVisible(i)]

    def _vertragseditor_feldinfo(self):
        werte = self._vertragswerte()
        gesperrt = {"auftragnehmer", "bearbeiter"}
        if self.vertragsfelder["nummer"].isReadOnly():
            gesperrt.add("nummer")
        empfaenger = self._vertrags_empfaenger_snapshot or {}
        anschrift = ", ".join(str(item) for item in (empfaenger.get("adresse_zeilen") or []) if item)
        angaben = self._vertragsangaben_daten()
        return [{"key": key, "label": label, "value": werte[key], "editable": key not in gesperrt,
                 "type": ("date" if key in {"beginn", "ende", "faellig"} else
                          "multiline" if key == "leistung" else "money" if key == "preis" else "text")}
                for key, label, *_ in vertrags_demo.VERTRAGSFELDER if key in werte] + [
            {"key": "empfaenger", "label": "Empfänger", "value": anschrift or werte["auftraggeber"]},
            {"key": "firma", "label": "Ausstellendes Unternehmen",
             "value": (self._vertragsprofil_start or {}).get("name") or werte["auftragnehmer"]},
        ] + [{"key": key, "label": label, "value": angaben.get(key, ""),
              "editable": True, "type": "multiline", "section": "Vertragsangaben"}
             for key, label, _ in vertrags_demo.angaben_felder()]

    def _vertragseditor_bindings(self, spec):
        bekannte = self._vertragswerte().keys() | {key for key, _, _ in vertrags_demo.angaben_felder()}
        def schluessel(token):
            if token.startswith("custom.vertrag."):
                key = token.removeprefix("custom.vertrag.")
                return key if key in bekannte else "empfaenger" if key == "briefempfaenger" else None
            if token.startswith(("kunde.", "empfaenger.")):
                return "auftraggeber" if token.split(".", 1)[1] == "name" else "empfaenger"
            if token.startswith("firma."):
                return "firma"
            return {"beleg.nummer": "nummer", "beleg.bearbeiter": "bearbeiter",
                    "beleg.faellig": "faellig"}.get(token)

        result = {}
        for ident, props in _knoten(spec).items():
            # Browser receives accepted action keys, not a second editable form.
            if vertragsklauseln.ist_klauselknoten(ident):
                continue
            slots = {}
            def erfassen(slot, text):
                if isinstance(text, str):
                    keys = list(dict.fromkeys(key for token in re.findall(
                        r"\{\{\s*([\w.]+)\s*\}\}", text) if (key := schluessel(token))))
                    if keys:
                        slots[slot] = keys
            for key, val in props.items():
                if key == "data" and isinstance(val, list):
                    for row, values in enumerate(val):
                        if isinstance(values, list):
                            for col, value in enumerate(values):
                                erfassen(f"data:{row}:{col}", value)
                elif key in ("text", "title", "company_text", "recipient_text", "details_text", "sender_text"):
                    erfassen(key, val)
            if slots and len(result) < 150:
                result[ident] = slots
        return result

    def _vertragseditor_feld_oeffnen(self, key):
        from ui.embedded_designer import open_data_dialog

        info = next((f for f in self._vertragseditor_feldinfo() if f["key"] == key), None)
        if info is None:
            return
        self._vertragseditor_daten_fokus = True
        self.form_tabs.setCurrentWidget(self._vertrags_tab)
        if key in {"auftraggeber", "empfaenger"}:
            if getattr(self, "_embedded_contract_designer", False):
                dialog = open_data_dialog(self, "Allgemein")
                QTimer.singleShot(0, dialog, lambda: self._vertragskunde_waehlen(parent=dialog))
            else:
                self.show(); self.raise_(); self.activateWindow()
                self._vertragskunde_waehlen()
        elif info.get("editable"):
            abschnitt = info.get("section", "Allgemein")
            if abschnitt == "Vertragsangaben":
                feld = self._vertragsangaben_editor.feld_zeigen(key)
                i = next((i for i in range(self.form_tabs.count()) if self.form_tabs.tabText(i) == abschnitt), -1)
                if i >= 0:
                    self.form_tabs.setCurrentIndex(i)
            else:
                feld = self.vertragsfelder[key]
            kalender = getattr(feld, "_dialog", None) if info.get("type") == "date" else None
            if getattr(self, "_embedded_contract_designer", False):
                dialog = open_data_dialog(self, abschnitt, focus_widget=feld)
                if callable(kalender):
                    QTimer.singleShot(0, dialog, kalender)
            else:
                self.show(); self.raise_(); self.activateWindow()
                feld.setFocus()
                if callable(kalender):
                    kalender()
        else:
            QMessageBox.information(self, info["label"],
                "Dieser Wert stammt automatisch aus den Dokumentdaten und ist hier schreibgeschützt.\n\n"
                + (info["value"] or "Kein Wert vorhanden."))

    def _vertragseditor_datenstand(self):
        from services import vertragsakte
        return (vertragsakte.vertrag_editor_bindestand(self._vertragswerte(), self._vertrags_empfaenger_snapshot,
                                                      angaben=self._vertragsangaben_daten()),
                deepcopy(self._vertragsausgabe_wahl()), self._vertragsklauseln_daten())

    def _vertragseditor_darf_host_aktion(self):
        return (self._vertragsmodus and not self._reisevertragsmodus and self._vertragsanlage_erlaubt()
                and self._vertragsprofil_start == self._vertragsprofil())

    def _vertragseditor_pruefen(self, *, vorschau=True):
        from ui.designer_host_security import designer_access_allowed
        if not designer_access_allowed(self):
            return False
        okay = self._vertragseditor_revision_uebernehmen(vorschau=vorschau)
        if not vorschau or not self._vertragseditor_pfad:
            return okay
        from integrations.reportlab_designer.vendor.document_session import host_consume

        try:
            aktion = host_consume(self._vertragseditor_pfad)
            if aktion == "cancel":
                if getattr(self, "_embedded_contract_designer", False):
                    # Wie bei anderen Dokumenten gilt die Entwurfsabfrage.
                    self.reject()
                    return True
                # Fallback ohne eingebettetes Fenster: Formular bleibt offen.
                self._vertragseditor_schliessen()
                self.show()
                self.raise_()
                self.activateWindow()
                return True
            if not self._vertragseditor_darf_host_aktion():
                if aktion:
                    self._vertragseditor_schliessen()
                    QMessageBox.warning(self, "Dokumenteditor", "Der Vertragsentwurf oder das Unternehmen hat gewechselt.")
                return okay
            if aktion and aktion.startswith("contract-field:"):
                self._vertragseditor_feld_oeffnen(aktion.split(":", 1)[1])
            elif aktion and aktion.startswith("tab:"):
                self.form_tabs.setCurrentWidget(self._vertrags_tab)
                self._vertragseditor_daten_fokus = True
                if getattr(self, "_embedded_contract_designer", False):
                    from ui.embedded_designer import open_data_dialog
                    open_data_dialog(self, aktion[4:])
                else:
                    self.show()
                    self.raise_()
                    self.activateWindow()
            elif aktion == "output-formats":
                self._vertragseditor_ausgabe_oeffnen()
            elif aktion == "sync":
                self._vertragseditor_daten_fokus = True
            daten = getattr(self, "_designer_data_dialog", None)
            if okay and self._vertragseditor_daten_fokus and (daten is None or not daten.isVisible()):
                self._vertragseditor_daten_abgleichen()
            if aktion == "create":
                if okay:
                    self._speichern_geschuetzt()
                else:
                    QMessageBox.warning(self, "Vertragsentwurf",
                                        "Bitte korrigiere und speichere zuerst die offene Dokumenteditor-Fassung.")
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, "Dokumenteditor", str(exc))
            return False
        return okay

    def _vertragseditor_daten_abgleichen(self):
        from integrations.reportlab_designer.document_session import laden
        from integrations.reportlab_designer.vendor.document_session import host_configure, host_update
        from services.designer_merge import merge_document_layout

        formstand = self._vertragseditor_datenstand()
        if formstand == self._vertragseditor_formstand:
            return
        stand = laden(self._vertragseditor_pfad)
        if stand["revision"] != self._vertragseditor_revision:
            return  # Revision aus dem Designer zuerst übernehmen, nicht überholen.
        roh, gebunden = self._vertragseditor_komponieren()
        merged = merge_document_layout(stand["spec"], self._vertragseditor_gebunden, gebunden)
        # Der Klartext des Klauselobjekts ist maßgebend. Auch reine
        # Datenänderungen müssen alle Platzhalter in seinen Absätzen binden.
        merged = vertragsklauseln.einsetzen(merged, formstand[2])
        gebundene_klauseln = {node["id"]: node for node in gebunden["story"]
                              if vertragsklauseln.ist_klauselknoten(node["id"])}
        merged["story"] = [deepcopy(gebundene_klauseln[node["id"]])
                           if node["id"] in gebundene_klauseln else node
                           for node in merged["story"]]
        if formstand[1] != self._vertragseditor_formstand[1]:
            merged["page"] = deepcopy(gebunden["page"])
        merged = vertragsklauseln.nummerieren(merged)
        if merged != stand["spec"]:
            host_update(self._vertragseditor_pfad, merged, stand["revision"])
            self._vertragseditor_revision = stand["revision"] + 1
        self._vertragseditor_klauselstand = vertragsklauseln.entnehmen(merged)
        # Dieselbe Dokumentnummer in Titelleiste, Menü und Vorschau.
        nummer = self.vertragsfelder["nummer"].text()
        host_configure(self._vertragseditor_pfad, nummer, self._vertragseditor_tabs(), embedded=True,
                       contract_clauses=True, contract_fields=self._vertragseditor_feldinfo(),
                       contract_bindings=self._vertragseditor_bindings(roh))
        if getattr(self, "_embedded_contract_designer", False):
            self.setWindowTitle("Dokumenteditor · " + nummer)
        self._vertragseditor_ungebunden = roh
        self._vertragseditor_gebunden = gebunden
        self._vertragseditor_bindestand = formstand[0]
        self._vertragseditor_formstand = formstand
        from ui.embedded_designer import refresh_designer
        refresh_designer(self)

    def _vertragseditor_ausgabe_oeffnen(self):
        darf = getattr(self.app, "_aktion_erlaubt", None)
        if not callable(darf) or not darf("dokumente.ausgabetypen"):
            QMessageBox.warning(self, "Berechtigung fehlt", "Für das Bearbeiten von Ausgabetypen fehlt die Berechtigung.")
            return
        from ui.ausgabetypen_dialog import AusgabetypenDialog, refresh_output_choices
        dialog = AusgabetypenDialog(self.app, parent=self)
        dialog.exec()
        refresh_output_choices(self, combo=self._vertragsausgabe, standardtext=self._vertragsausgabe.itemText(0))

    def _vertragseditor_revision_uebernehmen(self, *, vorschau):
        if not self._vertragseditor_pfad:
            return True
        from integrations.reportlab_designer.document_session import laden

        try:
            stand = laden(self._vertragseditor_pfad)
            prozess = self._vertragseditor_prozess
            if prozess is not None and prozess.poll() is not None:
                self._vertragseditor_prozess = None
                self._vertragseditor_timer.stop()
                if prozess.returncode:
                    QMessageBox.warning(self, "Dokumenteditor",
                                        "Der ReportLab-Dokumenteditor wurde unerwartet beendet.")
            if stand["revision"] <= self._vertragseditor_revision:
                return not self._vertragseditor_problem
            self._vertragseditor_revision = stand["revision"]
            roh = self._vertragseditor_ungebunden
            vorher, nachher = _knoten(self._vertragseditor_gebunden), _knoten(stand["spec"])
            stellen = {tuple(p) for p in roh.get("_vertrag_editor_gebundene_stellen", [])}
            if roh.get("_vertrag_editor_bindestand") not in (None, self._vertragseditor_bindestand):
                if any(vorher.get(i, {}).get(k) == nachher.get(i, {}).get(k) for i, k in stellen):
                    self._vertragseditor_problem = True
                    QMessageBox.warning(self, "Dokumenteditor",
                        "Mindestens ein individuell bearbeitetes Datenfeld enthält noch den alten Stand. "
                        "Passe die betroffenen Felder an und speichere erneut im Dokumenteditor.")
                    return False
            for ident, props in _knoten(roh).items():
                if vertragsklauseln.ist_klauselknoten(ident):
                    continue
                for key in _BINDING_PROPS:
                    if "{{" in json.dumps(props.get(key), ensure_ascii=False) and key in nachher.get(ident, {}):
                        if vorher.get(ident, {}).get(key) != nachher[ident][key]:
                            stellen.add((ident, key))
            spec = aktualisiere_auto_felder(stand["spec"], self._vertragseditor_gebunden, roh)
            stellen = {(i, k) for i, k in stellen if k in nachher.get(i, {})}
            if stellen:
                spec["_vertrag_editor_bindestand"] = self._vertragseditor_bindestand
                spec["_vertrag_editor_gebundene_stellen"] = [list(p) for p in sorted(stellen)]
            else:
                spec.pop("_vertrag_editor_bindestand", None)
                spec.pop("_vertrag_editor_gebundene_stellen", None)
            if "_applied_output" in roh:
                spec["_applied_output"] = deepcopy(roh["_applied_output"])
            else:
                spec.pop("_applied_output", None)
            # Der Designer speichert echte Klausel-Objekte samt Position.
            # Gebundene Absätze sind nur Vorschau, Rohtexte bleiben editierbar.
            neu_klauseln = vertragsklauseln.entnehmen(stand["spec"])
            if neu_klauseln != self._vertragseditor_klauselstand:
                self._vertragsklauseln_editor.laden(neu_klauseln)
                # Render neue/umgestellte Klauseln nach dem Speichern
                # aus den echten Vertragsdaten, auch wenn sie in der
                # Ansicht zunächst nur Platzhalter zeigte.
                self._vertragseditor_daten_fokus = True
                self._vertragseditor_klauselstand = neu_klauseln
            ausgelassen = set(roh.get("_vertrag_angaben_ausgelassen") or [])
            for ident, props in _knoten(roh).items():
                if props.get("vertragAngabe") and ident not in nachher:
                    ausgelassen.add(props["vertragAngabe"])
            if ausgelassen:
                spec["_vertrag_angaben_ausgelassen"] = sorted(ausgelassen)
            spec = vertrags_demo.ausgeblendete_angaben_behalten(
                spec, self._vertragsdokument_spec, self._vertragsangaben_daten(),
                vertragstyp=self._vertragstyp_name())
            self._vertragsdokument_spec = vertragsklauseln.entfernen(spec)
            self._vertragseditor_problem = False
            self._contract_dirty = True
            if self._vertragsmodus and not self._reisevertragsmodus:
                self._dirty = True
                if vorschau:
                    self._vertrags_preview()
            return True
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            if not self._vertragseditor_problem:
                QMessageBox.warning(self, "Dokumenteditor", str(exc))
            self._vertragseditor_problem = True
            return False

    def _vertragseditor_schliessen(self, *_):
        self._vertragseditor_timer.stop()
        start_timer = getattr(self, "_embedded_designer_timer", None)
        if start_timer is not None and getattr(self, "_embedded_contract_designer", False):
            start_timer.stop()
        prozess = self._vertragseditor_prozess
        if prozess is not None and prozess.poll() is None:
            try:
                prozess.terminate()
            except OSError:
                pass
        self._vertragseditor_prozess = self._vertragseditor_pfad = None
        self._vertragseditor_problem = False
        self._vertragseditor_daten_fokus = False
        if self._vertragseditor_temp is not None:
            self._vertragseditor_temp.cleanup()
            self._vertragseditor_temp = None

