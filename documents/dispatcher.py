"""Zentraler Dispatcher: EINE DOCX je Beleg — Quelle für alles.

Jeder Beleg wird genau einmal als DOCX erzeugt (eigene Word-Vorlage
des Dokumenttyps, DIN-Brief oder nativer Builder) — dieselbe Datei
dient 'In Word öffnen' UND der PDF-Erstellung (Konvertierung über
services.docx2pdf). Word-Dokument, PDF, Vorschau, Druck und Mail
sind damit garantiert deckungsgleich.

Bauplan der Meta-Daten exakt wie der frühere PDF-Wege (pdf_service.
build_record_pdf): Titel/Nummern-Label je Vorlage (Auftrags-Nr.,
Lieferschein-Nr. …), Zahlungsblock NUR wenn der Typ Zahlung zeigt,
Bestellnummer als 'Auftrag: …' (Brief) bzw. 'Bestellung: …'.
"""
import os

from core.doktypen import doktyp

__all__ = ["docx_fuer", "meta_fuer", "reportlab_fuer"]


def _titel_label_vorlage(rec):
    """(titel, nummer_label, vorlage) exakt wie die bisherige Weiche
    in pdf_service/word_export (_meta_zeichnung)."""
    from documents.settings import NUMMER_LABEL
    typ = rec.get("typ", "Beleg")
    cfg = doktyp(typ)
    vorlage = cfg.get("word_layout", "standard")
    titel = rec.get("pdf_titel_override") or cfg.get("pdf_titel") or typ
    if typ == "Bestellung" and rec.get("auftragsart"):
        from core.auftragstypen import auftragsart_cfg
        art_cfg = auftragsart_cfg(rec["auftragsart"])
        vorlage = art_cfg.get("word_layout") or vorlage
        titel = rec.get("pdf_titel_override") or art_cfg.get("pdf_titel") or titel
        label = {
            "uebersicht": "Bestell-Nr.",
            "auftrag": "Auftrags-Nr.",
            "abonnement": "Abonnement-Nr.",
            "brief": "Nummer",
        }.get(vorlage, "Auftrags-Nr.")
        return (titel, label, vorlage)
    if vorlage == "reiseplanung":
        return (titel, "Planungs-Nr.", vorlage)
    if vorlage == "lieferschein":
        return (cfg.get("pdf_titel") or "Lieferschein",
                "Lieferschein-Nr.", vorlage)
    if vorlage == "gutschein":
        return ("GUTSCHEIN", "Gutschein-Nr.", vorlage)
    if vorlage == "quittung":
        return (cfg.get("pdf_titel") or "Quittung", "Quittungs-Nr.",
                vorlage)
    if vorlage == "brief":
        return (titel, "Nummer", vorlage)
    if vorlage == "angebot":
        return (cfg.get("pdf_titel") or "Angebot", "Angebots-Nr.",
                vorlage)
    if typ == "Abbruch":
        return ("Bestellung abgebrochen", "Nummer", "abbruch")
    if vorlage == "uebersicht":
        art = rec.get("auftragsart") or "Bestellung"
        from core.auftragstypen import auftragsart_cfg
        art_vorlage = auftragsart_cfg(art).get("word_layout", "uebersicht")
        if art_vorlage == "auftrag":
            return (auftragsart_cfg(art).get("pdf_titel") or "Auftrag",
                    "Auftrags-Nr.", "auftrag")
        if art_vorlage == "abonnement":
            return (auftragsart_cfg(art).get("pdf_titel") or "Abonnement",
                    "Abonnement-Nr.", "abonnement")
        if art_vorlage == "brief" \
                or art_vorlage not in ("uebersicht", "auftrag",
                                       "abonnement"):
            return (auftragsart_cfg(art).get("pdf_titel") or art,
                    "Nummer", "brief")
        return ("Bestellungsübersicht", "Bestell-Nr.", "uebersicht")
    # Standard-A4: NUMMER_LABEL über den (ggf. abgeleiteten) Subtyp —
    # Kassenbon→Beleg-Nr., Storno→Rechnungs-Nr. usw.
    if typ == "Kassenbon":
        titel = rec.get("pdf_titel_override") or "Kassenbon"
    elif typ == "Storno":
        titel = rec.get("pdf_titel_override") or "Stornorechnung"
    label = "Korrektur-Nr." if typ in ("Rechnungskorrektur", "Änderungsrechnung") else NUMMER_LABEL.get(typ, "Rechnungs-Nr.")
    return (titel, label,
            "rechnung_kompakt" if vorlage == "rechnung_kompakt" else "standard")


def zahlungs_zeilen(rec, cfg, vorlage):
    """Zahlungsblock NUR wenn der Typ Zahlung zeigt (wie im PDF:
    'keine' oder Spezialvorlagen ohne Zahlungsblock -> keine Zeilen;
    IBAN/BIC nur bei Überweisung).

    Kassenbons (und Kassen-Rechnungen): Die TSE-Daten wandern als
    eigene Zeilen in den Zahlungsblock — auf dem PDF rechtbündig
    unterhalb des Belegs (kasse.tse-Platzhalter, mehrzeilig)."""
    if rec.get("typ") == "Kassenbon":
        kasse = rec.get("kasse") or {}
        tse = kasse.get("tse") or {}
        if not tse:
            return []
        z = [f"Kassenbon-Nr.: {kasse.get('bon_nr', '')}"
             if kasse.get("bon_nr") else ""]
        z.append(f"Zahlart: {kasse.get('zahlart', '')}"
                 if kasse.get("zahlart") else "")
        z += ["TSE-Transaktionsnr.: " + str(tse.get("transaktionsnummer", "")),
              "TSE-Signaturzähler: " + str(tse.get("signatur_zaehler", "")),
              "TSE-Start: " + str(tse.get("start_zeit", "")),
              "TSE-Ende: " + str(tse.get("ende_zeit", "")),
              "TSE-Seriennummer: " + str(tse.get("tse_seriennummer", "")),
              "TSE-Signatur: " + str(tse.get("signatur", ""))]
        return [x for x in z if x.strip()]
    z = []
    if cfg.get("zahlung") == "keine" \
            or vorlage not in ("standard", "rechnung_kompakt", "auftrag", "abonnement"):
        return z
    zahl = rec.get("zahlung") or {}
    methoden = zahl.get("methoden") or []
    if methoden:
        z.append("Zahlung: " + ", ".join(
            zahl.get("andere_text") if m == "Andere"
            and zahl.get("andere_text") else m for m in methoden))
    if zahl.get("konten"):
        for k in zahl.get("konten", []) or []:
            if k.get("iban"):
                z.append(f"IBAN: {k['iban']}")
            if k.get("bic"):
                z.append(f"BIC: {k['bic']}")
    from core.paypal_zahlung import paypal_zeilen
    z.extend(paypal_zeilen(zahl))
    if zahl.get("andere_text") and not methoden:
        z.append(zahl["andere_text"])
    return z


def belegreferenz(rec, nummer):
    """Direkte Belegverknüpfung vor der gemeinsamen Auftragsnummer."""
    for key in ("referenz", "rechnung_fuer", "aenderung_fuer", "storno_fuer",
                "quittung_fuer", "ersetzt_beleg", "bestellnr"):
        value = str(rec.get(key) or "").strip()
        if value and value != nummer:
            return value
    return ""


def meta_fuer(app, rec):
    """Meta-Dict (titel, nummer, datum, fällig, Zahlung, Bestellnr)
    — identisch für Word-Export und PDF."""
    typ = rec.get("typ", "Beleg")
    cfg = doktyp(typ)
    titel, nummer_label, vorlage = _titel_label_vorlage(rec)
    meta = {
        "titel": titel,
        "betreff": str(rec.get("betreff") or titel),
        "nummer": rec.get("rechnungsnummer", ""),
        "nummer_label": nummer_label,
        "datum": rec.get("datum", ""),
        "bearbeiter": rec.get("bearbeiter", ""),
        "zahlung_zeilen": zahlungs_zeilen(rec, cfg, vorlage),
    }
    # Betreff und Leistungsdatum gehören zum fertigen Druckbild, nicht
    # nur zum Erfassungsformular. Auch unveränderte Bestandsbelege erhalten
    # dieselben Werte, sofern sie bereits im Record stehen.
    betreff = str(rec.get("betreff") or "").strip()
    if betreff and typ != "Brief":
        meta["titel"] = f"{titel} – {betreff}"
        meta["betreff"] = betreff
    meta["titel_kurz"] = meta["titel"]
    if typ == "Rechnung":
        from services.e_rechnung import leistungswerte
        leistungsangaben = leistungswerte(rec)
        meta.update(leistungsangaben)
        if leistungsangaben.get("leistungsdatum"):
            meta["leistungsinfo"] = ("Liefer-/Leistungsdatum: "
                                      + leistungsangaben["leistungsdatum"])
        elif leistungsangaben.get("leistungszeitraum_von") and leistungsangaben.get("leistungszeitraum_bis"):
            meta["leistungsinfo"] = ("Leistungszeitraum: "
                                      + leistungsangaben["leistungszeitraum_von"]
                                      + " bis " + leistungsangaben["leistungszeitraum_bis"])
        # Liefer-/Leistungsdatum ist ein eigenständiges Metadatum. Nicht an
        # den Titel hängen: die Belegkopf-Vorlagen zeigen es unter „Fällig am“.
    meta["referenz"] = belegreferenz(rec, meta["nummer"])
    if rec.get("faellig"):
        meta["faellig"] = rec["faellig"]
    if rec.get("skonto"):
        meta["skonto"] = rec["skonto"]
    if rec.get("bestellnr"):
        # Keine Doppel-Nr.: Eine Bestellung trägt ihre eigene Nummer
        # als bestellnr — die würde neben der Bestell-Nr. nochmal als
        # 'Bestellung: …' gedruckt. Nur Fremd-Verweise drucken.
        if rec.get("bestellnr") != rec.get("rechnungsnummer", ""):
            meta["bestellnr"] = rec["bestellnr"]
            meta["bestellnr_label"] = ("Auftrag" if vorlage == "brief"
                                       else "Bestellung")
    cfg_intro = rec.get("intro_text") or cfg.get("intro_text", "")
    if cfg_intro:
        meta["intro_text"] = cfg_intro
    return meta, vorlage


def _data_aufbau(app, rec, meta, vorlage):
    """Record-Dict für die nativen Builder (Feldnamen wie die
    Builder sie lesen; Sonderdaten je Vorlage mitgegeben)."""
    cfg = doktyp(rec.get("typ", "Beleg"))
    # Pro-Beleg Override: Hat der Nutzer die Danke-/Footer-Zeile in Word
    # geändert, wird SIE gedruckt statt des globalen Texts aus den
    # Einstellungen (sonst 'verschwindet' die Word-Änderung wieder).
    g_override = str(rec.get("global_footer_override", "") or "").strip()
    data = {
        "vorlage": vorlage,
        "typ": rec.get("typ", "Beleg"),
        "vorlage_scope": vorlage if vorlage != "standard" else (
            cfg.get("word_layout") or "standard"),
        "empfaenger": rec.get("empfaenger") or {},
        "meta": meta,
        "items": rec.get("items", []),
        "footer_notes": rec.get("footer_notes", ""),
        "bemerkung": rec.get("bemerkung", ""),
        "global_footer": (g_override
                          or (app.get_footer_text()
                              if hasattr(app, "get_footer_text") else "")),
        # Erwarteter Titel: Der Roundtrip-Import vergleicht den
        # geparsten Titel dagegen, damit ein unveränderter Dokument
        # KEINEN Titel-Override auslöst.
        "titel_erwartet": meta.get("titel", ""),
        "pdf_preise": bool(rec.get(
            "pdf_preise", cfg.get("preise_anzeigen", True))),
        "pdf_unterschrift": bool(rec.get(
            "pdf_unterschrift", cfg.get("unterschrift", False))),
    }
    if rec.get("umschlag") or cfg.get("brief_umschlag"):
        data["umschlag"] = (rec.get("umschlag")
                            or cfg.get("brief_umschlag") or "din-lang")
    if rec.get("anrede"):
        data["anrede"] = rec["anrede"]
    if vorlage == "lieferschein":
        data["lieferung"] = rec.get("lieferung")
    if vorlage == "quittung":
        data["spendenquittung"] = rec.get("spendenquittung", False)
    if vorlage == "abonnement":
        data["abo"] = rec.get("abo") or {}
    if vorlage == "abbruch":
        data["verlauf"] = rec.get("verlauf")
        data["abbruch_grund"] = rec.get("abbruch_grund", "")
    if vorlage == "uebersicht" or rec.get("typ") == "Abbruch":
        data["dokumente"] = _bestellungs_dokumente(app, rec)
    return data


def _bestellungs_dokumente(app, rec):
    """Dokumente derselben Bestellung (für Übersicht/Abbruch) — wie im
    PDF-Wege: alle Belege mit derselben bestellnr, ohne interne Typen."""
    nr = rec.get("rechnungsnummer", "")
    from core.doktypen import ist_intern
    return [d for d in (getattr(app, "belege_records", None) or [])
            if d.get("bestellnr") == nr
            and d.get("typ") not in ("Bestellung", "Abbruch")
            and not ist_intern(d.get("typ", ""))]


def _docx_fuer(app, rec, path, firma_override=None):
    """Beleg-DOCX erzeugen — DIE eine Quelle für Word + PDF.

    Reihenfolge:
    1. Eigene Word-Vorlage des Dokumenttyps.
    2. DOCX-Layoutdatei (eingebaute oder eigene Word-Vorlage).
    3. Nativer Builder als Rückfall für Installationen ohne Vorlagendatei.
    firma_override: explizite Firmen-Daten (z. B. Snapshot eines alten
    Lieferscheins) statt der aktuellen App-Firmendaten.
    Rückgabe: Pfad der DOCX.
    """
    from core.doktypen import docx_vorlage_pfad
    from app import storage_to_company_data

    typ = rec.get("typ", "Beleg")
    cfg = doktyp(typ)
    meta, vorlage = meta_fuer(app, rec)
    # Die Brief-/Umschlagwahl darf niemals die konfigurierte Vorlage ersetzen.
    # Die Fenster-Geometrie wird später ausschließlich auf die PDF-Ausgabe
    # angewandt und lässt Word-/ReportLab-Designer-Layouts unverändert.

    firma_snapshot = rec.get("firma_snapshot") or {}
    company = storage_to_company_data(firma_snapshot)
    logo_tmp = company.get("logo_path") if firma_snapshot.get("logo_b64") else None
    if not company.get("name"):
        if firma_override is not None:
            company = dict(firma_override)
        else:
            company = app.get_company_data()

    vorlage_docx = ""
    if typ == "Bestellung" and rec.get("auftragsart"):
        from core.auftragstypen import auftrag_docx_vorlage_pfad
        vorlage_docx = auftrag_docx_vorlage_pfad(rec["auftragsart"])
    if not vorlage_docx:
        vorlage_docx = docx_vorlage_pfad(typ)
    if not vorlage_docx:
        # Word-Version des Belegs: Der Nutzer hat den Beleg in Word
        # bearbeitet und gespeichert — die (mit Platzhalter-Marken
        # versehene) Datei hat VORRANG vor dem System-Skelett, damit
        # Layout-Änderungen aus Word dauerhaft wirksam bleiben. Setzt
        # der Aufrufer (Editor) einen Pfad, gilt dieser direkt (Vorschau
        # am aktuellen Bearbeitungsstand). Defekte/fehlende Versionen
        # fallen still auf das System-Skelett zurück.
        kandidat = rec.get("word_layout_pfad") or ""
        if not kandidat:
            try:
                from services.word_import import word_version_pfad
                kandidat = word_version_pfad(rec)
            except Exception:
                kandidat = ""
        if kandidat and os.path.isfile(kandidat):
            vorlage_docx = kandidat
    layout_docx = (vorlage if vorlage != "standard"
                   else cfg.get("word_layout") or "standard")
    if typ == "Bestellung" and rec.get("auftragsart"):
        from core.auftragstypen import auftragsart_cfg
        layout_docx = auftragsart_cfg(rec["auftragsart"]).get("word_layout") or layout_docx
    from documents.layouts import word_template_path
    if not vorlage_docx:
        vorlage_docx = word_template_path(layout_docx)
    # Der eingebaute Brief-Word-Rohentwurf besitzt einen festen
    # Empfänger- und Titelkopf. Für echte Briefausgabe stattdessen
    # den nativen DIN-Builder nutzen; benutzerdefinierte Word-Dateien
    # weiterhin ohne Verlust ihrer Gestaltung verwenden.
    if vorlage == 'brief' and vorlage_docx:
        from pathlib import Path
        builtin_brief = Path(__file__).resolve().parent / 'templates' / 'brief.docx'
        if Path(vorlage_docx).resolve() == builtin_brief.resolve():
            vorlage_docx = ''
    if vorlage_docx:
        from documents.fill import fuelle_docx
        from services.word_export import _word_bilder_dateien
        fill_rec = dict(rec)
        bild_dateien = _word_bilder_dateien(
            rec, os.path.dirname(path) or ".")
        if layout_docx == "uebersicht" or typ == "Abbruch":
            fill_rec["dokumente"] = _bestellungs_dokumente(app, rec)
        if "intro_text" not in meta:
            meta["intro_text"] = cfg.get("intro_text", "")
        meta["preise_anzeigen"] = bool(rec.get(
            "pdf_preise", cfg.get("preise_anzeigen", True)))
        meta["unterschrift_anzeigen"] = bool(rec.get(
            "pdf_unterschrift", cfg.get("unterschrift", False)))
        g_ov = str(rec.get("global_footer_override", "") or "").strip()
        try:
            return fuelle_docx(
                vorlage_docx, path, fill_rec, company, meta,
                footer_notes=rec.get("footer_notes", ""),
                global_footer=(g_ov
                               or (app.get_footer_text()
                                   if hasattr(app, "get_footer_text")
                                   else "")),
                zusatz_bilder=bild_dateien,
                design=layout_docx)
        finally:
            for bild_pfad, _bild_name in bild_dateien:
                try:
                    os.remove(bild_pfad)
                except OSError:
                    pass
            if logo_tmp:
                try:
                    os.remove(logo_tmp)
                except OSError:
                    pass

    from documents.native import baue_beleg_docx
    data = _data_aufbau(app, rec, meta, vorlage)
    # Word-Bilder (vom Nutzer im Roundtrip eingefügt) wieder einbetten
    # (nur Standard-Body rendert sie) + Temp-Dateien aufräumen.
    from services.word_export import _word_bilder_dateien
    bild_dateien = _word_bilder_dateien(rec, os.path.dirname(path) or ".")
    if bild_dateien:
        data["_bild_dateien"] = bild_dateien
    try:
        return baue_beleg_docx(data, company, path)
    finally:
        for p, _n in bild_dateien:
            try:
                os.remove(p)
            except OSError:
                pass
        if logo_tmp:
            try:
                os.remove(logo_tmp)
            except OSError:
                pass


def docx_fuer(app, rec, path, firma_override=None, *, tse_anhang=True):
    """DOCX mit optionalem Nachweis für reine Word-Ausgaben.

    Für PDF-Vorschau/Export wird erst die PDF-Datei konvertiert und der
    TSE-Text dort in freie Fläche eingefügt. Andernfalls würde ein langer
    Tabellenblock schon in Word unnötig eine weitere Seite erzwingen.
    """
    from core.sammelrechnung import ist_sammelbeleg
    if ist_sammelbeleg(rec):raise ValueError("Sammelbelege können nicht als neue Word-Rechnung ausgegeben werden.")
    result = _docx_fuer(app, rec, path, firma_override=firma_override)
    if tse_anhang and (rec or {}).get("tse") and not (rec or {}).get("kasse"):
        from services.tse_ausgabe import docx_tse_hinzufuegen
        docx_tse_hinzufuegen(rec, path)
    return result


# ---------------------------------------------------------------------------
# Zweite Engine: reportlab (parallel zu Word — kein Word/LibreOffice nötig)
# ---------------------------------------------------------------------------
def _items_fuer_a4(rec):
    """Positionen mit den Feldern, die die reportlab-Builder lesen
    (menge/preis/mwst dürfen in alten Belegen fehlen)."""
    out = []
    for i in rec.get("items") or []:
        it = dict(i)
        it.setdefault("name", "")
        it["menge"] = float(it.get("menge") or 0)
        it["preis"] = float(it.get("preis") or 0)
        it["mwst"] = float(it.get("mwst") or 0)
        out.append(it)
    return out


def reportlab_vorlage(path, vorlage, company, recipient, meta, items,
                      footer_notes="", app=None, rec=None, *, kompositionsstatus=None):
    """Vorlagen-Weiche der reportlab-Ausgabe.

    Von reportlab_fuer (echte Belege) UND vom Vorlagen-Design
    (Beispiel-PDF im Untertab 'Design & Vorlagen') gemeinsam genutzt,
    damit die Vorschau exakt dieselben Builder anspricht wie die
    spätere Ausgabe — für jede Vorlage den richtigen.
    rec/app sind optional (Beispiel-Belege ohne Belegbestand)."""
    typ = (rec or {}).get("typ") or meta.get("typ") or "Beleg"
    from documents.layouts import word_template_path
    # The shipped travel template has a proper native comparison renderer.
    # Explicit user Word-layout overrides and designer layouts retain priority.
    if vorlage == "reiseplanung" and typ == "Reiseplanung":
        from integrations.reportlab_designer.standard_layout import ist_standard_reiseplanung
        if ist_standard_reiseplanung(word_template_path(vorlage)):
            from pdfs.reisevergleich import build_reisevergleich_pdf
            if ((rec or {}).get('ausgabe') or {}).get('format_spec'):
                if kompositionsstatus is not None:
                    kompositionsstatus['integriert'] = True
            return build_reisevergleich_pdf(path, company=company, recipient=recipient,
                                            meta=meta, record=rec)
    # Eingebautes Brieflayout: physische DIN-Geometrie statt der
    # allgemeinen Word-Vorlage (deren Briefkopf sonst doppelt erscheint).
    # Individuelle Word- und ReportLab-Designervorlagen bleiben bevorzugt.
    if vorlage == 'brief' and not (rec or {}).get('kasse'):
        from pathlib import Path
        pfad = word_template_path('brief')
        builtin = Path(__file__).resolve().parent / 'templates' / 'brief.docx'
        if not pfad or Path(pfad).resolve() == builtin.resolve():
            from pdfs.dokumente import build_brief_pdf
            data = _data_aufbau(app, rec or {}, meta, vorlage) if app else {}
            build_brief_pdf(path, company, recipient, meta, items,
                            titel=meta.get('titel', typ),
                            intro_text=meta.get('intro_text', ''),
                            footer_notes=footer_notes,
                            preise=bool(data.get('pdf_preise', True)),
                            unterschrift=bool(data.get('pdf_unterschrift', False)),
                            umschlag=(rec or {}).get('umschlag', 'din-lang'),
                            brief_form=(rec or {}).get('brief_form', 'B'))
            return path
    if not (typ.lower().startswith(("kasse", "tse")) or (rec or {}).get("kasse")) and word_template_path(vorlage):
        from services.docx_reportlab_import import render_pdf
        record = {**(rec or {}), "items": items, "empfaenger": recipient, "footer_notes": footer_notes}
        record["global_footer"] = (record.get("global_footer_override") or record.get("global_footer")
                                   or (app.get_footer_text() if hasattr(app, "get_footer_text") else ""))
        if vorlage == "uebersicht" or typ == "Abbruch":
            record["dokumente"] = record.get("dokumente") or _bestellungs_dokumente(app, rec or {})
        return render_pdf(path, vorlage, company, recipient, meta, record)
    if str(vorlage).startswith("rl_"):
        from services.docx_reportlab_import import render_pdf
        return render_pdf(path, vorlage, company, recipient, meta, rec)
    if vorlage == "lieferschein":
        from pdfs.dokumente import build_lieferschein_pdf
        m = dict(meta)
        m["lieferung"] = (rec or {}).get("lieferung") or {}
        build_lieferschein_pdf(path, company, recipient, m, items,
                               footer_notes=footer_notes)
    elif vorlage == "gutschein":
        from pdfs.dokumente import build_gutschein_pdf
        build_gutschein_pdf(path, company, recipient, meta, items,
                            footer_notes=footer_notes)
    elif vorlage == "quittung":
        from pdfs.dokumente import build_quittung_pdf
        build_quittung_pdf(path, company, recipient, meta, items,
                           footer_notes=footer_notes,
                           spendenquittung=bool(
                               (rec or {}).get("spendenquittung")))
    elif vorlage == "uebersicht":
        from pdfs.dokumente import build_bestellung_pdf
        # Beispiel-Belege bringen ihre Dokumentliste selbst mit
        dokumente = (rec or {}).get("dokumente") \
            or _bestellungs_dokumente(app, rec)
        build_bestellung_pdf(path, company, recipient, meta, dokumente,
                             items, footer_notes=footer_notes)
    elif vorlage == "abonnement":
        from pdfs.dokumente import build_abonnement_pdf
        # Laufzeit/Daten des Abos mitgeben (sonst geht der Block verloren)
        m = dict(meta)
        m["abo"] = (rec or {}).get("abo") or {}
        build_abonnement_pdf(path, company, recipient, m, items,
                             footer_notes=footer_notes)
    elif vorlage == "auftrag":
        from pdfs.dokumente import build_auftrag_pdf
        build_auftrag_pdf(path, company, recipient, meta, items,
                          footer_notes=footer_notes)
    elif vorlage == "angebot":
        from pdfs.dokumente import build_angebot_pdf
        build_angebot_pdf(path, company, recipient, meta, items,
                          footer_notes=footer_notes)
    elif vorlage == "abbruch":
        from pdfs.dokumente import build_abbruch_pdf
        # Der Builder filtert selbst nach bestellnr -> die volle
        # Belegliste mitgeben (wie _data_aufbau es ebenfalls tut).
        alle = (rec or {}).get("alle_belege")
        if alle is None:
            alle = (getattr(app, "belege_records", None) or [])
        build_abbruch_pdf(path, company, recipient, meta,
                          (rec or {}).get("verlauf"),
                          (rec or {}).get("abbruch_grund", ""),
                          alle_belege=alle)
    elif vorlage == "brief":
        from pdfs.dokumente import build_brief_pdf
        data = _data_aufbau(app, rec or {}, meta, vorlage)
        build_brief_pdf(path, company, recipient, meta, items,
                        titel=meta.get("titel", typ),
                        intro_text=meta.get("intro_text", ""),
                        footer_notes=footer_notes,
                        preise=bool(data.get("pdf_preise", True)),
                        unterschrift=bool(
                            data.get("pdf_unterschrift", False)),
                        umschlag=(rec or {}).get('umschlag', 'din-lang'),
                        brief_form=(rec or {}).get('brief_form', 'B'))
    else:
        from pdfs.a4 import build_a4_pdf
        from core.girocode import girocode_for_record
        qr_path, _konto = girocode_for_record(rec or {})
        try:
            build_a4_pdf(
                path, typ, company, recipient, meta, items, footer_notes,
                title_override=meta.get("titel"),
                intro_text=meta.get("intro_text"),
                nummer_label=meta.get("nummer_label"),
                zahlung=(rec or {}).get("zahlung"),
                qr_path=qr_path,
                kasse_info=(rec or {}).get("kasse") or None)
        finally:
            if qr_path:
                try:
                    os.remove(qr_path)
                except OSError:
                    pass
    return path


def _reportlab_fuer(app, rec, path, firma_override=None, *, nachbearbeiten):
    """Beleg-PDF direkt mit reportlab — die zweite Ausgabe-Engine.

    Dieselben Meta-Daten (meta_fuer) und dieselbe Vorlagen-Weiche wie
    in docx_fuer, aber ohne Word: die reportlab-Builder in pdfs/a4.py
    und pdfs/dokumente.py zeichnen das PDF sofort. Die Engine hängt am
    Dokumenttyp ('pdf_engine' in der Vorlagen-Auswahl des Typen-Editors)
    und wird je Beleg einzeln aufgelöst — nie global.

    Rückgabe: Pfad der PDF-Datei."""
    from core.doktypen import doktyp
    from app import storage_to_company_data

    typ = rec.get("typ", "Beleg")
    cfg = doktyp(typ)
    meta, vorlage = meta_fuer(app, rec)
    if vorlage == "standard":
        vorlage = cfg.get("word_layout") or vorlage
    meta["preise_anzeigen"] = bool(rec.get("pdf_preise", cfg.get("preise_anzeigen", True)))
    meta["unterschrift_anzeigen"] = bool(rec.get("pdf_unterschrift", cfg.get("unterschrift", False)))
    # Brief ist ein Ausgabeformat, niemals eine neue Dokumentvorlage.

    firma_snapshot = rec.get("firma_snapshot") or {}
    company = storage_to_company_data(firma_snapshot)
    logo_tmp = company.get("logo_path") if firma_snapshot.get("logo_b64") \
        else None
    if not company.get("name"):
        if firma_override is not None:
            company = dict(firma_override)
        else:
            company = app.get_company_data()

    recipient = rec.get("empfaenger") or {}
    items = _items_fuer_a4(rec)
    footer = rec.get("footer_notes", "")
    try:
        # Nur für reguläre Belegtypen und ausdrücklich aktivierte Vorlagen.
        # Kassen-/TSE-Ausgaben gehen unverändert durch die bisherige Weiche.
        if not (str(typ).lower().startswith(("kasse", "tse"))
                or typ in ("Z-Bon", "Z-Bericht")):
            from integrations.reportlab_designer.document_output import dokument_rendern
            from core.storage import data_dir
            from pathlib import Path
            active_company = str(company.get("name") or "").strip()
            # Benutzerdefinierte Firmenwerte nur aus dem passenden Profil
            # übernehmen. Historische Firmensnapshots haben Vorrang.
            if firma_snapshot:
                eigene_firma_werte = firma_snapshot.get("formular_werte") or {}
            else:
                from core.storage import load_profiles
                profil = next((p for p in load_profiles()
                               if (p.get("profil_name") or "") == active_company), {})
                eigene_firma_werte = profil.get("formular_werte") or {}
            if isinstance(eigene_firma_werte, dict):
                company = {**company, "formular_werte": eigene_firma_werte}
            # Der Firmen-Snapshot hat Vorrang vor dem aktuell gewählten
            # Profil. Bilddaten nur für die konkrete Dokumentausgabe nutzen.
            if firma_snapshot.get("logo_b64"):
                company["logo_b64"] = firma_snapshot["logo_b64"]
                company["logo_ext"] = firma_snapshot.get("logo_ext") or ".png"
            lieferung = rec.get("lieferung") or {}
            designer_pdf = dokument_rendern(
                path, bibliothek=Path(data_dir()) / "vorlagen" / "reportlab_designer",
                dokumenttyp=typ, unternehmen=active_company,
                firma=company, empfaenger=recipient,
                beleg={**meta, "typ": typ, "_word_record": rec,
                       "bemerkung": rec.get("bemerkung", ""),
                       "intro_text": rec.get("intro_text") or meta.get("intro_text", ""),
                       "footer_notes": footer,
                       "global_footer": (rec.get("global_footer_override") or
                                         (app.get_footer_text() if hasattr(app, "get_footer_text") else "")),
                       "formular_werte": rec.get("formular_werte") or {},
                       "versand_info": " · ".join(
                           f"{label}: {lieferung[key]}" for key, label in (
                               ("dienstleister", "Versand"), ("tracking_nr", "Tracking"),
                               ("versanddatum", "Versanddatum"))
                           if lieferung.get(key)),
                       },
                positionen=items,
                instanz_spec=rec.get("reportlab_dokument_spec"),
                layout=vorlage, app=app, nachbearbeiten=nachbearbeiten)
            if designer_pdf:
                return designer_pdf
        kompositionsstatus = {}
        native_pdf = reportlab_vorlage(path, vorlage, company, recipient, meta,
                                      items, footer, app=app, rec=rec,
                                      kompositionsstatus=kompositionsstatus)
        # Auch Fachvorlagen ohne eine importierbare DOCX-Quelle unterstützen
        # dieselben Briefköpfe. Inhaltsblöcke, Tabellen und Referenzen bleiben
        # beim Fallback als PDF-Vektoren vollständig erhalten.
        if ((rec.get('ausgabe') or {}).get('format_spec')
                and not kompositionsstatus.get('integriert')
                and not str(typ).lower().startswith(('tse', 'kasse'))
                ):
            from documents.ausgabetyp_komposition import wende_ausgabetyp_an
            wende_ausgabetyp_an(path, rec, company, recipient, meta, items)
        nachbearbeiten()
        return native_pdf
    finally:
        if logo_tmp:
            try:
                os.remove(logo_tmp)
            except OSError:
                pass


def reportlab_fuer(app, rec, path, firma_override=None):
    """ReportLab-Ausgabe jeder Vorlage mit bedingtem TSE-Nachweis.

    Auch direkte Aufrufe (ohne PdfService) erhalten den identischen Block.
    Kassenbons besitzen ihren eigenen unveränderten TSE-Ausgabeweg.
    """
    from core.sammelrechnung import ist_sammelbeleg
    if ist_sammelbeleg(rec):
        from services.sammeluebersicht_pdf import render
        return render(rec,path)
    def nachbearbeiten(raender=None):
        from documents.brief_ausgabe import brief_pdf_anpassen
        brief_pdf_anpassen(path, rec, firma=rec.get('firma_snapshot')
                           or (app.get_company_data() if hasattr(app, 'get_company_data') else {}))
        if rec.get("tse") and not rec.get("kasse"):
            from services.tse_ausgabe import pdf_tse_hinzufuegen
            pdf_tse_hinzufuegen(rec, path, raender=raender)

    return _reportlab_fuer(app, rec, path, firma_override=firma_override,
                          nachbearbeiten=nachbearbeiten)
