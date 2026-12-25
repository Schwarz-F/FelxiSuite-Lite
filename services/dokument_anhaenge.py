"""Beleganlagen ohne Qt: sichere Ablage und mehrseitige PDF-Zusammenstellung.

SQLite speichert nur Metadaten; Binärdateien bleiben separat im jeweiligen
Datenverzeichnis und können mit dessen Backup gemeinsam gesichert werden.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
import shutil
import tempfile
import uuid

ERLAUBT = {".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".eml"}
MAX_BYTES = 50 * 1024 * 1024


def _data_root():
    from core.storage import data_dir
    return Path(data_dir()).resolve()


def _safe_path(eintrag):
    """Nur Dateien INNERHALB des verwalteten Anlagenverzeichnisses lesen."""
    raw = str(eintrag.get("datei") or "")
    root = _data_root()
    pfad = (root / raw).resolve()
    if not pfad.is_relative_to(root / "anhaenge") or pfad.suffix.lower() not in ERLAUBT:
        raise ValueError("Ungültiger oder nicht verwalteter Anlagepfad")
    return pfad


def _beleg_id(eintrag):
    return str(eintrag.get("id") or "")



def nummeriere_anhaenge(eintraege):
    """Sequential user-facing numbers, while preserving legacy references."""
    result = []
    for index, original in enumerate(eintraege or [], 1):
        e = dict(original)
        old = str(e.get("belegnr") or "").strip()
        if old and old != str(index) and not e.get("alte_belegnr"):
            e["alte_belegnr"] = old
        e["belegnr"] = str(index)
        result.append(e)
    return result


def vorbereiten(quellpfad, belegnummer="", bezeichnung=""):
    """Datei für spätere Übernahme vormerken (noch keine Dateioperation)."""
    pfad = Path(quellpfad).resolve(strict=True)
    if pfad.suffix.lower() not in ERLAUBT:
        raise ValueError("Erlaubt sind PDF-Dateien, Bilder und E-Mail-Dateien (EML).")
    if not pfad.is_file() or not 0 < pfad.stat().st_size <= MAX_BYTES:
        raise ValueError("Die Anlage ist leer, ungültig oder größer als 50 MB.")
    return {"id": uuid.uuid4().hex, "belegnr": str(belegnummer).strip(),
            "bezeichnung": str(bezeichnung or pfad.stem).strip(),
            "name": pfad.name, "quelle": str(pfad),
            **({"intern": True} if pfad.suffix.lower() == ".eml" else {})}


def persistieren(eintraege, dokument_id):
    """Vorgemerkte Dateien kopieren; bereits verwaltete Anlagen beibehalten.

    Jeder Eintrag enthält relative Dateipfade, damit Datenordner vollständig
    umgezogen werden können. Keine Duplikate/Überschreibung bei Kollisionen.
    Bei Fehlern nur während dieses Aufrufs neu angelegte Dateien löschen.
    """
    root = _data_root()
    base = root / "anhaenge"
    ident = str(dokument_id)
    if not ident or Path(ident).name != ident or ident in (".", ".."):
        raise ValueError("Ungültige Dokument-ID für Anlagen")
    dest = (base / ident).resolve()
    if dest.parent != base or base.resolve() != base:
        raise ValueError("Anlagenpfad außerhalb des verwalteten Verzeichnisses")
    erstellt, ergebnis = [], []
    try:
        for eintrag in eintraege or []:
            e = dict(eintrag)
            if e.get("quelle"):
                quelle = Path(e.pop("quelle")).resolve(strict=True)
                if not quelle.is_file() or quelle.suffix.lower() not in ERLAUBT or not 0 < quelle.stat().st_size <= MAX_BYTES:
                    raise ValueError(f"Anlage unzulässig: {quelle.name}")
                dest.mkdir(parents=True, exist_ok=True)
                datei_id = str(e.get("id") or uuid.uuid4().hex)
                if Path(datei_id).name != datei_id or datei_id in (".", ".."):
                    raise ValueError("Ungültige Anlagen-ID")
                ziel = dest / (datei_id + quelle.suffix.lower())
                if ziel.resolve().parent != dest:
                    raise ValueError("Anlagenpfad außerhalb des Dokumentverzeichnisses")
                if ziel.exists():
                    raise FileExistsError(ziel)
                with quelle.open("rb") as src, ziel.open("xb") as out:
                    # Schon beim Öffnen existiert die neue Datei. Auch bei
                    # Schreibabbruch muss die unvollständige Kopie weg.
                    erstellt.append(ziel)
                    shutil.copyfileobj(src, out, 1024 * 1024)
                e["datei"] = ziel.relative_to(root).as_posix()
                e["sha256"] = _hash(ziel)
            else:
                pfad = _safe_path(e)
                if not pfad.is_file():
                    raise FileNotFoundError(f"Anlage fehlt: {e.get('name', pfad.name)}")
                digest = _hash(pfad)
                if "sha256" in e and e["sha256"] != digest:
                    raise ValueError("Prüfsumme einer Anlage stimmt nicht")
                e["sha256"] = digest
            if Path(e["datei"]).suffix.lower() == ".eml":
                e["intern"] = True
            e.pop("quelle", None)
            ergebnis.append(e)
        return ergebnis
    except Exception:
        for f in erstellt:
            f.unlink(missing_ok=True)
        raise


def _hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _pdf_der_anlage(pfad):
    """PDF verlustfrei übernehmen; Bilder als PDF konvertieren."""
    import pymupdf
    if pfad.suffix.lower() == ".pdf":
        return pymupdf.open(str(pfad))
    from PIL import Image, ImageOps
    with Image.open(pfad) as bild:
        bild = ImageOps.exif_transpose(bild).convert("RGB")
        # Sehr große Scans auf sinnvolle Auflösung begrenzen.
        bild.thumbnail((3300, 4700))
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            temp = Path(tmp.name)
        try:
            bild.save(temp, "PDF", resolution=150)
            doc = pymupdf.open(str(temp))
            # Unabhängig von temporärer Datei (Bytes sind im Speicher).
            result = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
            doc.close()
            return result
        finally:
            temp.unlink(missing_ok=True)


# Seitenangaben des Hauptdokuments werden vor dem Anhängen durch Word
# typischerweise noch als "Seite 1 von 1" aufgelöst. Im PDF nach dem Merge
# muss die Gesamtzahl dagegen auch die angehängten Belegseiten umfassen.
_SEITENZAHL = re.compile(r"\bSeite\s*\d+\s*(?:von|/)\s*\d+\b", re.I)


def _alte_pdf_seitenzahl_entfernen(seite):
    """Entfernt nur alte Seitenzahlen im unteren Seitenbereich.

    Andere Fußzeilen-Inhalte (z. B. Anschrift/Impressum) bleiben erhalten.
    Rückgabe ist die Position des alten Zählers für den neuen Zähler.
    """
    import pymupdf

    funde = []
    for block in seite.get_text("dict").get("blocks", []):
        for zeile in block.get("lines", []):
            inhalt = "".join(span.get("text", "") for span in zeile.get("spans", []))
            treffer = _SEITENZAHL.search(inhalt)
            if not treffer:
                continue
            zeilen_rect = pymupdf.Rect(zeile["bbox"])
            if zeilen_rect.y0 < seite.rect.height * 0.72:
                continue
            # search_for liefert bei Word-Feldfunktionen mehrere Rechtecke
            # (Seite, PAGE, von, NUMPAGES) statt eines einzelnen zurück.
            fragmente = [r for r in seite.search_for(treffer.group(0))
                          if r.y0 >= seite.rect.height * 0.72]
            if fragmente:
                rect = pymupdf.Rect(fragmente[0])
                for fr in fragmente[1:]:
                    rect.include_rect(fr)
            else:
                rect = zeilen_rect
            groesse = next((float(span.get("size", 9))
                             for span in zeile.get("spans", [])
                             if span.get("text", "").strip()), 9.0)
            funde.append((rect, groesse))
    if not funde:
        return None

    for rect, _ in funde:
        seite.add_redact_annot(rect + (-1, -1, 1, 1), fill=(1, 1, 1))
    # Bilder und Linien im Umfeld einer alten Word-Seitenzahl NICHT löschen.
    seite.apply_redactions(images=0, graphics=0, text=0)
    rect, groesse = funde[-1]
    return rect.x1, rect.y1 - 0.5, max(8, min(groesse, 11))


def _gesamtseiten_eintragen(pdf):
    """Nummeriert das bereits zusammengestellte PDF durchgehend."""
    import pymupdf

    gesamt = len(pdf)
    for i, seite in enumerate(pdf, 1):
        alt = _alte_pdf_seitenzahl_entfernen(seite)
        text = f"Seite {i} von {gesamt}"
        groesse = alt[2] if alt else 9
        rechte_kante = alt[0] if alt else seite.rect.width - 26
        grundlinie = alt[1] if alt else seite.rect.height - 21
        breite = pymupdf.get_text_length(text, fontname="helv", fontsize=groesse)
        seite.insert_text((max(12, rechte_kante - breite), grundlinie), text,
                          fontsize=groesse, fontname="helv", color=(0.23, 0.23, 0.23),
                          overlay=True)


def _anhang_auf_a4(gesamt_pdf, original_pdf, seiten_index, nummer, eintrag, quelle):
    """Jede Anhänge-Seite wird proportional auf eine A4-Hochformatseite gelegt.

    Die Original-PDF-Seite wird als Vektorgrafik übernommen: kein
    Abschneiden, keine Verzerrung und kein Qualitätsverlust durch Rasterung.
    """
    import pymupdf

    a4 = pymupdf.paper_rect("a4")
    page = gesamt_pdf.new_page(width=a4.width, height=a4.height)
    page.insert_text((28, 29), f"Anlage {nummer}", fontsize=11,
                     fontname="helv", color=(0.05, 0.35, 0.22))
    beschreibung = str(eintrag.get("bezeichnung") or "Anhang")
    originalname = str(eintrag.get("name") or quelle.name)
    # Die Kopfzeile soll nicht über den Seitenrand hinauslaufen.
    kurz = (beschreibung + "  ·  " + originalname)[:110]
    page.insert_textbox(pymupdf.Rect(28, 37, a4.width - 28, 61), kurz,
                        fontsize=8.5, fontname="helv", color=(0.28, 0.28, 0.28))
    page.draw_line((28, 65), (a4.width - 28, 65), color=(0.68, 0.68, 0.68))
    inhalt = pymupdf.Rect(26, 76, a4.width - 26, a4.height - 40)
    page.show_pdf_page(inhalt, original_pdf, seiten_index, keep_proportion=True)


def ist_mailanlage(eintrag):
    """Originalmail bleibt intern, auch wenn alte Metadaten das Flag nicht enthalten."""
    return any(Path(str(eintrag.get(k) or "")).suffix.lower() == ".eml"
               for k in ("quelle", "datei", "name"))


def pdf_anlagen(eintraege):
    return [e for e in eintraege or [] if not e.get("intern") and not ist_mailanlage(e)]


def pdf_mit_anhaengen(basis_pdf, eintraege, ziel_pdf=None):
    """Hauptdokument + Anhänge als EIN durchgehend nummeriertes PDF.

    - Jeder Anhang (auch PDF im Sonderformat und Bildbelege) wird auf A4
      Hochformat eingepasst, ohne Inhalt abzuschneiden oder zu verzerren.
    - Die letzte Gesamtseitenzahl berücksichtigt alle Haupt- und
      Anhangsseiten, einschließlich mehrseitiger Anlagen.
    - Alte Word-Seitenzahlen werden ausschließlich im neuen PDF ersetzt.
      Das unveränderte Basis-PDF bleibt als Vorschau-Cache nutzbar.
    """
    eintraege = pdf_anlagen(nummeriere_anhaenge(eintraege))
    if not eintraege:
        if ziel_pdf is None or Path(basis_pdf).resolve() == Path(ziel_pdf).resolve():
            return str(basis_pdf)
        shutil.copyfile(basis_pdf, ziel_pdf)
        return str(ziel_pdf)

    import pymupdf
    src = Path(basis_pdf)
    if ziel_pdf is None:
        fd, ausgabe = tempfile.mkstemp(suffix=".pdf", prefix="sortware_anhang_")
        os.close(fd)
    else:
        ausgabe = str(ziel_pdf)
    fd, working = tempfile.mkstemp(suffix=".pdf", prefix="sortware_merge_",
                                    dir=Path(ausgabe).resolve().parent)
    os.close(fd)
    try:
        with pymupdf.open(str(src)) as basis:
            with pymupdf.open() as result:
                result.insert_pdf(basis)
                for eintrag in eintraege:
                    nummer = eintrag["belegnr"]
                    pfad = (Path(eintrag["quelle"]).resolve()
                            if eintrag.get("quelle") else _safe_path(eintrag))
                    if pfad.suffix.lower() not in ERLAUBT:
                        raise ValueError("Unzulässiger Anhang")
                    if not pfad.is_file():
                        raise FileNotFoundError(pfad)
                    if not 0 < pfad.stat().st_size <= MAX_BYTES:
                        raise ValueError("Die Anlage ist leer oder größer als 50 MB.")
                    if eintrag.get("sha256") and _hash(pfad) != eintrag["sha256"]:
                        raise ValueError("Prüfsumme einer Anlage stimmt nicht")
                    with _pdf_der_anlage(pfad) as beleg:
                        for index in range(len(beleg)):
                            _anhang_auf_a4(result, beleg, index, nummer, eintrag, pfad)
                _gesamtseiten_eintragen(result)
                result.save(working, garbage=3, deflate=True)
        # Auch wenn Ziel- und Quellpfad identisch sind, wird erst nach
        # erfolgreicher Fertigstellung atomar ersetzt.
        os.replace(working, ausgabe)
        return ausgabe
    except Exception:
        if ziel_pdf is None:
            Path(ausgabe).unlink(missing_ok=True)
        raise
    finally:
        Path(working).unlink(missing_ok=True)
