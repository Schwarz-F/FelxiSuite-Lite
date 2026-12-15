"""Gemeinsamer, beschraenkter Skalierungs-Cache fuer Qt-Vorschau-Pixmaps.

Keine Abhaengigkeit zu PySide6 beim Import: die Qt-Transformation wird vom
Aufrufer uebergeben. So kann die reine Cache-Logik isoliert getestet werden.
Der Cache haelt hoechstens ``max_entries`` verkleinerte Pixmaps und wird bei
Dokumentwechsel freigegeben. Originale werden niemals vergroessert.
"""
from __future__ import annotations

from collections import OrderedDict


class PreviewScaleCache:
    def __init__(self, max_entries=8):
        if max_entries < 1:
            raise ValueError('max_entries muss positiv sein')
        self.max_entries = max_entries
        self._cache = OrderedDict()

    def clear(self):
        self._cache.clear()

    def scaled(self, original, width, transformation):
        """Pixmap passend zur Zielbreite; bestaetigte Cache-Treffer wiederverwenden."""
        if original is None or original.isNull():
            return original
        width = max(1, min(int(width), original.width()))
        if width == original.width():
            return original
        # Die Originalreferenz im Cache verhindert eine Verwechslung durch
        # erneut vergebene id()-Werte nach Freigabe alter Qt-Objekte.
        key = (id(original), width, transformation)
        found = self._cache.get(key)
        if found is not None and found[0] is original:
            self._cache.move_to_end(key)
            return found[1]
        scaled = original.scaledToWidth(width, transformation)
        self._cache[key] = (original, scaled)
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_entries:
            self._cache.popitem(last=False)
        return scaled


def pdf_seiten_im_speicher_erlaubt(seiten, maximal_bytes=12 * 1024 * 1024,
                                  maximal_seiten=8):
    """Nur kleine gerenderte PDFs beim Umschalten PDF/Bon behalten.

    QPixmap-Groessen werden als konservatives RGBA-Budget bewertet; der
    tatsaechliche plattformspezifische Speicherbedarf kann abweichen.
    """
    if not seiten or len(seiten) > maximal_seiten:
        return False
    budget = 0
    for seite in seiten:
        if seite is None or seite.isNull():
            return False
        budget += int(seite.width()) * int(seite.height()) * 4
        if budget > maximal_bytes:
            return False
    return True
