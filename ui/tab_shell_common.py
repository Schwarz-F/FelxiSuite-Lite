"""Gemeinsames QTabWidget-kompatibles Seitenmodell von Sidebar und Ribbon.

Die beiden Shells teilen sich den Seitenzustand (_pages, _current).
Darstellung und das eigentliche _apply_current bleiben bewusst in den
unterschiedlichen Oberflächenklassen, damit keine UI-Verhaltensänderung
eintritt. Das Mixin verwaltet keine Qt-Widgets und keine Signale.
"""


class TabShellPagesMixin:
    """Delegiert die öffentliche Tab-Schnittstelle an das Seitenmodell."""

    def count(self):
        return len(self._pages)

    def tabText(self, i):
        return self._pages[i]["title"] if 0 <= i < len(self._pages) else ""

    def tabLabel(self, i):
        p = self._pages[i] if 0 <= i < len(self._pages) else None
        return (p.get("label") or p["title"]) if p else ""

    def indexOf(self, widget):
        """Auch durch Subseiten-Container ersetzte Originalwidgets finden."""
        if widget is None:
            return -1
        for i, p in enumerate(self._pages):
            if p["widget"] is widget or p.get("orig") is widget:
                return i
        return -1

    def widget(self, i):
        return self._pages[i]["widget"] if 0 <= i < len(self._pages) else None

    def currentIndex(self):
        return self._current

    def currentWidget(self):
        if 0 <= self._current < len(self._pages):
            return self._pages[self._current]["widget"]
        return None

    def setCurrentWidget(self, widget):
        i = self.indexOf(widget)
        if i >= 0:
            self.setCurrentIndex(i)

    def setCurrentIndex(self, i):
        if not (0 <= i < len(self._pages)) or i == self._current:
            return True
        before = getattr(self, "before_tab_change", None)
        if (self._current >= 0 and callable(before)
                and before(self._current, i) is False):
            return False
        self._apply_current(i)
        return True

    def set_companies(self, names, current=""):
        """Firmenauswahl ohne auslösende Firmenwechsel-Signale befüllen."""
        # Den vorherigen Signalzustand wiederherstellen, auch bei Fehler.
        vorher_blockiert = self.company_pick.blockSignals(True)
        try:
            self.company_pick.clear()
            if names:
                self.company_pick.addItems(list(names))
            if current and self.company_pick.findText(current) >= 0:
                self.company_pick.setCurrentText(current)
            elif names:
                self.company_pick.setCurrentIndex(0)
        finally:
            self.company_pick.blockSignals(vorher_blockiert)
