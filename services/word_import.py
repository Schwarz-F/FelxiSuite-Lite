"""Word-Roundtrip: geänderte .docx zurück ins Programm übernehmen.

Ein minimaler DOCX-Leser (zipfile + XML, keine Abhängigkeiten) parst die
in Word bearbeitete Datei und bildet die Änderungen auf den Beleg ab:

- Tabellen mit Positions-Spalten (Artikel/Beschreibung + Menge) -> items
  (Zeilenumbrüche in der Zelle = name + beschreibung; ohne Preisspalten
  bleiben die Preise unverändert)
- Absätze zwischen Meta-Block und Positionstabelle  -> Freitext-Item
- Empfängerzeilen im Info-Block (links oben)        -> empfaenger
- Letzte Absätze nach der Tabelle (Bemerkung/Footer) -> footer_notes

Nicht erkennbare Strukturen (mehrere Tabellen, eigene Texte in Word
eingefügt außerhalb dieser Bereiche) bleiben im Record unverändert.
"""
import io
import os
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

__all__ = ["docx_inhalt", "_docx_inhalt", "uebernehme_in_record",
           "pruefe_inhalt", "word_version_speichern",
           "word_version_pfad"]

# Label-Synonyme: welche Meta-Labels akzeptiert werden (und auf welchen
# Record-Namen sie abgebildet werden). Genutzt für die Prüfung nach dem
# Word-Speichern (Meta-Integrität) und die Übernahme.
_LABEL_OK = re.compile(
    r"^(Rechnungs-|Quittungs-|Beleg-|Storno-|Gutschein-|Lieferschein-|"
    r"Auftrags-|Abonnement-|Bestell-)?Nr\.?$|^Nummer$|^Nummer:\s*", re.I)


def _absatz_text(p):
    """Text eines <w:p> inkl. <w:br/> als Zeilenumbrüche."""
    teile = []
    for node in p.iter():
        tag = node.tag
        if tag == W + "t" and node.text:
            teile.append(node.text)
        elif tag == W + "br":
            teile.append("\n")
        elif tag == W + "tab":
            teile.append(" ")
    return "".join(teile)


def _zellen(zeile):
    """Zelltexte einer <w:tr> (mit Zeilenumbrüchen)."""
    return [_absatz_text(tc).strip() for tc in zeile.findall(W + "tc")]


def _float(s):
    if s is None:
        return None
    s = str(s).strip().replace("EUR", "").replace("%", "").strip()
    s = s.replace(".", "").replace(",", ".") if re.fullmatch(
        r"[\d.]*\d,\d{1,2}", s) else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _b64(daten):
    """Bytes base64-kodieren (Bildspeicherung im Record)."""
    import base64
    return base64.b64encode(daten).decode("ascii")


def _ohne_global_zeilen(text, global_txt):
    """Zeilen entfernen, die Bestandteil des globalen Footers sind.
    Räumt Altlasten auf: Frühere Versionen hängten den globalen Footer
    an die Bemerkung an — die Verdopplung wanderte so von Cycle zu
    Cycle durch Export/Import. Zeilen, die exakt im globalen Footer
    vorkommen, fliegen heraus."""
    if not text or not global_txt:
        return text or ""
    g_zeilen = {z.strip() for z in global_txt.split("\n") if z.strip()}
    out = [z for z in text.split("\n") if z.strip() not in g_zeilen]
    return "\n".join(out).strip("\n").strip()


def pruefe_inhalt(erwartet, inhalt):
    """Geparste Word-Inhalte gegen die erwarteten Meta-Daten prüfen
    (nach der Einbahnstraße Word→PDF werden Nummer/Titel/Empfänger erst
    NACH dem Word-Speichern geprüft — hier, nicht mehr in der Software).
    Rückgabe: Liste von Abweichungs-Meldungen (leer = alles ok)."""
    fehler = []
    meta = inhalt.get("meta") or {}
    # Best-Effort-Prüfung: Nur GEFUNDENE Werte vergleichen — fehlt ein
    # Wert im geparsten Dokument (anderes Layout, Label nicht erkennbar),
    # ist das kein Grund zur Warnung; der Beleg selbst wird dadurch
    # nicht verändert (uebernehme_in_record schreibt die Nummer nie).
    soll_nr = str(erwartet.get("nummer", "") or "")
    ist_nr = str(meta.get("nummer", "") or "")
    if soll_nr and ist_nr and ist_nr.replace(" ", "") \
            != soll_nr.replace(" ", ""):
        fehler.append(f"Belegnummer geändert: '{ist_nr}' statt '{soll_nr}'")
    ist_label = str(meta.get("nummer_label", "") or "").strip()
    soll_label = str(erwartet.get("nummer_label", "") or "").strip()
    if soll_label and ist_label and ist_label.rstrip(":") \
            != soll_label.rstrip(":"):
        fehler.append(f"Nummern-Label geändert: '{ist_label}' statt "
                      f"'{soll_label}'")
    soll_name = str(erwartet.get("empfaenger_name", "") or "").strip()
    if soll_name:
        zeilen = inhalt.get("empfaenger_zeilen") or []
        if zeilen and zeilen[0].strip() \
                and zeilen[0].strip() != soll_name:
            fehler.append(f"Empfänger geändert: '{zeilen[0].strip()}' "
                          f"statt '{soll_name}'")
    return fehler


def docx_inhalt(pfad, logo_pfad=None, qr_bytes=None):
    """DOCX lesen und die erkannten Bereiche als Dict zurückgeben:
    {items, freitext, empfaenger_zeilen, footer, titel, bilder}.
    'titel' = geänderter Dokumenttitel (erste große Überschrift),
    'bilder' = [(Dateiname, bytes)] aller im Dokument NEU eingebetteten
    Bilder (Positionen im Body; Nutzer darf im Word-Dokument Bilder
    verschieben/einfügen — sie werden mit übernommen).

    logo_pfad: Das vom Export eingebettete Firmen-Logo wird am INHALT
    gefiltert (Word benennt Medien beim Speichern um).
    qr_bytes: Dasselbe für den vom Export erzeugten Girocode — ohne
    Filter würde der QR-Code je Zyklus als Nutzer-Bild doppelt
    eingebettet."""
    with zipfile.ZipFile(pfad) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        rels_xml = b""
        try:
            rels_xml = z.read("word/_rels/document.xml.rels")
        except KeyError:
            pass
        media = {}
        try:
            for n in z.namelist():
                if n.startswith("word/media/"):
                    media[n.split("/", 2)[2]] = z.read(n)
        except Exception:
            pass
    body = root.find(W + "body")
    # rId -> Bild-Dateiname (media/xxx.png)
    rid_bild = {}
    if rels_xml:
        try:
            rns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
            for rel in ET.fromstring(rels_xml).iter(rns + "Relationship"):
                ziel = rel.get("Target", "")
                if ziel.startswith("media/"):
                    rid_bild[rel.get("Id")] = ziel.split("/", 1)[1]
        except Exception:
            pass

    items, freitext = [], []
    empf_zeilen = []
    meta_gefunden = {}
    tabellen = body.findall(".//" + W + "tbl")

    # ---------- Positionstabelle / Info-Block / Titel identifizieren ------
    # Reihenfolge im Dokument: Kopf(Firma+Logo), Titel-Absatz,
    # Info(Empfänger/Meta), evtl. Positions-Tabelle, Footer.
    pos_tbl = None
    info_tbl = None
    for tbl in tabellen:
        zeilen = tbl.findall(W + "tr")
        if not zeilen:
            continue
        kopf = _zellen(zeilen[0])
        n_spalten = len(kopf)
        if (n_spalten in (3, 4, 5, 6) and len(kopf) > 1
                and any(s in kopf[1] for s in
                        ("Artikel", "Beschreibung"))):
            pos_tbl = tbl
        elif (n_spalten == 2 and len(zeilen) == 1
              and re.search(r"(Datum:|Nr\.?:|Fällig|Bestellung:|Auftrag:)",
                            kopf[-1] or "")):
            info_tbl = info_tbl or tbl
            # Meta aus der rechten Zelle zurücklesen (Datum, Fällig, Nr.)
            for zeile in (kopf[-1] or "").split("\n"):
                zeile = zeile.strip()
                m = re.match(r"^Datum:\s*(.+)$", zeile, re.I)
                if m:
                    meta_gefunden["datum"] = m.group(1).strip()
                m = re.match(r"^Fällig(?:\s*(?:bis|am))?:\s*(.+)$",
                             zeile, re.I)
                if m:
                    meta_gefunden["faellig"] = m.group(1).strip()
                # Nummern-Label: 'Rechnungs-Nr.: …', 'Auftrags-Nr.: …'
                # oder schlicht 'Nummer: …' (Briefe/Mahnungen).
                m = re.match(r"^(Nummer|[^:]+(?:-Nr\.|Nr\.)):\s*(.+)$",
                             zeile, re.I)
                if m:
                    meta_gefunden["nummer"] = m.group(2).strip()
                    meta_gefunden["nummer_label"] = m.group(1).strip()

    # Titel = erster großer Absatz (Export: size=36 halbe Punkte)
    titel = ""
    for node in body.iter(W + "p"):
        sz = node.find(f".//{W}sz")
        if sz is not None and int(sz.get(W + "val", "0")) >= 30:
            t = _absatz_text(node).strip()
            if t:
                titel = t
                break
    # ---------------- Bilder (eingefügte/verschobene Grafiken) --------
    # Alle Drawing-Elemente des Bodys mit r:embed auslesen. Das vom
    # Export eingebettete Firmen-Logo darf NICHT als Nutzer-Bild
    # übernommen werden — Word benennt Medien beim Speichern aber um
    # ('image1.png', …), ein Namensfilter auf 'logo' greift daher nie.
    # Stattdessen wird der Inhalt verglichen: Das Logo wird vom Aufrufer
    # als Bytes mitgegeben (logo_bytes) bzw. per Pfad gelesen.
    bilder = []
    gesehen = set()
    logo_bytes = b""
    if logo_pfad and os.path.exists(logo_pfad):
        try:
            with open(logo_pfad, "rb") as fh:
                logo_bytes = fh.read()
        except OSError:
            logo_bytes = b""
    for blip in body.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
        rid = blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
        name = rid_bild.get(rid)
        if not name or name in gesehen or name not in media:
            continue
        gesehen.add(name)
        if logo_bytes and media[name] == logo_bytes:
            continue                      # Firmen-Logo (vom Export)
        if qr_bytes and media[name] == qr_bytes:
            continue                      # Girocode (vom Export)
        if not logo_bytes and name.lower().startswith("logo"):
            # Fallback (ohne Logo-Vergleich): alter Namensfilter
            continue
        bilder.append((name, media[name]))

    if pos_tbl is not None:
        zeilen = pos_tbl.findall(W + "tr")
        kopf = _zellen(zeilen[0])
        # Spaltenköpfe normalisieren ('MwSt.' → 'MwSt') — Word-Vorlagen
        # nutzen gern den Punkt, der native Builder ohne.
        idx = {name.replace(".", "").strip(): i
               for i, name in enumerate(kopf)}
        i_art = idx.get("Artikel / Beschreibung",
                        idx.get("Artikel", 1))
        i_mng = idx.get("Menge", 2)
        i_prs = idx.get("Einzelpreis")
        i_mws = idx.get("MwSt")
        mit_preisen = i_prs is not None and i_mws is not None
        for tr in zeilen[1:]:
            z = _zellen(tr)
            if len(z) <= max(i_art, i_mng):
                continue
            name, beschreibung = z[i_art], ""
            if "\n" in name:
                name, beschreibung = (t.strip() for t in
                                      name.split("\n", 1))
            it = {"name": name, "beschreibung": beschreibung,
                  "menge": _float(z[i_mng]) or 1}
            if mit_preisen:
                it["preis"] = _float(z[i_prs]) or 0.0
                it["mwst"] = _float(z[i_mws]) or 0.0
            items.append(it)

    # ---------- Absätze durchlaufen: Empfänger / Freitext / Footer -------
    # Positionstabelle (falls vorhanden) als Grenze; Freitext = Absätze
    # zwischen dem Meta-Block (Nummer/Datum/…) und der Tabelle, die nicht
    # ins Meta-Schema passen.
    meta_muster = re.compile(
        r"^(Rechnungs-|Quittungs-|Beleg-|Storno-|Gutschein-|Lieferschein-|"
        r"Auftrags-|Abonnement-|Bestell-|Nummer|Datum:|Fällig|Bestellung:|"
        r"Auftrag:|Zahlung:|IBAN:|BIC:|Kundennr:)",
        re.I)
    # Info-Tabelle zuerst (Empfänger links, Meta rechts) auslesen
    if info_tbl is not None:
        z = _zellen(info_tbl.findall(W + "tr")[0])
        if z and z[0]:
            empf_zeilen = [l for l in z[0].split("\n") if l.strip()]
    # Drei Phasen: freitext -> bemerkung (SWFooterStart) -> globaler
    # Footer (SWFooterGlobalStart). So werden Bemerkung und globaler
    # Footer getrennt zurückgelesen und beim nächsten Speichern NICHT
    # doppelt in die Bemerkung übernommen.
    phase = "freitext"
    bemerkung_zeilen, global_zeilen = [], []
    for kind, node in _lauf(body):
        if kind == "tbl":
            if node is pos_tbl:
                phase = "bemerkung"
            continue
        if node.find(
                f".//{W}bookmarkStart[@{W}name='SWFooterStart']") \
                is not None:
            phase = "bemerkung"
            continue
        if node.find(f".//{W}bookmarkStart"
                     f"[@{W}name='SWFooterGlobalStart']") \
                is not None:
            phase = "global"
            continue
        # Rohtext (ohne strip) — Leerzeilen (Enter) bleiben erhalten,
        # damit Absätze im Word-Dokument nicht zusammenrücken.
        roh = _absatz_text(node)
        txt = roh.strip()
        if phase != "freitext" and not roh.strip("\u00a0"):
            # Leerzeile in Bemerkung/Global: als leere Zeile übernehmen
            (bemerkung_zeilen if phase == "bemerkung" else global_zeilen) \
                .append("")
            continue
        if not txt or txt in (" ",):
            continue
        if phase == "freitext" and node.find(".//" + W + "drawing") \
                is not None:
            continue                       # Logo-Absatz (im Kopf)
        if phase == "freitext":
            if meta_muster.match(txt):
                # Meta-Zeile außerhalb einer Info-Tabelle (Brief-,
                # Kassenbon-Vorlagen): Werte trotzdem zurücklesen.
                for zeile in txt.split("\n"):
                    zeile = zeile.strip()
                    m = re.match(r"^Datum:\s*(.+)$", zeile, re.I)
                    if m:
                        meta_gefunden.setdefault(
                            "datum", m.group(1).strip())
                        continue
                    m = re.match(r"^Fällig(?:\s*(?:bis|am))?:\s*(.+)$",
                                 zeile, re.I)
                    if m:
                        meta_gefunden.setdefault(
                            "faellig", m.group(1).strip())
                        continue
                    m = re.match(
                        r"^(Nummer|[^:]+(?:-Nr\.|Nr\.)):\s*(.+)$",
                        zeile, re.I)
                    if m:
                        meta_gefunden.setdefault(
                            "nummer", m.group(2).strip())
                        meta_gefunden.setdefault(
                            "nummer_label", m.group(1).strip())
                continue
            # Der Dokumenttitel (erste große Überschrift, z. B. 'Rechnung',
            # 'Brief', 'Lieferschein') gehört nicht in den Freitext.
            if not freitext and txt == titel:
                continue
            freitext.append(txt)
        else:
            # Summen-, Zahlungs-, Kassen- und Unterschriftszeilen nach
            # der Tabelle überspringen (die Vorlagen stehen diese nach
            # der Positionstabelle — sie gehören nicht zur Bemerkung).
            # ZEILENWEISE: mehrzeilige Blöcke (Unterschrifts-Platzhalter
            # mit '_' + 'Ort, Datum / Unterschrift') sollen nicht als
            # Ganzes durchrutschen, nur weil die erste Zeile kein
            # Label trägt.
            skipped = False
            for zeile in txt.split("\n"):
                z = zeile.strip()
                if not z:
                    continue
                if re.match(
                        r"^(Netto:|MwSt|Gesamt:|Steueraufschlüsselung:|"
                        r"Zahlung:|IBAN:|BIC:|Kasse:|Terminal:|Trinkgeld:|"
                        r"Rückgeld:|Gegeben:|Kartenzahlung:|"
                        r"Ort, Datum\b[^:]*$)", z, re.I) \
                        or re.fullmatch(r"_+", z.replace(" ", "")):
                    continue
                if re.fullmatch(
                        r"(Unterschrift(\s+(Empfänger|Aussteller))?|"
                        r"Ort, Datum(/\s*Unterschrift)?)", z, re.I):
                    continue
                if z.startswith("Die Ware wurde vollständig"):
                    continue          # statischer Lieferschein-Satz
                (bemerkung_zeilen if phase == "bemerkung"
                 else global_zeilen).append(z)
                skipped = True
            if not skipped and txt:
                continue

    # Fallback für Dateien ohne Marke (ältere Exporte): Ohne Tabelle und
    # ohne SWFooterStart bleibt der Text Freitext (sicherer Default);
    # der Aufrufer leitet den globalen Footer ggf. aus footer_notes ab.

    bemerkung = "\n".join(bemerkung_zeilen).strip("\n").strip()
    global_txt = "\n".join(global_zeilen).strip("\n").strip()
    return {"items": items, "freitext": freitext,
            "empfaenger_zeilen": empf_zeilen,
            "bemerkung": bemerkung,
            "global_footer": global_txt,
            # Abwärtskompatibilität: 'footer' = Bemerkung (ohne den
            # globalen Footer — der wird vom Aufrufer ergänzt).
            "footer": ([bemerkung] if bemerkung else []),
            "titel": titel, "bilder": bilder, "meta": meta_gefunden}


# Alias (interne Kurzform)
_docx_inhalt = docx_inhalt


def _norm_items(items):
    """Positionsliste vergleichbar machen (floats gerundet)."""
    out = []
    for it in items:
        try:
            menge = round(float(it.get("menge", 0) or 0), 3)
        except (TypeError, ValueError):
            menge = 0.0
        try:
            preis = round(float(it.get("preis", 0) or 0), 4)
        except (TypeError, ValueError):
            preis = 0.0
        try:
            mwst = round(float(it.get("mwst", 0) or 0), 3)
        except (TypeError, ValueError):
            mwst = 0.0
        out.append((str(it.get("name", "")),
                    str(it.get("beschreibung", "")), menge, preis, mwst,
                    str(it.get("text", ""))))
    return out


def uebernehme_in_record(rec, inhalt):
    """Geparste Word-Inhalte auf einen Beleg-Record anwenden.

    Änderungen werden nur übernommen, wenn sie sich vom alten Stand
    unterscheiden (verhindert Fehlalarme durch rein formale Rundungs-
    unterschiede). Rabatt-Zeilen bleiben unangetastet; ohne Preisspalten
    in der Datei (Preise-aus-Dokumente) bleiben die alten Preise/MwSt
    erhalten. Rückgabe: True, wenn der Record geändert wurde.
    """
    alt = list(rec.get("items") or [])
    rabatt = [dict(it) for it in alt
              if str(it.get("name", "")).startswith("Rabatt")]
    echte_alt = [dict(it) for it in alt
                 if it.get("text") != "Freitext"
                 and not str(it.get("name", "")).startswith("Rabatt")]
    neu = []
    for i, it in enumerate(inhalt["items"]):
        if "preis" not in it and i < len(echte_alt):
            basis = echte_alt[i]
            it = dict(basis,
                      name=it.get("name") or basis.get("name", ""),
                      beschreibung=it.get("beschreibung", ""),
                      menge=it.get("menge", basis.get("menge", 1)))
        neu.append(it)
    neue_items = []
    ft = "\n\n".join(inhalt["freitext"]).strip()
    if ft:
        neue_items.append({"name": "", "text": "Freitext",
                           "beschreibung": ft, "menge": 1, "preis": 0.0,
                           "mwst": 0.0, "aus_lager": False})
    neue_items.extend(neu)
    neue_items.extend(rabatt)
    geaendert = _norm_items(neue_items) != _norm_items(alt)

    # Bemerkung und globaler Footer getrennt zurücklesen (der Export
    # markiert beide Bereiche einzeln). footer_notes (das komponierte
    # PDF-Feld) wird NEU gesetzt: Bemerkung + globaler Footer — so
    # verdoppelt sich der globale Footer beim nächsten Speichern nicht.
    bem_neu = ((inhalt.get("bemerkung")
                or "\n".join(inhalt.get("footer") or [])).strip())
    global_txt = (inhalt.get("global_footer") or "").strip()
    # Altlasten: globalen Footer aus der Bemerkung herausfiltern
    # (frühere Zyklen haben ihn dort angehängt).
    bem_neu = _ohne_global_zeilen(bem_neu, global_txt)
    if bem_neu != str(rec.get("bemerkung", "") or "").strip():
        rec["bemerkung"] = bem_neu
        geaendert = True
    if not global_txt:
        # Export ohne Marke (ältere Datei): globalen Footer ableiten —
        # die alten footer_notes sind 'Bemerkung\nGlobalerFooter'; was
        # über der Bemerkung hinausgeht, war der globale Teil.
        alt = str(rec.get("footer_notes", "") or "").strip()
        if alt and alt.startswith(bem_neu) and len(alt) > len(bem_neu):
            global_txt = alt[len(bem_neu):].strip()
    # footer_notes = saubere Komposition: Bemerkung (ohne Global-Zeilen,
    # s. o.) + globaler Footer. Da die Bemerkung bereits bereinigt ist,
    # ist das idempotent — der globale Footer erscheint genau EINMAL,
    # über beliebig viele Export/Import-Zyklen.
    alt_notes = str(rec.get("footer_notes", "") or "").strip()
    footer_neu = "\n".join(z for z in (bem_neu, global_txt) if z)
    if footer_neu != alt_notes:
        rec["footer_notes"] = footer_neu
        geaendert = True
    zeilen = [z.strip() for z in (inhalt.get("empfaenger_zeilen") or [])
              if z.strip() and not z.strip().lower().startswith("kundennr:")]
    if zeilen:
        empf = dict(rec.get("empfaenger") or {})
        # Das Empfänger-LAND druckt der Export als letzte Adresszeile —
        # es darf beim Re-Import NICHT als Adresszeile absorbiert
        # werden (sonst wächst der Empfängerblock mit jedem Word-
        # Speichern: 'Weg 5' → 'Weg 5, DE' → 'Weg 5, DE, DE' …).
        land = str(empf.get("land") or "").strip()
        if land and zeilen[-1].lower() == land.lower() \
                and (len(zeilen) - 1) == len(
                    [z for z in (empf.get("adresse_zeilen") or [])
                     if z.strip()]) + 1:
            zeilen = zeilen[:-1]
        alt_zeilen = ([empf.get("name", "")] 
                      if empf.get("name") else []) \
            + [z for z in (empf.get("adresse_zeilen") or []) if z.strip()]
        if zeilen != alt_zeilen:
            empf["name"] = zeilen[0]
            empf["adresse_zeilen"] = [z for z in zeilen[1:]]
            rec["empfaenger"] = empf
            geaendert = True

    meta = inhalt.get("meta") or {}
    if meta.get("faellig") and meta["faellig"] != rec.get("faellig"):
        rec["faellig"] = meta["faellig"]
        geaendert = True
    # Globaler Footer: Hat der Nutzer die Danke-/Footer-Zeile im Word-
    # Dokument geändert, wird die Änderung als PRO-BELEG Override
    # übernommen (sonst würde sie beim nächsten Generieren vom globalen
    # Text aus den Einstellungen überschrieben — 'Word-Änderung
    # verschwindet'). Semantik wie beim Titel-Override: 'global_footer_
    # erwartet' ist der Text, den der Export GEDRUCKT hat (mit evtl.
    # aktivem Override), 'global_footer_basis' der ohne Override.
    # 1. geparst == erwartet: unverändert → Override bleibt, wie er ist
    #    (KEIN Zurücksetzen — sonst würde ein aktives Override sofort
    #    wieder verschwinden).
    # 2. geparst != erwartet && geparst != Override: neue Änderung →
    #    Override setzen/aktualisieren.
    # 3. geparst == Basis && Override aktiv: zurückgesetzt → Override
    #    löschen. Reihenfolge wichtig: Erst die Basis prüfen (Rückset-
    #    zung), sonst würde g_neu != erwartet als 'neue Änderung' das
    #    gerade abgebaute Override sofort wieder setzen.
    g_erw = (inhalt.get("global_footer_erwartet") or "").strip()
    g_basis = (inhalt.get("global_footer_basis") or "").strip()
    g_neu = (inhalt.get("global_footer") or "").strip()
    if g_erw and g_neu:
        alt_ov = str(rec.get("global_footer_override", "") or "").strip()
        if g_basis and g_neu == g_basis and alt_ov:
            del rec["global_footer_override"]
            geaendert = True
        elif g_neu != g_erw and g_neu != alt_ov and g_neu != g_basis:
            rec["global_footer_override"] = g_neu
            geaendert = True
    # Geänderter Dokumenttitel (erste große Überschrift in Word) ->
    # pro-Dokument Override. Vergleichsbasis ist der ERWARTETE Titel
    # (inhalt['titel_erwartet'], vom Export mitgegeben) — nur eine echte
    # Abweichung setzt den Override; zurückgeändert in Word räumt den
    # Override wieder ab.
    neuer_titel = (inhalt.get("titel") or "").strip()
    erwartet_titel = (inhalt.get("titel_erwartet") or "").strip()
    override = str(rec.get("pdf_titel_override", "") or "").strip()
    # Semantik: 'titel_erwartet' ist der Titel, den der Export GEDRUCKT
    # hat (mit Override, falls aktiv). Drei Fälle:
    # 1. geparst == erwartet: nichts geändert -> Override bleibt, wie er
    #    ist (WEDER setzen noch löschen).
    # 2. geparst != erwartet und geparst != Override: neue Titel-Änderung
    #    -> Override setzen/aktualisieren.
    # 3. Rücksetzung auf den Basis-Titel erkennt man NUR über die extra
    #    Marke 'titel_override_basis' (Basis-Titel ohne Override), die
    #    der Export mitliefert — geparst == Basis && Override aktiv ->
    #    Override löschen.
    basis_titel = (inhalt.get("titel_override_basis") or "").strip()
    if neuer_titel and erwartet_titel and neuer_titel == erwartet_titel:
        # Fall 1: unverändert — Override bleibt genau wie er ist.
        pass
    elif neuer_titel and basis_titel and neuer_titel == basis_titel \
            and override:
        # Fall 2: zurückgesetzt auf den Basis-Titel -> Override abbauen.
        del rec["pdf_titel_override"]
        geaendert = True
    elif neuer_titel and erwartet_titel and neuer_titel != erwartet_titel:
        # Fall 3: neue/andere Titel-Änderung -> Override setzen.
        if neuer_titel != override:
            rec["pdf_titel_override"] = neuer_titel
            geaendert = True
    # Neu eingefügte Bilder aus Word (z. B. Fotos, Stempel) mitführen.
    # Dedup am INHALT: Word benennt Medien bei jedem Speichern um
    # ('image1.png', …) — ein reiner (Name, Bytes)-Vergleich würde
    # dasselbe Bild unter neuem Namen immer wieder neu anfügen.
    for name, daten in inhalt.get("bilder") or []:
        b64_neu = _b64(daten)
        bild_liste = rec.setdefault("bilder", [])
        if any(b.get("daten_b64") == b64_neu for b in bild_liste):
            continue                      # Inhalt schon im Record
        bild_liste.append({"name": name, "daten_b64": b64_neu,
                           "typ": "word"})
        geaendert = True
    if meta.get("datum"):
        from datetime import datetime
        try:
            datetime.strptime(meta["datum"], "%d.%m.%Y")
        except ValueError:
            meta = dict(meta, datum=None)
        else:
            if rec.get("datum") != meta["datum"]:
                rec["datum"] = meta["datum"]
                geaendert = True

    if geaendert:
        rec["items"] = neue_items
        if rec.get("typ") != "Lieferschein":
            gesamt = round(sum(
                float(it.get("menge", 0) or 0)
                * float(it.get("preis", 0) or 0)
                for it in neue_items if it.get("text") != "Freitext"), 2)
            rec["gesamtbetrag"] = gesamt
    return geaendert


def _lauf(body):
    """Body-Kinder in Dokumentreihenfolge: ('p'|'tbl', node)."""
    for node in body:
        tag = node.tag
        if tag == W + "p":
            yield "p", node
        elif tag == W + "tbl":
            yield "tbl", node


# --------------------------------------------------- Word-Version als Beleg-Vorlage

# Statische Textmarken je Vorlage-Skelett: An diesen Texten rund um die
# Platzhalter wird die Software-Struktur im Word-Dokument wiedererkannt,
# damit die gefüllten Werte beim erneuten Generieren durch die
# Platzhalter ersetzt werden können (Layout des Nutzers bleibt
# vollständig erhalten — nur die dynamischen Werte werden wieder
# variabel).
_MARKEN = (  # (Marke, Platzhalter)
    ("Rechnungs-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Quittungs-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Beleg-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Storno-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Gutschein-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Lieferschein-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Auftrags-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Abonnement-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Bestell-Nr.: ", "{{nummer_label}}: {{nummer}}"),
    ("Datum: ", "Datum: {{datum}}"),
    ("Fällig: ", "Fällig: {{faellig}}"),
    ("Fällig bis: ", "Fällig bis: {{faellig}}"),
    ("Intervall: ", "Intervall: {{abo.intervall}}"),
    ("Laufzeit: ", "Laufzeit: {{abo.laufzeit}}"),
    ("Abrechnung: ", "Abrechnung: {{abo.abrechnung}}"),
    ("Versanddatum: ", "Versanddatum: {{lieferung.datum}}"),
    ("Versand: ", "Versand: {{lieferung.methode}}"),
    ("Sendungsverfolgung: ", "Sendungsverfolgung: {{lieferung.tracking}}"),
    ("Gutscheinwert: ", "Gutscheinwert: {{gutschein.wert}}"),
    ("Gutscheincode: ", "Gutscheincode: {{gutschein.code}}"),
    ("Betrag: ", "Betrag: {{summe_brutto}}"),
    ("Netto: ", "Netto: {{summe_netto}}"),
    ("MwSt.: ", "MwSt.: {{mwst_summe}}"),
    ("MwSt: ", "MwSt: {{mwst_summe}}"),
    ("Gesamt: ", "Gesamt: {{summe_brutto}}"),
    ("Kasse: ", "Kasse: {{kasse.zahlart}}"),
    ("Terminal: ", "Terminal: {{kasse.terminal}}"),
    ("Trinkgeld: ", "Trinkgeld: {{kasse.trinkgeld}}"),
    ("Rückgeld: ", "Rückgeld: {{kasse.rueckgeld}}"),
    ("Gegeben: ", "Gegeben: {{kasse.gegeben}}"),
    ("Kartenzahlung: ", "Kartenzahlung: {{kasse.karte}}"),
)


# Platzhalter, deren Zellen/Zeilen von fill.py je Beleg neu aufgebaut
# werden (Tabelle + Marotten): Sie werden im Word-Text MARKIERT statt
# ersetzt, damit der Fill-Lauf sie sauber neu belegen kann.
_ITEMS_MARKEN = ("Pos", "Artikel / Beschreibung", "Artikel", "Menge",
                 "Einzelpreis", "MwSt.", "MwSt", "Gesamt", "Bezeichnung",
                 "Artikelnr", "Betrag")


def _footer_bereiche_dynamisieren(d):
    """Bemerkung-/Global-Footer-Bereiche des Dokuments wieder dynamisch
    machen: Die Absätze zwischen den SWFooter-Marken (SWFooterStart,
    SWFooterGlobalStart) tragen die GEFÜLLTEN Werte — ihr erster Absatz
    wird zum {{bemerkung}}- bzw. {{global_footer}}-Platzhalter
    zurückgebaut, weitere Absätze des Bereichs entfernt. Künftige
    Generierungen setzen dort die AKTUELLEN Werte ein (Bemerkung aus
    dem Editor, globaler Footer aus Einstellungen oder pro-Beleg-
    Override), während Absatz-Formatierung/Positionierung erhalten
    bleiben. Text außerhalb der Bereiche bleibt unangetastet.

    Rückgabe: (document_xml, anzahl_dynamisierter_Bereiche)."""
    try:
        import lxml.etree as ET
    except ImportError:
        return d, 0
    W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    W_ = "{%s}" % W_NS
    XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
    try:
        root = ET.fromstring(d.encode("utf-8"))
    except Exception:
        return d, 0
    body = root.find(W_ + "body")
    if body is None:
        return d, 0
    # Struktur-Zeilen, die NIE zum Footer-Wert gehören (Summen-, Zahl-,
    # Unterschriftsblock — dieselbe Skip-Liste wie im Parser).
    struktur = re.compile(
        r"^(Netto:|MwSt|Gesamt:|Steueraufschlüsselung:|Zahlung:|IBAN:|"
        r"BIC:|Kasse:|Terminal:|Trinkgeld:|Rückgeld:|Gegeben:|"
        r"Kartenzahlung:|Ort, Datum\b)", re.I)

    def _atext(el):
        return "".join(t.text or "" for t in el.iter(W_ + "t"))

    def _platzhalter_absatz(text):
        p = ET.Element(W_ + "p")
        r = ET.SubElement(p, W_ + "r")
        t = ET.SubElement(r, W_ + "t")
        t.set(XML_SPACE, "preserve")
        t.text = text
        return p

    def _marke_absaetze(name):
        for p in body.iter(W_ + "p"):
            if p.find(f".//{W_}bookmarkStart[@{W_}name='{name}']") \
                    is not None:
                yield p

    def _carrier(p, platzhalter):
        """Absatz zum Platzhalter-Träger machen. False = ungeeignet
        (leer/Struktur/Bild) oder bereits dynamisiert."""
        ts = list(p.iter(W_ + "t"))
        if not ts:
            return False
        if all((t.text or "") == platzhalter for t in ts):
            return False                    # schon dynamisiert
        if p.find(".//" + W_ + "drawing") is not None:
            return False                    # Bilder unangetastet
        txt = _atext(p).strip()
        if not txt or struktur.match(txt):
            return False
        ts[0].text = platzhalter
        ts[0].set(XML_SPACE, "preserve")
        for t in ts[1:]:
            t.text = ""
        # <w:br/>-Zeilenreste mehrzeiliger Altwerte entfernen:
        for br in list(p.iter(W_ + "br")):
            el = br.getparent()
            if el is not None:
                el.remove(br)
        return True

    anzahl = 0
    glob_start = list(_marke_absaetze("SWFooterGlobalStart"))
    # --- Bemerkungsbereich: SWFooterStart → SWFooterGlobalStart/Ende --
    for start in _marke_absaetze("SWFooterStart"):
        parent = start.getparent()
        if parent is None:
            continue
        geschw = list(parent)
        try:
            i = geschw.index(start)
        except ValueError:
            continue
        ende = len(geschw)
        for j in range(i + 1, len(geschw)):
            if geschw[j] in glob_start or geschw[j].tag in (
                    W_ + "tbl", W_ + "sectPr"):
                ende = j
                break
        bereich = [e for e in geschw[i + 1:ende] if e.tag == W_ + "p"]
        if bereich and _carrier(bereich[0], "{{bemerkung}}"):
            for extra in bereich[1:]:
                parent.remove(extra)
            anzahl += 1
        elif not bereich:
            # Leerer Bereich (keine Bemerkung im exportierten Dokument):
            # Platzhalter-Absatz einfügen, damit spätere Editor-Bemerkun-
            # gen in der Word-Version wieder erscheinen.
            parent.insert(i + 1, _platzhalter_absatz("{{bemerkung}}"))
            anzahl += 1
        elif not list(bereich[0].iter(W_ + "t")) \
                and bereich[0].find(".//" + W_ + "drawing") is None:
            # Leeren Absatz zum Träger machen (Platzhalter-Run einsetzen):
            r = ET.SubElement(bereich[0], W_ + "r")
            t = ET.SubElement(r, W_ + "t")
            t.set(XML_SPACE, "preserve")
            t.text = "{{bemerkung}}"
            for extra in bereich[1:]:
                parent.remove(extra)
            anzahl += 1
    # --- Globaler Bereich: SWFooterGlobalStart → Struktur/Ende --------
    for g in glob_start:
        parent = g.getparent()
        if parent is None:
            continue
        geschw = list(parent)
        try:
            i = geschw.index(g)
        except ValueError:
            continue
        bereich = []
        for j in range(i + 1, len(geschw)):
            e = geschw[j]
            if e.tag in (W_ + "sectPr", W_ + "tbl"):
                break
            if e.tag == W_ + "p":
                txt = _atext(e).strip()
                if struktur.match(txt):
                    break
                bereich.append(e)
        if bereich and _carrier(bereich[0], "{{global_footer}}"):
            for extra in bereich[1:]:
                parent.remove(extra)
            anzahl += 1
        elif not bereich:
            # Leerer globaler Bereich: Platzhalter-Absatz einfügen (sonst
            # kann künftige Generierung den Footer dort nicht einsetzen).
            parent.insert(i + 1, _platzhalter_absatz("{{global_footer}}"))
            anzahl += 1
    if not anzahl:
        return d, 0
    return ET.tostring(root, xml_declaration=True, encoding="UTF-8",
                       standalone=True).decode("utf-8"), anzahl


def _platzhalter_wiederherstellen(docx_pfad, global_footer=None):
    """In der (in Word geänderten) Beleg-DOCX die gefüllten Werte durch
    die Platzhalter der Software ersetzen — HEURISTISCH über die
    Meta-Marken: Zeilen, die mit einer bekannten Marke beginnen,
    bekommen den Platzhalter-Text zurück. Empfänger-/Firmen- und
    Positions-Inhalte bleiben als LITERALER Text stehen (der Nutzer
    hat sie evtl. umformuliert); sie werden beim nächsten Fill NICHT
    angetastet, weil sie keine Marken tragen.

    Rückgabe: Anzahl wiederhergestellter Platzhalter (0 = nichts
    erkannt — dann keine Word-Version speichern)."""
    import re
    import zipfile
    with zipfile.ZipFile(docx_pfad) as z:
        teile = {n: z.read(n) for n in z.namelist()}
    d = teile["word/document.xml"].decode("utf-8")
    anzahl = 0
    # Zeilenweise über <w:t>-Inhalte: Wir ersetzen nur GANZE Textknoten,
    # deren Text mit einer Marke beginnt (Zeilenanfang). Das ist bewusst
    # konservativ: Fließtext des Nutzers bleibt unangetastet.
    for marke, platzhalter in _MARKEN:
        # Word zerlegt Text über Runs — wir matchen am XML-String gegen
        # '>Marke…<'-Grenzen innerhalb von <w:t>-Elementen.
        # Nur ersetzen, wenn der REST der Zeile NICHT schon ein
        # Platzhalter ist (Idempotenz bei erneutem Speichern).
        muster = re.compile(
            r"(<w:t[^>]*>)" + re.escape(marke) + r"([^<]*)(</w:t>)")

        def _ers(m, _p=platzhalter):
            rest = m.group(2)
            if "{{" in rest:
                return m.group(0)      # schon Platzhalter
            return m.group(1) + _p + m.group(3)

        d, n = muster.subn(_ers, d)
        anzahl += n
    # Globaler Footer dynamisieren: Die (aus Word adoptierte) Danke-Zeile
    # wird wieder zum {{global_footer}}-Platzhalter — sonst friert der
    # Fill den Text als LITERAL ein und künftige Einstellungs-/Bemerkungs-
    # Änderungen wirkten nicht mehr. Nur GANZE <w:t>-Knoten, deren Text
    # EXAKT dem Override (bzw. dem verbreiteten Standardtext) entspricht —
    # nutzerformulierter Fließtext bleibt unangetastet.
    kandidaten = []
    if global_footer:
        kandidaten.append(str(global_footer).strip())
    kandidaten.append("Danke für Ihren Einkauf!")
    for k in kandidaten:
        if not k or "{{" in k:
            continue
        d, n2 = re.subn(
            r"(<w:t[^>]*>)" + re.escape(k) + r"(</w:t>)",
            lambda m: m.group(1) + "{{global_footer}}" + m.group(2), d)
        anzahl += n2
    # Fußzeilen-Marker für Bemerkung/global wiederherstellen (Werte dort
    # sind je Beleg dynamisch):
    if teile.get("word/footer1.xml"):
        f = teile["word/footer1.xml"].decode("utf-8")
        f2 = re.sub(r"(<w:t[^>]*>)[^<]*(</w:t>)",
                    lambda m: m.group(1) + "{{typ}} \u00b7 {{firma.name}}"
                    + m.group(2), f, count=1)
        if "{{" in f2 and f2 != f:
            teile["word/footer1.xml"] = f2.encode("utf-8")
            anzahl += 1
    # Bemerkung-/Global-Bereiche zwischen den SWFooter-Marken wieder
    # dynamisch machen (dort stehen die gefüllten Werte):
    d, n_bereiche = _footer_bereiche_dynamisieren(d)
    anzahl += n_bereiche
    if not anzahl:
        return 0
    teile["word/document.xml"] = d.encode("utf-8")
    tmp = docx_pfad + ".platzhalter"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n, daten in teile.items():
            z.writestr(n, daten)
    os.replace(tmp, docx_pfad)
    return anzahl


def _items_block_wiederherstellen(docx_pfad):
    """Die Positionstabelle des Word-Dokuments wieder dynamisch machen:
    Die Literal-Zeilen der Positionen (alles nach der Kopfzeile) werden
    durch EINE Schablonen-Zeile mit {{item.*}} ersetzt. fill.py erkennt
    diese freie Schablonentabelle (ohne {{items}}-Marker) und dupliziert
    die Schablone je Position — so tragen künftige Generierungen die
    AKTUELLEN Positionen ein, während Spaltenbreiten/Formatierung der
    Kopfzeile erhalten bleiben.

    Implementierung über lxml (robust gegen Attribut-Varianten in
    <w:tr>/<w:tc>): Tabelle mit Artikel-/Mengen-Kopf finden, alle
    <w:tr> nach der ersten entfernen, Schablonen-Zeile passend zur
    Spaltenzahl einsetzen.

    Rückgabe: True, wenn eine Schablone eingesetzt wurde."""
    import zipfile
    import lxml.etree as ET
    W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    W_ = "{%s}" % W_NS
    with zipfile.ZipFile(docx_pfad) as z:
        teile = {n: z.read(n) for n in z.namelist()}
    root = ET.fromstring(teile["word/document.xml"])

    def zelltext(tc):
        return "".join(t.text or "" for t in tc.iter(W_ + "t")).strip()

    for tbl in root.iter(W_ + "tbl"):
        zeilen = tbl.findall(W_ + "tr")
        if len(zeilen) < 2:
            continue
        kopf = [zelltext(tc) for tc in zeilen[0].findall(W_ + "tc")]
        if "Menge" not in kopf or not any(
                k.startswith("Artikel") or k == "Bezeichnung"
                for k in kopf):
            continue
        n_spalten = len(kopf)
        if n_spalten == 6:      # Pos/Artikel/Menge/Preis/MwSt/Gesamt
            felder = ("{{item.pos}}", "{{item.name}}", "{{item.menge}}",
                      "{{item.preis}}", "{{item.mwst}}", "{{item.gesamt}}")
        elif n_spalten == 5:    # Artikel/Menge/Preis/MwSt/Gesamt
            felder = ("{{item.name}}", "{{item.menge}}", "{{item.preis}}",
                      "{{item.mwst}}", "{{item.gesamt}}")
        elif n_spalten == 4:    # Pos/Artikel/Artikelnr/Menge
            felder = ("{{item.pos}}", "{{item.name}}",
                      "{{item.artikelnr}}", "{{item.menge}}")
        elif n_spalten == 3:    # Artikel/Artikelnr/Menge o. ä.
            felder = ("{{item.name}}", "{{item.artikelnr}}",
                      "{{item.menge}}")
        else:
            continue
        # Schablonen-Zeile bauen (Zellen je Feld, einfacher Absatz):
        tr = ET.Element(W_ + "tr")
        for feld in felder:
            tc = ET.SubElement(tr, W_ + "tc")
            p = ET.SubElement(tc, W_ + "p")
            r = ET.SubElement(p, W_ + "r")
            t = ET.SubElement(r, W_ + "t")
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            t.text = feld
        # Alle Zeilen nach der Kopfzeile entfernen, Schablone einsetzen:
        for tr_alt in zeilen[1:]:
            tbl.remove(tr_alt)
        tbl.append(tr)
        teile["word/document.xml"] = ET.tostring(
            root, xml_declaration=True, encoding="UTF-8", standalone=True)
        tmp = docx_pfad + ".items"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for n, daten in teile.items():
                z.writestr(n, daten)
        os.replace(tmp, docx_pfad)
        return True
    return False


def word_version_pfad(rec):
    """Pfad der Word-Vorlagen-Version des Belegs (Datenverzeichnis,
    ohne Existenzgarantie)."""
    import re as _re
    safe = _re.sub(r"[^\w-]+", "_",
                   f"{rec.get('typ', 'Beleg')}_{rec.get('rechnungsnummer', '')}",
                   flags=_re.UNICODE).strip("_")
    try:
        import core.storage as _S
        basis = getattr(_S, "DATA_DIR")
    except Exception:
        basis = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(basis, "word_versionen", safe + ".docx")


def verwaiste_word_versionen(alle_belege):
    """Word-Roundtrip-Dateien ohne zugehörigen Beleg — die Belege
    sind gelöscht/geändert, die Dateien liegen nutzlos im
    Datenverzeichnis. Rückgabe: Liste absoluter Pfade."""
    import re as _re
    try:
        import core.storage as _S
        basis = _S.DATA_DIR
    except Exception:
        basis = os.path.dirname(os.path.abspath(__file__))
    dir_p = os.path.join(basis, "word_versionen")
    if not os.path.isdir(dir_p):
        return []
    gueltig = set()
    for rec in alle_belege or []:
        safe = _re.sub(r"[^\w-]+", "_",
                       f"{rec.get('typ', 'Beleg')}"
                       f"_{rec.get('rechnungsnummer', '')}",
                       flags=_re.UNICODE).strip("_")
        gueltig.add(safe.lower())
    tote = []
    for name in os.listdir(dir_p):
        if not name.lower().endswith(".docx"):
            continue
        if name[:-5].lower() not in gueltig:
            tote.append(os.path.join(dir_p, name))
    return tote


def word_version_speichern(pfad, rec):
    """Die in Word geänderte Datei als Layout-Version des Belegs
    sichern: Platzhalter werden heuristisch wiederhergestellt, damit
    zukünftige Generierungen (PDF/Vorschau/Druck) DIESE Datei füllen
    statt das System-Skelett — Layout-Änderungen des Nutzers in Word
    bleiben dauerhaft erhalten. Rückgabe: Pfad oder '' (nichts
    erkannt/gespeichert)."""
    try:
        version_pfad = word_version_pfad(rec)
        os.makedirs(os.path.dirname(version_pfad), exist_ok=True)
        shutil.copyfile(pfad, version_pfad)
        n = _platzhalter_wiederherstellen(
            version_pfad,
            global_footer=rec.get("global_footer_override"))
        if not n:
            os.remove(version_pfad)
            return ""
        # Positionstabelle wieder dynamisch machen (neue Positionen
        # des Belegs müssen in künftigen Generierungen erscheinen):
        try:
            _items_block_wiederherstellen(version_pfad)
        except Exception:
            pass
        return version_pfad
    except Exception:
        return ""
