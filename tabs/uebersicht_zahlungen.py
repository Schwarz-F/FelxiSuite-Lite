"""Finanzaktionen der Belegübersicht.

Mixin ohne eigene QWidget-Basisklasse: Methoden verwenden die öffentlich benannten
Komponenten der UebersichtTab; Geschäftsänderungen laufen über BelegBatch.
Keine eigene QApplication, kein Datenbankzustand und keine UI-Initialisierung.
"""
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QInputDialog

from application.beleg_batch_service import BelegBatch, BelegKonflikt
from application import beleg_zahlung_service as zahlung_service
from core.beleg_regeln import ist_eingang


def _refresh_nach_zahlung(view, batch):
    if hasattr(view, '_versuche_zeilen_refresh'):
        view.refresh(zahlung_ids=batch.geaenderte_ids())
    else:
        view.refresh()


def _commit_zahlung(view, batch):
    try:
        batch.commit()
    except BelegKonflikt as exc:
        QMessageBox.warning(view, "Belegbestand geändert", str(exc))
        return False
    return True


class UebersichtZahlungen:

    def _quittung_wenn_workflow(self, rec, betrag, batch=None):
        """Workflow-Regel 'quittung_bei_zahlung': je nach Konfiguration
        des bezahlten Dokuments automatisch eine Quittung erzeugen
        (ohne Doppelung)."""
        if ist_eingang(rec):
            return None
        try:
            from core.workflow import workflow_fuer
            wf_key = rec.get("auftragsart") or rec.get("typ", "")
            aktiv = workflow_fuer(wf_key).get("quittung_bei_zahlung")
        except Exception:
            aktiv = False
        if not aktiv:
            return None
        from core.workflow import quittungs_restbetrag
        records = batch.eintraege() if batch else self.app.belege_records
        # Bereits ausgestellte Teilquittungen decken nur ihren Betrag ab.
        # Wiederholte UI-Aufrufe erzeugen dennoch nie mehr Nachweise als
        # verbuchte Zahlungen; neue Zahlungseingänge erhalten ihren Beleg.
        rest = quittungs_restbetrag(rec, records)
        neu = min(max(0.,round(betrag,2)),rest)
        if neu <= 0:return None
        return self._erzeuge_quittung(rec, neu, batch=batch)

    def _erzeuge_quittung(self, rechnung, betrag, batch=None):
        """Quittung als Unterdokument einer (Teil-)Zahlung."""
        import uuid as _uuid
        from datetime import datetime as _dt
        nummer = self.app._make_belegnr("Quittung")
        if batch is not None:
            from application.beleg_batch_nummern import freie_stapelnummer
            nummer = freie_stapelnummer(batch, nummer)
        q = {"id": _uuid.uuid4().hex,
             "rechnungsnummer": nummer,
             "typ": "Quittung",
             "firma_snapshot": rechnung.get("firma_snapshot", {}),
             "empfaenger": dict(rechnung.get("empfaenger") or {}),
             "items": [{"name": "Zahlung zu Rechnung "
                                + rechnung.get("rechnungsnummer", ""),
                        "beschreibung": "", "menge": 1,
                        "preis": round(betrag, 2), "mwst": 0.0}],
             "footer_notes": "Betrag dankend erhalten.",
             "datum": _dt.now().strftime("%d.%m.%Y"),
             "uhrzeit": _dt.now().strftime("%H:%M:%S"),
             "faellig": None, "gesamtbetrag": round(betrag, 2),
             "bezahlter_betrag": round(betrag, 2),
             "status": "ausgestellt", "mahnstufe": 0, "mahnungen": [],
             "pdf_pfad": None, "zahlung": None,
             "bestellnr": rechnung.get("bestellnr"),
             "quittung_fuer": rechnung.get("rechnungsnummer")}
        if rechnung.get("unternehmen_profil"):
            q["unternehmen_profil"] = rechnung["unternehmen_profil"]
        text = (f"Quittung {q['rechnungsnummer']} über "
                f"{betrag:.2f} EUR erstellt")
        if batch is not None:
            batch.hinzufuegen(q)
            batch.verlauf(rechnung.get("bestellnr"), text, bezug=rechnung)
        else:
            # Kompatibilität für direkte Aufrufe außerhalb eines Zahlungsstapels.
            self.app.belege_records.append(q)
            self.app.bestellung_log(rechnung.get("bestellnr"), text)
        return q

    def _skonto_abzug(self, rec, heute=None):
        """Skonto-Abzug (EUR) laut gespeicherter Skonto-Konfiguration,
        wenn die Zahlung noch im Skonto-Zeitraum erfolgt und das Skonto
        nicht bereits genutzt wurde. Liefert (abzug, info) oder (0, None)."""
        sk = rec.get("skonto") or {}
        try:
            prozent = float(sk.get("prozent") or 0)
            tage = int(sk.get("tage") or 0)
        except (ValueError, TypeError):
            return 0.0, None
        if not 0 < prozent <= 100 or tage <= 0 or rec.get("skonto_genutzt"):
            return 0.0, None
        try:
            d = datetime.strptime(rec.get("datum", ""), "%d.%m.%Y").date()
        except (ValueError, TypeError):
            return 0.0, None
        heute = heute or datetime.now().date()
        frist = d + timedelta(days=tage)
        if frist < heute:                       # Skonto-Fenster abgelaufen
            return 0.0, None
        offen = round(rec.get("gesamtbetrag", 0)
                      - rec.get("bezahlter_betrag", 0), 2)
        if offen <= 0:
            return 0.0, None
        from core.berechnung import nachlass_betrag
        try:abzug = nachlass_betrag(offen,prozent,"%")
        except ValueError:return 0.0,None
        return abzug, (f"{prozent:g} % Skonto bei Zahlung bis "
                       f"{frist.strftime('%d.%m.%Y')}")

    def mark_paid(self):
        recs = self._effektive_rechnungen(self._get_selected_belege())
        if not recs:
            return
        batch = BelegBatch(self.app.belege_records)
        infos = zahlung_service.vollzahlung(
            batch, recs, self._skonto_abzug, self._quittung_wenn_workflow)
        if not _commit_zahlung(self, batch):
            return
        _refresh_nach_zahlung(self, batch)
        if infos:
            QMessageBox.information(
                self, "Skonto angewendet",
                "Die Zahlung erfolgte im Skonto-Zeitraum – der Abzug "
                "wurde berücksichtigt:\n\n" + "\n".join(infos))

    def mark_partial(self):
        recs = self._effektive_rechnungen(self._get_selected_belege())
        if len(recs) != 1:
            return
        rec = recs[0]
        abzug, info = self._skonto_abzug(rec)
        ziel = round(rec["gesamtbetrag"] - abzug, 2) if abzug > 0 else rec["gesamtbetrag"]
        hinweis = f"Bisher bezahlt (von {rec['gesamtbetrag']:.2f} EUR):"
        if abzug > 0:
            hinweis = (f"Bisher bezahlt (von {rec['gesamtbetrag']:.2f} EUR; "
                       f"bei Ausgleich bis {info.split('bis ')[-1] if info else ''} "
                       f"nur {ziel:.2f} EUR dank Skonto):")
        amount, ok = QInputDialog.getDouble(
            self, "Teilzahlung", hinweis,
            rec["bezahlter_betrag"], 0, max(rec["gesamtbetrag"], 0), 2)
        if not ok:
            return
        batch = BelegBatch(self.app.belege_records)
        genutzt = zahlung_service.teilzahlung(
            batch, rec, amount, abzug, info, self._quittung_wenn_workflow)
        if not _commit_zahlung(self, batch):
            return
        _refresh_nach_zahlung(self, batch)
        if genutzt:
            QMessageBox.information(
                self, "Skonto angewendet",
                f"Die offene Rechnung wurde im Skonto-Zeitraum ausgeglichen "
                f"– Abzug von {abzug:.2f} EUR berücksichtigt ({info}).")

    def mark_outstanding(self):
        recs = self._effektive_rechnungen(self._get_selected_belege())
        if not recs:
            return
        batch = BelegBatch(self.app.belege_records)
        zahlung_service.offen_setzen(batch, recs)
        if not _commit_zahlung(self, batch):
            return
        _refresh_nach_zahlung(self, batch)

    def create_mahnung(self):
        recs = self._effektive_rechnungen(self._get_selected_belege())
        if len(recs) == 1:
            self.app.create_mahnung_for(recs[0])

    def eingangsmahnung_erfassen(self):
        recs = self._get_selected_belege(quiet=True)
        if len(recs) != 1 or not ist_eingang(recs[0]):
            return QMessageBox.information(self, "Empfangene Mahnung", "Bitte genau eine Eingangsrechnung auswählen.")
        rec = recs[0]
        if rec.get("status") in ("bezahlt", "storniert", "abgebrochen"):
            return QMessageBox.information(self, "Empfangene Mahnung", "Dieser Beleg ist bereits abgeschlossen.")
        gebuehr, ok = QInputDialog.getDouble(self, "Empfangene Mahnung", "Zusätzlich zu zahlende Mahngebühr (EUR):", 0, 0, 999999, 2)
        if not ok:
            return
        frist, ok = QInputDialog.getText(self, "Empfangene Mahnung", "Neue Zahlungsfrist (TT.MM.JJJJ):", text=rec.get("faellig") or datetime.now().strftime("%d.%m.%Y"))
        if not ok:
            return
        try:
            datetime.strptime(frist, "%d.%m.%Y")
        except ValueError:
            return QMessageBox.warning(self, "Zahlungsfrist", "Bitte ein gültiges Datum eingeben.")
        stufe = max((m.get("stufe", 0) for m in rec.get("mahnungen", [])), default=0) + 1
        batch = BelegBatch(self.app.belege_records)
        bearbeitet = batch.bearbeiten(rec)
        bearbeitet.setdefault("mahnungen", []).append({
            "stufe": stufe, "datum": datetime.now().strftime("%d.%m.%Y"),
            "faellig": frist, "gebuehr": gebuehr, "richtung": "eingang"})
        bearbeitet["mahnstufe"] = stufe
        bearbeitet["gesamtbetrag"] = round(bearbeitet["gesamtbetrag"] + gebuehr, 2)
        bearbeitet["faellig"] = frist
        if not _commit_zahlung(self, batch):
            return
        self.refresh()

    def mahnung_stornieren(self):
        """Storniert die jüngste aktive Mahnung einer Rechnung – die
        Rechnung selbst bleibt bestehen (Mahngebühr wird herausgerechnet)."""
        recs = self._effektive_rechnungen(self._get_selected_belege(True))
        if not recs:
            return QMessageBox.information(
                self, "Mahnung", "Bitte eine Rechnung (oder einen Auftrag "
                                 "mit Rechnung) auswählen.")
        rec = recs[0]
        if ist_eingang(rec):
            return QMessageBox.information(self, "Empfangene Mahnung", "Eine empfangene Mahnung kann vom Gläubiger aufgehoben werden; sie wird hier nicht als ausgehende Mahnung storniert.")
        aktive = [m for m in rec.get("mahnungen", [])
                  if m.get("status") != "storniert"]
        if not aktive:
            return QMessageBox.information(
                self, "Mahnung",
                f"{rec.get('rechnungsnummer', '')} hat keine aktive "
                "Mahnung.")
        juengste = max(m["stufe"] for m in aktive)
        item = self.tree.currentItem()
        stufe = item.data(0, Qt.UserRole + 1) if item else None
        m = next((x for x in aktive if x["stufe"] == stufe), None) \
            if stufe else None
        if m is None or m["stufe"] != juengste:
            m = next(x for x in aktive if x["stufe"] == juengste)
        gebuehr = m.get("gebuehr", 0.0)
        if QMessageBox.question(
                self, "Mahnung stornieren",
                f"{m['stufe']}. Mahnung zu "
                f"{rec.get('rechnungsnummer', '')} stornieren?\n\n"
                "Die Rechnung bleibt bestehen"
                + (f", die Mahngebühr ({gebuehr:.2f} EUR) wird "
                   "entfernt." if gebuehr else "."),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        batch = BelegBatch(self.app.belege_records)
        bearbeitet = batch.bearbeiten(rec)
        stornierte = next(x for x in bearbeitet.get("mahnungen", [])
                          if x["stufe"] == m["stufe"] and x.get("status") != "storniert")
        stornierte["status"] = "storniert"
        # Nur eindeutig alte, automatisch angehängte Gebühren korrigieren.
        from core.mahnungen import getrennte_rechnung
        getrennte_rechnung(bearbeitet)
        rest = [x for x in bearbeitet.get("mahnungen", [])
                if x.get("status") != "storniert"]
        bearbeitet["mahnstufe"] = max((x["stufe"] for x in rest), default=0)
        if bearbeitet["mahnstufe"] == 0:
            bearbeitet["status"] = ("ausstehend"
                                   if bearbeitet.get("bezahlter_betrag", 0) <= 0
                                   else "teilweise")
        batch.verlauf(
            rec.get("bestellnr"),
            f"{m['stufe']}. Mahnung zu "
            f"{rec.get('rechnungsnummer', '')} storniert", bezug=rec)
        if not _commit_zahlung(self, batch):
            return
        self.refresh()
