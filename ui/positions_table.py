"""Gemeinsamer Editor-Zusatz für Positions-Tabellen (Rechnungserstellung
und Bondruck/Kassenbon).

- ALLE Felder sind direkt in der Tabelle editierbar: Doppelklick (oder
  F2 / Eingabe / Direkteingabe) auf das jeweilige Feld – der große
  Positions-Editor öffnet sich NUR noch über den ⛶-Button.
- Rabatt-Button: gemeinsamer Touchdialog für ausgewählten Artikel oder
  gesamten Beleg. Artikelbezogene Nachlässe sind fest mit der Artikelzeile
  verbunden; Belegrabatte werden über den Host verwaltet.

Die Host-Klasse stellt bereit:
- self.items           -> Positionsliste (Liste von Dicts)
- self.table           -> QTableWidget mit 6 Spalten
                         (Artikel, Bemerkung, Menge, Preis, MwSt, Summe)
- self._pos_refresh()  -> nach Änderungen aufräumen (Render + Summen)
- self._rabatt_anwenden(name, betrag, mwst, basis_gesamt)
"""
from PySide6.QtWidgets import (QPushButton, QAbstractItemView, QInputDialog,
                               QMessageBox, QDialog,
                               QHeaderView)

from core.positionen_bearbeitung import ist_textposition, position_aendern, positions_zahl
from ui.positionen_tabellen import fuelle_positionstabelle,rabattspalte_einrichten,rabattzelle_aendern
from core.dokument_rabatt import (anlegen, rabattfaehig, positionsbetrag, synchronisieren, verschieben, belegrabatt_basis, auswahl_entfernen)
from core.berechnung import brutto_summe, nachlass_betrag
from copy import deepcopy

COL_NAME, COL_BEM, COL_MENGE, COL_PREIS, COL_MWST, COL_SUMME = range(6)


def _pos_float(text, extras=""):
    """Kompatibler alter Importname für die zentrale Zahlenvalidierung."""
    return positions_zahl(text, extras)


class EditablePositionsTable:
    """Mixin für inline-editierbare Positions-Tabellen (siehe Modul-Doc)."""

    def _pos_setup_table(self, mit_rabatt=True, mit_freitext=True, rabattspalte=False):
        """Tabelle konfigurieren: Doppelklick editiert das einzelne Feld.
        mit_rabatt=False lässt den 'Rabatt…'-Eintrag weg (z. B. Lieferschein);
        mit_freitext=False den Freitext-Eintrag (Text gehört ins Freitext-
        Feld, nicht in die Tabelle).
        """
        self._pos_updating = False
        if rabattspalte:rabattspalte_einrichten(self.table,6)
        self.table.setEditTriggers(
            QAbstractItemView.DoubleClicked
            | QAbstractItemView.EditKeyPressed
            | QAbstractItemView.AnyKeyPressed)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.itemChanged.connect(self._pos_cell_changed)
        # Rechtsklick: Zelle/Zeile kopieren + Positions-Aktionen
        from ui.context_menu import attach_standard_context_menu
        actions = [
            ("Artikel hinzufügen…", self._add_item_dialog),
        ]
        if mit_freitext:
            actions.append(("Freitext-Position hinzufügen",
                            self._add_freitext))
        actions += [
            ("Position entfernen", self._remove_item),
            None,
            ("Position nach oben", lambda: self._move_item(-1)),
            ("Position nach unten", lambda: self._move_item(1)),
        ]
        if mit_rabatt:
            actions += [None, ("Rabatt…", self._rabatt_dialog)]
        actions.append(("Großer Positions-Editor…", self._positions_editor))
        attach_standard_context_menu(self.table, actions=actions)

    def _pos_cell_changed(self, item):
        """Bearbeitung über die gemeinsame Qt-freie Positionslogik."""
        if getattr(self, "_pos_updating", False):
            return
        zeile, spalte = item.row(), item.column()
        if not 0 <= zeile < len(self.items):
            return
        if spalte==7 and getattr(self.table,"_rabattspalte",False):
            try:rabattzelle_aendern(self.items,zeile,item.text())
            except ValueError as exc:QMessageBox.warning(self,"Rabatt",str(exc))
            self._pos_refresh();return
        if self.items[zeile].get("doc_rabatt_ziel") or self.items[zeile].get("doc_belegrabatt_id"):
            self._pos_render_table()
            return
        from ui.positions_dates import change_date
        if spalte == 6:
            if change_date(self, item, 6):
                self._pos_refresh()
            else:
                self._pos_render_table()
            return
        felder = ("name", "beschreibung", "menge", "preis", "mwst", None)
        feld = felder[spalte] if 0 <= spalte < len(felder) else None
        if feld is None:
            return
        # Auch bei ungültigen Werten den angezeigten Originalwert wieder
        # herstellen, statt einen falschen Text im Editor stehen zu lassen.
        vorher = dict(self.items[zeile])
        alter_name = str(vorher.get("name", ""))
        ok = position_aendern(self.items[zeile], feld, item.text())
        if ok and feld == "preis" and self.items[zeile].get("text") == "Freitext" \
                and float(self.items[zeile].get("preis") or 0) != 0:
            self.items[zeile].pop("text", None)
        if ok and feld in ("name", "beschreibung", "preis") and alter_name.startswith("Rabatt"):
            # UI-Änderungen am Nachlass dürfen nicht beim Rendern von der
            # automatisch berechneten Rabattvorlage überschrieben werden.
            self.items[zeile]["rabatt_manuell"] = True
        if self.items[zeile] != vorher:
            self._pos_refresh()
        else:
            self._pos_render_table()

    def _pos_render_table(self):
        """Positionsliste in einem signalgeschützten Qt-Update anzeigen."""
        synchronisieren(self.items)
        self._pos_updating = True
        try:
            if getattr(self.table,"_rabattspalte",False):
                cfg=getattr(self,"cfg",None)
                self.table.setColumnHidden(7,cfg is not None and not cfg.get("rabatt_erlaubt"))
            fuelle_positionstabelle(self.table, self.items, anzahlungen=getattr(self, '_anzahlungen', ()))
            from ui.positions_dates import render_dates
            render_dates(self, 6)
        finally:
            self._pos_updating = False

    # -------------------------------------------------- Toolbar-Aktionen
    def _positions_editor(self):
        """Großer Positions-Editor (Excel-/CSV-Import/Export, Duplizieren,
        Summenleiste). Hosts können diese Methode überschreiben (z. B.
        Rechnungserstellung mit eigenem Dialog); Standard ist der
        gemeinsame ui.positionen_editor.PositionenEditor."""
        from ui.positionen_editor import PositionenEditor
        dlg = PositionenEditor(self.items, self)
        if dlg.exec() == QDialog.Accepted:
            self.items = [dict(i) for i in dlg.items]
            self._pos_refresh()

    def _add_freitext(self):
        """Freitext-Position: reiner Text ohne Betrag (kein Bestand,
        keine Summe) – für Zwischentexte in Aufstellungen oder Briefe."""
        self.items.append({"name": "", "beschreibung": "", "menge": 1,
                           "leerzeile": True, "preis": 0.0, "mwst": 0.0,
                           "aus_lager": False, "art": "Ware"})
        self._pos_refresh()
        try:
            # Freitext lebt in der Bemerkungs-Spalte (dorthin tippen)
            self.table.editItem(
                self.table.item(len(self.items) - 1, COL_BEM))
        except AttributeError:
            pass

    def _add_item_dialog(self):
        """Artikel-Dialog; Freitextzeile bleibt unverändert hängen."""
        from ui.artikel_dialog import ArtikelHinzufuegenDialog
        dlg = ArtikelHinzufuegenDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_item:
            return
        neu = dlg.result_item
        from ui.positions_dates import default_date
        datum = default_date(self)
        if datum and not ist_textposition(neu):
            neu["leistungsdatum"] = datum
        for it in self.items:
            if not it.get("leerzeile") and not neu.get("leerzeile") \
                    and it.get("leistungsdatum", "") == neu.get("leistungsdatum", "") \
                    and it.get("name") == neu.get("name") \
                    and it.get("artikel_id") == neu.get("artikel_id") \
                    and abs(it.get("preis", 0) - neu.get("preis", 0)) < 0.005 \
                    and it.get("mwst") == neu.get("mwst") \
                    and not it.get("beschreibung") \
                    and not neu.get("beschreibung"):
                it["menge"] += neu.get("menge", 1)
                break
        else:
            self.items.append(neu)
        self._pos_refresh()

    def _remove_item(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()},
                      reverse=True)
        if any(r >= len(self.items) for r in rows):
            if len(rows) == 1 and hasattr(self, "_anzahlung_position_entfernen"):
                self._anzahlung_position_entfernen(rows[0])
            return
        vorher = list(self.items)
        auswahl_entfernen(self.items,rows)
        hook = getattr(self, "_rabatt_positionen_geaendert", None)
        if hook is not None:
            hook(vorher)
        self._pos_refresh()

    def _move_item(self, delta):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if len(rows) != 1:
            return
        r = rows[0]
        n = r + delta
        if 0 <= r < len(self.items) and 0 <= n < len(self.items):
            n = verschieben(self.items,r,delta)
            self._pos_refresh()
            self.table.selectRow(n)

    def _rabatt_button(self, text="%"):
        """Rabatt-Button für die Toolbar erzeugen (Host merkt sich ihn,
        um ihn je nach Dokumenttyp ein-/auszublenden)."""
        b = QPushButton(text)
        b.setProperty("class", "secondary")
        b.setFixedWidth(40)
        b.setMinimumHeight(28)
        b.setToolTip("Rabatt auf ausgewählten Artikel oder gesamten Beleg")
        b.clicked.connect(self._rabatt_dialog)
        self.btn_rabatt = b
        return b

    # -------------------------------------------------- Rabatt-Dialog
    def _rabatt_dialog(self):
        if getattr(self,"_rabatt_offen",False):return
        from pos.rabatt_dialog import RabattDialog
        self._rabatt_offen=True
        try:
            cfg=getattr(self,"cfg",None)
            # Document records have a separately persisted global discount;
            # bondruck/generic editors add a new rebate to the current sum.
            total=brutto_summe(self.items)
            selected=sorted({i.row() for i in self.table.selectedIndexes()})
            index=selected[0] if len(selected)==1 else None
            if any(r >= len(self.items) for r in selected): return
            position=None
            if index is not None and 0<=index<len(self.items) and rabattfaehig(self.items[index]):
                available=brutto_summe([self.items[index]])
                if available>0:position=(self.items[index].get("name","Artikel"),available)
            if total<=0 and position is None:return QMessageBox.information(self,"Rabatt","Keine rabattfähigen Positionen vorhanden.")
            before=deepcopy(self.items)
            dlg=RabattDialog(total,self,position=position)
            if dlg.exec()!=QDialog.Accepted or dlg.rabatt is None:return
            if self.items!=before:return QMessageBox.warning(self,"Rabatt","Der Beleg hat sich geändert. Bitte erneut auswählen.")
            wert,unit=dlg.rabatt
            try:
                if dlg.positionsrabatt and position is not None:
                    anlegen(self.items,index,wert,unit)
                    self._pos_refresh()
                    self.table.selectRow(index)
                else:
                    amount=nachlass_betrag(total,wert,unit)
                    name=f"Rabatt ({wert:g}%)" if unit=="%" else "Rabatt"
                    self._rabatt_anwenden(name,amount,0,total,wert if unit=="%" else None)
            except ValueError as exc:
                QMessageBox.warning(self,"Rabatt",str(exc))
        finally:self._rabatt_offen=False
