"""Platzhalter-Referenz als DOCX bauen und nach PDF konvertieren.

'Platzhalter anzeigen' (Vorlagen-Tab) erzeugt diese Datei bei Bedarf
(Cache im Datenverzeichnis) und öffnet sie im System-PDF-Viewer.
"""
import os

from documents.fill import platzhalter_hilfe

from services.word_export import _p, _table, build_record_docx


def platzhalter_referenz_docx(pfad, firma_name="Musterbetrieb"):
    """Die Platzhalter-Referenz als DOCX schreiben (Tabelle:
    Platzhalter | Beschreibung). Rückgabe: pfad."""
    b = []
    b.append(_p("Platzhalter-Referenz", bold=True, size=36,
                space_after=80))
    b.append(_p(
        "Diese Platzhalter können in den Word-Vorlagen (documents/"
        "templates oder eigene Vorlagen) verwendet werden. Beim Erstellen "
        "eines Belegs werden sie mit den echten Daten gefüllt. Bedingungen "
        "({{#feld}} … {{/feld}}) zeigen den Inhalt nur, wenn das Feld "
        "nicht leer ist — so verschwinden leere Zeilen wie 'Fällig:' "
        "automatisch.", size=20, space_after=200))

    hilfe = platzhalter_hilfe()
    rows = [["Platzhalter", "Beschreibung / Inhalt"]]
    for code, beschreibung in hilfe:
        rows.append([code, beschreibung])
    b.append(_table(rows, [38, 62], header=True))
    b.append(_p(" ", space_after=120))

    b.append(_p("Beispielvorlage", bold=True, size=28, space_after=60))
    b.append(_p("Ein Minimalbeleg in Word könnte so aussehen "
                "(Platzhalter fett):", size=20, space_after=60))
    beispiel = [
        "{{firma.logo}}                                   {{firma.name}}",
        "{{empfaenger.name}}",
        "{{empfaenger.adresse}}",
        "",
        "Rechnung",
        "{{#nummer}}{{nummer_label}}: {{nummer}}{{/nummer}}",
        "{{#datum}}Datum: {{datum}}{{/datum}}",
        "{{#faellig}}Fällig: {{faellig}}{{/faellig}}",
        "",
        "{{items}}",
        "Artikel / Beschreibung | Menge | Einzelpreis | Gesamt",
        "{{item.name}} | {{item.menge}} | {{item.preis}} | {{item.gesamt}}",
        "{{/items}}",
        "",
        "Netto: {{summe_netto}}",
        "MwSt.: {{mwst_summe}}",
        "Gesamt: {{summe_brutto}}",
        "",
        "{{bemerkung}}",
        "{{global_footer}}",
    ]
    for zeile in beispiel:
        b.append(_p(zeile if zeile else " ", size=18, space_after=20))

    doc = {"titel": "Platzhalter-Referenz", "meta": {},
           "footer_notes": "", "bemerkung": "", "global_footer": "",
           "typ": "Platzhalter-Referenz", "items": [], "empfaenger": {}}
    build_record_docx(doc, {"name": firma_name, "adresse_zeilen": [],
                            "logo_path": ""}, pfad,
                      body_bauer=lambda rec, company, bilder: b)
    return pfad


def platzhalter_referenz_pdf(app, ziel_pdf=None):
    """Referenz-PDF erzeugen (Cache im Datenverzeichnis) und Pfad
    zurückgeben. app: Objekt mit statusBar (None möglich)."""
    try:
        import core.storage as _S
        basis = getattr(_S, "DATA_DIR")
    except Exception:
        basis = os.path.join(os.path.expanduser("~"), ".beleg_generator")
    cache = os.path.join(basis, "platzhalter_referenz.pdf")
    quelle_neu = os.path.join(basis, "platzhalter_referenz.docx")
    # Cache-Logik: PDF neu bauen, wenn die DOCX jünger als das PDF ist
    # bzw. das PDF fehlt.
    try:
        from documents.fill import platzhalter_hilfe  # noqa: F401
        _hilfe_stempel = len(platzhalter_hilfe())
    except Exception:
        _hilfe_stempel = 0
    try:
        if os.path.isfile(cache) and os.path.getsize(cache) > 10000:
            return cache
    except OSError:
        pass
    try:
        platzhalter_referenz_docx(quelle_neu)
        from services.docx2pdf import konvertiere
        pdf = konvertiere(quelle_neu, cache)
        try:
            os.remove(quelle_neu)
        except OSError:
            pass
        if pdf and os.path.isfile(pdf) and os.path.getsize(pdf) > 10000:
            return cache
    except Exception as exc:
        if app is not None and hasattr(app, "statusBar"):
            try:
                app.statusBar().showMessage(
                    f"Platzhalter-Referenz: {exc}", 6000)
            except Exception:
                pass
    return ""
