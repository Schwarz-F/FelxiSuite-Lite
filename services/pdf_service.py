"""PDF-Erzeugung — zwei Engines, JE Dokumenttyp frei wählbar.

Engine 'word' (Standard): documents.dispatcher.docx_fuer erzeugt die
DOCX (eigene Word-Vorlage des Typs, DIN-Brief oder nativer Builder) und
services.docx2pdf konvertiert sie nach PDF. PDF, Word-Dokument ('In
Word öffnen'), Editor-Vorschau, Druck und Mail nutzen dieselbe Datei —
Word- und PDF-Vorschau können nicht auseinanderlaufen.

Engine 'reportlab': documents.dispatcher.reportlab_fuer rendert das
PDF direkt (pdfs/a4.py, pdfs/dokumente.py) — ohne Word/LibreOffice,
schnell und überall lauffähig. Auswahl je Dokumenttyp in Tab
'Dokumente & Vorlagen' → Dokumenttypen → 'Ausgabe'.

Nur Listen/Übersichten (belegunabhängig) bleiben reportlab:
- Übersichtsexport          -> build_list_pdf
"""
import os
from datetime import datetime

from PySide6.QtWidgets import QFileDialog, QMessageBox

from core.storage import save_belege
from pdfs.listen import build_list_pdf
from application.ausgabe_fehler import AusgabeAbgebrochen


# ------------------------------------------------- GUI-flüssiger Lauf ----
def im_hintergrund_mit_fortschritt(parent, titel, arbeit,
                                   mindest_dauer_ms=450):
    """'arbeit' in einem Niedrig-Prioritäts-QThread ausführen und das
    Ergebnis zurückgeben — die GUI bleibt währenddessen FLÜSSIG
    (Repaints, Timer, Animationen laufen weiter), und der Nutzer kann
    nicht versehentlich doppelt klicken, sobald der kleine modalen
    Fortschrittsdialog erscheint.

    Der Dialog zeigt sich erst, wenn die Arbeit länger als
    mindest_dauer_ms dauert — schnelle Konvertierungen (warmer Daemon,
    ~0,2 s) laufen damit OHNE Dialog und ohne spürbare Blockade.
    Rückgabe: Rückgabewert von arbeit(); Ausnahmen werden im
    GUI-Thread erneut ausgelöst.
    """
    from PySide6.QtCore import (QObject, QThread, QEventLoop, QTimer,
                                Qt, Slot, Signal)
    from PySide6.QtWidgets import QProgressDialog, QApplication

    if QApplication.instance() is None:
        return arbeit()               # Headless: direkt ausführen

    box = {"wert": None, "exc": None}

    class _Arbeit(QObject):
        fertig = Signal(object)

        def __init__(self, fn):
            super().__init__()
            self._fn = fn

        @Slot()
        def run(self):
            try:
                w = self._fn()
                self.fertig.emit(("ok", w))
            except BaseException as exc:      # auch RuntimeError etc.
                self.fertig.emit(("exc", exc))

    class _Steuer(QObject):
        """Lebt im GUI-Thread -> Signal kommt als Queued Connection
        hier an und darf sicher Dialog schließen + Loop beenden."""

        @Slot(object)
        def empfang(self, paket):
            art, wert = paket
            if art == "ok":
                box["wert"] = wert
            else:
                box["exc"] = wert
            zeige_timer.stop()
            dlg.close()
            loop.quit()

    thread = QThread()
    arbeiter = _Arbeit(arbeit)
    arbeiter.moveToThread(thread)
    thread.started.connect(arbeiter.run)

    dlg = QProgressDialog(titel + " …", None, 0, 0, parent)
    dlg.setWindowTitle(titel)
    dlg.setWindowModality(Qt.WindowModal if parent is not None
                          else Qt.ApplicationModal)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setCancelButton(None)
    dlg.setMinimumWidth(340)
    dlg.setMinimumDuration(0)      # Anzeige steuern wir selbst

    loop = QEventLoop()
    steuer = _Steuer()
    arbeiter.fertig.connect(steuer.empfang)   # queued (verschiedene Threads)

    zeige_timer = QTimer()
    zeige_timer.setSingleShot(True)
    zeige_timer.setInterval(mindest_dauer_ms)
    zeige_timer.timeout.connect(dlg.show)

    thread.start(QThread.LowPriority)
    zeige_timer.start()
    loop.exec()                    # GUI bleibt die ganze Zeit bedienbar

    zeige_timer.stop()
    dlg.close()
    thread.quit()
    thread.wait()
    arbeiter.deleteLater()
    thread.deleteLater()
    if box["exc"] is not None:
        raise box["exc"]
    return box["wert"]


def _engine(rec):
    """Ausgabe-Engine eines Belegs: 'word' (Standard) | 'reportlab'."""
    try:
        from core.doktypen import pdf_engine_fuer, doktyp
        rec = rec or {}
        from core.dokument_ausgabe_regeln import word_vorlage
        if rec.get('typ') == 'Bestellung' and rec.get('auftragsart'):
            from core.auftragstypen import auftragsart_cfg
            if word_vorlage(auftragsart_cfg(rec['auftragsart'])):
                return 'word'
        elif word_vorlage(doktyp(rec.get('typ', ''))):
            return 'word'
        if ((rec.get('ausgabe') or {}).get('format_spec')
                and not str(rec.get('typ','')).lower().startswith(('kasse','tse'))
                and rec.get('typ') not in ('Z-Bon','Z-Bericht')):
            return 'reportlab'
        if rec.get("typ") == "Bestellung" and rec.get("auftragsart"):
            from core.auftragstypen import auftragsart_cfg
            return "word" if auftragsart_cfg(rec["auftragsart"]).get("pdf_engine") == "word" else "reportlab"
        return pdf_engine_fuer(rec.get("typ", ""))
    except Exception:
        return "reportlab"


class PdfService:
    def __init__(self, app):
        self.app = app
        self._letztes_docx = None      # Quelle des letzten PDFs
        self._warm_aktiv = set()       # Beleg-IDs mit laufendem Warmlauf

    # ------------------------------------------------- Asynchroner Warmlauf
    def warme_vorschau(self, rec):
        """PDF-Vorschau eines Belegs IM HINTERGRUND vorbauen (Niedrig-
        Priorität-Thread, still). Bei der nächsten Vorschau/im Druck
        liefert der PDF-Cache das fertige PDF sofort (kein Word-Aufruf).
        Der Editor nutzt bewusst NICHT diesen Weg (seine Live-Vorschau
        bleibt wie gehabt); gedacht für frisch erstellte/geänderte
        Belege und die Auftragsübersicht.

        Ergebnis wird ignoriert — Fehler landen nur im Log-Status. Der
        Lauf ist pro Beleg-ID dedupliziert (kein Doppel-Word)."""
        rid = rec.get("id")
        if not rid or rid in self._warm_aktiv:
            return
        if _engine(rec) == "reportlab":
            return                 # direkt, in Millisekunden — kein Warmlauf
        try:
            from PySide6.QtCore import QCoreApplication
            if QCoreApplication.instance() is None:
                return                 # Headless/Offscreen: kein Warmlauf
            if os.environ.get("FELXI_KEIN_WARMLAUF"):
                return                 # Test-Deckel (QThreads im Test-Prozess)
        except Exception:
            return
        try:
            from services.docx2pdf import konvertierer_art
            if not konvertierer_art():
                return
        except Exception:
            return
        self._warm_aktiv.add(rid)
        from PySide6.QtCore import QThread, QObject, Signal as _Sig
        service = self

        class _Arbeit(QObject):
            fertig = _Sig()

            def run(self):
                try:
                    service.build_temp_pdf(rec)
                except Exception:
                    pass
                self.fertig.emit()

        def _aufraeumen():
            self._warm_aktiv.discard(rid)

        # Der Warmlauf muss auch dann weiterleben, wenn dieser Aufruf
        # zurückkehrt. Ohne starke Referenz kann ein laufender QThread
        # beim GC zerstört werden (Qt: Destroyed while thread is still running).
        from PySide6.QtCore import QCoreApplication
        owner = QCoreApplication.instance()
        worker = _Arbeit()
        thread = QThread(owner)
        if not hasattr(self, "_warm_threads"):
            self._warm_threads = {}
        self._warm_threads[thread] = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.fertig.connect(thread.quit)
        worker.fertig.connect(_aufraeumen)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda t=thread: self._warm_threads.pop(t, None))
        thread.start(QThread.LowPriority)

    # ------------------------------------------------------ Kern-Weiche
    def build_temp_pdf(self, rec):
        """Rendert das Dokument in eine temporäre PDF-Datei und gibt
        den Pfad zurück (für E-Mail-Anhänge und System-Druck)."""
        typ = rec.get("typ", "Beleg")
        nummer = rec.get("rechnungsnummer", "")
        from services.tmp_datei import beleg_temp_datei
        path = beleg_temp_datei(typ, nummer, ".pdf")
        self.build_record_pdf(rec, path)
        return path

    def build_record_pdf(self, rec, path, *, vorhandenes_docx=None):
        """Reguläre Dokumente erst nach vollständiger Ausgabe veröffentlichen."""
        from core.dokument_ausgabe_regeln import original_pdf_erlaubt
        if not original_pdf_erlaubt(rec):
            # Kassen-/Bon-Ausgabe bleibt in ihrem eigenen unveränderten Weg.
            return self._build_record_pdf_in_place(rec,path,vorhandenes_docx=vorhandenes_docx)
        from pathlib import Path
        import tempfile
        dest=Path(path)
        dest.parent.mkdir(parents=True,exist_ok=True)
        fd,temp=tempfile.mkstemp(prefix=".sortware-pdf-",suffix=".pdf",dir=dest.parent)
        os.close(fd)
        temp=Path(temp)
        alter_docx=self._letztes_docx
        try:
            self._build_record_pdf_in_place(rec,temp if isinstance(path,os.PathLike) else str(temp),
                                            vorhandenes_docx=vorhandenes_docx)
            if not temp.is_file() or temp.stat().st_size==0:
                raise RuntimeError("Die PDF-Erstellung hat keine Datei geliefert.")
            os.replace(temp,dest)
        except BaseException:
            self._letztes_docx=alter_docx
            raise
        finally:
            temp.unlink(missing_ok=True)

    def _build_record_pdf_in_place(self, rec, path, *, vorhandenes_docx=None):
        """Beleg-PDF über die Engine des Dokumenttyps.

        'word' (Standard): DOCX erzeugen (documents.dispatcher —
        dieselbe Datei wie 'In Word öffnen') und nach PDF konvertieren
        (services.docx2pdf). Bei defekter Word-Verbindung wird mit
        Nachfrage repariert (GUI-Thread). Kein Konverter verfügbar ->
        RuntimeError mit klarer Meldung; die erzeugte DOCX bleibt
        liegen und ist im Word direkt öffnbar.

        'reportlab': documents.dispatcher.reportlab_fuer rendert ohne
        Word direkt in die Zieldatei (kein Konverter, kein
        Fortschrittsdialog — der Lauf dauert Millisekunden).

        Die Konvertierung (word) läuft im GUI-Fall über
        im_hintergrund_mit_fortschritt (QThread, Niedrig-Priorität,
        Fortschrittsdialog erst nach 450 ms) — die Oberfläche bleibt
        beim Konvertieren flüssig."""
        from core.sammelrechnung import ist_sammelbeleg
        if ist_sammelbeleg(rec):
            from services.sammeluebersicht_pdf import render
            return render(rec,path)
        if _engine(rec) == "reportlab":
            from documents.dispatcher import reportlab_fuer
            try:
                # Nur normale ReportLab-Dokumente: Bereits bearbeitete
                # ORIGINAL-PDFs nicht in ein anderes JSON-Layout umwandeln.
                # Alle Kassen-/TSE-Wege bleiben unverändert und dürfen
                # diesen unabhängigen Dokumentmodus nicht betreten.
                from core.dokument_ausgabe_regeln import original_pdf_erlaubt
                original_erlaubt = original_pdf_erlaubt(rec)
                raw_original = None
                if original_erlaubt:
                    from integrations.reportlab_designer.native_pdf_session import record_pdf
                    raw_original = record_pdf(rec)
                if raw_original is not None:
                    # Nicht erneut über ReportLab rendern; genau die im
                    # Original-Editor gespeicherten PDF-Bytes ausgeben.
                    from pathlib import Path
                    import tempfile
                    dest = Path(path)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp = tempfile.mkstemp(prefix='.original-pdf-',
                                                suffix='.tmp', dir=dest.parent)
                    try:
                        with os.fdopen(fd, 'wb') as output:
                            output.write(raw_original)
                        os.replace(temp, dest)
                    finally:
                        if os.path.isfile(temp):
                            os.remove(temp)
                else:
                    reportlab_fuer(self.app, rec, path)
                if raw_original is not None:
                    from documents.brief_ausgabe import brief_pdf_anpassen
                    brief_pdf_anpassen(path, rec, firma=rec.get('firma_snapshot')
                        or (self.app.get_company_data() if hasattr(self.app, 'get_company_data') else {}))
            except Exception as exc:
                raise RuntimeError(
                    f"PDF-Erstellung fehlgeschlagen: {exc}") from exc
            self._letztes_docx = None
            if raw_original is not None and rec.get("tse") and not rec.get("kasse"):
                from services.tse_ausgabe import pdf_tse_hinzufuegen
                pdf_tse_hinzufuegen(rec, path)
            self._anlagen_an_pdf(rec, path)
            return
        from documents.dispatcher import docx_fuer
        from services.tmp_datei import beleg_temp_datei
        from services.docx2pdf import (konvertiere,
                                       stellt_word_verbindung_her, konverter_hinweis)
        try:
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication
            im_gui = (QApplication.instance() is None
                      or QThread.currentThread()
                      is QApplication.instance().thread())
        except Exception:
            im_gui = True
        try:
            # Reparatur-Nachfrage NUR im GUI-Thread (QMessageBox);
            # aus Worker-Threads still reparieren (app=None).
            stellt_word_verbindung_her(self.app if im_gui else None)
        except Exception:
            pass
        typ = rec.get("typ", "Rechnung")
        # VorschauDialog hat das Dokument für den Cache-Test ggf.
        # bereits erzeugt. Nicht bei Cache-Miss ein zweites Mal füllen.
        if vorhandenes_docx is not None:
            if not os.path.isfile(vorhandenes_docx):
                raise FileNotFoundError(vorhandenes_docx)
            docx = vorhandenes_docx
        else:
            docx = beleg_temp_datei(typ, rec.get("rechnungsnummer", ""),
                                    ".docx")
            docx_fuer(self.app, rec, docx, tse_anhang=False)
        try:
            # PDF-Cache: unveränderte Belege sofort aus dem Cache
            # (kein Word-Aufruf) — die Startzeit nach der Anmeldung
            # und wiederholte Vorschauen/Exporte profitieren.
            from services.pdf_cache import cached_konvertiere
            from services.docx2pdf import konvertierer_art
            art = konvertierer_art()
            if im_gui:
                pdf = im_hintergrund_mit_fortschritt(
                    self.app, f"{typ} wird als PDF erstellt",
                    lambda: cached_konvertiere(konvertiere, docx, path,
                                               art))
            else:
                pdf = cached_konvertiere(konvertiere, docx, path, art)
        except Exception as exc:
            raise RuntimeError(
                f"PDF-Erstellung fehlgeschlagen: {exc}") from exc
        if pdf:
            from documents.brief_ausgabe import brief_pdf_anpassen
            brief_pdf_anpassen(path, rec, firma=rec.get('firma_snapshot')
                or (self.app.get_company_data() if hasattr(self.app, 'get_company_data') else {}))
            self._letztes_docx = docx      # Quelle für 'In Word öffnen'
            if rec.get('tse') and not rec.get('kasse'):
                from services.tse_ausgabe import pdf_tse_hinzufuegen
                pdf_tse_hinzufuegen(rec, path)
            self._anlagen_an_pdf(rec, path)
            return
        raise RuntimeError(konverter_hinweis() + "\n\nDOCX-Datei: " + docx)

    @staticmethod
    def _anlagen_an_pdf(rec, path):
        """Anlagen werden in Export, Druck und E-Mail identisch angefügt."""
        anhaenge = (rec or {}).get("anhaenge") or []
        if anhaenge:
            from services.dokument_anhaenge import pdf_mit_anhaengen
            pdf_mit_anhaengen(path, anhaenge, path)

    def build_versand_pdf(self, rec, path):
        """Expliziter Export darf im Gegensatz zur Vorschau ein Angebot ausgeben."""
        from core import reisevertrag
        if reisevertrag.aktiv(rec):
            # Ein fehlgeschlagener Dateiexport darf keine neue, akzeptierbare
            # Reisefassung hinterlassen. SQLite und die Veröffentlichung nach
            # Möglichkeit gemeinsam zurückrollen; bestehendes PDF sichern.
            from pathlib import Path
            from core import storage
            import shutil,tempfile
            dest=Path(path)
            dest.parent.mkdir(parents=True,exist_ok=True)
            fd,temp=tempfile.mkstemp(prefix=".sortware-reise-",suffix=".pdf",dir=dest.parent)
            os.close(fd)
            temp=Path(temp);backup=None;published=False
            try:
                if dest.exists():
                    fd,name=tempfile.mkstemp(prefix=".sortware-alt-",suffix=".pdf",dir=dest.parent)
                    os.close(fd);backup=Path(name)
                    shutil.copyfile(dest,backup)
                with storage.transaction():
                    if self.app is not None:
                        from services.aerion_mail import require_reiseantwortkonto
                        require_reiseantwortkonto(self.app,rec)
                    angebot=reisevertrag.bereitstellen(rec)
                    temp.write_bytes(reisevertrag.angebot_pdf_bytes(angebot))
                    if temp.stat().st_size==0:
                        raise RuntimeError("Die Reisefassung konnte nicht geschrieben werden.")
                    os.replace(temp,dest);published=True
            except BaseException:
                if published:
                    if backup is not None:
                        # Sollte Windows die Wiederherstellung blockieren,
                        # die Sicherungsdatei niemals im finally vernichten.
                        sicherung=backup;backup=None
                        os.replace(sicherung,dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
            finally:
                temp.unlink(missing_ok=True)
                if backup is not None:backup.unlink(missing_ok=True)
            return
        self.build_record_pdf(rec, path)

    # ------------------------------------------------------ Export
    def export_record_pdf(self, rec=None, oeffnen=None, *, streng=False):
        app = self.app
        if rec is None or rec is False:
            recs = app._get_selected_belege(quiet=True)
            if not recs:
                return self.export_uebersicht_pdf()
            rec = recs[0]
        typ = rec.get("typ", "Rechnung")
        path, _ = QFileDialog.getSaveFileName(
            app, f"{typ} als PDF exportieren",
            f"{typ}_{rec.get('rechnungsnummer', '')}.pdf".replace("/", "-"),
            "PDF (*.pdf)")
        if not path:
            if streng:
                raise AusgabeAbgebrochen("PDF-Speicherdialog abgebrochen")
            return
        try:
            self.build_versand_pdf(rec, path)
        except Exception as exc:
            if streng:
                raise
            return QMessageBox.critical(app, "Fehler", str(exc))
        rec["pdf_pfad"] = path
        save_belege(app.belege_records)
        if (bool(oeffnen) if oeffnen is not None
                else app.a4_open_check.isChecked()):
            app._open_file(path)
        return path

    def export_uebersicht_pdf(self):
        app = self.app
        if not app.belege_records:
            return QMessageBox.information(app, "Hinweis",
                                           "Keine Daten vorhanden.")
        path, _ = QFileDialog.getSaveFileName(
            app, "Übersicht als PDF",
            f"Uebersicht_{datetime.now():%Y%m%d}.pdf", "PDF (*.pdf)")
        if not path:
            return
        from pos.beleg_uebersicht import uhrzeit_of
        from core.beleg_regeln import anzeigebetrag
        from core.firmen_snapshot import beleg_unternehmen
        header = ["Nummer", "Typ", "Empfänger", "Unternehmen", "Datum",
                  "Uhrzeit", "Gesamt", "Bezahlt", "Status"]
        rows = [[r.get("rechnungsnummer", ""), r.get("typ", ""),
                 (r.get("empfaenger") or {}).get("name", ""),
                 beleg_unternehmen(r),
                 r.get("datum", ""), uhrzeit_of(r),
                 f"{anzeigebetrag(r, r.get('gesamtbetrag', 0)):.2f}",
                 f"{anzeigebetrag(r, r.get('bezahlter_betrag', 0)):.2f}",
                 r.get("status", "")] for r in app.belege_records]
        try:
            build_list_pdf(path, "Übersicht", header, rows, land=True)
        except Exception as exc:
            return QMessageBox.critical(app, "Fehler", str(exc))
        app._open_file(path)
