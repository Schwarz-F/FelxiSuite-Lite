"""Optionale Bedienhilfen beim zugehörigen Element statt als Fließtext."""

from html import escape


def als_kurzinfo(widget, text):
    """Erhält Tooltips und zugängliche Beschreibung, ohne Formularraum zu belegen.

    Für Hinweise zur Bedienung gedacht, nicht zum Verbergen von Fehlern,
    Bestätigungen, Pflichtangaben oder laufendem Fortschritt.
    """
    text = " ".join(str(text).split())
    if not text:
        return
    vorher = widget.toolTip()
    if escape(text) not in vorher:
        neu = "<qt>" + escape(text) + "</qt>"
        if vorher:
            if vorher.startswith("<qt>") and vorher.endswith("</qt>"):
                neu = vorher[:-5] + "<br><br>" + escape(text) + "</qt>"
            else:
                neu = "<qt>" + escape(vorher) + "<br><br>" + escape(text) + "</qt>"
        widget.setToolTip(neu)
    if text not in widget.accessibleDescription():
        widget.setAccessibleDescription((widget.accessibleDescription() + " " + text).strip())
