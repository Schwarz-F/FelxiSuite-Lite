"""Schreibgeschützte, vorgefertigte Dashboard-Reports.

Alle Datenquellen durchlaufen dieselbe Rechteprüfung wie andere Dashboard-
Widgets. Keine freie SQL-Ausführung und keine Kassen-/TSE-Mutationen.
"""
from collections import defaultdict
from datetime import date, datetime

REPORTS = {
    'umsatz_monat': ('Umsatz nach Monat', 'Finanzen', 'belege', 'diagramm'),
    'top_kunden': ('Umsatzstärkste Kunden', 'Vertrieb', 'belege', 'tabelle'),
    'offene_forderungen': ('Offene Forderungen', 'Finanzen', 'belege', 'zahl'),
    'belegstatus': ('Belege nach Status', 'Vertrieb', 'belege', 'diagramm'),
    'lager_engpaesse': ('Artikel unter Mindestbestand', 'Lager', 'artikel', 'tabelle'),
    'lagerwert': ('Lagerwert (Einkauf)', 'Lager', 'artikel', 'zahl'),
    'kunden_orte': ('Kunden nach Ort', 'Vertrieb', 'kunden', 'diagramm'),
    'personal_abteilung': ('Personal nach Abteilung', 'Personal', 'personal', 'diagramm'),
}


def report_rows(key, app=None):
    """(Spalten, Zeilen) mit numerischen Kennzahlen in der letzten Spalte."""
    if key not in REPORTS:
        return ([], [])
    # Lazy import verhindert Modulzyklen. Die Freigabe wird in source_rows
    # anhand der Session geprüft; gesperrte Bereiche ergeben leere Daten.
    from tabs.dashboard_widgets import source_rows, number
    source = REPORTS[key][2]
    records = source_rows(source, app)
    if key in ('umsatz_monat', 'top_kunden', 'offene_forderungen'):
        from core.beleg_regeln import ist_eingang, ist_betragswirksam
        records = [r for r in records if not ist_eingang(r) and ist_betragswirksam(r)]
    if source == 'belege':
        records = [r for r in records if r.get('typ') != 'Storno'
                   and r.get('status') != 'storniert' and not r.get('entwurf')]
    if key == 'umsatz_monat':
        amounts = defaultdict(float)
        for r in records:
            try:
                d = datetime.strptime(str(r.get('datum') or ''), '%d.%m.%Y').date()
            except ValueError:
                continue
            amounts[(d.year, d.month)] += number(r.get('gesamtbetrag'))
        months = []
        year, month = date.today().year, date.today().month
        for _ in range(7):
            months.append((year, month))
            month -= 1
            if month < 1:
                year, month = year - 1, 12
        return ['Monat', 'Umsatz (€)'], [(f'{m:02d}.{y}', round(amounts[(y, m)], 2))
                                        for y, m in reversed(months)]
    if key == 'top_kunden':
        from core.sammelrechnung import kunden_schluessel,kunden_label
        from core.beleg_hierarchie import firmenschluessel,firmenindex
        index=firmenindex();amounts=defaultdict(float);namen={};labels={}
        for r in records:
            emp=r.get('empfaenger') or {};name=str(emp.get('name') or 'Ohne Kundenname') if isinstance(emp,dict) else 'Ohne Kundenname'
            ident=kunden_schluessel(r,index)
            if ident is None:
                ident=(firmenschluessel(r,index),('legacy-name',name.casefold()))
                label=f"{name} · {r.get('unternehmen_profil') or (r.get('firma_snapshot') or {}).get('name') or 'Ohne Firmenzuordnung'}"
            else:label=kunden_label(r,index)
            namen[ident]=name;labels[ident]=label;amounts[ident]+=number(r.get('gesamtbetrag'))
        from collections import Counter
        mehrdeutig=Counter(n.casefold() for n in namen.values())
        rows=[(labels[k] if mehrdeutig[namen[k].casefold()]>1 else namen[k],round(v,2)) for k,v in amounts.items()]
        return ['Kunde','Umsatz (€)'],sorted(rows,key=lambda p:-p[1])[:15]
    if key == 'offene_forderungen':
        amount = sum(max(0.0, number(r.get('gesamtbetrag')) -
                         number(r.get('bezahlter_betrag')))
                     for r in records if r.get('status') in ('ausstehend', 'teilweise'))
        return ['Kennzahl', 'Betrag (€)'], [('Offene Forderungen', round(amount, 2))]
    if key == 'belegstatus':
        amounts = defaultdict(int)
        for r in records:
            amounts[str(r.get('status') or 'Unbekannt')] += 1
        return ['Status', 'Anzahl'], sorted(amounts.items(), key=lambda p: -p[1])[:12]
    if key == 'lager_engpaesse':
        rows = []
        for r in records:
            stock, minimum = r.get('bestand'), r.get('min_bestand')
            if stock is not None and minimum is not None and number(stock) < number(minimum):
                rows.append((str(r.get('name') or ''), number(stock), number(minimum)))
        return ['Artikel', 'Bestand', 'Mindestbestand'], sorted(rows, key=lambda r: r[1])[:30]
    if key == 'lagerwert':
        value = sum(number(r.get('ek_preis')) * number(r.get('bestand')) for r in records)
        return ['Kennzahl', 'Betrag (€)'], [('Lagerwert (EK)', round(value, 2))]
    if key == 'kunden_orte':
        counts = defaultdict(int)
        for r in records:
            counts[str(r.get('ort') or 'Ohne Ort')] += 1
        return ['Ort', 'Kunden'], sorted(counts.items(), key=lambda p: -p[1])[:12]
    if key == 'personal_abteilung':
        counts = defaultdict(int)
        for r in records:
            counts[str(r.get('abteilung') or 'Ohne Abteilung')] += 1
        return ['Abteilung', 'Mitarbeiter'], sorted(counts.items(), key=lambda p: -p[1])[:12]
    return [], []
