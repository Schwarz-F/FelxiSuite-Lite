"""Tab 'Import / Export' – Excel/CSV für Artikel & Kunden, Design-Export,
externe Rechnungen erfassen, Listen-PDFs."""
import csv
import json
import os
import zipfile
from datetime import datetime

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QGroupBox, QPushButton, QMessageBox,
                               QFileDialog, QDialog)

from core.optional_dependencies import excel_bibliothek as _excel_bibliothek

from core.storage import (load_artikelstamm, save_artikelstamm,
                          load_kunden, save_kunden, save_belege)
from application.import_service import StammdatenImportService
from documents.settings import DESIGN, save_design
from documents.layouts import load_overrides, save_overrides
import core.storage as _S
from pdfs.listen import build_list_pdf
from core.mailer import MAIL_TEMPLATES, save_mail_templates


class ImportExportTab(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        outer = QVBoxLayout(self)

        gb1 = QGroupBox("Artikelstamm")
        h1 = QHBoxLayout(gb1)
        for text, slot in (("Export Excel", lambda: self._export_artikel("xlsx")),
                           ("Export CSV", lambda: self._export_artikel("csv")),
                           ("Import (Excel/CSV)", self._import_artikel),
                           ("Lagerliste als PDF", self._artikel_pdf)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            h1.addWidget(b)
        h1.addStretch()
        outer.addWidget(gb1)

        gb2 = QGroupBox("Kunden")
        h2 = QHBoxLayout(gb2)
        for text, slot in (("Export Excel", lambda: self._export_kunden("xlsx")),
                           ("Export CSV", lambda: self._export_kunden("csv")),
                           ("Import (Excel/CSV)", self._import_kunden),
                           ("Kundenliste als PDF", self._kunden_pdf)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            h2.addWidget(b)
        h2.addStretch()
        outer.addWidget(gb2)

        gb3 = QGroupBox("Belege")
        h3 = QHBoxLayout(gb3)
        b_ext = QPushButton("Externe Rechnung erfassen...")
        b_ext.clicked.connect(self._externe_rechnung)
        b_uebersicht = QPushButton("Rechnungsübersicht als PDF")
        b_uebersicht.clicked.connect(self.app.export_uebersicht_pdf)
        h3.addWidget(b_ext)
        h3.addWidget(b_uebersicht)
        h3.addStretch()
        outer.addWidget(gb3)

        gb4 = QGroupBox("Word-Vorlagen && E-Mail-Vorlagen")
        h4 = QHBoxLayout(gb4)
        b_dexp = QPushButton("Exportieren (.zip)")
        b_dexp.clicked.connect(self._export_design)
        b_dimp = QPushButton("Importieren (.zip / .json)")
        b_dimp.clicked.connect(self._import_design)
        h4.addWidget(b_dexp)
        h4.addWidget(b_dimp)
        h4.addStretch()
        outer.addWidget(gb4)

        hint = QLabel("Import-Spalten Artikel: Name; Beschreibung; EK; VK; "
                      "MwSt; Bestand (leer = unbegrenzt). Kunden: Name; "
                      "Adresse (mit | getrennt); E-Mail; Telefon.")
        hint.setStyleSheet("color: #8a8a8a;")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        outer.addStretch()

    # ------------------------------------------------------ Artikel
    def _export_artikel(self, fmt):
        daten = load_artikelstamm()
        if not daten:
            return QMessageBox.information(self, "Export", "Keine Artikel.")
        path = self._save_path(f"Artikel_{datetime.now():%Y%m%d}.{fmt}", fmt)
        if not path:
            return
        header = ["Name", "Beschreibung", "EK", "VK", "MwSt", "Bestand"]
        rows = [[a.get("name", ""), a.get("beschreibung", ""),
                 a.get("ek_preis", 0), a.get("vk_preis", 0),
                 a.get("mwst", 19),
                 "" if a.get("bestand") is None else a["bestand"]]
                for a in daten]
        self._write(path, fmt, header, rows, "Artikel")

    def _import_artikel(self):
        rows = self._read_table("Artikel importieren")
        if rows is None:
            return
        datensaetze = []
        for r in rows:
            if not r or not str(r[0]).strip():
                continue
            try:
                bestand = (None if len(r) < 6 or r[5] in ("", None)
                           else float(str(r[5]).replace(",", ".")))
                datensaetze.append({
                    "name": str(r[0]).strip(),
                    "beschreibung": str(r[1] or "").strip() if len(r) > 1 else "",
                    "ek_preis": float(str(r[2] or 0).replace(",", ".")) if len(r) > 2 else 0.0,
                    "vk_preis": float(str(r[3] or 0).replace(",", ".")) if len(r) > 3 else 0.0,
                    "mwst": float(str(r[4] or 19).replace(",", ".")) if len(r) > 4 else 19.0,
                    "bestand": bestand})
            except (ValueError, TypeError):
                continue
        try:
            anzahl = StammdatenImportService(session=getattr(self.app, 'session', None)).artikel_importieren(datensaetze)
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Artikelimport", str(exc))
        self.app.refresh_artikelverwaltung()
        self.app.refresh_artikel_combo()
        QMessageBox.information(self, "Import",
                                f"{anzahl} Artikel importiert/aktualisiert.")

    def _artikel_pdf(self):
        daten = load_artikelstamm()
        if not daten:
            return QMessageBox.information(self, "PDF", "Keine Artikel.")
        path = self._save_path(f"Lagerliste_{datetime.now():%Y%m%d}.pdf",
                               "pdf")
        if not path:
            return
        rows = [[a.get("name", ""), a.get("beschreibung", ""),
                 f"{a.get('ek_preis', 0):.2f}", f"{a.get('vk_preis', 0):.2f}",
                 f"{a.get('mwst', 19):.0f}%",
                 "unbegrenzt" if a.get("bestand") is None
                 else f"{a['bestand']:g}"] for a in daten]
        try:
            build_list_pdf(path, "Lagerliste",
                           ["Name", "Beschreibung", "EK", "VK", "MwSt",
                            "Bestand"], rows)
        except Exception as exc:
            return QMessageBox.critical(self, "Fehler", str(exc))
        self.app._open_file(path)

    # ------------------------------------------------------ Kunden
    def _export_kunden(self, fmt):
        daten = load_kunden()
        if not daten:
            return QMessageBox.information(self, "Export", "Keine Kunden.")
        path = self._save_path(f"Kunden_{datetime.now():%Y%m%d}.{fmt}", fmt)
        if not path:
            return
        header = ["Name", "Adresse", "E-Mail", "Telefon",
                  "KaufAufRechnung", "SEPA"]
        rows = [[k.get("name", ""),
                 "|".join(k.get("adresse_zeilen", [])),
                 k.get("email", ""), k.get("telefon", ""),
                 "Ja" if k.get("kauf_auf_rechnung") else "Nein",
                 "Ja" if k.get("sepa_mandat") else "Nein"] for k in daten]
        self._write(path, fmt, header, rows, "Kunden")

    def _import_kunden(self):
        rows = self._read_table("Kunden importieren")
        if rows is None:
            return
        datensaetze = []
        for r in rows:
            if not r or not str(r[0]).strip():
                continue
            datensaetze.append({
                "name": str(r[0]).strip(),
                "adresse_zeilen": [z.strip() for z in
                    str(r[1] or "").split("|") if z.strip()]
                    if len(r) > 1 else [],
                "email": str(r[2] or "").strip() if len(r) > 2 else "",
                "telefon": str(r[3] or "").strip() if len(r) > 3 else ""})
        try:
            anzahl = StammdatenImportService(session=getattr(self.app, 'session', None)).kunden_importieren(datensaetze)
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Kundenimport", str(exc))
        self.app.refresh_kunden_view()
        self.app.refresh_kunden_list()
        QMessageBox.information(self, "Import",
                                f"{anzahl} Kunden importiert/aktualisiert.")

    def _kunden_pdf(self):
        daten = load_kunden()
        if not daten:
            return QMessageBox.information(self, "PDF", "Keine Kunden.")
        path = self._save_path(f"Kundenliste_{datetime.now():%Y%m%d}.pdf",
                               "pdf")
        if not path:
            return
        rows = [[k.get("name", ""), ", ".join(k.get("adresse_zeilen", [])),
                 k.get("email", ""), k.get("telefon", ""),
                 "Ja" if k.get("kauf_auf_rechnung") else "Nein"]
                for k in daten]
        try:
            build_list_pdf(path, "Kundenliste",
                           ["Name", "Adresse", "E-Mail", "Telefon",
                            "Kauf auf Rechnung"], rows)
        except Exception as exc:
            return QMessageBox.critical(self, "Fehler", str(exc))
        self.app._open_file(path)

    # ------------------------------------------------------ Belege/Design
    def _externe_rechnung(self):
        from app import ExterneRechnungDialog
        dlg = ExterneRechnungDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.result_record:
            self.app.belege_records.append(dlg.result_record)
            save_belege(self.app.belege_records)
            self.app.refresh_belege_view()

    def _export_design(self):
        path = self._save_path("word_vorlagen.zip", "zip")
        if not path:
            return
        data_dir = getattr(_S, "DATA_DIR")
        paket = {"version": 1, "design": DESIGN,
                 "mail_templates": MAIL_TEMPLATES,
                 "word_layouts": load_overrides()}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(
                paket, ensure_ascii=False, indent=2))
            root = os.path.join(data_dir, "word_templates")
            if os.path.isdir(root):
                for folder, _dirs, files in os.walk(root):
                    for name in files:
                        if not name.lower().endswith(".docx"):
                            continue
                        full = os.path.join(folder, name)
                        relative = os.path.relpath(full, root).replace("\\", "/")
                        zf.write(full, "word_templates/" + relative)
        QMessageBox.information(self, "Export", f"Exportiert:\n{path}")

    def _import_design(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Word-Vorlagen importieren", "",
            "Vorlagenpaket (*.zip);;Altes JSON (*.json)")
        if not path:
            return
        try:
            if path.lower().endswith(".zip"):
                with zipfile.ZipFile(path) as zf:
                    data = json.loads(zf.read("manifest.json"))
                    root = os.path.join(getattr(_S, "DATA_DIR"),
                                        "word_templates")
                    os.makedirs(root, exist_ok=True)
                    for entry in zf.namelist():
                        prefix = "word_templates/"
                        if not entry.startswith(prefix):
                            continue
                        relative = entry[len(prefix):]
                        teile = relative.replace("\\", "/").split("/")
                        if not relative or any(x in ("", ".", "..")
                                               for x in teile):
                            continue
                        if not relative.lower().endswith(".docx"):
                            continue
                        ziel = os.path.abspath(os.path.join(root, *teile))
                        if os.path.commonpath([os.path.abspath(root), ziel]) \
                                != os.path.abspath(root):
                            continue
                        os.makedirs(os.path.dirname(ziel), exist_ok=True)
                        with open(ziel, "wb") as out:
                            out.write(zf.read(entry))
                from core.doktypen import load_doktypen, save_doktypen
                from core.doktypen import cache_leeren as doktypen_cache_leeren
                doktypen_cache_leeren()
                typen = load_doktypen()
                data_dir = getattr(_S, "DATA_DIR")
                typen_dir = os.path.join(data_dir, "word_templates", "types")
                geaendert = False
                for typ, cfg in typen.items():
                    safe = "".join(c if c.isalnum() or c in "_-" else "_"
                                   for c in typ)
                    vorlage = os.path.join(typen_dir, safe + ".docx")
                    if os.path.isfile(vorlage):
                        cfg["docx_vorlage"] = vorlage
                        geaendert = True
                if geaendert:
                    save_doktypen(typen)
            else:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
        except Exception as exc:
            return QMessageBox.critical(self, "Fehler", str(exc))
        if isinstance(data.get("word_layouts"), dict):
            save_overrides(data["word_layouts"])
        if isinstance(data.get("design"), dict):
            DESIGN.update(data["design"])
            save_design(DESIGN)
        if isinstance(data.get("mail_templates"), dict):
            for k, v in data["mail_templates"].items():
                if isinstance(v, dict):
                    MAIL_TEMPLATES[k] = v
            save_mail_templates(MAIL_TEMPLATES)
        # Design-Formular im neuen Tab 'Dokumente & Vorlagen' aktualisieren
        dt = getattr(self.app, "dokumente_tab", None)
        if dt and getattr(dt, "design", None):
            dt.design._fill_vorlagen()
            dt.design.refresh_forms()
        if dt and getattr(dt, "mailvorlagen", None):
            dt.mailvorlagen.refresh_forms()
        QMessageBox.information(self, "Import", "Design/Vorlagen importiert.")

    # ------------------------------------------------------ Helfer
    def _save_path(self, vorschlag, fmt):
        path, _ = QFileDialog.getSaveFileName(
            self, "Speichern", vorschlag, f"{fmt.upper()} (*.{fmt})")
        return path

    def _write(self, path, fmt, header, rows, sheet):
        try:
            if fmt == "xlsx":
                if not _excel_bibliothek():
                    return QMessageBox.critical(self, "Fehler",
                                                "openpyxl fehlt.")
                wb = _excel_bibliothek().Workbook()
                ws = wb.active
                ws.title = sheet
                ws.append(header)
                for r in rows:
                    ws.append(r)
                wb.save(path)
            else:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f, delimiter=";")
                    w.writerow(header)
                    w.writerows(rows)
            QMessageBox.information(self, "Export", f"Exportiert:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def _read_table(self, titel):
        path, _ = QFileDialog.getOpenFileName(
            self, titel, "", "Tabellen (*.xlsx *.csv)")
        if not path:
            return None
        try:
            if path.lower().endswith(".xlsx"):
                if not _excel_bibliothek():
                    QMessageBox.critical(self, "Fehler", "openpyxl fehlt.")
                    return None
                wb = _excel_bibliothek().load_workbook(path)
                rows = [list(r) for r in
                        wb.active.iter_rows(min_row=2, values_only=True)]
            else:
                with open(path, encoding="utf-8-sig", newline="") as f:
                    sample = f.read(2048)
                    f.seek(0)
                    delim = ";" if sample.count(";") >= sample.count(",") \
                        else ","
                    rows = list(csv.reader(f, delimiter=delim))[1:]
            return rows
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))
            return None
