"""Positionsgebundene Belegnachlässe mit centgenauer Steuer und stabiler ID."""
from uuid import uuid4
from core.berechnung import brutto_summe,nachlass_betrag,nachlass_positionen
from core.positionen_bearbeitung import ist_textposition


def ist_positionsrabatt(item):
    return bool(item.get("doc_rabatt_ziel") or item.get("pos_rabatt_ziel"))


def ist_belegrabatt(item):
    return not ist_positionsrabatt(item) and (bool(item.get("doc_belegrabatt_id")) or bool(item.get("rabatt_aufgeteilt")) or (str(item.get("name", "")).startswith("Rabatt") and float(item.get("preis") or 0)<0))


def rabattfaehig(item):
    return not (ist_textposition(item) or ist_positionsrabatt(item) or ist_belegrabatt(item) or item.get("gutschein_neu") or item.get("gutschein_einloesung")) and float(item.get("preis") or 0)>0 and float(item.get("menge") or 0)>0


def belegrabatt_basis(items):
    return [i for i in items if not ist_belegrabatt(i)]

def ist_alt_belegrabatt(item):
    return ist_belegrabatt(item) and not item.get("doc_belegrabatt_id")

def belegrabatt_anlegen(items,wert,einheit):
    """Append a distinct rebate on the current invoice balance."""
    amount=nachlass_betrag(brutto_summe(items),wert,einheit)
    name=f"Rabatt ({wert:g}%)" if einheit=="%" else "Rabatt"
    items.extend(nachlass_positionen(items,amount,name,doc_belegrabatt_id=uuid4().hex,doc_belegrabatt_wert=wert,doc_belegrabatt_einheit="%" if einheit=="%" else "EUR"))

def belegrabatte_sync(items):
    """Recalculate independent invoice discounts in input order after item rebates."""
    groups={}; basis=[]
    for i in items:
        key=i.get("doc_belegrabatt_id")
        if key:groups.setdefault(key,i)
        else:basis.append(i)
    if not groups:return
    for key,i in groups.items():
        total=brutto_summe(basis)
        if total<=0:break
        wert=i["doc_belegrabatt_wert"];unit=i["doc_belegrabatt_einheit"]
        try:amount=nachlass_betrag(total,wert if unit=="%" else min(wert,total),unit)
        except ValueError:continue
        name=f"Rabatt ({wert:g}%)" if unit=="%" else "Rabatt"
        basis.extend(nachlass_positionen(basis,amount,name,doc_belegrabatt_id=key,doc_belegrabatt_wert=wert,doc_belegrabatt_einheit=unit))
    items[:]=basis


def positionsbetrag(items,index):
    item=items[index]
    if not rabattfaehig(item):raise ValueError("Nur Artikel mit positivem Betrag sind rabattfähig.")
    # Ein eventuell aus der Kasse übernommener Positionsnachlass bleibt erhalten.
    pos_id=item.get("pos_position_id")
    return max(0.,brutto_summe([item]+[i for i in items if pos_id and i.get("pos_rabatt_ziel")==pos_id]))


def anlegen(items,index,wert,einheit):
    if not rabattfaehig(items[index]):raise ValueError("Nur Artikel sind rabattfähig.")
    basis=brutto_summe([items[index]])
    nachlass_betrag(basis,wert,einheit)  # validate before changing anything
    item=items[index]
    ident=item.setdefault("doc_position_id",uuid4().hex)
    alte=set(rabattgruppen(items).get(index,[]))
    items[:]=[i for j,i in enumerate(items) if j not in alte and i.get("doc_rabatt_ziel")!=ident]
    items.append({"doc_rabatt_ziel":ident,"doc_rabatt_wert":wert,"doc_rabatt_einheit":"%" if einheit=="%" else "EUR"})
    synchronisieren(items)


def synchronisieren(items):
    """An Zielzeile anschließen, mit deren Menge, Name, Steuer und Datum.

    Historische, nicht explizit verknüpfte Nachlässe werden nicht verändert.
    Prozent folgt dem Artikelwert; ein Euro-Nachlass bleibt fest, höchstens
    bis zum verbleibenden Positionswert. Verwaiste Nachlässe entfallen.
    """
    if not any(i.get("doc_rabatt_ziel") for i in items):return
    linked={}; base=[]; counts={}
    for i in items:
        if i.get("doc_rabatt_ziel"):
            linked.setdefault(i["doc_rabatt_ziel"],i)
        else:
            base.append(i)
            if i.get("doc_position_id"):counts[i["doc_position_id"]]=counts.get(i["doc_position_id"],0)+1
    result=[]
    for nr,item in enumerate(base,1):
        result.append(item)
        ident=item.get("doc_position_id")
        row=linked.get(ident)
        if not row or counts.get(ident)!=1 or not rabattfaehig(item):continue
        amount=positionsbetrag(base,nr-1)
        if amount<=0:continue
        wert=row["doc_rabatt_wert"]; unit=row["doc_rabatt_einheit"]
        if unit=="%":
            try:betrag=nachlass_betrag(amount,wert,"%")
            except ValueError:continue # below one cent
        else:betrag=min(float(wert),amount)
        if betrag<=0:continue
        suffix=f" ({wert:g}%)" if unit=="%" else ""
        name=f"Positionsrabatt: {item.get('name') or 'Artikel'}{suffix}"
        beschreibung="Preisnachlass zur unmittelbar vorangehenden Artikelposition"
        if item.get("artikelnr"):beschreibung+=f" ({item['artikelnr']})"
        dat={"doc_rabatt_ziel":ident,"doc_rabatt_wert":wert,"doc_rabatt_einheit":unit}
        if item.get("leistungsdatum"):dat["leistungsdatum"]=item["leistungsdatum"]
        result.extend(nachlass_positionen([item],betrag,name,beschreibung,**dat))
    items[:]=result


def verschieben(items,index,delta):
    """Artikel und seine Rabattzeile gemeinsam bewegen; normale Zeilen bleiben einzeln."""
    groups=[]
    for i in items:
        if i.get("doc_rabatt_ziel") and groups and groups[-1][0].get("doc_position_id")==i["doc_rabatt_ziel"]:
            groups[-1].append(i)
        else:groups.append([i])
    offset=0
    for n,g in enumerate(groups):
        if offset<=index<offset+len(g):break
        offset+=len(g)
    else:return index
    dest=n+delta
    if not 0<=dest<len(groups):return index
    groups[n],groups[dest]=groups[dest],groups[n]
    items[:]=[i for g in groups for i in g]
    return sum(len(g) for g in groups[:dest])


def rabattgruppen(items):
    """Only collapse uniquely matched rebates with the same tax rate.
    Ambiguous historical rows remain visible instead of dropping amounts.
    """
    targets={}; groups={}
    for index,item in enumerate(items):
        for field in ("doc_position_id","pos_position_id"):
            if item.get(field):targets.setdefault((field,item[field]),[]).append(index)
    for index,item in enumerate(items):
        for field,target in (("doc_position_id","doc_rabatt_ziel"),("pos_position_id","pos_rabatt_ziel")):
            key=item.get(target)
            if not key:continue
            rows=targets.get((field,key),[])
            if len(rows)==1 and rows[0]!=index and not ist_positionsrabatt(items[rows[0]]) and item.get("mwst",0)==items[rows[0]].get("mwst",0) and float(item.get("preis") or 0)<0:
                groups.setdefault(rows[0],[]).append(index)
            break
    return groups


def rabatttext(items,index,groups=None):
    groups=rabattgruppen(items) if groups is None else groups
    rows=[items[i] for i in groups.get(index,[])]
    if not rows:return ""
    betrag=-brutto_summe(rows)
    values=[]
    for row in rows:
        if row.get("doc_rabatt_einheit")=="%":values.append(f"{row['doc_rabatt_wert']:g} %")
    text=f"{betrag:.2f} EUR"
    return f"{' + '.join(values)} ({text})" if values else text


def rabatt_entfernen(items,index):
    gruppen=rabattgruppen(items)
    for j in sorted(gruppen.get(index,[]),reverse=True):
        del items[j]


def druckpositionen(items):
    """Presentation only: one row, original unit price, rebate text and net line gross.
    Accounting records and old unlinked discounts are never rewritten.
    """
    from decimal import Decimal
    groups=rabattgruppen(items)
    if not groups:return items
    hidden={j for group in groups.values() for j in group};result=[]
    for ix,item in enumerate(items):
        if ix in hidden:continue
        row=dict(item)
        if ix in groups:
            gross=sum((Decimal(str(items[j].get("menge",1)))*Decimal(str(items[j].get("preis",0))) for j in [ix,*groups[ix]]),Decimal(0))
            row["gesamt"]=float(gross)
            row["belastung_brutto"]=brutto_summe([item])
            row["rabatt_abzug"]=-brutto_summe([items[j] for j in groups[ix]])
            row["rabatt_fmt"]=rabatttext(items,ix,groups)
            row["beschreibung"]="\n".join(filter(None,[str(item.get("beschreibung") or ""),"Rabatt: "+row["rabatt_fmt"]]))
            row["_rabatt_gebunden"]=True
        result.append(row)
    return result


def auswahl_entfernen(items,rows):
    groups=rabattgruppen(items)
    indices=set(rows)
    for index in rows:
        indices.update(groups.get(index,[]))
        if 0<=index<len(items):
            key=items[index].get("doc_belegrabatt_id")
            if key:indices.update(j for j,i in enumerate(items) if i.get("doc_belegrabatt_id")==key)
    for index in sorted(indices,reverse=True):
        if 0<=index<len(items):del items[index]


def belastung_text(item,normal):
    """Original gross charge and negative deduction, within the same PDF cell."""
    if not item.get("_rabatt_gebunden"):return normal
    return f"{item['belastung_brutto']:.2f} EUR\n-{item['rabatt_abzug']:.2f} EUR"
