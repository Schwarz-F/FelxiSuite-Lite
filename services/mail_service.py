"""E-Mail-Dienste inkl. Bestellung-komplett (mehrere Anhänge)."""
import os
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from core.mailer import (open_outlook_mail, email_preset_for_record,
                         MAIL_TEMPLATES)


class MailService:
    def __init__(self, app):
        self.app = app

    def email_for_record(self, rec, attachment=None, mahn_stufe=None):
        app = self.app
        from core import reisevertrag
        if reisevertrag.aktiv(rec):
            try:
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
                _, hinweis = open_outlook_mail(
                    angebot['kunde_mail'], titel, text + '\n\n' + link, pdf,
                    html_body=html, anhang_erforderlich=True)
                if hinweis:
                    QMessageBox.information(app, 'Reiseangebot per E-Mail', hinweis)
            except (ValueError, OSError, RuntimeError) as exc:
                QMessageBox.warning(app, 'Reiseangebot per E-Mail', str(exc))
            return
        empf_mail = (rec.get("empfaenger") or {}).get("email", "")
        if attachment is None and rec.get("typ") == "Rechnung":
            from core.doktypen import doktyp
            modus = doktyp("Rechnung").get("email_rechnung_anlage", "normal")
            if modus in ("xrechnung", "zugferd"):
                try:
                    from services.e_rechnung_mail import e_rechnung_anhang
                    attachment = e_rechnung_anhang(
                        rec, modus,
                        render_pdf=app.pdf_service.build_record_pdf)
                except (ValueError, RuntimeError, OSError) as exc:
                    return QMessageBox.warning(app, "E-Rechnung per E-Mail",
                        f"Der E-Rechnungs-Anhang konnte nicht erstellt werden:\n\n{exc}\n\n"
                        "Bitte die Rechnungs-/Firmendaten vervollständigen "
                        "oder den Versandtyp in den Dokumenttypeinstellungen ändern.")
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
            from core.doktypen import doktyp
            from core.reise_rueckmeldung import rueckmeldung_fuer_mail
            body, html_body = rueckmeldung_fuer_mail(rec, doktyp('Reiseplanung'), body)
        ok, hint = open_outlook_mail(empf_mail, subject, body, attachment,
                                     html_body=html_body)
        if hint:
            QMessageBox.information(app, "E-Mail", hint)

    def email_record(self):
        app = self.app
        sel = app.belege_tree.selectedItems()
        mahn_stufe = sel[0].data(0, Qt.UserRole + 1) if sel else None
        recs = app._get_selected_belege()
        if not recs or len(recs) > 1:
            return
        rec = recs[0]
        attachment = None
        if mahn_stufe:
            m = next((m for m in rec.get("mahnungen", [])
                      if m.get("stufe") == mahn_stufe), None)
            if m and m.get("pdf_pfad") and os.path.exists(m["pdf_pfad"]):
                attachment = m["pdf_pfad"]
        self.email_for_record(rec, attachment=attachment,
                              mahn_stufe=mahn_stufe)

    def email_bestellung_komplett(self, best, docs):
        """Ein E-Mail-Entwurf mit Bestellübersicht + allen Dokumenten."""
        app = self.app
        anhaenge = []
        try:
            anhaenge.append(app.pdf_service.build_temp_pdf(best))
            for d in docs:
                if d.get("typ") == "Rechnung":
                    from core.doktypen import doktyp
                    modus = doktyp("Rechnung").get("email_rechnung_anlage", "normal")
                    if modus in ("xrechnung", "zugferd"):
                        from services.e_rechnung_mail import e_rechnung_anhang
                        anhaenge.append(e_rechnung_anhang(
                            d, modus, render_pdf=app.pdf_service.build_record_pdf))
                        continue
                anhaenge.append(app.pdf_service.build_temp_pdf(d))
        except Exception as exc:
            return QMessageBox.critical(app, "Versandvorbereitung fehlgeschlagen",
                f"Ein Dokumentanhang konnte nicht erstellt werden: {exc}\n\n"
                "Bitte die fehlenden Rechnungs-/Firmendaten ergänzen. "
                "Es wurde keine E-Mail geöffnet.")
        best["_dokumente_liste"] = ", ".join(
            f"{d.get('typ')} {d.get('rechnungsnummer')}" for d in docs)
        tpl_backup = best.get("typ")
        best["typ"] = "Bestellung_Komplett" \
            if "Bestellung_Komplett" in MAIL_TEMPLATES else "Bestellung"
        subject, body = email_preset_for_record(best)
        best["typ"] = tpl_backup
        best.pop("_dokumente_liste", None)
        empf_mail = (best.get("empfaenger") or {}).get("email", "")
        ok, hint = open_outlook_mail(empf_mail, subject, body,
                                     attachments=anhaenge)
        if hint:
            QMessageBox.information(app, "E-Mail", hint)
