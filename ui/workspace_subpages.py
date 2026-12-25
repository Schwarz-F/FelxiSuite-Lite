"""Gemeinsame Sortware-Unterseiten-Reihenfolge und native Scroll-Fallbacks."""
from PySide6.QtWidgets import QScrollArea
from ui.sizing import wrap_in_scroll

SETTINGS_PAGE_ORDER=("Allgemein","Zahlungsbedingungen","Druckereinstellungen",
                     "Firma & Logo","Daten","TSE","SumUp-Terminals",
                     "Benutzer & Rechte","Darstellung","Ribbon","Tastatur",
                     "Import / Export","Softwareupdates","Zugangsdaten")


def normalize_subpages(pages):
    """Erst vorhandene Seite prüfen, niemals doppelte Scrollbereiche."""
    out=[]
    for widget,title in pages:
        if (getattr(widget,"_no_outer_scroll",False) or isinstance(widget,QScrollArea)
                or widget.findChild(QScrollArea)):
            out.append((widget,title))
        else:
            out.append((wrap_in_scroll(widget),title))
    return out


def collect_subpages(tabwidget):
    if tabwidget is None:return []
    # Reparenting during wrap_in_scroll can change count: snapshot first.
    pages=[(tabwidget.widget(i),tabwidget.tabText(i)) for i in range(tabwidget.count()) if tabwidget.widget(i)]
    return normalize_subpages(pages)


def settings_subpages(pages):
    order={name:i for i,name in enumerate(SETTINGS_PAGE_ORDER)}
    return normalize_subpages(sorted(pages,key=lambda row:order.get(row[1],len(order))))
