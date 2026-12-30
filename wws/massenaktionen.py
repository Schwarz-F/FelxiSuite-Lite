"""Gezielte Aktionen für mehrere Artikel, ohne Lagerbuchungen."""
from math import isfinite
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from core import storage

RECHTE = {"kategorie": "wws.artikel_bearbeiten", "pos_sichtbar": "wws.artikel_bearbeiten",
          "min_bestand": "wws.mindestbestand", "csv": "wws.export_csv"}


def auswahlschluessel(node):
    if node is None:
        return None
    while node.parent() is not None:
        node = node.parent()
    ident = node.data(0, Qt.UserRole)
    return ("id", ident) if ident else ("name", node.text(0))


def artikel_auswahl(stamm, schluessel):
    """Eindeutig auflösen; niemals anhand eines ähnlichen Namens ersetzen."""
    nach_wert = {key: [] for key in schluessel}
    typen = dict.fromkeys(typ for typ, _ in nach_wert)
    for artikel in stamm:
        for typ in typen:
            wert = artikel.get(typ)
            if not isinstance(wert, (str, int, float, type(None))):
                continue
            treffer = nach_wert.get((typ, wert))
            if treffer is not None:
                treffer.append(artikel)
    if any(len(werte) != 1 for werte in nach_wert.values()):
        raise ValueError("Die Auswahl ist nicht mehr eindeutig verfügbar. Bitte die Liste aktualisieren.")
    eindeutig = {}
    for (artikel,) in nach_wert.values():
        eindeutig.setdefault(id(artikel), artikel)
    return list(eindeutig.values())


def felder_speichern(laden, speichern, schluessel, feld, wert):
    if feld == "min_bestand":
        if type(wert) not in (int, float) or not isfinite(wert) or not 0 <= wert <= 1e6:
            raise ValueError("Der Mindestbestand muss zwischen 0 und 1.000.000 liegen.")
    elif feld == "pos_sichtbar":
        if type(wert) is not bool:
            raise ValueError("Bitte eine gültige Kassensichtbarkeit wählen.")
    elif feld == "kategorie":
        if not isinstance(wert, str):
            raise ValueError("Bitte eine Kategorie eingeben.")
        wert = wert.strip()
    else:
        raise ValueError("Diese Eigenschaft kann nicht gesammelt bearbeitet werden.")
    with storage.transaction():
        stamm = laden()
        auswahl = artikel_auswahl(stamm, schluessel)
        for artikel in auswahl:
            artikel[feld] = wert
        speichern(stamm)
    return len(auswahl)


def _csv_wert(wert):
    if isinstance(wert, str) and wert.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + wert
    return wert


def export_csv(pfad, artikel):
    import csv
    felder = ("artikelnr", "name", "ean", "kategorie", "einheit", "bestand",
              "min_bestand", "ek_preis", "vk_preis", "pos_sichtbar")
    with open(pfad, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(felder)
        for a in artikel:
            writer.writerow([_csv_wert(a.get(feld, "")) for feld in felder])


class BestandsMassenaktionen:
    """Gemeinsame Aktionen für Toolbar und Kontextmenü."""

    def _bestandschluessel(self):
        return tuple(dict.fromkeys(filter(None, map(auswahlschluessel, self.t_bestand.selectedItems()))))

    def _bestand_bulk_darf(self, feld):
        if getattr(self,"_server_inventory_source",None) is not None:
            from wws.server_inventory_bulk_binding import permitted
            return permitted(self,feld)
        erlaubnis = getattr(self.app, "_aktion_erlaubt", None)
        if callable(erlaubnis):
            return bool(erlaubnis(RECHTE[feld]))
        if getattr(self.app, "session", None) is not None:
            from core.auth import AKTIONS_RECHTE
            return self.app.session.darf(AKTIONS_RECHTE[RECHTE[feld]])
        return True

    def _bestand_bulk_aktionen(self):
        return (
            ("Auswahl als CSV exportieren …", "csv"),
            ("Kategorie für Auswahl setzen …", "kategorie"),
            ("Kassensichtbarkeit für Auswahl setzen …", "pos_sichtbar"),
            ("Mindestbestand für Auswahl setzen …", "min_bestand"),
        )

    def _bestand_bulk_ausfuehren(self, feld):
        if getattr(self,"_server_inventory_source",None) is not None:
            from wws.server_inventory_bulk_binding import execute
            return execute(self,feld)
        from warenwirtschaft import load_artikel, save_artikel
        schluessel = self._bestandschluessel()
        if not schluessel or not self._bestand_bulk_darf(feld):
            return False
        datenprofil = storage.data_dir()
        anzahl = len(schluessel)
        if feld == "csv":
            wert, _ = QFileDialog.getSaveFileName(
                self, "Artikelauswahl exportieren", "artikelauswahl.csv", "CSV (*.csv)")
            ok = bool(wert)
        elif feld == "kategorie":
            wert, ok = QInputDialog.getText(self, "Kategorie setzen",
                                            f"Neue Kategorie für {anzahl} Artikel (leer = entfernen):")
        elif feld == "pos_sichtbar":
            wert, ok = QInputDialog.getItem(self, "Kassensichtbarkeit setzen",
                                            f"{anzahl} Artikel an der Kasse:",
                                            ["Anzeigen", "Ausblenden"], editable=False)
            wert = wert == "Anzeigen"
        elif feld == "min_bestand":
            wert, ok = QInputDialog.getDouble(self, "Mindestbestand setzen",
                f"Neue Warnschwelle für {anzahl} Artikel (Bestandsmengen bleiben unverändert):",
                0.0, 0.0, 1_000_000.0, 2)
        else:
            return False
        if not ok:
            return False
        if datenprofil != storage.data_dir() or not self._bestand_bulk_darf(feld):
            QMessageBox.warning(self, "Artikelauswahl", "Datenprofil oder Berechtigung haben sich geändert.")
            return False
        try:
            if feld == "csv":
                export_csv(wert, artikel_auswahl(load_artikel(), schluessel))
                ergebnis = f"{anzahl} Artikel exportiert."
            else:
                felder_speichern(load_artikel, save_artikel, schluessel, feld, wert)
                self.refresh_bestand()
                self._extern_refresh()
                ergebnis = f"{anzahl} Artikel aktualisiert."
        except (ValueError, OSError, SQLiteError) as exc:
            QMessageBox.warning(self, "Artikelauswahl", str(exc))
            return False
        status_bar = getattr(self.app, "statusBar", None)
        if callable(status_bar) and status_bar() is not None:
            status_bar().showMessage(ergebnis, 4000)
        else:
            QMessageBox.information(self, "Artikelauswahl", ergebnis)
        return True
