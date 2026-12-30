"""Globale Suche über die freigegebenen zentralen Ressourcen.

Verwendet dieselben validierenden Lesesnapshots wie die vorhandenen
Fachmodule. Keine lokale Suche, keine Schreiboperation, keine ungebundenen
Ressourcen. Begrenzte Listen werden als solche ausgewiesen.
"""
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from application.customer_data_source import ServerCustomerDataSource
from application.product_data_source import ServerProductDataSource
from application.order_draft_data_source import ServerOrderDraftDataSource

@dataclass(frozen=True)
class SearchSnapshot:
    hits: tuple
    limited: bool
    areas: tuple


def _matches(query, *fields):
    return query in " ".join(str(x) for x in fields if x is not None).casefold()


def _scope(session):
    if session is None or session.expired or not session.company_id or not session.tenant_id:
        raise PermissionError("Kein aktiver Firmenkontext.")
    scope=str(UUID(session.tenant_id)),str(UUID(session.company_id))
    if sum((m.get("tenant_id"),m.get("company_id"))==scope for m in session.memberships)!=1:
        raise PermissionError("Firmenkontext nicht eindeutig.")
    return scope


def search(client, session, query):
    """Call on a worker; reuse authorized typed snapshots and bounded API lists."""
    _scope(session)
    q=str(query or "").strip().casefold()
    if not q or len(q)>200:raise ValueError("Bitte einen Suchbegriff mit höchstens 200 Zeichen eingeben.")
    hits=[];areas=[];limited=False
    def add(area, title, detail, extra, kind, identity, revision, number=""):
        hits.append((area,str(title),str(detail),str(extra),
                     {"kind":kind,"id":identity,"revision":revision,"number":str(number)}))
    if "order_drafts" in client.features and session.allowed("order-drafts","read"):
        source=ServerOrderDraftDataSource();ticket=source.begin(session)
        if client.internal_order_read_allowed(session):
            source.enable_confirmed_read(session)
            if client.followup_allowed(session):
                source.enable_followup_read(session)
                if "invoice_drafts" in client.features:source.enable_invoice_read(session)
                if "standalone_invoice_drafts" in client.features:source.enable_standalone_invoice_read(session)
            from services.server_confirmation_archive import allowed
            if allowed(client,session):source.enable_archive_read(session)
            result=client.order_overview(session)
        else:result=client.list(session,"order-drafts")
        if not source.receive(ticket,result):raise ValueError("Überholte Auftragsliste.")
        areas.append("Belege");limited |= source.truncated
        for row in source.rows():
            kind=row.get("kind") or ("Interner Serverauftrag" if row["status"]=="confirmed_internal" else "Auftragsentwurfsstand")
            number=row.get("number") or ""
            date=row.get("document_date") or row.get("confirmed_at","")
            state={"draft":"Entwurfsstand","confirmed_internal":"Intern bestätigt","followup_draft":"Intern archiviert" if row.get("archive_number") else "Entwurf","invoice_draft":"Rechnungsentwurf"}[row["status"]]
            if _matches(q,kind,number,row.get("parent_number"),row["name"],row["kundennr"],date,state):
                extra=f"{Decimal(row['gross']):.2f} EUR" if row["gross"] else ""
                add("Beleg",f"{kind} {number}".strip(),f"{row['name']} · {date} · {state}",extra,"order-drafts",row["id"],row["revision"])
                hits[-1][4]["order"]=row
    if session.allowed("customers","read"):
        source=ServerCustomerDataSource();ticket=source.begin(session)
        if not source.receive(ticket,client.list(session,"customers")):raise ValueError("Überholte Kundenliste.")
        areas.append("Kunden");limited |= source.truncated
        for k in source.customers():
            if _matches(q,*(k.get(key) for key in ("name","kundennr","email","telefon","ort","ansprechpartner"))):
                add("Kunde",k["name"],f"Kundennr {k['kundennr']} · {k.get('ort','')}",k.get("email",""),
                    "customers",k["id"],source.revision(k["kundennr"]),k["kundennr"])
    if session.allowed("products","read"):
        source=ServerProductDataSource();ticket=source.begin(session)
        if not source.receive(ticket,client.list(session,"products")):raise ValueError("Überholte Artikelliste.")
        areas.append("Artikel");limited |= source.truncated
        for a in source.products():
            if _matches(q,*(a.get(key) for key in ("name","beschreibung","artikelnr","ean","warengruppe"))):
                nr=a["artikelnr"];ident,revision=source.identity(nr)
                add("Artikel",a["name"],str(a.get("beschreibung",""))[:60],
                    f"VK {a['vk_preis']:.2f} EUR" if "vk_preis" in a else "",
                    "products",ident,revision,nr)
    if not areas:raise PermissionError("Keine zentralen Suchbereiche freigegeben.")
    # No claim to exhaustive search over unimplemented resource types or
    # truncated API result sets (up to 2,000 records per authorized area).
    return SearchSnapshot(tuple(hits),bool(limited),tuple(areas))

def master_preview(client,session,payload):
    """Fetch the exact original hit revision again before showing details."""
    _scope(session)
    kind=payload.get("kind")
    if kind not in ("customers","products") or not session.allowed(kind,"read"):
        raise PermissionError("Nicht freigegebene Vorschau.")
    ident=str(UUID(payload["id"]))
    entry=client.get(session,kind,ident)
    if entry.get("id")!=ident or entry.get("revision")!=payload["revision"]:
        raise ValueError("Datensatz wurde geändert. Bitte erneut suchen.")
    src=ServerCustomerDataSource() if kind=="customers" else ServerProductDataSource()
    ticket=src.begin(session)
    if not src.receive(ticket,([entry],False)):
        raise ValueError("Überholte Vorschau.")
    if kind=="customers":
        data=src.customers()[0]
        if data["kundennr"]!=payload["number"]:raise ValueError("Kundenidentität nicht eindeutig.")
        return data
    data,revision=src.product(payload["number"])
    if data is None or src.identity(payload["number"])!=(ident,revision):
        raise ValueError("Artikelidentität nicht eindeutig.")
    return data
