"""Bon-Designer — wiederverwendbares Widget (Element-Editor für den
Kassenbondruck eines Belegtyps).

Das Design wird PRO TYP gespeichert (core.storage KASSE_PATH
'bon_designs'); der Bon-Druck zu einem Beleg nutzt damit das Design
seines Typs (services.druck_service.print_bon_for_record), ohne dass
der Bondruck-Tab geöffnet werden muss.

Ziel-Typen: Dokumenttypen (dokumenttypen.json) UND Auftragsarten
(auftragstypen.json) — der Beleg eines Auftrags trägt als 'typ'
weiterhin den Dokumenttyp, über 'auftragsart' ist aber auch je Art ein
eigener Bondruck wählbar (druck_service löst die Auftragsart auf).

Eingebaut in:
- Dokumenttypen-Editor → Tab 'Bon-Druck' (Ziel vorbefüllt = Typ)
- Auftragstypen-Editor → Tab 'Bon-Druck' (Ziel vorbefüllt = Art)
- Tab 'Dokumente → Design & Vorlagen' (freie Zielwahl)
"""
from ui.bon_designer_liste import designer_liste_aktualisieren
from PySide6.QtCore import Qt, QTimer, QEvent, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QGroupBox, QLabel, QComboBox, QPushButton,
                               QListWidget, QLineEdit,
                               QPlainTextEdit, QMessageBox, QCheckBox, QScrollArea,
    QGridLayout, QSplitter, QSizePolicy)

from datetime import datetime

from core import storage as _storage
from bon.metrics import max_chars, amount_line, wrap_text, fit_header_font
from bon.auto_format import automatische_elemente, bon_text

from bon.qr_images import qr_zu_tempdatei as _qr_zu_tempdatei

_DESIGN_KEY = "bon_designs"

#: Element-Typen, die Trennlinien ober-/unterhalb unterstützen
RAHMEN_TYPEN = frozenset({
    "positionen", "steuern", "zahlung", "girocode", "kunde", "gruppe",
    "splits", "bar_info", "trinkgeld", "tse", "karte", "bewirtung",
    "gutschein", "datum", "footer", "text", "amount", "firma", "titel",
    "belegdaten", "storno_ref"})

#: Blöcke mit eingebauter Trennlinie oben (Standard linie_vor=True)
LINIE_VOR_STANDARD = frozenset({"steuern", "karte", "tse", "gutschein"})



def bon_design_laden(typ):
    """Gespeichertes Bon-Design des Typs ({} = keins)."""
    return (_storage._load(_storage.KASSE_PATH, _DESIGN_KEY, {})
            or {}).get(typ) or {}


def _elemente_normalisieren(els):
    """Altbestand ergänzen: Firma, Titel und Belegdaten waren früher
    automatisch gedruckte Blöcke — als Elemente nachrüsten, damit der
    Bon gleich aussieht und alles in der Liste steuert wird. Neueren
    Designs (v=2) wird nichts hinzugefügt — dort gilt: Liste = Bon."""
    erg = list(els or [])
    typen = {e.get("typ") for e in erg}
    if "firma" not in typen:
        i = 0
        while i < len(erg) and erg[i].get("typ") == "logo":
            i += 1                        # Logo bleibt vor dem Firmenkopf
        erg.insert(i, {"typ": "firma"})
        typen.add("firma")
    if "titel" not in typen:
        idx = next((i for i, e in enumerate(erg)
                    if e.get("typ") == "firma"), len(erg) - 1)
        erg.insert(idx + 1, {"typ": "titel", "size": 3, "align": "mitte"})
        typen.add("titel")
    if "belegdaten" not in typen:
        idx = next((i for i, e in enumerate(erg)
                    if e.get("typ") == "titel"), len(erg) - 1)
        erg.insert(idx + 1, {"typ": "belegdaten"})
    return erg


def _ist_altstandard(els):
    """True, wenn das Design noch ein unverändertes Startbeispiel ist
    (nach BELEG-Filter) — dann gilt für Kassenbons weiter das
    vollständige POS-Bonlayout statt des Beispiels."""
    sig = [(e.get("typ"), (e.get("text") or "") if e.get("typ") == "text"
            else "") for e in els]
    return sig in (
        [("line", ""), ("positionen", ""), ("spacer", ""),
         ("text", "Vielen Dank!"), ("line", "")],
        [("positionen", ""), ("spacer", ""),
         ("text", "Vielen Dank!")])


def design_fuer_record(rec):
    """Passendes Bon-Design für einen Beleg-Record suchen.

    Reihenfolge: Auftragsart des Belegs (falls gesetzt) zuerst, dann der
    Dokumenttyp. Rückgabe: (design, zielname) — ({}, None) ohne Design.

    Kassenbons nutzen das vollständige POS-Bonlayout (TSE, Kartenzahlung,
    Splits, Girocode …), solange kein eigenes Design gepflegt wurde —
    das alte Startbeispiel zählt nicht als eigenes Design.
    """
    typ = (rec.get("typ") or "").strip()
    from core.pos_quittung import ist_pos_bon
    if ist_pos_bon(rec):
        # Die neue Quittung übernimmt beim Umstieg auch ein früheres
        # individuelles Kassenbon-Design. Ohne Design gilt das POS-Layout.
        for ziel in ("Quittung", "Kassenbon") if typ == "Quittung" else (typ,):
            d = design_bereinigen(bon_design_laden(ziel))
            els = d.get("designer") or []
            if els and not _ist_altstandard(els):
                return d, ziel
        return {}, None
    art = (rec.get("auftragsart") or "").strip()
    if art:
        d = design_bereinigen(bon_design_laden(art))
        if d.get("designer"):
            return d, art
    typ = (rec.get("typ") or "").strip()
    if typ:
        d = design_bereinigen(bon_design_laden(typ))
        if d.get("designer"):
            return d, typ
        if typ == "Reisekostenabrechnung":
            from core.doktypen import doktyp
            return {"v": 2, "designer": automatische_elemente(typ, doktyp(typ))}, typ
    return {}, None


def bon_design_speichern(typ, design):
    """Bon-Design des Typs ablegen."""
    if not typ:
        return
    v = _storage._load(_storage.KASSE_PATH, _DESIGN_KEY, {})
    v[typ] = design
    _storage._save(_storage.KASSE_PATH, _DESIGN_KEY, v)


def bon_design_entfernen(typ):
    v = _storage._load(_storage.KASSE_PATH, _DESIGN_KEY, {})
    if typ in v:
        del v[typ]
        _storage._save(_storage.KASSE_PATH, _DESIGN_KEY, v)


def design_bereinigen(design):
    """Alte Platzhalter aus gespeicherten Designs entfernen.

    Früher enthielt das Startdesign den Text 'BELEG' als Titel — dieser
    wird jetzt (Typ-Titel im Beleg-Kopf) automatisch gedruckt und würde
    doppelt erscheinen. Filter läuft beim Laden UND beim Druck, damit
    auch Altbestände ohne Neu-Speichern korrekt aussehen.
    """
    els = design.get("designer") or []
    bereinigt = [e for e in els
                 if not (e.get("typ") == "text"
                         and (e.get("text") or "").strip().upper() == "BELEG")]
    if len(bereinigt) != len(els):
        design = dict(design, designer=bereinigt)
    return design


def alle_bon_ziele():
    """Alle möglichen Bon-Ziele: aktive Dokumenttypen + Auftragsarten
    (Auftragsarten mit Suffix '– Auftrag' im Anzeige-Label)."""
    ziele = []
    try:
        from core.doktypen import load_doktypen, ist_aktiv
        ziele += [n for n in sorted(load_doktypen()) if ist_aktiv(n)]
    except Exception:
        pass
    try:
        from core.auftragstypen import load_auftragstypen
        from settings import load_settings
        arten = (load_settings().get("auftragsarten")
                 or list(load_auftragstypen()))
        for art in arten:
            if art not in ziele:
                ziele.append(art)
    except Exception:
        pass
    return ziele


def instruktionen_fuer_record(rec, company, design, bon_nr=None):
    """Druck-Instruktionen aus gespeichertem Bon-Design + Belegdaten.

    rec = Beleg-Record (items werden im 'positionen'-Element gedruckt),
    company = Firmen-Dict (Logo), design = Dict mit 'designer'-Liste.
    Rückgabe: Instruktionsliste für build_custom_bon_bytes.

    Der Bon zeigt GENAU die Elemente des Designs („Liste = Bon“):
    Firmenkopf, Titel und Belegdaten sind eigene Element-Typen. Alte
    Designs ohne diese Elemente werden beim Druck ergänzt (wie bisher
    gedruckt), Designs mit v=2 werden 1:1 übernommen. Im Fuß erscheinen
    GESAMT, Zahlungsblock und Girocode automatisch, wenn die
    entsprechenden Block-Elemente fehlen (keine Trennlinien dazwischen —
    Trennlinien steuern die Elemente selbst).
    """
    instr = []
    items = rec.get("items") or []
    preise_anzeigen = rec.get("_preise_anzeigen", True)
    design = design_bereinigen(design)
    elemente = list(design.get("designer") or [])
    if not design.get("v"):
        elemente = _elemente_normalisieren(elemente)
    kasse_info = rec.get("kasse") or {}
    hat_steuern = any(e.get("typ") == "steuern" for e in elemente)
    hat_zahlung = any(e.get("typ") == "zahlung" for e in elemente)
    hat_girocode = any(e.get("typ") == "girocode" for e in elemente)

    # ---- Design-Elemente in gespeicherter Reihenfolge ----
    # Auto-Blöcke (wie im POS-Bon) werden aus den Belegdaten gefüllt.
    # Jedes Element unterstützt: size (Schriftgröße), linie_vor/linie_nach
    # (Trennlinien) und beim TSE-Block als_qr (Daten als QR-Code).
    from bon.layout import (zahlung_text_lines, kunde_lines, gruppe_lines,
                            splits_lines, kassen_zusatz_lines,
                            trinkgeld_lines, karten_block_lines, tse_lines,
                            bewirtung_lines, bon_positionen)
    from core.berechnung import compute_tax_breakdown

    def texts(zeilen, font=1):
        for z in zeilen:
            for part in wrap_text(str(z), font):
                instr.append(("text", part, font))

    def block_a(el, zeilen, font=1):
        """Texte eines Blocks mit dessen Element-Ausrichtung
        (links/mitte/rechts — im Bon-Designer je Block einstellbar,
        Punkt 4: Überschriften zentriert ja/nein)."""
        align = (el or {}).get("align", "links")
        if align not in ("mitte", "rechts"):
            return texts(zeilen, font)
        for z in zeilen:
            for part in wrap_text(str(z), font):
                instr.append(("text", part.strip(), font, align))

    def rahmen(el, fn):
        """Element mit optionalen Trennlinien ober-/unterhalb drucken."""
        t = el.get("typ", "text")
        if el.get("linie_vor", t in LINIE_VOR_STANDARD):
            instr.extend([("spacer", 6), ("line",), ("spacer", 6)])
        fn()
        if el.get("linie_nach"):
            instr.extend([("spacer", 6), ("line",), ("spacer", 6)])

    for el in elemente:
        t = el.get("typ", "text")
        size = max(1, min(3, int(el.get("size", 1) or 1)))
        if t == "firma":
            def _firma():
                nm = (company or {}).get("name", "")
                align = el.get("align", "links")

                def _zeile(txt, font):
                    for part in wrap_text(txt, font):
                        instr.append(("text", part.strip() if align != "links" else part,
                                      font, align))
                if nm:
                    from bon.metrics import fit_header_font
                    _zeile(nm, fit_header_font(nm))
                for z in (company or {}).get("adresse_zeilen", []) or []:
                    _zeile(z, size)
            rahmen(el, _firma)
        elif t == "titel":
            def _titel():
                # Editierbarer Titel: eigener Text (Platzhalter {typ} =
                # Dokumenttyp) oder automatisch der Typ-Titel.
                roh = (el.get("text") or "").strip()
                if roh:
                    try:
                        typ_name = (doktyp(rec.get("typ", "")).get(
                            "pdf_titel") or rec.get("typ", "")).upper()
                    except Exception:
                        typ_name = (rec.get("typ", "") or "").upper()
                    roh = roh.replace("{typ}", typ_name)
                else:
                    try:
                        from core.doktypen import doktyp
                        roh = (doktyp(rec.get("typ", "")).get("pdf_titel")
                               or rec.get("typ", "")).upper()
                    except Exception:  # noqa: E722
                        roh = (rec.get("typ", "") or "").upper()
                if roh:
                    for part in wrap_text(f"*** {roh} ***", size):
                        align = el.get("align", "mitte")
                        instr.append(("text", part.strip() if align != "links" else part,
                                      size, align))
            rahmen(el, _titel)
        elif t == "belegdaten":
            def _belegdaten():
                kennung = []
                if bon_nr or rec.get("rechnungsnummer"):
                    kennung.append(f"Beleg-Nr.: "
                                   f"{bon_nr or rec.get('rechnungsnummer')}")
                if rec.get("bestellnr"):
                    kennung.append(f"Bestellung: {rec['bestellnr']}")
                kn = (rec.get("kundennr")
                      or (rec.get("empfaenger") or {}).get("kundennr"))
                if kn:
                    kennung.append(f"Kundennr: {kn}")
                if rec.get("datum"):
                    kennung.append(
                        f"Datum: {rec['datum']}"
                        + (f"  {rec['uhrzeit']}" if rec.get("uhrzeit")
                           else ""))
                align = el.get("align", "links")
                for z in kennung:
                    for part in wrap_text(z, size):
                        instr.append(("text", part.strip() if align != "links" else part,
                                      size, align))
            rahmen(el, _belegdaten)
        elif t == "storno_ref":
            # Rechnungsbezug auf Storno-Bons: 'Storno zu Rechnung R-XXXX'
            # (+ optional Bestellnr/Kunde). Auf normalen Belegen leer.
            def _storno_ref():
                orig = rec.get("storno_fuer") or ""
                if not orig:
                    return
                roh = (el.get("text") or "Storno zu Rechnung {nr}")
                zeile = roh.replace("{nr}", orig) \
                    .replace("{typ}", str(rec.get("typ", "")).upper())
                for part in wrap_text(zeile, size):
                    align = el.get("align", "links")
                    instr.append(("text", part.strip() if align != "links" else part,
                                  size, align))
                bestell = rec.get("bestellnr")
                if bestell and el.get("mit_bestellung"):
                    texts([f"Bestellung: {bestell}"], size)
            rahmen(el, _storno_ref)
        elif t == "text":
            align = el.get("align", "links")
            for part in wrap_text(bon_text(el.get("text", ""), rec), size):
                instr.append(("text", part.strip() if align != "links" else part,
                              size, align))
        elif t == "amount":
            instr.append(("text", amount_line(bon_text(el.get("label", ""), rec),
                                              bon_text(el.get("text", ""), rec), size),
                          size))
        elif t == "line":
            instr.extend([("spacer", 6), ("line",), ("spacer", 14)])
        elif t == "spacer":
            instr.append(("spacer", 22))
        elif t == "qr":
            p = _qr_zu_tempdatei(el.get("text", ""))
            if p:
                instr.append(("spacer", 8))
                instr.append(("image", p, 0.5, False))
        elif t == "logo":
            lp = (company or {}).get("logo_path")
            if lp:
                instr.append(("image", lp, 0.6, True))
        elif t == "grafik":
            p = el.get("pfad") or el.get("text")
            if p:
                instr.append(("image", p, 0.6, True))
        elif t == "positionen":
            def _pos():
                for it in bon_positionen(items):
                    name = it.get("name", "")
                    if str(it.get("text", "")) == "Freitext" or not name:
                        name = it.get("beschreibung", "")
                    instr.append(("text", name, size))
                    menge = it.get("menge", 1)
                    preis = float(it.get("preis", 0) or 0)
                    if preise_anzeigen:
                        instr.append(("text", amount_line(
                            f"  {menge:g} x {preis:.2f} "
                            f"({float(it.get('mwst', 0) or 0):.0f}%)",
                            f"{menge * preis:.2f} EUR", size), size))
                    else:
                        instr.append(("text", f"  Menge: {menge:g}", size))
            rahmen(el, _pos)
        elif t == "steuern":
            if preise_anzeigen and items:
                def _st():
                    bd = compute_tax_breakdown(items)
                    for b in bd:
                        block_a(el, [amount_line(
                            f"MwSt {b['rate']:.0f}%: {b['netto']:.2f}"
                            f"+{b['mwst']:.2f}", f"{b['brutto']:.2f} EUR",
                            size)], size)
                    gesamt = sum(b["brutto"] for b in bd)
                    g_font = max(size, 3)
                    block_a(el, [amount_line("GESAMT:",
                                             f"{gesamt:.2f} EUR",
                                             g_font)], g_font)
                rahmen(el, _st)
        elif t == "zahlung":
            rahmen(el, lambda: block_a(
                el, zahlung_text_lines(rec.get("zahlung")), size))
        elif t == "girocode":
            def _qr():
                qr_pfad = None
                try:
                    from core.girocode import girocode_for_record
                    qr_pfad, _prim = girocode_for_record(rec)
                except Exception:
                    qr_pfad = None
                if qr_pfad:
                    instr.append(("spacer", 8))
                    block_a(el, ["Bezahlen per Banking-App (Girocode):"],
                            size)
                    instr.append(("image", qr_pfad, 0.5, False))
            rahmen(el, _qr)
        elif t == "kunde":
            def _kd():
                kunde = kunde_lines(kasse_info)
                if not kunde and (rec.get("empfaenger") or {}).get("name"):
                    kunde = [f"Kunde: {rec['empfaenger']['name']}"]
                block_a(el, kunde, size)
            rahmen(el, _kd)
        elif t == "gruppe":
            rahmen(el, lambda: block_a(el, gruppe_lines(kasse_info), size))
        elif t == "splits":
            rahmen(el, lambda: block_a(el, splits_lines(kasse_info), size))
        elif t == "bar_info":
            rahmen(el, lambda: block_a(
                el, kassen_zusatz_lines(kasse_info), size))
        elif t == "trinkgeld":
            rahmen(el, lambda: block_a(
                el, trinkgeld_lines(kasse_info), size))
        elif t == "karte":
            kb = karten_block_lines(kasse_info)
            if kb:
                # Kopf- und Abschlusszeilen sind editierbar: 'text' =
                # Kopfzeile (leer = keine), 'label' = Abschlusszeilen
                # (mehrzeilig, leer = keine). Ohne diese Schlüssel gilt
                # der bisherige Standard (Kopfzeile groß + Standard-Schluss).
                kopf = el.get("text")
                schluss = el.get("label")
                def _kt():
                    daten = kb[1:-2]                    # Kartenzahlung … Betrag
                    if kopf is None:
                        texts([kb[0]], 3)               # Alt-Verhalten
                    elif kopf.strip():
                        block_a(el, [kopf], size)
                    block_a(el, daten, size)
                    for z in ((schluss if schluss is not None
                               else "\n".join(kb[-2:])).splitlines()):
                        if z.strip():
                            block_a(el, [z], size)
                rahmen(el, _kt)
        elif t == "tse":
            tse = tse_lines(kasse_info)
            if tse:
                if el.get("als_qr"):
                    def _tq():
                        block_a(el, ["TSE-Daten im QR-Code:"], size)
                        p = _qr_zu_tempdatei("\n".join(tse))
                        if p:
                            instr.append(("image", p, 0.5, False))
                        else:            # QR nicht möglich -> Text-Fallback
                            block_a(el, tse, size)
                    rahmen(el, _tq)
                else:
                    rahmen(el, lambda: block_a(el, tse, size))
        elif t == "bewirtung":
            rahmen(el, lambda: block_a(
                el, bewirtung_lines(kasse_info), size))
        elif t == "gutschein":
            codes = []
            for it in items:
                gs = it.get("gutschein_neu") if isinstance(it, dict) \
                    else None
                if gs and gs.get("code") and gs["code"] not in codes:
                    codes.append(gs["code"])
            if (rec.get("typ") or "") == "Gutschein":
                nr = rec.get("rechnungsnummer")
                if nr and nr not in codes:
                    codes.append(nr)
            if codes:
                def _gs():
                    for code in codes:
                        block_a(el, [f"Gutschein-Nr.: {code}"], size)
                        instr.append(("barcode", code))
                        block_a(el, [code], size)
                        instr.append(("spacer", 6))
                rahmen(el, _gs)
        elif t == "datum":
            rahmen(el, lambda: block_a(
                el, [datetime.now().strftime("%d.%m.%Y  %H:%M:%S")], size))
        elif t == "footer":
            rahmen(el, lambda: block_a(
                el,
                [z for z in (rec.get("footer_notes") or "").splitlines()
                 if z.strip()], size))

    # ---- Fuß-Fallbacks (ohne Trennlinien — die steuern die Elemente):
    #      GESAMT, Zahlungsblock und Girocode, wenn der Block fehlt ----
    if not hat_steuern and preise_anzeigen and items:
        gesamt = sum(it.get("menge", 1) * float(it.get("preis", 0) or 0)
                     for it in items)
        instr.append(("text", amount_line("GESAMT:",
                                          f"{gesamt:.2f} EUR", 3), 3))
    if not hat_zahlung:
        texts(zahlung_text_lines(rec.get("zahlung")))
    if not hat_girocode:
        qr_pfad = None
        try:
            from core.girocode import girocode_for_record
            qr_pfad, _prim = girocode_for_record(rec)
        except Exception:
            qr_pfad = None
        if qr_pfad:
            instr.append(("spacer", 8))
            instr.append(("image", qr_pfad, 0.5, False))
    return instr


class BonDesignerWidget(QWidget):
    vorschauGeaendert = Signal()

    """Element-Editor für einen Bon, gespeichert je Typ."""

    DES_TYPEN = [
        ("Firmenkopf (Name + Adresse)", "firma"),
        ("Dokumenttyp-Titel (*** RECHNUNG ***)", "titel"),
        ("Belegdaten (Nr., Datum, Kunde-Nr.)", "belegdaten"),
        ("Storno-Bezug (Storno zu Rechnung …)", "storno_ref"),
        ("Positionen-Block", "positionen"),
        ("Zahlungsblock (inkl. IBAN)", "zahlung"),
        ("Girocode (QR bei Überweisung)", "girocode"),
        ("MwSt-Aufschlüsselung + GESAMT", "steuern"),
        ("Gutschein-Barcode + -Nummer", "gutschein"),
        ("Kunde", "kunde"),
        ("Sammelgruppe", "gruppe"),
        ("Teilzahlungen (Split)", "splits"),
        ("Gegeben / Rückgeld", "bar_info"),
        ("Trinkgeld", "trinkgeld"),
        ("Kartenzahlungs-Beleg", "karte"),
        ("TSE-Block", "tse"),
        ("Bewirtungsbeleg-Felder", "bewirtung"),
        ("Datum / Uhrzeit (Druck)", "datum"),
        ("Fußzeile des Belegs", "footer"),
        ("Text", "text"),
        ("Betragszeile", "amount"),
        ("Trennlinie", "line"),
        ("Leerzeile", "spacer"),
        ("QR-Code (freier Inhalt)", "qr"),
        ("Firmenlogo", "logo"),
        ("Eigene Grafik", "grafik"),
    ]

    #: POS-Bon-Blöcke (bon.editor_config) → Designer-Element-Typ
    POS_BLOCK_MAP = {
        "logo": "logo", "items": "positionen", "gutschein": "gutschein",
        "steuern": "steuern", "trinkgeld": "trinkgeld",
        "bar_info": "bar_info", "splits": "splits", "zahlung": "zahlung",
        "qr": "girocode", "karte": "karte", "tse": "tse",
        "bewirtung": "bewirtung", "datum": "datum", "footer": "footer",
        "kunde": "kunde", "gruppe": "gruppe",
    }

    #: Platzhalter im Ziel-Auswahlfeld: 'Von der Vorlage anwenden'
    VORLAGE_PLATZHALTER = "— Vorlage: Ziel beim Anwenden wählen —"

    def __init__(self, app, eltern=None, zeige_zielwahl=True,
                 mit_buttons=True, externe_vorschau=False):
        super().__init__(eltern)
        self._externe_vorschau = bool(externe_vorschau)
        self.app = app
        self.designer_elements = []
        self._loading = False
        self._autosave = mit_buttons  # Im Typeditor erst mit Typ speichern.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._speichern)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # ---- Ziel-Typ-Wahl (Dokumenttyp ODER Auftragsart) ----
        trow = QGridLayout()
        trow.setHorizontalSpacing(8)
        trow.setVerticalSpacing(6)
        self.lbl_ziel = QLabel("Dokument:")
        trow.addWidget(self.lbl_ziel, 0, 0)
        self.typ_combo = QComboBox()
        self.typ_combo.setMinimumWidth(220)
        self.typ_combo.currentTextChanged.connect(self._typ_gewechselt)
        trow.addWidget(self.typ_combo, 0, 1)
        hint = QLabel("Der Bon-Druck dieses Dokuments nutzt dieses Design.")
        hint.setStyleSheet("color: #8a8a8a; font-size: 11px;")
        trow.addWidget(hint, 0, 2)
        self.b_pos_import = QPushButton("Aus POS-Bonlayout übernehmen")
        self.b_pos_import.setToolTip(
            "Übernimmt die aktuellen Kassenbon-Blöcke aus dem POS-Boneditor "
            "(TSE, Kartenzahlung, Splits, Zahlung, Girocode …) als "
            "Design-Elemente — als Ausgangsbasis zum Weiterbearbeiten.")
        self.b_pos_import.clicked.connect(self._pos_layout_uebernehmen)
        if zeige_zielwahl:
            trow.addWidget(self.b_pos_import, 1, 1)
        self.b_auto = QPushButton("Automatisch formatieren")
        self.b_auto.setToolTip("Erzeugt aus den Feldern dieses Typs einen frei bearbeitbaren Bon-Entwurf. Ein vorhandenes Layout wird nur nach Bestätigung ersetzt.")
        self.b_auto.clicked.connect(self._automatisch_formatieren)
        if zeige_zielwahl:
            trow.addWidget(self.b_auto, 1, 2)
        trow.setColumnStretch(1, 1)
        self.lbl_kassenbon = QLabel(
            "Dieses Design ist die Bon-Konfiguration für das Kassensystem: "
            "Vorbelegt mit den aktuellen POS-Einstellungen — beim Speichern "
            "übernimmt das POS dieses Layout (TSE, Zahlung, Kartenzahlung, "
            "Girocode …) für jeden Kassenbon.")
        self.lbl_kassenbon.setStyleSheet("color: #b58900; font-size: 11px;")
        self.lbl_kassenbon.setWordWrap(True)
        self.lbl_kassenbon.hide()
        outer.addWidget(self.lbl_kassenbon)
        if zeige_zielwahl:
            outer.addLayout(trow)
        else:
            for w in (self.lbl_ziel, self.typ_combo, hint):
                w.hide()

        cols = QSplitter(Qt.Horizontal)
        cols.setChildrenCollapsible(False)
        self.content_splitter = cols
        # ---- Elementliste ----
        links = QVBoxLayout()
        links.setSpacing(6)
        arow = QHBoxLayout()
        arow.setSpacing(8)
        self.des_typ = QComboBox()
        for label, typ in self.DES_TYPEN:
            self.des_typ.addItem(label, userData=typ)
        b_add = QPushButton("+ Hinzufügen")
        b_add.clicked.connect(self._des_add)
        arow.addWidget(self.des_typ, 1)
        arow.addWidget(b_add)
        links.addLayout(arow)
        links.addWidget(QLabel(
            "Bon-Elemente (Reihenfolge = Druckreihenfolge):"))
        self.des_liste = QListWidget()
        self.des_liste.currentRowChanged.connect(self._des_select)
        links.addWidget(self.des_liste, 1)
        mrow = QHBoxLayout()
        mrow.setSpacing(6)
        for txt, slot in (("▲", self._des_move_up), ("▼", self._des_move_down),
                          ("−", self._des_del)):
            b = QPushButton(txt)
            b.setProperty("class", "secondary")
            b.setFixedWidth(40)
            b.clicked.connect(slot)
            mrow.addWidget(b)
        mrow.addStretch()
        links.addLayout(mrow)
        links_widget = QWidget()
        links_widget.setLayout(links)
        cols.addWidget(links_widget)

        # ---- Eigenschaften ----
        gb = QGroupBox("Eigenschaften des gewählten Elements")
        self.des_form = QFormLayout(gb)
        self.des_form.setHorizontalSpacing(12)
        self.des_form.setVerticalSpacing(8)
        self.des_e_text = QLineEdit()
        self.des_e_text.textChanged.connect(self._des_prop_changed)
        self.des_e_label = QLineEdit()
        self.des_e_label.textChanged.connect(self._des_prop_changed)
        self.des_size = QComboBox()
        self.des_size.addItems(["1 (normal)", "2 (mittel)", "3 (groß)"])
        self.des_size.currentIndexChanged.connect(self._des_prop_changed)
        self.des_align = QComboBox()
        self.des_align.addItems(["links", "mitte", "rechts"])
        self.des_align.currentIndexChanged.connect(self._des_prop_changed)
        self.des_form.addRow("Inhalt:", self.des_e_text)
        self.des_form.addRow("Label:", self.des_e_label)
        self.des_form.addRow("Schriftgröße:", self.des_size)
        self.des_form.addRow("Ausrichtung:", self.des_align)
        # Zusatz-Eigenschaften (für alle Block-Typen)
        self.des_cb_linie_vor = QCheckBox("Trennlinie oberhalb")
        self.des_cb_linie_nach = QCheckBox("Trennlinie unterhalb")
        self.des_cb_tse_qr = QCheckBox("TSE-Daten als QR-Code drucken")
        self.des_cb_tse_qr.setToolTip(
            "Statt der langen TSE-Zeilen wird ein QR-Code mit allen "
            "TSE-Daten (Transaktionsnr., Signatur, Seriennummer …) "
            "gedruckt. Ohne QR-Fähigkeit fällt der Druck auf Text zurück.")
        self.des_cb_storno_bestell = QCheckBox(
            "Bestellnummer mit auf dem Storno-Bezug drucken")
        self.des_form.addRow(self.des_cb_linie_vor)
        self.des_form.addRow(self.des_cb_linie_nach)
        self.des_form.addRow(self.des_cb_tse_qr)
        self.des_form.addRow(self.des_cb_storno_bestell)
        for cb in (self.des_cb_linie_vor, self.des_cb_linie_nach,
                   self.des_cb_tse_qr, self.des_cb_storno_bestell):
            cb.toggled.connect(self._des_flags_changed)
        cols.addWidget(gb)

        # ---- Vorschau ----
        rechts = QVBoxLayout()
        rechts.setSpacing(6)
        rechts.addWidget(QLabel("Bon-Druckbild · Beispieldaten (203 dpi):"))
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setWidgetResizable(False)
        self.preview_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview_scroll.setStyleSheet("background:palette(base); border:0;")
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview.setStyleSheet("background:palette(base); color:palette(text); padding:0;")
        self.preview_scroll.setWidget(self.preview)
        self.preview_scroll.viewport().installEventFilter(self)
        self._preview_original = None
        rechts.addWidget(self.preview_scroll, 1)
        rechts_widget = QWidget()
        rechts_widget.setLayout(rechts)
        cols.addWidget(rechts_widget)
        cols.setSizes([300, 270, 390])
        # Keine vertikal gestapelten drei Spalten auf kleinen Displays.
        # Eigenschaften und Vorschau sind dann separat per Knopfdruck
        # erreichbar, ohne den Designerzustand neu zu erstellen.
        kompakt_row = QHBoxLayout()
        kompakt_row.setSpacing(8)
        self.designer_props_button = QPushButton('Eigenschaften öffnen')
        self.designer_props_button.setProperty("class", "secondary")
        self.designer_preview_button = QPushButton('Druckbild öffnen')
        self.designer_preview_button.setProperty("class", "secondary")
        kompakt_row.addWidget(self.designer_props_button)
        kompakt_row.addWidget(self.designer_preview_button)
        kompakt_row.addStretch()
        if not zeige_zielwahl:
            kompakt_row.addWidget(self.b_auto)
        outer.addLayout(kompakt_row)
        if not zeige_zielwahl:
            # Nur Kassenbon/Quittung bieten POS-Import; übrige Typen haben
            # eine einzige bündige Werkzeugzeile ohne eine leere Zusatzreihe.
            outer.addWidget(self.b_pos_import, alignment=Qt.AlignRight)
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._props_single = ResponsiveSinglePanel(
            cols, gb, self.designer_props_button,
            title='Bon-Element bearbeiten', breakpoint=1060)
        self._preview_single = ResponsiveSinglePanel(
            cols, rechts_widget, self.designer_preview_button,
            title='Bon-Druckbild', breakpoint=1060)
        outer.addWidget(cols, 1)
        self._responsive_designer_anpassen(self.width())

        # ---- Buttons (Tab-Einbettung ohne Zielwahl) ----
        if mit_buttons:
            brow = QHBoxLayout()
            brow.setSpacing(8)
            self.b_anwenden = QPushButton("Vorlage anwenden")
            self.b_anwenden.setToolTip(
                "Dieses Element-Set als Bon-Design für das oben gewählte "
                "Dokument/die gewählte Auftragsart speichern (oder im "
                "Dokumenttypen-/Auftragstypen-Editor auf 'Speichern').")
            self.b_anwenden.clicked.connect(self._vorlage_anwenden)
            self.b_reset = QPushButton("Design zurücksetzen")
            self.b_reset.setProperty("class", "secondary")
            self.b_reset.setToolTip(
                "Gespeichertes Design des Ziels löschen — der Bon-Druck "
                "fällt auf den Standard-Bon zurück.")
            self.b_reset.clicked.connect(self._design_reset)
            brow.addWidget(self.b_anwenden)
            brow.addWidget(self.b_reset)
            brow.addStretch()
            outer.addLayout(brow)

        self._typen_fuellen()
        if self.typ_combo.count():
            self._typ_gewechselt(self.typ_combo.currentText())

    # ----------------------------------------------------------- Typ-Wahl
    def _typen_fuellen(self):
        self.typ_combo.blockSignals(True)
        self.typ_combo.clear()
        ziele = alle_bon_ziele()
        if getattr(self, "b_anwenden", None) is not None:
            ziele = [self.VORLAGE_PLATZHALTER] + ziele
        for name in ziele:
            self.typ_combo.addItem(name)
        self.typ_combo.blockSignals(False)

    def refresh_typen(self):
        """Ziele + Design neu laden (Aktualisierung des aktuellen Ziels
        bevorzugt, sonst erstes Ziel)."""
        aktuell = self.typ_combo.currentText()
        self._typen_fuellen()
        idx = self.typ_combo.findText(aktuell)
        if idx >= 0:
            self.typ_combo.setCurrentIndex(idx)
        elif self.typ_combo.count():
            self._typ_gewechselt(self.typ_combo.currentText())

    def aktueller_typ(self):
        return self.typ_combo.currentText()

    def set_typ(self, name):
        """Ziel-Dropdown auf 'name' setzen (ohne Design-Verlust)."""
        if not name:
            return
        if self.typ_combo.findText(name) < 0:
            self.typ_combo.addItem(name)
        self.typ_combo.setCurrentText(name)

    def _typ_gewechselt(self, *_):
        ziel = self.typ_combo.currentText()
        ist_kb = ziel in ("Kassenbon", "Quittung")
        if getattr(self, "lbl_kassenbon", None) is not None:
            self.lbl_kassenbon.setVisible(ist_kb)
        if getattr(self, "b_pos_import", None) is not None:
            self.b_pos_import.setVisible(ist_kb)
        design = design_bereinigen(bon_design_laden(ziel))
        if ist_kb and not design.get("designer") and ziel == "Quittung":
            design = design_bereinigen(bon_design_laden("Kassenbon"))
        self._design_v = design.get("v")
        self._loading = True
        self.designer_elements = [dict(e) for e in design.get("designer")
                                  or []]
        if not self.designer_elements:
            if ziel == "Reisekostenabrechnung":
                from core.doktypen import doktyp
                self.designer_elements = automatische_elemente(ziel, doktyp(ziel))
            elif ist_kb:
                # Kassenbon = zentrale Bon-Konfiguration fürs POS: mit den
                # aktuellen POS-Einstellungen vorbelegen.
                self.designer_elements = self._pos_als_elemente() or \
                    [{"typ": "positionen"}, {"typ": "steuern"},
                     {"typ": "zahlung"}, {"typ": "tse"},
                     {"typ": "datum"}]
            else:
                # Startbeispiel: Titel/Belegdaten/GESAMT kommen automatisch,
                # hier nur die Elemente, die der Nutzer frei anordnet.
                self.designer_elements = [
                    {"typ": "positionen"},
                    {"typ": "spacer"},
                    {"typ": "text", "text": "Vielen Dank!", "size": 1,
                     "align": "mitte"},
                ]
        self._des_refresh_list()
        self._loading = False
        self._update_preview()

    # ------------------------------------------------------- Persistenz
    def _automatisch_formatieren(self):
        typ = self.typ_combo.currentText()
        if not typ or typ == self.VORLAGE_PLATZHALTER:
            QMessageBox.information(self, "Bon", "Bitte zuerst einen Dokument- oder Auftragstyp auswählen.")
            return
        if self.designer_elements and QMessageBox.question(
                self, "Bon automatisch formatieren",
                "Das derzeitige Bonlayout wird im Editor ersetzt. Änderungen können anschließend frei bearbeitet werden. Fortfahren?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        from core.doktypen import load_doktypen
        from core.auftragstypen import load_auftragstypen
        cfg = load_doktypen().get(typ)
        auftrag = cfg is None
        if cfg is None:
            cfg = load_auftragstypen().get(typ, {})
        self._loading = True
        self.designer_elements = automatische_elemente(typ, cfg, auftrag=auftrag)
        self._design_v = 2  # automatische Vollvorlage: Liste = Drucklayout
        self._des_refresh_list()
        self.des_liste.setCurrentRow(0)
        self._loading = False
        self._dirty()

    def speichern_in(self, typ):
        """Aktuelles Element-Set als Bon-Design für 'typ' speichern
        (Ziel-Auswahl unverändert lassen).

        Ein mit 'Aus POS-Bonlayout übernehmen' gebautes Design wird mit
        v=2 gespeichert (Liste = Bon, keine automatischen Ergänzungen);
        alles andere als v=None (Alt-Elemente werden beim Druck um
        Firma/Titel/Belegdaten ergänzt, falls sie fehlen).
        """
        if not typ:
            return
        els = [dict(e) for e in self.designer_elements]
        v = (2 if getattr(self, "_design_v", None) == 2 or
             any(e.get("_v") == 2 for e in els) else None)
        for e in els:
            e.pop("_v", None)
        bon_design_speichern(typ, {"v": v, "designer": els})
        self._design_v = v

    def _speichern(self):
        """Autosave (Debounce): aktuelles Ziel."""
        try:
            typ = self.typ_combo.currentText()
            if not typ or typ == self.VORLAGE_PLATZHALTER:
                return   # kein Ziel gewählt (Platzhalter) -> nichts speichern
            self.speichern_in(typ)
            sb = getattr(self.app, "statusBar", lambda: None)()
            if sb is not None:
                sb.showMessage(
                    f"Bon-Design für '{typ}' gespeichert.", 4000)
        except Exception as exc:
            QMessageBox.warning(self, "Bon-Design", str(exc))

    def _vorlage_anwenden(self):
        """Ziel wählen (Dropdown mit Platzhalter) + Design speichern."""
        typ = self.typ_combo.currentText()
        if not typ or typ == self.VORLAGE_PLATZHALTER:
            QMessageBox.information(
                self, "Bon-Design",
                "Bitte zuerst das Dokument/die Auftragsart wählen, für "
                "das/die dieses Bon-Design gelten soll.")
            return
        self._speichern()

    def _design_reset(self):
        typ = self.typ_combo.currentText()
        if not typ or typ == self.VORLAGE_PLATZHALTER:
            return
        if QMessageBox.question(
                self, "Bon-Design",
                f"Gespeichertes Bon-Design für '{typ}' löschen? "
                "(Der Bon-Druck nutzt dann wieder den Standard-Bon)") \
                == QMessageBox.Yes:
            bon_design_entfernen(typ)
            self._typ_gewechselt(typ)

    def _dirty(self, *_):
        if self._loading:
            return
        if self._autosave:
            self._save_timer.start()
        self._update_preview()

    # ------------------------------------------------------- Elemente
    @staticmethod
    def _des_label(el):
        t = el.get("typ", "text")
        if t == "text":
            return f"Text: {el.get('text', '')[:28]}"
        if t == "titel":
            return (f"Titel: {el.get('text', '')[:24]}"
                    if el.get("text") else "Dokumenttyp-Titel (auto)")
        if t == "karte":
            kopf = el.get("text")
            if kopf is not None:
                return (f"Kartenzahlungs-Beleg: {kopf[:22]}"
                        if kopf.strip()
                        else "Kartenzahlungs-Beleg (ohne Kopfzeile)")
            return "Kartenzahlungs-Beleg"
        if t == "amount":
            return f"Betrag: {el.get('label', '')} {el.get('text', '')}"
        if t == "line":
            return "— Trennlinie —"
        if t == "spacer":
            return "Leerzeile"
        if t == "qr":
            return f"QR-Code: {el.get('text', '')[:24]}"
        if t == "logo":
            return "Firmenlogo"
        if t == "positionen":
            return "Positionen-Block (Artikel des Belegs)"
        labels = {"zahlung": "Zahlungsblock (inkl. IBAN)",
                  "girocode": "Girocode (QR bei Überweisung)",
                  "steuern": "MwSt-Aufschlüsselung + GESAMT",
                  "gutschein": "Gutschein-Barcode + -Nummer",
                  "kunde": "Kunde",
                  "gruppe": "Sammelgruppe",
                  "splits": "Teilzahlungen (Split)",
                  "bar_info": "Gegeben / Rückgeld",
                  "trinkgeld": "Trinkgeld",
                  "karte": "Kartenzahlungs-Beleg",
                  "tse": "TSE-Block",
                  "bewirtung": "Bewirtungsbeleg-Felder",
                  "datum": "Datum / Uhrzeit (Druck)",
                  "footer": "Fußzeile des Belegs",
                  "firma": "Firmenkopf (Name + Adresse)",
                  "titel": "Dokumenttyp-Titel (*** RECHNUNG ***)",
                  "belegdaten": "Belegdaten (Nr., Datum, Kunde-Nr.)",
                  "storno_ref": "Storno-Bezug (Storno zu Rechnung …)",
                  "grafik": "Eigene Grafik"}
        return labels.get(t, t)

    def _des_refresh_list(self):
        designer_liste_aktualisieren(self.des_liste,
                                   self.designer_elements, self._des_label)

    def _des_add(self):
        typ = self.des_typ.currentData()
        el = {"typ": typ}
        if typ in ("text", "qr"):
            el["text"] = "Beispieltext" if typ == "text" else ""
            el["size"] = 1
            el["align"] = "links"
            if typ == "text":
                el["linie_nach"] = True
        elif typ == "titel":
            el["size"] = 3
            el["align"] = "mitte"     # leer = automatisch der Typ-Name
        elif typ == "storno_ref":
            el["size"] = 2            # auffällig, aber kleiner als Titel
        elif typ == "amount":
            el["label"] = "Betrag:"
            el["text"] = "0.00 EUR"
            el["size"] = 1
        elif typ == "tse":
            el["linie_vor"] = True          # POS-Standard: Linie vor TSE
        elif typ in ("steuern", "karte", "gutschein"):
            el["linie_vor"] = True          # POS-Standard: Linie davor
        self.designer_elements.append(el)
        self._des_refresh_list()
        self.des_liste.setCurrentRow(len(self.designer_elements) - 1)
        self._dirty()

    def _des_move(self, delta):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        neu = row + delta
        if not 0 <= neu < len(self.designer_elements):
            return
        els = self.designer_elements
        els[row], els[neu] = els[neu], els[row]
        self._des_refresh_list()
        self.des_liste.setCurrentRow(neu)
        self._dirty()

    def _des_move_up(self):
        self._des_move(-1)

    def _des_move_down(self):
        self._des_move(1)

    def _des_del(self):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        del self.designer_elements[row]
        self._des_refresh_list()
        self._dirty()

    def _des_select(self, row):
        if not 0 <= row < len(self.designer_elements):
            return
        el = self.designer_elements[row]
        typ = el.get("typ", "text")
        for w in (self.des_e_text, self.des_e_label, self.des_size,
                  self.des_align):
            w.blockSignals(True)
        self.des_e_text.setText(el.get("text", ""))
        self.des_e_label.setText(el.get("label", ""))
        self.des_size.setCurrentIndex(
            max(0, min(2, int(el.get("size", 1)) - 1)))
        self.des_align.setCurrentText(el.get("align", "links"))
        for w in (self.des_e_text, self.des_e_label, self.des_size,
                  self.des_align):
            w.blockSignals(False)
        self.des_cb_storno_bestell.blockSignals(True)
        self.des_cb_storno_bestell.setChecked(
            bool(el.get("mit_bestellung")))
        self.des_cb_storno_bestell.blockSignals(False)
        self.des_form.setRowVisible(
            0, typ in ("text", "amount", "qr", "grafik", "titel", "karte",
                       "storno_ref"))
        self.des_form.setRowVisible(
            1, typ == "amount" or typ == "karte")
        self.des_form.setRowVisible(2, typ in ("text", "amount"))
        # Ausrichtung für alle Text-/Überschriften-Blöcke (Punkt 4):
        # Firma, Titel, Belegdaten, Storno-Bezug, Text.
        self.des_form.setRowVisible(
            3, typ in ("text", "firma", "titel", "belegdaten",
                       "storno_ref"))
        # Zusatz-Flags: Schriftgröße gilt für alle Blöcke, Trennlinien für
        # Rahmen-taugliche Typen, TSE-QR nur für den TSE-Block.
        self.des_form.setRowVisible(
            4, bool(typ in RAHMEN_TYPEN or typ == "positionen"))
        self.des_form.setRowVisible(5, typ in RAHMEN_TYPEN)
        self.des_form.setRowVisible(6, typ == "tse")
        # Storno-Bezug: Option 'Bestellnr mitdrucken' nur hier sichtbar
        try:
            self.des_form.setRowVisible(7, typ == "storno_ref")
        except Exception:
            pass
        for cb in (self.des_cb_linie_vor, self.des_cb_linie_nach,
                   self.des_cb_tse_qr):
            cb.blockSignals(True)
        self.des_cb_linie_vor.setChecked(
            el.get("linie_vor", typ in LINIE_VOR_STANDARD))
        self.des_cb_linie_nach.setChecked(bool(el.get("linie_nach")))
        self.des_cb_tse_qr.setChecked(bool(el.get("als_qr")))
        for cb in (self.des_cb_linie_vor, self.des_cb_linie_nach,
                   self.des_cb_tse_qr):
            cb.blockSignals(False)
        lbl = self.des_form.labelForField(self.des_e_text)
        if lbl is not None:
            lbl.setText("Text ({nr} = Original-Nr., {typ} = Typ):"
                        if typ == "storno_ref"
                        else ("Kopfzeile (leer = keine, löschen mit "
                              "Leertaste+OK):" if typ == "karte"
                              else ("Inhalt (leer = Typ-Name, {typ} = "
                                    "Platzhalter):" if typ == "titel"
                                    else ("Inhalt:" if typ != "amount"
                                          else "Wert:"))))

    def _des_flags_changed(self, *_):
        """Zusatz-Flags (Trennlinien, TSE-QR) in das Element schreiben."""
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        el = self.designer_elements[row]
        typ = el.get("typ", "text")
        el["linie_vor"] = self.des_cb_linie_vor.isChecked()
        el["linie_nach"] = self.des_cb_linie_nach.isChecked()
        if typ == "tse":
            el["als_qr"] = self.des_cb_tse_qr.isChecked()
        if typ == "storno_ref":
            el["mit_bestellung"] = self.des_cb_storno_bestell.isChecked()
        self._dirty()

    def _des_prop_changed(self, *_):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        el = self.designer_elements[row]
        typ = el.get("typ", "text")
        if typ in ("text", "amount", "qr", "grafik", "titel", "karte",
                   "storno_ref"):
            el["text"] = self.des_e_text.text()
        if typ == "amount" or typ == "karte":
            el["label"] = self.des_e_label.text()
        if typ != "grafik" or el.get("pfad"):
            el["size"] = self.des_size.currentIndex() + 1
        if typ in ("text", "firma", "titel", "belegdaten", "storno_ref"):
            el["align"] = self.des_align.currentText()
        self.des_liste.blockSignals(True)
        self.des_liste.item(row).setText(self._des_label(el))
        self.des_liste.blockSignals(False)
        self._dirty()

    # ------------------------------------------------- POS-Layout-Import
    def _pos_als_elemente(self):
        """Aktive POS-Bon-Blöcke (Boneditor) als Designer-Elemente.

        Das POS-Bonlayout ist die Vorlage für den Kassenbon: logo,
        Positionen, TSE, Kartenzahlung, Splits … in POS-Reihenfolge.
        Das Ergebnis trägt v=2 — der Bon zeigt GENAU diese Elemente
        (Liste = Bon), nichts kommt beim Druck automatisch dazu.
        """
        from bon.editor_config import load_bon_layout
        cfg = load_bon_layout()
        aktiv = cfg.get("aktiv", {})
        els = []
        for key in cfg.get("reihenfolge", []):
            if not aktiv.get(key, True):
                continue
            aligns = cfg.get("aligns") or {}
            if key in ("extra_oben", "extra_unten"):
                for z in cfg.get(key, []) or []:
                    els.append({"typ": "text", "text": str(z), "size": 1,
                                "align": aligns.get(key, "links")})
                continue
            if key == "header":
                els.append({"typ": "firma",
                            "align": aligns.get("header", "links")})
                # POS druckt das Typ-Banner (*** KASSENBON ***) als Teil
                # des Headers — hier als eigenes, entfernbares Element.
                els.append({"typ": "titel", "size": 3, "align": "mitte"})
                continue
            if key == "bon_nr":
                continue        # Beleg-Nr. kommt über 'belegdaten'
            if key == "doc_meta":
                els.append({"typ": "belegdaten"})
                continue
            typ = self.POS_BLOCK_MAP.get(key)
            if typ:
                el = {"typ": typ}
                # Im Boneditor eingestellte Block-Ausrichtung mitnehmen
                # (Punkt 4: Überschriften zentriert ja/nein je Block).
                if aligns.get(key):
                    el["align"] = aligns[key]
                els.append(el)
        if els:
            els[0]["_v"] = 2
        return els

    def _pos_layout_uebernehmen(self):
        """Aktuelle POS-Bon-Blöcke (Boneditor) als Elemente übernehmen."""
        els = self._pos_als_elemente()
        if not els:
            QMessageBox.information(
                self, "POS-Bonlayout",
                "Im POS-Boneditor sind aktuell keine Blöcke aktiv.")
            return
        self.designer_elements = els
        self._des_refresh_list()
        self.des_liste.setCurrentRow(0)
        self._dirty()

    # ------------------------------------------------------- Vorschau
    def _instruktionen(self):
        # Vorschau mit Beleg-Kontext: aktuelles Ziel als Typ + Demo-Daten,
        # damit die Auto-Blöcke (TSE, Zahlung, GESAMT …) sichtbar sind.
        ziel = self.typ_combo.currentText()
        rec = {"typ": ziel if ziel != self.VORLAGE_PLATZHALTER else "Beleg",
               "items": [{"name": "Demo-Position", "menge": 2,
                          "preis": 9.99, "mwst": 19}],
               "datum": datetime.now().strftime("%d.%m.%Y"),
               "uhrzeit": datetime.now().strftime("%H:%M"),
               "empfaenger": {}, "footer_notes": ""}
        if ziel == "Reisekostenabrechnung":
            rec["formular_werte"] = {
                "mitarbeiter.name": "Max Beispiel", "mitarbeiter.personalnummer": "104",
                "mitarbeiter.abteilung": "Vertrieb", "reise.beginn_datum": "01.10.2026",
                "reise.ende_datum": "02.10.2026", "reise.ziel": "Hamburg",
                "reise.zweck": "Kundenbesuch", "reise.kosten.fahrt": 65.0,
                "reise.kosten.uebernachtung": 95.0, "reise.kosten.gesamt": 160.0,
                "reise.erstattung_via": "Banküberweisung",
            }
        hat = {e.get("typ") for e in self.designer_elements}
        if hat & {"kunde", "gruppe", "bar_info", "trinkgeld", "splits",
                  "tse", "karte"}:
            rec["kasse"] = {"kunde": "Demo-Kunde",
                            "sammelgruppe": "Tisch 3",
                            "gegeben": 50.0, "rueckgeld": 30.02,
                            "trinkgeld": 0, "bon_nr": "K-0001",
                            "splits": []}
            if "tse" in hat:
                rec["kasse"]["tse"] = {
                    "transaktionsnummer": "42", "signatur_zaehler": "42",
                    "start_zeit": "2026-09-26T12:00:00Z",
                    "ende_zeit": "2026-09-26T12:00:01Z",
                    "tse_seriennummer": "TSE-DEMO-1234",
                    "signatur": "DEMO-SIGNATUR-Zeile"}
            if "karte" in hat:
                rec["kasse"]["kartendaten"] = {
                    "verfahren": "contactless", "kartenart": "girocard",
                    "pan_maskiert": "**** 1234", "genehmigung": "OK1234",
                    "terminal_id": "T-01", "trace_nr": "7",
                    "as_zeit": "12:00:01", "betrag": 19.98}
        if hat & {"zahlung", "girocode"}:
            rec["zahlung"] = {"methoden": ["Bar", "Überweisung"],
                              "konten": [{"iban": "DE02120300000000202051",
                                          "bic": "BYLADEM1001",
                                          "bezeichnung": "Hauptkonto"}],
                              "primaer_iban": "DE02120300000000202051"}
        version = (2 if getattr(self, "_design_v", None) == 2 or
                   any(e.get("_v") == 2 for e in self.designer_elements)
                   else None)
        return instruktionen_fuer_record(
            rec, self._firma(), {"v": version,
                                "designer": self.designer_elements})

    def _firma(self):
        try:
            return self.app.get_company_data() or {}
        except Exception:
            return {}

    def _update_preview(self, *_):
        try:
            from bon.builder import build_custom_bon_bytes
            from services.vorschau_rendering import bon_png_aus_rohdaten
            from PySide6.QtGui import QPixmap
            data = build_custom_bon_bytes(self._instruktionen())
            pm = QPixmap()
            if not pm.loadFromData(bon_png_aus_rohdaten(data), "PNG"):
                raise RuntimeError("Druckdaten konnten nicht gerendert werden")
            self._preview_original = pm
            self._preview_anpassen()
        except Exception as exc:
            self._preview_original = None
            self.preview.clear()
            self.preview.setText(f"Druckbild-Vorschau nicht verfügbar: {exc}")
        self.vorschauGeaendert.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._responsive_designer_anpassen(event.size().width())

    def _responsive_designer_anpassen(self, breite):
        if not hasattr(self, '_props_single'):
            return
        self._props_single.update(breite)
        if self._externe_vorschau:
            self._preview_single.update(breite, enabled=False, is_narrow=True)
            self.designer_preview_button.hide()
        else:
            self._preview_single.update(breite)

    def eventFilter(self, watched, event):
        if watched is self.preview_scroll.viewport() and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self._preview_anpassen)
        return super().eventFilter(watched, event)

    def _preview_anpassen(self):
        """Papierbild zentriert und komplett sichtbar, auch in schmalen Dialogen."""
        pm = getattr(self, "_preview_original", None)
        if pm is None or pm.isNull():
            return
        breite = max(70, self.preview_scroll.viewport().width() - 24)
        ziel = min(pm.width(), breite)
        # Native 203-dpi preview must not be blurred by repeated filtering.
        # When the viewport is narrower, SmoothTransformation avoids moire.
        bild = (pm if ziel == pm.width() else
                pm.scaledToWidth(ziel, Qt.SmoothTransformation))
        self.preview.setPixmap(bild)
        self.preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview.setFixedSize(bild.size())
