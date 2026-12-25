"""Sammelübersicht vorhandener unbezahlter Belege, keine zweite Forderung."""
from decimal import Decimal, InvalidOperation
from collections import defaultdict, Counter
from copy import deepcopy
from datetime import datetime
import uuid
from core.beleg_hierarchie import firmenschluessel, firmenindex
from core.berechnung import brutto_summe, compute_tax_breakdown
from core.positionen_bearbeitung import ist_textposition

TYP="Sammelübersicht"


def ist_sammelbeleg(record):
    return ("sammelrechnung" in record or "sammelrechnung_nrn" in record or bool(record.get("sammelrechnung_zahlungsuebersicht")) or record.get("typ")==TYP)


def historische_sammelbindung(record, records, index=None):
    """Unklare alte Sammelforderung niemals erneut abrechnen/mahnen.

    Neue ausgewiesene Übersichten ändern die Zahlbarkeit der Originale nicht.
    Fehlende/mehrdeutige Altverknüpfungen bleiben bis manueller Prüfung gesperrt.
    """
    nr=record.get("in_sammelrechnung")
    if not nr:return False
    if index is None:index=firmenindex()
    firma=firmenschluessel(record,index)
    kandidaten=[r for r in records if r.get("rechnungsnummer")==nr and ist_sammelbeleg(r)
                and firmenschluessel(r,index)==firma]
    return not (len(kandidaten)==1 and kandidaten[0].get("sammelrechnung_zahlungsuebersicht") is True
                and record.get("id") in (kandidaten[0].get("sammelrechnung") or []))


def rechnungs_kunde(record):
    return str((record.get("empfaenger") or {}).get("name") or "(ohne Kundenname)")


def _norm(x):return " ".join(str(x or "").split()).casefold()


def kunden_schluessel(record,index):
    firma=firmenschluessel(record,index)
    if firma[0]=="unklar" or not firma[1]:return None
    emp=record.get("empfaenger") or {}
    if not isinstance(emp,dict):return None
    nr=_norm(emp.get("kundennr"));record_nr=_norm(record.get("kundennr"))
    if nr and record_nr and nr!=record_nr:return None
    if nr or record_nr:return firma,("nummer",nr or record_nr)
    name=_norm(emp.get("name"));zeilen=emp.get("adresse_zeilen") or []
    if not isinstance(zeilen,(tuple,list)):return None
    adresse=tuple(_norm(x) for x in zeilen if _norm(x))
    # Ein Name allein beweist bei historischen Belegen keine Identität.
    if not name or len(adresse)<2:return None
    return firma,("adresse",name,adresse,_norm(emp.get("land")))


def kunden_label(record,index):
    key=kunden_schluessel(record,index)
    name=rechnungs_kunde(record)
    if not key:return name
    firma,kunde=key
    emp=record.get("empfaenger") or {}
    zusatz=("Nr. "+str(emp.get("kundennr") or record.get("kundennr")) if kunde[0]=="nummer" else ", ".join(str(x) for x in emp.get("adresse_zeilen") or []))
    return f"{name} · {zusatz} · {record.get('unternehmen_profil') or (record.get('firma_snapshot') or {}).get('profil_name') or firma[1]}"


def _betrag(value):
    try:z=Decimal(str(value if value is not None else 0))
    except (InvalidOperation,ValueError,TypeError):raise ValueError("Ungültiger Belegbetrag.") from None
    if not z.is_finite() or abs(z)>=Decimal("1e14") or z!=z.quantize(Decimal("0.01")):
        raise ValueError("Ungültiger oder nicht centgenauer Belegbetrag.")
    return z


def steuergruppen(record):
    """Aus Originalpositionen nachvollziehbare vollständige Steuerbasis."""
    items=record.get("items") or []
    gesamt=_betrag(record.get("gesamtbetrag"))
    if not items or gesamt<=0 or _betrag(brutto_summe(items))!=gesamt:
        raise ValueError("Originalpositionen und Rechnungsbetrag stimmen nicht überein.")
    for item in items:
        if item.get("text")=="Freitext" or (item.get("leerzeile") and ist_textposition(item)):continue
        if item.get("mwst") in (None,""):
            # Nullsteuer muss tatsächlich gespeichert sein, nicht angenommen.
            raise ValueError("Originalposition ohne dokumentierten Steuersatz.")
    gruppen=compute_tax_breakdown(items)
    if not gruppen or sum((_betrag(g["brutto"]) for g in gruppen),Decimal(0))!=gesamt:
        raise ValueError("Steuergruppen stimmen nicht mit dem Originalbetrag überein.")
    return gruppen


def _quelle_erlaubt(r,index):
    from core.beleg_regeln import ist_eingang
    if (r.get("typ") not in ("Rechnung","Anforderung") or ist_eingang(r)
            or r.get("status") not in ("ausstehend","ausgestellt","offen") or r.get("entwurf") or r.get("historische_fassung")
            or r.get("aenderung_fuer") or r.get("in_sammelrechnung") or ist_sammelbeleg(r)
            or not r.get("id") or not r.get("rechnungsnummer") or not kunden_schluessel(r,index)):
        return False
    try:
        if r.get("bezahlter_betrag") in (None,"") or _betrag(r.get("bezahlter_betrag"))!=0:return False
        steuergruppen(r)
    except (ValueError,ArithmeticError,TypeError):return False
    return True


def sammelrechnungs_quellen(records,index=None):
    if index is None:index=firmenindex()
    records=list(records);ids=Counter(r.get("id") for r in records)
    nummern=Counter((firmenschluessel(r,index),r.get("rechnungsnummer")) for r in records)
    return [r for r in records if ids[r.get("id")]==1
            and nummern[(firmenschluessel(r,index),r.get("rechnungsnummer"))]==1 and _quelle_erlaubt(r,index)]


def kandidaten_fuer_kunden(records,name,index=None):
    """Historische Namens-API nur bei genau einem eindeutigen Kundenschlüssel."""
    if index is None:index=firmenindex()
    kandidaten=[r for r in sammelrechnungs_quellen(records,index) if rechnungs_kunde(r)==name]
    return kandidaten if len({kunden_schluessel(r,index) for r in kandidaten})==1 else []


def sammeluebersicht(quellen,nummer,*,index=None):
    """Aus identischen, unbezahlten Quellbelegen eine nicht zahlbare Übersicht bauen."""
    quellen=list(quellen)
    if index is None:index=firmenindex()
    if len(quellen)<2 or len(sammelrechnungs_quellen(quellen,index))!=len(quellen):
        raise ValueError("Nur mindestens zwei eindeutig zuordenbare, vollständig unbezahlte Belege mit nachvollziehbarer Steuerbasis sind möglich.")
    if len({kunden_schluessel(r,index) for r in quellen})!=1:
        raise ValueError("Unternehmen oder Kundennummer/Anschrift der Quellen unterscheiden sich.")
    if not nummer:raise ValueError("Keine freie Übersichtsnummer verfügbar.")
    erste=quellen[0];zeit=datetime.now();items=[];quellensummen=[]
    # Nicht aggregiert neu versteuern: die tatsächlich gerundeten Beträge
    # jeder Originalrechnung als separaten Ausweis übernehmen.
    for r in quellen:
        gruppen=steuergruppen(r)
        quellensummen.append({"id":r["id"],"nummer":r["rechnungsnummer"],"datum":r.get("datum",""),
                              "brutto":float(_betrag(r["gesamtbetrag"])),"steuergruppen":deepcopy(gruppen)})
        items.extend({"name":f"Originalbeleg {r['rechnungsnummer']}","beschreibung":f"{g['rate']:g} % · {r.get('datum','')}",
                      "menge":1,"preis":g["brutto"],"mwst":g["rate"],"aus_lager":False} for g in gruppen)
    brutto=sum((_betrag(q["brutto"]) for q in quellensummen),Decimal(0))
    return {"id":uuid.uuid4().hex,"typ":TYP,"rechnungsnummer":nummer,"firma_snapshot":deepcopy(erste.get("firma_snapshot") or {}),
            "unternehmen_profil":erste.get("unternehmen_profil"),"empfaenger":deepcopy(erste.get("empfaenger") or {}),
            "items":items,"gesamtbetrag":float(brutto),"bezahlter_betrag":0.,"status":"ausgestellt", "faellig":None,"zahlung":None,
            "mahnungen":[],"mahnstufe":0,"pdf_pfad":None,"datum":zeit.strftime("%d.%m.%Y"),"uhrzeit":zeit.strftime("%H:%M:%S"),
            "sammelrechnung":[r["id"] for r in quellen],"sammelrechnung_nrn":[r["rechnungsnummer"] for r in quellen],
            "sammelrechnung_zahlungsuebersicht":True,"sammelrechnung_quellen":quellensummen,
            "pdf_titel_override":"Sammelübersicht – keine zusätzliche Rechnung",
            "footer_notes":"Stand bei Erstellung. Nur die aufgeführten Originalbelege sind zahlbar; keine zusätzliche Forderung."}
