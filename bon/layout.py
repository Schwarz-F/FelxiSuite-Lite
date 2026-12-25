"""Textblöcke + Instruktionsliste für den Kassenbon."""
import os
from datetime import datetime

from core.berechnung import primary_konto, compute_tax_breakdown
from bon.metrics import (druck_config, wrap_text, amount_line,
                         fit_header_font, max_chars)
from bon.editor_config import load_bon_layout

# Optisch klar unterscheidbare Banner je Dokumenttyp
DOC_BANNER = {
    "Kassenbon":    None,                        # Standard, kein Banner
    "Quittung":     "* * Q U I T T U N G * *",
    "Rechnung":     "* * R E C H N U N G * *",
    "Anforderung":  "* ZAHLUNGSANFORDERUNG *",
    "Lieferschein": "* L I E F E R S C H E I N *",
    "Gutschein":    "* * G U T S C H E I N * *",
    "Bestellung":   "* * B E S T E L L U N G * *",
    "Storno":       "* * * S T O R N O * * *",
}


def doc_banner_lines(doc_typ):
    banner = DOC_BANNER.get(doc_typ)
    if not banner:
        return []
    return ["=" * 32, banner, "=" * 32]
def zahlung_text_lines(zahlung):
    if not zahlung or not zahlung.get("methoden"):
        return []
    methoden = [zahlung.get("andere_text") if m == "Andere"
                and zahlung.get("andere_text") else m
                for m in zahlung["methoden"]]
    lines = ["Zahlung: " + ", ".join(methoden)]
    if "Überweisung" in zahlung["methoden"]:
        prim = primary_konto(zahlung)
        if prim and prim.get("iban"):
            lines.append("Bitte ueberweisen an:")
            lines.append(f"  {prim.get('bezeichnung', 'Konto')}")
            lines.append(f"  IBAN: {prim['iban']}")
            if prim.get("bic"):
                lines.append(f"  BIC:  {prim['bic']}")
    from core.paypal_zahlung import paypal_zeilen
    lines.extend(paypal_zeilen(zahlung))
    return lines

def doc_meta_lines(doc_meta):
    """Wichtige Dokumentdaten (KEINE Adressdaten) auf dem Bon."""
    if not doc_meta:
        return []
    lines = []
    if doc_meta.get("nummer"):
        lines.append(f"Beleg-Nr.: {doc_meta['nummer']}")
    if doc_meta.get("bestellnr"):
        lines.append(f"Bestellung: {doc_meta['bestellnr']}")
    if doc_meta.get("kundennr"):
        lines.append(f"Kundennr: {doc_meta['kundennr']}")
    if doc_meta.get("datum"):
        lines.append(f"Datum: {doc_meta['datum']}"
                     + (f"  {doc_meta['uhrzeit']}"
                        if doc_meta.get("uhrzeit") else ""))
    return lines
def kunde_lines(kasse_info):
    name = (kasse_info or {}).get("kunde")
    return [f"Kunde: {name}"] if name else []


def gruppe_lines(kasse_info):
    g = (kasse_info or {}).get("sammelgruppe")
    return [f"Sammelgruppe: {g}"] if g else []


def splits_lines(kasse_info):
    splits = (kasse_info or {}).get("splits") or []
    if not splits:
        return []
    lines = ["Teilzahlungen:"]
    for s in splits:
        art = (s.get("kartendaten") or {}).get("kartenart", "")
        label = f"  {s['methode']}" + (f" {art}" if art else "")
        lines.append(amount_line(label, f"{s['betrag']:.2f} EUR"))
        if s.get("gegeben") is not None:
            lines.append(f"    Gegeben {s['gegeben']:.2f} / "
                         f"Rueckgeld {s.get('rueckgeld', 0):.2f} EUR")
    return lines


def kassen_zusatz_lines(kasse_info):
    if not kasse_info or kasse_info.get("gegeben") is None:
        return []
    return [amount_line("Gegeben:", f"{kasse_info['gegeben']:.2f} EUR"),
            amount_line("Rueckgeld:",
                        f"{kasse_info.get('rueckgeld', 0):.2f} EUR")]


def trinkgeld_lines(kasse_info):
    tg = (kasse_info or {}).get("trinkgeld", 0)
    if not tg:
        return []
    return [amount_line("Trinkgeld:", f"{tg:.2f} EUR"),
            amount_line("GESAMT inkl. TG:",
                        f"{kasse_info.get('betrag_mit_tg', 0):.2f} EUR")]


def karten_block_lines(kasse_info):
    kd = (kasse_info or {}).get("kartendaten")
    if not kd:
        return []
    return ["* * Kundenbeleg * *", "Kartenzahlung",
            kd.get("verfahren", ""), kd.get("kartenart", ""),
            f"Nr. {kd.get('pan_maskiert', '')}",
            f"Genehmigungs-Nr. {kd.get('genehmigung', '')}",
            f"Terminal-ID {kd.get('terminal_id', '')}",
            f"Trace-Nr. {kd.get('trace_nr', '')}",
            f"Beleg-Nr. {kasse_info.get('bon_nr', '')}",
            f"AS-Zeit {kd.get('as_zeit', '')}",
            f"Betrag EUR {kd.get('betrag', 0):.2f}",
            "Zahlung erfolgt", "Bitte Beleg aufbewahren"]


def tse_lines(kasse_info):
    tse = (kasse_info or {}).get("tse") or {}
    if not tse:
        return []
    # Lange Werte (Signatur!) werden zentral per wrap_text umbrochen
    lines = [f"TSE-Transaktionsnr.: {tse.get('transaktionsnummer', '')}",
             f"TSE-Signaturzaehler: {tse.get('signatur_zaehler', '')}",
             f"TSE-Start: {tse.get('start_zeit', '')}",
             f"TSE-Ende:  {tse.get('ende_zeit', '')}",
             f"TSE-Seriennummer: {tse.get('tse_seriennummer', '')}",
             "Signaturalgorithmus: ecdsa-plain-SHA256",
             "Zeitformat: utcTime",
             "TSE-Signatur: " + str(tse.get("signatur", ""))]
    if kasse_info.get("kassen_id"):
        lines.append(f"Kassen-Seriennr.: {kasse_info['kassen_id']}")
    return lines


def bewirtung_lines(kasse_info, w=None):
    if not (kasse_info or {}).get("bewirtung"):
        return []
    w = w or max_chars(1)
    strich = "_" * w
    return ["-" * w, "BEWIRTUNGSBELEG", "(§ 4 Abs. 5 Nr. 2 EStG)", "",
            "Bewirtete Person(en):", strich, strich, strich, "",
            "Anlass der Bewirtung:", strich, strich, "",
            "Hoehe der Aufwendungen:", "  lt. diesem Beleg (siehe oben)",
            "Trinkgeld: __________ EUR", "",
            "Ort, Datum:", strich, "",
            "Unterschrift Bewirtender:", strich]


# ---------------------------------------------------------------------------
# Zentrale Instruktionsliste (EPL + ZPL rendern identisch)
# ---------------------------------------------------------------------------
def bon_positionen(items):
    """Bon-only projection: concise labels, linked deductions under their article.

    Never mutate the accounting rows; each original amount and tax rate remains
    exactly once in the output, including separate document-wide deductions.
    """
    from core.dokument_rabatt import rabattgruppen, ist_positionsrabatt, ist_belegrabatt
    rows = list(items)
    groups = rabattgruppen(rows)
    linked = {j for indices in groups.values() for j in indices}
    order = [j for i in range(len(rows)) if i not in linked
             for j in (i, *groups.get(i, []))]
    for i in order:
        row = rows[i]
        if (ist_positionsrabatt(row) or row.get("pos_rabatt_id")
                or ist_belegrabatt(row)):
            yield dict(row, name="Rabatt", beschreibung="")
        else:
            yield row


def build_bon_instructions(header_lines, items, footer_lines, zahlung=None,
                           qr_path=None, kasse_info=None, logo_path=None,
                           doc_typ=None, doc_meta=None):
    cfg = druck_config()
    layout_cfg = load_bon_layout()
    aktiv = layout_cfg["aktiv"]
    instr = []

    def line():
        if layout_cfg.get("trennlinien", True):
            instr.append(("spacer", 6))
            instr.append(("line",))
            instr.append(("spacer", 14))

    def texts(lines, font=1):
        # FIX: zentraler Zeilenumbruch für ALLE Textzeilen (z.B. TSE)
        for l in lines:
            for part in wrap_text(l, font, cfg):
                instr.append(("text", part, font))

    def block_texts(el, lines, font=1):
        """Texte eines Blocks mit dessen Ausrichtung (align: links /
        mitte / rechts) — im Boneditor pro Block einstellbar
        (bon_layout.json: aligns = {block: 'mitte'})."""
        align = (el or {}).get("align", "links")
        for l in lines:
            for part in wrap_text(l, font, cfg):
                if align == "mitte":
                    part = part.strip().center(max_chars(font)).rstrip()
                elif align == "rechts":
                    part = part.rjust(max_chars(font))
                instr.append(("text", part, font))

    def texts_a(key, lines, font=1):
        """Texte des Blocks 'key' mit der im Boneditor eingestellten
        Ausrichtung (aligns[key]; Standard links)."""
        block_texts({"align": (layout_cfg.get("aligns") or {}).get(key)
                     or "links"}, lines, font)

    renderer = {}
    renderer["logo"] = lambda: (logo_path and instr.append(
        ("image", logo_path, cfg["logo_scale"], cfg["logo_dither"])))

    def r_header():
        if not header_lines:
            return
        # Überschriften-Ausrichtung des Blocks (Boneditor → 'aligns':
        # {'header': 'mitte'|'links'|'rechts'}; Standard links).
        align = ((layout_cfg.get("aligns") or {}).get("header")
                 or "links")

        def _h_zeile(txt, font):
            for part in wrap_text(txt, font, cfg):
                if align == "mitte":
                    part = part.strip().center(max_chars(font)).rstrip()
                elif align == "rechts":
                    part = part.rjust(max_chars(font))
                instr.append(("text", part, font))
        f = fit_header_font(header_lines[0], cfg)
        _h_zeile(header_lines[0], f)
        for z in header_lines[1:]:
            _h_zeile(z, 1)
        # NEU: Dokumenttyp-Banner (klar zuordenbar)
        for line in doc_banner_lines(doc_typ):
            banner_font = 3 if line.startswith("*") else 1
            if align == "mitte":
                line = line.strip().center(max_chars(banner_font)).rstrip()
            elif align == "rechts":
                line = line.rjust(max_chars(banner_font))
            instr.append(("text", line, banner_font))
    renderer["header"] = r_header

    renderer["bon_nr"] = lambda: (kasse_info and kasse_info.get("bon_nr")
        and texts_a("bon_nr", [f"Bon-Nr. {kasse_info['bon_nr']}"]))
    renderer["doc_meta"] = lambda: texts_a("doc_meta",
                                           doc_meta_lines(doc_meta))
    renderer["kunde"] = lambda: texts_a("kunde", kunde_lines(kasse_info))
    renderer["gruppe"] = lambda: texts_a("gruppe", gruppe_lines(kasse_info))
    renderer["extra_oben"] = lambda: texts_a("extra_oben",
                                             layout_cfg.get("extra_oben", []))
    renderer["extra_unten"] = lambda: texts_a("extra_unten",
                                              layout_cfg.get("extra_unten", []))

    def r_items():
        line()
        ohne_preise = doc_typ == "Lieferschein"          # NEU
        for it in bon_positionen(items):
            texts([it["name"]])
            if it.get("beschreibung"):
                texts([f"  {it['beschreibung']}"])
            if ohne_preise:
                texts([f"  Menge: {it['menge']:g}"])
            else:
                sub = it["menge"] * it["preis"]
                mwst = it.get("mwst")
                mwst_txt = f" ({mwst:.0f}%)" if mwst is not None else ""
                texts([amount_line(
                    f"  {it['menge']:g} x {it['preis']:.2f}"
                    f"{mwst_txt}", f"{sub:.2f} EUR", 1, cfg)])
    renderer["items"] = r_items

    def gutschein_codes(items):
        """Gutschein-Codes eines Belegs: verkaufte Gutscheine
        (gutschein_neu) + Gutschein-Dokumente (nummer ist der Code)."""
        codes = []
        for it in items or []:
            gs = it.get("gutschein_neu") if isinstance(it, dict) else None
            if gs and gs.get("code") and gs["code"] not in codes:
                codes.append(gs["code"])
        if doc_typ == "Gutschein":
            nummer = (doc_meta or {}).get("nummer")
            if nummer and nummer not in codes:
                codes.append(nummer)
        return codes

    def r_gutschein():
        codes = gutschein_codes(items)
        if not codes:
            return
        line()
        for code in codes:
            texts_a("gutschein", [f"Gutschein-Nr.: {code}"])
            # Barcode zum Scannen bei der Einlösung (z.B. an der Kasse)
            instr.append(("barcode", code))
            texts_a("gutschein", [code])
            instr.append(("spacer", 6))
    renderer["gutschein"] = r_gutschein

    def r_steuern():
        line()
        breakdown = compute_tax_breakdown(items)
        gesamt = sum(b["brutto"] for b in breakdown)
        for b in breakdown:
            texts_a("steuern", [amount_line(
                f"MwSt {b['rate']:.0f}%: {b['netto']:.2f}+{b['mwst']:.2f}",
                f"{b['brutto']:.2f} EUR", 1, cfg)])
        # FIX: GESAMT-Betrag exakt rechtsbündig im Font-3-Budget
        texts_a("steuern", [amount_line("GESAMT:", f"{gesamt:.2f} EUR",
                                        3, cfg)], 3)
    renderer["steuern"] = r_steuern

    renderer["trinkgeld"] = lambda: texts_a("trinkgeld",
                                            trinkgeld_lines(kasse_info))
    renderer["bar_info"] = lambda: texts_a("bar_info",
                                           kassen_zusatz_lines(kasse_info))
    renderer["splits"] = lambda: texts_a("splits", splits_lines(kasse_info))
    renderer["zahlung"] = lambda: texts_a("zahlung",
                                          zahlung_text_lines(zahlung))

    def r_qr():
        if not qr_path:
            return
        instr.append(("spacer", 8))
        texts_a("qr", ["Bezahlen per Banking-App (Girocode):"])
        if isinstance(qr_path, str) and not os.path.exists(qr_path) \
                and not qr_path.startswith("("):
            texts(["[QR-Datei nicht gefunden]"])
            return
        # dither=False: QR 1:1 drucken, keine Skalierung, keine Rasterung
        instr.append(("image", qr_path, cfg["qr_scale"], False))
    renderer["qr"] = r_qr

    def r_karte():
        kb = karten_block_lines(kasse_info)
        if kb:
            line()
            texts_a("karte", [kb[0]], 3)
            texts_a("karte", kb[1:])
    renderer["karte"] = r_karte

    def r_tse():
        t = tse_lines(kasse_info)
        if t:
            line()
            texts_a("tse", t)
    renderer["tse"] = r_tse

    renderer["bewirtung"] = lambda: texts_a("bewirtung",
                                            bewirtung_lines(kasse_info))

    def r_datum():
        line()
        texts_a("datum", [datetime.now().strftime("%d.%m.%Y  %H:%M:%S")])
    renderer["datum"] = r_datum
    renderer["footer"] = lambda: texts_a("footer", footer_lines)

    for key in layout_cfg["reihenfolge"]:
        if aktiv.get(key, True) and key in renderer:
            renderer[key]()
    return instr


def instructions_to_text(instr, w=None):
    w = w or max_chars(1)
    out = []
    for ins in instr:
        if ins[0] == "text":
            out.append(ins[1].center(w) if ins[2] == 3 else ins[1])
        elif ins[0] == "line":
            out.append("-" * w)
        elif ins[0] == "barcode":
            out.append("[BARCODE]".center(w))
            out.append(ins[1].center(w))
        elif ins[0] == "image":
            out.append("[GRAFIK]".center(w))
    return "\n".join(out)
