"""Druckdienste: Bon-Druck (mit doc_typ-Banner) und A4-Druck."""
import os
import subprocess
import tempfile
import uuid
from datetime import datetime

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QDialog, QMessageBox

try:
    from PySide6.QtPrintSupport import QPrinter, QPrintDialog
    HAS_PRINTSUPPORT = True
except ImportError:
    HAS_PRINTSUPPORT = False
try:
    from PySide6.QtPdf import QPdfDocument
    HAS_QTPDF = True
except ImportError:
    HAS_QTPDF = False

from core.storage import IS_WINDOWS, IS_MAC
from core.girocode import girocode_for_record
from core.drucker import send_raw_windows, send_raw_cups
from bon.builder import build_bon_bytes
from application.ausgabe_fehler import AusgabeNichtAusgefuehrt, AusgabeAbgebrochen

# Fallback-Layout, wenn der Drucker/Treiber kein brauchbares Seiten-
# layout liefert: A4 hochkant ohne Ränder (verhindert 'winzig oben
# mittig').
_A4_MM = (210.0, 297.0)


def _plausibel_page_rect(rect, dpi):
    """Device-Rect plausibel? Mindestens 120 mm in beiden Dimensionen.
    Vorher wurde ein kaputtes Treiber-Rect (z. B. 170x170 px bei
    HighResolution) blind übernommen — Folge: winziger Ausdruck oben
    mittig."""
    try:
        return (rect is not None and rect.width() >= 120 / 25.4 * dpi
                and rect.height() >= 120 / 25.4 * dpi)
    except Exception:
        return False


def _ziel_device_rect(printer, painter, dpi):
    """Ziel-Geräte-Rect für den Seitenausdruck (Pixel). Fallback-Kette:
    paintRectPixels des Treiber-Layouts -> pageRect(DevicePixel) ->
    hartes A4-Fallback. Ergebnis ist NUR Ziel der Viewport-Mapping-
    Skalierung; kaputte Treiber-Werte werden abgefangen."""
    ziel = None
    try:
        ziel = printer.pageLayout().paintRectPixels(dpi)
    except Exception:
        ziel = None
    if not _plausibel_page_rect(ziel, dpi):
        try:
            ziel = printer.pageRect(QPrinter.DevicePixel)
        except Exception:
            ziel = None
    if not _plausibel_page_rect(ziel, dpi):
        # Hartes A4 (mm -> Pixel).
        try:
            from PySide6.QtCore import QMarginsF
            from PySide6.QtGui import QPageLayout, QPageSize
            ziel = QPageLayout(
                QPageSize(QPageSize.A4), QPageLayout.Portrait,
                QMarginsF(0, 0, 0, 0)).paintRectPixels(
                    dpi if dpi and dpi > 0 else 300)
        except Exception:
            ziel = QRect(0, 0, 2480, 3508)   # A4 @300dpi als letzter Rettungsanker
    return ziel


def _konfiguriere_direktdruck(printer, seitengroesse):
    """Ein reproduzierbares A4-Papierformat vor QPainter.begin() setzen.

    Nur beim dialogfreien A4-Druck: ein vom Treiber voreingestelltes
    Kassenbonformat oder Hochauflösungs-Sonderformat darf Rechnungen
    nicht winzig auf eine A4-Seite skalieren.
    """
    printer.setResolution(300)
    printer.setPageSize(QPageSize(QPageSize.A4))
    orientierung = (QPageLayout.Landscape if seitengroesse.width() > seitengroesse.height()
                   else QPageLayout.Portrait)
    printer.setPageOrientation(orientierung)


def _bedruckbarer_bereich(printer, painter, dpi):
    """Koordinaten des QPainter sind relativ zum *bedruckbaren* Rechteck.

    QPageLayout.paintRectPixels enthaelt dagegen Papier-Rand-Offsets.
    Diese nicht ein zweites Mal in den Painter-Viewport uebernehmen.
    """
    try:
        bereich = painter.viewport()
        if _plausibel_page_rect(bereich, dpi):
            return QRect(0, 0, bereich.width(), bereich.height())
    except Exception:
        pass
    # Manche Windows-Treiber melden anfangs nur ein defektes 100x100-Rect.
    # Die bereits bestehende Fallback-Kette beibehalten, aber die Randoffsests
    # fuer den lokalen Painter-Koordinatenraum abziehen.
    ausweich = _ziel_device_rect(printer, painter, dpi)
    return QRect(0, 0, ausweich.width(), ausweich.height())


def bon_rohdaten_fuer_record(rec, *, company_override=None):
    """Originale Druckdaten für Ausdruck UND 1:1-Vorschau generieren.

    Keine Druckerkommunikation und keine neuen TSE-Transaktionen.
    """
    if company_override is None:
        from app import storage_to_company_data
        company = storage_to_company_data(rec.get("firma_snapshot") or {})
    else:
        company = company_override
    header = [company.get("name", "")] \
        + company.get("adresse_zeilen", [])
    footer = [l for l in rec.get("footer_notes", "").splitlines()
              if l.strip()]
    zahlung = rec.get("zahlung")
    # Girocode: global (settings['qr_auf_bon']) + nur bei Überweisung
    qr_path, _ = girocode_for_record(rec)
    empf = rec.get("empfaenger") or {}
    doc_meta = {"nummer": rec.get("rechnungsnummer"),
                "bestellnr": rec.get("bestellnr"),
                "kundennr": empf.get("kundennr"),
                "datum": rec.get("datum"),
                "uhrzeit": rec.get("uhrzeit")}
    # Pro-Typ Bon-Design (Bon-Druck-Tab des Typen-Editors) hat
    # Vorrang (Auftragsart vor Dokumenttyp); ohne gespeichertes
    # Design der Standard-Bon.
    design, ziel = {}, None
    try:
        from ui.bon_designer import design_fuer_record, \
            instruktionen_fuer_record
        design, ziel = design_fuer_record(rec)
    except Exception:
        design, ziel = {}, None
    if design.get("designer"):
        from bon.builder import build_custom_bon_bytes
        try:
            from core.doktypen import doktyp
            preise = doktyp(rec.get("typ", "")).get(
                "preise_anzeigen", True)
        except Exception:
            preise = True
        rec2 = dict(rec, _preise_anzeigen=preise)
        instr = instruktionen_fuer_record(
            rec2, company, design,
            bon_nr=rec.get("rechnungsnummer"))
        data = build_custom_bon_bytes(instr)
    else:
        data = build_bon_bytes(
            header, rec.get("items", []), footer,
            logo_path=company.get("logo_path"),
            zahlung=zahlung, qr_path=qr_path,
            kasse_info=rec.get("kasse"),
            doc_typ=rec.get("typ",), doc_meta=doc_meta)   # Banner!
    return data


class DruckService:
    def __init__(self, app):
        self.app = app

    def _drucker(self):
        d = self.app.kb_printer_combo.currentText()
        if not d:
            # Settings direkt lesen (kb_printer_combo ist versteckt und
            # wird nur beim Start/Ändern synchronisiert).
            try:
                from settings import load_settings
                d = load_settings().get("etikettendrucker", "")
            except Exception:
                d = ""
        return d   # leer -> Aufrufer entscheidet (still oder Meldung)

    def print_bon_for_record(self, rec=None, *, streng=False):
        
        app = self.app
        if rec is None or rec is False:
            recs = app._get_selected_belege()
            if not recs:
                return
            rec = recs[0]
        from core.beleg_vorschau_optionen import bondruck_erlaubt
        if not bondruck_erlaubt(rec):
            meldung = "Für diesen Dokumenttyp ist kein Bondruck vorgesehen."
            if streng:
                raise AusgabeNichtAusgefuehrt(meldung)
            try:
                app.statusBar().showMessage(meldung, 5000)
            except AttributeError:
                pass
            return False
        drucker = self._drucker()
        if not drucker:
            # Still ohne Meldung: An der Kasse (Autodruck) soll kein
            # Fehlerfenster den Ablauf blockieren; der Bon ist zusätzlich
            # zum A4-Beleg nur nett. Einstellbar unter
            # Einstellungen → Druckereinstellungen.
            if streng:
                raise AusgabeNichtAusgefuehrt("Kein Bondrucker konfiguriert")
            return
        try:
            data = bon_rohdaten_fuer_record(rec)
            if IS_WINDOWS:
                send_raw_windows(drucker, data)
            else:
                send_raw_cups(drucker, data)
        except Exception as exc:
            if streng:
                raise
            return QMessageBox.critical(app, "Druckfehler", str(exc))
        try:
            app.statusBar().showMessage(
                f"Bon zu {rec.get('rechnungsnummer', '')} gedruckt.", 5000)
        except Exception:
            pass
        return True

    def print_record(self, rec=None, *, streng=False):
        app = self.app
        if rec is None or rec is False:
            recs = app._get_selected_belege()
            if not recs:
                return
            rec = recs[0]
        try:
            from core.pos_quittung import ist_pos_bon
            from core.doktypen import doktyp
            if (ist_pos_bon(rec) or rec.get("bon_only")
                    or doktyp(rec.get("typ", "")).get("bon_only")):
                return self.print_bon_for_record(rec, streng=streng)
            tmp = app.pdf_service.build_temp_pdf(rec)
            gesendet = self._print_pdf_native(tmp)
            if gesendet is False:
                if streng:
                    raise AusgabeAbgebrochen("Druckdialog abgebrochen")
                return False
            # POS-Bon zu Rechnungen: Der Kassenbon (eigener K-Beleg mit
            # Zahlungshinweis/Girocode, NICHT die Bon-Version der
            # Rechnung) wird automatisch nach dem A4-Druck ausgegeben —
            # ohne Abfrage.
            if rec.get("kasse") and not ist_pos_bon(rec) \
                    and rec.get("typ") != "Storno":
                try:
                    self._drucke_pos_bon(rec, streng=streng)
                except Exception:
                    if streng:
                        raise
                    pass
            return True
        except Exception as exc:
            if streng:
                raise
            return QMessageBox.critical(app, "Druckfehler", str(exc))

    def _drucke_pos_bon(self, rec, *, streng=False):
        """Echter Kassenbon zu einer POS-Rechnung: EIGENES Dokument
        (K-Beleg mit Zahlungshinweis/Girocode, nicht die Bon-Version der
        Rechnung), das der Rechnung dauerhaft zugewiesen wird (bon_fuer)
        und in den Belegübersichten als Unterpunkt erscheint. Dann über
        den Bondrucker drucken.

        Pro Rechnung wird nur EIN Kassenbon-Dokument angelegt: Existiert
        es bereits (Nachdruck der Rechnung), wird der gespeicherte Bon
        mit seiner ursprünglichen K-Nummer erneut gedruckt."""
        nr = rec.get("rechnungsnummer", "")
        bon = next((b for b in self.app.belege_records
                    if b.get("bon_fuer") == nr
                    and b.get("typ") in ("Kassenbon", "Quittung")), None)
        if bon is None:
            bon = self._pos_bon_record(rec)
            # Persistieren + zuweisen: Der Bon ist ein eigenes Dokument,
            # kein Wegwerf-Artefakt (Verkaufsnachweis, TSE-Bezug).
            try:
                self.app.belege_records.append(bon)
                from core.storage import save_belege
                save_belege(self.app.belege_records)
            except Exception:
                if streng:
                    raise
            try:
                self.app.refresh_belege_view()
            except Exception:
                pass
        return self.print_bon_for_record(bon, streng=streng)

    def _pos_bon_record(self, rec):
        """Zur POS-Rechnung eine Quittung mit eigener Belegnummer erzeugen.

        Das Kassen-Transaktionskennzeichen (bon_nr) bleibt unabhängig vom
        konfigurierten Nummernkreis des Dokumenttyps »Quittung«. Bei Kauf auf
        Rechnung wird der zweite Beleg als »ausgestellt« statt bezahlt erfasst.
        Die Beziehung zur Ursprungsrechnung wird in »bon_fuer« gespeichert.
        """
        from core.storage import next_bon_nr
        bon_nr = next_bon_nr()
        bon = dict(rec)
        bon["id"] = uuid.uuid4().hex
        from core.pos_belegnummer import neue_pos_belegnummer, pos_belegstatus
        bon["rechnungsnummer"] = neue_pos_belegnummer("Quittung", bon_nr)
        bon["typ"] = "Quittung"
        from core.pos_ausgabe import ausgabe_fuer_pos
        bon["ausgabe"] = ausgabe_fuer_pos("Quittung")
        bon["status"] = pos_belegstatus("Quittung", (rec.get("kasse") or {}).get("zahlart"))
        bon["gesamtbetrag"] = rec.get("gesamtbetrag", 0.0)
        # Bei Kauf auf Rechnung liegt noch KEIN Zahlungseingang vor.
        bon["bezahlter_betrag"] = (0.0 if bon["status"] == "ausgestellt"
                                      else rec.get("gesamtbetrag", 0.0))
        ki = dict(rec.get("kasse") or {})
        ki["bon_nr"] = bon_nr
        bon["kasse"] = ki
        bon["bon_fuer"] = rec.get("rechnungsnummer", "")
        bon["datum"] = datetime.now().strftime("%d.%m.%Y")
        bon["uhrzeit"] = datetime.now().strftime("%H:%M:%S")
        return bon

    def print_adressetikett(self, pdf_path, *, druckername=''):
        """Print a real 70×35mm address label, or a label on an A4 sheet.

        A dedicated label printer is optional. An A4 sheet is sent through
        the ordinary A4 printer when none is configured.
        """
        return self._print_pdf_native(pdf_path, etikett=bool(druckername),
                                      etikett_drucker=druckername)

    def print_archived_report_pdf(self, pdf_path):
        """A4-Nachdruck mit Druckerauswahl; temporäres PDF bleibt bis zum Spoolen verfügbar."""
        return self._print_pdf_native(pdf_path, force_dialog=True)

    def print_verified_archive_pdf(self, content, *, guard):
        """Print already verified archive bytes in memory, without local profile.

        Only an explicit native printer selection can submit the job. Recheck
        the caller's active session/selection after the modal dialogue. There is
        no silent OS fallback or temporary business PDF on disk.
        """
        if not HAS_PRINTSUPPORT or not HAS_QTPDF:
            raise AusgabeNichtAusgefuehrt("Nativer Druckdialog nicht verfügbar")
        if type(content) is not bytes or not 10<=len(content)<=4*1024*1024 or not content.startswith(b"%PDF-"):
            raise AusgabeNichtAusgefuehrt("Ungültige Archiv-PDF")
        if not guard():return False
        from PySide6.QtCore import QBuffer,QByteArray,QIODevice
        buffer=QBuffer(self.app);buffer.setData(QByteArray(content))
        doc=QPdfDocument(self.app)
        painter=None
        try:
            if not buffer.open(QIODevice.ReadOnly):raise AusgabeNichtAusgefuehrt("Archiv-PDF konnte nicht geöffnet werden")
            doc.load(buffer)
            if doc.pageCount()<=0:raise AusgabeNichtAusgefuehrt("Archiv-PDF enthält keine druckbaren Seiten")
            printer=QPrinter(QPrinter.HighResolution)
            _konfiguriere_direktdruck(printer,doc.pagePointSize(0))
            dlg=QPrintDialog(printer,self.app)
            if dlg.exec()!=QDialog.Accepted or not guard():return False
            painter=QPainter(printer)
            if not painter.isActive():raise AusgabeNichtAusgefuehrt("Druckauftrag konnte nicht gestartet werden")
            dpi=printer.resolution()
            for i in range(doc.pageCount()):
                size=doc.pagePointSize(i);scale=max(2.0,min(8.0,dpi/72.0))
                w,h=max(1,round(size.width())),max(1,round(size.height()))
                img=doc.render(i,QSize(max(1,int(size.width()*scale)),max(1,int(size.height()*scale))))
                if img.isNull():raise AusgabeNichtAusgefuehrt("Archivseite konnte nicht gedruckt werden; Druckauftrag prüfen")
                if i and not printer.newPage():raise AusgabeNichtAusgefuehrt("Drucker konnte keine weitere Seite beginnen")
                ziel=_bedruckbarer_bereich(printer,painter,dpi)
                faktor=min(ziel.width()/w,ziel.height()/h)
                breite,hoehe=max(1,round(w*faktor)),max(1,round(h*faktor))
                painter.setViewport(QRect((ziel.width()-breite)//2,(ziel.height()-hoehe)//2,breite,hoehe))
                painter.setWindow(0,0,w,h)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(QRect(0,0,w,h),img)
            if not painter.end():raise AusgabeNichtAusgefuehrt("Druckauftrag konnte nicht abgeschlossen werden")
            return True
        finally:
            if painter is not None and painter.isActive():painter.end()
            doc.close();buffer.close();buffer.setData(QByteArray());doc.deleteLater();buffer.deleteLater()

    def print_archived_report_bon(self, bericht):
        """Reinen Archivtext in der konfigurierten Bon-Druckersprache senden."""
        drucker = self._drucker()
        if not drucker:
            raise AusgabeNichtAusgefuehrt("Kein Bondrucker konfiguriert")
        from bon.builder import build_custom_bon_bytes
        import unicodedata
        lines = ["".join(c if not unicodedata.category(c).startswith("C") else " " for c in line)
                 for line in str(bericht).splitlines()]
        if not lines:
            raise AusgabeNichtAusgefuehrt("Z-Bericht enthält keine druckbaren Daten")
        instructions = [("text", lines[0], 2, "mitte"), ("line",)]
        instructions.extend(("text", line, 1) if line else ("spacer", 8) for line in lines[1:])
        data = build_custom_bon_bytes(instructions)
        if IS_WINDOWS:
            send_raw_windows(drucker, data)
        else:
            send_raw_cups(drucker, data)
        return True

    def _print_pdf_native(self, pdf_path, *, etikett=False, etikett_drucker='', force_dialog=False):
        app = self.app
        if HAS_PRINTSUPPORT and HAS_QTPDF:
            doc = QPdfDocument(app)
            doc.load(pdf_path)
            if doc.pageCount() <= 0:
                raise AusgabeNichtAusgefuehrt(
                    "Die PDF-Datei enthält keine druckbaren Seiten")
            printer = QPrinter(QPrinter.HighResolution)
            dlg_anzeigen = False
            try:
                from settings import load_settings
                dlg_anzeigen = bool(load_settings().get(
                    "a4_druck_dialog", False))
            except Exception:
                dlg_anzeigen = False
            if etikett:
                from PySide6.QtCore import QSizeF
                printer.setResolution(300)
                printer.setPageSize(QPageSize(QSizeF(70, 35), QPageSize.Millimeter))
                printer.setPrinterName(etikett_drucker)
                dlg_anzeigen = False
            if dlg_anzeigen or force_dialog:
                dlg = QPrintDialog(printer, app)
                if dlg.exec() != QDialog.Accepted:
                    return False
            else:
                # Einstellungsdrucker (falls vorhanden), sonst Systemstandard.
                try:
                    from settings import load_settings
                    ziel = (etikett_drucker if etikett else
                            load_settings().get("a4_drucker", ""))
                    if ziel:
                        printer.setPrinterName(ziel)
                except Exception:
                    pass
                if not etikett:
                    _konfiguriere_direktdruck(printer, doc.pagePointSize(0))
            painter = QPainter(printer)
            if hasattr(painter, "isActive") and not painter.isActive():
                raise AusgabeNichtAusgefuehrt(
                    "Druckauftrag konnte nicht an den Drucker übergeben werden")
            try:
                dpi = printer.resolution()
                for i in range(doc.pageCount()):
                    if i > 0:
                        printer.newPage()
                    size = doc.pagePointSize(i)
                    # Bild rendern: Skala dpi/72 (min. 2x, max. 8x) —
                    # reicht für sauberes Raster und verhindert die
                    # Speicher-Explosion bei 1200-dpi-HighResolution-
                    # Druckern (früher: dpi/72 → ~560 MB).
                    skala = max(2.0, min(8.0, dpi / 72.0))
                    img = doc.render(
                        i, QSize(int(size.width() * skala),
                                 int(size.height() * skala)))
                    if img.isNull():
                        continue
                    # Ziel-Geräte-Rect bestimmen. Kette: paintRectPixels
                    # (Treiber-Layout) → Plausibilitätscheck gegen die
                    # Papiergröße → pageRect(DevicePixel) → hartes A4.
                    # Ohne Check blieb bei kaputten Treiber-Layouts das
                    # Bild winzig oben mittig auf der Seite.
                    ziel = (QRect(0, 0, max(1, painter.viewport().width()),
                                  max(1, painter.viewport().height())) if etikett else
                            _bedruckbarer_bereich(printer, painter, dpi))
                    # Bedruckbare Qt-Koordinaten beginnen bei 0/0, nicht
                    # bei den Papierkoordinaten von paintRectPixels.
                    # Original-Seitenverhaeltnis erhalten und mittig einpassen.
                    w, h = max(1, round(size.width())), \
                        max(1, round(size.height()))
                    faktor = min(ziel.width() / w, ziel.height() / h)
                    breite = max(1, round(w * faktor))
                    hoehe = max(1, round(h * faktor))
                    mitte = QRect((ziel.width() - breite) // 2,
                                  (ziel.height() - hoehe) // 2,
                                  breite, hoehe)
                    painter.setViewport(mitte)
                    painter.setWindow(0, 0, w, h)
                    try:
                        from PySide6.QtGui import QPainter as _QP
                        painter.setRenderHint(_QP.RenderHint.SmoothPixmapTransform)
                    except Exception:
                        pass   # Glättung ist optional, kein Bruch des Drucks
                    painter.drawImage(QRect(0, 0, w, h), img)
            finally:
                painter.end()
            return True
        if force_dialog:
            raise AusgabeNichtAusgefuehrt("Nativer Druckdialog nicht verfügbar")
        if IS_WINDOWS:
            os.startfile(pdf_path, "print")
        elif IS_MAC:
            command = ["lp"]
            if etikett_drucker:
                command += ["-d", etikett_drucker]
            subprocess.run([*command, pdf_path], check=True)
        else:
            command = ["lp"]
            if etikett_drucker:
                command += ["-d", etikett_drucker]
            subprocess.run([*command, pdf_path], check=True)
        return True
    def bon_instructions_for_record(self, rec):
        """Reduzierter Bon: Typ-Titel, Positionen, bei Bestellungen
        zusätzlich Liste der ausgestellten Dokumente (nur Typ, ohne
        Nummer/Datum/Betrag)."""
        from bon.metrics import amount_line
        from core.doktypen import doktyp
        cfg = doktyp(rec.get("typ"))
        titel = (cfg.get("pdf_titel") or rec.get("typ", "")).upper()
        c = rec.get("firma_snapshot") or {}
        instr = [("text", c.get("name", ""), 2)]
        instr += [("text", z, 1) for z in c.get("adresse_zeilen", [])]
        instr += [("spacer", 6), ("line",),
                  ("text", f"*** {titel} ***", 3),
                  ("line",), ("spacer", 6)]
        for it in rec.get("items", []):
            betrag = it["menge"] * it["preis"]
            zeile = f"{it['menge']:g}x {it['name']}"
            if cfg.get("preise_anzeigen", True):
                instr.append(("text",
                              amount_line(zeile, f"{betrag:.2f} EUR", 1), 1))
            else:
                instr.append(("text", zeile, 1))
        if cfg.get("zaehlt_betrag") and rec.get("items"):
            gesamt = sum(i["menge"] * i["preis"] for i in rec["items"])
            instr += [("line",),
                      ("text", amount_line("GESAMT:",
                                           f"{gesamt:.2f} EUR", 3), 3)]
        # Bestellungsübersicht: ausgestellte Dokumente (nur der Typ)
        if rec.get("typ") == "Bestellung":
            nr = rec.get("rechnungsnummer", "")
            docs = [d for d in self.app.belege_records
                    if d.get("bestellnr") == nr
                    and d.get("typ") != "Bestellung"]
            if docs:
                instr += [("spacer", 6), ("line",),
                          ("text", "Ausgestellte Dokumente:", 2)]
                for d in docs:
                    instr.append(("text", f"- {d.get('typ', '')}", 1))
        instr.append(("spacer", 10))
        return instr