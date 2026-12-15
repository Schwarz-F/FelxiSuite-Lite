"""Word-Editor-Aktionen und Rueckuebernahme fuer den Dokumenteditor.

Alle benutzerdefinierten DOCX-Einstellungen, Sperren und Inhaltsfelder
bleiben erhalten. Die Live-Konvertierung wird im separaten Worker verwaltet.
"""
import os
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

def _datei_oeffnen(pfad):
    """Datei plattformübergreifend im Standardprogramm öffnen
    (Windows: os.startfile; macOS: open; Linux: xdg-open)."""
    import subprocess
    import sys
    if sys.platform == "win32":
        os.startfile(pfad)
    elif sys.platform == "darwin":
        subprocess.run(["open", pfad])
    else:
        subprocess.run(["xdg-open", pfad])

class DokumentWordMixin:
    def _in_word_oeffnen(self):
        """Aktuellen Editorstand als .docx exportieren und öffnen
        (Einbahnstraße: in Word wird final gestaltet — Text, Bilder,
        Reihenfolge. Nach dem Word-Speichern werden die Inhalte
        automatisch zurückgelesen und die Felder bleiben GESPERRT,
        damit nichts mehr gegen die Word-Version geändert wird.)"""
        from core.doktypen import word_verbot_grund
        grund = word_verbot_grund(self.typ)
        if grund:
            return QMessageBox.information(self, "Word-Bearbeitung", grund)
        try:
            from services.word_export import word_oeffnen
            self._word_pfad = word_oeffnen(
                self.app, self._pseudo_record(),
                bei_aenderung=self._word_uebernehmen)
        except Exception as exc:
            QMessageBox.warning(
                self, "Word-Export",
                f"Die Word-Datei konnte nicht erstellt werden:\n{exc}")

    def _startfile_safe(self):
        """Word-Datei erneut öffnen (aus dem Dialog, nach dem Schließen
        des QMessage-Boxes-Stacks)."""
        pfad = getattr(self, "_word_pfad", None)
        if pfad and os.path.exists(pfad):
            try:
                _datei_oeffnen(pfad)
            except Exception:
                pass

    # ------------------------------------------------- Einbahnstraße ----
    _WORD_GESPERRT = []     # Widgets, die nach Word-Öffnen gesperrt werden

    # Graue Optik für gesperrte Felder (deutlich sichtbar, auch ohne
    # System-Thema, das Disabled-Zustände kaum unterscheidet).
    _WORD_SPERR_QSS = (
        "QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, "
        "QComboBox:disabled, QSpinBox:disabled, QCheckBox:disabled "
        "{ color: #6a6a6a; background: #2a2a2a; }"
        "QTableWidget:disabled { color: #6a6a6a; background: #262626; "
        "alternate-background-color: #2b2b2b; }"
        "QGroupBox:disabled { color: #6a6a6a; }")

    def _word_sperren(self):
        """Einbahnstraße: Nach dem Öffnen in Word darf in der Software
        nichts mehr am Dokument geändert werden (Gestaltung läuft in
        Word). Alle Eingabefelder werden gesperrt; das Speichern bleibt
        möglich, um die übernommenen Word-Änderungen zu sichern."""
        if not self._WORD_GESPERRT:
            self._WORD_GESPERRT = [
                self.name_combo, self.e_kundennr, self.t_adresse,
                self.e_email, self.e_telefon, self.e_nummer,
                self.e_zahlungsziel, self.e_freitext, self.t_bemerkung,
                self.e_summe, self.table,
                self.e_rabatt_wert, self.e_skonto_prozent,
                self.e_skonto_tage, self.rechnungsangaben,
            ]
            self._WORD_GESPERRT += [w for w in self.method_checks.values()]
            for extra in (self.cb_skonto, self.cb_rabatt,
                          self.rabatt_einheit,
                          getattr(self, "abo_intervall", None),
                          getattr(self, "e_abo_ende", None),
                          getattr(self, "e_abo_tag", None)):
                if extra is not None:
                    self._WORD_GESPERRT.append(extra)
        for w in self._WORD_GESPERRT:
            try:
                w.setEnabled(False)
            except RuntimeError:
                pass
        # Word-Button bleibt aktiv: Erneut in Word öffnen (z. B. wenn
        # das Fenster geschlossen wurde oder für weitere Änderungen).
        if getattr(self, "b_word", None) is not None:
            self.b_word.setText("Erneut in Word öffnen")
            self.b_word.setEnabled(True)
            self.b_word.setToolTip(
                "Die Word-Datei erneut öffnen — die Überwachung läuft "
                "weiter, Änderungen werden wieder übernommen.")
        # Sperre sichtbar machen: Gruppe mit Hinweistitel + graue Optik
        # (idempotent — der Suffix wird aus typ/bestellnr abgeleitet,
        # nie vom aktuellen Titel gelesen, also kein Stapeln möglich)
        if getattr(self, "gb_k", None) is not None:
            basis = self.typ \
                + (f" (Auftrag {self.bestellnr})" if self.bestellnr else "")
            self.gb_k.setTitle(basis + "  —  Gestaltung läuft in Word")
        if self._WORD_SPERR_QSS not in self.styleSheet():
            self.setStyleSheet(self.styleSheet()
                               + self._WORD_SPERR_QSS)

    def _word_freigeben(self):
        """Sperre nach erfolgreicher Word-Übernahme aufheben: Das Layout
        kommt jetzt aus der gespeicherten Word-Version des Belegs — die
        Editor-Felder (Positionen, Bemerkung, Empfänger, …) füllen
        diese Vorlage und bleiben deshalb bedienbar, ohne die Word-
        Gestaltung zu zerstören."""
        for w in getattr(self, "_WORD_GESPERRT", []) or []:
            try:
                w.setEnabled(True)
            except RuntimeError:
                pass
        if getattr(self, "gb_k", None) is not None:
            basis = self.typ \
                + (f" (Auftrag {self.bestellnr})" if self.bestellnr else "")
            self.gb_k.setTitle(basis + "  —  Layout aus Word-Version")
        if getattr(self, "b_word", None) is not None:
            self.b_word.setText("Erneut in Word öffnen")
            self.b_word.setEnabled(True)

    def _word_uebernehmen(self, inhalt, fehler=None):
        """Aus Word zurückgelesene Inhalte in die Editor-Felder schreiben
        (mehrzeiliger Text, Bemerkung, Datum, Zahlungsziel, Positionen,
        Empfänger, Titel, Bilder) und die Vorschau aktualisieren.

        Die Übernahme erfolgt IMMER (sonst scheint Word 'nichts zu
        übernehmen'). fehler = Meta-Abweichungen (Nummer/Titel/Empfänger
        geändert): Der Hinweis-Dialog erscheint NACH der Übernahme und
        bietet 'Erneut öffnen' (zur Korrektur in Word) und
        'Automatisch korrigieren' (Original-Meta wiederherstellen) an."""
        if fehler:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Word-Prüfung")
            box.setText("Das Word-Dokument weicht von den Belegdaten ab:")
            box.setInformativeText("\n".join("• " + f for f in fehler))
            b_oeffnen = box.addButton("Erneut öffnen",
                                      QMessageBox.ActionRole)
            b_auto = box.addButton("Automatisch korrigieren",
                                   QMessageBox.ActionRole)
            box.addButton("OK", QMessageBox.AcceptRole)
            box.exec()
            gedrueckt = box.clickedButton()
            if gedrueckt is b_auto:
                # Original-Meta wiederherstellen (Nummer/Titel/Label
                # bleiben wie in der Software angelegt)
                inhalt["meta"]["nummer"] = self.e_nummer.text().strip()
                inhalt["meta"]["nummer_label"] = None
                inhalt["titel"] = None
                zeilen = inhalt.get("empfaenger_zeilen") or []
                if zeilen:
                    zeilen[0] = (self._empfaenger().get("name")
                                 or zeilen[0])
            elif gedrueckt is b_oeffnen:
                # Nach Schließen des Dialogs die Datei erneut öffnen
                QTimer.singleShot(0, lambda: self._startfile_safe())
        # Eigene Word-Vorlage (docx_vorlage): Das Dokument folgt dem
        # Layout des Nutzers — ohne bekannte Strukturmarken liefert der
        # Parser oft LEERE Ergebnisse. Dann Felder nicht leeren (sonst
        # 'übernimmt Word nichts').
        import os as _os
        from core.doktypen import docx_vorlage_pfad
        hat_docx_vorlage = bool(docx_vorlage_pfad(self.typ))
        if hat_docx_vorlage:
            hat_frei = bool("\n".join(inhalt.get("freitext") or []).strip())
            hat_items = bool(inhalt.get("items"))
            hat_empf = bool([z for z in
                             (inhalt.get("empfaenger_zeilen") or [])
                             if z.strip()])
            hat_bem = bool((inhalt.get("bemerkung") or "").strip())
            if not (hat_frei or hat_items or hat_empf or hat_bem):
                sb0 = getattr(self.app, "statusBar", lambda: None)()
                if sb0 is not None:
                    sb0.showMessage(
                        "Word gespeichert — eigene Vorlage: Layout wird "
                        "in der Datei belassen (keine Inhalts-Übernahme).",
                        6000)
                self._word_sperren()
                self._dirty = True
                self._render()
                return
        try:
            self._in_freitext_sync = True
            ft = "\n\n".join(inhalt.get("freitext") or []).strip()
            self.e_freitext.setPlainText(ft)
        finally:
            self._in_freitext_sync = False
        # Freitext-Item neu aufbauen (ohne Sync-Schleife)
        self._freitext_sync()
        ft_item = next((i for i in self.items
                        if i.get("text") == "Freitext"), None)
        alt_echte = [dict(i) for i in self.items
                     if i.get("text") != "Freitext"
                     and not str(i.get("name", "")).startswith("Rabatt")]
        rabatt = [dict(i) for i in self.items
                  if str(i.get("name", "")).startswith("Rabatt")]
        echte = []
        for i, it in enumerate(inhalt.get("items") or []):
            if "preis" not in it and i < len(alt_echte):
                basis = alt_echte[i]
                it = dict(basis, name=it.get("name") or basis.get("name", ""),
                          beschreibung=it.get("beschreibung", ""),
                          menge=it.get("menge", basis.get("menge", 1)))
            echte.append(it)
        self.items = ([ft_item] if ft_item else []) + echte + rabatt
        # Bemerkung OHNE den globalen Footer (der steht im Dokument
        # nach der Marke SWFooterGlobalStart und wird beim Speichern
        # automatisch wieder angehängt — sonst verdoppelt er sich).
        # Bei älteren Exporten ohne Marke enthält der geparste Block
        # den globalen Footer noch — auch dann herausfiltern (Altlast).
        from services.word_import import _ohne_global_zeilen
        bemerkung = (inhalt.get("bemerkung") or "").strip()
        bemerkung = _ohne_global_zeilen(
            bemerkung, (inhalt.get("global_footer") or "").strip()
            or self.app.get_footer_text())
        self.t_bemerkung.setPlainText(bemerkung)
        zeilen = [z.strip() for z in (inhalt.get("empfaenger_zeilen") or [])
                  if z.strip() and not z.strip().lower().startswith(
                      "kundennr:")]
        if zeilen:
            self.name_combo.setItemText(self.name_combo.currentIndex(),
                                        zeilen[0]) \
                if self.name_combo.currentIndex() >= 0 else \
                self.name_combo.addItem(zeilen[0])
            self.name_combo.setEditText(zeilen[0])
            self.t_adresse.setPlainText("\n".join(zeilen[1:]))
        meta = inhalt.get("meta") or {}
        if meta.get("datum"):
            self._word_datum = meta["datum"]
        if meta.get("faellig"):
            try:
                from datetime import datetime as _dt
                _dt.strptime(meta["faellig"], "%d.%m.%Y")
                ziel = (_dt.strptime(meta["faellig"], "%d.%m.%Y")
                        - _dt.now()).days
                self.e_zahlungsziel.setText(str(max(int(ziel), 0)))
            except ValueError:
                pass
        # Geänderter Titel/Bilder aus Word für den Record merken
        self._word_titel = (inhalt.get("titel") or "").strip() or None
        self._word_bilder = inhalt.get("bilder") or []
        # Geänderte globale Danke-/Footer-Zeile aus Word übernehmen:
        # Vergleich gegen den beim Öffnen GEDRUCKTEN Text (mit evtl.
        # aktivem Override) — identisch → unverändert, abweichend →
        # Override setzen (idempotent bei wiederholten Save-Ereignissen).
        g_erw = (inhalt.get("global_footer_erwartet") or "").strip()
        g_neu = (inhalt.get("global_footer") or "").strip()
        if g_neu and g_neu != g_erw:
            self._word_footer_override = g_neu
        # Einbahnstraße: Software-Eingaben sperren — gestaltet wird in Word
        self._word_sperren()
        self._render()
        self._dirty = True
        # Layout-Version des Belegs aktualisieren (die Word-Datei wird
        # vom word_export-Callback gespeichert) und Felder wieder
        # freigeben — sie füllen jetzt die Word-Version.
        try:
            from services.word_import import word_version_pfad
            vp = word_version_pfad({"typ": self.typ,
                                    "rechnungsnummer":
                                    self.e_nummer.text().strip()})
            if os.path.isfile(vp):
                self._word_layout_pfad = vp
                self._word_freigeben()
        except Exception:
            pass
        sb = getattr(self.app, "statusBar", lambda: None)()
        if sb is not None:
            sb.showMessage("Word-Änderungen übernommen — Layout bleibt "
                           "aus der Word-Version, Felder sind weiter "
                           "bedienbar.", 8000)

