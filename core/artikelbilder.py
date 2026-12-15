"""Artikelbilder: Ablage + Laden pro Artikel.

Bilder liegen als PNG im Ordner 'artikelbilder' des aktiven
Datenverzeichnisses; im Artikelstamm wird nur der Dateiname im Feld
'bild' referenziert. Beim Speichern wird das Bild (mit Qt) auf eine
maximale Kantenlänge verkleinert, damit die Kasse flott bleibt.

Genutzt wird das Bild an der Kasse (POS) statt des Platzhalters;
gepflegt wird es in der Artikelverwaltung und in der Warenwirtschaft
(Bestand -> 'Artikelfoto').
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from core.storage import data_dir

BILD_ORDNER = "artikelbilder"
MAX_KANTE = 400        # Long-Edge-Ziel beim Downscaling (px)
BILD_FILTER = "Bilder (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"


def bilder_dir():
    d = os.path.join(data_dir(), BILD_ORDNER)
    os.makedirs(d, exist_ok=True)
    return d


def _slug(name):
    s = "".join(c if (c.isalnum() or c in "-_ ") else ""
                for c in (name or ""))
    s = s.strip().replace(" ", "_").lower()
    return s or "artikel"


def bild_pfad(artikel):
    """Absoluter Pfad des Artikelbilds (None, wenn keins existiert)."""
    fn = artikel.get("bild") if isinstance(artikel, dict) else None
    if not fn:
        return None
    p = os.path.join(bilder_dir(), fn)
    return p if os.path.exists(p) else None


def bild_speichern(artikel, quell_pfad):
    """Bild verkleinert als PNG ablegen und am Artikel referenzieren.

    Liefert (dateiname, None) bei Erfolg, sonst (None, Fehlermeldung).
    Der Dateiname folgt dem Artikelnamen – ein neues Foto ersetzt das
    alte also unter gleichem Namen (Cache-Hinweis: siehe kasse_tab).
    """
    try:
        pm = QPixmap(quell_pfad)
        if pm.isNull():
            return None, "Bild konnte nicht geöffnet werden."
        if max(pm.width(), pm.height()) > MAX_KANTE:
            pm = pm.scaled(MAX_KANTE, MAX_KANTE,
                           Qt.KeepAspectRatio, Qt.SmoothTransformation)
        datei = f"{_slug(artikel.get('name'))}.png"
        ziel = os.path.join(bilder_dir(), datei)
        if not pm.save(ziel, "PNG"):
            return None, "Bild konnte nicht gespeichert werden."
        artikel["bild"] = datei
        return datei, None
    except Exception as exc:
        return None, str(exc)


def bild_entfernen(artikel):
    """Referenz am Artikel entfernen (Datei bleibt auf der Platte)."""
    artikel.pop("bild", None)
