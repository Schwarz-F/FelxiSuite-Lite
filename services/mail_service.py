"""E-Mail-Dienste inkl. Bestellung-komplett (mehrere Anhänge)."""
import os
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from core.mailer import open_outlook_mail, email_preset_for_record
from services.aerion_mail import route_draft, beleg_firma


class MailService:
    def __init__(self, app):
        self.app = app

    def email_for_record(self, rec, attachment=None, mahn_stufe=None, *, ausloeser="manuell"):
        app = self.app
        from core import reisevertrag
        if mahn_stufe:
            return self._mahnentwurf(rec, mahn_stufe, attachment, ausloeser)
        if reisevertrag.aktiv(rec):
            try:
                if app is not None:
                    from services.aerion_mail import require_reiseantwortkonto
                    require_reiseantwortkonto(app,rec)
                angebot = reisevertrag.bereitstellen(rec)
                from services.tmp_datei import beleg_temp_datei
                pdf = beleg_temp_datei('Reiseangebot', f"{angebot['nummer']}_{angebot['code'][:8]}", '.pdf')
                Path(pdf).write_bytes(reisevertrag.angebot_pdf_bytes(angebot))
                titel = f"Verbindliches Reiseangebot {angebot['nummer']}"
                preis = reisevertrag.geld(angebot['preis'], angebot['waehrung'])
                text = (f"Guten Tag,\n\nim Anhang finden Sie Ihr verbindliches Reiseangebot.\n"
                        f"Gesamtpreis {preis}\n{reisevertrag.zahlungsinfo(angebot)}\n"
                        f"Gültig bis einschließlich {angebot['gueltig_bis']}.\n\n"
                        "Bitte prüfen Sie die Vertragsbedingungen im PDF und senden Sie die "
                        "vorbereitete zahlungspflichtige Annahme-Mail aus Ihrem Empfängerpostfach ab.")
                link = reisevertrag.annahmelink(angebot)
                html = (f"<p>{escape(text).replace(chr(10), '<br>')}</p>"
                        f'<p><a href="{escape(link, quote=True)}">Zahlungspflichtige Annahme-Mail öffnen</a></p>')
                _, hinweis = route_draft(self.app, open_outlook_mail, 
                    angebot['kunde_mail'], titel, text + '\n\n' + link, pdf,
                    html_body=html, anhang_erforderlich=True, scope_firma=beleg_firma(rec))
                if hinweis:
                    QMessageBox.information(app, 'Reiseangebot per E-Mail', hinweis)
            except (ValueError, OSError, RuntimeError) as exc:
                QMessageBox.warning(app, 'Reiseangebot per E-Mail', str(exc))
            return
        from core.doktypen import doktyp
        from core.mailentwurf import gemeinsamer_entwurf_aktiv
        typ = rec.get("typ") or ""
        cfg = doktyp(typ)
        if gemeinsamer_entwurf_aktiv(typ, cfg):
            return self._gemeinsamer_entwurf(
                rec, lambda regeln: self._entwurfsanhang(rec, cfg, regeln, attachment),
                ausloeser=ausloeser)
        empf_mail = (rec.get("empfaenger") or {}).get("email", "")
        if attachment is None:
            attachment = rec.get("pdf_pfad")
        if not attachment or not os.path.exists(attachment):
            try:
                attachment = app.pdf_service.build_temp_pdf(rec)
            except Exception as exc:
                return QMessageBox.critical(
                    app, "Fehler", f"PDF fehlgeschlagen: {exc}")
        subject, body = email_preset_for_record(rec, mahn_stufe=mahn_stufe)
        html_body = None
        if rec.get('typ') == 'Reiseplanung' and not mahn_stufe:
            from core.reise_rueckmeldung import rueckmeldung_fuer_mail
            body, html_body = rueckmeldung_fuer_mail(rec, doktyp('Reiseplanung'), body)
        ok, hint = route_draft(self.app, open_outlook_mail, empf_mail, subject, body, attachment,
                                     html_body=html_body, scope_firma=beleg_firma(rec))
        if hint:
            QMessageBox.information(app, "E-Mail", hint)

    def email_pos_beleg(self, rec, *, ausloeser="manuell"):
        """Öffnet nur den Mailentwurf für den bereits gebuchten POS-Beleg."""
        from core.doktypen import doktyp
        from core.pos_quittung import ist_pos_quittung

        typ = rec.get("typ")
        kasse = rec.get("kasse") or {}
        if (not rec.get("id") or not rec.get("rechnungsnummer") or kasse.get("bon_nr") is None
                or not (typ == "Rechnung" or ist_pos_quittung(rec))):
            return False

        def anlagen(regeln):
            # Rechnungsformate aus den Dokument-Einstellungen auch im POS
            # beachten; eine Quittung ist immer die vorhandene POS-Quittung.
            cfg = doktyp(typ)
            modus = cfg.get("email_rechnung_anlage", "normal")
            if typ == "Rechnung" and modus != "normal":
                result = self._entwurfsanhang(rec, cfg, regeln, None)
                if modus == "xrechnung":
                    result += self._pos_pdf_anhang(rec)
                return result
            return self._pos_pdf_anhang(rec)

        return self._gemeinsamer_entwurf(rec, anlagen, ausloeser=ausloeser)

    def _pos_pdf_anhang(self, rec):
        pfad = rec.get("pdf_pfad") or self.app.pdf_service.build_temp_pdf(rec)
        if not pfad or not Path(pfad).is_file():
            raise ValueError("Das PDF des gebuchten Kassenbelegs fehlt.")
        with Path(pfad).open("rb") as datei:
            if datei.read(5) != b"%PDF-":
                raise ValueError("Der gebuchte Kassenbeleg konnte nicht als PDF erzeugt werden.")
        return [pfad]

    def _gemeinsamer_entwurf(self, rec, anhang_bauen, *, ausloeser="manuell",
                            typ=None, mahn_stufe=None, zusatz=None):
        from core.mailentwurf import adresse_pruefen, nachricht_rendern, regeln_fuer
        from ui.mailentwurf_dialog import MailentwurfDialog

        app = self.app
        session = getattr(app, "session", None)
        if session is not None and not session.darf_aktion("auftraege.email"):
            return QMessageBox.warning(app, "E-Mail-Entwurf", "Das Recht für Beleg-E-Mails fehlt.")
        typ = typ or rec.get("typ") or "Dokument"
        regeln, quellen = regeln_fuer(typ, firma=rec.get("firma_snapshot"),
                                      auftragsart="" if mahn_stufe else rec.get("auftragsart") or "")
        if typ == "Mahnung" and not mahn_stufe:
            from core.mailer import ALLGEMEINE_MAILVORLAGE, email_felder

            for feld, vorlage in ALLGEMEINE_MAILVORLAGE.items():
                if quellen[feld] == "Programmstandard":
                    regeln[feld] = vorlage
            zusatz = {"mahnnummer": rec.get("rechnungsnummer"),
                      "mahnforderung": f"von {email_felder(rec)['offen']} EUR"}
        if regeln["ausloeser"] == "manuell" and ausloeser != "manuell":
            return
        try:
            regeln["absender"] = adresse_pruefen(regeln["absender"])
            regeln["reply_to"] = adresse_pruefen(regeln["reply_to"])
            nachricht = nachricht_rendern(regeln, rec, mahn_stufe=mahn_stufe, zusatz=zusatz)
            if mahn_stufe and zusatz and zusatz.get("offen") == "" and {"betrag", "offen"} & set(nachricht[3]):
                raise ValueError("Für diese ältere Mahnung fehlt der gespeicherte Betrag. "
                                 "Verwende in der Mailvorlage den Platzhalter {mahnforderung}.")
            anlagen = anhang_bauen(regeln)
            vorauswahl, kandidaten = self._entwurfsempfaenger(rec)
        except (ValueError, OSError, RuntimeError) as exc:
            return QMessageBox.warning(app, "E-Mail-Entwurf nicht vorbereitet", str(exc))
        dialog = MailentwurfDialog(app, regeln, nachricht,
                                   [Path(pfad).name for pfad in anlagen], kandidaten,
                                   quellen=quellen, vorauswahl=vorauswahl)
        if not dialog.exec():
            return
        betreff, text, html, _ = nachricht
        ok, hinweis = route_draft(self.app, open_outlook_mail, 
            dialog.empfaengeradresse(), betreff, text, attachments=anlagen,
            html_body=html, anhang_erforderlich=bool(anlagen), mailto_erlaubt=False,
            absender=regeln["absender"], reply_to=regeln["reply_to"], scope_firma=beleg_firma(rec))
        if ok:
            QMessageBox.information(app, "Entwurf geöffnet",
                "Der Entwurf wurde an das Mailprogramm übergeben. Ein Versand ist nicht bestätigt."
                + ("\n\n" + hinweis if hinweis else ""))
        else:
            QMessageBox.warning(app, "Entwurf nicht geöffnet", hinweis or "Keine Übergabe möglich.")
        return ok

    def _mahnentwurf(self, rec, stufe, attachment, ausloeser):
        geschlossen = ("storniert", "bezahlt", "abgebrochen")
        treffer = [m for m in (rec.get("mahnungen") or ()) if str(m.get("stufe")) == str(stufe)]
        if (len(treffer) != 1 or treffer[0].get("status") in geschlossen
                or rec.get("status") in geschlossen):
            return QMessageBox.warning(self.app, "Mahnungsentwurf",
                                       "Die gewählte offene Mahnstufe ist nicht eindeutig verfügbar.")
        mahnung = treffer[0]
        pfad = mahnung.get("pdf_pfad")

        def anhang(_regeln):
            if (not pfad or not Path(pfad).is_file() or not Path(pfad).stat().st_size
                    or (attachment and Path(attachment).resolve() != Path(pfad).resolve())):
                raise ValueError(f"Das gespeicherte PDF der Mahnstufe {stufe} fehlt oder stimmt nicht überein.")
            return [pfad]

        mailstand = mahnung.get("mailstand") or {}
        antwort = {**rec, **mailstand, "faellig": mahnung.get("faellig"), "datum": mahnung.get("datum")}
        # A reminder is not the original invoice: keep its own recorded author.
        antwort["bearbeiter"] = mahnung.get("bearbeiter") or mailstand.get("bearbeiter") or ""
        antwort["ersteller"] = mahnung.get("ersteller") or mailstand.get("ersteller") or ""
        zusatz = {"typ": "Mahnung", "mahnnummer": mahnung.get("nummer", ""),
                  "mahnforderung": "laut beigefügter Mahnung"}
        if mailstand.get("gesamtbetrag") is not None:
            offen = max(0, mailstand["gesamtbetrag"] - (mailstand.get("bezahlter_betrag") or 0))
            zusatz.update(mahnforderung=f"von {offen:.2f} EUR", offen=f"{offen:.2f}")
        else:
            zusatz.update(offen="", betrag="")
        if not mahnung.get("faellig"):
            return QMessageBox.warning(self.app, "Mahnungsentwurf",
                                       f"Die Zahlungsfrist der Mahnstufe {stufe} fehlt.")
        return self._gemeinsamer_entwurf(antwort, anhang, ausloeser=ausloeser,
                                        typ="Mahnung", mahn_stufe=stufe, zusatz=zusatz)

    def _entwurfsanhang(self, rec, cfg, regeln, attachment):
        if rec.get("typ") == "Rechnung":
            modus = cfg.get("email_rechnung_anlage", "normal")
            if modus in ("xrechnung", "zugferd"):
                from services.e_rechnung_mail import e_rechnung_anhang
                pfad = e_rechnung_anhang(rec, modus, render_pdf=self.app.pdf_service.build_record_pdf)
                if not pfad or not Path(pfad).is_file() or not Path(pfad).stat().st_size:
                    raise ValueError("Der strukturierte Rechnungsanhang fehlt.")
                return [pfad]
            if modus != "normal":
                raise ValueError("Das konfigurierte Rechnungsformat ist unbekannt.")
        elif rec.get("typ") not in ("Bestellung", "Mahnung") and regeln["anlage"] == "keine" and not attachment:
            return []
        pfad = attachment or rec.get("pdf_pfad")
        if pfad and not Path(pfad).is_file():
            raise ValueError("Das gespeicherte Dokument-PDF fehlt. Bitte die Fassung vor dem Versand prüfen.")
        if not pfad:
            pfad = self.app.pdf_service.build_temp_pdf(rec)
        if not pfad or not Path(pfad).is_file() or not Path(pfad).stat().st_size:
            raise ValueError("Das Dokument-PDF konnte nicht erzeugt werden.")
        return [pfad]

    @staticmethod
    def _entwurfsempfaenger(rec):
        from core import kontakte
        from core.mailentwurf import adresse_pruefen

        kunde = rec.get("empfaenger") or {}
        try:
            adresse = adresse_pruefen(kunde.get("email"))
        except ValueError:
            adresse = ""
        optionen = [adresse] if adresse else []
        kundennr = kunde.get("kundennr")
        if kundennr:
            for kontakt in kontakte.laden():
                if kontakt.get("firma_kundennr") != kundennr:
                    continue
                try:
                    kandidat = adresse_pruefen(kontakt.get("email"))
                except ValueError:
                    continue
                if kandidat and kandidat.casefold() not in {wert.casefold() for wert in optionen}:
                    optionen.append(kandidat)
        return adresse, optionen

    def email_record(self):
        app = self.app
        sel = app.belege_tree.selectedItems()
        mahn_stufe = sel[0].data(0, Qt.UserRole + 1) if sel else None
        recs = app._get_selected_belege()
        if not recs or len(recs) > 1:
            return
        rec = recs[0]
        self.email_for_record(rec, mahn_stufe=mahn_stufe)

    def email_bestellung_komplett(self, best, docs):
        """Ein E-Mail-Entwurf mit Bestellübersicht + allen Dokumenten."""
        docs = tuple(docs)
        from core.doktypen import doktyp
        from core.firmen_snapshot import beleg_profilname, beleg_unternehmen, firmenprofil_index
        from core.storage import load_profiles

        def anhang(regeln):
            nr = best.get("rechnungsnummer")
            if best.get("typ") != "Bestellung" or not nr:
                raise ValueError("Zum Auftragsbündel fehlt die gespeicherte Bestellung.")
            index = firmenprofil_index(load_profiles())
            firma = beleg_profilname(best, index) or beleg_unternehmen(best)
            for doc in docs:
                doc_firma = beleg_profilname(doc, index) or beleg_unternehmen(doc)
                if doc_firma != firma or doc.get("bestellnr") != nr:
                    raise ValueError("Das Auftragsbündel enthält ein Dokument aus einem anderen Vorgang oder Unternehmen.")
            regeln = {**regeln, "anlage": "pdf"}
            pfade = []
            for doc in (best, *docs):
                try:
                    pfade.extend(self._entwurfsanhang(doc, doktyp(doc["typ"]), regeln, None))
                except (ValueError, RuntimeError, OSError) as exc:
                    raise ValueError(f"Anhang {doc.get('typ')} {doc.get('rechnungsnummer')}: {exc}") from exc
            if len({Path(pfad).resolve() for pfad in pfade}) != len(pfade):
                raise ValueError("Mehrere Dokumente des Auftrags verweisen auf dieselbe Anhangsdatei.")
            return pfade

        docs = tuple(docs)
        dokumente = ", ".join(f"{d.get('typ')} {d.get('rechnungsnummer')}" for d in docs)
        return self._gemeinsamer_entwurf(best, anhang, typ="Bestellung_Komplett",
                                        zusatz={"dokumente": dokumente})
