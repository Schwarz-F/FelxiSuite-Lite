"""Einstellungen → Darstellung: Farben, Verläufe, Transparenz, Themes.

Der Nutzer kann die Farbwelt der App anpassen:
- Basisfarben (Hintergrund außen/Panels/Eingaben, Rahmen, Text,
  Akzentfarbe inkl. Hover/Klick/Textfarbe) per Farbdialog
- CSS-Verläufe (linear-gradient/radial-gradient) für Fenster,
  Ribbon-Körper und Sidebar – frei editierbar, live übersetzt
- Transparenz-Slider (Auswahl-Highlight, Ribbon-Abdeckung, Panels)
- Themes speichern/laden/löschen, aktivieren, importieren/exportieren

Alle Änderungen werden sofort live angewendet (QApplication-Stylesheet)
und beim Klick auf 'Speichern & aktivieren' in settings.json
('theme_aktiv') persistiert, so dass der Zustand den Neustart überlebt.
"""
import copy
import json
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QFileDialog, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton,
                               QSlider, QVBoxLayout, QWidget)

from core.theme import (DEFAULT_THEME, GRADIENTS, OPACITIES, TOKENS,
                        ist_farbe, ist_verlauf, liste_themes,
                        theme_exportieren, theme_importieren, theme_laden,
                        theme_loeschen, theme_speichern)
from ui.qss_builder import app_qss_mit_theme

_VERLAUFS_HINT = ("CSS-Verlauf, z. B.  linear-gradient(180deg, #101418, "
                  "#2a3340)  oder  radial-gradient(circle, #333, #111). "
                  "Leer = Flachfarbe.")


class _FarbZeile(QWidget):
    """Label + Farbfeld-Button + Hex-Eingabe in einer Zeile."""

    def __init__(self, label, wert, hinweis="", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(label)
        if hinweis:
            self.label.setToolTip(hinweis)
        lay.addWidget(self.label, 0)
        self.btn = QPushButton()
        self.btn.setFixedSize(34, 22)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self._farbe_waehlen)
        lay.addWidget(self.btn, 0)
        self.edit = QLineEdit(wert)
        self.edit.setFixedWidth(120)
        self.edit.textChanged.connect(self._text_geaendert)
        lay.addWidget(self.edit, 0)
        lay.addStretch(1)
        self._farbe_setzen(wert, still=True)

    def wert(self) -> str:
        return self.edit.text().strip()

    def _farbe_setzen(self, wert, still=False):
        if ist_farbe(wert) and wert:
            self.btn.setStyleSheet(
                f"background: {wert}; border: 1px solid #555;"
                "border-radius: 4px;")
        else:
            self.btn.setStyleSheet(
                "background: transparent; border: 1px dashed #555;"
                "border-radius: 4px;")
        if not still:
            self.edit.setText(wert)

    def _text_geaendert(self, text):
        self._farbe_setzen(text, still=True)

    def _farbe_waehlen(self):
        aktuell = self.wert() or "#000000"
        farbe = QColorDialog.getColor(QColor(aktuell), self,
                                      "Farbe wählen")
        if farbe.isValid():
            self.edit.setText(farbe.name())


class DarstellungPanel(QWidget):
    """Untertab 'Darstellung' in den Einstellungen."""

    def __init__(self, app, owner=None):
        super().__init__()
        self.app = app
        self.owner = owner          # SettingsTab (hält self.settings)
        self.theme = self._start_theme_laden()
        self._baue_ui()
        self._werte_in_ui()

    # ------------------------------------------------------------ Daten
    def _start_theme_laden(self) -> dict:
        s = self.owner.settings if self.owner else {}
        name = (s.get("theme_aktiv") or "").strip()
        if name:
            t = theme_laden(name)
            if t:
                return t
        # Kein gespeichertes Theme: Werte aus den Basiseinstellungen
        # übernehmen (falls dort historisch Farben gepflegt wurden)
        t = dict(DEFAULT_THEME)
        t["name"] = ""
        return t

    # -------------------------------------------------------------- UI
    def _baue_ui(self):
        outer = QVBoxLayout(self)

        # ---- Themes: Liste + Aktionen ----
        gb_th = self._gruppe("Themes")
        row_th = QHBoxLayout()
        self.lst_themes = QListWidget()
        self.lst_themes.setMaximumHeight(110)
        self.lst_themes.itemDoubleClicked.connect(
            lambda *_: self._theme_aktivieren())
        row_th.addWidget(self.lst_themes, 1)
        col = QVBoxLayout()
        b_aktiv = QPushButton("Aktivieren")
        b_aktiv.clicked.connect(self._theme_aktivieren)
        b_neu = QPushButton("Als neues Theme speichern…")
        b_neu.clicked.connect(self._theme_speichern_unter)
        b_ueber = QPushButton("Auswahl überschreiben")
        b_ueber.clicked.connect(self._theme_überschreiben)
        b_del = QPushButton("Löschen")
        b_del.clicked.connect(self._theme_loeschen)
        b_imp = QPushButton("Importieren…")
        b_imp.clicked.connect(self._theme_importieren)
        b_exp = QPushButton("Exportieren…")
        b_exp.clicked.connect(self._theme_exportieren)
        for b in (b_aktiv, b_neu, b_ueber, b_del, b_imp, b_exp):
            col.addWidget(b)
        col.addStretch()
        row_th.addLayout(col)
        gb_th.setLayout(row_th)
        outer.addWidget(gb_th)

        # ---- Farben ----
        gb_farben = self._gruppe("Farben")
        grid = QGridLayout(gb_farben)
        self.farb_zeilen = {}
        for i, (key, label, default, hinweis) in enumerate(TOKENS):
            zeile = _FarbZeile(label, default, hinweis)
            zeile.edit.textChanged.connect(self._live_anwenden)
            self.farb_zeilen[key] = zeile
            grid.addWidget(zeile, i // 2, (i % 2) * 2, 1, 1)
        outer.addWidget(gb_farben)

        # ---- Verläufe ----
        gb_grad = self._gruppe("Verläufe (CSS)")
        v_grad = QVBoxLayout(gb_grad)
        self.grad_edits = {}
        for key, label, hinweis in GRADIENTS:
            v_grad.addWidget(QLabel(label + ":"))
            e = QLineEdit()
            e.setPlaceholderText(_VERLAUFS_HINT)
            e.textChanged.connect(self._live_anwenden)
            self.grad_edits[key] = e
            v_grad.addWidget(e)
        hint = QLabel(_VERLAUFS_HINT)
        hint.setStyleSheet("color: #8a8a8a; font-size: 11px;")
        hint.setWordWrap(True)
        v_grad.addWidget(hint)
        outer.addWidget(gb_grad)

        # ---- Transparenz ----
        gb_op = self._gruppe("Transparenz")
        v_op = QVBoxLayout(gb_op)
        self.opacity_slider = {}
        for key, label, default, hinweis in OPACITIES:
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setToolTip(hinweis)
            row.addWidget(lbl, 0)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(default)
            slider.setFixedWidth(180)
            slider.valueChanged.connect(self._live_anwenden)
            wert_lbl = QLabel(str(default))
            wert_lbl.setFixedWidth(34)
            slider.valueChanged.connect(
                lambda v, l=wert_lbl: l.setText(str(v)))
            self.opacity_slider[key] = slider
            row.addWidget(slider, 0)
            row.addWidget(wert_lbl, 0)
            row.addStretch(1)
            holder = QWidget()
            holder.setLayout(row)
            v_op.addWidget(holder)
        outer.addWidget(gb_op)

        # ---- Aktionen unten ----
        row_a = QHBoxLayout()
        b_aktivieren = QPushButton("Speichern & aktivieren")
        b_aktivieren.clicked.connect(self._speichern_aktivieren)
        b_zurück = QPushButton("Auf Standard zurücksetzen")
        b_zurück.clicked.connect(self._auf_standard)
        b_vorschau = QPushButton("Vorschau (ohne Speichern)")
        b_vorschau.clicked.connect(self._live_anwenden)
        row_a.addWidget(b_aktivieren)
        row_a.addWidget(b_vorschau)
        row_a.addWidget(b_zurück)
        row_a.addStretch()
        outer.addLayout(row_a)

        self.hinweis = QLabel("")
        self.hinweis.setStyleSheet("color: #8a8a8a;")
        self.hinweis.setWordWrap(True)
        outer.addWidget(self.hinweis)
        outer.addStretch()

        self._themes_auffrischen()

    def _gruppe(self, titel):
        from PySide6.QtWidgets import QGroupBox
        gb = QGroupBox(titel)
        return gb

    # ------------------------------------------------- UI <-> Theme-Dict
    def aktuelles_theme(self) -> dict:
        t = copy.deepcopy(DEFAULT_THEME)
        t["name"] = self.e_name.text().strip() if hasattr(
            self, "e_name") else ""
        for key, zeile in self.farb_zeilen.items():
            t[key] = zeile.wert()
        for key, e in self.grad_edits.items():
            t[key] = e.text().strip()
        for key, s in self.opacity_slider.items():
            t[key] = s.value()
        return t

    def _werte_in_ui(self):
        t = self.theme
        # Theme-Name-Feld (falls noch nicht gebaut: nachholen)
        if not hasattr(self, "e_name"):
            gb = self._gruppe("Aktuelles Theme")
            h = QHBoxLayout(gb)
            h.addWidget(QLabel("Name:"))
            self.e_name = QLineEdit(t.get("name") or "")
            self.e_name.setPlaceholderText(
                "Name für's Speichern (leer = Standard)")
            h.addWidget(self.e_name, 1)
            self.layout().insertWidget(0, gb)
        self.e_name.setText(t.get("name") or "")
        for key, zeile in self.farb_zeilen.items():
            zeile.edit.setText(t.get(key) or "")
        for key, e in self.grad_edits.items():
            e.setText(t.get(key) or "")
        for key, s in self.opacity_slider.items():
            s.setValue(int(t.get(key) or 100))

    # ------------------------------------------------------ Live-Logik
    def _live_anwenden(self, *_):
        """Sofort-Vorschau: QSS bauen und auf die App anwenden."""
        t = self.aktuelles_theme()
        fehler = self._validieren(t)
        self.hinweis.setText(fehler or "")
        if fehler:
            return
        qss = app_qss_mit_theme(t)
        QApplication_instanz().setStyleSheet(qss)

    def _validieren(self, t) -> str:
        for key, _label, _default, _h in TOKENS:
            if not ist_farbe(t.get(key)):
                label = dict((k, l) for k, l, *_ in TOKENS)[key]
                return f"Ungültige Farbe: {label} ({t.get(key)!r})"
        for key, label, _h in GRADIENTS:
            if not ist_verlauf(t.get(key)):
                return (f"Ungültiger Verlauf: {label} – erwartet "
                        "linear-gradient(...) oder radial-gradient(...)")
        return ""

    # ------------------------------------------------------- Themes-UI
    def _themes_auffrischen(self):
        self.lst_themes.clear()
        for name, _t in liste_themes():
            item = QListWidgetItem(name)
            self.lst_themes.addItem(item)

    def _gewaehltes_theme(self):
        item = self.lst_themes.currentItem()
        return item.text() if item else None

    def _theme_aktivieren(self):
        name = self._gewaehltes_theme()
        if not name:
            QMessageBox.information(self, "Darstellung",
                                    "Bitte ein Theme aus der Liste wählen.")
            return
        t = theme_laden(name)
        if not t:
            return
        self.theme = t
        self._werte_in_ui()
        self._live_anwenden()

    def _theme_name_erfragen(self, vorbelegung="") -> str:
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(
            self, "Theme speichern", "Name des Themes:",
            text=vorbelegung)
        if not ok:
            return ""
        return name.strip()

    def _theme_speichern_unter(self):
        name = self._theme_name_erfragen(
            self.e_name.text().strip() or "Mein Theme")
        if not name:
            return
        t = self.aktuelles_theme()
        t["name"] = name
        fehler = self._validieren(t)
        if fehler:
            QMessageBox.warning(self, "Darstellung",
                                "Theme nicht gespeichert:\n" + fehler)
            return
        theme_speichern(t)
        self.e_name.setText(name)
        self._themes_auffrischen()
        self._liste_waehlen(name)

    def _theme_überschreiben(self):
        name = self._gewaehltes_theme()
        if not name:
            QMessageBox.information(self, "Darstellung",
                                    "Bitte ein Theme in der Liste wählen.")
            return
        t = self.aktuelles_theme()
        t["name"] = name
        fehler = self._validieren(t)
        if fehler:
            QMessageBox.warning(self, "Darstellung",
                                "Nicht gespeichert:\n" + fehler)
            return
        theme_speichern(t)
        self.e_name.setText(name)
        self._themes_auffrischen()
        self._liste_waehlen(name)

    def _liste_waehlen(self, name):
        for i in range(self.lst_themes.count()):
            if self.lst_themes.item(i).text() == name:
                self.lst_themes.setCurrentRow(i)
                return

    def _theme_loeschen(self):
        name = self._gewaehltes_theme()
        if not name:
            return
        if QMessageBox.question(
                self, "Theme löschen",
                f"Theme '{name}' wirklich löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        theme_loeschen(name)
        self._themes_auffrischen()

    def _theme_importieren(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "Theme importieren", "",
            "Theme-Dateien (*.json);;Alle Dateien (*)")
        if not pfad:
            return
        try:
            name, t = theme_importieren(pfad)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "Import fehlgeschlagen", str(exc))
            return
        self._themes_auffrischen()
        self._liste_waehlen(name)
        self.theme = t
        self._werte_in_ui()
        self._live_anwenden()
        QMessageBox.information(
            self, "Import",
            f"Theme '{name}' importiert und als Vorschau aktiviert.\n"
            "Mit 'Speichern & aktivieren' dauerhaft übernehmen.")

    def _theme_exportieren(self):
        pfad, _ = QFileDialog.getSaveFileName(
            self, "Theme exportieren",
            f"theme_{self.e_name.text().strip() or 'standard'}.json",
            "Theme-Dateien (*.json)")
        if not pfad:
            return
        ziel = theme_exportieren(self.aktuelles_theme(), pfad)
        QMessageBox.information(self, "Export",
                                f"Gespeichert unter:\n{ziel}")

    # --------------------------------------------------- Persistenz/Standard
    def _speichern_aktivieren(self):
        t = self.aktuelles_theme()
        fehler = self._validieren(t)
        if fehler:
            QMessageBox.warning(self, "Darstellung",
                                "Bitte zuerst korrigieren:\n" + fehler)
            return
        name = t["name"]
        if not name:
            QMessageBox.warning(
                self, "Darstellung",
                "Bitte dem Theme einen Namen geben, bevor es "
                "aktiviert wird.")
            return
        theme_speichern(t)
        # settings.json aktualisieren - Basis ist IMMER die frisch
        # geladene Datei, NICHT owner.settings: Ein veraltetes/partielles
        # In-Memory-Dict würde sonst ALLE übrigen Einstellungen
        # (Ribbon-Konfiguration, Modul-Schalter, ...) beim Speichern
        # unwiderruflich löschen.
        try:
            from settings import load_settings, save_settings
            s = load_settings()
            s["theme_aktiv"] = name
            save_settings(s)
        except Exception:
            pass
        self._themes_auffrischen()
        self._liste_waehlen(name)
        self._live_anwenden()
        QMessageBox.information(
            self, "Darstellung",
            f"Theme '{name}' gespeichert und aktiviert.")

    def _auf_standard(self):
        self.theme = dict(DEFAULT_THEME)
        self.theme["name"] = ""
        self._werte_in_ui()
        self._live_anwenden()


def QApplication_instanz():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance()
