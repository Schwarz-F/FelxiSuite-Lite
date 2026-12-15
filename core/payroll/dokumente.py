"""Dokumente: PDFs und Exporte des Abrechnungslaufs.

Ablage: data_dir()/lohn/JJJJ-MM/. Alles auf reportlab (bestehendes
Projekt-Muster). PDFs: Lohnabrechnung im DATEV-LOGN16-Layout (Standard),
Lohnkonto, Jahresübersicht, Lohnjournal, AG-Kosten, SV-Übersicht,
LSt-Übersicht, Lohnsteuerbescheinigung. Export: SEPA-Überweisungsliste
(CSV).
"""
import base64
import csv
import os
import uuid
from datetime import datetime

from core import storage as _S
from core.payroll import daten as _daten
from core.payroll import lauf as _lauf
from core.payroll import parameter as _param
from core.payroll import abrechnung as _abrechnung


def _ordner(jahr, monat):
    d = os.path.join(_S.data_dir(), "lohn", f"{jahr}-{monat:02d}")
    os.makedirs(d, exist_ok=True)
    return d


def _safe(name):
    return "".join(c for c in str(name) if c.isalnum() or c in " _-").strip() or "Mitarbeiter"


# ---------------------------------------------------------------- PDF-Util
def _stil():
    from reportlab.lib.styles import getSampleStyleSheet
    return getSampleStyleSheet()


def _tabelle_style():
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3d2f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ])


def _erzeuge(pfad, elemente):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import (BaseDocTemplate, Frame,
                                    PageTemplate)
    doc = BaseDocTemplate(
        pfad, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm)
    # Frame OHNE Padding: SimpleDocTemplate haette standardmaessig
    # 6pt links/rechts reserviert — die 186-mm-Tabellen haengen dann
    # 4,2 mm ueber den rechten Rand hinaus (rechtsbuendige Werte
    # landeten bei 200 mm statt 198 mm). Mit Padding 0 ist die
    # Nutzbreite exakt NUTZ = 186 mm.
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width,
                  doc.height, leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0, id="normal")
    doc.addPageTemplates([PageTemplate(id="seite", frames=[frame])])
    doc.build(elemente)
    return pfad


# A4-Nutzbreite bei 12 mm Rändern — alle Blöcke des DATEV-PDFs
# richten sich nach dieser Konstante (ganze Seite ausnutzen).
NUTZ = 186  # mm
LINKS = NUTZ - 52  # mm: Breite der linken Blöcke neben der
                    # 52-mm-Summenleiste (keine Überlappung möglich)


# --------------------------------------------------------- Lohnabrechnung
def abrechnung_pdf(abrechnung, firma=None):
    """Deutsche Lohn-/Gehaltsabrechnung für eine Abrechnung eines Monats."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, Spacer, Table, TableStyle)

    firma = firma or _daten._S._load(_daten._S.FIRMEN_PATH, "profiles", []) 
    if isinstance(firma, dict):
        c = dict(firma)            # dict-Profil (z. B. PersonalTab._firma())
    elif isinstance(firma, list) and firma:
        c = dict(firma[0] or {})
    else:
        profile = _S._load(_S.FIRMEN_PATH, "profiles", [])
        c = dict(profile[0]) if profile else {}
    styles = _stil()
    klein = ParagraphStyle("klein", parent=styles["Normal"], fontSize=8)
    jahr = abrechnung.get("jahr", datetime.now().year)
    monat = abrechnung.get("monat_nr", 1)
    pfad = os.path.join(_ordner(jahr, monat),
                        f"Lohn_{abrechnung['persnr']}_{jahr}-{monat:02d}.pdf")
    sv = abrechnung.get("sv", {})
    st = abrechnung.get("steuer", {})

    kopf = [
        Paragraph(f"<b>{c.get('name', '')}</b>", styles["Normal"]),
        Paragraph(f"{c.get('strasse', '')} · {c.get('plz', '')} "
                  f"{c.get('ort', '')}", klein),
        Spacer(1, 6),
        Paragraph(f"<b>Lohn-/Gehaltsabrechnung {monat:02d}/{jahr}</b>",
                  styles["Heading2"]),
        Paragraph(f"{abrechnung.get('name', '')} ({abrechnung.get('persnr', '')})",
                  styles["Normal"]),
        Spacer(1, 4),
    ]
    stammdaten = Table([
        ["Personalnummer", abrechnung.get("persnr", ""),
         "Steuerklasse", str(abrechnung.get("_stkl", ""))],
        ["Zeitraum", f"{monat:02d}/{jahr}",
         "Steuer-ID", str(abrechnung.get("_steuer_id", ""))],
        ["Lohnart", abrechnung.get("lohnart", ""),
         "SV-Nr.", str(abrechnung.get("_sv_nr", ""))],
    ], colWidths=[80, 120, 80, 120])
    stammdaten.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                                    ("FONTSIZE", (0, 0), (-1, -1), 8)]))

    zeilen = [["Bezüge / Abzüge", "Betrag (€)"]]
    for p in abrechnung.get("positionen", []):
        zeilen.append([p.get("bezeichnung", p.get("art")),
                       f"{p['betrag']:.2f}"])
    zeilen += [
        ["Bruttoentgelt", f"{abrechnung.get('brutto', 0):.2f}"],
        ["Krankenversicherung (AN)", f"-{float(sv.get('kv_an', 0)):.2f}"],
        ["Pflegeversicherung (AN)", f"-{float(sv.get('pv_an', 0)):.2f}"],
        ["Rentenversicherung (AN)", f"-{float(sv.get('rv_an', 0)):.2f}"],
        ["Arbeitslosenversicherung (AN)", f"-{float(sv.get('av_an', 0)):.2f}"],
        ["Lohnsteuer", f"-{float(st.get('lohnsteuer', 0)):.2f}"],
        ["Solidaritätszuschlag", f"-{float(st.get('soli', 0)):.2f}"],
        ["Kirchensteuer", f"-{float(st.get('kirchensteuer', 0)):.2f}"],
    ]
    for a in abrechnung.get("abzuege", []):
        zeilen.append([a.get("bezeichnung", "Abzug"),
                       f"-{a['betrag']:.2f}"])
    t = Table(zeilen, colWidths=[120 * mm, 45 * mm])
    t.setStyle(_tabelle_style())

    warn = Paragraph("VEREINFACHTE ABRECHNUNG – ohne Gewähr; kein Ersatz "
                     "für zertifizierte Lohnsoftware (§ 2 StBerG).", klein)

    el = kopf + [stammdaten, Spacer(1, 6), t, Spacer(1, 8), warn]
    return _erzeuge(pfad, el)


# ------------------------------------------------------------- Lohnkonto
def lohnkonto_pdf(persnr, jahr, laeufe, mitarbeiter=None):
    """Jahres-Lohnkonto eines Mitarbeiters (alle abgeschlossenen Monate)."""
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table

    styles = _stil()
    name = (mitarbeiter or {}).get("name", persnr)
    zeilen = [["Monat", "Brutto", "LSt", "Soli", "KiSt", "SV-AN", "Netto"]]
    summe = [0.0] * 5
    for l in sorted(laeufe, key=lambda x: (x.get("jahr", 0), x.get("monat", 0))):
        for a in l.get("abrechnungen", []):
            if str(a.get("persnr")) != str(persnr):
                continue
            st, sv = a.get("steuer", {}), a.get("sv", {})
            lst, soli = float(st.get("lohnsteuer", 0)), float(st.get("soli", 0))
            kist = float(st.get("kirchensteuer", 0))
            svan = float(sv.get("sv_an", 0))
            zeilen.append([f"{a.get('monat')}", f"{a['brutto']:.2f}",
                           f"{lst:.2f}", f"{soli:.2f}", f"{kist:.2f}",
                           f"{svan:.2f}", f"{a['netto']:.2f}"])
            summe[0] += a["brutto"]; summe[1] += lst; summe[2] += soli
            summe[3] += kist; summe[4] += svan
    zeilen.append(["Summe"] + [f"{s:.2f}" for s in summe] +
                  [f"{summe[0] - summe[1] - summe[2] - summe[3] - summe[4]:.2f}"])
    t = Table(zeilen, colWidths=[20 * mm, 27 * mm, 23 * mm, 20 * mm, 20 * mm,
                                 25 * mm, 27 * mm])
    t.setStyle(_tabelle_style())
    el = [Paragraph(f"<b>Lohnkonto {jahr} – {name} ({persnr})</b>",
                    styles["Heading2"]), Spacer(1, 6), t]
    return _erzeuge(os.path.join(_ordner(jahr, 1), f"Lohnkonto_{persnr}_{jahr}.pdf"), el)


# ------------------------------------------------------------- Übersichten
def lauf_uebersicht_pdf(lauf, titel="Lohnjournal", spalten=None, zusatzrows=None):
    """Generische Tabellenübersicht eines Laufs (Journal, AG-Kosten,
    SV-Übersicht, LSt-Übersicht)."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table
    styles = _stil()
    jahr, monat = lauf.get("jahr"), lauf.get("monat")
    if spalten is None:
        spalten = [("Monat", lambda a: a.get("monat", "")),
                   ("Mitarbeiter", lambda a: f"{a.get('name', '')}"),
                   ("Brutto", lambda a: f"{a['brutto']:.2f}"),
                   ("Netto", lambda a: f"{a['netto']:.2f}")]
    zeilen = [[s[0] for s in spalten]]
    for a in lauf.get("abrechnungen", []):
        zeilen.append([str(fn(a)) for _, fn in spalten])
    if zusatzrows:
        for r in zusatzrows(lauf):
            zeilen.append([str(c) for c in r])
    widths = [170 / max(1, len(spalten)) * mm] * len(spalten)
    t = Table(zeilen, colWidths=widths)
    t.setStyle(_tabelle_style())
    el = [Paragraph(f"<b>{titel} {monat:02d}/{jahr}</b>", styles["Heading2"]),
          Spacer(1, 6), t]
    return _erzeuge(os.path.join(_ordner(jahr, monat),
                                 f"{titel.replace(' ', '_')}_{jahr}-{monat:02d}.pdf"), el)


def lohnjournal_pdf(lauf):
    def zusatz(l):
        return [["", "", "", ""]][:0] or [
            ["Summen", "",
             f"{sum(a['brutto'] for a in l.get('abrechnungen', [])):.2f}",
             f"{sum(a['netto'] for a in l.get('abrechnungen', [])):.2f}"]]
    return lauf_uebersicht_pdf(
        lauf, "Lohnjournal",
        [("Monat", lambda a: a.get("monat", "")),
         ("Mitarbeiter", lambda a: a.get("name", "")),
         ("Brutto", lambda a: f"{a['brutto']:.2f}"),
         ("Netto", lambda a: f"{a['netto']:.2f}")],
        zusatzrows=zusatz)


def ag_kosten_pdf(lauf):
    def zusatz(l):
        br = sum(a["brutto"] for a in l.get("abrechnungen", []))
        ag = sum(a["ag_kosten"] for a in l.get("abrechnungen", []))
        return [["Summe Personalkosten", "", f"{br:.2f}", f"{ag:.2f}"]]
    return lauf_uebersicht_pdf(
        lauf, "AG-Kosten",
        [("Mitarbeiter", lambda a: a.get("name", "")),
         ("Brutto", lambda a: f"{a['brutto']:.2f}"),
         ("AG-Beiträge SV", lambda a: f"{a.get('sv', {}).get('sv_ag', 0):.2f}"),
         ("Umlagen+BG", lambda a: f"{a.get('umlagen', {}).get('gesamt', 0):.2f}"),
         ("AG gesamt", lambda a: f"{a.get('ag_kosten', 0):.2f}")],
        zusatzrows=zusatz)


def sv_uebersicht_pdf(lauf):
    return lauf_uebersicht_pdf(
        lauf, "SV-Übersicht",
        [("Mitarbeiter", lambda a: a.get("name", "")),
         ("KV-AN", lambda a: f"{a.get('sv', {}).get('kv_an', 0):.2f}"),
         ("PV-AN", lambda a: f"{a.get('sv', {}).get('pv_an', 0):.2f}"),
         ("RV-AN", lambda a: f"{a.get('sv', {}).get('rv_an', 0):.2f}"),
         ("AV-AN", lambda a: f"{a.get('sv', {}).get('av_an', 0):.2f}"),
         ("KV-AG", lambda a: f"{a.get('sv', {}).get('kv_ag', 0):.2f}"),
         ("RV-AG", lambda a: f"{a.get('sv', {}).get('rv_ag', 0):.2f}")])


def lst_uebersicht_pdf(lauf):
    return lauf_uebersicht_pdf(
        lauf, "LSt-Übersicht",
        [("Mitarbeiter", lambda a: a.get("name", "")),
         ("Brutto", lambda a: f"{a['brutto']:.2f}"),
         ("Lohnsteuer", lambda a: f"{a.get('steuer', {}).get('lohnsteuer', 0):.2f}"),
         ("Soli", lambda a: f"{a.get('steuer', {}).get('soli', 0):.2f}"),
         ("KiSt", lambda a: f"{a.get('steuer', {}).get('kirchensteuer', 0):.2f}")])


# ------------------------------------------------- Lohnsteuerbescheinigung
def lohnsteuerbescheinigung_pdf(persnr, jahr, jahreswerte, mitarbeiter=None):
    """Jahres-LSt-Bescheinigung (vereinfacht: Brutto, LSt, Soli, KiSt,
    SV-Beiträge; ohne ELStAM-/Freibetrag-Nachweise)."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table
    styles = _stil()
    m = mitarbeiter or {}
    p = jahreswerte.get("mitarbeiter", {}).get(str(persnr), {})
    zeilen = [
        ["Zeitraum", f"01.01.{jahr} – 31.12.{jahr}"],
        ["Arbeitnehmer", f"{m.get('name', persnr)} ({persnr})"],
        ["Bruttoarbeitslohn", f"{p.get('brutto', 0):.2f} €"],
        ["Einbehaltene Lohnsteuer", f"{p.get('lst', 0):.2f} €"],
        ["Solidaritätszuschlag", f"{p.get('soli', 0):.2f} €"],
        ["Kirchensteuer", f"{p.get('kirche', 0):.2f} €"],
        ["SV-Arbeitnehmerbeiträge", f"{p.get('sv_an', 0):.2f} €"],
    ]
    t = Table(zeilen, colWidths=[80 * mm, 80 * mm])
    t.setStyle(_tabelle_style())
    klein_style = styles["Normal"]
    el = [
        Paragraph(f"<b>Lohnsteuerbescheinigung {jahr} (vereinfacht)</b>",
                  styles["Heading2"]),
        Spacer(1, 6), t, Spacer(1, 8),
        Paragraph("Hinweis: Diese Bescheinigung ersetzt keine amtliche "
                  "Lohnsteuerbescheinigung nach § 41b EStG (Maschinelle "
                  "Übermittlung an die Finanzverwaltung nicht implementiert).",
                  klein_style),
    ]
    return _erzeuge(os.path.join(_ordner(jahr, 1),
                                 f"LSt_Bescheinigung_{persnr}_{jahr}.pdf"), el)


# ------------------------------------------------------------ SEPA-Export
def sepa_ueberweisungsliste_csv(lauf, ausfuehrungstag=None):
    """Zahlungsliste (SEPA-kompatible CSV für Banking-Importe):
    Empfänger, IBAN, BIC, Betrag, VWZ, Ausführungstag."""
    jahr, monat = lauf.get("jahr"), lauf.get("monat")
    d = _ordner(jahr, monat)
    pfad = os.path.join(d, f"Ueberweisungsliste_{jahr}-{monat:02d}.csv")
    mitarbeiter = {m.get("persnr"): m for m in _daten.load_mitarbeiter()}
    zeilen = []
    for a in lauf.get("abrechnungen", []):
        if float(a.get("netto", 0)) <= 0:
            continue
        m = mitarbeiter.get(a["persnr"], {})
        zeilen.append({
            "empfaenger": a.get("name", ""),
            "iban": m.get("iban", ""),
            "bic": m.get("bic", ""),
            "betrag": f"{float(a['netto']):.2f}",
            "waehrung": "EUR",
            "verwendungszweck": f"Gehalt {monat:02d}/{jahr} {a.get('persnr')}",
            "ausfuehrungstag": ausfuehrungstag or "",
        })
    with open(pfad, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["empfaenger", "iban", "bic",
                                          "betrag", "waehrung",
                                          "verwendungszweck",
                                          "ausfuehrungstag"],
                           delimiter=";")
        w.writeheader()
        w.writerows(zeilen)
    return pfad


# ------------------------------------------------- DATEV-LOGN16-Abrechnung
# Originalgetreue Umsetzung des DATEV-Formulars 'Abrechnung der
# Brutto/Netto-Bezüge' (LOGN16): Kopf-Grid (Personal-/Steuer-/SV-Daten,
# 12/13 Felder je Zeile), Brutto-Bezüge als Postenliste mit Einheit/
# Menge/Faktor und St/SV/GB-Flags, Steuer-/SV-Blöcke mit pro-Werk-Flächen,
# Verdienstbescheinigung, Netto-Bezüge/-Abzüge, rechte Summenleiste
# (Gesamt-Brutto, st-/sv-rechtliche Abzüge, Netto-Verdienst,
# Auszahlungsbetrag), Bank-Zeile und Fußnoten.

_S4 = "%.4f"            # 6.5632  -> DATEV-Betrag mit 4 Dezimalen


def _r2(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _d4(v):
    """DATEV-Format: 2.250,00 / 143,91 (deutsch, 2 Dezimalen)."""
    v = float(v or 0)
    s = f"{abs(v):,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return ("-" if v < 0 else "") + s


def _d4k(v):
    """Kumulierter DATEV-Betrag mit 4 Nachkommastellen (6.5632)."""
    v = float(v or 0)
    s = f"{abs(v):,.4f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return ("-" if v < 0 else "") + s.rstrip("0").rstrip(",") \
        if abs(v - int(v)) < 1e-9 else ("-" if v < 0 else "") + s


def _logo_flowable(firma, hoehe_mm=14, max_breite_mm=52):
    """Firmenlogo (base64 im Profil) oder None.

    Das Bild wird IMMER im echten Seitenverhältnis eingebettet: Größe
    = fit in die Box (hoehe_mm × max_breite_mm), niemals gestreckt.
    Ratio-Erkennung über PySide6/QImage (im Projekt immer verfügbar);
    ohne PIL (reportlab-Einbettung) wird bewusst None geliefert, damit
    der PDF-Bau nie am Logo scheitert.
    """
    b64 = (firma or {}).get("logo_b64")
    if not b64:
        return None
    try:
        import PIL  # noqa: F401 — reportlab braucht es zum Einbetten
    except ImportError:
        return None
    try:
        import io
        from reportlab.lib.units import mm
        from reportlab.platypus import Image as RLImage
        data = base64.b64decode(b64)
        # Ratio robust ermitteln: erst QImage, sonst über reportlab-
        # Bildtools, sonst quadratisch (nie verzerrt drucken).
        ratio = None
        try:
            from PySide6.QtGui import QImage
            img = QImage.fromData(data)
            if not img.isNull() and img.height():
                ratio = img.width() / img.height()
        except Exception:
            pass
        if ratio is None:
            try:
                from reportlab.lib.utils import ImageReader
                ir = ImageReader(io.BytesIO(data))
                w, h = ir.getSize()
                if h:
                    ratio = w / h
            except Exception:
                pass
        if ratio is None:
            ratio = 1.0
        breite = max_breite_mm
        hoehe = breite / ratio
        if hoehe > hoehe_mm:                 # Höhe ist begrenzend
            hoehe = hoehe_mm
            breite = hoehe * ratio
        return RLImage(io.BytesIO(data), width=breite * mm,
                       height=hoehe * mm)
    except Exception:
        return None


def _vormonate(a):
    """Alle bereits erledigten Abrechnungen des Abrechnungsmonats-Jahres
    vor dem laufenden Monat (fuer die Jahreskumulation der
    Entgeltbescheinigung, siehe ``abrechnung.jahreswerte``).

    Der Lauf des Abrechnungsmonats wird ausgelassen — seine Abrechnung
    fliesst ueber das uebergebene ``a`` ein. Ohne abgelegte Laeufe
    liefert das [] und der Block zeigt Monatswerte.
    """
    jahr = int(a.get("jahr") or 0)
    monat = int(a.get("monat_nr") or 0)
    if not jahr or not monat:
        return []
    try:
        laeufe = _daten.load_laeufe() or []
    except Exception:                     # Ablage defekt -> Monatswerte
        return []
    out = []
    for l in laeufe:
        if int(l.get("jahr") or 0) != jahr:
            continue
        if str(l.get("id") or "") == f"{jahr}-{monat:02d}":
            continue                      # laufender Monat: doppelt zaehlen
        for ab in l.get("abrechnungen") or []:
            if str(ab.get("persnr")) != str(a.get("persnr")):
                continue
            if int(ab.get("monat_nr") or 0) >= monat:
                continue
            out.append(ab)
    return out


def _vordruckdatum(a, lauf):
    """Datum im Kopf des Vordrucks (neben 'für <Monat> <Jahr>').

    Das ist das Belegdatum der Abrechnung, nicht der Ausdruckstag:
    ein erneuter Ausdruck eines freigegebenen Laufs zeigt weiterhin
    das Datum, zu dem die Abrechnung erstellt wurde — so wie im Muster
    'Dezember 2025' mit dem Belegdatum '22.01.2026'. Ohne hinterlegtes
    Datum (Einzelabruf, Tests) faellt es auf den heutigen Tag zurueck."""
    for quelle in (a, lauf or {}):
        if not isinstance(quelle, dict):
            continue
        for key in ("abrechnungsdatum", "erstellt", "berechnet_am"):
            wert = quelle.get(key)
            if not wert:
                continue
            try:
                return datetime.strptime(str(wert)[:10],
                                         "%Y-%m-%d").strftime("%d.%m.%Y")
            except ValueError:
                continue
    return datetime.now().strftime("%d.%m.%Y")


def datev_abrechnung_pdf(a, mitarbeiter=None, jahr_params=None, firma=None,
                        lauf=None):
    """Lohnabrechnung im DATEV-LOGN16-Layout ('Abrechnung der
    Brutto/Netto-Bezuege').

    Das Layout folgt exakt dem DATEV-Muster ``demo_abrechnung.pdf``:
    jedes Label, jeder Wert, jede Linie und jeder Tick steht auf den
    Koordinaten des Musterbelegs. Dafuer wird direkt auf dem Canvas
    gezeichnet (absolute Positionierung) statt ueber platypus-Tabellen
    — Tabellenbreiten liessen sich nie exakt auf das Vordruckraster
    abbilden.

    Koordinaten des Musters: 596 x 842 pt, y = Oberkante (nach unten);
    X()/Y() rechnen das auf A4 um. Schriften: Helvetica/Helvetica-Bold
    mit waagerechter Stauchung (NAR) fuer die LiberationSansNarrow-
    Schnitte des Musterbelegs, Courier-Bold fuer alle Zahlenwerte.

    Kein DATEV-Logo: an seiner Stelle unten rechts steht das
    Firmenlogo des Mandanten.
    """
    import io as _io

    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas as _canvas

    m = mitarbeiter or {}
    modell = _abrechnung.datev_lauf_fuer(a, m, jahr_params)
    kopf, z = modell["kopf"], modell["zeiten"]
    zeilen, netto_zeilen = modell["zeilen"], modell["netto_zeilen"]
    jahr = modell["jahr"]
    monat = int(a.get("monat_nr") or 0)
    sv = a.get("sv") or {}
    st = a.get("steuer") or {}
    # Jahreskumulation (Entgeltbescheinigung, linke Spalte): SUMME aller
    # Abrechnungen des Jahres bis zum Abrechnungsmonat — die Muster-
    # abrechnung nennt dort Jahreswerte (80.385,60 gegenueber 5.973,80
    # Monat), weil § 107 GewO Jahreswerte verlangt.
    jw = _abrechnung.jahreswerte(a, m, jahr_params, _vormonate(a))

    firma = firma or (_S._load(_S.FIRMEN_PATH, "profiles", []) or [{}])[0]
    c = dict(firma or {})

    pfad = os.path.join(_ordner(jahr, monat),
                        f"Lohn_DATEV_{kopf['personalnr']}_"
                        f"{jahr}-{monat:02d}.pdf")

    # ---------- Formatierer -------------------------------------------
    def _std(v):
        """Stunden/Tage deutsch (z. B. 150 / 1.532,5); leer bei 0."""
        try:
            f = float(v)
        except (TypeError, ValueError):
            return ""
        if not f:
            return ""
        s = f"{abs(f):,.2f}".replace(",", "\u00a7").replace(".", ",") \
            .replace("\u00a7", ".")
        return ("-" if f < 0 else "") + s.rstrip("0").rstrip(",")

    def _dez(v, komma=True):
        """DATEV-Betrag, deutsch, immer 2 Nachkommastellen.

        Ohne ``komma`` entfaellt das Dezimalkomma — im Muster vertritt
        der 2,4-pt-Strich seine Stelle, die Zifferngruppen bleiben
        punktiert (``1.143,26`` -> ``1.14326``).
        """
        try:
            f = float(v or 0)
        except (TypeError, ValueError):
            f = 0.0
        s = f"{abs(f):,.2f}".replace(",", "\u00a7").replace(".", ",") \
            .replace("\u00a7", ".")
        if not komma:
            s = s.replace(",", "")
        return s + ("-" if f < 0 else "")

    def _g(v):
        """Kopfwert als Text: Kuerzel/Datum roh, Zahlen deutsch."""
        if isinstance(v, str):
            return v
        return _std(v)

    def _num_de(v):
        """Numerische Kennung (Faktor/Prozentsatz) deutsch setzen."""
        s = "" if v is None else str(v)
        if not s or "," in s:
            return s
        try:
            float(s)
        except (TypeError, ValueError):
            return s
        return _dez(s)

    # ---------- Koordinaten -------------------------------------------
    PW, PH = 595.276, 841.89                  # A4
    SX, SY = PW / 596.0, PH / 842.0           # Muster: 596 x 842 pt

    def X(v):
        return v * SX

    def Y(v):
        return PH - v * SY

    # Schriftgrade des Musterbelegs
    G, V, M = 6.878438, 9.869062, 4.884688
    NAR = 0.8305        # Liberation Sans Narrow gegenueber Helvetica
    TIT = 0.9817        # LiberationSans-Bold gegenueber Helvetica-Bold
    F_T = "Helvetica-Bold"      # Dokumenttitel
    F_B = "Helvetica-Bold"      # Narrow-Bold (Sektionstitel, Header)
    F_N = "Helvetica"           # Narrow-Regular (Labels)
    F_R = "Helvetica"           # Fusslegenden (Normalschnitt)
    F_C = "Courier-Bold"        # saemtliche Zahlenwerte
    # Das Muster setzt Courier mit 608,098/1000 em Zeichenabstand
    # (Fontbreite 600,098 zuzueglich -8/1000 TJ-Laufweitenkorrektur),
    # reportlab Courier-Bold laeuft mit 600/1000. Ergebnis: Pitch
    # 6,000 pt bei V und 3,000 pt bei M. k gleicht das waagerecht aus.
    KC_V = (600.097656 + 8.0) / 600.0
    KC_M = 3.000 / (0.6 * M)

    cnv = _canvas.Canvas(pfad, pagesize=(PW, PH))
    cnv.setTitle(f"Abrechnung der Brutto/Netto-Bezuege "
                 f"{modell['monat_name']} {jahr}")
    if c.get("name"):
        cnv.setAuthor(str(c.get("name")))
    cnv.setLineJoin(0)
    cnv.setLineCap(0)

    def _t(x, y, s, font, size, k=1.0, rechts=False):
        """Text auf Musterkoordinaten setzen.

        ``x`` = linke Kante (bzw. bei ``rechts=True`` die rechte Kante),
        ``y`` = Grundlinie in Muster-Oberkantenmass, ``k`` staucht die
        Narrow-Schnitte waagerecht.
        """
        s = "" if s is None else str(s)
        if not s:
            return
        b = pdfmetrics.stringWidth(s, font, size)
        if k == 1.0:
            cnv.setFont(font, size)
            cnv.drawString(X(x) - (b if rechts else 0.0), Y(y), s)
            return
        cnv.saveState()
        cnv.scale(k, 1.0)
        cnv.setFont(font, size)
        xx = (X(x) - k * b) / k if rechts else X(x) / k
        cnv.drawString(xx, Y(y), s)
        cnv.restoreState()

    def _h(y, x1, x2, w=0.72):
        cnv.setLineWidth(w * SX)
        cnv.line(X(x1), Y(y), X(x2), Y(y))

    def _v(x, y1, y2, w=0.48):
        cnv.setLineWidth(w * SX)
        cnv.line(X(x), Y(y1), X(x), Y(y2))

    def _ltick(x, y):
        """12-pt-Zellstrich (Spaltengliederung ohne durchgehende Linie)."""
        _v(x, y, y + 12.0)

    def _dtick(x, y):
        """2,4-pt-Dezimaltrenner unter dem Wert."""
        _v(x, y, y + 2.4)

    def _wert(xr, y, v, komma=True):
        """Zahlenwert rechtsbuendig an Demo-``xr``.

        Wie im Muster laeuft das Minuszeichen hinter dem Zahlenkoerper
        nach rechts (positive Werte enden auf ``xr``, negative 6 pt
        weiter). Kuerzel und Kennungen werden unveraendert gesetzt.
        """
        # Nullbeträge bleiben unbedruckt – so wie im Muster
        # (Soli 0,00, KV/PV unbelegt erscheinen dort gar nicht).
        if v in (None, "") or (not isinstance(v, str) and not _r2(v)):
            return
        if isinstance(v, str):
            _t(xr, y, v, F_C, V, k=KC_V, rechts=True)
            return
        s = _dez(v, komma)
        if s.endswith("-"):
            _t(xr, y, s[:-1], F_C, V, k=KC_V, rechts=True)
            _t(xr, y, "-", F_C, V, k=KC_V)
        else:
            _t(xr, y, s, F_C, V, k=KC_V, rechts=True)

    def _tx(x, y, v, rechts=False):
        """Textwert (Kuerzel, Datum, Kennung) in Courier."""
        if v in (None, ""):
            return
        _t(x, y, v, F_C, V, k=KC_V, rechts=rechts)

    def _lbl(x, y, s, fett=False, rechts=False):
        _t(x, y, s, F_B if fett else F_N, G, k=NAR, rechts=rechts)

    def _kuerze(s, n):
        """Spaltenbreite: wie im Muster hart abgeschnitten, ohne
        Auslassungspunkte ('Gesamtb.freiw.Krankenvers')."""
        s = str(s or "")
        return s if len(s) <= n else s[:n]

    def _ddmmyy(v):
        """Datum des Vordrucks ohne Punkte, so wie im Muster
        (``130290`` statt ``13.02.1990``); sonst unveraendert."""
        s = str(v or "").strip()
        if len(s) == 10 and s[4] in "-." and s[7] in "-.":
            return s[8:10] + s[5:7] + s[2:4]          # 1990-02-13
        if len(s) == 10 and s[2] == "." and s[5] == ".":
            return s[:2] + s[3:5] + s[8:10]           # 13.02.1990
        return s

    # ------------------------------------------------------------------
    # 1) Meta-Kopf
    # ------------------------------------------------------------------
    pnr = str(kopf.get("personalnr") or "")
    _tx(423.36, 33.76, "X02")
    _tx(567.36, 33.76, f"129101/40200/{pnr}", rechts=True)
    _lbl(532.56, 44.56, "Blatt:")
    _tx(567.36, 45.76, "1", rechts=True)
    _t(45.12, 45.52, "Abrechnung der Brutto/Netto-Bez\u00fcge",
       F_T, V, k=TIT)
    _tx(243.36, 45.76, f"f\u00fcr {modell['monat_name']} {jahr}")
    _tx(465.36, 45.76, _vordruckdatum(a, lauf))

    # ------------------------------------------------------------------
    # 2) Kopf-Grid (feste Spalten des Vordrucks)
    # ------------------------------------------------------------------
    for xa, xb in ((45.602, 411.602), (423.602, 567.602)):
        _h(48.067, xa, xb, 0.72)
        _h(72.262, xa, xb, 0.48)
        _h(96.262, xa, xb, 0.48)
    for xa, xb in ((327.602, 411.602), (423.602, 567.602)):
        _h(120.262, xa, xb, 0.48)
        _h(144.262, xa, xb, 0.48)
    _h(168.067, 327.602, 567.602, 0.72)

    for y, xs in (
        (48.414, (81.449, 123.449, 135.449, 165.449, 189.449, 225.449,
                  279.449, 327.449, 351.449, 393.449, 459.449, 495.449,
                  531.449)),
        (72.414, (123.449, 303.449, 327.449, 351.449, 381.449, 393.449,
                  459.449, 495.449, 531.449)),
        (96.414, (369.449, 459.449, 495.449, 531.449)),
        (120.411, (399.449, 459.449, 495.449, 531.449)),
    ):
        for x in xs:
            _ltick(x, y)

    for y, xs in (
        (70.012, (93.344, 105.344, 141.344, 177.344, 441.344, 477.344,
                  513.344, 549.344)),
        (94.012, (315.344, 441.344, 477.344, 513.344, 549.344)),
        (118.012, (339.344, 351.344, 381.344, 393.344, 441.344, 477.344,
                   513.344, 549.344)),
        (142.012, (441.344, 477.344, 513.344, 549.344)),
    ):
        for x in xs:
            _dtick(x, y)

    # Labels Zeile 1 (y 56.08) inkl. Fussnoten-Marker
    for x, s in ((45.12, "Personal-Nr."), (84.00, "Geburtsdatum"),
                 (123.84, "StKl"), (136.08, "Faktor"),
                 (166.80, "Ki.Frbtr."), (189.60, "Konfession"),
                 (225.60, "Freibetrag j\u00e4hrl."),
                 (279.60, "Freibetrag mtl."), (327.60, "DBA"),
                 (351.60, "Midijob"), (393.84, "St.-Tg."),
                 (423.12, "VJ Url. üb."), (460.56, "Url. Anspr."),
                 (496.08, "Url.Tg.gen."), (532.56, "Resturlaub")):
        _lbl(x, 56.08, s)
    for x in (271.92, 321.60):
        _t(x, 54.16, "1", F_R, M)

    # Labels Zeile 2 (y 80.08)
    for x, s in ((45.12, "SV-Nummer"), (124.32, "Krankenkasse"),
                 (306.72, "KK %"), (327.60, "PGRS"), (351.60, "BGRS"),
                 (381.84, "Um. SV-Tg."), (423.12, "Anw. Tage"),
                 (461.28, "Urlaub Tage"), (496.08, "Krankh. Tg."),
                 (532.56, "Fehlz. Tage")):
        _lbl(x, 80.08, s)
    _t(323.52, 78.40, "8", F_R, M)

    # Labels Zeile 3 (y 104.08)
    for x, s in ((327.60, "Eintritt"), (370.56, "Austritt"),
                 (423.12, "Anw. Std."), (460.56, "Urlaub Std."),
                 (496.08, "Krankh. Std."), (532.56, "Fehlz. Std.")):
        _lbl(x, 104.08, s)

    # Labels Zeile 4 (y 127.12 / 128.08)
    _lbl(327.60, 127.12, "Steuer-ID")
    _lbl(399.12, 127.12, "MFB")
    _t(411.60, 126.16, "7", F_R, M)
    for x, s in ((460.56, "Zeitlohn Std."), (496.08, "\u00dcberstd."),
                 (532.56, "Bez. Std.")):
        _lbl(x, 128.08, s)

    # Werte (Courier, linksbuendig an der Spaltenkante)
    for x, v in ((45.36, kopf["personalnr"]),
                 (81.36, _ddmmyy(kopf["geburtsdatum"])),
                 (123.36, kopf["stkl"]), (135.36, kopf["faktor"]),
                 (165.36, kopf["kifrbtr"]), (189.36, kopf["konfession"]),
                 (225.36, kopf["freibetrag_jahr"]),
                 (279.36, kopf["freibetrag_mtl"]), (327.36, kopf["dba"]),
                 (351.36, kopf["midijob"]), (393.36, kopf["st_tn"]),
                 (423.36, z["vj_url_ub"]), (459.36, z["url_anspr"]),
                 (495.36, z["url_tg_gen"]), (531.36, z["rest_urlaub"])):
        _tx(x, 69.76, _g(v))

    for x, v in ((45.36, kopf["sv_nr"]), (123.36, kopf["krankenkasse"]),
                 (303.36, kopf["kk_prozent"]), (327.36, kopf["pgers"]),
                 (351.36, kopf["bgrs"]), (381.36, kopf["uml"]),
                 (393.36, kopf["sv_tg"]),
                 (423.36, z["anw_tage"]), (459.36, z["urlaub_tage"]),
                 (495.36, z["krank_tage"]), (531.36, z["fehlt_tage"])):
        _tx(x, 93.76, _g(v))

    for x, v in ((327.36, _ddmmyy(kopf["eintritt"])),
                 (369.36, _ddmmyy(kopf["austritt"])),
                 (423.36, z["anw_std"]), (459.36, z["urlaub_std"]),
                 (495.36, z["krank_std"]), (531.36, z["fehlt_std"])):
        _tx(x, 117.76, _g(v))

    _tx(327.36, 141.76, _g(kopf["steuer_id"]))
    _tx(399.36, 141.76, _g(kopf["mfb"]))
    for x, v in ((459.36, z["zeitlohn_std"]), (495.36, z["ueberstd"]),
                 (531.36, z["bez_std"])):
        _tx(x, 141.76, _g(v))

    # ------------------------------------------------------------------
    # 3) Adressfeld links: Firma (klein), Pers.-Nr.-Block, Anschrift
    # ------------------------------------------------------------------
    strasse = str(c.get("strasse") or "").strip()
    ort = f"{c.get('plz', '')} {c.get('ort', '')}".strip()
    if not strasse and not ort and c.get("adresse_zeilen"):
        teile_f = [str(t).strip() for t in c.get("adresse_zeilen")
                   if str(t).strip()]
        strasse = teile_f[0] if teile_f else ""
        ort = " ".join(teile_f[1:])
    firma_txt = "*".join(t for t in (str(c.get("name") or "").strip(),
                                     strasse, ort) if t)
    # Absenderzeile laeuft im Muster klein ueber der Anschrift
    _t(65.76, 147.04, firma_txt, F_C, M, k=KC_M)

    # Mini-Block B/N | Pers.-Nr. | Betriebsnummer
    for y, x, s in ((162.64, 248.64, "B/N"),
                    (167.68, 143.76, f"*Pers.-Nr. {pnr}*"),
                    (167.68, 248.64, "X02"),
                    (172.72, 248.64, "40200")):
        _t(x, y, s, F_C, 6.0)

    # Anschrift des Arbeitnehmers (hochstens zwei Zeilen)
    adr = str(m.get("adresse") or "").replace("\r", "")
    teile = [t.strip() for t in adr.split("\n") if t.strip()]
    if len(teile) == 1 and ", " in teile[0]:
        teile = [t.strip() for t in teile[0].split(", ")]
    _tx(65.76, 213.04, m.get("name") or "")
    _tx(65.76, 221.92, teile[0] if teile else "")
    _tx(65.76, 231.04, ", ".join(teile[1:]) if len(teile) > 1 else "")

    # ------------------------------------------------------------------
    # 4) Hinweise zur Abrechnung (rechts)
    # ------------------------------------------------------------------
    _lbl(327.12, 164.32, "Hinweise zur Abrechnung", fett=True)
    _tx(327.36, 177.76, "W\u00f6ch.Arb.Zt.")
    _tx(405.36, 177.76, _dez(m.get("wochenstunden") or 40))
    # 'Std.lohn' = Stundenlohn 1 (Basis-Stundensatz der Stammdaten;
    # Stundenlohn 2/3 waeren permanente Stundenzulagen). Ohne
    # erzwungene Nachkommastellen, so wie das DATEV-Muster ('1').
    _tx(453.36, 177.76, "Std.lohn")
    _tx(507.36, 177.76, _std(m.get("satz")))
    _tx(327.36, 201.52, "-")
    _tx(339.36, 201.52, "LSt-Jahresausgl.:")
    _tx(327.36, 213.52, "-")
    _tx(339.36, 213.52, "Beson.Pau. \u00a740 Abs 2 EStG")

    # ------------------------------------------------------------------
    # 5) Rechte Summenleiste: Linien + senkrechter Trenner
    # ------------------------------------------------------------------
    for y in (288.067, 456.068, 480.068, 528.068, 576.068, 599.963,
              743.963, 768.069):
        _h(y, 489.602, 567.602, 0.72)
    _v(483.254, 288.114, 768.713, 0.72)

    # ------------------------------------------------------------------
    # 6) Brutto-Bezuege
    # ------------------------------------------------------------------
    _lbl(45.12, 284.32, "Brutto-Bez\u00fcge", fett=True)
    _h(288.067, 45.602, 483.602, 0.72)
    _h(480.068, 45.602, 483.602, 0.72)
    for x in (75.449, 261.449, 333.449, 387.449, 429.449, 447.449,
              465.449):
        _ltick(x, 288.411)

    for x, s in ((45.12, "Lohnart"), (76.56, "Bezeichnung"),
                 (262.56, "Einheit"), (309.60, "Menge"),
                 (364.80, "Faktor"), (388.56, "Prozentsatz"),
                 (430.56, "St"), (448.56, "SV"), (466.56, "GB")):
        _lbl(x, 296.08, s)
    _lbl(561.13, 296.08, "Betrag", fett=True, rechts=True)
    for x, s in ((283.92, "2"), (327.84, "3"), (381.84, "3"),
                 (436.56, "4"), (455.76, "4"), (474.72, "5")):
        _t(x, 294.16, s, F_R, M)

    for i, zeile in enumerate(zeilen[:14]):
        y = 309.52 + 12.0 * i
        faktor = zeile.get("faktor", "") or ""
        proz = faktor if faktor and zeile.get("lnr") == "024" else ""
        menge = zeile.get("menge", "")
        # Menge und Faktor stehen im Muster rechtsbuendig an der
        # rechten Zellkante (Tick 333.449 / 387.449 minus 6,09)
        _tx(45.36, y, zeile["lnr"])
        _tx(75.36, y, _kuerze(zeile["titel"], 31))
        _tx(261.36, y, zeile.get("einheit", ""))
        _tx(327.36, y, _dez(menge) if menge != "" else "", rechts=True)
        _tx(381.36, y, _num_de(faktor), rechts=True)
        _tx(387.36, y, _num_de(proz))
        _tx(429.36, y, zeile.get("st", ""))
        _tx(447.36, y, zeile.get("sv", ""))
        _tx(465.36, y, zeile.get("gb", ""))
        _wert(561.36, y, zeile["betrag"])

    _lbl(561.13, 464.08, "Gesamt-Brutto", fett=True, rechts=True)
    _wert(561.36, 477.28, modell["gesamt_brutto"])

    # ------------------------------------------------------------------
    # 7) Steuer
    # ------------------------------------------------------------------
    _lbl(45.12, 476.32, "Steuer/Sozialversicherung", fett=True)
    for x in (57.449, 135.449, 213.449, 285.449, 357.449):
        _ltick(x, 480.412)
    for x, s in ((45.12, "St"), (92.16, "Steuer-Brutto"),
                 (175.92, "Lohnsteuer"), (240.48, "Kirchensteuer"),
                 (295.44, "Solidarit\u00e4tszuschlag")):
        _lbl(x, 488.08, s, fett=True)
    _t(51.12, 486.16, "4", F_R, M)
    _lbl(561.13, 488.08, "Steuerrechtliche Abz\u00fcge", fett=True,
         rechts=True)

    _wert(51.36, 501.28, modell["st_status"])
    st_ticks = (117.344, 195.344, 267.344, 339.344)
    for tx, v in zip(st_ticks,
                     (modell["steuer_brutto"], st.get("lohnsteuer", 0),
                      st.get("kirchensteuer", 0), st.get("soli", 0))):
        _wert(tx + 12.016, 501.28, v, komma=False)
    for tx in st_ticks:
        for k in range(3):
            _dtick(tx, 502.013 + 12.0 * k)
    lst_summe = (_r2(st.get("lohnsteuer", 0)) + _r2(st.get("soli", 0))
                 + _r2(st.get("kirchensteuer", 0)))
    _wert(561.36, 501.28, lst_summe)
    _h(528.263, 45.602, 483.602, 0.48)

    # ------------------------------------------------------------------
    # 8) Sozialversicherung
    # ------------------------------------------------------------------
    for x in (57.449, 111.449, 165.449, 219.449, 273.449, 327.449,
              381.449, 429.449):
        _ltick(x, 528.412)
    for x, s in ((45.12, "SV"), (78.00, "KV-Brutto"), (132.00, "RV-Brutto"),
                 (186.00, "AV-Brutto"), (240.48, "PV-Brutto"),
                 (291.60, "KV-Beitrag"), (345.60, "RV-Beitrag"),
                 (393.60, "AV-Beitrag"), (447.84, "PV-Beitrag")):
        _lbl(x, 536.08, s, fett=True)
    _t(52.56, 534.16, "4", F_R, M)
    _t(477.36, 534.16, "6", F_R, M)
    _lbl(561.13, 536.08, "SV-rechtliche Abz\u00fcge", fett=True,
         rechts=True)

    sv_kv = sv.get("bemessung_kv_pv")
    if sv_kv is None:
        sv_kv = modell["sv_brutto"]
    sv_rv = sv.get("bemessung_rv_av")
    if sv_rv is None:
        sv_rv = modell["sv_brutto"]
    _wert(51.36, 549.04, modell["sv_status"])
    sv_ticks = (93.344, 147.344, 201.344, 255.344, 309.344, 363.344,
                411.344, 465.344)
    for tx, v in zip(sv_ticks,
                     (sv_kv, sv_rv, sv_rv, sv_kv, sv.get("kv_an", 0),
                      sv.get("rv_an", 0), sv.get("av_an", 0),
                      sv.get("pv_an", 0))):
        _wert(tx + 12.016, 549.04, v, komma=False)
    for tx in sv_ticks:
        for k in range(3):
            _dtick(tx, 550.013 + 12.0 * k)
    # PV-Kennung (E / 1-5) links in der PV-Beitrag-Zelle
    _tx(429.36, 549.04, kopf.get("pv_marker"))
    _wert(561.36, 549.04, _r2(sv.get("sv_an", 0)))
    _h(576.068, 45.602, 483.602, 0.72)

    # ------------------------------------------------------------------
    # 9) Verdienstbescheinigung | Netto-Bezuege/Netto-Abzuege
    # ------------------------------------------------------------------
    _lbl(45.12, 596.32, "Verdienstbescheinigung", fett=True)
    _lbl(297.12, 596.32, "Netto-Bez\u00fcge/Netto-Abz\u00fcge", fett=True)
    _h(599.963, 45.602, 285.602, 0.72)
    _h(599.963, 297.602, 483.602, 0.72)
    _h(599.963, 489.602, 567.602, 0.72)
    _v(171.449, 600.412, 720.412)
    _v(327.449, 600.412, 612.412)

    verdienst_links = [
        ("Gesamt-Brutto", jw["gesamt_brutto"]),
        ("Steuer-Brutto", jw["steuer_brutto"]),
        ("Lohnsteuer", jw["lohnsteuer"]),
        ("Kirchensteuer", jw["kirchensteuer"]),
        ("Solidarit\u00e4tszuschlag", jw["soli"]),
        ("Steuerfreie Bez\u00fcge", jw["sonstb"]),
        ("P. verst. Zuk.sich.", jw["p_verst_zuk_sich"]),
        ("", ""),
        ("Pf\u00e4ndung Rest", jw["pfand_rest"]),
        ("Darlehen Rest", jw["darlehen_rest"]),
    ]
    verdienst_rechts = [
        ("SV-Brutto", jw["sv_brutto"]),
        ("KV-Beitrag", jw["kv_an"]),
        ("RV-Beitrag", jw["rv_an"]),
        ("AV-Beitrag", jw["av_an"]),
        ("PV-Beitrag", jw["pv_an"]),
        ("VWL gesamt", jw["vwl"]),
        ("Kug-Auszahlung", jw["kug_auszahlung"]),
        ("", ""), ("", ""), ("", ""),
    ]
    for i in range(10):
        y = 609.04 + 12.0 * i
        lbl_l, val_l = verdienst_links[i]
        lbl_r, val_r = verdienst_rechts[i]
        _lbl(45.12, y, lbl_l)
        _wert(165.36, y, val_l, komma=False)
        _dtick(153.344, y + 0.974)
        _lbl(172.56, y, lbl_r)
        _wert(279.36, y, val_r, komma=False)
        _dtick(267.344, y + 0.974)
    _h(720.369, 45.602, 285.602, 0.48)

    # Netto-Block
    _lbl(297.12, 608.08, "Lohnart")
    _lbl(328.56, 608.08, "Bezeichnung")
    _lbl(561.13, 608.08, "Betrag", fett=True, rechts=True)
    for i, nz in enumerate(netto_zeilen[:10]):
        y = 621.04 + 12.0 * i
        _wert(321.36, y, nz["lnr"])
        _tx(327.36, y, _kuerze(nz["titel"], 25))
        _wert(561.36, y, -_r2(nz["betrag"]))

    # ------------------------------------------------------------------
    # 10) Untere Reihe: Bank/Konto, AG-Kosten, Auszahlungsbetrag
    # ------------------------------------------------------------------
    _h(744.264, 45.602, 285.602, 0.48)
    _h(744.264, 297.602, 483.602, 0.48)
    _h(768.366, 45.602, 483.898, 0.48)
    for x in (351.449, 405.449):
        _ltick(x, 744.412)

    _lbl(45.12, 752.80, "Bank")
    iban = str(m.get("iban") or "").replace(" ", "")
    iban_fmt = " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))
    _tx(69.36, 752.80, m.get("bank") or "")
    _lbl(45.12, 764.80, "Konto")
    _tx(69.36, 764.80, iban_fmt)

    for x, s in ((311.04, "SV-AG-Anteil"), (358.32, "Zus. AG-Kosten"),
                 (440.16, "Gesamtkosten")):
        _lbl(x, 752.08, s)
    ag_gesamt = _r2(a.get("ag_kosten", 0))
    for tx, v in ((333.344, sv.get("sv_ag", 0)),
                  (387.344, ag_gesamt - _r2(sv.get("sv_ag", 0))),
                  (465.344, ag_gesamt)):
        _wert(tx + 12.016, 764.80, v, komma=False)
        _dtick(tx, 766.014)

    # Netto-Verdienst = Gesamt-Brutto abzueglich Steuer/SV (der
    # Betrag vor den Netto-Abzuegen), Auszahlungsbetrag = Rest.
    sum_abz = round(sum(_r2(nz["betrag"]) for nz in netto_zeilen), 2)
    netto_verdienst = round(_r2(a.get("netto")) + sum_abz, 2)
    auszahlung = round(netto_verdienst - sum_abz, 2)
    _lbl(561.13, 584.08, "Netto-Verdienst", fett=True, rechts=True)
    _wert(561.36, 597.04, netto_verdienst)
    _lbl(561.13, 752.08, "Auszahlungsbetrag", fett=True, rechts=True)
    _wert(561.36, 764.80, auszahlung)

    # ------------------------------------------------------------------
    # 11) Fusslegenden + Hinweiszeile
    # ------------------------------------------------------------------
    legenden = (
        (45.12, 49.68, (
            (772.72, "1"), (774.40, "H = Hinzurechnungsbetrag"),
            (778.72, "2"),
            (780.40, "Std = Stunden, T = Tage, Km = Kilometer, "
                     "St = St\u00fcck"),
            (786.40, "EUR = Euro, Tsd = Tausend Euro, Mio = Million Euro"),
            (790.72, "3"),
            (792.40, "Gegebenenfalls Netto-Lohn/Netto-Stundenlohn"),
        )),
        (202.56, 207.12, (
            (772.72, "4"),
            (774.40, "L = Laufender Bezug, S = Sonstiger Bezug, F = Frei,"),
            (780.40, "E = Einmalbezug, P = Pauschalierung, A = Abfindung,"),
            (786.40, "M = mehrj\u00e4hriger Bezug, N = Nachberechnung"),
            (792.40, "V = Vorjahr, W = Entgeltguthaben"),
        )),
        (351.12, 355.68, (
            (772.72, "5"),
            (775.12, "J = Bestandteil des Gesamt-Bruttos"),
            (778.72, "6"),
            (781.12, "Z = Einschl. Beitragszuschlag zur PV f\u00fcr "
                     "Kinderlose,"),
            (787.12, "E = Elterneigenschaft nachgewiesen, "
                     "1-5 = Anzahl Kinder f\u00fcr PV"),
            (790.72, "7"),
            (793.12, "MFB = Mehrfachbesch\u00e4ftigung"),
            (796.72, "8"),
            (799.12, "Ma\u00dfgeblicher Beitragssatz zur KV inkl. "
                     "Zusatzbeitrag"),
        )),
    )
    for x_num, x_txt, zeilen_legende in legenden:
        for y, s in zeilen_legende:
            _t(x_num if len(s) == 1 else x_txt, y, s, F_R, M)

    _t(45.12, 803.44,
       "- Dies ist eine Entgeltbescheinigung nach \u00a7 108 Abs. 3 "
       "Satz 1 der Gewerbeordnung -", F_R, M)
    _t(45.12, 812.56, "Form.-Nr. LNGN16", F_R, M)

    # ------------------------------------------------------------------
    # 12) Mandantenlogo (Platz des DATEV-Schriftzugs unten rechts)
    # ------------------------------------------------------------------
    b64 = c.get("logo_b64")
    if b64:
        try:
            data = base64.b64decode(b64)
            ir = ImageReader(_io.BytesIO(data))
            iw, ih = ir.getSize()
            if iw and ih:
                bw = X(566.593) - X(538.695)
                bh = Y(775.82) - Y(803.42)
                s = min(bw / iw, bh / ih)
                w, h = iw * s, ih * s
                x0 = X(538.695) + (bw - w) / 2.0
                y0 = Y(803.42) + (bh - h) / 2.0
                cnv.drawImage(ir, x0, y0, width=w, height=h, mask="auto")
        except Exception:      # Logo nie als Haerter fuer den Druck
            pass

    # ------------------------------------------------------------------
    # 13) Falz-/Lochmarken im linken Seitenrand (DIN 5008)
    #     105 mm / 148,5 mm / 210 mm von der Blattoberkante, 3,88 mm
    #     vom linken Rand; die Lochmarke doppelt so lang wie die
    #     beiden Falzmarken. Steht so im Musterbeleg.
    # ------------------------------------------------------------------
    for _my, _mx2 in ((298.056, 18.000), (421.056, 25.004),
                      (595.060, 18.000)):
        _h(_my, 10.996, _mx2, 0.5)

    cnv.save()
    return pfad


def _open_file(self, pfad):  # pragma: no cover - Kompatibilität
    raise NotImplementedError
