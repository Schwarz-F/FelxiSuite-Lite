"""PDF-Vorschau für Dokumentvorlagen (ohne Qt-Abhängigkeiten).

Word-Vorschauen werden *vor* dem zeitaufwendigen Füllen/Word-Export
anhand aller Eingaben und der aktuellen Vorlagendatei gecacht.
"""
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

_CACHE_VERSION = 2
_CACHE_MAX = 100


def vorschau_schluessel(auftrag):
    """Stabiler Schlüssel. Vorlagenänderungen invalidieren stets den Cache."""
    if auftrag.get("engine") == "reportlab":
        return None  # globaler reportlab-Zustand; vorsichtshalber nicht cachen
    vorlage = auftrag.get("vorlage")
    if not vorlage or not os.path.isfile(vorlage):
        return None
    try:
        h = hashlib.sha256(b"sortware-vorschau-v2")
        h.update(str(_CACHE_VERSION).encode("ascii"))
        with open(vorlage, "rb") as fh:
            for block in iter(lambda: fh.read(128 * 1024), b""):
                h.update(block)
        # Nicht nur das DOCX-Ergebnis: der Cache vermeidet den teuren
        # python-docx-Füllprozess komplett, wenn nichts verändert wurde.
        beleg_daten = {k: v for k, v in auftrag.items() if k != "vorlage"}
        h.update(json.dumps(beleg_daten, sort_keys=True, ensure_ascii=False,
                            default=str).encode("utf-8"))
        return h.hexdigest()
    except (OSError, TypeError, ValueError):
        return None


def _cache_pfad(key):
    return os.path.join(tempfile.gettempdir(), "felxisuite-vorlagen-preview",
                        key + ".pdf")


def _cache_aktualisieren(quelle, ziel):
    """Sichtbar atomar veröffentlichen; Fehler dürfen Preview nie verhindern."""
    if not os.path.isfile(quelle) or os.path.getsize(quelle) < 100:
        return
    try:
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=os.path.dirname(ziel), suffix=".part")
        try:
            with os.fdopen(fd, "wb") as out, open(quelle, "rb") as inp:
                shutil.copyfileobj(inp, out)
            os.replace(temp, ziel)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        liste = []
        for entry in os.scandir(os.path.dirname(ziel)):
            if entry.name.endswith(".pdf"):
                liste.append((entry.stat().st_mtime_ns, entry.path))
        if len(liste) > _CACHE_MAX:
            for _, datei in sorted(liste)[:-_CACHE_MAX]:
                try:
                    os.unlink(datei)
                except OSError:
                    pass
    except OSError:
        pass


def _demo_record(auftrag):
    """Demo-Beleg für die Vorlagen-Vorschau (Werte decken alle
    Platzhalter-Varianten der System-Vorlagen ab)."""
    firma = auftrag["firma"]
    empf = auftrag["empfaenger"]
    items = auftrag["items"]
    nr = auftrag["meta"].get("nummer", "X-000001")
    demo = {"typ": auftrag["titel"], "rechnungsnummer": nr,
            "datum": datetime.now().strftime("%Y-%m-%d"),
            "empfaenger": empf, "items": items,
            "gesamtbetrag": sum(i["menge"] * i["preis"] for i in items),
            "zahlung": {"methoden": ["Überweisung"],
                        "konten": firma.get("konten") or []},
            "firma_snapshot": {"name": firma.get("name", "")},
            "anrede": "Sehr geehrte Damen und Herren",
            "lieferung": {"datum": "01.10.2026",
                          "methode": "Paketversand",
                          "tracking": "DEMO-123456"},
            "abo": {"intervall": "monatlich", "abrechnung_tag": 1},
            "spendenquittung": True,
            "dokumente": [{"typ": "Rechnung",
                           "rechnungsnummer": "R-000042"}],
            "verlauf": [{"zeit": "01.10.2026 09:12",
                         "text": "Bestellung erstellt"}],
            "abbruch_grund": "Kunde zurückgetreten"}
    if auftrag.get("name") == "reisekostenabrechnung":
        from core.formular_schema import beispiel_reisekosten, form_werte
        _, felder = beispiel_reisekosten()
        werte = form_werte(felder, {
            "reise.beginn_datum": "07.10.2026",
            "reise.beginn_uhrzeit": "08:30",
            "reise.ende_datum": "09.10.2026",
            "reise.ende_uhrzeit": "18:00",
            "reise.ziel": "Berlin",
            "reise.zweck": "Projektbesprechung",
            "reise.kosten.fahrt": "85,40",
            "reise.kosten.uebernachtung": "220,00",
            "reise.kosten.verpflegung": "56,00",
        })
        werte.update({
            "mitarbeiter.name": "Erika Muster",
            "mitarbeiter.personalnummer": "M-1007",
            "mitarbeiter.abteilung": "Vertrieb",
        })
        demo["formular_werte"] = werte
    return demo


def _vorlage_pdf_erzeugen_uncached(auftrag, ziel_pdf, app=None):
    """Vorlage füllen + in PDF konvertieren (blockierend).

    Headless-testbar: nimmt den Auftrag aus
    DesignVorlagenPanel._vorlage_render_auftrag (oder ein gleich
    aufgebautes Dict) und schreibt ziel_pdf. Rückgabe: ziel_pdf oder
    None (Konvertierung nicht verfügbar).

    engine 'reportlab': dieselbe Vorlagen-Weiche wie der spätere
    Beleg-Export (documents.dispatcher.reportlab_vorlage) — die
    Beispiel-PDFs laufen damit über GENAU die Builder, die dieser Typ
    später auch benutzt, statt pauschal über den A4-Block."""
    rec = _demo_record(auftrag)
    if auftrag.get("engine") == "reportlab":
        from pdfs import a4
        from documents.dispatcher import reportlab_vorlage
        meta = dict(auftrag["meta"])
        alt = dict(a4.DESIGN)
        a4.DESIGN.clear()
        a4.DESIGN.update(auftrag.get("design") or {})
        try:
            reportlab_vorlage(
                ziel_pdf, auftrag.get("name") or "standard",
                auftrag["firma"], auftrag.get("empfaenger") or {},
                meta, auftrag.get("items") or [],
                auftrag.get("footer", "") or "",
                app=app, rec=rec)
        finally:
            a4.DESIGN.clear()
            a4.DESIGN.update(alt)
        return ziel_pdf

    from documents.fill import fuelle_docx
    from services.docx2pdf import konvertiere
    docx = str(ziel_pdf) + ".vorlage.docx"
    try:
        fuelle_docx(auftrag["vorlage"], docx, rec, auftrag["firma"],
                    auftrag["meta"],
                    footer_notes="",
                    global_footer=auftrag.get("footer", ""),
                    design=auftrag.get("design"))
        if not konvertiere(docx, ziel_pdf):
            return None
        return ziel_pdf
    finally:
        try:
            os.remove(docx)
        except OSError:
            pass


def _vorlage_pdf_erzeugen(auftrag, ziel_pdf, app=None):
    """Word-Vorschau wiederverwenden, wenn Vorlage und Belegdaten identisch sind.

    Eine geänderte Word-Datei erzeugt automatisch einen neuen Cache-Key.
    """
    key = vorschau_schluessel(auftrag)
    if key:
        cache = _cache_pfad(key)
        if os.path.isfile(cache) and os.path.getsize(cache) >= 100:
            try:
                shutil.copyfile(cache, ziel_pdf)
                return ziel_pdf
            except OSError:
                pass
    pdf = _vorlage_pdf_erzeugen_uncached(auftrag, ziel_pdf, app)
    if pdf and key:
        _cache_aktualisieren(pdf, _cache_pfad(key))
    return pdf




def vorschau_ausgabe(bibliothek, *vorbelegungen):
    """Resolve the same explicit type / after-creation / global / Digital order."""
    from integrations.reportlab_designer.vendor.output_formats import output_choice

    eintraege = bibliothek.liste()
    for name in (*vorbelegungen, "Digital"):
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        for meta in eintraege:
            if meta["id"] == name or meta["name"].strip().casefold() == name.casefold():
                return output_choice(bibliothek.hole(meta["id"]))
    return {}


def reise_typvorschau_daten(typ, data, ausgabe):
    """Fiktiver, repräsentativer Reise-Datensatz für native Vorschau und PDF."""
    demo = {'typ': typ, 'ausgabe': ausgabe, 'formular_werte': {
        'reise.ziel': 'Straßburg', 'reise.beginn': '2027-04-16', 'reise.ende': '2027-04-18',
        'reise.reisende': '2', 'reise.ablauf': 'Altstadt und Bootsfahrt',
        'hotel1.name': 'Hotel Musterufer', 'hotel1.gesamtpreis': '258 EUR',
        'leistung1.art': 'Zug', 'leistung1.titel': 'Anreise mit der Bahn',
    }}
    meta = {**data['beleg'], 'nummer_label': 'Planungs-Nr.', 'nummer': 'RP-2027-001'}
    return demo, meta


def reise_typvorschau_pdf(layout, typ, data, ausgabe):
    """Preview the stock travel body with the very same layout as live output."""
    if layout != 'reiseplanung' or typ != 'Reiseplanung':
        return None
    from io import BytesIO
    from documents.layouts import word_template_path
    from integrations.reportlab_designer.standard_layout import ist_standard_reiseplanung
    from pdfs.reisevergleich import build_reisevergleich_pdf

    if not ist_standard_reiseplanung(word_template_path(layout)):
        return None
    stream = BytesIO()
    demo, meta = reise_typvorschau_daten(typ, data, ausgabe)
    build_reisevergleich_pdf(stream, company=data['firma'], recipient=data['kunde'],
                            meta=meta, record=demo)
    return stream.getvalue()


# Gemeinsame fiktive Vorschauwerte; ohne Qt-Widget-Import im Kindprozess.
VORLAGE_TITEL = {"standard": "Rechnung", "rechnung_kompakt": "Rechnung", "lieferschein": "Lieferschein",
                 "gutschein": "Gutschein", "quittung": "Quittung",
                 "brief": "Brief", "uebersicht": "Bestellungsübersicht",
                 "auftrag": "Auftrag", "abonnement": "Abonnement",
                 "abbruch": "Abbruchbericht", "angebot": "Angebot"}

# Demo-Belegnummern je Vorlage (Preview + Beispiel-PDF, echte Präfixe)
PV_META = {"standard": ("Rechnungs-Nr.", "R-000042"),
           "rechnung_kompakt": ("Rechnungs-Nr.", "R-000042"),
           "lieferschein": ("Lieferschein-Nr.", "L-000017"),
           "gutschein": ("Gutschein-Nr.", "G-2026-0042"),
           "quittung": ("Quittungs-Nr.", "Q-000012"),
           "brief": ("Nummer", "B-000007"),
           "uebersicht": ("Bestell-Nr.", "B-2026-0005"),
           "auftrag": ("Auftrags-Nr.", "A-000033"),
           "abonnement": ("Abonnement-Nr.", "AB-000009"),
           "abbruch": ("Bestell-Nr.", "B-2026-0005"),
           "angebot": ("Angebots-Nr.", "AN-000031")}


def _designer_vorlage_pdf_erzeugen(auftrag, ziel):
    """Derselbe ReportLab-Renderer für Live-Vorschau und Beispiel-PDF.

    Lädt ausschließlich die konkret ausgewählte JSON-Vorlage aus der
    lokalen Vorlagenbibliothek, ohne Dokumentdatenbank-Zugriff.
    """
    from pathlib import Path
    from integrations.reportlab_designer.vendor.sortware_library import Bibliothek, spec_pruefen
    from integrations.reportlab_designer.vendor.sortware_bindings import beispieldaten, bind_spec, abonnement_demo
    from integrations.reportlab_designer.vendor.app.spec import load_spec
    from integrations.reportlab_designer.vendor.app.render import render_pdf

    lib = Bibliothek(auftrag["bibliothek"])
    eintrag = lib.hole(auftrag["template_id"])
    from integrations.reportlab_designer.vendor.document_header import stock_bearbeiter_field, unedited_system_doc
    from integrations.reportlab_designer.standard_layout import gesicherte_systemvorlage_aktualisieren
    adapted = gesicherte_systemvorlage_aktualisieren(eintrag)
    spec = stock_bearbeiter_field(adapted) if unedited_system_doc({**eintrag, "spec": adapted}) else adapted
    demo = beispieldaten()
    typ = str(eintrag.get("meta", {}).get("dokumenttyp") or "").strip()
    if typ:
        titel = VORLAGE_TITEL.get(typ.lower(), typ.replace("_", " ").title())
        demo["beleg"]["titel"] = titel
        demo["beleg"]["typ"] = titel
        # The designer previously always injected invoice demo fields, so a
        # letter/offer could appear headed 'Rechnung' in its live preview.
        demo["beleg"]["nummer_label"], demo["beleg"]["nummer"] = PV_META.get(
            typ.lower(), ("Beleg-Nr.", "X-000001"))
        abonnement_demo(demo, typ)
    from integrations.reportlab_designer.contract_templates import DIENST, REISE
    if typ in (DIENST, REISE):
        from integrations.reportlab_designer.vendor import vertrags_demo
        if typ == DIENST:
            bound = vertrags_demo.ausgabe_spec(spec, vertrags_demo.beispielwerte(),
                                              demo["firma"], empfaenger=demo["kunde"])
        else:
            bound = vertrags_demo.briefkopf_spec(spec_pruefen(spec), demo["firma"], demo["kunde"], {},
                                                 custom=vertrags_demo.reise_beispielwerte())
    else:
        bound = bind_spec(spec_pruefen(spec), demo)
    target = Path(ziel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(render_pdf(load_spec(bound)))
    return str(target)

