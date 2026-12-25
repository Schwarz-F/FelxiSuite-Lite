"""Gemeinsame, Qt-unabhaengige Renderdienste fuer PDF- und Bondruckvorschauen.

Drucken, Versenden und Exportieren bleiben bei den originalen Ausgabewegen.
Dieses Modul stellt nur deren *Vorschauergebnisse* bereit. Jeder Dialog
besitzt seine eigenen begrenzten Caches; es werden keine Belege zwischen
Firmenprofilen oder Dokumenten geteilt.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile


def _signatur(*werte):
    return hashlib.sha256(json.dumps(
        werte, sort_keys=True, ensure_ascii=False, default=str
    ).encode('utf-8')).hexdigest()


def datei_stamp(pfad):
    if not pfad or not os.path.isfile(pfad):
        return None
    stat = os.stat(pfad)
    return (os.path.abspath(pfad), stat.st_mtime_ns, stat.st_size)


class BegrenzterByteCache:
    """Kleiner LRU-Cache: vermeidet unnötiges Neurendern bei Undo/Ansichtwechsel.

    Grosse einzelne PDFs/PNG-Dateien werden nicht gepuffert. In der UI
    verbleiben dadurch keine unbeschraenkten Bilddaten im Speicher.
    """
    def __init__(self, *, max_eintraege=4, max_bytes=16_000_000):
        self.max_eintraege = max(1, int(max_eintraege))
        self.max_bytes = max(1, int(max_bytes))
        self._werte = OrderedDict()
        self._bytes = 0

    def get(self, schluessel):
        ergebnis = self._werte.get(schluessel)
        if ergebnis is not None:
            self._werte.move_to_end(schluessel)
        return ergebnis

    def put(self, schluessel, wert):
        wert = bytes(wert)
        alt = self._werte.pop(schluessel, None)
        if alt is not None:
            self._bytes -= len(alt)
        if len(wert) > self.max_bytes:
            return
        self._werte[schluessel] = wert
        self._bytes += len(wert)
        while (len(self._werte) > self.max_eintraege
               or self._bytes > self.max_bytes):
            _, entfernt = self._werte.popitem(last=False)
            self._bytes -= len(entfernt)

    def clear(self):
        self._werte.clear()
        self._bytes = 0

    def __len__(self):
        return len(self._werte)


@dataclass(frozen=True)
class PdfVorschauErgebnis:
    pfad: str
    roh_pdf: bytes
    signatur: str


def reportlab_signatur(record, cfg, *, typ=None, firma=None, fusszeile='',
                        typ_cfg=None, vorlagen_pfad=None, katalog_pfad=None):
    """Aenderung am Beleg, Layout, Firmenkopf oder Katalog invalidiert PDF."""
    if vorlagen_pfad is None:
        from documents.layouts import word_template_path
        vorlagen_pfad = word_template_path((cfg or {}).get('word_layout') or 'standard')
    if katalog_pfad is None:
        from core.storage import data_dir
        katalog_pfad = Path(data_dir()) / 'vorlagen' / 'reportlab_designer' / 'katalog.json'
    if typ_cfg is None:
        from core.doktypen import doktyp
        typ_cfg = doktyp(typ or record.get('typ', ''))
    katalog = Path(katalog_pfad)
    katalog_stamp = katalog.stat().st_mtime_ns if katalog.is_file() else None
    from services.dokument_anhaenge import pdf_anlagen, _safe_path
    anlagen_stand=[]
    for e in pdf_anlagen(record.get("anhaenge")):
        try:
            anlagen_stand.append(datei_stamp(e["quelle"] if e.get("quelle") else _safe_path(e)))
        except (ValueError,OSError):
            anlagen_stand.append(None)
    return _signatur(record, cfg, datei_stamp(vorlagen_pfad), katalog_stamp,
                     typ_cfg, firma or {}, fusszeile, anlagen_stand)


def reportlab_vorschau_pdf(app, record, signatur, *, cache=None,
                           pdf_builder=None, native_builder=None):
    """Erzeugt einen frischen temporaeren PDF-Snapshot mit derselben Engine
    wie die Ausgabe. Bei Fehlern wird eine angefangene Datei entfernt.

    Cache-Hit schreibt den vorhandenen Rohinhalt nur einmal; native
    Designer-PDFs bleiben unveraendert. TSE-/Kassenbelege nutzen
    grundsaetzlich den regulaeren Dispatcher (inkl. Belegmetadaten).
    """
    if pdf_builder is None:
        from documents.dispatcher import reportlab_fuer
        pdf_builder = reportlab_fuer
    if native_builder is None:
        from integrations.reportlab_designer.native_pdf_session import record_pdf
        native_builder = record_pdf
    roh_pdf = cache.get(signatur) if cache is not None else None
    fd, pfad = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    auf_datei_gerendert = False
    try:
        if roh_pdf is None:
            from core.dokument_ausgabe_regeln import original_pdf_erlaubt
            if original_pdf_erlaubt(record):
                roh_pdf = native_builder(record)
                if roh_pdf:
                    # Derselbe Briefumschlag-/Nachweis-Schritt wie bei der
                    # tatsächlichen Ausgabe. Das ursprüngliche PDF bleibt unverändert.
                    from documents.brief_ausgabe import brief_pdf_anpassen
                    with open(pfad,'wb') as ziel:
                        ziel.write(roh_pdf)
                    brief_pdf_anpassen(pfad, record, firma=record.get('firma_snapshot')
                        or (app.get_company_data() if hasattr(app,'get_company_data') else {}))
                    if record.get('tse'):
                        from services.tse_ausgabe import pdf_tse_hinzufuegen
                        pdf_tse_hinzufuegen(record,pfad)
                    with open(pfad,'rb') as quelle:
                        roh_pdf=quelle.read()
                    auf_datei_gerendert=True
            if not roh_pdf:
                pdf_builder(app, record, pfad)
                with open(pfad, 'rb') as quelle:
                    roh_pdf = quelle.read()
                auf_datei_gerendert = True
            if not roh_pdf:
                raise ValueError('Die PDF-Vorschau ist leer.')
            if cache is not None:
                cache.put(signatur, roh_pdf)
        if not auf_datei_gerendert:
            with open(pfad, 'wb') as ziel:
                ziel.write(roh_pdf)
        return PdfVorschauErgebnis(pfad, roh_pdf, signatur)
    except BaseException:
        try:
            os.unlink(pfad)
        except OSError:
            pass
        raise


def bon_png_aus_rohdaten(rohdaten, sprache=None, *, cache=None,
                         renderer=None, druckeinstellungen=None):
    """Einheitliche Bondruck-Bildaufbereitung auch fuer Post-/Designerbons.

    Der Schluessel beruecksichtigt die Druckersprache und Einstellungen;
    ein Wechsel des Papierformats kann damit keinen alten Bon anzeigen.
    """
    if sprache is None:
        from bon.builder import _drucker_sprache
        sprache = _drucker_sprache()
    if druckeinstellungen is None:
        from bon.metrics import druck_config
        druckeinstellungen = druck_config()
    key = _signatur(hashlib.sha256(rohdaten).hexdigest(), sprache, druckeinstellungen)
    vorhanden = cache.get(key) if cache is not None else None
    if vorhanden is not None:
        return vorhanden
    if renderer is None:
        from bon.druckbild_vorschau import druckbild_png
        renderer = druckbild_png
    png = renderer(rohdaten, sprache)
    if not png:
        raise ValueError('Die Bon-Vorschau ist leer.')
    if cache is not None:
        cache.put(key, png)
    return png


def bon_png_fuer_record(record, *, company_override=None, cache=None):
    """Benutzt exakt denselben Rohdaten-Builder wie der echte Bondruck."""
    from services.druck_service import bon_rohdaten_fuer_record
    roh = bon_rohdaten_fuer_record(record, company_override=company_override)
    return bon_png_aus_rohdaten(roh, cache=cache)


@dataclass(frozen=True)
class GespeichertePdfVorschau:
    pfad: str
    temporaer: bool


def gespeichertes_pdf_fuer_vorschau(app, record, temp_pfad, *,
                                   engine=None, docx_builder=None,
                                   cachepfad_fn=None, temp_docx_fn=None):
    """PDF eines bereits ausgestellten Belegs fuer die Vorschau bereitstellen.

    Word-Layouts nutzen denselben DOCX-/PDF-Cache wie der Druckservice;
    ReportLab faellt niemals unnoetig auf Word zurueck. Der Aufrufer
    verwaltet nur eigene Temp-PDFs (temporaer=True) und loescht nie
    eine gecachte Originaldatei.
    """
    try:
        if engine is None:
            from services.pdf_service import _engine
            engine = _engine(record)
        if engine != 'reportlab':
            vorbereitetes_docx = None
            try:
                if docx_builder is None:
                    from documents.dispatcher import docx_fuer
                    docx_builder = docx_fuer
                if cachepfad_fn is None:
                    from services.docx2pdf import _cache_pfad
                    cachepfad_fn = _cache_pfad
                if temp_docx_fn is None:
                    from services.tmp_datei import beleg_temp_datei
                    temp_docx_fn = beleg_temp_datei
                vorbereitetes_docx = temp_docx_fn(
                    record.get('typ', 'Beleg'),
                    record.get('rechnungsnummer', ''), '.docx')
                docx_builder(app, record, vorbereitetes_docx, tse_anhang=False)
                cachepfad = cachepfad_fn(vorbereitetes_docx)
                # Der Cache enthält die unnachbearbeitete Office-Konvertierung.
                # Fensterbrief, TSE und Anlagen benötigen die tatsächliche Ausgabe.
                if (cachepfad and os.path.isfile(cachepfad)
                        and not record.get('anhaenge') and not record.get('tse')
                        and (record.get('ausgabe') or {}).get('art')!='brief'):
                    try:
                        os.unlink(temp_pfad)
                    except OSError:
                        pass
                    return GespeichertePdfVorschau(cachepfad, False)
            except Exception:
                # Wie bisher: ein DOCX-Vorbereitungsfehler erzwingt den
                # normalen PDF-Service (kein ungeprueftes Cache-Ergebnis).
                vorbereitetes_docx = None
            if vorbereitetes_docx:
                app._build_record_pdf(record, temp_pfad,
                                      vorhandenes_docx=vorbereitetes_docx)
            else:
                app._build_record_pdf(record, temp_pfad)
        else:
            app._build_record_pdf(record, temp_pfad)
        return GespeichertePdfVorschau(temp_pfad, True)
    except BaseException:
        try:
            os.unlink(temp_pfad)
        except OSError:
            pass
        raise
